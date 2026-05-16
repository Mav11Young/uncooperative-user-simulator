#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
CONDA_PATH="${CONDA_PATH:-$(conda info --base 2>/dev/null)/etc/profile.d/conda.sh}"

DOMAIN="${DOMAIN:-retail}"
TASK_SPLIT_NAME="${TASK_SPLIT_NAME:-base}"
NUM_TRIALS="${NUM_TRIALS:-1}"
MAX_STEPS="${MAX_STEPS:-50}"
SEED="${SEED:-42}"
MAX_CONCURRENCY="${MAX_CONCURRENCY:-32}"
MODEL_NAME="${MODEL_NAME:-openai/deepseek-v3.2}"
AGENT_MODEL_NAME="${AGENT_MODEL_NAME:-${MODEL_NAME}}"
USER_MODEL_NAME="${USER_MODEL_NAME:-${MODEL_NAME}}"
FUNCTIONAL_MODEL="${FUNCTIONAL_MODEL:-${MODEL_NAME}}"
MAX_TOKENS="${MAX_TOKENS:-16384}"
TAU2_FUNCTIONAL_JSON_MAX_TOKENS="${TAU2_FUNCTIONAL_JSON_MAX_TOKENS:-${MAX_TOKENS}}"
TAU2_FUNCTIONAL_JSON_DISABLE_RESPONSE_FORMAT="${TAU2_FUNCTIONAL_JSON_DISABLE_RESPONSE_FORMAT:-0}"
OPENAI_API_BASE="${OPENAI_API_BASE:-https://ark.cn-beijing.volces.com/api/coding/v3}"

RUN_TS="${RUN_TS:-$(date +%Y%m%d_%H%M%S)}"
BATCH_NAME="retail_capsv3_deepseek_v32_once_${RUN_TS}"
RESULT_DIR="${PROJECT_ROOT}/user_simulator/evaluation/results/v4/${BATCH_NAME}"
SUMMARY_JSON="${RESULT_DIR}/summary.json"
SUMMARY_TSV="${RESULT_DIR}/summary.tsv"
SUMMARY_XLSX="${RESULT_DIR}/${BATCH_NAME}.xlsx"
MASTER_LOG="${RESULT_DIR}/master.log"
RUN_NAME="${BATCH_NAME}"
SIM_JSON="${PROJECT_ROOT}/data/simulations/${RUN_NAME}.json"
RUN_LOG="${RESULT_DIR}/${RUN_NAME}.run.log"

mkdir -p "${RESULT_DIR}"
: > "${MASTER_LOG}"
echo -e "phase\tlabel\tstatus\tdetail" > "${SUMMARY_TSV}"
echo "[]" > "${SUMMARY_JSON}"

source "${CONDA_PATH}"
conda activate "${TAU2_CONDA_ENV:-tau2}"
export PYTHONPATH="${PROJECT_ROOT}:${PYTHONPATH:-}"

if [[ -z "${OPENAI_API_KEY:-}" ]]; then
  echo "OPENAI_API_KEY is not set" | tee -a "${MASTER_LOG}"
  exit 1
fi

export OPENAI_API_BASE OPENAI_API_KEY AGENT_MODEL_NAME USER_MODEL_NAME FUNCTIONAL_MODEL
export TAU2_FUNCTIONAL_JSON_MAX_TOKENS TAU2_FUNCTIONAL_JSON_DISABLE_RESPONSE_FORMAT

AGENT_ARGS="{\"temperature\": 1.0, \"max_tokens\": ${MAX_TOKENS}}"
USER_ARGS="{\"temperature\": 1.0, \"max_tokens\": ${MAX_TOKENS}}"

{
  echo "BATCH_NAME=${BATCH_NAME}"
  echo "DOMAIN=${DOMAIN}"
  echo "TASK_SPLIT_NAME=${TASK_SPLIT_NAME}"
  echo "NUM_TRIALS=${NUM_TRIALS}"
  echo "MAX_STEPS=${MAX_STEPS}"
  echo "MAX_CONCURRENCY=${MAX_CONCURRENCY}"
  echo "SEED=${SEED}"
  echo "AGENT_MODEL_NAME=${AGENT_MODEL_NAME}"
  echo "USER_MODEL_NAME=${USER_MODEL_NAME}"
  echo "FUNCTIONAL_MODEL=${FUNCTIONAL_MODEL}"
  echo "OPENAI_API_BASE=${OPENAI_API_BASE}"
  echo "MAX_TOKENS=${MAX_TOKENS}"
  echo "TAU2_FUNCTIONAL_JSON_MAX_TOKENS=${TAU2_FUNCTIONAL_JSON_MAX_TOKENS}"
} | tee -a "${MASTER_LOG}"

record_summary() {
  local phase="$1"
  local label="$2"
  local status="$3"
  local detail="$4"
  printf "%s\t%s\t%s\t%s\n" "${phase}" "${label}" "${status}" "${detail}" >> "${SUMMARY_TSV}"
}

