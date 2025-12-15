#!/bin/bash

# 检查是否传入了足够的参数
if [ "$#" -ne 2 ]; then
    echo "Usage: $0 <gpus> <model_size>"
    echo "Example: $0 0,1 14"
    exit 1
fi

# 获取参数
gpus=$1
model_size=$2

# 计算 GPU 数量
num_gpus=$(echo "$gpus" | awk -F',' '{print NF}')

# 构造模型路径和日志路径
MODEL_PATH="/public/home/sjtu_zhenghang/workspace/models/hf_models/Qwen/Qwen2.5-${model_size}B-Instruct"
LOG_FILE="/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench/scripts/scripts/vllm_logs/qwen2.5-${model_size}b.log"

echo "=== Launching vLLM ==="
echo "GPUs: $gpus (Count: $num_gpus)"
echo "Model: Qwen2.5-${model_size}B-Instruct"
echo "Log file: $LOG_FILE"
echo "======================"

# 启动命令
CUDA_VISIBLE_DEVICES=${gpus} python -m vllm.entrypoints.openai.api_server \
    --model "${MODEL_PATH}" \
    --enable-auto-tool-choice \
    --tool-call-parser "pythonic" \
    --tensor-parallel-size ${num_gpus} \
    --host 0.0.0.0 \
    --port 8007 \
    > "${LOG_FILE}" 2>&1