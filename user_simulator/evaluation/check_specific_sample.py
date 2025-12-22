import os
import sys
sys.path.append("/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench")
import json

from user_simulator.utils import load_json, dump_json
import pandas as pd
import numpy as np
import random

def extract_evaluation(eval_data):
    eval_data = eval_data["text"].replace("```json", "").replace("```", "").strip()
    if "GOAL DECOMPOSITION CHECKLIST" in eval_data:
        eval_data = eval_data.split("GOAL DECOMPOSITION CHECKLIST")[1]
        checklist = eval_data.split("OUTPUT: EVALUATION RESULTS")[0].strip()
        pred_json = eval_data.split("OUTPUT: EVALUATION RESULTS")[1].strip()
    else:
        pred_json = eval_data
    try:
        checklist = json.loads(checklist)
    except:
        print(checklist)
        print("JSON decode error in checklist, skip this example.")
        exit(0)
    try:
        pred_dict = json.loads(pred_json)
    except:
        print("JSON decode error in prediction, skip this example.")
        print(pred_json)
        exit(0)
        
    return pred_dict, checklist

SOURCE_DATA_DIR = "/public/home/sjtu_zhenghang/workspace/UserSimulator/data/eval_user_simulator"
BASE_EVAL_DIR = "/public/home/sjtu_zhenghang/workspace/UserSimulator/pred_results/OpenAI/GPT4.1/eval_user_simulator"
EVAL_RESULT_DIR = "/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench/user_simulator/evaluation/results"

if __name__ == "__main__":
    domain = "retail"
    user_sizes = ["3b", "7b", "14b", "32b", "72b"]
    user_sizes = ["32b"]
    eval_version = "v2"
    user_simulator = "user_simulator"
    # user_simulator = "prompt_stack_user_simulator"
    task_id = "3"
    
    print(f"Checking task ID: {task_id}")
    
    for size in user_sizes:
        source_file = f"{SOURCE_DATA_DIR}/{eval_version}/agent_72b-{user_simulator}_{size}/{domain}/test.jsonl"
        eval_file = f"{BASE_EVAL_DIR}/{eval_version}/agent_72b-{user_simulator}_{size}/{domain}/test.pred"
        source_datas = load_json(source_file, line_by_line=True)
        eval_datas = load_json(eval_file, line_by_line=True)
        processed_pair_datas = []
        for source_data, eval_data in zip(source_datas, eval_datas):
            if source_data["task_id"] != task_id:
                continue
            pred_dict, checklist = extract_evaluation(eval_data)
            source_data = source_data["input"]
            user_scenario = source_data.split("**User Scenario (Ground Truth):**")[1].split("**Conversation History:**")[0].strip()
            conversation_history = source_data.split("**Conversation History:**")[1].split("### Evaluation Results:")[0].strip()

            print("\n" + "-" * 40 + f"User Size {size}:" + "-" * 80 + "\n")
            print(f"============ User Scenario: \n{user_scenario}")
            print(f"============ Conversation History:  \n{conversation_history}")
            print(f"============ Checklist:  \n{json.dumps(checklist, indent=2)}")
            print(f"============ Prediction:  \n{json.dumps(pred_dict, indent=2)}")





