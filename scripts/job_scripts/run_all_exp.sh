#!/usr/bin/env bash
set -u  # 遇到未定义变量报错，但不设置 -e，由 supervisor 自己处理退出码

#########################
# 全局配置
#########################
CONDA_PATH="/public/home/sjtu_zhenghang/anaconda3/etc/profile.d/conda.sh"
MODELS_ROOT="/public/home/sjtu_zhenghang/workspace/models/hf_models/Qwen"
LOG_DIR="/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench/scripts/logs"

# 确保日志目录存在
mkdir -p "${LOG_DIR}"

# 端口配置 (根据要求：User 8006, Agent 8007)
# USER_PORT=8001
# AGENT_PORT=8001
USER_PORT=8007
AGENT_PORT=8006

# Host 配置 (可以设置为远程机器 IP 或 hostname)
# 如果设置为远程机器，则不会启动 vLLM 服务，只检查服务是否可用
AGENT_HOST="10.10.10.12"  # 默认本地，可以设置为远程 IP，如 "192.168.1.100"
# AGENT_HOST="localhost"  # 默认本地，可以设置为远程 IP，如 "192.168.1.100"
USER_HOST="localhost"   # 默认本地，可以设置为远程 IP，如 "192.168.1.101"

# 显卡分配
AGENT_GPUS="0,1,2,3,4,5,6,7"
# Agent 模型名称（直接使用 config.py 中的模型名称）
AGENT_MODEL_NAME="qwen3-moe-235b"
# 示例：AGENT_MODEL_NAME="qwen-2.5-72b"
# 示例：AGENT_MODEL_NAME="qwen3-moe-30b"

# User 轮换模型列表（直接使用 config.py 中的模型名称）
# USER_MODEL_NAMES=("qwen3-moe-235b" "qwen3-moe-30b" "qwen-2.5-72b" "qwen-2.5-32b" "qwen-2.5-14b" "qwen-2.5-7b")
# USER_MODEL_NAMES=("qwen3-moe-30b" "qwen-2.5-72b" "qwen-2.5-14b")
USER_MODEL_NAMES=("qwen3-moe-235b" "qwen-2.5-32b" "qwen-2.5-7b" "qwen-2.5-3b")
# USER_MODEL_NAMES=("qwen3-4b" "qwen3-8b" "qwen3-14b" "qwen3-32b")
USER_GPUS_DEFAULT="0,1,2,3,4,5,6,7"  # 默认使用所有 GPU
USER_GPUS_SMALL="0,1,2,3"  # 小模型（≤8B：3B, 7B, 8B等）只使用前 4 个 GPU

# 全局 PID 记录
USER_VLLM_PID=""
AGENT_VLLM_PID=""

#########################
# 加载 Conda
#########################
source "${CONDA_PATH}"

#########################
# 清理函数
#########################
cleanup() {
  echo "==== 触发全局清理 ===="
  if [[ -n "${USER_VLLM_PID}" ]]; then
    echo "Killing User vLLM (PID: ${USER_VLLM_PID})"
    kill "${USER_VLLM_PID}" >/dev/null 2>&1 || true
  fi
  if [[ -n "${AGENT_VLLM_PID}" ]]; then
    echo "Killing Agent vLLM (PID: ${AGENT_VLLM_PID})"
    kill "${AGENT_VLLM_PID}" >/dev/null 2>&1 || true
  fi
}

trap cleanup EXIT
trap 'echo "Interrupted!"; exit 130' INT TERM

