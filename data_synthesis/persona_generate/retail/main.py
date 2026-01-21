import os
import sys
import json
from pathlib import Path

# 添加项目根目录到 Python 路径
project_root = Path(__file__).parent.parent.parent
sys.path.insert(0, str(project_root))

from data_synthesis.persona_generate.retail.prompt import build_persona_prompt
from data_synthesis.utils import load_json, dump_json

SOURCE_DATA_PATH = 'data_synthesis/retail/data'
TARGET_DATA_PATH = '/public/home/sjtu_zhenghang/workspace/UserSimulator/data/synthetic_data_persona/retail_synthetic'

task_split = ["easy", "medium", "hard", "expert"]
for split in task_split:
    source_file = f"{SOURCE_DATA_PATH}/retail_{split}_solvable_100samples.json"
    target_file = f"{TARGET_DATA_PATH}/retail_{split}_100samples/test.jsonl"
    os.makedirs(os.path.dirname(target_file), exist_ok=True)
    data = load_json(source_file)
    persona_data = []
    for item in data:
        user_scenario = item['user_scenario']["instructions"]
        user_scenario = json.dumps(user_scenario, ensure_ascii=False, indent=4)
        prompt = build_persona_prompt(user_scenario)
        persona_data.append({
            "input": prompt,
            "task_id": item['id']
        })
    dump_json(persona_data, target_file, line_by_line=True)
    print(f"Processed {split}: {len(persona_data)} tasks saved to {target_file}")

