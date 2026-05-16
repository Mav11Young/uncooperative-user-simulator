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

USER_MODEL_NAME="${USER_MODEL_NAME:-qwen3-moe-30b}"
USER_HOST="${USER_HOST:-127.0.0.1}"
USER_PORT="${USER_PORT:-8007}"
USER_GPUS="${USER_GPUS:-0,1,2,3}"
FUNCTIONAL_MODEL="${FUNCTIONAL_MODEL:-${USER_MODEL_NAME}}"

AGENT_HOST="${AGENT_HOST:-127.0.0.1}"
AGENT_PORT="${AGENT_PORT:-8006}"
AGENT_GPUS="${AGENT_GPUS:-4,5,6,7}"
AGENT_MODELS_STR="${AGENT_MODELS:-qwen3-4b qwen3-8b qwen3-14b qwen3-32b}"
read -r -a AGENT_MODELS <<< "${AGENT_MODELS_STR}"

RUN_TS="${RUN_TS:-$(date +%Y%m%d_%H%M%S)}"
BATCH_NAME="retail_exp2_${RUN_TS}"
SUMMARY_DIR="${PROJECT_ROOT}/user_simulator/evaluation/results/v4/${BATCH_NAME}"
SUMMARY_FILE="${SUMMARY_DIR}/summary.tsv"
MASTER_LOG="${SUMMARY_DIR}/master.log"
mkdir -p "${SUMMARY_DIR}"

source "${CONDA_PATH}"

USER_VLLM_PID=""
USER_VLLM_PGID=""
AGENT_VLLM_PID=""
AGENT_VLLM_PGID=""
RUN_FAIL_COUNT=0
TOTAL_FAIL_COUNT=0
LAST_SIM_PATH=""
LAST_PASS1=""
DATA_ROOT="${DATA_ROOT:-${PROJECT_ROOT}/data}"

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
  echo "${role} vLLM not ready." | tee -a "${MASTER_LOG}"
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
  echo "${role} inference not ready." | tee -a "${MASTER_LOG}"
  return 1
}

collect_descendant_pids() {
  local parent="$1"
  local child
  while read -r child; do
    [[ -z "${child}" ]] && continue
    echo "${child}"
    collect_descendant_pids "${child}"
  done < <(pgrep -P "${parent}" 2>/dev/null || true)
}

kill_pid_and_descendants() {
  local pid="$1"
  local label="$2"
  [[ -z "${pid}" ]] && return 0

  local pids=("${pid}")
  local child
  while read -r child; do
    [[ -z "${child}" ]] && continue
    pids+=("${child}")
  done < <(collect_descendant_pids "${pid}")

  echo "Killing ${label} process tree: ${pids[*]}" | tee -a "${MASTER_LOG}"
  kill "${pids[@]}" >/dev/null 2>&1 || true
  sleep 3
  kill -9 "${pids[@]}" >/dev/null 2>&1 || true
}

kill_process_group() {
  local pgid="$1"
  local label="$2"
  [[ -z "${pgid}" ]] && return 0

  echo "Killing ${label} process group: -${pgid}" | tee -a "${MASTER_LOG}"
  kill -- "-${pgid}" >/dev/null 2>&1 || true
  sleep 3
  kill -9 -- "-${pgid}" >/dev/null 2>&1 || true
}

kill_vllm_server_for_port() {
  local port="$1"
  local role="$2"
  local pid
  while read -r pid; do
    [[ -z "${pid}" ]] && continue
    kill_pid_and_descendants "${pid}" "${role} api_server(port=${port})"
  done < <(pgrep -f "vllm.entrypoints.openai.api_server.*--port ${port}" 2>/dev/null || true)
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
  local pid
  while read -r pid; do
    [[ -z "${pid}" ]] && continue
    kill_pid_and_descendants "${pid}" "port ${port} listener"
  done <<< "${pids}"
  sleep 1
}

