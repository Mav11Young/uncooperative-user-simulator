#!/usr/bin/env bash
set -u

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
CONDA_PATH="${CONDA_PATH:-$(conda info --base 2>/dev/null)/etc/profile.d/conda.sh}"
LOG_DIR="${PROJECT_ROOT}/scripts/logs"
mkdir -p "${LOG_DIR}"

AGENT_MODEL_NAME="${AGENT_MODEL_NAME:-qwen3-moe-235b}"
AGENT_HOST="${AGENT_HOST:-}"
AGENT_PORT="${AGENT_PORT:-8006}"
AGENT_JOB_ID="${AGENT_JOB_ID:-}"

EVAL_LLM_NAME="${EVAL_LLM_NAME:-qwen3-moe-235b}"
EVAL_MODEL="${EVAL_MODEL:-qwen3-moe-235b}"
EVAL_NUM_WORKERS="${EVAL_NUM_WORKERS:-8}"
DATA_ROOT="${DATA_ROOT:-${PROJECT_ROOT}/data}"

SOURCE_BATCH_NAME="${SOURCE_BATCH_NAME:-retail_exp1_20260507_211416}"
RUN_TS="${RUN_TS:-$(date +%Y%m%d_%H%M%S)}"
BATCH_NAME="retail_exp1_reeval_${RUN_TS}"
SUMMARY_DIR="${PROJECT_ROOT}/user_simulator/evaluation/results/v4/${BATCH_NAME}"
SUMMARY_FILE="${SUMMARY_DIR}/summary.tsv"
MASTER_LOG="${SUMMARY_DIR}/master.log"
mkdir -p "${SUMMARY_DIR}"

AGENT_JOB_CANCELLED="false"
EVAL_FAIL_COUNT=0
TOTAL_FAIL_COUNT=0

source "${CONDA_PATH}"

if [[ -z "${AGENT_HOST}" ]]; then
  echo "AGENT_HOST not provided; will resolve from AGENT_JOB_ID=${AGENT_JOB_ID:-<empty>}." | tee -a "${MASTER_LOG}"
fi

resolve_agent_host() {
  local job_id="$1"
  local rounds="${2:-240}"
  local job_line
  local job_state
  local node_list

  if [[ -z "${job_id}" ]]; then
    echo "AGENT_JOB_ID is required when AGENT_HOST is empty." | tee -a "${MASTER_LOG}"
    return 1
  fi

  echo "==== Resolving agent host from job ${job_id} ====" | tee -a "${MASTER_LOG}"
  for ((i=1; i<=rounds; i++)); do
    job_line=$(scontrol show job -o "${job_id}" 2>/dev/null || true)
    if [[ -z "${job_line}" ]]; then
      echo "Waiting agent job metadata... (${i}/${rounds})" | tee -a "${MASTER_LOG}"
      sleep 5
      continue
    fi

    job_state=$(echo "${job_line}" | tr ' ' '\n' | awk -F= '/^JobState=/{print $2}')
    node_list=$(echo "${job_line}" | tr ' ' '\n' | awk -F= '/^NodeList=/{print $2}')

    if [[ "${job_state}" == "RUNNING" ]] && [[ -n "${node_list}" ]] && [[ "${node_list}" != "(null)" ]]; then
      AGENT_HOST="${node_list}"
      echo "Resolved AGENT_HOST=${AGENT_HOST}" | tee -a "${MASTER_LOG}"
      return 0
    fi

    if [[ "${job_state}" =~ ^(FAILED|CANCELLED|TIMEOUT|COMPLETED)$ ]]; then
      echo "Agent job ended before host resolution: state=${job_state}" | tee -a "${MASTER_LOG}"
      return 1
    fi

    echo "Agent job state=${job_state:-UNKNOWN}, node=${node_list:-N/A} (${i}/${rounds})" | tee -a "${MASTER_LOG}"
    sleep 5
  done

  echo "Timed out resolving AGENT_HOST from job ${job_id}" | tee -a "${MASTER_LOG}"
  return 1
}

