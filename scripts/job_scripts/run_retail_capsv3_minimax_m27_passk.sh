#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
CONDA_PATH="${CONDA_PATH:-$(conda info --base 2>/dev/null)/etc/profile.d/conda.sh}"
UCONP_CONFIG="${UCONP_CONFIG:-${UCONP_CONFIG_FILE:-~/.config/ucop/user_llm_sjtu_primary.json}}"
PROVIDER_NAME="${PROVIDER_NAME:-ark_coding}"

DOMAIN="${DOMAIN:-retail}"
TASK_SPLIT_NAME="${TASK_SPLIT_NAME:-base}"
NUM_TRIALS="${NUM_TRIALS:-3}"
MAX_STEPS="${MAX_STEPS:-30}"
SEED="${SEED:-42}"
MAX_CONCURRENCY="${MAX_CONCURRENCY:-32}"
AGENT_MODEL_NAME="${AGENT_MODEL_NAME:-openai/minimax-m2.7}"
USER_MODEL_NAME="${USER_MODEL_NAME:-openai/minimax-m2.7}"
FUNCTIONAL_MODEL="${FUNCTIONAL_MODEL:-${USER_MODEL_NAME}}"
TAU2_FUNCTIONAL_JSON_MAX_TOKENS="${TAU2_FUNCTIONAL_JSON_MAX_TOKENS:-8192}"
TAU2_FUNCTIONAL_JSON_DISABLE_RESPONSE_FORMAT="${TAU2_FUNCTIONAL_JSON_DISABLE_RESPONSE_FORMAT:-1}"

RUN_TS="${RUN_TS:-$(date +%Y%m%d_%H%M%S)}"
BATCH_NAME="retail_capsv3_minimax_m27_passk_${RUN_TS}"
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

if [[ -z "${OPENAI_API_BASE:-}" || -z "${OPENAI_API_KEY:-}" ]]; then
  PROVIDER_ENV="$(mktemp)"
  python - <<PY > "${PROVIDER_ENV}"
import json, shlex
from pathlib import Path
config_path = Path("${UCONP_CONFIG}")
cfg = json.loads(config_path.read_text())
provider_name = "${PROVIDER_NAME}"
selected = None
if cfg.get("api_base") and cfg.get("api_key") and provider_name in {"primary", "sjtu_primary"}:
    selected = cfg
else:
    for item in cfg.get("tau2_provider_fallbacks", []):
        if item.get("name") == provider_name:
            selected = item
            break
if selected is None:
    raise SystemExit(f"provider {provider_name!r} not found in {config_path}")
print("export OPENAI_API_BASE=" + shlex.quote(selected["api_base"]))
print("export OPENAI_API_KEY=" + shlex.quote(selected["api_key"]))
PY
  source "${PROVIDER_ENV}"
  rm -f "${PROVIDER_ENV}"
fi

export AGENT_MODEL_NAME USER_MODEL_NAME FUNCTIONAL_MODEL
export TAU2_FUNCTIONAL_JSON_MAX_TOKENS TAU2_FUNCTIONAL_JSON_DISABLE_RESPONSE_FORMAT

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
  echo "PROVIDER_NAME=${PROVIDER_NAME}"
  echo "OPENAI_API_BASE=${OPENAI_API_BASE}"
  echo "TAU2_FUNCTIONAL_JSON_MAX_TOKENS=${TAU2_FUNCTIONAL_JSON_MAX_TOKENS}"
} | tee -a "${MASTER_LOG}"

record_summary() {
  local phase="$1"
  local label="$2"
  local status="$3"
  local detail="$4"
  printf "%s\t%s\t%s\t%s\n" "${phase}" "${label}" "${status}" "${detail}" >> "${SUMMARY_TSV}"
}

summarize_passk_metrics() {
  local sim_json="$1"
  local simulator="$2"
  python - <<PY "${sim_json}" "${simulator}" "${SUMMARY_JSON}" "${MASTER_LOG}"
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
for sim in raw.get("simulations", []):
    reward = float(sim.get("reward_info", {}).get("reward", 0.0) or 0.0)
    success = 1 if reward == 1.0 else 0
    agent_cost = float(sim.get("agent_cost", 0.0) or 0.0)
    user_cost = float(sim.get("user_cost", 0.0) or 0.0)
    messages = sim.get("messages") or []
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
            "total_cost": agent_cost + user_cost,
            "turn_count": len(messages) // 2,
            "simulation_id": sim.get("id"),
            "timestamp": sim.get("timestamp"),
        },
    })

