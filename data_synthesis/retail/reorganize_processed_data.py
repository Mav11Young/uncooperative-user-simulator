import os
from data_synthesis.utils import load_json, dump_json
import json

NL_PROCESSED_DATA_PATH = "/public/home/sjtu_zhenghang/workspace/UserSimulator/pred_results/OpenAI/GPT4.1/synthetic_data_polish/retail_synthetic"
PERSONA_GENERATED_DATA_PATH = "/public/home/sjtu_zhenghang/workspace/UserSimulator/pred_results/OpenAI/GPT4.1-mini/synthetic_data_persona/retail_synthetic"
SOURCE_DATA_PATH = 'data_synthesis/retail/data'
target_task_file_path = 'data/tau2/domains/retail_synthetic/tasks.json'
target_task_split_file_path = 'data/tau2/domains/retail_synthetic/split_tasks.json'

def process_nl_pred_data(processed_data):
    text = processed_data['text']
    try:
        pred_json = json.loads(text)
    except:
        print(f"Failed to parse JSON: {text}")
        exit(0)
    return pred_json

task_split = ["easy", "medium", "hard", "expert"]
result_datas = []
result_split_tasks = {split: [] for split in task_split}
for split in task_split:
    source_data_file = f"{SOURCE_DATA_PATH}/retail_{split}_solvable_100samples.json"
    nl_processed_file = f"{NL_PROCESSED_DATA_PATH}/retail_{split}_100samples/test.pred"
    persona_generated_file = f"{PERSONA_GENERATED_DATA_PATH}/retail_{split}_100samples/test.pred"
    source_datas = load_json(source_data_file)
    nl_processed_data = load_json(nl_processed_file, line_by_line=True)
    nl_processed_data = [process_nl_pred_data(item) for item in nl_processed_data]
    persona_generated_data = load_json(persona_generated_file, line_by_line=True)
    persona_generated_data = [item['text'] for item in persona_generated_data]
    
    for idx, (source_data, nl_processed_item, persona_generated_item) in enumerate(zip(source_datas, nl_processed_data, persona_generated_data)):
        source_data['user_scenario']['instructions'] = nl_processed_item
        source_data['user_scenario']['instructions']['domain'] = "retail_synthetic"
        source_data['user_scenario']['instructions']['task_instructions'] = persona_generated_item
        source_data['id'] = f"{split}_{idx}"
        source_data["description"] = {
                "purpose": None,
                "relevant_policies": None,
                "notes": None
            }
        source_data["initial_state"] = None
        source_data["evaluation_criteria"]["nl_assertions"] = None
        for a_idx, action in enumerate(source_data["evaluation_criteria"]["actions"]):
            action['action_id'] = f"{split}_{idx}_{a_idx}"
        del source_data["debug_info"]

    result_datas.extend(source_datas)
    result_split_tasks[split].extend([item['id'] for item in source_datas])

result_split_tasks["base"] = result_split_tasks["easy"] + result_split_tasks["medium"] + result_split_tasks["hard"] + result_split_tasks["expert"]
dump_json(result_datas, target_task_file_path)
dump_json(result_split_tasks, target_task_split_file_path)
