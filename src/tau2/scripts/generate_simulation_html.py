#!/usr/bin/env python3
import argparse
import html
import json
from pathlib import Path
from typing import Any, Dict, List

from rich.prompt import IntPrompt

from tau2.data_model.message import AssistantMessage, ToolMessage, UserMessage
from tau2.data_model.simulation import Results
from tau2.utils.display import ConsoleDisplay
from tau2.utils.utils import DATA_DIR


def _safe_name(name: str) -> str:
    return "".join(ch if ch.isalnum() or ch in ("-", "_", ".") else "_" for ch in name)


def _read_results(path: Path) -> Results:
    return Results.load(path)


def _extract_caps_turns(messages: List[Any]) -> List[Dict[str, Any]]:
    turns = []
    for m in messages:
        if not isinstance(m, UserMessage):
            continue
        rg = m.response_generation or {}
        trace = rg.get("caps_trace")
        if trace:
            turns.append(trace)
    return turns


def _escape(x: Any) -> str:
    return html.escape(str(x)) if x is not None else ""


def _format_caps_params_html(caps_params: Any) -> str:
    if not isinstance(caps_params, dict):
        return f"<pre>{_escape(caps_params)}</pre>"

    z0 = caps_params.get("z0", {})
    thresholds = caps_params.get("thresholds", {})
    eta_plus = caps_params.get("eta_plus", "N/A")
    eta_minus = caps_params.get("eta_minus", "N/A")
    lam = caps_params.get("lambda", "N/A")
    max_hist = caps_params.get("max_caps_history", "N/A")
    rule_step = caps_params.get("rule_step", {})

    def _kv_grid(data: Dict[str, Any]) -> str:
        if not data:
            return "<div class='kv-empty'>N/A</div>"
        cells = []
        for k, v in data.items():
            cells.append(
                f"<div class='kv-cell'><span class='kv-k'>{_escape(k)}</span><span class='kv-v'>{_escape(v)}</span></div>"
            )
        return "".join(cells)

    return f"""
<div class="caps-grid">
  <div class="caps-card">
    <div class="caps-title">Core Dynamics</div>
    <div class="kv-cell"><span class="kv-k">eta_plus</span><span class="kv-v">{_escape(eta_plus)}</span></div>
    <div class="kv-cell"><span class="kv-k">eta_minus</span><span class="kv-v">{_escape(eta_minus)}</span></div>
    <div class="kv-cell"><span class="kv-k">lambda</span><span class="kv-v">{_escape(lam)}</span></div>
    <div class="kv-cell"><span class="kv-k">max_caps_history</span><span class="kv-v">{_escape(max_hist)}</span></div>
  </div>
  <div class="caps-card">
    <div class="caps-title">Initial State (z0)</div>
    {_kv_grid(z0)}
  </div>
  <div class="caps-card">
    <div class="caps-title">Behavior Thresholds</div>
    {_kv_grid(thresholds)}
  </div>
  <div class="caps-card full">
    <div class="caps-title">Rule Mapping (rule_step)</div>
    <details>
      <summary>Expand rule weights</summary>
      <pre>{_escape(json.dumps(rule_step, ensure_ascii=False, indent=2))}</pre>
    </details>
  </div>
</div>
"""


