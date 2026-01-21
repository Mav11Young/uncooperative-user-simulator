from data_synthesis.nl_polish.retail.nlg_prompt import PROMPT_TEMPLATE
import os
from data_synthesis.utils import load_json, dump_json
import json

SOURCE_DATA_PATH = 'data_synthesis/retail/data'
TARGET_DATA_PATH = '/public/home/sjtu_zhenghang/workspace/UserSimulator/data/synthetic_data_polish/retail_synthetic'

task_split = ["easy", "medium", "hard", "expert"]
for split in task_split:
    source_file = f"{SOURCE_DATA_PATH}/retail_{split}_solvable_100samples.json"
    target_file = f"{TARGET_DATA_PATH}/retail_{split}_100samples/test.jsonl"
    os.makedirs(os.path.dirname(target_file), exist_ok=True)
    data = load_json(source_file)
    polished_data = []
    for item in data:
        user_scenario = item['user_scenario']["instructions"]
        user_scenario = json.dumps(user_scenario, ensure_ascii=False, indent=4)
        prompt = PROMPT_TEMPLATE.replace("{{USER_SCENARIO}}", user_scenario)
        polished_data.append({
            "input": prompt,
            "task_id": item['id']
        })
    dump_json(polished_data, target_file, line_by_line=True)