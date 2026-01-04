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
USER_PORT=8006
AGENT_PORT=8007
HOST="0.0.0.0"

# 显卡分配
AGENT_GPUS="0,1,2,3"
AGENT_SIZE="30"
AGENT_LLM_TYPE="qwen3-moe"

# User 轮换模型列表 (你可以根据需要调整顺序或删减)
# 注意：确保 72B 作为 user 时 GPU 2,3 显存足够，如果不够可能需要调整策略
# USER_MODEL_SIZES=("72") 
# USER_MODEL_SIZES=("3" "7" "14" "32" "72") 
USER_MODEL_SIZES=("32") 
USER_GPUS="4,5,6,7"
USER_LLM_TYPE="qwen-2.5"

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
# 函数：启动 vLLM
# 参数: 1=model_size, 2=gpus, 3=port, 4=role(user/agent)
#########################
start_vllm() {
    local size="$1"
    local gpus="$2"
    local port="$3"
    local role="$4"
    local llm_type="$5"
    
    local model_short_name="${llm_type}-${size}b" # 映射为短名字供 tau2 调用

    if [[ "$llm_type" == "qwen3-moe" ]]; then
        local model_path="${MODELS_ROOT}/Qwen3-${size}B-A3B-Instruct-2507"
    else
        local model_path="${MODELS_ROOT}/Qwen2.5-${size}B-Instruct"
    fi

    local log_file="${LOG_DIR}/vllm_${role}_${model_short_name}.log"
    
    # 计算 GPU 数量
    local num_gpus=$(echo "$gpus" | awk -F',' '{print NF}')

    echo "=== [${role^^}] Launching vLLM ==="
    echo "GPUs: $gpus (Count: $num_gpus)"
    echo "Model: ${model_path}"
    echo "Port: ${port}"
    echo "Log: ${log_file}"

    conda activate vllm

    CUDA_VISIBLE_DEVICES=${gpus} python -m vllm.entrypoints.openai.api_server \
        --model "${model_path}" \
        --enable-auto-tool-choice \
        --tool-call-parser "pythonic" \
        --tensor-parallel-size ${num_gpus} \
        --host "${HOST}" \
        --port "${port}" \
        > "${log_file}" 2>&1 &
    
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
# 函数：等待 vLLM 就绪
#########################
wait_for_vllm_ready() {
  local port="$1"
  local role="$2"
  echo "==== Waiting for ${role} vLLM at port ${port} ===="

  for i in {1..120}; do
    if curl -s "http://127.0.0.1:${port}/v1/models" > /dev/null 2>&1; then
      echo "${role} vLLM is Ready! ✅"
      return 0
    fi
    echo "Waiting for ${role} vLLM... ($i/120)"
    sleep 5
  done

  echo "❌ Error: ${role} vLLM failed to start."
  exit 1
}

#########################
# 函数：运行 Tau2 实验 (Supervisor 模式)
#########################
run_tau_supervisor() {
    local user_size="$1"
    local agent_size="$2"
    local current_user_port="$3"
    local user_simulator="$4"
    local agent_llm_type="$5"
    local user_llm_type="$6"

    # 构造短名称
    local agent_model_name="${agent_llm_type}-${agent_size}b"
    local user_model_name="${user_llm_type}-${user_size}b"
    
    # 导出 API Base
    export VLLM_API_BASE_USER="http://${HOST}:${current_user_port}/v1"
    export VLLM_API_BASE_AGENT="http://${HOST}:${AGENT_PORT}/v1"
    
    echo ">>> API BASE USER:  $VLLM_API_BASE_USER"
    echo ">>> API BASE AGENT: $VLLM_API_BASE_AGENT"

    # 需要测试的 domain 列表
    local domains=("retail_synthetic")
    # local domains=("retail" "airline")
    local splits=("easy" "medium" "hard" "expert")
    local trials=5
    local temperature=0.2

    conda activate taubench

    for domain in "${domains[@]}"; do
        echo "----------------------------------------------------------------"
        echo "Starting Experiment: Domain=${domain}, Agent=${agent_model_name}, User=${user_model_name}"
        echo "----------------------------------------------------------------"

        for split in "${splits[@]}"; do
            echo ">>> Using Split: ${split} <<<"

            # Supervisor Loop: 崩溃重启逻辑
            while true; do
                echo "=== [Supervisor] Starting tau2 run ==="
                
                local exp_name="Base-${domain}-${split}/trial_${trials}_llm_agent_${agent_model_name}_${user_simulator}_${user_model_name}_temperature${temperature}"
                local exp_log="logs/${exp_name}.log"
                mkdir -p "logs/Base-${domain}-${split}"
                mkdir -p "data/simulations/Base-${domain}-${split}"

                # 直接调用 tau2，避免多层 bash 调用导致的环境变量传递问题
                # 同时也对应了你提供的 run_exp.sh 逻辑
                tau2 run \
                    --domain "${domain}" \
                    --num-trials "${trials}" \
                    --user "${user_simulator}" \
                    --agent-llm "${agent_model_name}" \
                    --user-llm "${user_model_name}" \
                    --max-concurrency 30 \
                    --agent-llm-args "{\"temperature\": ${temperature}, \"max_tokens\": 2048}" \
                    --user-llm-args "{\"temperature\": ${temperature}, \"max_tokens\": 2048}" \
                    --save-to "${exp_name}" \
                    --task-split-name "${split}" \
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
    done
}

#########################
# 主流程
#########################

# 1. 启动固定的 Agent vLLM (72B)
echo "###############################################"
echo "Starting Fixed Agent vLLM (${AGENT_SIZE})"
echo "###############################################"
start_vllm "${AGENT_SIZE}" "${AGENT_GPUS}" "${AGENT_PORT}" "agent" "${AGENT_LLM_TYPE}"
wait_for_vllm_ready "${AGENT_PORT}" "agent"

# 2. 轮流启动 User vLLM 并运行实验
for u_size in "${USER_MODEL_SIZES[@]}"; do
    echo "###############################################"
    echo "Starting Rotation: User Model = ${u_size}B"
    echo "###############################################"

    if [[ "$u_size" == "$AGENT_SIZE" ]]; then
        # 此时不需要启动新的 vLLM，也不需要等待
        echo "♻️  User model size matches Agent ($u_size B)."
        echo "♻️  REUSING existing Agent vLLM endpoint (Port $AGENT_PORT)."
        
        # 将当前要使用的 user 端口指向 Agent 端口
        CURRENT_USER_PORT=$AGENT_PORT
        
    else
        echo "🆕 User model size ($u_size B) differs from Agent."
        echo "🆕 Starting separate User vLLM instance (Port $USER_PORT)."
        
        # 使用独立的 User 端口
        CURRENT_USER_PORT=$USER_PORT
        start_vllm "${u_size}" "${USER_GPUS}" "${USER_PORT}" "user" "${USER_LLM_TYPE}"
        wait_for_vllm_ready "${USER_PORT}" "user"
    fi

    # 运行实验 (包含 Supervisor 逻辑)
    run_tau_supervisor "${u_size}" "${AGENT_SIZE}" "${CURRENT_USER_PORT}" "prompt_stack_user_simulator_v2" "${AGENT_LLM_TYPE}" "${USER_LLM_TYPE}"
    run_tau_supervisor "${u_size}" "${AGENT_SIZE}" "${CURRENT_USER_PORT}" "user_simulator" "${AGENT_LLM_TYPE}" "${USER_LLM_TYPE}"

    ### 仅在模型不一致（即启动了独立 User 服务）时才执行清理
    if [[ "$u_size" != "$AGENT_SIZE" ]]; then
        echo "Stopping User vLLM (PID: ${USER_VLLM_PID})..."
        kill "${USER_VLLM_PID}"
        wait "${USER_VLLM_PID}" 2>/dev/null || true
        USER_VLLM_PID=""
        sleep 20 # 给显存释放留点时间
    else
        echo "♻️  Skipping cleanup: User model shared Agent vLLM."
    fi
    
done