def _format_caps_trace_html(trace: Dict[str, Any]) -> str:
    tags = trace.get("tags") or []
    tag_html = "".join([f"<span class='tag'>{_escape(t)}</span>" for t in tags]) or "<span class='tag muted'>None</span>"
    dst_event = trace.get("dst_event") or {}
    stop_blocked_by_pending_slots = bool(trace.get("stop_blocked_by_pending_slots", trace.get("stop_blocked_by_unfinished_dst", False)))

    def _as_dict(v: Any) -> Dict[str, Any]:
        if isinstance(v, dict):
            return v
        try:
            return json.loads(v)
        except Exception:
            return {}

    z_prev_d = _as_dict(trace.get("Z_prev") or {})
    z_next_d = _as_dict(trace.get("Z_next") or {})

    # Auto-detect dimensions from the actual data rather than hard-coding v1 names.
    # Priority: keys present in Z_next, then Z_prev, fallback to v1 defaults.
    _V1_DIMS = ["alpha", "beta", "gamma", "delta"]
    _V2_DIMS = ["alpha", "tau", "gamma", "sigma"]
    combined_keys = list(z_next_d.keys()) or list(z_prev_d.keys())
    if combined_keys:
        # Preserve a canonical order: alpha first, then the rest in their natural order.
        seen = set()
        dims = [k for k in combined_keys if not (k in seen or seen.add(k))]
    else:
        dims = _V1_DIMS  # safe fallback if trace is empty

    def _fmt_val(v: Any) -> str:
        if isinstance(v, (int, float)):
            return f"{v:.4f}"
        try:
            fv = float(v)
            return f"{fv:.4f}"
        except Exception:
            return str(v) if v is not None else ""

    rows = []
    for d in dims:
        rows.append(
            "<tr>"
            f"<td>{_escape(d)}</td>"
            f"<td>{_escape(_fmt_val(z_prev_d.get(d, '')))}</td>"
            f"<td>{_escape(_fmt_val(z_next_d.get(d, '')))}</td>"
            "</tr>"
        )

    # Format E_t as a structured table.
    # Support both v1 (e1~e4) and v2 (e1~e5); detect from actual keys.
    raw_e = trace.get("E_t")

    def _as_e_dict(v: Any) -> Dict[str, Any]:
        if isinstance(v, dict):
            return v
        if isinstance(v, (list, tuple)):
            return {f"e{i+1}": val for i, val in enumerate(v)}
        try:
            parsed = json.loads(v)
            if isinstance(parsed, dict):
                return parsed
            if isinstance(parsed, (list, tuple)):
                return {f"e{i+1}": val for i, val in enumerate(parsed)}
        except Exception:
            return {}
        return {}

    # Meaning tables for v1 and v2 perceiver dimensions.
    _E_META_V1 = {
        "e1": "correctness",
        "e2": "clarity",
        "e3": "progress",
        "e4": "respect",
    }
    _E_META_V2 = {
        "e1": "effectiveness",
        "e2": "empathy",
        "e3": "competence",
        "e4": "transparency",
        "e5": "efficiency",
    }

    e_dict = _as_e_dict(raw_e) if raw_e is not None else {}
    # Pick the right meta table based on which keys are present.
    e_meta = _E_META_V2 if "e5" in e_dict else _E_META_V1
    e_keys = sorted(e_dict.keys())  # e1, e2, ... in order

    e_rows = []
    for key in e_keys:
        e_rows.append(
            "<tr>"
            f"<td>{_escape(key)}</td>"
            f"<td>{_escape(e_meta.get(key, ''))}</td>"
            f"<td>{_escape(e_dict.get(key, ''))}</td>"
            "</tr>"
        )

    if e_rows:
        e_table_html = (
            "<div class='trace-header'><span class='trace-label'>E</span>"
            "<span class='trace-value'>(-1,0,+1 for each dim)</span></div>"
            "<table class='trace-table'>"
            "<thead><tr><th>feature</th><th>meaning</th><th>value</th></tr></thead>"
            f"<tbody>{''.join(e_rows)}</tbody>"
            "</table>"
        )
    else:
        e_table_html = (
            f"<div class='trace-header'><span class='trace-label'>E</span>"
            f"<span class='trace-value'>{_escape(raw_e)}</span></div>"
        )

    dst_event_html = ""
    if isinstance(dst_event, dict) and dst_event:
        event_type = dst_event.get("event_type")
        event_bits = []
        if event_type and event_type != "none":
            event_bits.append(f"type={event_type}")
        if dst_event.get("slot_name"):
            event_bits.append(f"slot={dst_event.get('slot_name')}")
        if dst_event.get("recovery_delay_turns") not in (None, ""):
            event_bits.append(f"recovery_delay={dst_event.get('recovery_delay_turns')}")
        if dst_event.get("surfaced_turn") not in (None, ""):
            event_bits.append(f"surfaced_turn={dst_event.get('surfaced_turn')}")
        if dst_event.get("value_after") not in (None, ""):
            event_bits.append(f"value_after={dst_event.get('value_after')}")
        if event_bits:
            dst_event_html = (
                "<div class='trace-header'><span class='trace-label'>dst_event</span>"
                f"<span class='trace-value'>{_escape(', '.join(str(bit) for bit in event_bits))}</span></div>"
            )

    stop_guard_html = ""
    if stop_blocked_by_pending_slots:
        stop_guard_html = (
            "<div class='trace-header'><span class='trace-label'>stop_guard</span>"
            "<span class='trace-value'>blocked stop due to pending slots</span></div>"
        )

    # Optional v3 DST snapshot rendering.
    raw_dst_slots = trace.get("dst_slots") or {}
    dst_slots = raw_dst_slots if isinstance(raw_dst_slots, dict) else {}
    dst_rows = []
    for slot_name, slot_state in sorted(dst_slots.items(), key=lambda kv: kv[0]):
        s = slot_state if isinstance(slot_state, dict) else {}
        active_badge = "active" if bool(s.get("is_active", False)) else ""
        dst_rows.append(
            "<tr>"
            f"<td>{_escape(slot_name)}</td>"
            f"<td>{_escape(s.get('status', ''))}</td>"
            f"<td>{_escape(s.get('perturbation_type', ''))}</td>"
            f"<td>{_escape(s.get('perturbation_phase', ''))}</td>"
            f"<td>{_escape(s.get('armed_turn', ''))}</td>"
            f"<td>{_escape(s.get('surfaced_turn', ''))}</td>"
            f"<td>{_escape(s.get('recovery_delay_turns', ''))}</td>"
            f"<td>{_escape(s.get('surface_value', ''))}</td>"
            f"<td>{_escape(s.get('true_value', ''))}</td>"
            f"<td>{_escape(active_badge)}</td>"
            "</tr>"
        )
    dst_table_html = ""
    if dst_rows:
        dst_table_html = (
            "<div class='trace-header'><span class='trace-label'>dst_slots</span>"
            "<span class='trace-value'>(per-slot state at this user turn)</span></div>"
            "<div class='dst-scroll'>"
            "<table class='trace-table dst-table'>"
            "<thead><tr>"
            "<th>slot</th><th>status</th><th>type</th><th>phase</th>"
            "<th>armed</th><th>surfaced</th><th>recovery_delay</th><th>surface_value</th><th>true_value</th><th>active</th>"
            "</tr></thead>"
            f"<tbody>{''.join(dst_rows)}</tbody>"
            "</table>"
            "</div>"
        )

    return (
        "<div class='caps-trace'>"
        f"<div class='trace-header'><span class='trace-label'>turn</span><span class='trace-value'>{_escape(trace.get('turn'))}</span></div>"
        f"{e_table_html}"
        "<table class='trace-table'>"
        "<thead><tr><th>dim</th><th>Z_prev</th><th>Z_next</th></tr></thead>"
        f"<tbody>{''.join(rows)}</tbody>"
        "</table>"
        f"<div class='trace-header'><span class='trace-label'>tags</span><span class='trace-tags'>{tag_html}</span></div>"
        f"{dst_event_html}"
        f"{stop_guard_html}"
        f"{dst_table_html}"
        "</div>"
    )