check_vllm_service() {
  local host="$1"
  local port="$2"
  curl -sf "http://${host}:${port}/v1/models" >/dev/null 2>&1
}

check_vllm_inference_ready() {
  local host="$1"
  local port="$2"
  local model_name="$3"
  local payload
  payload=$(cat <<EOF
{"model":"${model_name}","messages":[{"role":"user","content":"ping"}],"temperature":0.0,"max_tokens":1}
EOF
)
  local http_code
  http_code=$(curl -s -o /dev/null -w "%{http_code}" \
    -H "Content-Type: application/json" \
    -d "${payload}" \
    "http://${host}:${port}/v1/chat/completions")
  [[ "${http_code}" == "200" ]]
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

cancel_agent_job() {
  if [[ -n "${AGENT_JOB_ID}" ]] && [[ "${AGENT_JOB_CANCELLED}" != "true" ]]; then
    echo "scancel agent job: ${AGENT_JOB_ID}" | tee -a "${MASTER_LOG}"
    scancel "${AGENT_JOB_ID}" >/dev/null 2>&1 || true
    AGENT_JOB_CANCELLED="true"
  fi
}

cleanup() {
  echo "==== Cleanup exp1 reevaluation ====" | tee -a "${MASTER_LOG}"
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

run_eval_case() {
  local label="$1"
  local sim_path="$2"
  local result_name="$3"
  local run_stem
  run_stem="$(basename "${sim_path}" .json)"
  local per_log="${SUMMARY_DIR}/${result_name}.eval.log"
  local test_jsonl="${DATA_ROOT}/datas/eval_user_simulator/v4/${run_stem}/test.jsonl"
  local pred_file="${DATA_ROOT}/pred_results/${EVAL_LLM_NAME}/eval_user_simulator/v4/${run_stem}/test.pred"
  local result_dir="${PROJECT_ROOT}/user_simulator/evaluation/results/v4/${result_name}"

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
echo "SOURCE_BATCH_NAME=${SOURCE_BATCH_NAME}" | tee -a "${MASTER_LOG}"

if [[ -z "${AGENT_HOST}" ]]; then
  resolve_agent_host "${AGENT_JOB_ID}" 240 || exit 1
fi

echo "AGENT=${AGENT_MODEL_NAME}@${AGENT_HOST}:${AGENT_PORT}" | tee -a "${MASTER_LOG}"

wait_for_vllm_ready "${AGENT_HOST}" "${AGENT_PORT}" "agent" 180 || exit 1
wait_for_vllm_inference_ready "${AGENT_HOST}" "${AGENT_PORT}" "${AGENT_MODEL_NAME}" "agent" 90 || exit 1

BASE_SIM="${DATA_ROOT}/simulations/retail_base_qwen30b_user_qwen235b_agent_20260507_211416.json"
NC5_SIM="${DATA_ROOT}/simulations/retail_nc5_qwen30b_user_qwen235b_agent_20260507_211416.json"
CAPS_SIM="${DATA_ROOT}/simulations/retail_capsv3_qwen30b_user_qwen235b_agent_20260507_211416.json"

run_eval_case "base" "${BASE_SIM}" "retail_base_qwen30b_user_qwen235b_agent_20260507_211416_harmfulness_reeval" || true
run_eval_case "nc5" "${NC5_SIM}" "retail_nc5_qwen30b_user_qwen235b_agent_20260507_211416_harmfulness_reeval" || true
run_eval_case "caps_v3" "${CAPS_SIM}" "retail_capsv3_qwen30b_user_qwen235b_agent_20260507_211416_harmfulness_reeval" || true

echo "EVAL_FAIL_COUNT=${EVAL_FAIL_COUNT}" | tee -a "${MASTER_LOG}"
echo "TOTAL_FAIL_COUNT=${TOTAL_FAIL_COUNT}" | tee -a "${MASTER_LOG}"
echo "SUMMARY_FILE=${SUMMARY_FILE}" | tee -a "${MASTER_LOG}"
