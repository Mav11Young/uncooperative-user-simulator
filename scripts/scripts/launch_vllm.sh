#!/bin/bash

# 获取项目根目录（脚本位于 scripts/scripts/，向上两级到项目根）
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"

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

# 获取模型路径（从 src/tau2/config.py 的 LOCAL_MODEL_PATHS 解析）
GET_MODEL_PATH_SCRIPT="${SCRIPT_DIR}/get_model_path.sh"
if [ ! -x "${GET_MODEL_PATH_SCRIPT}" ]; then
    echo "Error: get_model_path script not found or not executable: ${GET_MODEL_PATH_SCRIPT}" >&2
    exit 1
fi
MODEL_PATH=$("${GET_MODEL_PATH_SCRIPT}" "$model_name" "${PROJECT_ROOT}")
if [ -z "${MODEL_PATH}" ]; then
    echo "Error: empty model path for model: ${model_name}" >&2
    exit 1
fi
LOG_FILE="/public/home/sjtu_yangzixu/tzy_workspace/Tau2-bench/scripts/logs/vllm_${model_name}.log"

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
        --served-model-name "${model_name}" \
        --enable-auto-tool-choice \
        --tool-call-parser "pythonic" \
        --tensor-parallel-size ${num_gpus} \
        --max-model-len 32768 \
        --gpu-memory-utilization 0.85 \
        --enable-chunked-prefill \
        --host 0.0.0.0 \
        --port ${port} \
        > "${LOG_FILE}" 2>&1
else
    # 其他模型使用默认配置
    CUDA_VISIBLE_DEVICES=${gpus} python -m vllm.entrypoints.openai.api_server \
        --model "${MODEL_PATH}" \
        --served-model-name "${model_name}" \
        --enable-auto-tool-choice \
        --tool-call-parser "pythonic" \
        --tensor-parallel-size ${num_gpus} \
        --host 0.0.0.0 \
        --port ${port} \
        > "${LOG_FILE}" 2>&1
fi