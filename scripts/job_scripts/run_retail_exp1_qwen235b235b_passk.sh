#!/usr/bin/env bash
set -u

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
CONDA_PATH="${CONDA_PATH:-$(conda info --base 2>/dev/null)/etc/profile.d/conda.sh}"
GET_MODEL_PATH_SCRIPT="${PROJECT_ROOT}/scripts/scripts/get_model_path.sh"

DOMAIN="${DOMAIN:-retail}"
TASK_SPLIT_NAME="${TASK_SPLIT_NAME:-base}"
NUM_TRIALS="${NUM_TRIALS:-3}"
MAX_STEPS="${MAX_STEPS:-30}"
SEED="${SEED:-42}"
MAX_CONCURRENCY="${MAX_CONCURRENCY:-1}"
RUN_CAPS_ALL_HIGH="${RUN_CAPS_ALL_HIGH:-1}"
RUN_BASE="${RUN_BASE:-1}"
RUN_NC5="${RUN_NC5:-1}"
RUN_CAPS="${RUN_CAPS:-1}"

AGENT_MODEL_NAME="${AGENT_MODEL_NAME:-qwen3-moe-235b}"
AGENT_HOST="${AGENT_HOST:-}"
AGENT_PORT="${AGENT_PORT:-8006}"
AGENT_JOB_ID="${AGENT_JOB_ID:-}"

USER_MODEL_NAME="${USER_MODEL_NAME:-qwen3-moe-235b}"
USER_HOST="${USER_HOST:-}"
USER_PORT="${USER_PORT:-8006}"
USER_JOB_ID="${USER_JOB_ID:-}"
FUNCTIONAL_MODEL="${FUNCTIONAL_MODEL:-${USER_MODEL_NAME}}"

DATA_ROOT="${DATA_ROOT:-${PROJECT_ROOT}/data}"
RUN_TS="${RUN_TS:-$(date +%Y%m%d_%H%M%S)}"
BATCH_NAME="retail_exp1_qwen235b_user235b_agent_passk_${RUN_TS}"
RESULT_DIR="${PROJECT_ROOT}/user_simulator/evaluation/results/v4/${BATCH_NAME}"
SUMMARY_TSV="${RESULT_DIR}/summary.tsv"
SUMMARY_JSON="${RESULT_DIR}/summary.json"
SUMMARY_XLSX="${RESULT_DIR}/${BATCH_NAME}.xlsx"
MASTER_LOG="${RESULT_DIR}/master.log"

AGENT_JOB_CANCELLED="false"
USER_JOB_CANCELLED="false"
RUN_FAIL_COUNT=0
TOTAL_FAIL_COUNT=0
LAST_SIM_PATH=""

mkdir -p "${RESULT_DIR}"
source "${CONDA_PATH}"

if [[ -z "${AGENT_HOST}" ]] || [[ -z "${USER_HOST}" ]]; then
  echo "AGENT_HOST or USER_HOST not provided; will resolve from job IDs." | tee -a "${MASTER_LOG}"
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
  local job_id="${5:-}"
  echo "==== Waiting ${role} vLLM: ${host}:${port} ====" | tee -a "${MASTER_LOG}"
  for ((i=1; i<=rounds; i++)); do
    if check_vllm_service "${host}" "${port}"; then
      echo "${role} vLLM ready." | tee -a "${MASTER_LOG}"
      return 0
    fi
    if [[ -n "${job_id}" ]]; then
      local job_line
      local job_state
      job_line=$(scontrol show job -o "${job_id}" 2>/dev/null || true)
      job_state=$(echo "${job_line}" | tr ' ' '\n' | awk -F= '/^JobState=/{print $2}')
      if [[ "${job_state}" =~ ^(FAILED|CANCELLED|TIMEOUT|COMPLETED)$ ]]; then
        echo "${role} vLLM job ended while waiting for service: state=${job_state}" | tee -a "${MASTER_LOG}"
        return 1
      fi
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