summarize_metrics() {
  local sim_json="$1"
  local simulator="$2"
  python - <<PY "${sim_json}" "${simulator}" "${SUMMARY_JSON}" "${MASTER_LOG}"
import json
import statistics
import sys
from pathlib import Path
from tau2.data_model.simulation import Results
from tau2.metrics.agent_metrics import compute_metrics

sim_path=Path(sys.argv[1]); simulator=sys.argv[2]; summary_path=Path(sys.argv[3]); master_log=Path(sys.argv[4])
results=Results.load(sim_path)
metrics=compute_metrics(results)
raw=json.loads(sim_path.read_text())
rows=[]
for sim in raw.get("simulations", []):
    reward=float(sim.get("reward_info", {}).get("reward", 0.0) or 0.0)
    agent_cost=float(sim.get("agent_cost", 0.0) or 0.0)
    user_cost=float(sim.get("user_cost", 0.0) or 0.0)
    messages=sim.get("messages") or []
    rows.append({"simulator": simulator, "detail": {
        "task_id": sim.get("task_id"), "trial": sim.get("trial"), "reward": reward,
        "success": 1 if reward == 1.0 else 0, "termination_reason": sim.get("termination_reason"),
        "duration": float(sim.get("duration", 0.0) or 0.0), "agent_cost": agent_cost, "user_cost": user_cost,
        "total_cost": agent_cost + user_cost, "turn_count": len(messages)//2,
        "simulation_id": sim.get("id"), "timestamp": sim.get("timestamp")}})
if rows:
    d=[r["detail"] for r in rows]
    aggregate={
        "num_tasks": len(d), "success_count": int(sum(x["success"] for x in d)),
        "success_rate": float(sum(x["success"] for x in d)/len(d)),
        "pass_1": float(metrics.pass_hat_ks.get(1, 0.0)),
        "avg_reward": float(statistics.mean(x["reward"] for x in d)),
        "avg_agent_cost": float(statistics.mean(x["agent_cost"] for x in d)),
        "avg_user_cost": float(statistics.mean(x["user_cost"] for x in d)),
        "avg_total_cost": float(statistics.mean(x["total_cost"] for x in d)),
        "avg_duration_seconds": float(statistics.mean(x["duration"] for x in d)),
        "avg_turns": float(statistics.mean(x["turn_count"] for x in d)),
    }
else:
    aggregate={"num_tasks":0,"success_count":0,"success_rate":0.0,"pass_1":0.0,"avg_reward":0.0,"avg_agent_cost":0.0,"avg_user_cost":0.0,"avg_total_cost":0.0,"avg_duration_seconds":0.0,"avg_turns":0.0}
for row in rows: row["aggregate"]=aggregate
summary_path.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
with master_log.open("a", encoding="utf-8") as f:
    f.write(f"SUMMARY {simulator}: pass1={aggregate[\"pass_1\"]:.6f} avg_reward={aggregate[\"avg_reward\"]:.6f} success_count={aggregate[\"success_count\"]}/{aggregate[\"num_tasks\"]}\n")
PY
}

record_summary "run" "caps_v3_deepseek_v32" "START" "${SIM_JSON}"
if tau2 run \
  --domain "${DOMAIN}" \
  --task-split-name "${TASK_SPLIT_NAME}" \
  --num-trials "${NUM_TRIALS}" \
  --max-steps "${MAX_STEPS}" \
  --max-concurrency "${MAX_CONCURRENCY}" \
  --seed "${SEED}" \
  --agent-llm "${AGENT_MODEL_NAME}" \
  --agent-llm-args "${AGENT_ARGS}" \
  --user caps_v3 \
  --user-llm "${USER_MODEL_NAME}" \
  --user-llm-args "${USER_ARGS}" \
  --save-to "${RUN_NAME}" \
  --log-level INFO > "${RUN_LOG}" 2>&1; then
  record_summary "run" "caps_v3_deepseek_v32" "OK" "${SIM_JSON}"
else
  record_summary "run" "caps_v3_deepseek_v32" "FAIL" "${RUN_LOG}"
  tail -n 160 "${RUN_LOG}" | tee -a "${MASTER_LOG}"
  exit 1
fi

[[ -f "${SIM_JSON}" ]] || { record_summary "run" "caps_v3_deepseek_v32" "FAIL" "missing ${SIM_JSON}"; exit 1; }
summarize_metrics "${SIM_JSON}" "caps_v3_deepseek_v32"

echo "SUMMARY_TSV=${SUMMARY_TSV}" | tee -a "${MASTER_LOG}"
echo "SUMMARY_JSON=${SUMMARY_JSON}" | tee -a "${MASTER_LOG}"
echo "SUMMARY_XLSX=${SUMMARY_XLSX}" | tee -a "${MASTER_LOG}"
echo "SIM_JSON=${SIM_JSON}" | tee -a "${MASTER_LOG}"
echo "DONE" | tee -a "${MASTER_LOG}"