def _format_task_background_html(task: Any) -> str:
    if task is None:
        return ""
    scenario = getattr(task, "user_scenario", None)
    if scenario is None:
        return ""
    persona = getattr(scenario, "persona", None)
    instructions = getattr(scenario, "instructions", None)
    persona_html = (
        f"<div class='scenario-item'><b>Persona:</b><div class='scenario-text'>{_escape(persona)}</div></div>"
        if persona
        else "<div class='scenario-item'><b>Persona:</b><div class='scenario-text muted'>None</div></div>"
    )
    instr_html = (
        f"<div class='scenario-item'><b>Instructions:</b><pre>{_escape(instructions)}</pre></div>"
        if instructions is not None
        else "<div class='scenario-item'><b>Instructions:</b><div class='scenario-text muted'>None</div></div>"
    )
    return (
        "<details class='scenario-box' open>"
        "<summary>Task Background (User Scenario)</summary>"
        f"{persona_html}{instr_html}"
        "</details>"
    )


def _render_simulation_block(sim, sim_idx: int, task: Any = None) -> str:
    caps_turns = _extract_caps_turns(sim.messages)

    # Auto-detect hidden-state dimension names from the first available trace.
    # This makes the chart compatible with both v1 (beta/delta) and v2 (tau/sigma).
    _DEFAULT_DIMS = ["alpha", "beta", "gamma", "delta"]
    detected_dims: list[str] = _DEFAULT_DIMS
    for trace in caps_turns:
        keys = list((trace.get("Z_next") or {}).keys())
        if keys:
            detected_dims = keys
            break

    z_series: Dict[str, list] = {d: [] for d in detected_dims}
    x_turns = []
    for trace in caps_turns:
        x_turns.append(trace.get("turn"))
        z_next = trace.get("Z_next", {})
        for key in z_series:
            z_series[key].append(float(z_next.get(key, 0.0)))

    rows = []
    for m in sim.messages:
        role = m.role
        content = getattr(m, "content", "")
        turn_idx = getattr(m, "turn_idx", None)
        caps_cell = ""
        if isinstance(m, UserMessage):
            rg = m.response_generation or {}
            trace = rg.get("caps_trace")
            if trace:
                caps_cell = _format_caps_trace_html(trace)
        role_badge = f"<span class='role-pill role-{_escape(role)}'>{_escape(role)}</span>"
        rows.append(
            "<tr>"
            f"<td>{_escape(turn_idx)}</td>"
            f"<td>{role_badge}</td>"
            f"<td><div class='msg-content'>{_escape(content)}</div></td>"
            f"<td>{caps_cell}</td>"
            "</tr>"
        )

    chart_id = f"caps_chart_{sim_idx}"
    scenario_html = _format_task_background_html(task)
    return f"""
<section class="sim-block">
  <h2>Simulation #{sim_idx + 1} | task={_escape(sim.task_id)} | trial={_escape(sim.trial)}</h2>
  <div class="meta">
    <span>termination: {_escape(sim.termination_reason)}</span>
    <span>reward: {_escape(sim.reward_info.reward if sim.reward_info else "N/A")}</span>
    <span>duration: {_escape(sim.duration)}</span>
  </div>
  {scenario_html}
  <div class="chart-wrap">
    <canvas id="{chart_id}" width="980" height="260"></canvas>
  </div>
  <div class="sim-table-wrap">
  <table class="sim-table" data-resizable="true">
    <thead>
      <tr><th>turn_idx</th><th>role</th><th>content</th><th>caps trace</th></tr>
    </thead>
    <tbody>
      {''.join(rows)}
    </tbody>
  </table>
  </div>
</section>
<script>
(function() {{
  const canvas = document.getElementById("{chart_id}");
  if (!canvas) return;
  const ctx = canvas.getContext("2d");
  const W = canvas.width, H = canvas.height;
  const pad = 32;
  const xs = {x_turns};
  const series = {{
    {chr(10).join(f'    {d}: {z_series[d]},' for d in detected_dims)}
  }};
  if (xs.length === 0) {{
    ctx.fillStyle = "#666"; ctx.font = "14px sans-serif";
    ctx.fillText("No CAPS traces found in this simulation.", 20, 40);
    return;
  }}
  ctx.clearRect(0,0,W,H);
  ctx.strokeStyle = "#ddd";
  ctx.beginPath();
  ctx.moveTo(pad, H - pad); ctx.lineTo(W - pad, H - pad); ctx.lineTo(W - pad, pad);
  ctx.stroke();
  const xMin = Math.min(...xs), xMax = Math.max(...xs);
  function px(x) {{
    if (xMax === xMin) return pad + (W - 2*pad) / 2;
    return pad + (x - xMin) * (W - 2*pad) / (xMax - xMin);
  }}
  function py(y) {{ return H - pad - y * (H - 2*pad); }}
  // y-axis labels for 1.0 and 0.0
  ctx.fillStyle = "#6b7280";
  ctx.font = "11px sans-serif";
  ctx.fillText("1.0", 4, pad + 4);
  ctx.fillText("0.0", 4, H - pad + 4);
  // x-axis ticks and labels (turn_idx)
  ctx.strokeStyle = "#e5e7eb";
  xs.forEach((xVal) => {{
    const x = px(xVal);
    ctx.beginPath();
    ctx.moveTo(x, H - pad);
    ctx.lineTo(x, H - pad + 4);
    ctx.stroke();
    ctx.fillText(String(xVal), x - 4, H - pad + 16);
  }});
  // Color map covers both v1 dims (beta/delta) and v2 dims (tau/sigma).
  const colors = {{
    alpha:"#d62728", beta:"#1f77b4", gamma:"#2ca02c", delta:"#9467bd",
    tau:"#1f77b4",   sigma:"#e07b00",
  }};
  Object.keys(series).forEach((k, idx) => {{
    const ys = series[k];
    if (!ys || ys.length === 0) return;
    ctx.strokeStyle = colors[k];
    ctx.lineWidth = 2;
    ctx.beginPath();
    ys.forEach((y, i) => {{
      const x = px(xs[i]); const yy = py(y);
      if (i === 0) ctx.moveTo(x, yy); else ctx.lineTo(x, yy);
    }});
    ctx.stroke();
    ctx.fillStyle = colors[k];
    ctx.fillText(k, W - 120, 20 + idx * 16);
  }});
}})();
</script>
"""


