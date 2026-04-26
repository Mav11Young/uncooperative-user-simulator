#!/usr/bin/env bash
# 批量评测 5 个 retail simulation 文件（nc1~nc4 + caps_v2）
# 流程：construct_eval_data -> run_evaluation -> cal_metric
#
# 用法示例：
#   bash user_simulator/evaluation/v4/run_eval_retail5.sh
#
# 可选环境变量：
#   DATA_ROOT       默认 <repo>/data
#   EVAL_LLM_NAME   默认 qwen3-moe-235b（用于结果目录标签）
#   MODEL           默认 qwen3-moe-235b（实际评测模型名）
#   NUM_WORKERS     默认 8
#   RUN_ID          默认 20260413_111807（对应文件名后缀）
#   LOG_DIR         默认 user_simulator/evaluation/results/v4/batch_logs

set -u

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/../../.." && pwd)"
cd "${PROJECT_ROOT}"

export PYTHONPATH="${PROJECT_ROOT}/src:${PROJECT_ROOT}${PYTHONPATH:+:${PYTHONPATH}}"
# 允许外部覆盖；默认仍指向常用 235b 端口
export VLLM_API_BASE_AGENT="${VLLM_API_BASE_AGENT:-http://gpu10:8006/v1}"

DATA_ROOT="${DATA_ROOT:-${PROJECT_ROOT}/data}"
EVAL_LLM_NAME="${EVAL_LLM_NAME:-qwen3-moe-235b}"
MODEL="${MODEL:-qwen3-moe-235b}"
NUM_WORKERS="${NUM_WORKERS:-8}"
RUN_ID="${RUN_ID:-20260413_111807}"
LOG_DIR="${LOG_DIR:-${PROJECT_ROOT}/user_simulator/evaluation/results/v4/batch_logs}"
mkdir -p "${LOG_DIR}"

SIM_FILES=(
  "${DATA_ROOT}/simulations/retail_nc1_${RUN_ID}.json"
  "${DATA_ROOT}/simulations/retail_nc2_${RUN_ID}.json"
  "${DATA_ROOT}/simulations/retail_nc3_${RUN_ID}.json"
  "${DATA_ROOT}/simulations/retail_nc4_${RUN_ID}.json"
  "${DATA_ROOT}/simulations/retail_caps_v2_${RUN_ID}.json"
)

TS="$(date +%Y%m%d_%H%M%S)"
MASTER_LOG="${LOG_DIR}/batch_eval_retail5_${TS}.log"
SUMMARY_TXT="${LOG_DIR}/batch_eval_retail5_${TS}_summary.txt"

echo "PROJECT_ROOT=${PROJECT_ROOT}" | tee -a "${MASTER_LOG}"
echo "DATA_ROOT=${DATA_ROOT}" | tee -a "${MASTER_LOG}"
echo "EVAL_LLM_NAME=${EVAL_LLM_NAME}" | tee -a "${MASTER_LOG}"
echo "MODEL=${MODEL}" | tee -a "${MASTER_LOG}"
echo "NUM_WORKERS=${NUM_WORKERS}" | tee -a "${MASTER_LOG}"
echo "RUN_ID=${RUN_ID}" | tee -a "${MASTER_LOG}"
echo "VLLM_API_BASE_AGENT=${VLLM_API_BASE_AGENT}" | tee -a "${MASTER_LOG}"
echo "" | tee -a "${MASTER_LOG}"

# 预检查：评测前先确认 evaluator API 可达，避免“全空但显示 OK”
if ! curl -sf --max-time 5 "${VLLM_API_BASE_AGENT}/models" >/dev/null; then
  echo "[FATAL] Cannot reach evaluator endpoint: ${VLLM_API_BASE_AGENT}/models" | tee -a "${MASTER_LOG}"
  echo "请先确认 235b vLLM 节点已启动，并把 VLLM_API_BASE_AGENT 设为实际节点地址（例如 http://gpu09:8006/v1）" | tee -a "${MASTER_LOG}"
  exit 2
fi

ok_count=0
fail_count=0

