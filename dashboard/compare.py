"""Policy comparison rows and a bar chart. Numbers come from run_metrics."""

from __future__ import annotations

import math

import pandas as pd
import plotly.graph_objects as go

from dashboard.prepare import POLICY_IDS
from src.plotting import POLICY_COLORS

METRICS = (
    ("max_queue_mb", "Max central queue", "MB", "max_central_queue_bytes", 1_000_000.0),
    ("mean_latency_s", "Mean new-data latency", "s", "new_latency_mean_sec", 1.0),
    ("p95_latency_s", "P95 new-data latency", "s", "new_latency_p95_sec", 1.0),
    ("clearance_s", "Backlog clearance", "s", "global_backlog_clearance_sec", 1.0),
    ("backlog_left_mb", "Backlog still at edges", "MB", "remaining_backlog_bytes", 1_000_000.0),
)

METRIC_HELP = {
    "max_queue_mb": "Largest waiting queue at the center. The packet in service is not included.",
    "mean_latency_s": "Mean end-to-end time of finished new packets. Unfinished packets are left out.",
    "p95_latency_s": "95th percentile of that same finished-new-packet latency.",
    "clearance_s": "From the earliest reconnect to the last processed backlog packet. Not finished until every backlog packet is processed.",
    "backlog_left_mb": "Backlog bytes that have not finished sending.",
}


def _finite(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _status(metrics: dict, valid: bool) -> str:
    if not valid:
        return "Invalid"
    if _finite(metrics.get("global_backlog_clearance_sec")):
        return "Valid · cleared"
    return "Valid · not finished"


def comparison_rows(runs: dict[str, tuple]) -> list[dict]:
    """One row per policy. ``runs`` values are the cached simulation tuples."""

    rows = []
    for name, payload in runs.items():
        metrics = payload[0]
        errors = payload[6]
        row = {
            "policy": name,
            "policy_id": POLICY_IDS[name],
            "label": f"{POLICY_IDS[name]} {name}",
            "status": _status(metrics, not errors),
            "valid": not errors,
        }
        for key, _title, _unit, source, scale in METRICS:
            raw = metrics.get(source)
            row[key] = (raw / scale) if _finite(raw) else None
        rows.append(row)
    return rows


def comparison_table(rows: list[dict]) -> pd.DataFrame:
    frame = pd.DataFrame(rows)
    display = pd.DataFrame(
        {
            "Policy": frame["label"],
            "Max queue (MB)": frame["max_queue_mb"].map(_format_number),
            "Mean new latency (s)": frame["mean_latency_s"].map(_format_number),
            "P95 new latency (s)": frame["p95_latency_s"].map(_format_number),
            "Clearance (s)": frame["clearance_s"].map(_format_number),
            "Backlog left (MB)": frame["backlog_left_mb"].map(_format_number),
            "Status": frame["status"],
        }
    )
    return display


def _format_number(value) -> str:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return "Not finished"
    return f"{value:.3f}"


def metric_bar_figure(rows: list[dict], metric_key: str, policies: list[str]) -> go.Figure:
    spec = next(item for item in METRICS if item[0] == metric_key)
    title, unit = spec[1], spec[2]
    chosen = [row for row in rows if row["policy"] in policies]
    fig = go.Figure()
    for row in chosen:
        value = row.get(metric_key)
        if value is None:
            continue
        fig.add_trace(
            go.Bar(
                x=[row["label"]],
                y=[value],
                name=row["label"],
                marker_color=POLICY_COLORS[row["policy_id"]],
                hovertemplate=f"%{{x}}<br>{title}: %{{y:.3f}} {unit}<extra></extra>",
            )
        )
    fig.update_layout(
        height=320,
        margin=dict(l=48, r=24, t=32, b=48),
        showlegend=False,
        yaxis_title=f"{title} ({unit})",
        xaxis_title="Policy",
    )
    return fig
