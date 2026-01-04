import os
import sys
# 假设你的环境路径需要保留
sys.path.append("/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench")
import json
import pandas as pd
import numpy as np
from user_simulator.utils import load_json, dump_json

def extract_evaluation(eval_data):
    """
    修改：增加返回 index，以便在详细矩阵中对齐数据
    """
    index = eval_data.get("index", "unknown") #以此作为唯一标识
    
    # 处理可能存在的Markdown格式
    raw_text = eval_data["text"]
    if isinstance(raw_text, str):
        clean_text = raw_text.replace("```json", "").replace("```", "").strip()
    else:
        clean_text = str(raw_text)
    
    if '</think>' in clean_text:
        clean_text = clean_text.split('</think>')[-1].strip()

    if "GOAL DECOMPOSITION CHECKLIST" in clean_text:
        try:
            parts = clean_text.split("GOAL DECOMPOSITION CHECKLIST")
            if len(parts) > 1:
                after_checklist = parts[1]
                checklist_str = after_checklist.split("OUTPUT: EVALUATION RESULTS")[0].strip()
                pred_json_str = after_checklist.split("OUTPUT: EVALUATION RESULTS")[1].strip()
            else:
                # 容错处理
                checklist_str = "[]"
                pred_json_str = clean_text
        except IndexError:
            print(f"Format error in index {index}")
            return None, None, index
    else:
        checklist_str = "[]"
        pred_json_str = clean_text

    try:
        checklist = json.loads(checklist_str) if checklist_str else []
    except:
        print(f"JSON decode error in checklist, Index: {index}")
        checklist = []

    try:
        pred_dict = json.loads(pred_json_str)
    except:
        print(f"JSON decode error in prediction, Index: {index}")
        print(pred_json_str[:100] + "...") # 只打印前100个字符避免刷屏
        pred_dict = None
        
    return pred_dict, checklist, index

# --- 配置区域 ---
# 1. 配置评估模型的名称和路径片段
# 示例：如果是本地模型，可能路径是 .../pred_results/Local/Qwen2.5-72B-Instruct/...
# 或者是 .../pred_results/OpenAI/GPT4.1/...
# 你可以根据实际文件结构修改这里
EVALUATOR_CATEGORY = "HF"  # e.g., "OpenAI", "Local"
EVALUATOR_NAME = "Qwen2.5-72B-Instruct" # e.g., "GPT4.1", "Llama3-70B"
EVALUATOR_NAME = "Qwen3-30B-A3B-Instruct-2507"
EVALUATOR_NAME = "Qwen3-30B-A3B-Thinking-2507"
EVALUATOR_NAME = "Qwen3-235B-A22B-Instruct-2507"

# EVALUATOR_CATEGORY = "OpenAI"
# EVALUATOR_NAME = "GPT4.1"

BASE_SOURCE_DIR = f"/public/home/sjtu_zhenghang/workspace/UserSimulator/data/eval_user_simulator"
BASE_EVAL_DIR = f"/public/home/sjtu_zhenghang/workspace/UserSimulator/pred_results/{EVALUATOR_CATEGORY}/{EVALUATOR_NAME}/eval_user_simulator"
EVAL_RESULT_BASE_DIR = "/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench/user_simulator/evaluation/results"

