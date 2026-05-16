#!/usr/bin/env bash
set -u

#########################
# 全局配置
#########################
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
CONDA_PATH="${CONDA_PATH:-$(conda info --base 2>/dev/null)/etc/profile.d/conda.sh}"
GET_MODEL_PATH_SCRIPT="${PROJECT_ROOT}/scripts/scripts/get_model_path.sh"
LOG_DIR="${PROJECT_ROOT}/scripts/logs"
mkdir -p "${LOG_DIR}"

# 实验配置（从环境变量读取，带默认值）
DOMAIN="${DOMAIN:-airline}"
NUM_TRIALS="${NUM_TRIALS:-1}"
NUM_TASKS="${NUM_TASKS:-1}"
USER_IMPL="${USER_IMPL:-user_simulator}"
QUICK_30B_ONLY="${QUICK_30B_ONLY:-false}"

# Agent vLLM（远程节点，已在运行）
AGENT_MODEL_NAME="${AGENT_MODEL_NAME:-qwen3-moe-235b}"
AGENT_HOST="${AGENT_HOST:-127.0.0.1}"
AGENT_PORT="${AGENT_PORT:-8006}"

# User vLLM（本地启动）
USER_MODEL_NAME="${USER_MODEL_NAME:-qwen3-moe-30b}"
USER_HOST="${USER_HOST:-127.0.0.1}"
USER_PORT="${USER_PORT:-8007}"
USER_GPUS="${USER_GPUS:-0,1}"

# Unify all user-side helper / functional LLM calls onto the same user model service unless explicitly overridden.
export FUNCTIONAL_MODEL="${FUNCTIONAL_MODEL:-${USER_MODEL_NAME}}"

# 全局 PID 记录
USER_VLLM_PID=""

source "${CONDA_PATH}"

#########################
# 工具函数
#########################
cleanup() {
  echo "==== 清理 ===="
  if [[ -n "${USER_VLLM_PID}" ]]; then
    echo "Killing user vLLM (PID: ${USER_VLLM_PID})"
    kill "${USER_VLLM_PID}" >/dev/null 2>&1 || true
    wait "${USER_VLLM_PID}" 2>/dev/null || true
    USER_VLLM_PID=""
  fi
}
trap cleanup EXIT
trap 'echo "Interrupted!"; exit 130' INT TERM

check_vllm_service() {
  local host="$1"
  local port="$2"
  curl -sf "http://${host}:${port}/v1/models" >/dev/null 2>&1
}

wait_for_vllm_ready() {
  local host="$1"
  local port="$2"
  local role="$3"
  echo "==== 等待 ${role} vLLM (${host}:${port}) ===="
  for i in {1..150}; do
    if check_vllm_service "${host}" "${port}"; then
      echo "${role} vLLM ready ✅"
      return 0
    fi
    echo "Waiting ${role} vLLM... (${i}/150)"
    sleep 10
  done
  echo "❌ ${role} vLLM not ready: ${host}:${port}"
  return 1
}