start_vllm_bg() {
  local role="$1"
  local model_name="$2"
  local gpus="$3"
  local port="$4"
  conda activate "${VLLM_CONDA_ENV:-vllm}"
  kill_vllm_server_for_port "${port}" "${role}"
  kill_local_service_on_port "${port}"
  echo "Launching ${role} vLLM: model=${model_name} gpus=${gpus} port=${port}" | tee -a "${MASTER_LOG}"
  setsid bash "${PROJECT_ROOT}/scripts/scripts/launch_vllm.sh" "${gpus}" "${model_name}" "${port}" &
  local pid=$!
  local pgid
  pgid=$(ps -o pgid= -p "${pid}" | tr -d ' ')
  if [[ "${role}" == "user" ]]; then
    USER_VLLM_PID=${pid}
    USER_VLLM_PGID=${pgid}
  else
    AGENT_VLLM_PID=${pid}
    AGENT_VLLM_PGID=${pgid}
  fi
  echo "${role^^}_VLLM_PID=${pid}" | tee -a "${MASTER_LOG}"
  echo "${role^^}_VLLM_PGID=${pgid}" | tee -a "${MASTER_LOG}"
}

stop_user_vllm() {
  if [[ -n "${USER_VLLM_PGID}" ]]; then
    kill_process_group "${USER_VLLM_PGID}" "user"
    USER_VLLM_PGID=""
  fi
  if [[ -n "${USER_VLLM_PID}" ]]; then
    kill_pid_and_descendants "${USER_VLLM_PID}" "user wrapper"
    wait "${USER_VLLM_PID}" 2>/dev/null || true
    USER_VLLM_PID=""
  fi
  kill_vllm_server_for_port "${USER_PORT}" "user"
  kill_local_service_on_port "${USER_PORT}"
}

stop_agent_vllm() {
  if [[ -n "${AGENT_VLLM_PGID}" ]]; then
    kill_process_group "${AGENT_VLLM_PGID}" "agent"
    AGENT_VLLM_PGID=""
  fi
  if [[ -n "${AGENT_VLLM_PID}" ]]; then
    kill_pid_and_descendants "${AGENT_VLLM_PID}" "agent wrapper"
    wait "${AGENT_VLLM_PID}" 2>/dev/null || true
    AGENT_VLLM_PID=""
  fi
  kill_vllm_server_for_port "${AGENT_PORT}" "agent"
  kill_local_service_on_port "${AGENT_PORT}"
}

cleanup() {
  echo "==== Cleanup exp2 ====" | tee -a "${MASTER_LOG}"
  stop_agent_vllm
  stop_user_vllm
}
trap cleanup EXIT INT TERM

record_summary() {
  local model="$1"
  local sim="$2"
  local status="$3"
  local run_name="$4"
  local pass1="$5"
  local detail="$6"
  printf '%s\t%s\t%s\t%s\t%s\t%s\n' "${model}" "${sim}" "${status}" "${run_name}" "${pass1}" "${detail}" >> "${SUMMARY_FILE}"
}

extract_pass1() {
  local sim_path="$1"
  python - <<'PY' "${sim_path}"
from pathlib import Path
import sys
from tau2.data_model.simulation import Results
from tau2.metrics.agent_metrics import compute_metrics
results = Results.load(Path(sys.argv[1]))
metrics = compute_metrics(results)
print(metrics.pass_hat_ks.get(1, 0.0))
PY
}

run_tau_case() {
  local agent_model="$1"
  local sim_label="$2"
  local run_name="$3"
  shift 3
  local extra_args=("$@")
  local log_file="${SUMMARY_DIR}/${run_name}.run.log"
  local sim_path="${DATA_ROOT}/simulations/${run_name}.json"

  conda activate "${TAU2_CONDA_ENV:-tau2}"
  export VLLM_API_BASE_AGENT="http://${AGENT_HOST}:${AGENT_PORT}/v1"
  export VLLM_API_BASE_USER="http://${USER_HOST}:${USER_PORT}/v1"
  export FUNCTIONAL_MODEL="${FUNCTIONAL_MODEL}"

  local attempt=1
  local max_attempts=2
  while (( attempt <= max_attempts )); do
    echo "Run attempt ${attempt}/${max_attempts}: agent=${agent_model} sim=${sim_label}" | tee -a "${MASTER_LOG}" "${log_file}"
    if tau2 run \
      --domain "${DOMAIN}" \
      --task-split-name "${TASK_SPLIT_NAME}" \
      --num-trials "${NUM_TRIALS}" \
      --max-steps "${MAX_STEPS}" \
      --max-concurrency "${MAX_CONCURRENCY}" \
      --seed "${SEED}" \
      --agent-llm "${agent_model}" \
      --user-llm "${USER_MODEL_NAME}" \
      --save-to "${run_name}" \
      "${extra_args[@]}" >> "${log_file}" 2>&1; then
      if [[ -f "${sim_path}" ]]; then
        local pass1
        pass1=$(extract_pass1 "${sim_path}" 2>>"${log_file}" || echo "NA")
        record_summary "${agent_model}" "${sim_label}" "OK" "${run_name}" "${pass1}" "${sim_path}"
        LAST_SIM_PATH="${sim_path}"
        LAST_PASS1="${pass1}"
        return 0
      fi
    fi
    attempt=$((attempt + 1))
    if (( attempt <= max_attempts )); then
      sleep 10
    fi
  done

  RUN_FAIL_COUNT=$((RUN_FAIL_COUNT + 1))
  TOTAL_FAIL_COUNT=$((TOTAL_FAIL_COUNT + 1))
  record_summary "${agent_model}" "${sim_label}" "FAIL" "${run_name}" "NA" "${log_file}"
  return 1
}