#########################
# 函数：根据模型名称获取模型路径（基于 config.py 中的 LOCAL_MODEL_PATHS）
#########################
get_model_path() {
    local model_name="$1"
    case "$model_name" in
        "qwen-2.5-72b")
            echo "/public/home/sjtu_zhenghang/workspace/models/hf_models/Qwen/Qwen2.5-72B-Instruct"
            ;;
        "qwen-2.5-32b")
            echo "/public/home/sjtu_zhenghang/workspace/models/hf_models/Qwen/Qwen2.5-32B-Instruct"
            ;;
        "qwen-2.5-14b")
            echo "/public/home/sjtu_zhenghang/workspace/models/hf_models/Qwen/Qwen2.5-14B-Instruct"
            ;;
        "qwen-2.5-7b")
            echo "/public/home/sjtu_zhenghang/workspace/models/hf_models/Qwen/Qwen2.5-7B-Instruct"
            ;;
        "qwen-2.5-3b")
            echo "/public/home/sjtu_zhenghang/workspace/models/hf_models/Qwen/Qwen2.5-3B-Instruct"
            ;;
        "qwen-2.5-1.5b")
            echo "/public/home/sjtu_zhenghang/workspace/models/hf_models/Qwen/Qwen2.5-1.5B-Instruct"
            ;;
        "qwen-2.5-0.5b")
            echo "/public/home/sjtu_zhenghang/workspace/models/hf_models/Qwen/Qwen2.5-0.5B-Instruct"
            ;;
        "qwen3-4b")
            echo "/public/home/sjtu_zhenghang/workspace/models/hf_models/Qwen/Qwen3-4B"
            ;;
        "qwen3-8b")
            echo "/public/home/sjtu_zhenghang/workspace/models/hf_models/Qwen/Qwen3-8B"
            ;;
        "qwen3-14b")
            echo "/public/home/sjtu_zhenghang/workspace/models/hf_models/Qwen/Qwen3-14B"
            ;;
        "qwen3-32b")
            echo "/public/home/sjtu_zhenghang/workspace/models/hf_models/Qwen/Qwen3-32B"
            ;;
        "qwen3-moe-30b")
            echo "/public/home/sjtu_zhenghang/workspace/models/hf_models/Qwen/Qwen3-30B-A3B-Instruct-2507"
            ;;
        "qwen3-moe-235b")
            echo "/public/home/sjtu_zhenghang/workspace/models/hf_models/Qwen/Qwen3-235B-A22B-Instruct-2507"
            ;;
        *)
            echo "Error: Unknown model name: ${model_name}" >&2
            exit 1
            ;;
    esac
}

#########################
# 函数：从模型名称提取大小（用于判断是否需要特殊配置）
#########################
get_model_size() {
    local model_name="$1"
    # 提取模型大小，例如 "qwen-2.5-3b" -> "3", "qwen3-moe-235b" -> "235"
    echo "$model_name" | sed -E 's/.*-([0-9]+(\.[0-9]+)?)b$/\1/' | sed 's/\.//'
}

#########################
# 函数：判断模型是否需要特殊 vLLM 配置（如 235B）
#########################
is_large_model() {
    local model_name="$1"
    local size=$(get_model_size "$model_name")
    # 235B 模型需要特殊配置
    if [[ "$size" == "235" ]]; then
        return 0
    else
        return 1
    fi
}

#########################
# 函数：启动 vLLM
# 参数: 1=model_name, 2=gpus, 3=port, 4=role(user/agent)
#########################
start_vllm() {
    local model_name="$1"
    local gpus="$2"
    local port="$3"
    local role="$4"
    
    local model_path=$(get_model_path "$model_name")
    local log_file="${LOG_DIR}/vllm_${role}_${model_name}.log"
    
    # 计算 GPU 数量
    local num_gpus=$(echo "$gpus" | awk -F',' '{print NF}')

    echo "=== [${role^^}] Launching vLLM ==="
    echo "Model Name: ${model_name}"
    echo "GPUs: $gpus (Count: $num_gpus)"
    echo "Model Path: ${model_path}"
    echo "Port: ${port}"
    echo "Log: ${log_file}"

    conda activate vllm

    if is_large_model "$model_name"; then
        # 235B 模型使用特殊配置
        CUDA_VISIBLE_DEVICES=${gpus} python -m vllm.entrypoints.openai.api_server \
            --model "${model_path}" \
            --enable-auto-tool-choice \
            --tool-call-parser "pythonic" \
            --tensor-parallel-size ${num_gpus} \
            --max-model-len 32768 \
            --max-num-batched-tokens 131072 \
            --max-num-seqs 32 \
            --gpu-memory-utilization 0.85 \
            --enable-chunked-prefill \
            --host "0.0.0.0" \
            --port "${port}" \
            > "${log_file}" 2>&1 &
    else
        # 其他模型使用默认配置
        CUDA_VISIBLE_DEVICES=${gpus} python -m vllm.entrypoints.openai.api_server \
            --model "${model_path}" \
            --enable-auto-tool-choice \
            --tool-call-parser "pythonic" \
            --tensor-parallel-size ${num_gpus} \
            --host "0.0.0.0" \
            --port "${port}" \
            > "${log_file}" 2>&1 &
    fi
    
    local pid=$!
    echo "${role} vLLM PID = $pid"
    
    # 返回 PID 给调用者
    if [[ "$role" == "user" ]]; then
        USER_VLLM_PID=$pid
    else
        AGENT_VLLM_PID=$pid
    fi
}

