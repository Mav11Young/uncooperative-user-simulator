from typing import Optional
from pathlib import Path
import json

from user_simulator.utils import load_json, dump_json
import os

if __name__ == "__main__":
    domain = "retail"
    source_data_file = f"/public/home/sjtu_zhenghang/workspace/UserSimulator/data/user_simulator_error_analysis/{domain}/test.jsonl"
    pred_data_file = f"/public/home/sjtu_zhenghang/workspace/UserSimulator/pred_results/OpenAI/GPT4.1/user_simulator_error_analysis/{domain}/test.pred"
    source_datas = load_json(source_data_file, line_by_line=True)
    pred_datas = load_json(pred_data_file, line_by_line=True)

    for idx, (souce_data, pred_data) in enumerate(zip(source_datas, pred_datas)):
        try:
            pred_data = json.loads(pred_data["text"])
            if pred_data["has_error"] == True:
                print("=="*20 + f" Example {idx} " + "=="*20)
                user_scenario = souce_data["input"].split("**1. User Scenario (Ground Truth):**")[1].split("**2. Conversation History:**")[0].strip()
                conversation_history = souce_data["input"].split("**2. Conversation History:**")[1].split("### Evaluation Steps")[0].strip()
                print("***** User Scenario (Ground Truth): *****")
                print(user_scenario)
                print("***** Conversation History: *****")
                print(conversation_history)
                print("***** User Simulator Analysis: *****")
                print(f"==== Error Type: {pred_data['error_type']}")
                print(f"==== Error Description:\n{pred_data['reason']}")
                print("\n\n")
            
        except:
            continue
    
        
    