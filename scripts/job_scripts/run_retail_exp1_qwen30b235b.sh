#!/usr/bin/env bash
set -u

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
CONDA_PATH="${CONDA_PATH:-$(conda info --base 2>/dev/null)/etc/profile.d/conda.sh}"
GET_MODEL_PATH_SCRIPT="${PROJECT_ROOT}/scripts/scripts/get_model_path.sh"
LOG_DIR="${PROJECT_ROOT}/scripts/logs"
mkdir -p "${LOG_DIR}"

DOMAIN="${DOMAIN:-retail}"
TASK_SPLIT_NAME="${TASK_SPLIT_NAME:-base}"
NUM_TRIALS="${NUM_TRIALS:-1}"
MAX_STEPS="${MAX_STEPS:-30}"
SEED="${SEED:-42}"
MAX_CONCURRENCY="${MAX_CONCURRENCY:-1}"

AGENT_MODEL_NAME="${AGENT_MODEL_NAME:-qwen3-moe-235b}"
AGENT_HOST="${AGENT_HOST:-}"
AGENT_PORT="${AGENT_PORT:-8006}"
AGENT_JOB_ID="${AGENT_JOB_ID:-}"

USER_MODEL_NAME="${USER_MODEL_NAME:-qwen3-moe-30b}"
USER_HOST="${USER_HOST:-127.0.0.1}"
USER_PORT="${USER_PORT:-8007}"
USER_GPUS="${USER_GPUS:-0,1,2,3}"
FUNCTIONAL_MODEL="${FUNCTIONAL_MODEL:-${USER_MODEL_NAME}}"

EVAL_LLM_NAME="${EVAL_LLM_NAME:-qwen3-moe-235b}"
EVAL_MODEL="${EVAL_MODEL:-qwen3-moe-235b}"
EVAL_NUM_WORKERS="${EVAL_NUM_WORKERS:-8}"
DATA_ROOT="${DATA_ROOT:-${PROJECT_ROOT}/data}"

RUN_TS="${RUN_TS:-$(date +%Y%m%d_%H%M%S)}"
BATCH_NAME="retail_exp1_${RUN_TS}"
SUMMARY_DIR="${PROJECT_ROOT}/user_simulator/evaluation/results/v4/${BATCH_NAME}"
SUMMARY_FILE="${SUMMARY_DIR}/summary.tsv"
MASTER_LOG="${SUMMARY_DIR}/master.log"
mkdir -p "${SUMMARY_DIR}"

USER_VLLM_PID=""
AGENT_JOB_CANCELLED="false"
RUN_FAIL_COUNT=0
EVAL_FAIL_COUNT=0
TOTAL_FAIL_COUNT=0
LAST_SIM_PATH=""

source "${CONDA_PATH}"

if [[ -z "${AGENT_HOST}" ]]; then
  echo "AGENT_HOST is required." | tee -a "${MASTER_LOG}"
  exit 2
fi

check_vllm_service() {
  local host="$1"
  local port="$2"
  curl -sf "http://${host}:${port}/v1/models" >/dev/null 2>&1
}

check_vllm_inference_ready() {
  local host="$1"
  local port="$2"
  local model_name="$3"
  local model_path
  model_path=$("${GET_MODEL_PATH_SCRIPT}" "${model_name}" "${PROJECT_ROOT}") || return 1

  for model_id in "${model_name}" "${model_path}"; do
    local payload
    payload=$(cat <<EOF
{"model":"${model_id}","messages":[{"role":"user","content":"ping"}],"temperature":0.0,"max_tokens":1}
EOF
)
    local http_code
    http_code=$(curl -s -o /dev/null -w "%{http_code}" \
      -H "Content-Type: application/json" \
      -d "${payload}" \
      "http://${host}:${port}/v1/chat/completions")
    if [[ "${http_code}" == "200" ]]; then
      return 0
    fi
  done
  return 1
}

wait_for_vllm_ready() {
  local host="$1"
  local port="$2"
  local role="$3"
  local rounds="${4:-180}"
  echo "==== Waiting ${role} vLLM: ${host}:${port} ====" | tee -a "${MASTER_LOG}"
  for ((i=1; i<=rounds; i++)); do
    if check_vllm_service "${host}" "${port}"; then
      echo "${role} vLLM ready." | tee -a "${MASTER_LOG}"
      return 0
    fi
    echo "Waiting ${role} vLLM... (${i}/${rounds})" | tee -a "${MASTER_LOG}"
    sleep 10
  done
  echo "${role} vLLM not ready: ${host}:${port}" | tee -a "${MASTER_LOG}"
  return 1
}