def _render_detail_html(results: Results, source_file: str) -> str:
    info = results.info
    user_llm_args = info.user_info.llm_args or {}
    caps_params = user_llm_args.get("caps_params_effective") or user_llm_args.get("caps_params")
    task_map = {str(t.id): t for t in (results.tasks or [])}
    sim_blocks = [
        _render_simulation_block(sim, idx, task=task_map.get(str(sim.task_id)))
        for idx, sim in enumerate(results.simulations)
    ]
    return f"""<!doctype html>
<html>
<head>
  <meta charset="utf-8" />
  <title>Simulation Report - {_escape(source_file)}</title>
  <style>
    :root {{
      --bg: #f7f9fc;
      --panel: #ffffff;
      --text: #1f2937;
      --sub: #6b7280;
      --line: #e5e7eb;
      --accent: #0f766e;
      --user: #2563eb;
      --assistant: #7c3aed;
      --tool: #b45309;
    }}
    body {{ font-family: "Segoe UI", Tahoma, sans-serif; margin: 0; background: var(--bg); color: var(--text); }}
    .wrap {{ width: min(96vw, 1800px); max-width: 1800px; margin: 20px auto; padding: 0 16px 28px; }}
    h1 {{ margin: 0 0 8px; }}
    .top-meta {{ background: var(--panel); border: 1px solid var(--line); padding: 14px; border-radius: 10px; box-shadow: 0 2px 8px rgba(0,0,0,.03); }}
    .meta-grid {{ display: grid; grid-template-columns: repeat(2, minmax(260px, 1fr)); gap: 8px 16px; margin-bottom: 12px; }}
    .meta-item {{ color: var(--sub); }}
    .meta-item b {{ color: var(--text); }}
    .caps-grid {{ display: grid; grid-template-columns: repeat(3, minmax(220px, 1fr)); gap: 10px; }}
    .caps-card {{ background: #fcfcfd; border: 1px solid var(--line); border-radius: 8px; padding: 10px; }}
    .caps-card.full {{ grid-column: 1 / -1; }}
    .caps-title {{ font-weight: 600; margin-bottom: 8px; color: var(--accent); }}
    .kv-cell {{ display: flex; justify-content: space-between; gap: 10px; border-bottom: 1px dashed #edf0f3; padding: 4px 0; }}
    .kv-k {{ color: var(--sub); }}
    .kv-v {{ font-weight: 600; }}
    .caps-card pre {{ margin: 8px 0 0; padding: 10px; background: #0b1020; color: #d1e5ff; border-radius: 8px; overflow: auto; }}
    .sim-block {{ margin-top: 18px; background: var(--panel); border: 1px solid var(--line); border-radius: 10px; padding: 14px; box-shadow: 0 2px 8px rgba(0,0,0,.03); }}
    .sim-block h2 {{ margin: 0 0 8px; font-size: 18px; }}
    .meta {{ display: flex; flex-wrap: wrap; gap: 10px; color: var(--sub); margin-bottom: 8px; }}
    .meta span {{ padding: 4px 8px; background: #f3f4f6; border-radius: 999px; }}
    .sim-table-wrap {{ overflow-x: auto; width: 100%; border: 1px solid #eef2f7; border-radius: 8px; margin-top: 10px; }}
    table {{ width: 100%; border-collapse: collapse; margin-top: 10px; table-layout: fixed; background: #fff; }}
    th, td {{ border: 1px solid #edf0f3; padding: 8px; vertical-align: top; font-size: 13px; }}
    th {{ background: #f9fafb; text-align: left; }}
    .sim-table {{ min-width: 1400px; margin-top: 0; table-layout: fixed; }}
    .sim-table th, .sim-table td {{ min-width: 80px; }}
    .sim-table th:nth-child(1), .sim-table td:nth-child(1) {{ width: 90px; }}
    .sim-table th:nth-child(2), .sim-table td:nth-child(2) {{ width: 120px; }}
    .sim-table th:nth-child(3), .sim-table td:nth-child(3) {{ width: 45%; white-space: pre-wrap; word-break: break-word; }}
    .sim-table th:nth-child(4), .sim-table td:nth-child(4) {{ width: 43%; white-space: pre-wrap; word-break: break-word; }}
    .sim-table th {{ position: relative; user-select: none; }}
    .sim-table .col-resizer {{
      position: absolute;
      top: 0;
      right: 0;
      width: 8px;
      height: 100%;
      cursor: col-resize;
      touch-action: none;
    }}
    .sim-table .col-resizer:hover {{ background: rgba(15, 118, 110, 0.18); }}
    .sim-table .is-resizing {{ background: #f0fdfa; }}
    .chart-wrap {{ margin-top: 8px; margin-bottom: 10px; }}
    .scenario-box {{ margin: 8px 0 10px; border: 1px solid var(--line); border-radius: 8px; background: #fbfdff; padding: 8px 10px; }}
    .scenario-box summary {{ cursor: pointer; font-weight: 600; color: var(--accent); margin-bottom: 6px; }}
    .scenario-item {{ margin: 6px 0; }}
    .scenario-text {{ white-space: pre-wrap; word-break: break-word; line-height: 1.45; }}
    .scenario-item pre {{ margin: 4px 0 0; padding: 10px; white-space: pre-wrap; word-break: break-word; background: #0b1020; color: #d1e5ff; border-radius: 8px; }}
    .muted {{ color: var(--sub); }}
    .role-pill {{ padding: 3px 9px; border-radius: 999px; font-size: 12px; font-weight: 600; color: #fff; }}
    .role-user {{ background: var(--user); }}
    .role-assistant {{ background: var(--assistant); }}
    .role-tool {{ background: var(--tool); }}
    .msg-content {{ line-height: 1.45; }}
    .caps-trace {{ font-size: 12px; max-width: 100%; }}
    .trace-header {{ display:flex; justify-content: space-between; gap:8px; margin-bottom:3px; }}
    .trace-label {{ color: var(--sub); font-weight: 600; }}
    .trace-value {{ font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono", "Courier New", monospace; }}
    .trace-table {{ width:100%; border-collapse: collapse; margin:4px 0 2px; }}
    .trace-table th, .trace-table td {{ border:1px solid #e5e7eb; padding:2px 4px; text-align:left; }}
    .trace-table th {{ background:#f9fafb; }}
    .dst-scroll {{ overflow-x: auto; width: 100%; border: 1px solid #eef2f7; border-radius: 6px; }}
    .dst-table {{ min-width: 980px; table-layout: auto; margin: 0; }}
    .dst-table th, .dst-table td {{ white-space: nowrap; padding: 4px 6px; }}
    .dst-table td:nth-child(7), .dst-table td:nth-child(8) {{ white-space: pre-wrap; word-break: break-word; min-width: 180px; }}
    .tag {{ display: inline-block; margin-right: 6px; margin-top: 3px; padding: 2px 8px; border-radius: 999px; background: #ecfeff; color: #0f766e; border: 1px solid #a5f3fc; font-size: 12px; }}
    .tag.muted {{ background: #f3f4f6; color: #6b7280; border-color: #e5e7eb; }}
  </style>
</head>
<body>
  <div class="wrap">
  <h1>Simulation Report</h1>
  <div class="top-meta">
    <div class="meta-grid">
      <div class="meta-item"><b>source file:</b> {_escape(source_file)}</div>
      <div class="meta-item"><b>domain:</b> {_escape(info.environment_info.domain_name)}</div>
      <div class="meta-item"><b>agent:</b> {_escape(info.agent_info.implementation)} | <b>llm:</b> {_escape(info.agent_info.llm)}</div>
      <div class="meta-item"><b>user:</b> {_escape(info.user_info.implementation)} | <b>llm:</b> {_escape(info.user_info.llm)}</div>
    </div>
    <div class="caps-title">CAPS Initial / Effective Parameters</div>
    {_format_caps_params_html(caps_params)}
  </div>
  {''.join(sim_blocks)}
  </div>
</body>
<script>
(function () {{
  function initResizableTable(table) {{
    const headers = table.querySelectorAll("thead th");
    if (!headers.length) return;

    headers.forEach((th) => {{
      th.style.width = th.offsetWidth + "px";
    }});
    table.style.tableLayout = "fixed";

    headers.forEach((th) => {{
      const resizer = document.createElement("span");
      resizer.className = "col-resizer";
      resizer.setAttribute("aria-hidden", "true");
      th.appendChild(resizer);

      let startX = 0;
      let startWidth = 0;

      function onMouseMove(e) {{
        const delta = e.clientX - startX;
        const nextWidth = Math.max(80, startWidth + delta);
        th.style.width = nextWidth + "px";
      }}

      function onMouseUp() {{
        th.classList.remove("is-resizing");
        document.removeEventListener("mousemove", onMouseMove);
        document.removeEventListener("mouseup", onMouseUp);
      }}

      resizer.addEventListener("mousedown", (e) => {{
        e.preventDefault();
        startX = e.clientX;
        startWidth = th.offsetWidth;
        th.classList.add("is-resizing");
        document.addEventListener("mousemove", onMouseMove);
        document.addEventListener("mouseup", onMouseUp);
      }});
    }});
  }}

  document.querySelectorAll('table[data-resizable="true"]').forEach(initResizableTable);
}})();
</script>
</html>
"""


