from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

import numpy as np
import pandas as pd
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

def extract_evaluation(eval_data):
    """
    v4版本：每个评估维度单独输出JSON，格式更简洁
    返回: pred_dict, checklist, index, raw_text
    """
    index = eval_data.get("index", "unknown")  # 以此作为唯一标识

    # 处理可能存在的Markdown格式
    raw_text = eval_data.get("text", "")
    if isinstance(raw_text, str):
        clean_text = raw_text.replace("```json", "").replace("```", "").strip()
    else:
        clean_text = str(raw_text)
    if not clean_text.strip():
        return None, None, index, raw_text
    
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

def _load_jsonl(path: str | Path) -> list[dict]:
    rows: list[dict] = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            rows.append(json.loads(line))
    return rows


def _align_eval_to_source(source_datas: list[dict], eval_rows: list[dict]) -> list[dict]:
    """按 index 字段与 test.jsonl 行顺序对齐（第 i 行对应 index==i）。"""
    by_idx: dict[int, dict] = {}
    for row in eval_rows:
        i = row.get("index")
        if isinstance(i, int):
            by_idx[i] = row
    aligned: list[dict] = []
    for i in range(len(source_datas)):
        aligned.append(by_idx.get(i, {"index": i, "text": "", "success": False}))
    return aligned