#########################
# 函数：判断是否为本地主机
#########################
is_local_host() {
  local host="$1"
  # 检查是否为 localhost、127.0.0.1、0.0.0.0 或本机 IP
  if [[ "$host" == "localhost" ]] || \
     [[ "$host" == "127.0.0.1" ]] || \
     [[ "$host" == "0.0.0.0" ]] || \
     [[ -z "$host" ]]; then
    return 0  # 是本地主机
  else
    return 1  # 是远程主机
  fi
}

#########################
# 函数：根据 user 模型名称获取合适的 GPU 列表
#########################
get_user_gpus() {
  local model_name="$1"
  local size=$(get_model_size "$model_name")
  
  if [[ "$model_name" =~ (1\.5b|0\.5b)$ ]]; then
    echo "${USER_GPUS_SMALL}"
    return
  fi
  if [[ "$size" == "3" ]] || [[ "$size" == "7" ]]; then
    echo "${USER_GPUS_SMALL}"
  else
    echo "${USER_GPUS_DEFAULT}"
  fi
}

#########################
# 函数：检查 vLLM 服务是否已存在（快速检查，不等待）
#########################
check_vllm_service() {
  local host="$1"
  local port="$2"
  
  if curl -s "http://${host}:${port}/v1/models" > /dev/null 2>&1; then
    return 0  # 服务已存在
  else
    return 1  # 服务不存在
  fi
}

#########################
# 函数：等待 vLLM 就绪（支持远程 host）
#########################
wait_for_vllm_ready() {
  local host="$1"
  local port="$2"
  local role="$3"
  echo "==== Waiting for ${role} vLLM at ${host}:${port} ===="

  for i in {1..150}; do
    if curl -s "http://${host}:${port}/v1/models" > /dev/null 2>&1; then
      echo "${role} vLLM is Ready! ✅"
      return 0
    fi
    echo "Waiting for ${role} vLLM at ${host}:${port}... ($i/150)"
    sleep 10
  done

  echo "❌ Error: ${role} vLLM at ${host}:${port} is not available."
  exit 1
}