if rows:
    details = [r["detail"] for r in rows]
    rewards = [d["reward"] for d in details]
    successes = [d["success"] for d in details]
    aggregate = {
        "num_tasks": len({(d["task_id"], d["trial"]) for d in details}),
        "success_count": int(sum(successes)),
        "success_rate": float(sum(successes) / len(details)),
        "pass_1": float(metrics.pass_hat_ks.get(1, 0.0)),
        "pass_2": float(metrics.pass_hat_ks.get(2, 0.0)),
        "pass_3": float(metrics.pass_hat_ks.get(3, 0.0)),
        "avg_reward": float(statistics.mean(rewards)),
        "avg_agent_cost": float(statistics.mean(d["agent_cost"] for d in details)),
        "avg_user_cost": float(statistics.mean(d["user_cost"] for d in details)),
        "avg_total_cost": float(statistics.mean(d["total_cost"] for d in details)),
        "avg_duration_seconds": float(statistics.mean(d["duration"] for d in details)),
        "avg_turns": float(statistics.mean(d["turn_count"] for d in details)),
    }
else:
    aggregate = {"num_tasks": 0, "success_count": 0, "success_rate": 0.0, "pass_1": 0.0, "pass_2": 0.0, "pass_3": 0.0, "avg_reward": 0.0, "avg_agent_cost": 0.0, "avg_user_cost": 0.0, "avg_total_cost": 0.0, "avg_duration_seconds": 0.0, "avg_turns": 0.0}

for row in rows:
    row["aggregate"] = aggregate

summary_path.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
with master_log.open("a", encoding="utf-8") as f:
    f.write(
        "PASSK_SUMMARY "
        f"{simulator}: pass1={aggregate[\"pass_1\"]:.6f} "
        f"pass2={aggregate[\"pass_2\"]:.6f} "
        f"pass3={aggregate[\"pass_3\"]:.6f} "
        f"avg_reward={aggregate[\"avg_reward\"]:.6f}\n"
    )
PY
}

build_excel_report() {
  python "${PROJECT_ROOT}/scripts/analysis/build_passk_excel.py" \
    --summary-json "${SUMMARY_JSON}" \
    --output-xlsx "${SUMMARY_XLSX}" \
    --batch-name "${BATCH_NAME}"
}

record_summary "run" "caps_v3_minimax_m27" "START" "${SIM_JSON}"
if tau2 run \
  --domain "${DOMAIN}" \
  --task-split-name "${TASK_SPLIT_NAME}" \
  --num-trials "${NUM_TRIALS}" \
  --max-steps "${MAX_STEPS}" \
  --max-concurrency "${MAX_CONCURRENCY}" \
  --seed "${SEED}" \
  --agent-llm "${AGENT_MODEL_NAME}" \
  --user caps_v3 \
  --user-llm "${USER_MODEL_NAME}" \
  --save-to "${RUN_NAME}" \
  --log-level INFO > "${RUN_LOG}" 2>&1; then
  record_summary "run" "caps_v3_minimax_m27" "OK" "${SIM_JSON}"
else
  record_summary "run" "caps_v3_minimax_m27" "FAIL" "${RUN_LOG}"
  tail -n 120 "${RUN_LOG}" | tee -a "${MASTER_LOG}"
  exit 1
fi

if [[ ! -f "${SIM_JSON}" ]]; then
  record_summary "run" "caps_v3_minimax_m27" "FAIL" "missing ${SIM_JSON}"
  exit 1
fi

summarize_passk_metrics "${SIM_JSON}" "caps_v3_minimax_m27"
build_excel_report

echo "SUMMARY_TSV=${SUMMARY_TSV}" | tee -a "${MASTER_LOG}"
echo "SUMMARY_JSON=${SUMMARY_JSON}" | tee -a "${MASTER_LOG}"
echo "SUMMARY_XLSX=${SUMMARY_XLSX}" | tee -a "${MASTER_LOG}"
echo "SIM_JSON=${SIM_JSON}" | tee -a "${MASTER_LOG}"
echo "DONE" | tee -a "${MASTER_LOG}"