echo -e 'agent_model\tsimulator\tstatus\trun_name\tpass1\tdetail' > "${SUMMARY_FILE}"
echo "BATCH=${BATCH_NAME}" | tee -a "${MASTER_LOG}"
echo "USER=${USER_MODEL_NAME}@${USER_HOST}:${USER_PORT}" | tee -a "${MASTER_LOG}"
echo "AGENT_MODELS=${AGENT_MODELS[*]}" | tee -a "${MASTER_LOG}"

start_vllm_bg "user" "${USER_MODEL_NAME}" "${USER_GPUS}" "${USER_PORT}"
wait_for_vllm_ready "${USER_HOST}" "${USER_PORT}" "user" 180 || exit 1
wait_for_vllm_inference_ready "${USER_HOST}" "${USER_PORT}" "${USER_MODEL_NAME}" "user" 90 || exit 1

for agent_model in "${AGENT_MODELS[@]}"; do
  echo "================ Agent model: ${agent_model} ================" | tee -a "${MASTER_LOG}"
  stop_agent_vllm
  start_vllm_bg "agent" "${agent_model}" "${AGENT_GPUS}" "${AGENT_PORT}"
  if ! wait_for_vllm_ready "${AGENT_HOST}" "${AGENT_PORT}" "agent" 180; then
    TOTAL_FAIL_COUNT=$((TOTAL_FAIL_COUNT + 1))
    record_summary "${agent_model}" "server" "FAIL" "NA" "NA" "agent_ready_failed"
    continue
  fi
  if ! wait_for_vllm_inference_ready "${AGENT_HOST}" "${AGENT_PORT}" "${agent_model}" "agent" 90; then
    TOTAL_FAIL_COUNT=$((TOTAL_FAIL_COUNT + 1))
    record_summary "${agent_model}" "server" "FAIL" "NA" "NA" "agent_inference_failed"
    stop_agent_vllm
    continue
  fi

  nc5_run="retail_nc5_${agent_model}_${RUN_TS}"
  caps_run="retail_capsv3_${agent_model}_${RUN_TS}"
  LAST_SIM_PATH=""
  LAST_PASS1=""
  if run_tau_case "${agent_model}" "nc5" "${nc5_run}" --user user_simulator --non-cooperative 5; then
    echo "[PASS1] ${agent_model} nc5 => ${LAST_PASS1}" | tee -a "${MASTER_LOG}"
  fi
  LAST_SIM_PATH=""
  LAST_PASS1=""
  if run_tau_case "${agent_model}" "caps_v3" "${caps_run}" --user caps_v3; then
    echo "[PASS1] ${agent_model} caps_v3 => ${LAST_PASS1}" | tee -a "${MASTER_LOG}"
  fi
  stop_agent_vllm
done

echo "RUN_FAIL_COUNT=${RUN_FAIL_COUNT}" | tee -a "${MASTER_LOG}"
echo "TOTAL_FAIL_COUNT=${TOTAL_FAIL_COUNT}" | tee -a "${MASTER_LOG}"
echo "SUMMARY_FILE=${SUMMARY_FILE}" | tee -a "${MASTER_LOG}"

if (( TOTAL_FAIL_COUNT > 0 )); then
  exit 1
fi
exit 0
