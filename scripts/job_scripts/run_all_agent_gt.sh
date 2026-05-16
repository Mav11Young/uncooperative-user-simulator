#!/usr/bin/env bash
set -euo pipefail

# ============ 全局变量：记录当前 vLLM PID ============
VLLM_PID=""   # <--- 新增：全局 PID，用于在异常退出时清理

# ==== 正确加载 conda 到当前 shell ====
CONDA_PATH="${CONDA_PATH:-$(conda info --base 2>/dev/null)/etc/profile.d/conda.sh}"
source "${CONDA_PATH}"

# ===== 根据你本地情况修改这些变量 =====

MODEL_PATHS=(
  #   "${HF_MODELS_DIR:-/path/to/HFModels}/Qwen/Qwen2.5-7B-Instruct"
  # "${HF_MODELS_DIR:-/path/to/HFModels}/Qwen/Qwen2.5-14B-Instruct"
  # "${HF_MODELS_DIR:-/path/to/HFModels}/Qwen/Qwen2.5-32B-Instruct"
    "${HF_MODELS_DIR:-/path/to/HFModels}/Qwen/Qwen2.5-72B-Instruct"
)

TAU_LLM_NAMES=(
  # "qwen-2.5-7b"
  # "qwen-2.5-14b"
  # "qwen-2.5-32b"
"qwen-2.5-72b"
)

TP_SIZES=(
  # 4  # 72B
  # 4  # 14B
  # 4  # 32B
  4
)

HOST="0.0.0.0"
PORT=8000
CUDA_VISIBLE_DEVICES_GLOBAL="0,1,2,3"

# ============ 清理函数 + trap（关键修复点）============

cleanup() {
  local exit_code=$?
  echo "==== 触发清理逻辑（脚本退出码: ${exit_code}）===="

  # 如果当前有记录的 vLLM PID，就尝试杀掉
  if [[ -n "${VLLM_PID:-}" ]]; then
    if kill -0 "${VLLM_PID}" >/dev/null 2>&1; then
      echo "清理：终止残留 vLLM 进程 PID=${VLLM_PID}"
      kill "${VLLM_PID}" >/dev/null 2>&1 || true
      # 给一点时间优雅退出（可选）
      sleep 5 || true
    else
      echo "清理：记录的 vLLM 进程 PID=${VLLM_PID} 已不在运行"
    fi
  fi
}

# EXIT：无论正常退出还是错误退出都会触发
trap cleanup EXIT

# INT/TERM 单独打个招呼，再交给 EXIT 触发 cleanup
trap 'echo "收到 Ctrl+C (SIGINT)，准备退出并清理 vLLM..."; exit 130' INT
trap 'echo "收到 SIGTERM，准备退出并清理 vLLM..."; exit 143' TERM

# ===== 通用函数 =====

start_vllm() {
  local model_path="$1"
  local tp_size="$2"

  echo "==== 启动 vLLM: model=${model_path}, tp=${tp_size} ===="
  conda activate "${VLLM_CONDA_ENV:-vllm}"

  CUDA_VISIBLE_DEVICES=${CUDA_VISIBLE_DEVICES_GLOBAL} \
  python -m vllm.entrypoints.openai.api_server \
    --model "${model_path}" \
    --enable-auto-tool-choice \
    --tool-call-parser "pythonic" \
    --tensor-parallel-size "${tp_size}" \
    --host "${HOST}" \
    --port "${PORT}" \
    > "vllm_$(basename "${model_path}").log" 2>&1 &

  VLLM_PID=$!   # <--- 记录当前 vLLM 的 PID 到全局变量
  echo "vLLM PID = ${VLLM_PID}"
}

wait_for_vllm_ready() {
  echo "==== 等待 vLLM 就绪（探测 /v1/models）===="

  for i in {1..120}; do
    if curl -s "http://127.0.0.1:${PORT}/v1/models" > /dev/null 2>&1; then
      echo "vLLM 已就绪 ✅"
      return 0
    fi
    echo "vLLM 未就绪，5 秒后重试... (第 $i 次)"
    sleep 5
  done

  echo "⚠ vLLM 长时间未就绪，退出"
  exit 1
}

