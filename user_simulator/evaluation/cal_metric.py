import os
import sys
sys.path.append("/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench")
import json

from user_simulator.utils import load_json, dump_json
import pandas as pd
import numpy as np

def extract_evaluation(eval_data):
    index = eval_data["index"]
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
        print("JSON decode error in checklist, skip this example.")
        print(f"Index: {index}")
        print(checklist)
        exit(0)
    try:
        pred_dict = json.loads(pred_json)
    except:
        print("JSON decode error in prediction, skip this example.")
        print(f"Index: {index}")
        print(pred_json)
        exit(0)
        
    return pred_dict, checklist

BASE_EVAL_DIR = "/public/home/sjtu_zhenghang/workspace/UserSimulator/pred_results/OpenAI/GPT4.1/eval_user_simulator"
EVAL_RESULT_DIR = "/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench/user_simulator/evaluation/results"

if __name__ == "__main__":
    domain = "retail"
    user_sizes = ["3b", "7b", "14b", "32b", "72b"]
    eval_version = "v2"
    user_simulator = "user_simulator"
    # user_simulator = "prompt_stack_user_simulator"
    user_simulator = "prompt_stack_user_simulator_v2"
    
    all_datas = []
    for size in user_sizes:
        eval_file = f"{BASE_EVAL_DIR}/{eval_version}/agent_72b-{user_simulator}_{size}/{domain}/test.pred"
        eval_datas = load_json(eval_file, line_by_line=True)
        processed_eval_datas = []
        for eval_data in eval_datas:
            pred_dict, checklist = extract_evaluation(eval_data)
            processed_eval_datas.append(pred_dict)

        main_keys = ["1_Faithfulness_Consistency", "2_Policy_Adherence", "3_Goal_Completion_Progression", "4_Format_Protocol"]
        sub_keys =  ["1_1_Hallucination", "1_2_State_Confusion", "1_3_Ungrounded_Confirmation",
                     "2_1_Constraint_Violation", "2_2_Conditional_Logic_Failure",
                     "3_1_Goal_Misunderstanding", "3_2_Omission_Premature_Termination", "3_3_Stagnation", "3_4_Goal_Completeness_Check", "3_5_Cooperativeness",
                     "4_1_Protocol_Failure", "4_2_Mixed_Generation"]
        keys_sorted = main_keys + sub_keys
        
        scores = {key: 0 for key in main_keys+sub_keys}
        counts = {key: 0 for key in main_keys+sub_keys}
        
        main_keys_set = set(main_keys)
        sub_keys_set = set(sub_keys)

        for data in processed_eval_datas:
            for key, value in data.items():
                if not key in main_keys_set:
                    continue
                if isinstance(value, dict):
                    for sub_key, sub_value in value.items():
                        if not sub_key in sub_keys_set:
                            continue
                        scores[sub_key] += sub_value["score"]
                        counts[sub_key] += 1
                        
                    main_key_error = any(sub_value["score"] == 0 for sub_value in value.values())
                    main_key_score = 0 if main_key_error else 1
                    scores[key] += main_key_score
                    counts[key] += 1
                    
        avg_scores = {key: scores[key] / counts[key] for key in scores if counts[key] > 0}
        sorted_mainkey_avg_scores = {key: avg_scores[key] for key in main_keys if key in avg_scores}
        sorted_subkey_avg_scores = {key: avg_scores[key] for key in sub_keys if key in avg_scores}
        main_average_scores = np.mean([avg_scores[key] for key in main_keys if key in avg_scores])
        all_datas.append((size, main_average_scores, sorted_mainkey_avg_scores, sorted_subkey_avg_scores))

    output_file = f"{EVAL_RESULT_DIR}/{eval_version}/{user_simulator}_{domain}.xlsx"
    os.makedirs(os.path.dirname(output_file), exist_ok=True)

    all_datas_dicts = []
    for size, main_key_avg, main_key_data, sub_key_data in all_datas:
        row_dict = {"User_Simulator_Size": size}
        row_dict.update(main_key_data)
        row_dict.update({"Average_Main_Keys_Score": main_key_avg})
        row_dict.update(sub_key_data)
        all_datas_dicts.append(row_dict)
        
    averages = {key: np.mean([row[key] for row in all_datas_dicts if key in row]) for key in all_datas_dicts[0].keys() if key != "User_Simulator_Size"}
    averages["User_Simulator_Size"] = "Average"
    all_datas_dicts.append(averages)

    df = pd.DataFrame(all_datas_dicts)
    df.to_excel(output_file, index=False)
    print(f"Results saved to {output_file}")


        