resolve_job_host() {
  local job_id="$1"
  local role="$2"
  local rounds="${3:-240}"
  local job_line
  local job_state
  local node_list
  echo "==== Resolving ${role} host from job ${job_id} ====" >> "${MASTER_LOG}"
  for ((i=1; i<=rounds; i++)); do
    job_line=$(scontrol show job -o "${job_id}" 2>/dev/null || true)
    if [[ -z "${job_line}" ]]; then
      echo "Waiting ${role} job metadata... (${i}/${rounds})" >> "${MASTER_LOG}"
      sleep 5
      continue
    fi
    job_state=$(echo "${job_line}" | tr ' ' '\n' | awk -F= '/^JobState=/{print $2}')
    node_list=$(echo "${job_line}" | tr ' ' '\n' | awk -F= '/^NodeList=/{print $2}')
    if [[ "${job_state}" == "RUNNING" ]] && [[ -n "${node_list}" ]] && [[ "${node_list}" != "(null)" ]]; then
      echo "${node_list}"
      return 0
    fi
    if [[ "${job_state}" =~ ^(FAILED|CANCELLED|TIMEOUT|COMPLETED)$ ]]; then
      echo "${role} job ended before host resolution: state=${job_state}" >> "${MASTER_LOG}"
      return 1
    fi
    echo "${role} job state=${job_state:-UNKNOWN}, node=${node_list:-N/A} (${i}/${rounds})" >> "${MASTER_LOG}"
    sleep 5
  done
  echo "Timed out resolving ${role} host from job ${job_id}" >> "${MASTER_LOG}"
  return 1
}

cancel_agent_job() {
  if [[ -n "${AGENT_JOB_ID}" ]] && [[ "${AGENT_JOB_CANCELLED}" != "true" ]]; then
    echo "scancel agent job: ${AGENT_JOB_ID}" | tee -a "${MASTER_LOG}"
    scancel "${AGENT_JOB_ID}" >/dev/null 2>&1 || true
    AGENT_JOB_CANCELLED="true"
  fi
}

cancel_user_job() {
  if [[ -n "${USER_JOB_ID}" ]] && [[ "${USER_JOB_CANCELLED}" != "true" ]]; then
    echo "scancel user job: ${USER_JOB_ID}" | tee -a "${MASTER_LOG}"
    scancel "${USER_JOB_ID}" >/dev/null 2>&1 || true
    USER_JOB_CANCELLED="true"
  fi
}

cleanup() {
  echo "==== Cleanup pass-k exp1 ====" | tee -a "${MASTER_LOG}"
  if [[ -n "${AGENT_JOB_ID}" ]] && [[ -n "${USER_JOB_ID}" ]] && [[ "${AGENT_JOB_ID}" == "${USER_JOB_ID}" ]]; then
    if [[ "${AGENT_JOB_CANCELLED}" != "true" ]] && [[ "${USER_JOB_CANCELLED}" != "true" ]]; then
      echo "scancel shared job: ${AGENT_JOB_ID}" | tee -a "${MASTER_LOG}"
      scancel "${AGENT_JOB_ID}" >/dev/null 2>&1 || true
      AGENT_JOB_CANCELLED="true"
      USER_JOB_CANCELLED="true"
    fi
  else
    cancel_agent_job
    cancel_user_job
  fi
}
trap cleanup EXIT INT TERM

record_summary() {
  local phase="$1"
  local label="$2"
  local status="$3"
  local detail="$4"
  printf '%s\t%s\t%s\t%s\n' "${phase}" "${label}" "${status}" "${detail}" >> "${SUMMARY_TSV}"
}