wait_for_vllm_inference_ready() {
  local host="$1"
  local port="$2"
  local model_name="$3"
  local role="$4"
  local rounds="${5:-180}"
  echo "==== Waiting ${role} inference: ${host}:${port} model=${model_name} ====" | tee -a "${MASTER_LOG}"
  for ((i=1; i<=rounds; i++)); do
    if check_vllm_inference_ready "${host}" "${port}" "${model_name}"; then
      echo "${role} inference ready." | tee -a "${MASTER_LOG}"
      return 0
    fi
    echo "Waiting ${role} inference... (${i}/${rounds})" | tee -a "${MASTER_LOG}"
    sleep 5
  done
  echo "${role} inference not ready: ${host}:${port} model=${model_name}" | tee -a "${MASTER_LOG}"
  return 1
}

kill_local_service_on_port() {
  local port="$1"
  local pids=""
  if command -v lsof >/dev/null 2>&1; then
    pids=$(lsof -t -iTCP:"${port}" -sTCP:LISTEN 2>/dev/null || true)
  elif command -v fuser >/dev/null 2>&1; then
    pids=$(fuser -n tcp "${port}" 2>/dev/null || true)
  fi
  if [[ -z "${pids}" ]]; then
    return 0
  fi
  echo "Killing existing port ${port} listeners: ${pids}" | tee -a "${MASTER_LOG}"
  kill ${pids} >/dev/null 2>&1 || true
  sleep 3
  kill -9 ${pids} >/dev/null 2>&1 || true
  sleep 1
}

start_user_vllm() {
  local model_name="$1"
  local gpus="$2"
  local port="$3"
  conda activate "${VLLM_CONDA_ENV:-vllm}"
  kill_local_service_on_port "${port}"
  echo "Launching user vLLM: model=${model_name} gpus=${gpus} port=${port}" | tee -a "${MASTER_LOG}"
  bash "${PROJECT_ROOT}/scripts/scripts/launch_vllm.sh" "${gpus}" "${model_name}" "${port}" &
  USER_VLLM_PID=$!
  echo "USER_VLLM_PID=${USER_VLLM_PID}" | tee -a "${MASTER_LOG}"
}

cancel_agent_job() {
  if [[ -n "${AGENT_JOB_ID}" ]] && [[ "${AGENT_JOB_CANCELLED}" != "true" ]]; then
    echo "scancel agent job: ${AGENT_JOB_ID}" | tee -a "${MASTER_LOG}"
    scancel "${AGENT_JOB_ID}" >/dev/null 2>&1 || true
    AGENT_JOB_CANCELLED="true"
  fi
}

cleanup() {
  echo "==== Cleanup exp1 ====" | tee -a "${MASTER_LOG}"
  if [[ -n "${USER_VLLM_PID}" ]]; then
    kill "${USER_VLLM_PID}" >/dev/null 2>&1 || true
    wait "${USER_VLLM_PID}" 2>/dev/null || true
    USER_VLLM_PID=""
  fi
  cancel_agent_job
}
trap cleanup EXIT INT TERM

record_summary() {
  local phase="$1"
  local label="$2"
  local status="$3"
  local detail="$4"
  printf '%s\t%s\t%s\t%s\n' "${phase}" "${label}" "${status}" "${detail}" >> "${SUMMARY_FILE}"
}

