from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill


HEADER_FILL = PatternFill(fill_type="solid", fgColor="1F4E78")
SUBHEADER_FILL = PatternFill(fill_type="solid", fgColor="5B9BD5")
HEADER_FONT = Font(color="FFFFFF", bold=True)


def load_summary_json(path: Path) -> list[dict[str, Any]]:
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def autofit(ws) -> None:
    for column_cells in ws.columns:
        max_length = 0
        column_letter = column_cells[0].column_letter
        for cell in column_cells:
            value = "" if cell.value is None else str(cell.value)
            max_length = max(max_length, len(value))
        ws.column_dimensions[column_letter].width = min(max(max_length + 2, 12), 48)


def write_summary_sheet(ws, rows: list[dict[str, Any]]) -> None:
    headers = [
        "simulator",
        "num_tasks",
        "success_count",
        "success_rate",
        "pass_1",
        "pass_2",
        "pass_3",
        "avg_reward",
        "avg_agent_cost",
        "avg_user_cost",
        "avg_total_cost",
        "avg_duration_seconds",
        "avg_turns",
    ]
    ws.append(headers)
    for row in rows:
        ws.append([row.get(h) for h in headers])
    for cell in ws[1]:
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
    for row in ws.iter_rows(min_row=2, min_col=4, max_col=13):
        for cell in row:
            cell.number_format = "0.0000"
    ws.freeze_panes = "A2"
    autofit(ws)


def write_details_sheet(ws, rows: list[dict[str, Any]]) -> None:
    headers = [
        "simulator",
        "task_id",
        "trial",
        "reward",
        "success",
        "termination_reason",
        "duration",
        "agent_cost",
        "user_cost",
        "total_cost",
        "turn_count",
        "simulation_id",
        "timestamp",
    ]
    ws.append(headers)
    for row in rows:
        ws.append([row.get(h) for h in headers])
    for cell in ws[1]:
        cell.fill = SUBHEADER_FILL
        cell.font = HEADER_FONT
    for row in ws.iter_rows(min_row=2, min_col=4, max_col=10):
        for cell in row:
            cell.number_format = "0.0000"
    ws.freeze_panes = "A2"
    autofit(ws)


def write_meta_sheet(ws, batch_name: str, result_json: str) -> None:
    simulators = "base, nc5, caps_v3"
    summary_path = Path(result_json)
    if summary_path.exists():
        try:
            loaded = load_summary_json(summary_path)
            simulator_names = []
            seen = set()
            for row in loaded:
                sim = row.get("simulator")
                if sim and sim not in seen:
                    simulator_names.append(sim)
                    seen.add(sim)
            if simulator_names:
                simulators = ", ".join(simulator_names)
        except Exception:
            pass
    rows = [
        ("experiment", batch_name),
        ("domain", "retail"),
        ("agent_model", "qwen3-moe-235b"),
        ("user_model", "qwen3-moe-235b"),
        ("simulators", simulators),
        ("num_trials", 3),
        ("evaluation", "tau2 compute_metrics pass^k only; no v4 llm grading"),
        ("summary_json", result_json),
    ]
    for item in rows:
        ws.append(item)
    for cell in ws["A"]:
        cell.fill = PatternFill(fill_type="solid", fgColor="D9EAD3")
        cell.font = Font(bold=True)
    autofit(ws)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--summary-json", required=True)
    parser.add_argument("--output-xlsx", required=True)
    parser.add_argument("--batch-name", required=True)
    args = parser.parse_args()

    summary_path = Path(args.summary_json)
    rows = load_summary_json(summary_path)

    per_simulator: dict[str, dict[str, Any]] = {}
    detail_rows: list[dict[str, Any]] = []
    for row in rows:
        sim = row["simulator"]
        if sim not in per_simulator:
            per_simulator[sim] = row["aggregate"]
            per_simulator[sim]["simulator"] = sim
        detail = dict(row["detail"])
        detail["simulator"] = sim
        detail_rows.append(detail)

    wb = Workbook()
    ws_summary = wb.active
    ws_summary.title = "Summary"
    write_summary_sheet(ws_summary, list(per_simulator.values()))

    ws_details = wb.create_sheet("Per Task")
    write_details_sheet(ws_details, detail_rows)

    ws_meta = wb.create_sheet("Meta")
    write_meta_sheet(ws_meta, args.batch_name, args.summary_json)

    output_path = Path(args.output_xlsx)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(output_path)


if __name__ == "__main__":
    main()