def _render_index_html(rows: List[Dict[str, str]]) -> str:
    body_rows = []
    for r in rows:
        body_rows.append(
            "<tr>"
            f"<td>{_escape(r['source'])}</td>"
            f"<td>{_escape(r['domain'])}</td>"
            f"<td>{_escape(r['agent'])}</td>"
            f"<td>{_escape(r['user'])}</td>"
            f"<td><a href=\"{_escape(r['report'])}\" target=\"_blank\">open</a></td>"
            "</tr>"
        )
    return f"""<!doctype html>
<html>
<head>
  <meta charset="utf-8" />
  <title>Simulation Reports Index</title>
  <style>
    body {{ font-family: "Segoe UI", Tahoma, sans-serif; margin: 20px; background:#f7f9fc; color:#1f2937; }}
    .wrap {{ max-width: 1200px; margin: 0 auto; background: #fff; border:1px solid #e5e7eb; border-radius:10px; padding: 14px; }}
    table {{ width: 100%; border-collapse: collapse; }}
    th, td {{ border: 1px solid #e5e7eb; padding: 8px; text-align: left; }}
    th {{ background: #f9fafb; }}
    a {{ color: #0f766e; text-decoration: none; font-weight: 600; }}
  </style>
</head>
<body>
  <div class="wrap">
  <h1>Simulation HTML Reports</h1>
  <p>Choose a record and open its generated HTML report.</p>
  <table>
    <thead><tr><th>source</th><th>domain</th><th>agent</th><th>user</th><th>report</th></tr></thead>
    <tbody>{''.join(body_rows)}</tbody>
  </table>
  </div>
</body>
</html>"""


