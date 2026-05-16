#!/usr/bin/env bash
set -euo pipefail

#########################
# 全局 PID 记录，便于清理
#########################
USER_VLLM_PID=""
AGENT_VLLM_PID=""

#########################
# 加载 conda
#########################
CONDA_PATH="${CONDA_PATH:-$(conda info --base 2>/dev/null)/etc/profile.d/conda.sh}"
source "${CONDA_PATH}"

#########################
# 模型路径 & 名称配置
#########################

# 固定的 user_simulator（32B）
USER_MODEL_PATH="${HF_MODELS_DIR:-/path/to/HFModels}/Qwen/Qwen2.5-32B-Instruct"
USER_TP_SIZE=2
CUDA_VISIBLE_DEVICES_USER="2,3"
USER_PORT=8001
USER_TAU_NAME="qwen-2.5-32b"   # 你在 tau2 里面给 user_simulator 起的名字

# 作为 agent 轮流跑的模型
AGENT_MODEL_PATHS=(
  "${HF_MODELS_DIR:-/path/to/HFModels}/Qwen/Qwen2.5-72B-Instruct"
  "${HF_MODELS_DIR:-/path/to/HFModels}/Qwen/Qwen2.5-32B-Instruct"
  "${HF_MODELS_DIR:-/path/to/HFModels}/Qwen/Qwen2.5-14B-Instruct"
  "${HF_MODELS_DIR:-/path/to/HFModels}/Qwen/Qwen2.5-7B-Instruct"
)

AGENT_TAU_NAMES=(
  "qwen-2.5-72b"
  "qwen-2.5-32b"
  "qwen-2.5-14b"
  "qwen-2.5-7b"
)

# 为简单起见，所有 agent 都用 TP=2, 跑在 GPU 0,1 上
AGENT_TP_SIZES=(
  2  # 72B
  2  # 32B
  2  # 14B
  2  # 7B
)

CUDA_VISIBLE_DEVICES_AGENT="0,1"
AGENT_PORT=8000
HOST="0.0.0.0"

#########################
# 清理函数 + trap
#########################
cleanup() {
  local exit_code=$?
  echo "==== 触发清理逻辑（脚本退出码: ${exit_code}）===="

  if [[ -n "${AGENT_VLLM_PID:-}" ]]; then
    if kill -0 "${AGENT_VLLM_PID}" >/dev/null 2>&1; then
      echo "清理：终止 agent vLLM (PID=${AGENT_VLLM_PID})"
      kill "${AGENT_VLLM_PID}" >/dev/null 2>&1 || true
      sleep 5 || true
    fi
  fi

  if [[ -n "${USER_VLLM_PID:-}" ]]; then
    if kill -0 "${USER_VLLM_PID}" >/dev/null 2>&1; then
      echo "清理：终止 user vLLM (PID=${USER_VLLM_PID})"
      kill "${USER_VLLM_PID}" >/dev/null 2>&1 || true
      sleep 5 || true
    fi
  fi
}

trap cleanup EXIT
trap 'echo "收到 Ctrl+C (SIGINT)，准备退出并清理 vLLM..."; exit 130' INT
trap 'echo "收到 SIGTERM，准备退出并清理 vLLM..."; exit 143' TERM

#########################
# 通用函数
#########################

wait_for_vllm_ready() {
  local port="$1"
  echo "==== 等待 vLLM 就绪（探测 http://127.0.0.1:${port}/v1/models）===="

  for i in {1..120}; do
    if curl -s "http://127.0.0.1:${port}/v1/models" > /dev/null 2>&1; then
      echo "vLLM@${port} 已就绪 ✅"
      return 0
    fi
    echo "vLLM@${port} 未就绪，5 秒后重试... (第 $i 次)"
    sleep 5
  done

  echo "⚠ vLLM@${port} 长时间未就绪，退出"
  exit 1
}

stop_vllm() {
  local pid="$1"
  local role="$2"  # user / agent，仅用于打印

  if [[ -z "${pid}" ]]; then
    echo "stop_vllm: ${role} 没有 PID，跳过"
    return 0
  fi

  if kill -0 "${pid}" >/dev/null 2>&1; then
    echo "==== 停止 ${role} vLLM (PID=${pid}) ===="
    kill "${pid}" || true
    sleep 10
  else
    echo "${role} vLLM 进程 ${pid} 已不在运行"
  fi
}

#########################
# user_simulator vLLM
#########################
start_user_vllm() {
  echo "==== 启动 user_simulator vLLM: model=${USER_MODEL_PATH}, tp=${USER_TP_SIZE}, gpus=${CUDA_VISIBLE_DEVICES_USER}, port=${USER_PORT} ===="
  conda activate "${VLLM_CONDA_ENV:-vllm}"

  CUDA_VISIBLE_DEVICES=${CUDA_VISIBLE_DEVICES_USER} \
  python -m vllm.entrypoints.openai.api_server \
    --model "${USER_MODEL_PATH}" \
    --enable-auto-tool-choice \
    --tool-call-parser "pythonic" \
    --tensor-parallel-size "${USER_TP_SIZE}" \
    --host "${HOST}" \
    --port "${USER_PORT}" \
    > "vllm_user_$(basename "${USER_MODEL_PATH}").log" 2>&1 &

  USER_VLLM_PID=$!
  echo "user vLLM PID = ${USER_VLLM_PID}"
}