if __name__ == "__main__":
    domains = ["retail"]
    domains = [f"retail_synthetic-{split}" for split in ["easy", "medium", "hard", "expert"]]
    agent_llm = "qwen3-moe-30b"
    user_sizes = ["32b"]
    # user_sizes = ["3b", "7b", "14b", "32b", "72b"]
    eval_version = "v2"
    user_simulator = "prompt_stack_user_simulator_v2"
    user_simulator = "user_simulator"
    
    FINAL_OUTPUT_DIR = f"{EVAL_RESULT_BASE_DIR}/{eval_version}/{EVALUATOR_NAME}"
    DETAIL_OUTPUT_DIR = f"{FINAL_OUTPUT_DIR}/details"
    
    os.makedirs(FINAL_OUTPUT_DIR, exist_ok=True)
    os.makedirs(DETAIL_OUTPUT_DIR, exist_ok=True)

    for domain in domains:
        all_datas_summary = [] # 用于汇总表
        print(f"Processing Domain: {domain}")
        for size in user_sizes:
            source_file = f"{BASE_SOURCE_DIR}/{eval_version}/agent_{agent_llm}-{user_simulator}_{size}/{domain}/test.jsonl"
            eval_file = f"{BASE_EVAL_DIR}/{eval_version}/agent_{agent_llm}-{user_simulator}_{size}/{domain}/test.pred"
            
            if not os.path.exists(eval_file):
                print(f"Warning: File not found {eval_file}")
                continue
            source_datas = load_json(source_file, line_by_line=True)
            eval_datas = load_json(eval_file, line_by_line=True)
            
            # 用于存储当前模型(size)下的所有样本详细得分 (N*D Matrix)
            # 每一行是一个样本，每一列是一个指标
            current_model_details = []

            main_keys = ["1_Faithfulness_Consistency", "2_Policy_Adherence", "3_Goal_Completion_Progression", "4_Format_Protocol"]
            sub_keys =  ["1_1_Hallucination", "1_2_State_Confusion", "1_3_Ungrounded_Confirmation",
                        "2_1_Constraint_Violation", "2_2_Conditional_Logic_Failure",
                        "3_1_Goal_Misunderstanding", "3_2_Omission_Premature_Termination", "3_3_Stagnation", "3_4_Goal_Completeness_Check", "3_5_Cooperativeness",
                        "4_1_Protocol_Failure", "4_2_Mixed_Generation"]
            
            main_keys_set = set(main_keys)
            sub_keys_set = set(sub_keys)

            # 统计用的累加器
            scores = {key: 0 for key in main_keys+sub_keys}
            counts = {key: 0 for key in main_keys+sub_keys}

            for source_data, eval_data in zip(source_datas, eval_datas):
                pred_dict, checklist, idx = extract_evaluation(eval_data)
                # --- 构建单条样本的详细数据行 ---
                row_detail = {"Index": source_data['task_id']} # 第一列是样本ID
                
                # 处理 pred_dict 为 None 的情况
                if pred_dict is None:
                    # 如果解析失败，所有相关的 Key 都设为 np.nan
                    for key in main_keys + sub_keys:
                        row_detail[key] = np.nan
                else:
                    # 遍历预测结果计算分数
                    for key, value in pred_dict.items():
                        if key not in main_keys_set:
                            continue
                        if isinstance(value, dict):
                            # 处理 Sub Keys
                            for sub_key, sub_value in value.items():
                                if sub_key not in sub_keys_set:
                                    continue
                                
                                score_val = sub_value.get("score", 0)
                                if score_val == None:
                                    continue
                                
                                scores[sub_key] += score_val
                                counts[sub_key] += 1
                                row_detail[sub_key] = score_val
                                
                            # 处理 Main Keys (逻辑：只要有一个sub_key是0，Main key就是0)
                            # 注意：这里假设value.values()里都是sub_key的dict
                            if any(sub_value.get("score", 0) == None for sub_value in value.values() if isinstance(sub_value, dict)):
                                continue
                            
                            main_key_error = any(sub_value.get("score", 0) == 0 for sub_value in value.values() if isinstance(sub_value, dict))
                            main_key_score = 0 if main_key_error else 1
                            
                            scores[key] += main_key_score
                            counts[key] += 1
                            row_detail[key] = main_key_score
                    
                # 将该样本的详细数据加入列表
                current_model_details.append(row_detail)

            # --- 保存当前 Model Size 的详细矩阵 (N * T * D) ---
            # 这里的 N 是指当前这一个被测模型，T 是样本数，D 是维度
            if current_model_details:
                df_detail = pd.DataFrame(current_model_details)
                # 调整列顺序：Index, Main Keys, Sub Keys
                cols = ["Index"] + [k for k in main_keys if k in df_detail.columns] + [k for k in sub_keys if k in df_detail.columns]
                # 补全可能缺失的列（如果某个样本完全没有某些key）并填充NaN
                df_detail = df_detail.reindex(columns=cols) 
                
                detail_file_path = f"{DETAIL_OUTPUT_DIR}/{user_simulator}_{size}_{domain}_details.xlsx"
                df_detail.to_excel(detail_file_path, index=False)
                print(f"  -> Detailed matrix saved to {detail_file_path}")

            # --- 计算当前 Model Size 的平均分 (用于汇总表) ---
            avg_scores = {key: scores[key] / counts[key] for key in scores if counts[key] > 0}
            
            sorted_mainkey_avg_scores = {key: avg_scores[key] for key in main_keys if key in avg_scores}
            sorted_subkey_avg_scores = {key: avg_scores[key] for key in sub_keys if key in avg_scores}
            
            # 计算 Main Average (所有 Main Keys 的平均)
            main_avgs_list = [avg_scores[key] for key in main_keys if key in avg_scores]
            main_average_scores = np.mean(main_avgs_list) if main_avgs_list else 0
            
            all_datas_summary.append((size, main_average_scores, sorted_mainkey_avg_scores, sorted_subkey_avg_scores))

        # --- 保存汇总结果 ---
        output_file_summary = f"{FINAL_OUTPUT_DIR}/agent_{agent_llm}-{user_simulator}_{domain}_summary.xlsx"
        
        all_datas_dicts = []
        for size, main_key_avg, main_key_data, sub_key_data in all_datas_summary:
            row_dict = {"User_Simulator_Size": size}
            row_dict.update(main_key_data)
            row_dict.update({"Average_Main_Keys_Score": main_key_avg})
            row_dict.update(sub_key_data)
            all_datas_dicts.append(row_dict)
            
        if all_datas_dicts:
            averages = {key: np.mean([row[key] for row in all_datas_dicts if key in row]) for key in all_datas_dicts[0].keys() if key != "User_Simulator_Size"}
            averages["User_Simulator_Size"] = "Average"
            all_datas_dicts.append(averages)

            df_summary = pd.DataFrame(all_datas_dicts)
            # 调整列顺序，确保 Average_Main_Keys_Score 在主键之后
            cols = ["User_Simulator_Size"] + main_keys + ["Average_Main_Keys_Score"] + sub_keys
            # 仅保留存在的列
            final_cols = [c for c in cols if c in df_summary.columns]
            df_summary = df_summary[final_cols]
            
            df_summary.to_excel(output_file_summary, index=False)
            print(f"Summary results saved to {output_file_summary}")
        else:
            print("No data processed.")