def generate_reports(sim_files: List[Path], output_dir: Path) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    index_rows = []
    for sim_file in sim_files:
        try:
            results = _read_results(sim_file)
        except Exception as e:
            ConsoleDisplay.console.print(f"[red]Skip {sim_file.name}: {e}[/red]")
            continue
        report_name = f"{_safe_name(sim_file.stem)}.html"
        report_path = output_dir / report_name
        report_html = _render_detail_html(results, sim_file.name)
        report_path.write_text(report_html, encoding="utf-8")
        index_rows.append(
            {
                "source": sim_file.name,
                "domain": results.info.environment_info.domain_name,
                "agent": results.info.agent_info.implementation,
                "user": results.info.user_info.implementation,
                "report": report_name,
            }
        )
        ConsoleDisplay.console.print(f"[green]Generated:[/green] {report_path}")

    index_path = output_dir / "index.html"
    index_path.write_text(_render_index_html(index_rows), encoding="utf-8")
    ConsoleDisplay.console.print(f"[bold green]Index:[/bold green] {index_path}")


def _pick_files_interactively(sim_dir: Path) -> List[Path]:
    files = sorted(sim_dir.glob("*.json"))
    if not files:
        return []
    ConsoleDisplay.console.print("\n[bold blue]Available simulation files:[/]")
    for i, f in enumerate(files, 1):
        ConsoleDisplay.console.print(f"{i}. {f.name}")
    choice = IntPrompt.ask(
        f"\nSelect one file (1-{len(files)}), or 0 for all", default=0
    )
    if choice == 0:
        return files
    if 1 <= choice <= len(files):
        return [files[choice - 1]]
    return []