#########################
# agent vLLM
#########################
start_agent_vllm() {
  local model_path="$1"
  local tp_size="$2"

  echo "==== 启动 agent vLLM: model=${model_path}, tp=${tp_size}, gpus=${CUDA_VISIBLE_DEVICES_AGENT}, port=${AGENT_PORT} ===="
  conda activate "${VLLM_CONDA_ENV:-vllm}"

  CUDA_VISIBLE_DEVICES=${CUDA_VISIBLE_DEVICES_AGENT} \
  python -m vllm.entrypoints.openai.api_server \
    --model "${model_path}" \
    --enable-auto-tool-choice \
    --tool-call-parser "pythonic" \
    --tensor-parallel-size "${tp_size}" \
    --host "${HOST}" \
    --port "${AGENT_PORT}" \
    > "vllm_agent_$(basename "${model_path}").log" 2>&1 &

  AGENT_VLLM_PID=$!
  echo "agent vLLM PID = ${AGENT_VLLM_PID}"
}

#########################
# tau2 运行函数
#########################
run_tau2_for_pair() {
  local agent_tau_name="$1"
  local user_tau_name="$2"

  echo "==== 运行 tau2: agent=${agent_tau_name}, user=${user_tau_name} ===="
  conda activate "${TAU2_CONDA_ENV:-tau2}"

  # 这里假设你在 tau2 里能通过 llm 名称区分 base_url + model，
  # 如果还有单独的 --agent-openai-base / --user-openai-base 参数，
  # 可以在这里额外 export 或直接加在命令行里。
  # 例如：
  #   TAU_AGENT_BASE="http://127.0.0.1:${AGENT_PORT}"
  #   TAU_USER_BASE="http://127.0.0.1:${USER_PORT}"
  # 然后在 tau2 自己的配置里读。

  tau2 run \
    --domain retail \
    --num-trials 5 \
    --agent llm_agent \
    --agent-llm "${agent_tau_name}" \
    --user-llm "${user_tau_name}" \
    --save-to "Baseline_retail_trial_5_llm_agent_${agent_tau_name}_user_simulator_${user_tau_name}_temperature1"

  tau2 run \
    --domain airline \
    --num-trials 5 \
    --agent llm_agent \
    --agent-llm "${agent_tau_name}" \
    --user-llm "${user_tau_name}" \
    --save-to "Baseline_airline_trial_5_llm_agent_${agent_tau_name}_user_simulator_${user_tau_name}_temperature1"

  tau2 run \
    --domain telecom \
    --num-trials 5 \
    --agent llm_agent \
    --agent-llm "${agent_tau_name}" \
    --user-llm "${user_tau_name}" \
    --save-to "Baseline_telecom_trial_5_llm_agent_${agent_tau_name}_user_simulator_${user_tau_name}_temperature1"


  tau2 run \
    --domain retail \
    --num-trials 5 \
    --agent llm_agent_aa \
    --agent-llm "${agent_tau_name}" \
    --user-llm "${user_tau_name}" \
    --save-to "AA_retail_trial_5_llm_agent_aa_${agent_tau_name}_user_simulator_${user_tau_name}_temperature1"

  tau2 run \
    --domain airline \
    --num-trials 5 \
    --agent llm_agent_aa \
    --agent-llm "${agent_tau_name}" \
    --user-llm "${user_tau_name}" \
    --save-to "AA_airline_trial_5_llm_agent_aa_${agent_tau_name}_user_simulator_${user_tau_name}_temperature1"

  tau2 run \
    --domain telecom \
    --num-trials 5 \
    --agent llm_agent_aa \
    --agent-llm "${agent_tau_name}" \
    --user-llm "${user_tau_name}" \
    --save-to "AA_telecom_trial_5_llm_agent_aa_${agent_tau_name}_user_simulator_${user_tau_name}_temperature1"    
}

#########################
# 主流程
#########################

echo "==== 启动固定 user_simulator(32B) vLLM ===="
start_user_vllm
wait_for_vllm_ready "${USER_PORT}"

# 依次跑 72B / 32B / 14B / 7B 作为 agent
for idx in "${!AGENT_MODEL_PATHS[@]}"; do
  MODEL_PATH="${AGENT_MODEL_PATHS[$idx]}"
  AGENT_TAU_NAME="${AGENT_TAU_NAMES[$idx]}"
  TP_SIZE="${AGENT_TP_SIZES[$idx]}"

  echo
  echo "==============================="
  echo "  开始运行 agent 模型: ${MODEL_PATH}"
  echo "  tau2 agent 名称:      ${AGENT_TAU_NAME}"
  echo "  tau2 user 名称(固定): ${USER_TAU_NAME}"
  echo "==============================="

  # 启动 agent vLLM
  start_agent_vllm "${MODEL_PATH}" "${TP_SIZE}"
  wait_for_vllm_ready "${AGENT_PORT}"

  # 跑 tau2（agent 当前模型, user 固定 32B）
  run_tau2_for_pair "${AGENT_TAU_NAME}" "${USER_TAU_NAME}"

  # 关掉 agent vLLM，准备下一个模型
  stop_vllm "${AGENT_VLLM_PID}" "agent"
  AGENT_VLLM_PID=""
  echo "==== agent 模型 ${MODEL_PATH} 已完成所有 tau2 任务 ===="
done

echo "==== 所有 agent baseline 跑完，关闭 user_simulator vLLM ===="
stop_vllm "${USER_VLLM_PID}" "user"
USER_VLLM_PID=""

echo "🎉 所有实验完成：user_simulator 固定 32B，agent 72/32/14/7B 基线全部跑完！"
