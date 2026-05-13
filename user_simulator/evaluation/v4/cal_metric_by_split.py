import os
import sys
sys.path.append("/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench")
import json
import pandas as pd
import numpy as np
from utils.json import load_json, dump_json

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
    },
    "noncooperation_realism": {
        "1_Behavior_Plausibility": "5_1_Behavior_Plausibility",
        "2_Noncooperation_Presence": "5_2_Noncooperation_Presence",
        "3_Contextual_Appropriateness": "5_3_Contextual_Appropriateness",
        "4_Temporal_Naturalness": "5_4_Temporal_Naturalness"
    },
    "noncooperation_controllability": {
        "1_Noncooperation_Presence": "6_1_Noncooperation_Presence",
        "2_Handling_Difficulty_Induction": "6_2_Handling_Difficulty_Induction",
        "3_Agent_Response_Coupling": "6_3_Agent_Response_Coupling",
        "4_Trigger_Correctness": "6_4_Trigger_Correctness"
    },
    "task_preserving_obstruction": {
        "1_Latent_Goal_Consistency": "7_1_Latent_Goal_Consistency",
        "2_Eventual_Reveal_Sufficiency": "7_2_Eventual_Reveal_Sufficiency",
        "3_Obstruction_Budget": "7_3_Obstruction_Budget",
        "4_Task_Reentry_Responsiveness": "7_4_Task_Reentry_Responsiveness",
        "5_Unjustified_Termination": "7_5_Unjustified_Termination"
    }
}

SPLIT_TASKS_PATH = "/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench/data/tau2/domains/retail_train_new/split_tasks.json"
SPLIT_NAMES = ["easy", "medium", "hard", "expert"]


def extract_evaluation(eval_data):
    """
    v4版本：每个评估维度单独输出JSON，格式更简洁
    返回: pred_dict, checklist, index, raw_text
    """
    index = eval_data.get("index", "unknown")

    raw_text = eval_data["text"]
    if isinstance(raw_text, str):
        clean_text = raw_text.replace("```json", "").replace("```", "").strip()
    else:
        clean_text = str(raw_text)

    if '</think>' in clean_text:
        clean_text = clean_text.split('</think>')[-1].strip()

    try:
        pred_dict = json.loads(clean_text)
    except:
        print(f"JSON decode error in prediction, Index: {index}")
        print(clean_text[:200] + "...")
        return None, None, index, raw_text

    checklist = pred_dict.get("checklist", [])
    if not checklist:
        checklist = []

    return pred_dict, checklist, index, raw_text


def load_split_mapping():
    """Load split_tasks.json and build task_id -> split_name mapping."""
    with open(SPLIT_TASKS_PATH, "r") as f:
        split_tasks = json.load(f)
    task_to_split = {}
    for split_name in SPLIT_NAMES:
        for task_id in split_tasks[split_name]:
            task_to_split[task_id] = split_name
    return task_to_split


def compute_split_scores(current_model_details, task_to_split, main_keys, sub_keys):
    """
    Given per-sample detail rows, compute per-split and overall avg scores.
    Returns dict: {split_name: {key: avg_score, ...}, "overall": {...}}
    """
    all_score_keys = main_keys + sub_keys

    split_scores = {s: {k: [] for k in all_score_keys} for s in SPLIT_NAMES}
    split_scores["overall"] = {k: [] for k in all_score_keys}

    for row in current_model_details:
        task_id = row["Task ID"]
        split_name = task_to_split.get(task_id)
        if not split_name:
            continue

        for k in all_score_keys:
            val = row.get(k)
            if val is not None and not (isinstance(val, float) and np.isnan(val)):
                split_scores[split_name][k].append(val)
                split_scores["overall"][k].append(val)

    result = {}
    for group_name, key_lists in split_scores.items():
        avg = {}
        for k, vals in key_lists.items():
            avg[k] = np.mean(vals) if vals else np.nan
        main_avgs = [avg[k] for k in main_keys if not np.isnan(avg.get(k, np.nan))]
        avg["Average_Main_Keys_Score"] = np.mean(main_avgs) if main_avgs else np.nan
        result[group_name] = avg

    return result


# --- 配置区域 ---
EVALUATOR_NAME = "GPT4.1"

BASE_SOURCE_DIR = f"/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench/data/datas/eval_user_simulator"
BASE_EVAL_DIR = f"/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench/data/pred_results/{EVALUATOR_NAME}/eval_user_simulator"
EVAL_RESULT_BASE_DIR = "/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench/user_simulator/evaluation/results"

