#!/usr/bin/env bash
# CAPSv3 实验矩阵脚本（A/B + 消融）
# 仅编排与调用，不修改评测逻辑：
#   1) tau2 run 生成 simulation
#   2) construct_eval_data -> run_evaluation -> cal_metric
#
# 需要提前准备：
# - Python 环境依赖
# - 可用的用户/评测模型与 API 配置

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/../../.." && pwd)"
cd "${PROJECT_ROOT}"

export PYTHONPATH="${PROJECT_ROOT}/src:${PROJECT_ROOT}${PYTHONPATH:+:${PYTHONPATH}}"

DOMAIN="${DOMAIN:-retail}"
TASK_SPLIT="${TASK_SPLIT:-base}"
NUM_TASKS="${NUM_TASKS:-100}"
NUM_TRIALS="${NUM_TRIALS:-3}"
MAX_STEPS="${MAX_STEPS:-30}"
SEED="${SEED:-42}"

AGENT="${AGENT:-llm_agent}"
AGENT_LLM="${AGENT_LLM:-gpt-4.1}"
USER_LLM="${USER_LLM:-gpt-4.1}"

EVAL_LLM_NAME="${EVAL_LLM_NAME:-qwen3-moe-235b}"
EVAL_MODEL="${EVAL_MODEL:-qwen3-moe-235b}"
NUM_WORKERS="${NUM_WORKERS:-8}"
DATA_ROOT="${DATA_ROOT:-${PROJECT_ROOT}/data}"

# caps 参数可外部覆盖；保持 JSON 字符串格式。
CAPS_PARAMS_BASE='{"thresholds":{"alpha":0.35,"tau":0.35,"gamma":0.35,"sigma":0.35}}'

# 分组定义：
# - baseline: caps_v2
# - v3: caps_v3
# - abl_no_dst: caps_v3 + 关闭 DST 扰动状态机（通过 llm_args 开关）
# - abl_no_priority: caps_v3 + 关闭单标签优先级
# - abl_old_fallback: caps_v3 + 旧 fallback
declare -A USERS
declare -A USER_ARGS

USERS[baseline]="caps_v2"
USER_ARGS[baseline]="{\"caps_params\":${CAPS_PARAMS_BASE}}"

USERS[v3]="caps_v3"
USER_ARGS[v3]="{\"caps_params\":${CAPS_PARAMS_BASE},\"caps_v3\":{\"enable_dst_state_machine\":true,\"enable_single_tag_priority\":true,\"fallback_mode\":\"v3\"}}"

USERS[abl_no_dst]="caps_v3"
USER_ARGS[abl_no_dst]="{\"caps_params\":${CAPS_PARAMS_BASE},\"caps_v3\":{\"enable_dst_state_machine\":false,\"enable_single_tag_priority\":true,\"fallback_mode\":\"v3\"}}"

USERS[abl_no_priority]="caps_v3"
USER_ARGS[abl_no_priority]="{\"caps_params\":${CAPS_PARAMS_BASE},\"caps_v3\":{\"enable_dst_state_machine\":true,\"enable_single_tag_priority\":false,\"fallback_mode\":\"v3\"}}"

USERS[abl_old_fallback]="caps_v3"
USER_ARGS[abl_old_fallback]="{\"caps_params\":${CAPS_PARAMS_BASE},\"caps_v3\":{\"enable_dst_state_machine\":true,\"enable_single_tag_priority\":true,\"fallback_mode\":\"v2_heuristic\"}}"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
LOG_DIR="${PROJECT_ROOT}/user_simulator/evaluation/results/v4/caps_v3_matrix_${RUN_TS}"
mkdir -p "${LOG_DIR}"

echo "Run timestamp: ${RUN_TS}" | tee "${LOG_DIR}/matrix.log"
echo "Domain=${DOMAIN}, Split=${TASK_SPLIT}, Tasks=${NUM_TASKS}, Trials=${NUM_TRIALS}" | tee -a "${LOG_DIR}/matrix.log"
echo "Agent=${AGENT}/${AGENT_LLM}, UserLLM=${USER_LLM}" | tee -a "${LOG_DIR}/matrix.log"

for group in baseline v3 abl_no_dst abl_no_priority abl_old_fallback; do
  user_impl="${USERS[${group}]}"
  user_args="${USER_ARGS[${group}]}"
  run_name="${DOMAIN}_${group}_${RUN_TS}"
  sim_path="${DATA_ROOT}/simulations/${run_name}.json"
  group_log="${LOG_DIR}/${group}.log"

  {
    echo "============================================================"
    echo "[GROUP] ${group}"
    echo "user=${user_impl}"
    echo "run_name=${run_name}"
    echo "sim_path=${sim_path}"
    echo "============================================================"
  } | tee -a "${group_log}" "${LOG_DIR}/matrix.log"

  tau2 run \
    --domain "${DOMAIN}" \
    --task-split-name "${TASK_SPLIT}" \
    --num-tasks "${NUM_TASKS}" \
    --num-trials "${NUM_TRIALS}" \
    --max-steps "${MAX_STEPS}" \
    --seed "${SEED}" \
    --agent "${AGENT}" \
    --user "${user_impl}" \
    --agent-llm "${AGENT_LLM}" \
    --user-llm "${USER_LLM}" \
    --user-llm-args "${user_args}" \
    --save-to "${run_name}" >> "${group_log}" 2>&1

  python -m user_simulator.evaluation.v4.construct_eval_data \
    --simulation "${sim_path}" \
    --data-root "${DATA_ROOT}" >> "${group_log}" 2>&1

  test_jsonl="${DATA_ROOT}/datas/eval_user_simulator/v4/${run_name}/test.jsonl"
  pred_file="${DATA_ROOT}/pred_results/${EVAL_LLM_NAME}/eval_user_simulator/v4/${run_name}/test.pred"
  output_dir="${PROJECT_ROOT}/user_simulator/evaluation/results/v4/${run_name}"

  python -m user_simulator.evaluation.v4.run_evaluation \
    --test-jsonl "${test_jsonl}" \
    --data-root "${DATA_ROOT}" \
    --eval-llm-name "${EVAL_LLM_NAME}" \
    --model "${EVAL_MODEL}" \
    --num-workers "${NUM_WORKERS}" >> "${group_log}" 2>&1

  python -m user_simulator.evaluation.v4.cal_metric \
    --test-jsonl "${test_jsonl}" \
    --pred "${pred_file}" \
    --output-dir "${output_dir}" >> "${group_log}" 2>&1

  echo "[DONE] ${group}" | tee -a "${group_log}" "${LOG_DIR}/matrix.log"
done

echo "All groups finished. Logs in ${LOG_DIR}" | tee -a "${LOG_DIR}/matrix.log"
