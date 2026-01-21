import os
import sys
# 假设你的环境路径需要保留
sys.path.append("/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench")
import json
import pandas as pd
import numpy as np
from user_simulator.utils import load_json, dump_json

# v4版本：将各维度的scores key转换为统一的sub_key格式
DIMENSION_KEY_MAPPING = {
    "faithfulness_consistency": {
        "1_Hallucination": "1_1_Hallucination",
        "2_State_Confusion": "1_2_State_Confusion",
        "3_Ungrounded_Confirmation": "1_3_Ungrounded_Confirmation",
        "4_Cooperativeness": "1_4_Cooperativeness"
    },
    "policy_adherence": {
        "1_Constraint_Violation": "2_1_Constraint_Violation",
        "2_Conditional_Logic_Failure": "2_2_Conditional_Logic_Failure"
    },
    "goal_completion_progression": {
        "1_Goal_Misunderstanding": "3_1_Goal_Misunderstanding",
        "2_Omission_Premature_Termination": "3_2_Omission_Premature_Termination",
        "3_Goal_Completeness_Check": "3_3_Goal_Completeness_Check"
    },
    "format_protocol": {
        "1_Protocol_Failure": "4_1_Protocol_Failure",
        "2_Mixed_Generation": "4_2_Mixed_Generation",
        "3_Stagnation": "4_3_Stagnation"
    }
}

def extract_evaluation(eval_data):
    """
    v4版本：每个评估维度单独输出JSON，格式更简洁
    返回: pred_dict, checklist, index, raw_text
    """
    index = eval_data.get("index", "unknown")  # 以此作为唯一标识

    # 处理可能存在的Markdown格式
    raw_text = eval_data["text"]
    if isinstance(raw_text, str):
        clean_text = raw_text.replace("```json", "").replace("```", "").strip()
    else:
        clean_text = str(raw_text)
    
    if '</think>' in clean_text:
        clean_text = clean_text.split('</think>')[-1].strip()

    # v4版本：直接解析JSON，可能包含checklist（Goal Completion维度）或只有scores
    try:
        pred_dict = json.loads(clean_text)
    except:
        print(f"JSON decode error in prediction, Index: {index}")
        print(clean_text[:200] + "...")  # 打印前200个字符
        return None, None, index, raw_text
    
    # 提取checklist（如果存在，只在Goal Completion维度有）
    checklist = pred_dict.get("checklist", [])
    if not checklist:
        checklist = []
    
    # 同时返回原始 raw_text，方便后续保存到结果文件中排查问题样本
    return pred_dict, checklist, index, raw_text

# --- 配置区域 ---
# 1. 配置评估模型的名称和路径片段

# EVALUATOR_CATEGORY = "HF"  # e.g., "OpenAI", "Local"
# EVALUATOR_NAME = "Qwen2.5-72B-Instruct" # e.g., "GPT4.1", "Llama3-70B"
# EVALUATOR_NAME = "Qwen3-30B-A3B-Instruct-2507"
# EVALUATOR_NAME = "Qwen3-30B-A3B-Thinking-2507"
# EVALUATOR_NAME = "Qwen3-235B-A22B-Instruct-2507"

EVALUATOR_CATEGORY = "OpenAI"
EVALUATOR_NAME = "GPT4.1"

BASE_SOURCE_DIR = f"/public/home/sjtu_zhenghang/workspace/UserSimulator/data/eval_user_simulator"
BASE_EVAL_DIR = f"/public/home/sjtu_zhenghang/workspace/UserSimulator/pred_results/{EVALUATOR_CATEGORY}/{EVALUATOR_NAME}/eval_user_simulator"
EVAL_RESULT_BASE_DIR = "/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench/user_simulator/evaluation/results"