run_tau_case() {
  local label="$1"
  local run_name="$2"
  shift 2
  local extra_args=("$@")
  local log_file="${SUMMARY_DIR}/${run_name}.run.log"
  local sim_path="${DATA_ROOT}/simulations/${run_name}.json"

  echo "[RUN] ${label} -> ${run_name}" | tee -a "${MASTER_LOG}"
  conda activate "${TAU2_CONDA_ENV:-tau2}"
  export VLLM_API_BASE_AGENT="http://${AGENT_HOST}:${AGENT_PORT}/v1"
  export VLLM_API_BASE_USER="http://${USER_HOST}:${USER_PORT}/v1"
  export FUNCTIONAL_MODEL="${FUNCTIONAL_MODEL}"

  local attempt=1
  local max_attempts=2
  while (( attempt <= max_attempts )); do
    echo "Run attempt ${attempt}/${max_attempts}: ${label}" | tee -a "${MASTER_LOG}" "${log_file}"
    if tau2 run \
      --domain "${DOMAIN}" \
      --task-split-name "${TASK_SPLIT_NAME}" \
      --num-trials "${NUM_TRIALS}" \
      --max-steps "${MAX_STEPS}" \
      --max-concurrency "${MAX_CONCURRENCY}" \
      --seed "${SEED}" \
      --agent-llm "${AGENT_MODEL_NAME}" \
      --user-llm "${USER_MODEL_NAME}" \
      --save-to "${run_name}" \
      "${extra_args[@]}" >> "${log_file}" 2>&1; then
      if [[ -f "${sim_path}" ]]; then
        record_summary "run" "${label}" "OK" "${sim_path}"
        echo "[RUN OK] ${label}" | tee -a "${MASTER_LOG}"
        LAST_SIM_PATH="${sim_path}"
        return 0
      fi
      echo "Run succeeded but simulation missing: ${sim_path}" | tee -a "${MASTER_LOG}"
    fi
    attempt=$((attempt + 1))
    if (( attempt <= max_attempts )); then
      sleep 10
    fi
  done

  RUN_FAIL_COUNT=$((RUN_FAIL_COUNT + 1))
  TOTAL_FAIL_COUNT=$((TOTAL_FAIL_COUNT + 1))
  record_summary "run" "${label}" "FAIL" "${log_file}"
  echo "[RUN FAIL] ${label}" | tee -a "${MASTER_LOG}"
  return 1
}

run_eval_case() {
  local label="$1"
  local sim_path="$2"
  local run_stem
  run_stem="$(basename "${sim_path}" .json)"
  local per_log="${SUMMARY_DIR}/${run_stem}.eval.log"
  local test_jsonl="${DATA_ROOT}/datas/eval_user_simulator/v4/${run_stem}/test.jsonl"
  local pred_file="${DATA_ROOT}/pred_results/${EVAL_LLM_NAME}/eval_user_simulator/v4/${run_stem}/test.pred"
  local result_dir="${PROJECT_ROOT}/user_simulator/evaluation/results/v4/${run_stem}"

  echo "[EVAL] ${label} -> ${sim_path}" | tee -a "${MASTER_LOG}"
  conda activate "${TAU2_CONDA_ENV:-tau2}"
  export VLLM_API_BASE_AGENT="http://${AGENT_HOST}:${AGENT_PORT}/v1"

  if [[ ! -f "${sim_path}" ]]; then
    EVAL_FAIL_COUNT=$((EVAL_FAIL_COUNT + 1))
    TOTAL_FAIL_COUNT=$((TOTAL_FAIL_COUNT + 1))
    record_summary "eval" "${label}" "FAIL" "missing_simulation:${sim_path}"
    return 1
  fi

  if ! python -m user_simulator.evaluation.v4.construct_eval_data \
    --simulation "${sim_path}" \
    --data-root "${DATA_ROOT}" >> "${per_log}" 2>&1; then
    EVAL_FAIL_COUNT=$((EVAL_FAIL_COUNT + 1))
    TOTAL_FAIL_COUNT=$((TOTAL_FAIL_COUNT + 1))
    record_summary "eval" "${label}" "FAIL" "construct_eval_data:${per_log}"
    return 1
  fi

  if ! python -m user_simulator.evaluation.v4.run_evaluation \
    --test-jsonl "${test_jsonl}" \
    --data-root "${DATA_ROOT}" \
    --eval-llm-name "${EVAL_LLM_NAME}" \
    --model "${EVAL_MODEL}" \
    --num-workers "${EVAL_NUM_WORKERS}" >> "${per_log}" 2>&1; then
    EVAL_FAIL_COUNT=$((EVAL_FAIL_COUNT + 1))
    TOTAL_FAIL_COUNT=$((TOTAL_FAIL_COUNT + 1))
    record_summary "eval" "${label}" "FAIL" "run_evaluation:${per_log}"
    return 1
  fi

  if [[ ! -f "${pred_file}" ]]; then
    EVAL_FAIL_COUNT=$((EVAL_FAIL_COUNT + 1))
    TOTAL_FAIL_COUNT=$((TOTAL_FAIL_COUNT + 1))
    record_summary "eval" "${label}" "FAIL" "missing_pred:${pred_file}"
    return 1
  fi

  local valid_count
  valid_count="$({
    python - <<'PY' "${pred_file}"
import json
import sys
ok = 0
with open(sys.argv[1], 'r', encoding='utf-8') as f:
    for line in f:
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except Exception:
            continue
        if row.get('success') is True and isinstance(row.get('text'), str) and row['text'].strip():
            ok += 1
print(ok)
PY
  } 2>/dev/null)"
  if [[ -z "${valid_count}" ]] || [[ "${valid_count}" == "0" ]]; then
    EVAL_FAIL_COUNT=$((EVAL_FAIL_COUNT + 1))
    TOTAL_FAIL_COUNT=$((TOTAL_FAIL_COUNT + 1))
    record_summary "eval" "${label}" "FAIL" "empty_pred:${pred_file}"
    return 1
  fi

  if ! python -m user_simulator.evaluation.v4.cal_metric \
    --test-jsonl "${test_jsonl}" \
    --pred "${pred_file}" \
    --output-dir "${result_dir}" >> "${per_log}" 2>&1; then
    EVAL_FAIL_COUNT=$((EVAL_FAIL_COUNT + 1))
    TOTAL_FAIL_COUNT=$((TOTAL_FAIL_COUNT + 1))
    record_summary "eval" "${label}" "FAIL" "cal_metric:${per_log}"
    return 1
  fi

  record_summary "eval" "${label}" "OK" "${result_dir}"
  echo "[EVAL OK] ${label}" | tee -a "${MASTER_LOG}"
  return 0
}