#########################
# 函数：运行 Tau2 实验 (Supervisor 模式)
#########################
run_tau_supervisor() {
    local user_model_name="$1"
    local agent_model_name="$2"
    local agent_host="$3"
    local current_user_host="$4"
    local current_user_port="$5"
    local user_simulator="$6"
    
    # 导出 API Base（使用正确的 host）
    export VLLM_API_BASE_USER="http://${current_user_host}:${current_user_port}/v1"
    export VLLM_API_BASE_AGENT="http://${agent_host}:${AGENT_PORT}/v1"
    
    echo ">>> API BASE USER:  $VLLM_API_BASE_USER"
    echo ">>> API BASE AGENT: $VLLM_API_BASE_AGENT"

    # 需要测试的 domain 列表
    local domains=("retail")
    # local domains=("retail" "airline")
    local trials=2
    local temperature=0.2

    conda activate taubench

    for domain in "${domains[@]}"; do
        echo "----------------------------------------------------------------"
        echo "Starting Experiment: Domain=${domain}, Agent=${agent_model_name}, User=${user_model_name}, User Simulator=${user_simulator}"
        echo "----------------------------------------------------------------"

        # Supervisor Loop: 崩溃重启逻辑
        while true; do
            echo "=== [Supervisor] Starting tau2 run ==="
            
            local save_dir="Base-${domain}"
            local exp_name="${save_dir}/trial_${trials}_llm_agent_${agent_model_name}_${user_simulator}_${user_model_name}_temperature${temperature}"
            # local exp_name="${save_dir}/trial_${trials}_llm_agent_${agent_model_name}_${user_simulator}_${user_model_name}_temperature${temperature}_test"
            local exp_log="logs/${exp_name}.log"
            mkdir -p "logs/${save_dir}"
            mkdir -p "data/simulations/${save_dir}"

            # 直接调用 tau2，避免多层 bash 调用导致的环境变量传递问题
            # 同时也对应了你提供的 run_exp.sh 逻辑
                # --num-tasks 2 \
            tau2 run \
                --domain "${domain}" \
                --num-trials "${trials}" \
                --user "${user_simulator}" \
                --agent-llm "${agent_model_name}" \
                --user-llm "${user_model_name}" \
                --max-concurrency 30 \
                --agent-llm-args "{\"temperature\": ${temperature}, \"max_tokens\": 4096}" \
                --user-llm-args "{\"temperature\": ${temperature}, \"max_tokens\": 4096}" \
                --save-to "${exp_name}" \
                > "${exp_log}" 2>&1

            EXIT_CODE=$?

            if [ $EXIT_CODE -eq 0 ]; then
                echo "=== [Supervisor] Task completed successfully. ==="
                break # 跳出 while 循环，进行下一个 domain
            else
                echo "=== [Supervisor] Script crashed with code $EXIT_CODE. Restarting in 10s... ==="
                sleep 10
            fi
        done
    done
}

#########################
# 主流程
#########################

# 1. 处理 Agent vLLM（根据 host 判断是否需要启动）
echo "###############################################"
echo "Agent vLLM Configuration: ${AGENT_MODEL_NAME}"
echo "Host: ${AGENT_HOST}, Port: ${AGENT_PORT}"
echo "###############################################"

if is_local_host "${AGENT_HOST}"; then
    echo "🖥️  Agent host is local. Checking if service already exists..."
    if check_vllm_service "${AGENT_HOST}" "${AGENT_PORT}"; then
        echo "✅ Agent vLLM service already exists at ${AGENT_HOST}:${AGENT_PORT}. Reusing it."
        echo "⚠️  Note: This service was not started by this script, so it will not be cleaned up."
        # 不设置 AGENT_VLLM_PID，这样 cleanup 就不会清理它
        AGENT_VLLM_PID=""
    else
        echo "🆕 Agent vLLM service not found. Starting new instance..."
        start_vllm "${AGENT_MODEL_NAME}" "${AGENT_GPUS}" "${AGENT_PORT}" "agent"
        wait_for_vllm_ready "${AGENT_HOST}" "${AGENT_PORT}" "agent"
    fi
else
    echo "🌐 Agent host is remote (${AGENT_HOST}). Skipping vLLM startup."
    echo "🔍 Checking if Agent vLLM service is available..."
    wait_for_vllm_ready "${AGENT_HOST}" "${AGENT_PORT}" "agent"
    # 远程服务不设置 PID
    AGENT_VLLM_PID=""
fi