check_vllm_inference_ready() {
  local host="$1"
  local port="$2"
  local model_name="$3"
  local model_path
  model_path=$("${GET_MODEL_PATH_SCRIPT}" "${model_name}" "${PROJECT_ROOT}")

  # 兼容两类 server model id：
  # 1) served-model-name（短名，如 qwen3-moe-30b）
  # 2) 默认 model path（完整路径）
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

wait_for_vllm_inference_ready() {
  local host="$1"
  local port="$2"
  local model_name="$3"
  local role="$4"
  echo "==== 等待 ${role} vLLM 推理可用 (${host}:${port}, model=${model_name}) ===="
  for i in {1..90}; do
    if check_vllm_inference_ready "${host}" "${port}" "${model_name}"; then
      echo "${role} vLLM inference ready ✅"
      return 0
    fi
    echo "Waiting ${role} inference ready... (${i}/90)"
    sleep 5
  done
  echo "❌ ${role} vLLM inference not ready: ${host}:${port}, model=${model_name}"
  return 1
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

  echo "Found existing process(es) on port ${port}: ${pids}"
  # shellcheck disable=SC2086
  kill ${pids} >/dev/null 2>&1 || true
  sleep 3
  # shellcheck disable=SC2086
  kill -9 ${pids} >/dev/null 2>&1 || true
  sleep 1
}

get_model_size() {
  local model_name="$1"
  local size
  size=$(echo "${model_name}" | sed -E 's/.*-([0-9]+(\.[0-9]+)?)b-.*/\1/')
  if [[ "${size}" == "${model_name}" ]]; then
    size=$(echo "${model_name}" | sed -E 's/.*-([0-9]+(\.[0-9]+)?)b$/\1/')
  fi
  echo "${size}" | sed 's/\.//'
}

is_large_model() {
  local model_name="$1"
  local size
  size=$(get_model_size "${model_name}")
  [[ "${size}" == "235" ]]
}

start_user_vllm() {
  local model_name="$1"
  local gpus="$2"
  local port="$3"
  local model_path
  model_path=$("${GET_MODEL_PATH_SCRIPT}" "${model_name}" "${PROJECT_ROOT}")
  local log_file="${LOG_DIR}/vllm_user_${model_name}.log"
  local num_gpus
  num_gpus=$(echo "${gpus}" | awk -F',' '{print NF}')

  echo "=== 启动 User vLLM ==="
  echo "Model: ${model_name}"
  echo "GPUs: ${gpus} (Count: ${num_gpus})"
  echo "Model Path: ${model_path}"
  echo "Port: ${port}"
  echo "Log: ${log_file}"
  echo "======================"

  conda activate "${VLLM_CONDA_ENV:-vllm}"

  if is_large_model "${model_name}"; then
    CUDA_VISIBLE_DEVICES="${gpus}" python -m vllm.entrypoints.openai.api_server \
      --model "${model_path}" \
      --served-model-name "${model_name}" \
      --enable-auto-tool-choice \
      --tool-call-parser "pythonic" \
      --tensor-parallel-size "${num_gpus}" \
      --max-model-len 32768 \
      --gpu-memory-utilization 0.85 \
      --enable-chunked-prefill \
      --host "0.0.0.0" \
      --port "${port}" \
      > "${log_file}" 2>&1 &
  else
    CUDA_VISIBLE_DEVICES="${gpus}" python -m vllm.entrypoints.openai.api_server \
      --model "${model_path}" \
      --served-model-name "${model_name}" \
      --enable-auto-tool-choice \
      --tool-call-parser "pythonic" \
      --tensor-parallel-size "${num_gpus}" \
      --host "0.0.0.0" \
      --port "${port}" \
      > "${log_file}" 2>&1 &
  fi

  USER_VLLM_PID=$!
  echo "User vLLM started: PID=${USER_VLLM_PID}"
}

#########################
# 主流程
#########################
cd "${PROJECT_ROOT}" || exit 1

# 快速自检模式：仅启动本地 30b，同时作为 agent/user 两端
if [[ "${QUICK_30B_ONLY}" == "true" ]]; then
  AGENT_MODEL_NAME="${USER_MODEL_NAME}"
  AGENT_HOST="${USER_HOST}"
  AGENT_PORT="${USER_PORT}"
fi

echo "==================================================="
echo "DOMAIN=${DOMAIN}, NUM_TRIALS=${NUM_TRIALS}, NUM_TASKS=${NUM_TASKS}"
echo "AGENT=${AGENT_MODEL_NAME} @ ${AGENT_HOST}:${AGENT_PORT}"
echo "USER=${USER_MODEL_NAME} @ ${USER_HOST}:${USER_PORT}"
echo "USER_IMPL=${USER_IMPL}"
echo "QUICK_30B_ONLY=${QUICK_30B_ONLY}"
echo "==================================================="

# 1. Agent 检查（快速模式跳过远程依赖）
if [[ "${QUICK_30B_ONLY}" == "true" ]]; then
  echo "--- QUICK_30B_ONLY=true：跳过远程 235b 检查，agent/user 复用本地 30b ---"
else
  echo "--- 检查 Agent vLLM ---"
  wait_for_vllm_ready "${AGENT_HOST}" "${AGENT_PORT}" "agent" || {
    echo "❌ Agent vLLM 未就绪，退出"
    exit 1
  }
fi

# 2. 启动 User vLLM（本地）
echo "--- 启动 User vLLM ---"
if check_vllm_service "${USER_HOST}" "${USER_PORT}"; then
  echo "User vLLM 已在运行 (${USER_HOST}:${USER_PORT})，复用"
  USER_VLLM_PID=""
else
  start_user_vllm "${USER_MODEL_NAME}" "${USER_GPUS}" "${USER_PORT}"
  wait_for_vllm_ready "${USER_HOST}" "${USER_PORT}" "user" || {
    echo "❌ User vLLM 启动失败，退出"
    exit 1
  }
fi

# 2.1 仅 /v1/models 可访问还不够，要求对目标模型真实推理成功
if ! wait_for_vllm_inference_ready "${USER_HOST}" "${USER_PORT}" "${USER_MODEL_NAME}" "user"; then
  echo "⚠️ User vLLM 已存在但不可推理，尝试重启本地 user vLLM..."
  kill_local_service_on_port "${USER_PORT}"
  USER_VLLM_PID=""
  start_user_vllm "${USER_MODEL_NAME}" "${USER_GPUS}" "${USER_PORT}"
  wait_for_vllm_ready "${USER_HOST}" "${USER_PORT}" "user" || {
    echo "❌ User vLLM 重启后仍未启动成功，退出"
    exit 1
  }
  wait_for_vllm_inference_ready "${USER_HOST}" "${USER_PORT}" "${USER_MODEL_NAME}" "user" || {
    echo "❌ User vLLM 重启后模型仍不可推理，退出"
    exit 1
  }
fi

# 3. 设置环境变量让 tau2 连到正确的 vLLM 端点
export VLLM_API_BASE_AGENT="http://${AGENT_HOST}:${AGENT_PORT}/v1"
export VLLM_API_BASE_USER="http://${USER_HOST}:${USER_PORT}/v1"

echo "--- VLLM_API_BASE_AGENT=${VLLM_API_BASE_AGENT}"
echo "--- VLLM_API_BASE_USER=${VLLM_API_BASE_USER}"

# 4. 切到 tau2 环境运行实验
conda activate "${TAU2_CONDA_ENV:-tau2}"

echo "--- 开始 tau2 run ---"
tau2 run \
  --domain "${DOMAIN}" \
  --agent-llm "${AGENT_MODEL_NAME}" \
  --user-llm "${USER_MODEL_NAME}" \
  --user "${USER_IMPL}" \
  --num-trials "${NUM_TRIALS}" \
  --num-tasks "${NUM_TASKS}"

EXIT_CODE=$?

echo "--- tau2 run 完成，exit code=${EXIT_CODE} ---"
exit ${EXIT_CODE}