echo -e 'phase\tlabel\tstatus\tdetail' > "${SUMMARY_FILE}"
echo "BATCH=${BATCH_NAME}" | tee -a "${MASTER_LOG}"
echo "AGENT=${AGENT_MODEL_NAME}@${AGENT_HOST}:${AGENT_PORT}" | tee -a "${MASTER_LOG}"
echo "USER=${USER_MODEL_NAME}@${USER_HOST}:${USER_PORT}" | tee -a "${MASTER_LOG}"
echo "FUNCTIONAL_MODEL=${FUNCTIONAL_MODEL}" | tee -a "${MASTER_LOG}"

wait_for_vllm_ready "${AGENT_HOST}" "${AGENT_PORT}" "agent" 180 || exit 1
wait_for_vllm_inference_ready "${AGENT_HOST}" "${AGENT_PORT}" "${AGENT_MODEL_NAME}" "agent" 90 || exit 1

start_user_vllm "${USER_MODEL_NAME}" "${USER_GPUS}" "${USER_PORT}"
wait_for_vllm_ready "${USER_HOST}" "${USER_PORT}" "user" 180 || exit 1
wait_for_vllm_inference_ready "${USER_HOST}" "${USER_PORT}" "${USER_MODEL_NAME}" "user" 90 || exit 1

base_run="retail_base_qwen30b_user_qwen235b_agent_${RUN_TS}"
nc5_run="retail_nc5_qwen30b_user_qwen235b_agent_${RUN_TS}"
caps_run="retail_capsv3_qwen30b_user_qwen235b_agent_${RUN_TS}"

BASE_SIM=""
NC5_SIM=""
CAPS_SIM=""

if run_tau_case "base" "${base_run}" --user user_simulator; then
  BASE_SIM="${LAST_SIM_PATH}"
fi
if run_tau_case "nc5" "${nc5_run}" --user user_simulator --non-cooperative 5; then
  NC5_SIM="${LAST_SIM_PATH}"
fi
if run_tau_case "caps_v3" "${caps_run}" --user caps_v3; then
  CAPS_SIM="${LAST_SIM_PATH}"
fi

if [[ -n "${BASE_SIM}" ]]; then run_eval_case "base" "${BASE_SIM}" || true; fi
if [[ -n "${NC5_SIM}" ]]; then run_eval_case "nc5" "${NC5_SIM}" || true; fi
if [[ -n "${CAPS_SIM}" ]]; then run_eval_case "caps_v3" "${CAPS_SIM}" || true; fi

echo "RUN_FAIL_COUNT=${RUN_FAIL_COUNT}" | tee -a "${MASTER_LOG}"
echo "EVAL_FAIL_COUNT=${EVAL_FAIL_COUNT}" | tee -a "${MASTER_LOG}"
echo "TOTAL_FAIL_COUNT=${TOTAL_FAIL_COUNT}" | tee -a "${MASTER_LOG}"
echo "SUMMARY_FILE=${SUMMARY_FILE}" | tee -a "${MASTER_LOG}"

if (( TOTAL_FAIL_COUNT > 0 )); then
  exit 1
fi
exit 0
