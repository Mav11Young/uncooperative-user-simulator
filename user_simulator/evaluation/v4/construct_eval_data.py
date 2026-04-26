"""
从 Tau2 CLI 默认保存的 simulation JSON（如 make_run_name 产物）构造 v4 评估用 test.jsonl。

评估维度与 prompt 模板与原先 v4 一致；路径简化为按文件名 stem 单目录存放。
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Optional

from tau2.data_model.message import Message, ToolMessage
from tau2.data_model.simulation import Results
from tau2.user.base import is_valid_user_history_message

from user_simulator.evaluation.v4.eval_prompt import (
    FAITHFULNESS_CONSISTENCY_PROMPT_TEMPLATE,
    FORMAT_PROTOCOL_PROMPT_TEMPLATE,
    GOAL_COMPLETION_PROGRESSION_PROMPT_TEMPLATE,
    NONCOOPERATION_CONTROLLABILITY_PROMPT_TEMPLATE,
    NONCOOPERATION_REALISM_PROMPT_TEMPLATE,
    POLICY_ADHERENCE_PROMPT_TEMPLATE,
    TASK_PRESERVING_OBSTRUCTION_PROMPT_TEMPLATE,
)
from user_simulator.evaluation.v4.paths import default_data_root, run_stem_from_simulation_path, test_jsonl_path

EVALUATION_DIMENSIONS = {
    "faithfulness_consistency": {
        "prompt_template": FAITHFULNESS_CONSISTENCY_PROMPT_TEMPLATE,
        "name": "Faithfulness & Consistency",
    },
    "policy_adherence": {
        "prompt_template": POLICY_ADHERENCE_PROMPT_TEMPLATE,
        "name": "Policy Adherence",
    },
    "goal_completion_progression": {
        "prompt_template": GOAL_COMPLETION_PROGRESSION_PROMPT_TEMPLATE,
        "name": "Goal Completion & Progression",
    },
    "format_protocol": {
        "prompt_template": FORMAT_PROTOCOL_PROMPT_TEMPLATE,
        "name": "Format & Protocol",
    },
    "noncooperation_realism": {
        "prompt_template": NONCOOPERATION_REALISM_PROMPT_TEMPLATE,
        "name": "Noncooperation Realism",
    },
    "noncooperation_controllability": {
        "prompt_template": NONCOOPERATION_CONTROLLABILITY_PROMPT_TEMPLATE,
        "name": "Noncooperation Controllability",
    },
    "task_preserving_obstruction": {
        "prompt_template": TASK_PRESERVING_OBSTRUCTION_PROMPT_TEMPLATE,
        "name": "Task-Preserving Obstruction",
    },
}


def reformulate_messages(messages: list[Message]) -> list[str]:
    out: list[str] = []
    for msg in messages:
        if is_valid_user_history_message(msg) and not isinstance(msg, ToolMessage):
            out.append(f"{msg.role.capitalize()}: {msg.content}")
    return out


def _dump_jsonl(items: list[dict], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for obj in items:
            f.write(json.dumps(obj, ensure_ascii=False) + "\n")


def construct_eval_data_from_simulation(
    simulation_path: str | Path,
    data_root: Optional[str | Path] = None,
    run_stem: Optional[str] = None,
) -> Path:
    """
    读取单个 simulation JSON，写出 test.jsonl。

    user_scenario 来自 Results 内嵌 tasks，无需再按 domain 从 registry 加载。
    """
    simulation_path = Path(simulation_path).resolve()
    if not simulation_path.is_file():
        raise FileNotFoundError(simulation_path)

    root = Path(data_root) if data_root is not None else default_data_root()
    stem = run_stem or run_stem_from_simulation_path(simulation_path)

    result = Results.load(simulation_path)
    result_df = result.to_df()
    task_map = {str(t.id): t for t in result.tasks}

    all_data_items: list[dict] = []
    for idx, row in result_df.iterrows():
        task_id = row["task_id"]
        curr_trial = row["trial"]
        if curr_trial is None:
            curr_trial = 0

        tkey = str(task_id)
        if tkey not in task_map:
            print(f"Warning: task_id {task_id} not in result.tasks, skip row {idx}.")
            continue
        user_scenario = task_map[tkey].user_scenario

        simulation = result.simulations[idx]
        text_history = "\n".join(reformulate_messages(simulation.messages))

        for eval_dim, eval_config in EVALUATION_DIMENSIONS.items():
            full_prompt = (
                eval_config["prompt_template"]
                .replace("{{USER_SCENARIO}}", str(user_scenario))
                .replace("{{CONVERSATION_HISTORY}}", text_history)
            )
            all_data_items.append(
                {
                    "input": full_prompt,
                    "task_id": str(task_id),
                    "user_scenario": str(user_scenario),
                    "conversation_history": text_history,
                    "trial": int(curr_trial),
                    "evaluation_dimension": eval_dim,
                    "evaluation_dimension_name": eval_config["name"],
                }
            )

    def _task_key(tid: str) -> tuple:
        s = str(tid)
        return (0, int(s)) if s.isdigit() else (1, s)

    all_data_items.sort(key=lambda x: (_task_key(x["task_id"]), x["trial"], x["evaluation_dimension"]))

    out_path = test_jsonl_path(root, stem)
    _dump_jsonl(all_data_items, out_path)
    print(f"Saved {len(all_data_items)} rows -> {out_path}")
    return out_path


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Construct v4 test.jsonl from a Tau2 simulation JSON file.")
    p.add_argument(
        "--simulation",
        required=True,
        help="Path to simulation .json (e.g. data/simulations/2026-..._airline_llm_agent_....json).",
    )
    p.add_argument(
        "--data-root",
        default=None,
        help="Data root (default: $TAU2_DATA_ROOT or <repo>/data).",
    )
    p.add_argument(
        "--run-stem",
        default=None,
        help="Subfolder name under datas/eval_user_simulator/v4/ (default: simulation basename without .json).",
    )
    return p.parse_args()


if __name__ == "__main__":
    args = parse_args()
    construct_eval_data_from_simulation(
        simulation_path=args.simulation,
        data_root=args.data_root,
        run_stem=args.run_stem,
    )
