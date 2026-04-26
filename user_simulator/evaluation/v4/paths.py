"""统一 v4 评估产物路径：基于 simulation 文件名 stem（无目录层级假设）。"""

from __future__ import annotations

import os
from pathlib import Path

DATAS_REL = Path("datas/eval_user_simulator/v4")
PRED_REL = Path("eval_user_simulator/v4")


def default_data_root() -> Path:
    return Path(
        os.environ.get(
            "TAU2_DATA_ROOT",
            Path(__file__).resolve().parents[3] / "data",
        )
    )


def run_stem_from_simulation_path(simulation_path: str | Path) -> str:
    return Path(simulation_path).stem


def test_jsonl_path(data_root: str | Path, run_stem: str) -> Path:
    return Path(data_root) / DATAS_REL / run_stem / "test.jsonl"


def pred_path(data_root: str | Path, eval_llm_name: str, run_stem: str) -> Path:
    return Path(data_root) / "pred_results" / eval_llm_name / PRED_REL / run_stem / "test.pred"