def main():
    parser = argparse.ArgumentParser(description="Generate local HTML reports for simulations.")
    parser.add_argument(
        "--sim-dir",
        type=str,
        default=str((DATA_DIR / "simulations").resolve()),
        help="Directory containing simulation json files.",
    )
    parser.add_argument(
        "--output-dir",
        type=str,
        default=str((DATA_DIR / "simulations" / "html_reports").resolve()),
        help="Directory to write generated html files.",
    )
    parser.add_argument(
        "--file",
        type=str,
        default=None,
        help="Generate report for one simulation file name in sim-dir.",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="Generate reports for all simulation files.",
    )
    args = parser.parse_args()

    sim_dir = Path(args.sim_dir)
    out_dir = Path(args.output_dir)
    if not sim_dir.exists():
        ConsoleDisplay.console.print(f"[red]Simulation directory not found: {sim_dir}[/red]")
        return

    if args.file:
        target = sim_dir / args.file
        if not target.exists():
            ConsoleDisplay.console.print(f"[red]File not found: {target}[/red]")
            return
        sim_files = [target]
    elif args.all:
        sim_files = sorted(sim_dir.glob("*.json"))
    else:
        sim_files = _pick_files_interactively(sim_dir)

    if not sim_files:
        ConsoleDisplay.console.print("[yellow]No simulation files selected.[/yellow]")
        return

    generate_reports(sim_files=sim_files, output_dir=out_dir)


if __name__ == "__main__":
    main()

