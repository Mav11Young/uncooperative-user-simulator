#!/bin/bash

# Resolve project root from scripts/scripts/.
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"

# Expect exactly: <gpus> <model_name> <port>
if [ "$#" -ne 3 ]; then
    echo "Usage: $0 <gpus> <model_name> <port>"
    echo "Example: $0 0,1 qwen-2.5-14b 8007"
    echo "Example: $0 0,1,2,3,4,5,6,7 qwen3-moe-235b 8006"
    exit 1
fi

gpus=$1
model_name=$2
port=$3

# Extract the numeric model size, e.g. qwen3-moe-235b -> 235.
get_model_size() {
    local model_name="$1"
    echo "$model_name" | sed -E 's/.*-([0-9]+(\.[0-9]+)?)b$/\1/' | sed 's/\.//'
}

# Keep the original special handling for the 235B model.
is_large_model() {
    local model_name="$1"
    local size
    size=$(get_model_size "$model_name")
    if [[ "$size" == "235" ]]; then
        return 0
    else
        return 1
    fi
}

is_moe_model() {
    local model_name="$1"
    [[ "$model_name" == *"moe"* ]]
}

configure_vllm_defaults() {
    local model_name="$1"
    local size="$2"

    VLLM_DEFAULT_MAX_MODEL_LEN=""
    VLLM_DEFAULT_GPU_MEMORY_UTILIZATION="0.90"
    VLLM_DEFAULT_MAX_NUM_SEQS=""
    VLLM_DEFAULT_ENABLE_CHUNKED_PREFILL="1"

    if is_large_model "$model_name"; then
        VLLM_DEFAULT_MAX_MODEL_LEN="32768"
        VLLM_DEFAULT_GPU_MEMORY_UTILIZATION="0.85"
        VLLM_DEFAULT_MAX_NUM_SEQS="64"
        return 0
    fi

    # qwen3-moe-30b has already been stable in this environment, so keep it
    # close to the old behavior. For dense agent models, tighten warmup and
    # context defaults to avoid sampler warmup OOM on 4 GPUs.
    if is_moe_model "$model_name"; then
        VLLM_DEFAULT_MAX_NUM_SEQS="128"
        return 0
    fi

    if [[ "$size" =~ ^[0-9]+$ ]]; then
        if (( size >= 32 )); then
            VLLM_DEFAULT_MAX_MODEL_LEN="12288"
            VLLM_DEFAULT_GPU_MEMORY_UTILIZATION="0.80"
            VLLM_DEFAULT_MAX_NUM_SEQS="32"
        elif (( size >= 14 )); then
            VLLM_DEFAULT_MAX_MODEL_LEN="16384"
            VLLM_DEFAULT_GPU_MEMORY_UTILIZATION="0.82"
            VLLM_DEFAULT_MAX_NUM_SEQS="48"
        elif (( size >= 8 )); then
            VLLM_DEFAULT_MAX_MODEL_LEN="16384"
            VLLM_DEFAULT_GPU_MEMORY_UTILIZATION="0.85"
            VLLM_DEFAULT_MAX_NUM_SEQS="64"
        else
            VLLM_DEFAULT_MAX_MODEL_LEN="16384"
            VLLM_DEFAULT_GPU_MEMORY_UTILIZATION="0.88"
            VLLM_DEFAULT_MAX_NUM_SEQS="128"
        fi
    else
        VLLM_DEFAULT_MAX_MODEL_LEN="16384"
        VLLM_DEFAULT_GPU_MEMORY_UTILIZATION="0.85"
        VLLM_DEFAULT_MAX_NUM_SEQS="64"
    fi
}

num_gpus=$(echo "$gpus" | awk -F',' '{print NF}')
size=$(get_model_size "$model_name")
configure_vllm_defaults "$model_name" "$size"

# Resolve the local model path from src/tau2/config.py.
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
LOG_FILE="${VLLM_LOG_FILE:-/public/home/sjtu_yangzixu/tzy_workspace/Tau2-bench/scripts/logs/vllm_${model_name}.log}"

MAX_MODEL_LEN="${VLLM_MAX_MODEL_LEN:-${VLLM_DEFAULT_MAX_MODEL_LEN}}"
GPU_MEMORY_UTILIZATION="${VLLM_GPU_MEMORY_UTILIZATION:-${VLLM_DEFAULT_GPU_MEMORY_UTILIZATION}}"
MAX_NUM_SEQS="${VLLM_MAX_NUM_SEQS:-${VLLM_DEFAULT_MAX_NUM_SEQS}}"
ENABLE_CHUNKED_PREFILL="${VLLM_ENABLE_CHUNKED_PREFILL:-${VLLM_DEFAULT_ENABLE_CHUNKED_PREFILL}}"

echo "=== Launching vLLM ==="
echo "Model Name: ${model_name}"
echo "GPUs: $gpus (Count: $num_gpus)"
echo "Model Path: ${MODEL_PATH}"
echo "Port: ${port}"
echo "Log file: ${LOG_FILE}"
echo "Config: max_model_len=${MAX_MODEL_LEN:-default}, gpu_memory_utilization=${GPU_MEMORY_UTILIZATION:-default}, max_num_seqs=${MAX_NUM_SEQS:-default}, chunked_prefill=${ENABLE_CHUNKED_PREFILL}"
echo "======================"

cmd=(python -m vllm.entrypoints.openai.api_server
    --model "${MODEL_PATH}"
    --served-model-name "${model_name}"
    --enable-auto-tool-choice
    --tool-call-parser "pythonic"
    --tensor-parallel-size "${num_gpus}"
    --host 0.0.0.0
    --port "${port}")

if [ -n "${MAX_MODEL_LEN}" ]; then
    cmd+=(--max-model-len "${MAX_MODEL_LEN}")
fi
if [ -n "${GPU_MEMORY_UTILIZATION}" ]; then
    cmd+=(--gpu-memory-utilization "${GPU_MEMORY_UTILIZATION}")
fi
if [ -n "${MAX_NUM_SEQS}" ]; then
    cmd+=(--max-num-seqs "${MAX_NUM_SEQS}")
fi
if [ "${ENABLE_CHUNKED_PREFILL}" = "1" ]; then
    cmd+=(--enable-chunked-prefill)
fi

env CUDA_VISIBLE_DEVICES="${gpus}" "${cmd[@]}" > "${LOG_FILE}" 2>&1
