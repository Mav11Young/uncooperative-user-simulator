#!/bin/bash
# 检查 launch_vllm.sh 启动的 vLLM 模型服务是否成功可用
# Usage: check_vllm_service.sh <host> <port> <model_name>
#   host: 服务地址，如 localhost 或 10.10.10.8
#   port: 服务端口，如 8006
#   model_name: 模型名称（与 models.json 中一致），用于解析模型路径并可选校验

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
GET_MODEL_PATH_SCRIPT="${SCRIPT_DIR}/get_model_path.sh"

usage() {
    echo "Usage: $0 <host> <port> <model_name>"
    echo "  host:       vLLM 服务 host，如 localhost 或 10.10.10.8"
    echo "  port:       vLLM 服务端口，如 8006"
    echo "  model_name: 模型名称（与 models.json 一致），如 qwen3-moe-235b"
    echo ""
    echo "Example: $0 localhost 8007 qwen-2.5-14b"
    echo "Example: $0 10.10.10.8 8006 qwen3-moe-235b"
    exit 1
}

if [ "$#" -ne 3 ]; then
    usage
fi

HOST="$1"
PORT="$2"
MODEL_NAME="$3"

# 通过 get_model_path.sh 解析模型路径（校验模型名有效并用于后续可选校验）
MODEL_PATH=$("${GET_MODEL_PATH_SCRIPT}" "$MODEL_NAME" "${PROJECT_ROOT}")
echo "Expected model: ${MODEL_NAME} -> ${MODEL_PATH}"

# 检查 /v1/models 是否可访问（与 run_all_exp.sh 中 check_vllm_service / wait_for_vllm_ready 一致）
URL="http://${HOST}:${PORT}/v1/models"
TMP_JSON=$(mktemp)
trap 'rm -f "${TMP_JSON}"' EXIT

if ! curl -sf --connect-timeout 5 "${URL}" > "${TMP_JSON}" 2>/dev/null; then
    exit 1
fi

# 可选：校验返回的 model 与预期一致（vLLM 返回的 id 多为模型路径或最后一段）
if command -v python3 >/dev/null 2>&1; then
    export _CHECK_MODEL_PATH="${MODEL_PATH}"
    export _CHECK_MODEL_NAME="${MODEL_NAME}"
    export _CHECK_TMP_JSON="${TMP_JSON}"
    if python3 -c "
import json
import os
import sys
path = os.environ.get('_CHECK_MODEL_PATH', '')
name = os.environ.get('_CHECK_MODEL_NAME', '')
with open(os.environ.get('_CHECK_TMP_JSON', '')) as f:
    data = json.load(f)
models = data.get('data', [])
ids = [m.get('id', '') for m in models]
if any(path in i or name in i for i in ids):
    sys.exit(0)
if ids:
    print('⚠️  Service is up but reported model id(s):', ids, file=sys.stderr)
sys.exit(1)
" 2>/dev/null; then
        echo "✅ vLLM service at ${HOST}:${PORT} is available and model matches ${MODEL_NAME}."
    else
        echo "✅ vLLM service at ${HOST}:${PORT} is available (model id not verified)."
    fi
else
    echo "✅ vLLM service at ${HOST}:${PORT} is available."
fi
exit 0