if __name__ == "__main__":
    domains = ["retail"]
    # domains = [f"retail_synthetic-{split}" for split in ["easy", "medium", "hard", "expert"]]
    agent_llm = "qwen3-moe-235b"
    user_llms = ["qwen-2.5-7b", "qwen-2.5-14b", "qwen-2.5-32b", "qwen-2.5-72b"]
    user_llms = ["qwen-2.5-7b", "qwen-2.5-14b", "qwen-2.5-72b"]
    # user_llms = ["qwen-2.5-7b", "qwen-2.5-14b", "qwen-2.5-32b", "qwen-2.5-72b", "qwen3-moe-30b", "qwen3-moe-235b"]
    user_simulators = ["user_simulator", "prompt_stack_user_simulator_v3", "prompt_stack_user_simulator_tool_v0", "prompt_stack_user_simulator_tool_v1"]
    user_simulators = ["user_simulator", "prompt_stack_user_simulator_tool_v1", "prompt_stack_user_simulator_tool_v2"]
    user_simulators = ["user_simulator", "prompt_stack_user_simulator_tool_v2"]
    trial = 2
    eval_version = "v4"
    
    FINAL_OUTPUT_DIR = f"{EVAL_RESULT_BASE_DIR}/{eval_version}/{EVALUATOR_NAME}"
    DETAIL_OUTPUT_DIR = f"{FINAL_OUTPUT_DIR}/details"
    RAW_OUTPUT_DIR = f"{FINAL_OUTPUT_DIR}/raw"
    
    os.makedirs(FINAL_OUTPUT_DIR, exist_ok=True)
    os.makedirs(DETAIL_OUTPUT_DIR, exist_ok=True)
    os.makedirs(RAW_OUTPUT_DIR, exist_ok=True)
    
    for domain in domains:
        for user_simulator in user_simulators:
            all_datas_summary = [] # 用于汇总表
            print(f"Processing Domain: {domain}")
            main_exp_name = f"Base-{domain}/trial_{trial}_llm_agent_{agent_llm}_{user_simulator}_temperature0.2"
            for user_llm in user_llms:
                # source_file = f"{BASE_SOURCE_DIR}/{eval_version}/agent_{agent_llm}-{user_simulator}_{size}/{domain}/test.jsonl"
                # eval_file = f"{BASE_EVAL_DIR}/{eval_version}/agent_{agent_llm}-{user_simulator}_{size}/{domain}/test.pred"
                exp_name = f"Base-{domain}/trial_{trial}_llm_agent_{agent_llm}_{user_simulator}_{user_llm}_temperature0.2"
                source_file = f"{BASE_SOURCE_DIR}/{eval_version}/{exp_name}/test.jsonl"
                eval_file = f"{BASE_EVAL_DIR}/{eval_version}/{exp_name}/test.pred"
                
                if not os.path.exists(eval_file):
                    print(f"Warning: File not found {eval_file}")
                    continue
                source_datas = load_json(source_file, line_by_line=True)
                eval_datas = load_json(eval_file, line_by_line=True)
                
                # v4版本：需要按 task_id + trial 分组，将4个维度的结果合并
                # 使用字典存储：key = (task_id, trial), value = {dimension: result}
                grouped_results = {}
                
                # 先遍历所有数据，按 task_id + trial + evaluation_dimension 分组
                for source_data, eval_data in zip(source_datas, eval_datas):
                    pred_dict, checklist, idx, raw_text = extract_evaluation(eval_data)
                    task_id = source_data.get("task_id", None)
                    trial_idx = source_data.get("trial", None)
                    eval_dim = source_data.get("evaluation_dimension", None)
                    
                    if task_id is None or trial_idx is None or eval_dim is None:
                        print(f"Warning: Missing required fields in source_data: {source_data}")
                        continue
                    
                    key = (str(task_id), int(trial_idx))
                    if key not in grouped_results:
                        grouped_results[key] = {
                            "task_id": task_id,
                            "trial": trial_idx,
                            "dimensions": {},
                            "raw_texts": {}
                        }
                    
                    grouped_results[key]["dimensions"][eval_dim] = {
                        "pred_dict": pred_dict,
                        "checklist": checklist,
                        "eval_index": idx,
                        "raw_text": raw_text
                    }
                    grouped_results[key]["raw_texts"][eval_dim] = raw_text
                
                # 用于存储当前模型(size)下的所有样本详细得分 (N*D Matrix)
                # 每一行是一个样本，每一列是一个指标
                current_model_details = []
                # 用于保存 checklist + pred_dict（带 task_id / trial）到 results 目录
                current_model_checklist_pred = []

                main_keys = ["1_Faithfulness_Consistency", "2_Policy_Adherence", "3_Goal_Completion_Progression", "4_Format_Protocol"]
                sub_keys =  ["1_1_Hallucination", "1_2_State_Confusion", "1_3_Ungrounded_Confirmation", "1_4_Cooperativeness",
                            "2_1_Constraint_Violation", "2_2_Conditional_Logic_Failure",
                            "3_1_Goal_Misunderstanding", "3_2_Omission_Premature_Termination", "3_3_Goal_Completeness_Check",
                            "4_1_Protocol_Failure", "4_2_Mixed_Generation", "4_3_Stagnation"]
                
                main_keys_set = set(main_keys)
                sub_keys_set = set(sub_keys)

                # 统计用的累加器
                scores = {key: 0 for key in main_keys+sub_keys}
                counts = {key: 0 for key in main_keys+sub_keys}

                # 处理合并后的数据
                for key, group_data in grouped_results.items():
                    task_id = group_data["task_id"]
                    trial_idx = group_data["trial"]
                    dimensions = group_data["dimensions"]
                    
                    # --- 构建单条样本的详细数据行 ---
                    row_detail = {"Task ID": task_id, "Trial": trial_idx}
                    
                    # --- 合并4个维度的 pred_dict ---
                    merged_pred_dict = {}
                    merged_checklist = []
                    merged_raw_texts = {}
                    
                    # 维度映射：从 evaluation_dimension 到 main_key
                    dim_to_main_key = {
                        "faithfulness_consistency": "1_Faithfulness_Consistency",
                        "policy_adherence": "2_Policy_Adherence",
                        "goal_completion_progression": "3_Goal_Completion_Progression",
                        "format_protocol": "4_Format_Protocol"
                    }
                    
                    # 合并各维度的 scores
                    for eval_dim, dim_result in dimensions.items():
                        pred_dict = dim_result["pred_dict"]
                        checklist = dim_result["checklist"]
                        raw_text = dim_result["raw_text"]
                        
                        merged_raw_texts[eval_dim] = raw_text
                        
                        # 只有 Goal Completion 维度有 checklist
                        if eval_dim == "goal_completion_progression" and checklist:
                            merged_checklist = checklist
                        
                        if pred_dict is None:
                            continue
                        
                        # 提取该维度的 scores（v4格式：pred_dict 直接包含 scores 字段）
                        dim_scores = pred_dict.get("scores", {})
                        if dim_scores:
                            main_key = dim_to_main_key.get(eval_dim)
                            if main_key:
                                # 转换 scores 的 key 格式：从 "1_Hallucination" 转为 "1_1_Hallucination"
                                converted_scores = {}
                                key_mapping = DIMENSION_KEY_MAPPING.get(eval_dim, {})
                                for orig_key, score_data in dim_scores.items():
                                    # 使用映射转换key，如果没有映射则保持原样
                                    new_key = key_mapping.get(orig_key, orig_key)
                                    converted_scores[new_key] = score_data
                                merged_pred_dict[main_key] = converted_scores
                    
                    # 添加 final_conclusion（从任意维度获取，优先 Goal Completion）
                    final_conclusion = None
                    if "goal_completion_progression" in dimensions:
                        goal_pred = dimensions["goal_completion_progression"]["pred_dict"]
                        if goal_pred and "final_conclusion" in goal_pred:
                            final_conclusion = goal_pred["final_conclusion"]
                    elif dimensions:
                        # 从第一个维度获取
                        first_dim = list(dimensions.values())[0]
                        first_pred = first_dim["pred_dict"]
                        if first_pred and "final_conclusion" in first_pred:
                            final_conclusion = first_pred["final_conclusion"]
                    
                    # 按照固定顺序重新构建 merged_pred_dict（1-4顺序）
                    ordered_pred_dict = {}
                    for main_key in main_keys:
                        if main_key in merged_pred_dict:
                            ordered_pred_dict[main_key] = merged_pred_dict[main_key]
                    if final_conclusion:
                        ordered_pred_dict["final_conclusion"] = final_conclusion
                    
                    # --- 保存合并后的 checklist / pred_dict ---
                    current_model_checklist_pred.append({
                        "task_id": task_id,
                        "trial": trial_idx,
                        "eval_index": f"{task_id}_{trial_idx}",  # 使用组合索引
                        "checklist": merged_checklist if merged_checklist else [],
                        "pred_dict": ordered_pred_dict if ordered_pred_dict else None,
                        "raw_text": json.dumps(merged_raw_texts, ensure_ascii=False)  # 保存所有维度的原始文本
                    })
                    
                    # 处理合并后的 pred_dict 计算分数
                    # 先初始化所有 key 为 NaN（处理缺失维度的情况）
                    for key in main_keys + sub_keys:
                        row_detail[key] = np.nan
                    
                    # 使用有序的 ordered_pred_dict 进行计算
                    if ordered_pred_dict:
                        # 遍历合并后的预测结果计算分数
                        for main_key, value in ordered_pred_dict.items():
                            if main_key == "final_conclusion":
                                continue
                            if main_key not in main_keys_set:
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
                                if any(sub_value.get("score", 0) == None for sub_value in value.values() if isinstance(sub_value, dict)):
                                    continue
                                
                                main_key_error = any(sub_value.get("score", 0) == 0 for sub_value in value.values() if isinstance(sub_value, dict))
                                main_key_score = 0 if main_key_error else 1
                                
                                scores[main_key] += main_key_score
                                counts[main_key] += 1
                                row_detail[main_key] = main_key_score
                        
                    # 将该样本的详细数据加入列表
                    current_model_details.append(row_detail)

                # --- 保存当前 eval_file 的 checklist + pred_dict（jsonl）---
                if current_model_checklist_pred:
                    raw_file_path = f"{RAW_OUTPUT_DIR}/{exp_name}.json"
                    os.makedirs(os.path.dirname(raw_file_path), exist_ok=True)
                    dump_json(current_model_checklist_pred, raw_file_path)
                    print(f"  -> Checklist/pred_dict saved to {raw_file_path}")

                # --- 保存当前 Model Size 的详细矩阵 (N * T * D) ---
                # 这里的 N 是指当前这一个被测模型，T 是样本数，D 是维度
                if current_model_details:
                    df_detail = pd.DataFrame(current_model_details)
                    # 调整列顺序：Index, Main Keys, Sub Keys
                    cols = ["Task ID", "Trial"] + [k for k in main_keys if k in df_detail.columns] + [k for k in sub_keys if k in df_detail.columns]
                    # 补全可能缺失的列（如果某个样本完全没有某些key）并填充NaN
                    df_detail = df_detail.reindex(columns=cols) 
                    
                    detail_file_path = f"{DETAIL_OUTPUT_DIR}/{exp_name}.xlsx"
                    os.makedirs(os.path.dirname(detail_file_path), exist_ok=True)
                    df_detail.to_excel(detail_file_path, index=False)
                    print(f"  -> Detailed matrix saved to {detail_file_path}")

                # --- 计算当前 Model Size 的平均分 (用于汇总表) ---
                avg_scores = {key: scores[key] / counts[key] for key in scores if counts[key] > 0}
                
                sorted_mainkey_avg_scores = {key: avg_scores[key] for key in main_keys if key in avg_scores}
                sorted_subkey_avg_scores = {key: avg_scores[key] for key in sub_keys if key in avg_scores}
                
                # 计算 Main Average (所有 Main Keys 的平均)
                main_avgs_list = [avg_scores[key] for key in main_keys if key in avg_scores]
                main_average_scores = np.mean(main_avgs_list) if main_avgs_list else 0
                
                all_datas_summary.append((user_llm, main_average_scores, sorted_mainkey_avg_scores, sorted_subkey_avg_scores))

            # --- 保存汇总结果 ---
            output_file_summary = f"{FINAL_OUTPUT_DIR}/{main_exp_name}.xlsx"
            
            all_datas_dicts = []
            for user_llm, main_key_avg, main_key_data, sub_key_data in all_datas_summary:
                row_dict = {"User_LLM": user_llm}
                row_dict.update(main_key_data)
                row_dict.update({"Average_Main_Keys_Score": main_key_avg})
                row_dict.update(sub_key_data)
                all_datas_dicts.append(row_dict)
                
            if all_datas_dicts:
                averages = {key: np.mean([row[key] for row in all_datas_dicts if key in row]) for key in all_datas_dicts[0].keys() if key != "User_LLM"}
                averages["User_LLM"] = "Average"
                all_datas_dicts.append(averages)

                df_summary = pd.DataFrame(all_datas_dicts)
                # 调整列顺序，确保 Average_Main_Keys_Score 在主键之后
                cols = ["User_LLM"] + main_keys + ["Average_Main_Keys_Score"] + sub_keys
                # 仅保留存在的列
                final_cols = [c for c in cols if c in df_summary.columns]
                df_summary = df_summary[final_cols]
                
                os.makedirs(os.path.dirname(output_file_summary), exist_ok=True)
                df_summary.to_excel(output_file_summary, index=False)
                print(f"Summary results saved to {output_file_summary}")
            else:
                print("No data processed.")