#!/usr/bin/env bash
# 单条 simulation 评估流水线：construct_eval_data -> run_evaluation -> cal_metric
# 在项目根目录执行；依赖 PYTHONPATH、OPENAI_API_KEY（及可选 OPENAI_API_BASE）。

# SIMULATION=data/simulations/你的文件.json bash user_simulator/evaluation/v4/run_eval.sh

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/../../.." && pwd)"
cd "${PROJECT_ROOT}"
export PYTHONPATH="${PROJECT_ROOT}/src:${PROJECT_ROOT}${PYTHONPATH:+:${PYTHONPATH}}"

DATA_ROOT="${DATA_ROOT:-${PROJECT_ROOT}/data}"
# 示例：默认指向你提供的 airline non_cooperative_4 跑次
SIMULATION="${SIMULATION:-${DATA_ROOT}/simulations/2026-03-28T15:07:50.645652_airline_llm_agent_gpt-4.1_user_simulator_gpt-4.1_non_cooperative_4.json}"
EVAL_LLM_NAME="${EVAL_LLM_NAME:-gpt-4.1}"
MODEL="${MODEL:-gpt-4.1}"
NUM_WORKERS="${NUM_WORKERS:-8}"

RUN_STEM="$(basename "${SIMULATION}" .json)"
TEST_JSONL="${DATA_ROOT}/datas/eval_user_simulator/v4/${RUN_STEM}/test.jsonl"
PRED_FILE="${DATA_ROOT}/pred_results/${EVAL_LLM_NAME}/eval_user_simulator/v4/${RUN_STEM}/test.pred"
RESULT_DIR="${RESULT_DIR:-${PROJECT_ROOT}/user_simulator/evaluation/results/v4/${RUN_STEM}}"

echo "PROJECT_ROOT=${PROJECT_ROOT}"
echo "SIMULATION=${SIMULATION}"
echo "RUN_STEM=${RUN_STEM}"
echo ""

if [[ ! -f "${SIMULATION}" ]]; then
  echo "错误: 找不到 simulation 文件: ${SIMULATION}"
  exit 1
fi

echo "[1/3] construct_eval_data ..."
python -m user_simulator.evaluation.v4.construct_eval_data \
  --simulation "${SIMULATION}" \
  --data-root "${DATA_ROOT}"

echo ""
echo "[2/3] run_evaluation (model=${MODEL}) ..."
python -m user_simulator.evaluation.v4.run_evaluation \
  --test-jsonl "${TEST_JSONL}" \
  --data-root "${DATA_ROOT}" \
  --eval-llm-name "${EVAL_LLM_NAME}" \
  --model "${MODEL}" \
  --num-workers "${NUM_WORKERS}" \
  "$@"

echo ""
echo "[3/3] cal_metric ..."
python -m user_simulator.evaluation.v4.cal_metric \
  --test-jsonl "${TEST_JSONL}" \
  --pred "${PRED_FILE}" \
  --output-dir "${RESULT_DIR}"

echo ""
echo "完成。明细与汇总见: ${RESULT_DIR}"