for sim in "${SIM_FILES[@]}"; do
  stem="$(basename "${sim}" .json)"
  per_log="${LOG_DIR}/${stem}_${TS}.log"
  test_jsonl="${DATA_ROOT}/datas/eval_user_simulator/v4/${stem}/test.jsonl"
  pred_file="${DATA_ROOT}/pred_results/${EVAL_LLM_NAME}/eval_user_simulator/v4/${stem}/test.pred"
  result_dir="${PROJECT_ROOT}/user_simulator/evaluation/results/v4/${stem}"
  summary_xlsx="${result_dir}/summary.xlsx"

  {
    echo "============================================================"
    echo "[START] ${sim}"
    echo "test_jsonl=${test_jsonl}"
    echo "pred_file=${pred_file}"
    echo "result_dir=${result_dir}"
    echo "============================================================"
  } | tee -a "${MASTER_LOG}" "${per_log}"

  if [[ ! -f "${sim}" ]]; then
    echo "[FAIL] Missing simulation file: ${sim}" | tee -a "${MASTER_LOG}" "${per_log}"
    echo "FAIL ${stem} missing_simulation ${sim}" >> "${SUMMARY_TXT}"
    fail_count=$((fail_count + 1))
    continue
  fi

  # 1/3 construct_eval_data
  if ! python -m user_simulator.evaluation.v4.construct_eval_data \
    --simulation "${sim}" \
    --data-root "${DATA_ROOT}" >> "${per_log}" 2>&1; then
    echo "[FAIL] construct_eval_data: ${stem}" | tee -a "${MASTER_LOG}" "${per_log}"
    echo "FAIL ${stem} construct_eval_data_error ${per_log}" >> "${SUMMARY_TXT}"
    fail_count=$((fail_count + 1))
    continue
  fi

  # 2/3 run_evaluation（已改为 role=agent，会走 VLLM_API_BASE_AGENT）
  if ! python -m user_simulator.evaluation.v4.run_evaluation \
    --test-jsonl "${test_jsonl}" \
    --data-root "${DATA_ROOT}" \
    --eval-llm-name "${EVAL_LLM_NAME}" \
    --model "${MODEL}" \
    --num-workers "${NUM_WORKERS}" >> "${per_log}" 2>&1; then
    echo "[FAIL] run_evaluation: ${stem}" | tee -a "${MASTER_LOG}" "${per_log}"
    echo "FAIL ${stem} run_evaluation_error ${per_log}" >> "${SUMMARY_TXT}"
    fail_count=$((fail_count + 1))
    continue
  fi

  # 强校验：必须产出有效预测行，否则按失败处理
  if [[ ! -f "${pred_file}" ]]; then
    echo "[FAIL] missing pred file after run_evaluation: ${pred_file}" | tee -a "${MASTER_LOG}" "${per_log}"
    echo "FAIL ${stem} missing_pred_file ${pred_file}" >> "${SUMMARY_TXT}"
    fail_count=$((fail_count + 1))
    continue
  fi
  valid_count="$(
    python - <<'PY' "${pred_file}"
import json
import sys
path = sys.argv[1]
ok = 0
with open(path, "r", encoding="utf-8") as f:
    for line in f:
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except Exception:
            continue
        if row.get("success") is True and isinstance(row.get("text"), str) and row["text"].strip():
            ok += 1
print(ok)
PY
  )"
  if [[ "${valid_count}" -eq 0 ]]; then
    echo "[FAIL] no valid predictions in ${pred_file}" | tee -a "${MASTER_LOG}" "${per_log}"
    echo "FAIL ${stem} empty_or_invalid_pred ${pred_file}" >> "${SUMMARY_TXT}"
    fail_count=$((fail_count + 1))
    continue
  fi
  echo "[INFO] valid predictions: ${valid_count}" | tee -a "${MASTER_LOG}" "${per_log}"

  # 3/3 cal_metric
  if ! python -m user_simulator.evaluation.v4.cal_metric \
    --test-jsonl "${test_jsonl}" \
    --pred "${pred_file}" \
    --output-dir "${result_dir}" >> "${per_log}" 2>&1; then
    echo "[FAIL] cal_metric: ${stem}" | tee -a "${MASTER_LOG}" "${per_log}"
    echo "FAIL ${stem} cal_metric_error ${per_log}" >> "${SUMMARY_TXT}"
    fail_count=$((fail_count + 1))
    continue
  fi

  echo "[OK] ${stem}" | tee -a "${MASTER_LOG}" "${per_log}"
  echo "OK ${stem} ${summary_xlsx}" >> "${SUMMARY_TXT}"
  ok_count=$((ok_count + 1))
done

{
  echo ""
  echo "==================== Batch Done ===================="
  echo "OK=${ok_count}, FAIL=${fail_count}"
  echo "Summary file: ${SUMMARY_TXT}"
  echo "Master log  : ${MASTER_LOG}"
  echo ""
  if [[ -f "${SUMMARY_TXT}" ]]; then
    echo "---- Summary Content ----"
    cat "${SUMMARY_TXT}"
  fi
} | tee -a "${MASTER_LOG}"

if [[ "${fail_count}" -gt 0 ]]; then
  exit 1
fi

exit 0