# 2. 轮流处理 User vLLM 并运行实验
for user_model_name in "${USER_MODEL_NAMES[@]}"; do
    echo "###############################################"
    echo "Starting Rotation: User Model = ${user_model_name}"
    echo "User Host: ${USER_HOST}, User Port: ${USER_PORT}"
    echo "###############################################"

    # 确定当前使用的 User host 和 port
    # if [[ "$user_model_name" == "$AGENT_MODEL_NAME" ]]; then
    if false; then
        # 如果模型名称相同，可以复用 Agent 服务（无论本地还是远程）
        echo "♻️  User model matches Agent (${user_model_name})."
        echo "♻️  REUSING existing Agent vLLM endpoint (${AGENT_HOST}:${AGENT_PORT})."
        CURRENT_USER_HOST="${AGENT_HOST}"
        CURRENT_USER_PORT="${AGENT_PORT}"
        USER_SHOULD_CLEANUP=false
    else
        # 使用独立的 User 配置
        CURRENT_USER_HOST="${USER_HOST}"
        CURRENT_USER_PORT="${USER_PORT}"
        
        if is_local_host "${USER_HOST}"; then
            echo "🆕 User model (${user_model_name}) differs from Agent."
            echo "🔍 Checking if User vLLM service already exists at ${USER_HOST}:${USER_PORT}..."
            if check_vllm_service "${USER_HOST}" "${USER_PORT}"; then
                echo "✅ User vLLM service already exists at ${USER_HOST}:${USER_PORT}. Reusing it."
                echo "⚠️  Note: This service was not started by this script, so it will not be cleaned up."
                # 不设置 USER_VLLM_PID，这样 cleanup 就不会清理它
                USER_VLLM_PID=""
                USER_SHOULD_CLEANUP=false
            else
                echo "🆕 User vLLM service not found. Starting new instance..."
                # 根据模型名称动态分配 GPU
                user_gpus=$(get_user_gpus "${user_model_name}")
                echo "📌 Allocating GPUs for User model (${user_model_name}): ${user_gpus}"
                start_vllm "${user_model_name}" "${user_gpus}" "${USER_PORT}" "user"
                wait_for_vllm_ready "${USER_HOST}" "${USER_PORT}" "user"
                USER_SHOULD_CLEANUP=true
            fi
        else
            echo "🌐 User host is remote (${USER_HOST}). Skipping vLLM startup."
            echo "🔍 Checking if User vLLM service is available..."
            wait_for_vllm_ready "${USER_HOST}" "${USER_PORT}" "user"
            USER_SHOULD_CLEANUP=false
            # 远程服务不设置 PID
            USER_VLLM_PID=""
        fi
    fi

    # 运行实验 (包含 Supervisor 逻辑)
    # run_tau_supervisor "${user_model_name}" "${AGENT_MODEL_NAME}" "${AGENT_HOST}" "${CURRENT_USER_HOST}" "${CURRENT_USER_PORT}" "user_simulator"
    # run_tau_supervisor "${user_model_name}" "${AGENT_MODEL_NAME}" "${AGENT_HOST}" "${CURRENT_USER_HOST}" "${CURRENT_USER_PORT}" "prompt_stack_user_simulator_v2"
    # run_tau_supervisor "${user_model_name}" "${AGENT_MODEL_NAME}" "${AGENT_HOST}" "${CURRENT_USER_HOST}" "${CURRENT_USER_PORT}" "prompt_stack_user_simulator_v3"
    # run_tau_supervisor "${user_model_name}" "${AGENT_MODEL_NAME}" "${AGENT_HOST}" "${CURRENT_USER_HOST}" "${CURRENT_USER_PORT}" "prompt_stack_user_simulator_tool_v0"
    # run_tau_supervisor "${user_model_name}" "${AGENT_MODEL_NAME}" "${AGENT_HOST}" "${CURRENT_USER_HOST}" "${CURRENT_USER_PORT}" "prompt_stack_user_simulator_tool_v1"
    run_tau_supervisor "${user_model_name}" "${AGENT_MODEL_NAME}" "${AGENT_HOST}" "${CURRENT_USER_HOST}" "${CURRENT_USER_PORT}" "prompt_stack_user_simulator_tool_v2"

    ### 仅在本地启动且模型不一致（即启动了独立 User 服务）时才执行清理
    if [[ "${USER_SHOULD_CLEANUP}" == "true" ]] && [[ -n "${USER_VLLM_PID}" ]]; then
        echo "🧹 Stopping User vLLM (PID: ${USER_VLLM_PID}) that was started by this script..."
        kill "${USER_VLLM_PID}"
        wait "${USER_VLLM_PID}" 2>/dev/null || true
        USER_VLLM_PID=""
        sleep 20 # 给显存释放留点时间
    else
        if [[ "$user_model_name" == "$AGENT_MODEL_NAME" ]]; then
            echo "♻️  Skipping cleanup: User service is shared with Agent."
        elif ! is_local_host "${USER_HOST}"; then
            echo "♻️  Skipping cleanup: User service is remote."
        else
            echo "♻️  Skipping cleanup: User service was already running (not started by this script)."
        fi
    fi
    
done