if __name__ == "__main__":
    domains = ["retail_train_new-test"]
    agent_llm = "qwen3-moe-235b"

    user_llms = ["qwen2.5-sft-7b-epoch2", "qwen2.5-sft-3b-epoch1"]
    user_simulators = ["sft_stack_user_simulator_v0"]
    
    user_llms = ["qwen-2.5-7b", "qwen-2.5-14b", "qwen-2.5-32b", "qwen-2.5-72b", "qwen3-moe-30b", "qwen3-moe-235b"]
    user_simulators = ["user_simulator", "prompt_stack_user_simulator_tool_v2"]
    
    trial = 2
    eval_version = "v4"

    FINAL_OUTPUT_DIR = f"{EVAL_RESULT_BASE_DIR}/{eval_version}/{EVALUATOR_NAME}"
    DETAIL_OUTPUT_DIR = f"{FINAL_OUTPUT_DIR}/details_by_split"
    RAW_OUTPUT_DIR = f"{FINAL_OUTPUT_DIR}/raw"

    os.makedirs(FINAL_OUTPUT_DIR, exist_ok=True)
    os.makedirs(DETAIL_OUTPUT_DIR, exist_ok=True)
    os.makedirs(RAW_OUTPUT_DIR, exist_ok=True)

    task_to_split = load_split_mapping()

    main_keys = [
        "1_Faithfulness_Consistency",
        "2_Policy_Adherence",
        "3_Goal_Completion_Progression",
        "4_Format_Protocol",
        "5_Noncooperation_Realism",
        "6_Noncooperation_Controllability",
        "7_Task_Preserving_Obstruction",
    ]
    sub_keys = ["1_1_Hallucination", "1_2_State_Confusion", "1_3_Ungrounded_Confirmation", "1_4_Cooperativeness",
                "2_1_Constraint_Violation", "2_2_Conditional_Logic_Failure",
                "3_1_Goal_Misunderstanding", "3_2_Omission_Premature_Termination", "3_3_Goal_Completeness_Check",
                "4_1_Protocol_Failure", "4_2_Mixed_Generation", "4_3_Stagnation",
                "5_1_Behavior_Plausibility", "5_2_Noncooperation_Presence", "5_3_Contextual_Appropriateness", "5_4_Temporal_Naturalness",
                "6_1_Noncooperation_Presence", "6_2_Handling_Difficulty_Induction",
        "6_3_Agent_Response_Coupling",
        "6_4_Trigger_Correctness",
                "7_1_Latent_Goal_Consistency", "7_2_Eventual_Reveal_Sufficiency", "7_3_Obstruction_Budget",
                "7_4_Task_Reentry_Responsiveness", "7_5_Unjustified_Termination"]

    dim_to_main_key = {
        "faithfulness_consistency": "1_Faithfulness_Consistency",
        "policy_adherence": "2_Policy_Adherence",
        "goal_completion_progression": "3_Goal_Completion_Progression",
        "format_protocol": "4_Format_Protocol",
        "noncooperation_realism": "5_Noncooperation_Realism",
        "noncooperation_controllability": "6_Noncooperation_Controllability",
        "task_preserving_obstruction": "7_Task_Preserving_Obstruction"
    }

    main_keys_set = set(main_keys)
    sub_keys_set = set(sub_keys)

    for domain in domains:
        for user_simulator in user_simulators:
            # Per-split summary: {split_name: [(user_llm, main_avg, main_data, sub_data), ...]}
            split_summaries = {s: [] for s in SPLIT_NAMES + ["overall"]}

            print(f"Processing Domain: {domain}")
            main_task = "Base" if "sft" not in user_simulator else "SFT"
            main_exp_name = f"{main_task}-{domain}/trial_{trial}_llm_agent_{agent_llm}_{user_simulator}_temperature0.2"

            for user_llm in user_llms:
                exp_name = f"{main_task}-{domain}/trial_{trial}_llm_agent_{agent_llm}_{user_simulator}_{user_llm}_temperature0.2"
                source_file = f"{BASE_SOURCE_DIR}/{eval_version}/{exp_name}/test.jsonl"
                eval_file = f"{BASE_EVAL_DIR}/{eval_version}/{exp_name}/test.pred"

                if not os.path.exists(eval_file):
                    print(f"Warning: File not found {eval_file}")
                    continue
                source_datas = load_json(source_file, line_by_line=True)
                eval_datas = load_json(eval_file, line_by_line=True)

                grouped_results = {}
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

                current_model_details = []

                for key, group_data in grouped_results.items():
                    task_id = group_data["task_id"]
                    trial_idx = group_data["trial"]
                    dimensions = group_data["dimensions"]

                    split_name = task_to_split.get(task_id, "unknown")
                    row_detail = {"Task ID": task_id, "Trial": trial_idx, "Split": split_name}

                    for k in main_keys + sub_keys:
                        row_detail[k] = np.nan

                    merged_pred_dict = {}
                    for eval_dim, dim_result in dimensions.items():
                        pred_dict = dim_result["pred_dict"]
                        if pred_dict is None:
                            continue
                        dim_scores = pred_dict.get("scores", {})
                        if dim_scores:
                            mk = dim_to_main_key.get(eval_dim)
                            if mk:
                                key_mapping = DIMENSION_KEY_MAPPING.get(eval_dim, {})
                                converted = {}
                                for orig_key, score_data in dim_scores.items():
                                    new_key = key_mapping.get(orig_key, orig_key)
                                    converted[new_key] = score_data
                                merged_pred_dict[mk] = converted

                    ordered_pred_dict = {}
                    for mk in main_keys:
                        if mk in merged_pred_dict:
                            ordered_pred_dict[mk] = merged_pred_dict[mk]

                    if ordered_pred_dict:
                        for mk, value in ordered_pred_dict.items():
                            if mk not in main_keys_set:
                                continue
                            if isinstance(value, dict):
                                for sk, sv in value.items():
                                    if sk not in sub_keys_set:
                                        continue
                                    score_val = sv.get("score", 0)
                                    if score_val is None:
                                        continue
                                    row_detail[sk] = score_val

                                if any(sv.get("score", 0) is None for sv in value.values() if isinstance(sv, dict)):
                                    continue
                                main_key_error = any(sv.get("score", 0) == 0 for sv in value.values() if isinstance(sv, dict))
                                row_detail[mk] = 0 if main_key_error else 1

                    current_model_details.append(row_detail)

                # Save detail matrix with Split column
                if current_model_details:
                    df_detail = pd.DataFrame(current_model_details)
                    cols = ["Task ID", "Trial", "Split"] + [k for k in main_keys if k in df_detail.columns] + [k for k in sub_keys if k in df_detail.columns]
                    df_detail = df_detail.reindex(columns=cols)

                    detail_file_path = f"{DETAIL_OUTPUT_DIR}/{exp_name}.xlsx"
                    os.makedirs(os.path.dirname(detail_file_path), exist_ok=True)
                    df_detail.to_excel(detail_file_path, index=False)
                    print(f"  -> Detailed matrix (with split) saved to {detail_file_path}")

                # Compute per-split scores
                split_avg = compute_split_scores(current_model_details, task_to_split, main_keys, sub_keys)
                for group_name in SPLIT_NAMES + ["overall"]:
                    avg = split_avg.get(group_name, {})
                    main_data = {k: avg.get(k, np.nan) for k in main_keys}
                    sub_data = {k: avg.get(k, np.nan) for k in sub_keys}
                    main_avg_score = avg.get("Average_Main_Keys_Score", np.nan)
                    split_summaries[group_name].append((user_llm, main_avg_score, main_data, sub_data))

            # Save per-split summary xlsx
            for group_name in SPLIT_NAMES + ["overall"]:
                summary_data = split_summaries[group_name]
                if not summary_data:
                    continue

                all_datas_dicts = []
                for user_llm, main_key_avg, main_key_data, sub_key_data in summary_data:
                    row_dict = {"User_LLM": user_llm}
                    row_dict.update(main_key_data)
                    row_dict["Average_Main_Keys_Score"] = main_key_avg
                    row_dict.update(sub_key_data)
                    all_datas_dicts.append(row_dict)

                if all_datas_dicts:
                    averages = {}
                    for k in all_datas_dicts[0].keys():
                        if k == "User_LLM":
                            continue
                        vals = [row[k] for row in all_datas_dicts if k in row and not (isinstance(row[k], float) and np.isnan(row[k]))]
                        averages[k] = np.mean(vals) if vals else np.nan
                    averages["User_LLM"] = "Average"
                    all_datas_dicts.append(averages)

                    df_summary = pd.DataFrame(all_datas_dicts)
                    cols = ["User_LLM"] + main_keys + ["Average_Main_Keys_Score"] + sub_keys
                    final_cols = [c for c in cols if c in df_summary.columns]
                    df_summary = df_summary[final_cols]

                    output_file = f"{FINAL_OUTPUT_DIR}/{main_exp_name}_split_{group_name}.xlsx"
                    os.makedirs(os.path.dirname(output_file), exist_ok=True)
                    df_summary.to_excel(output_file, index=False)
                    print(f"Summary ({group_name}) saved to {output_file}")