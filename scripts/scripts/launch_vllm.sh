#!/bin/bash

# 检查是否传入了足够的参数
if [ "$#" -ne 3 ]; then
    echo "Usage: $0 <gpus> <model_name> <port>"
    echo "Example: $0 0,1 qwen-2.5-14b 8007"
    echo "Example: $0 0,1,2,3,4,5,6,7 qwen3-moe-235b 8006"
    exit 1
fi

# 获取参数
gpus=$1
model_name=$2
port=$3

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

# 计算 GPU 数量
num_gpus=$(echo "$gpus" | awk -F',' '{print NF}')

# 获取模型路径
MODEL_PATH=$(get_model_path "$model_name")
LOG_FILE="/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench/scripts/logs/vllm_${model_name}.log"

echo "=== Launching vLLM ==="
echo "Model Name: ${model_name}"
echo "GPUs: $gpus (Count: $num_gpus)"
echo "Model Path: ${MODEL_PATH}"
echo "Port: ${port}"
echo "Log file: ${LOG_FILE}"
echo "======================"

if is_large_model "$model_name"; then
    # 235B 模型使用特殊配置
    CUDA_VISIBLE_DEVICES=${gpus} python -m vllm.entrypoints.openai.api_server \
        --model "${MODEL_PATH}" \
        --enable-auto-tool-choice \
        --tool-call-parser "pythonic" \
        --tensor-parallel-size ${num_gpus} \
        --max-model-len 32768 \
        --max-num-batched-tokens 131072 \
        --max-num-seqs 32 \
        --gpu-memory-utilization 0.85 \
        --enable-chunked-prefill \
        --host 0.0.0.0 \
        --port ${port} \
        > "${LOG_FILE}" 2>&1
else
    # 其他模型使用默认配置
    CUDA_VISIBLE_DEVICES=${gpus} python -m vllm.entrypoints.openai.api_server \
        --model "${MODEL_PATH}" \
        --enable-auto-tool-choice \
        --tool-call-parser "pythonic" \
        --tensor-parallel-size ${num_gpus} \
        --host 0.0.0.0 \
        --port ${port} \
        > "${LOG_FILE}" 2>&1
fi