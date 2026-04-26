#!/bin/bash
# 根据模型名称从 src/tau2/config.py 的 LOCAL_MODEL_PATHS 解析并输出本地模型路径
# Usage: get_model_path.sh <model_name> [project_root]
#   若未传 project_root，则按脚本所在目录推导项目根（脚本在 scripts/scripts/ 下）

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEFAULT_PROJECT_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"

if [ "$#" -lt 1 ]; then
    echo "Usage: $0 <model_name> [project_root]" >&2
    exit 1
fi

model_name="$1"
project_root="${2:-${DEFAULT_PROJECT_ROOT}}"
config_py="${project_root}/src/tau2/config.py"

export model_name config_py
model_path=$(python3 - <<'PY'
import ast
import os
import sys

model_name = os.environ["model_name"]
config_py = os.path.expanduser(os.environ["config_py"])

try:
    with open(config_py, "r", encoding="utf-8") as f:
        source = f.read()
except FileNotFoundError:
    print(f"Error: config.py not found at {config_py}", file=sys.stderr)
    sys.exit(1)
except Exception as e:
    print(f"Error reading config.py: {e}", file=sys.stderr)
    sys.exit(1)

try:
    tree = ast.parse(source, filename=config_py)
    local_model_paths = None
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "LOCAL_MODEL_PATHS":
                    local_model_paths = ast.literal_eval(node.value)
                    break
        if local_model_paths is not None:
            break
except Exception as e:
    print(f"Error parsing LOCAL_MODEL_PATHS in config.py: {e}", file=sys.stderr)
    sys.exit(1)

if not isinstance(local_model_paths, dict):
    print("Error: LOCAL_MODEL_PATHS is missing or not a dict in config.py", file=sys.stderr)
    sys.exit(1)

path = local_model_paths.get(model_name)
if not path:
    print(
        "Error: Unknown model name: {}. Available models: {}".format(
            model_name, sorted(local_model_paths.keys())
        ),
        file=sys.stderr,
    )
    sys.exit(1)

print(path)
PY
)

if [ $? -ne 0 ]; then
    exit 1
fi
echo "${model_path}"
