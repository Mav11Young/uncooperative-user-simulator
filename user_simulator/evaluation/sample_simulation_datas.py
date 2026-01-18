import os
import sys
sys.path.append("/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench")
import json

from user_simulator.utils import load_json, dump_json
import pandas as pd
import numpy as np
import random

SOURCE_DATA_DIR = "/public/home/sjtu_zhenghang/workspace/UserSimulator/data/eval_user_simulator"
BASE_EVAL_DIR = "/public/home/sjtu_zhenghang/workspace/UserSimulator/pred_results/OpenAI/GPT4.1/eval_user_simulator"
EVAL_RESULT_DIR = "/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench/user_simulator/evaluation/results"

if __name__ == "__main__":
    domain = "retail"
    user_sizes = ["3b", "7b", "14b", "32b", "72b"]
    eval_version = "v3"
    # user_simulator = "user_simulator"
    user_simulator = "prompt_stack_user_simulator"
    
    all_datas = []
    for size in user_sizes:
        source_file = f"{SOURCE_DATA_DIR}/{eval_version}/agent_72b-{user_simulator}_{size}/{domain}/test.jsonl"
        eval_file = f"{BASE_EVAL_DIR}/{eval_version}/agent_72b-{user_simulator}_{size}/{domain}/test.pred"
        source_datas = load_json(source_file, line_by_line=True)
        eval_datas = load_json(eval_file, line_by_line=True)
        processed_pair_datas = []
        for source_data, eval_data in zip(source_datas, eval_datas):
            pred_json = eval_data["text"].replace("```json", "").replace("```", "").strip()
            try:
                pred_dict = json.loads(pred_json)
            except:
                continue
            source_data = source_data["input"]
            user_scenario = source_data.split("**User Scenario (Ground Truth):**")[1].split("**Conversation History:**")[0].strip()
            conversation_history = source_data.split("**Conversation History:**")[1].split("### Evaluation Results:")[0].strip()
            
            processed_pair_datas.append((user_scenario, conversation_history, pred_dict))

        all_datas.extend(processed_pair_datas)
    
    sampled_data = random.sample(all_datas, min(40, len(all_datas)))
    for idx, (user_scenario, conversation_history, pred_dict) in enumerate(sampled_data, 1):
        print("\n" + "-" * 40 + f"Sample {idx}:" + "-" * 80 + "\n")
        print(f"============ User Scenario: \n{user_scenario}")
        print(f"============ Conversation History:  \n{conversation_history}")
        print(f"============ Prediction:  \n{json.dumps(pred_dict, indent=2)}")

        