run_tau_case() {
  local label="$1"
  local run_name="$2"
  shift 2
  local extra_args=("$@")
  local log_file="${RESULT_DIR}/${run_name}.run.log"
  local sim_path="${DATA_ROOT}/simulations/${run_name}.json"

  echo "[RUN] ${label} -> ${run_name}" | tee -a "${MASTER_LOG}"
  conda activate "${TAU2_CONDA_ENV:-tau2}"
  export VLLM_API_BASE_AGENT="http://${AGENT_HOST}:${AGENT_PORT}/v1"
  export VLLM_API_BASE_USER="http://${USER_HOST}:${USER_PORT}/v1"
  export FUNCTIONAL_MODEL="${FUNCTIONAL_MODEL}"
  export USER_MODEL_NAME="${USER_MODEL_NAME}"
  export AGENT_MODEL_NAME="${AGENT_MODEL_NAME}"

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

summarize_passk_metrics() {
  local sim_json="$1"
  local simulator="$2"
  python - <<'PY' "${sim_json}" "${simulator}" "${SUMMARY_JSON}" "${MASTER_LOG}"
import json
import statistics
import sys
from pathlib import Path

from tau2.data_model.simulation import Results
from tau2.metrics.agent_metrics import compute_metrics

sim_path = Path(sys.argv[1])
simulator = sys.argv[2]
summary_path = Path(sys.argv[3])
master_log = Path(sys.argv[4])

results = Results.load(sim_path)
metrics = compute_metrics(results)

with sim_path.open("r", encoding="utf-8") as f:
    raw = json.load(f)

rows = []
for sim in raw["simulations"]:
    reward = float(sim.get("reward_info", {}).get("reward", 0.0))
    success = 1 if reward == 1.0 else 0
    agent_cost = float(sim.get("agent_cost", 0.0) or 0.0)
    user_cost = float(sim.get("user_cost", 0.0) or 0.0)
    total_cost = agent_cost + user_cost
    turn_count = len(sim.get("messages", [])) // 2 if sim.get("messages") else 0
    rows.append({
        "simulator": simulator,
        "detail": {
            "task_id": sim.get("task_id"),
            "trial": sim.get("trial"),
            "reward": reward,
            "success": success,
            "termination_reason": sim.get("termination_reason"),
            "duration": float(sim.get("duration", 0.0) or 0.0),
            "agent_cost": agent_cost,
            "user_cost": user_cost,
            "total_cost": total_cost,
            "turn_count": turn_count,
            "simulation_id": sim.get("id"),
            "timestamp": sim.get("timestamp"),
        },
    })

if rows:
    durations = [r["detail"]["duration"] for r in rows]
    agent_costs = [r["detail"]["agent_cost"] for r in rows]
    user_costs = [r["detail"]["user_cost"] for r in rows]
    total_costs = [r["detail"]["total_cost"] for r in rows]
    turns = [r["detail"]["turn_count"] for r in rows]
    rewards = [r["detail"]["reward"] for r in rows]
    successes = [r["detail"]["success"] for r in rows]
    aggregate = {
        "num_tasks": len({(r['detail']['task_id'], r['detail']['trial']) for r in rows}),
        "success_count": int(sum(successes)),
        "success_rate": float(sum(successes) / len(rows)),
        "pass_1": float(metrics.pass_hat_ks.get(1, 0.0)),
        "pass_2": float(metrics.pass_hat_ks.get(2, 0.0)),
        "pass_3": float(metrics.pass_hat_ks.get(3, 0.0)),
        "avg_reward": float(statistics.mean(rewards)),
        "avg_agent_cost": float(statistics.mean(agent_costs)),
        "avg_user_cost": float(statistics.mean(user_costs)),
        "avg_total_cost": float(statistics.mean(total_costs)),
        "avg_duration_seconds": float(statistics.mean(durations)),
        "avg_turns": float(statistics.mean(turns)),
    }
else:
    aggregate = {
        "num_tasks": 0,
        "success_count": 0,
        "success_rate": 0.0,
        "pass_1": 0.0,
        "pass_2": 0.0,
        "pass_3": 0.0,
        "avg_reward": 0.0,
        "avg_agent_cost": 0.0,
        "avg_user_cost": 0.0,
        "avg_total_cost": 0.0,
        "avg_duration_seconds": 0.0,
        "avg_turns": 0.0,
    }

for row in rows:
    row["aggregate"] = aggregate

existing = []
if summary_path.exists():
    with summary_path.open("r", encoding="utf-8") as f:
        existing = json.load(f)
existing.extend(rows)
with summary_path.open("w", encoding="utf-8") as f:
    json.dump(existing, f, ensure_ascii=False, indent=2)

with master_log.open("a", encoding="utf-8") as f:
    f.write(
        "PASSK_SUMMARY "
        f"{simulator}: pass1={aggregate['pass_1']:.6f} "
        f"pass2={aggregate['pass_2']:.6f} "
        f"pass3={aggregate['pass_3']:.6f} "
        f"avg_reward={aggregate['avg_reward']:.6f}\n"
    )
PY
}

build_excel_report() {
  conda activate "${TAU2_CONDA_ENV:-tau2}"
  python "${PROJECT_ROOT}/scripts/analysis/build_passk_excel.py" \
    --summary-json "${SUMMARY_JSON}" \
    --output-xlsx "${SUMMARY_XLSX}" \
    --batch-name "${BATCH_NAME}"
}

echo -e 'phase\tlabel\tstatus\tdetail' > "${SUMMARY_TSV}"
echo "[]" > "${SUMMARY_JSON}"
echo "BATCH=${BATCH_NAME}" | tee -a "${MASTER_LOG}"

if [[ -z "${AGENT_HOST}" ]]; then
  AGENT_HOST="$(resolve_job_host "${AGENT_JOB_ID}" "agent" 240)" || exit 1
fi
if [[ -z "${USER_HOST}" ]]; then
  USER_HOST="$(resolve_job_host "${USER_JOB_ID}" "user" 240)" || exit 1
fi

echo "AGENT=${AGENT_MODEL_NAME}@${AGENT_HOST}:${AGENT_PORT}" | tee -a "${MASTER_LOG}"
echo "USER=${USER_MODEL_NAME}@${USER_HOST}:${USER_PORT}" | tee -a "${MASTER_LOG}"
echo "FUNCTIONAL_MODEL=${FUNCTIONAL_MODEL}" | tee -a "${MASTER_LOG}"
echo "NUM_TRIALS=${NUM_TRIALS}" | tee -a "${MASTER_LOG}"

wait_for_vllm_ready "${AGENT_HOST}" "${AGENT_PORT}" "agent" 180 "${AGENT_JOB_ID}" || exit 1
wait_for_vllm_inference_ready "${AGENT_HOST}" "${AGENT_PORT}" "${AGENT_MODEL_NAME}" "agent" 90 || exit 1
wait_for_vllm_ready "${USER_HOST}" "${USER_PORT}" "user" 180 "${USER_JOB_ID}" || exit 1
wait_for_vllm_inference_ready "${USER_HOST}" "${USER_PORT}" "${USER_MODEL_NAME}" "user" 90 || exit 1

base_run="retail_base_qwen235b_user_qwen235b_agent_passk_${RUN_TS}"
nc5_run="retail_nc5_qwen235b_user_qwen235b_agent_passk_${RUN_TS}"
caps_run="retail_capsv3_qwen235b_user_qwen235b_agent_passk_${RUN_TS}"
caps_all_high_run="retail_capsv3_allhigh_qwen235b_user_qwen235b_agent_${RUN_TS}"

BASE_SIM=""
NC5_SIM=""
CAPS_SIM=""
CAPS_ALL_HIGH_SIM=""

if [[ "${RUN_CAPS_ALL_HIGH}" == "1" ]] && run_tau_case \
  "caps_v3_all_high" \
  "${caps_all_high_run}" \
  --user caps_v3 \
  --num-trials 1 \
  --caps-alpha 1 \
  --caps-tau 1 \
  --caps-gamma 1 \
  --caps-sigma 1; then
  CAPS_ALL_HIGH_SIM="${LAST_SIM_PATH}"
  summarize_passk_metrics "${CAPS_ALL_HIGH_SIM}" "caps_v3_all_high"
fi

if [[ "${RUN_BASE}" == "1" ]] && run_tau_case "base" "${base_run}" --user user_simulator; then
  BASE_SIM="${LAST_SIM_PATH}"
  summarize_passk_metrics "${BASE_SIM}" "base"
fi
if [[ "${RUN_NC5}" == "1" ]] && run_tau_case "nc5" "${nc5_run}" --user user_simulator --non-cooperative 5; then
  NC5_SIM="${LAST_SIM_PATH}"
  summarize_passk_metrics "${NC5_SIM}" "nc5"
fi
if [[ "${RUN_CAPS}" == "1" ]] && run_tau_case "caps_v3" "${caps_run}" --user caps_v3; then
  CAPS_SIM="${LAST_SIM_PATH}"
  summarize_passk_metrics "${CAPS_SIM}" "caps_v3"
fi

build_excel_report

echo "RUN_FAIL_COUNT=${RUN_FAIL_COUNT}" | tee -a "${MASTER_LOG}"
echo "TOTAL_FAIL_COUNT=${TOTAL_FAIL_COUNT}" | tee -a "${MASTER_LOG}"
echo "SUMMARY_TSV=${SUMMARY_TSV}" | tee -a "${MASTER_LOG}"
echo "SUMMARY_JSON=${SUMMARY_JSON}" | tee -a "${MASTER_LOG}"
echo "SUMMARY_XLSX=${SUMMARY_XLSX}" | tee -a "${MASTER_LOG}"

if (( TOTAL_FAIL_COUNT > 0 )); then
  exit 1
fi
exit 0