def aggregate_metrics(
    test_jsonl: str | Path,
    pred_jsonl: str | Path,
    output_dir: str | Path,
    exp_name: str | None = None,
) -> None:
    """
    与旧版 v4 相同的合并与计分逻辑；输出 raw 明细 JSON、per-run 明细 xlsx、summary.xlsx。
    """
    test_jsonl = Path(test_jsonl)
    pred_jsonl = Path(pred_jsonl)
    output_dir = Path(output_dir)
    exp_name = exp_name or test_jsonl.parent.name

    source_datas = _load_jsonl(test_jsonl)
    eval_datas_raw = _load_jsonl(pred_jsonl)
    eval_datas = _align_eval_to_source(source_datas, eval_datas_raw)

    main_keys = [
        "1_Faithfulness_Consistency",
        "2_Policy_Adherence",
        "3_Goal_Completion_Progression",
        "4_Format_Protocol",
        "5_Noncooperation_Realism",
        "6_Noncooperation_Controllability",
        "7_Task_Preserving_Obstruction",
    ]
    sub_keys = [
        "1_1_Hallucination",
        "1_2_State_Confusion",
        "1_3_Ungrounded_Confirmation",
        "1_4_Cooperativeness",
        "2_1_Constraint_Violation",
        "2_2_Conditional_Logic_Failure",
        "3_1_Goal_Misunderstanding",
        "3_2_Omission_Premature_Termination",
        "3_3_Goal_Completeness_Check",
        "4_1_Protocol_Failure",
        "4_2_Mixed_Generation",
        "4_3_Stagnation",
        "5_1_Behavior_Plausibility",
        "5_2_Noncooperation_Presence",
        "5_3_Contextual_Appropriateness",
        "5_4_Temporal_Naturalness",
        "6_1_Noncooperation_Presence",
        "6_2_Handling_Difficulty_Induction",
        "6_3_Agent_Response_Coupling",
        "6_4_Trigger_Correctness",
        "7_1_Latent_Goal_Consistency",
        "7_2_Eventual_Reveal_Sufficiency",
        "7_3_Obstruction_Budget",
        "7_4_Task_Reentry_Responsiveness",
        "7_5_Unjustified_Termination",
    ]
    main_keys_set = set(main_keys)
    sub_keys_set = set(sub_keys)

    grouped_results: dict = {}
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
                "raw_texts": {},
            }

        grouped_results[key]["dimensions"][eval_dim] = {
            "pred_dict": pred_dict,
            "checklist": checklist,
            "eval_index": idx,
            "raw_text": raw_text,
        }
        grouped_results[key]["raw_texts"][eval_dim] = raw_text

    current_model_details: list = []
    current_model_checklist_pred: list = []
    scores = {key: 0 for key in main_keys + sub_keys}
    counts = {key: 0 for key in main_keys + sub_keys}

    dim_to_main_key = {
        "faithfulness_consistency": "1_Faithfulness_Consistency",
        "policy_adherence": "2_Policy_Adherence",
        "goal_completion_progression": "3_Goal_Completion_Progression",
        "format_protocol": "4_Format_Protocol",
        "noncooperation_realism": "5_Noncooperation_Realism",
        "noncooperation_controllability": "6_Noncooperation_Controllability",
        "task_preserving_obstruction": "7_Task_Preserving_Obstruction",
    }

    for _key, group_data in grouped_results.items():
        task_id = group_data["task_id"]
        trial_idx = group_data["trial"]
        dimensions = group_data["dimensions"]

        row_detail = {"Task ID": task_id, "Trial": trial_idx}

        merged_pred_dict = {}
        merged_checklist = []
        merged_raw_texts = {}

        for eval_dim, dim_result in dimensions.items():
            pred_dict = dim_result["pred_dict"]
            checklist = dim_result["checklist"]
            raw_text = dim_result["raw_text"]

            merged_raw_texts[eval_dim] = raw_text

            if eval_dim == "goal_completion_progression" and checklist:
                merged_checklist = checklist

            if pred_dict is None:
                continue

            dim_scores = pred_dict.get("scores", {})
            if dim_scores:
                main_key = dim_to_main_key.get(eval_dim)
                if main_key:
                    converted_scores = {}
                    key_mapping = DIMENSION_KEY_MAPPING.get(eval_dim, {})
                    for orig_key, score_data in dim_scores.items():
                        new_key = key_mapping.get(orig_key, orig_key)
                        converted_scores[new_key] = score_data
                    merged_pred_dict[main_key] = converted_scores

        final_conclusion = None
        if "goal_completion_progression" in dimensions:
            goal_pred = dimensions["goal_completion_progression"]["pred_dict"]
            if goal_pred and "final_conclusion" in goal_pred:
                final_conclusion = goal_pred["final_conclusion"]
        elif dimensions:
            first_dim = list(dimensions.values())[0]
            first_pred = first_dim["pred_dict"]
            if first_pred and "final_conclusion" in first_pred:
                final_conclusion = first_pred["final_conclusion"]

        ordered_pred_dict = {}
        for main_key in main_keys:
            if main_key in merged_pred_dict:
                ordered_pred_dict[main_key] = merged_pred_dict[main_key]
        if final_conclusion:
            ordered_pred_dict["final_conclusion"] = final_conclusion

        current_model_checklist_pred.append(
            {
                "task_id": task_id,
                "trial": trial_idx,
                "eval_index": f"{task_id}_{trial_idx}",
                "checklist": merged_checklist if merged_checklist else [],
                "pred_dict": ordered_pred_dict if ordered_pred_dict else None,
                "raw_text": json.dumps(merged_raw_texts, ensure_ascii=False),
            }
        )

        for key in main_keys + sub_keys:
            row_detail[key] = np.nan

        if ordered_pred_dict:
            for main_key, value in ordered_pred_dict.items():
                if main_key == "final_conclusion":
                    continue
                if main_key not in main_keys_set:
                    continue
                if isinstance(value, dict):
                    for sub_key, sub_value in value.items():
                        if sub_key not in sub_keys_set:
                            continue

                        score_val = sub_value.get("score", 0)
                        if score_val is None:
                            continue

                        scores[sub_key] += score_val
                        counts[sub_key] += 1
                        row_detail[sub_key] = score_val

                    if any(
                        sub_value.get("score", 0) is None
                        for sub_value in value.values()
                        if isinstance(sub_value, dict)
                    ):
                        continue

                    main_key_error = any(
                        sub_value.get("score", 0) == 0
                        for sub_value in value.values()
                        if isinstance(sub_value, dict)
                    )
                    main_key_score = 0 if main_key_error else 1

                    scores[main_key] += main_key_score
                    counts[main_key] += 1
                    row_detail[main_key] = main_key_score

        current_model_details.append(row_detail)

    raw_dir = output_dir / "raw"
    detail_dir = output_dir / "details"
    raw_dir.mkdir(parents=True, exist_ok=True)
    detail_dir.mkdir(parents=True, exist_ok=True)

    if current_model_checklist_pred:
        raw_path = raw_dir / f"{exp_name}.json"
        with open(raw_path, "w", encoding="utf-8") as f:
            json.dump(current_model_checklist_pred, f, ensure_ascii=False, indent=2)
        print(f"Checklist/pred_dict -> {raw_path}")

    if current_model_details:
        df_detail = pd.DataFrame(current_model_details)
        cols = (
            ["Task ID", "Trial"]
            + [k for k in main_keys if k in df_detail.columns]
            + [k for k in sub_keys if k in df_detail.columns]
        )
        df_detail = df_detail.reindex(columns=cols)
        detail_path = detail_dir / f"{exp_name}.xlsx"
        df_detail.to_excel(detail_path, index=False)
        print(f"Detail matrix -> {detail_path}")

    avg_scores = {key: scores[key] / counts[key] for key in scores if counts[key] > 0}
    sorted_mainkey_avg_scores = {key: avg_scores[key] for key in main_keys if key in avg_scores}
    sorted_subkey_avg_scores = {key: avg_scores[key] for key in sub_keys if key in avg_scores}
    main_avgs_list = [avg_scores[key] for key in main_keys if key in avg_scores]
    main_average_scores = float(np.mean(main_avgs_list)) if main_avgs_list else 0.0

    row_dict: dict = {"exp_name": exp_name}
    row_dict.update(sorted_mainkey_avg_scores)
    row_dict["Average_Main_Keys_Score"] = main_average_scores
    row_dict.update(sorted_subkey_avg_scores)

    summary_path = output_dir / "summary.xlsx"
    pd.DataFrame([row_dict]).to_excel(summary_path, index=False)
    print(f"Summary -> {summary_path}")


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Aggregate v4 evaluator predictions into Excel (same scoring as legacy v4).")
    p.add_argument("--test-jsonl", type=Path, required=True)
    p.add_argument("--pred", type=Path, required=True, help="test.pred from run_evaluation.py")
    p.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Default: user_simulator/evaluation/results/v4/<parent of test.jsonl>",
    )
    p.add_argument("--exp-name", default=None, help="Default: parent folder name of test.jsonl")
    return p.parse_args()


if __name__ == "__main__":
    args = parse_args()
    out = args.output_dir
    if out is None:
        out = Path(__file__).resolve().parents[2] / "results" / "v4" / args.test_jsonl.resolve().parent.name
    aggregate_metrics(
        test_jsonl=args.test_jsonl,
        pred_jsonl=args.pred,
        output_dir=out,
        exp_name=args.exp_name,
    )