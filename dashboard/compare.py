"""Policy comparison rows and a bar chart. Numbers come from run_metrics."""

from __future__ import annotations

import math

import pandas as pd
import plotly.graph_objects as go

from dashboard.i18n import POLICY_IDS, metric_title, policy_label, tr
from src.plotting import POLICY_COLORS

METRICS = (
    ("max_queue_mb", "Max central queue", "MB", "max_central_queue_observed_bytes", 1_000_000.0),
    ("mean_latency_s", "Mean new-data latency", "s", "new_latency_mean_sec", 1.0),
    ("p95_latency_s", "P95 new-data latency", "s", "new_latency_p95_sec", 1.0),
    ("clearance_s", "Backlog clearance", "s", "global_backlog_clearance_sec", 1.0),
    ("backlog_left_mb", "Backlog still at edges", "MB", "remaining_backlog_bytes", 1_000_000.0),
)


def _finite(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _status(metrics: dict, valid: bool, lang: str = "en") -> str:
    if not valid:
        return tr(lang, "status_invalid")
    if _finite(metrics.get("global_backlog_clearance_sec")):
        return tr(lang, "status_cleared")
    return tr(lang, "status_not_finished")


def comparison_rows(runs: dict[str, tuple], lang: str = "en") -> list[dict]:
    """One row per policy. ``runs`` values are the cached simulation tuples."""

    rows = []
    for name, payload in runs.items():
        metrics = payload[0]
        errors = payload[6]
        row = {
            "policy": name,
            "policy_id": POLICY_IDS[name],
            "label": policy_label(name, lang),
            "status": _status(metrics, not errors, lang=lang),
            "valid": not errors,
        }
        for key, _title, _unit, source, scale in METRICS:
            raw = metrics.get(source)
            if raw is None and source == "max_central_queue_observed_bytes":
                raw = metrics.get("max_central_queue_bytes")
            row[key] = (raw / scale) if _finite(raw) else None
        rows.append(row)
    return rows


def comparison_table(rows: list[dict], lang: str = "en") -> pd.DataFrame:
    frame = pd.DataFrame(rows)
    fmt = lambda val: _format_number(val, lang=lang)  # noqa: E731
    display = pd.DataFrame(
        {
            tr(lang, "comp_col_policy"): frame["label"],
            tr(lang, "comp_col_max_q"): frame["max_queue_mb"].map(fmt),
            tr(lang, "comp_col_mean_lat"): frame["mean_latency_s"].map(fmt),
            tr(lang, "comp_col_p95_lat"): frame["p95_latency_s"].map(fmt),
            tr(lang, "comp_col_clearance"): frame["clearance_s"].map(fmt),
            tr(lang, "comp_col_left"): frame["backlog_left_mb"].map(fmt),
            tr(lang, "comp_col_status"): frame["status"],
        }
    )
    return display


def _format_number(value, lang: str = "en") -> str:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return tr(lang, "not_finished")
    return f"{value:.3f}"


def metric_bar_figure(
    rows: list[dict],
    metric_key: str,
    policies: list[str],
    lang: str = "en",
) -> go.Figure:
    spec = next(item for item in METRICS if item[0] == metric_key)
    unit = spec[2]
    title = metric_title(metric_key, lang)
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
        xaxis_title=tr(lang, "axis_policy"),
    )
    return fig