stop_vllm() {
  local pid="$1"
  if kill -0 "${pid}" > /dev/null 2>&1; then
    echo "==== 停止 vLLM (PID=${pid}) ===="
    kill "${pid}" || true
    sleep 10
  else
    echo "vLLM 进程 ${pid} 已不在运行"
  fi
  # <--- 停止后一定要把全局 PID 清空，避免 cleanup 误杀
  VLLM_PID=""
}

run_tau2_for_model() {
  local tau_llm_name="$1"
  conda activate "${TAU2_CONDA_ENV:-tau2}"

  echo "==== 运行 tau2: model=${tau_llm_name}, domain=retail===="
  tau2 run \
    --domain retail \
    --num-trials 5 \
    --agent llm_agent_gt \
    --agent-llm "${tau_llm_name}" \
    --user-llm "${tau_llm_name}" \
    --save-to "User_accuracy_retail_trial_5_llm_agent_gt_${tau_llm_name}_user_simulator_${tau_llm_name}_temperature1"

  # echo "==== 运行 tau2: model=${tau_llm_name}, domain=retail, Act===="
  # tau2 run \
  #   --domain retail \
  #   --num-trials 5 \
  #   --agent llm_agent \
  #   --agent-llm "${tau_llm_name}" \
  #   --user-llm "${tau_llm_name}" \
  #   --save-to "baseline_retail_trial_5_llm_agent_${tau_llm_name}_user_simulator_${tau_llm_name}_temperature1"


  echo "==== 运行 tau2: model=${tau_llm_name}, domain=airline===="
  tau2 run \
    --domain airline \
    --num-trials 5 \
    --agent llm_agent_gt \
    --agent-llm "${tau_llm_name}" \
    --user-llm "${tau_llm_name}" \
    --save-to "User_accuracy_airline_trial_5_llm_agent_gt_${tau_llm_name}_user_simulator_${tau_llm_name}_temperature1"

  # echo "==== 运行 tau2: model=${tau_llm_name}, domain=airline, Act ===="
  # tau2 run \
  #   --domain airline \
  #   --num-trials 5 \
  #   --agent llm_agent \
  #   --agent-llm "${tau_llm_name}" \
  #   --user-llm "${tau_llm_name}" \
  #   --save-to "baseline_airline_trial_5_llm_agent_${tau_llm_name}_user_simulator_${tau_llm_name}_temperature1"

#   echo "==== 运行 tau2: model=${tau_llm_name}, domain=telecom, ReAct ===="
#   tau2 run \
#     --domain telecom \
#     --num-trials 5 \
#     --agent llm_agent_react \
#     --agent-llm "${tau_llm_name}" \
#     --user-llm "${tau_llm_name}" \
#     --save-to "ReAct_telecom_trial_5_agent_react_llm_agent_${tau_llm_name}_user_simulator_${tau_llm_name}_temperature1"

  # echo "==== 运行 tau2: model=${tau_llm_name}, domain=telecom ===="
  # tau2 run \
  #   --domain telecom \
  #   --num-trials 5 \
  #   --agent-llm "${tau_llm_name}" \
  #   --user-llm "${tau_llm_name}" \
  #   --save-to "baseline_telecom_trial_5_llm_agent_${tau_llm_name}_user_simulator_${tau_llm_name}_temperature1"
}

# ===== 主循环：72B → 14B → 32B 依次执行 =====

for idx in "${!MODEL_PATHS[@]}"; do
  MODEL_PATH="${MODEL_PATHS[$idx]}"
  TAU_NAME="${TAU_LLM_NAMES[$idx]}"
  TP_SIZE="${TP_SIZES[$idx]}"

  echo
  echo "==============================="
  echo "  开始运行模型: ${MODEL_PATH}"
  echo "  tau2 名称:   ${TAU_NAME}"
  echo "==============================="

  # 1. 启动 vLLM
  start_vllm "${MODEL_PATH}" "${TP_SIZE}"

  # 2. 等待 vLLM 就绪
  wait_for_vllm_ready

  # 3. 跑 tau2
  run_tau2_for_model "${TAU_NAME}"

  # 4. 跑完之后关掉 vLLM
  stop_vllm "${VLLM_PID}"

  echo "==== 模型 ${MODEL_PATH} 已完成所有 tau2 任务 ===="
done

echo "🎉 所有模型（7B/72B/32B/14B）全部跑完！"
