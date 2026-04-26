"""
对 construct_eval_data 生成的 test.jsonl 逐条调用评估模型（与 user_simulator 相同：tau2.utils.llm_utils.generate + litellm）。

写出 test.pred：每行 {"index": i, "text": ..., "success": true}，支持断点续跑。
"""

from __future__ import annotations

import argparse
import json
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Dict, List, Optional

from tau2.data_model.message import UserMessage
from tau2.utils.llm_utils import generate

from user_simulator.evaluation.v4.paths import default_data_root, pred_path, run_stem_from_simulation_path, test_jsonl_path


def load_jsonl(path: Path) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            rows.append(json.loads(line))
    return rows


def _load_valid_pred_rows(pred_path: Path) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    if not pred_path.exists():
        return rows
    with open(pred_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            idx = row.get("index")
            text = row.get("text")
            success = row.get("success")
            if not isinstance(idx, int):
                continue
            if success is False:
                continue
            if not (isinstance(text, str) and text.strip()):
                continue
            rows.append(row)
    return rows


def clean_pred_file(pred_path: Path) -> None:
    rows = _load_valid_pred_rows(pred_path)
    pred_path.parent.mkdir(parents=True, exist_ok=True)
    with open(pred_path, "w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def sort_pred_file(pred_path: Path) -> None:
    rows = _load_valid_pred_rows(pred_path)
    if not rows:
        return
    rows.sort(key=lambda r: r.get("index", 0))
    pred_path.parent.mkdir(parents=True, exist_ok=True)
    with open(pred_path, "w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def load_completed_indices(pred_path: Path, total_count: int) -> set:
    completed: set = set()
    if not pred_path.exists() or total_count <= 0:
        return completed
    with open(pred_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            idx = row.get("index")
            if idx is None or not isinstance(idx, int):
                continue
            if row.get("success") is True:
                completed.add(idx)
            elif row.get("text") and isinstance(row.get("text"), str) and row["text"].strip():
                completed.add(idx)
    return completed


def _call_evaluator(
    model: str,
    user_prompt: str,
    temperature: float,
    max_tokens: Optional[int],
    num_retries: int,
) -> str:
    kwargs: dict = {"temperature": temperature, "num_retries": num_retries}
    if max_tokens is not None:
        kwargs["max_tokens"] = max_tokens
    assistant_message = generate(
        model=model,
        messages=[UserMessage(role="user", content=user_prompt)],
        tools=None,
        role="agent",
        **kwargs,
    )
    return assistant_message.content or ""


def run_evaluation(
    test_path: Path,
    pred_path_out: Path,
    model: str = "gpt-4.1",
    temperature: float = 0.0,
    max_tokens: Optional[int] = None,
    num_workers: int = 8,
    skip_existing: bool = True,
    num_retries: int = 5,
) -> int:
    """
    返回新完成条数（0 表示全部跳过或空输入）。
    """
    items = load_jsonl(test_path)
    if not items:
        print(f"Empty test file: {test_path}")
        return 0

    total_count = len(items)
    clean_pred_file(pred_path_out)
    completed = load_completed_indices(pred_path_out, total_count)
    if skip_existing and len(completed) == total_count:
        print(f"Skip (all {total_count} done): {pred_path_out}")
        return 0

    remaining_indices = [i for i in range(total_count) if i not in completed]

    def one(idx: int) -> tuple[int, str, bool]:
        try:
            text = _call_evaluator(
                model=model,
                user_prompt=items[idx]["input"],
                temperature=temperature,
                max_tokens=max_tokens,
                num_retries=num_retries,
            )
            ok = bool(text.strip())
            return idx, text, ok
        except Exception as e:
            print(f"[index {idx}] error: {e}")
            return idx, "", False

    pred_path_out.parent.mkdir(parents=True, exist_ok=True)
    batch: list[tuple[int, str, bool]] = []
    with ThreadPoolExecutor(max_workers=max(1, num_workers)) as ex:
        futures = [ex.submit(one, i) for i in remaining_indices]
        for fut in as_completed(futures):
            batch.append(fut.result())
    batch.sort(key=lambda x: x[0])
    done = 0
    with open(pred_path_out, "a", encoding="utf-8") as out_f:
        for idx, text, ok in batch:
            if not ok:
                continue
            row = {"index": idx, "text": text, "success": True}
            out_f.write(json.dumps(row, ensure_ascii=False) + "\n")
            done += 1

    sort_pred_file(pred_path_out)
    print(f"Wrote {done} new predictions -> {pred_path_out} (was {len(completed)}/{total_count} done)")
    return done


def parse_args() -> argparse.Namespace:
    root = default_data_root()
    p = argparse.ArgumentParser(description="Run v4 evaluator (OpenAI-compatible via litellm).")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--test-jsonl", type=Path, help="Path to test.jsonl.")
    g.add_argument(
        "--simulation",
        type=Path,
        help="Simulation .json path; uses same run-stem as construct_eval_data.",
    )
    p.add_argument("--data-root", type=Path, default=root, help="Data root.")
    p.add_argument(
        "--run-stem",
        help="With --simulation, override folder name (default: basename without .json).",
    )
    p.add_argument("--eval-llm-name", default="gpt-4.1", help="Subfolder under pred_results/ (label only).")
    p.add_argument("--model", default="gpt-4.1", help="Litellm model name.")
    p.add_argument("--temperature", type=float, default=0.0)
    p.add_argument("--max-tokens", type=int, default=None)
    p.add_argument("--num-workers", type=int, default=8)
    p.add_argument("--num-retries", type=int, default=5)
    p.add_argument("--no-skip-existing", action="store_true")
    return p.parse_args()


def main() -> None:
    args = parse_args()
    if args.test_jsonl is not None:
        test_path = args.test_jsonl.resolve()
        run_stem = test_path.parent.name
    else:
        sim = args.simulation.resolve()
        run_stem = args.run_stem or run_stem_from_simulation_path(sim)
        test_path = test_jsonl_path(args.data_root, run_stem)

    if not test_path.exists():
        raise SystemExit(f"Missing test.jsonl: {test_path} (run construct_eval_data first)")

    pred_out = pred_path(args.data_root, args.eval_llm_name, run_stem)
    n = run_evaluation(
        test_path=test_path,
        pred_path_out=pred_out,
        model=args.model,
        temperature=args.temperature,
        max_tokens=args.max_tokens,
        num_workers=args.num_workers,
        skip_existing=not args.no_skip_existing,
        num_retries=args.num_retries,
    )
    print(f"Done. New completions: {n}")


if __name__ == "__main__":
    main()
