#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
CONDA_PATH="${CONDA_PATH:-$(conda info --base 2>/dev/null)/etc/profile.d/conda.sh}"

DOMAIN="${DOMAIN:-retail}"
AGENT_MODEL_NAME="${AGENT_MODEL_NAME:-openai/deepseek-v4-pro}"
USER_MODEL_NAME="${USER_MODEL_NAME:-openai/deepseek-v4-pro}"
RUN_TS="${RUN_TS:-$(date +%Y%m%d_%H%M%S)}"

RESULT_DIR="${PROJECT_ROOT}/user_simulator/evaluation/results/v4/retail_exp1_deepseek_api_${RUN_TS}"
MASTER_LOG="${RESULT_DIR}/master.log"
SUMMARY_JSON="${RESULT_DIR}/metrics_summary.jsonl"
SUMMARY_XLSX="${RESULT_DIR}/metrics_summary.xlsx"

BASE_RUN="retail_base_deepseek_api_${RUN_TS}"
NC5_RUN="retail_nc5_deepseek_api_${RUN_TS}"
CAPS_RUN="retail_capsv3_deepseek_api_${RUN_TS}"

BASE_JSON="${PROJECT_ROOT}/data/simulations/${BASE_RUN}.json"
NC5_JSON="${PROJECT_ROOT}/data/simulations/${NC5_RUN}.json"
CAPS_JSON="${PROJECT_ROOT}/data/simulations/${CAPS_RUN}.json"

mkdir -p "${RESULT_DIR}"
source "${CONDA_PATH}"
conda activate "${TAU2_CONDA_ENV:-tau2}"
set -a && source "${PROJECT_ROOT}/.env" && set +a

# if [[ -z "${OPENAI_API_KEY:-}" ]]; then
#   echo "OPENAI_API_KEY is not set." | tee -a "${MASTER_LOG}"
#   exit 1
# fi

: > "${SUMMARY_JSON}"
echo "RUN_TS=${RUN_TS}" | tee -a "${MASTER_LOG}"
echo "AGENT_MODEL=${AGENT_MODEL_NAME}" | tee -a "${MASTER_LOG}"
echo "USER_MODEL=${USER_MODEL_NAME}" | tee -a "${MASTER_LOG}"

run_case() {
  local label="$1"
  local run_name="$2"
  shift 2
  local log_file="${RESULT_DIR}/${run_name}.run.log"
  echo "[RUN] ${label} -> ${run_name}" | tee -a "${MASTER_LOG}"
  tau2 run \
    --domain "${DOMAIN}" \
    --agent-llm "${AGENT_MODEL_NAME}" \
    --user-llm "${USER_MODEL_NAME}" \
    --save-to "${run_name}" \
    "$@" > "${log_file}" 2>&1
  echo "[RUN OK] ${label}" | tee -a "${MASTER_LOG}"
}

summarize_case() {
  local label="$1"
  local sim_json="$2"
  python - <<'PY' "${label}" "${sim_json}" "${SUMMARY_JSON}" "${MASTER_LOG}"
import json
import sys
from pathlib import Path

from tau2.data_model.simulation import Results
from tau2.metrics.agent_metrics import compute_metrics

label = sys.argv[1]
sim_path = Path(sys.argv[2])
summary_json = Path(sys.argv[3])
master_log = Path(sys.argv[4])

results = Results.load(sim_path)
metrics = compute_metrics(results)
trial_metrics = metrics.trial_metrics

avg_cost = sum(v["cost"] for v in trial_metrics.values()) / len(trial_metrics)
avg_abstain = sum(v["abstain"] for v in trial_metrics.values()) / len(trial_metrics)
avg_success = sum(v["success"] for v in trial_metrics.values()) / len(trial_metrics)
avg_utility = sum(v["utility"] for v in trial_metrics.values()) / len(trial_metrics)
pass_1 = metrics.pass_hat_ks.get(1, 0.0)

row = {
    "simulator": label,
    "results_json": str(sim_path),
    "avg_reward": round(metrics.avg_reward, 6),
    "pass_1": round(pass_1, 6),
    "avg_cost": round(avg_cost, 6),
    "avg_abstain": round(avg_abstain, 6),
    "avg_success": round(avg_success, 6),
    "avg_utility": round(avg_utility, 6),
}

with summary_json.open("a", encoding="utf-8") as f:
    f.write(json.dumps(row, ensure_ascii=False) + "\n")

with master_log.open("a", encoding="utf-8") as f:
    f.write(
        f"METRICS {label}: avg_reward={metrics.avg_reward:.6f} "
        f"pass1={pass_1:.6f} avg_cost={avg_cost:.6f} "
        f"avg_abstain={avg_abstain:.6f} avg_success={avg_success:.6f} "
        f"avg_utility={avg_utility:.6f}\n"
    )
PY
}

build_excel() {
  python - <<'PY' "${SUMMARY_JSON}" "${SUMMARY_XLSX}" "${MASTER_LOG}"
import json
import sys
from pathlib import Path

from openpyxl import Workbook

summary_json = Path(sys.argv[1])
summary_xlsx = Path(sys.argv[2])
master_log = Path(sys.argv[3])

rows = []
with summary_json.open("r", encoding="utf-8") as f:
    for line in f:
        line = line.strip()
        if line:
            rows.append(json.loads(line))

headers = [
    "simulator",
    "results_json",
    "avg_reward",
    "pass_1",
    "avg_cost",
    "avg_abstain",
    "avg_success",
    "avg_utility",
]

wb = Workbook()
ws = wb.active
ws.title = "metrics"
ws.append(headers)

for row in rows:
    ws.append([row.get(col, "") for col in headers])

for column_cells in ws.columns:
    max_len = max(len(str(cell.value or "")) for cell in column_cells)
    ws.column_dimensions[column_cells[0].column_letter].width = min(max(max_len + 2, 12), 80)

wb.save(summary_xlsx)

with master_log.open("a", encoding="utf-8") as f:
    f.write(f"SUMMARY_XLSX={summary_xlsx}\n")
PY
}

run_case "base" "${BASE_RUN}"
run_case "nc5" "${NC5_RUN}" --non-cooperative 5
run_case "caps_v3" "${CAPS_RUN}" --user caps_v3

summarize_case "base" "${BASE_JSON}"
summarize_case "nc5" "${NC5_JSON}"
summarize_case "caps_v3" "${CAPS_JSON}"
build_excel

echo "SUMMARY_XLSX=${SUMMARY_XLSX}" | tee -a "${MASTER_LOG}"
echo "DONE" | tee -a "${MASTER_LOG}"
