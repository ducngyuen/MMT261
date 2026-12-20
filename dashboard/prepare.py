"""Parameter overrides and Plotly figures for the Streamlit page.

The simulation itself stays in src.sim_engine. This module only reshapes a
scenario config and draws charts from a finished run.
"""

from __future__ import annotations

from dataclasses import replace

import pandas as pd
import plotly.graph_objects as go

from dashboard.i18n import (
    POLICY_IDS,
    policy_label,
    tr,
)
from src.config_loader import load_scenario
from src.models import ConnectionWindow, SimulationConfig
from src.plotting import POLICY_COLORS

POLICY_ORDER = ["burst", "fixed-rate", "proportional", "equal", "fresh"]
EDGE_PALETTE = (
    "#60a5fa",
    "#34d399",
    "#fbbf24",
    "#f87171",
    "#a78bfa",
    "#22d3ee",
    "#f472b6",
    "#818cf8",
)


def scenario_defaults(scenario: str) -> dict[str, float | int]:
    config = load_scenario(scenario)
    outages = config.edges[0].outages
    outage_sec = (outages[0].reconnect_at - outages[0].disconnect_at) if outages else 0.0
    return {
        "generation_kbps": config.edges[0].generation_rate_bytes_per_sec / 1000.0,
        "link_kbps": config.edges[0].link_rate_bytes_per_sec / 1000.0,
        "central_kbps": config.central.processing_rate_bytes_per_sec / 1000.0,
        "outage_sec": outage_sec,
        "seed": 42 if scenario == "smoke" else 1001,
        "target_bytes": config.central.target_queue_bytes,
        "duration_sec": config.simulation_duration_sec,
        "fixed_backlog_kbps": config.fixed_backlog_rate_bytes_per_sec / 1000.0,
        "target_queue_kb": config.central.target_queue_bytes / 1000.0,
        "high_queue_kb": config.central.high_queue_bytes / 1000.0,
        "quota_period_sec": config.quota.period_sec,
        "backlog_budget_fraction": config.quota.backlog_budget_fraction,
    }


def file_rates_kbps(scenario: str) -> list[float]:
    config = load_scenario(scenario)
    return [edge.generation_rate_bytes_per_sec / 1000.0 for edge in config.edges]


def scenario_edge_count(scenario: str) -> int:
    return len(load_scenario(scenario).edges)


def scenario_max_waves(scenario: str, edge_count: int | None = None) -> int:
    config = load_scenario(scenario)
    edges = config.edges if edge_count is None else _sized_edges(config, edge_count)
    return max((len(edge.outages) for edge in edges), default=0)


def edge_form_defaults(scenario: str, edge_count: int) -> list[dict[str, float | str]]:
    """Disconnect, reconnect, and preset backlog for the edges the form will show."""

    config = load_scenario(scenario)
    rows = []
    for edge in _sized_edges(config, edge_count):
        window = edge.outages[0] if edge.outages else None
        rows.append(
            {
                "server_id": edge.server_id,
                "disconnect_at": window.disconnect_at if window is not None else 0.0,
                "reconnect_at": window.reconnect_at if window is not None else 0.0,
                "preset_backlog_kb": edge.preset_backlog_bytes / 1000.0,
            }
        )
    return rows


def _sized_edges(config: SimulationConfig, edge_count: int) -> list:
    if edge_count < 1 or edge_count > 8:
        raise ValueError("edge count must be from 1 to 8")
    selected = list(config.edges[:edge_count])
    while len(selected) < edge_count:
        last = selected[-1]
        selected.append(replace(last, server_id=f"edge-{len(selected) + 1}"))
    return selected


def apply_overrides(
    scenario: str,
    generation_kbps: float,
    link_kbps: float,
    central_kbps: float,
    outage_sec: float,
    edge_count: int | None = None,
    disconnects: list[float] | None = None,
    reconnects: list[float] | None = None,
    preset_backlog_kb: list[float] | None = None,
    duration_sec: float | None = None,
    fixed_backlog_kbps: float | None = None,
    target_queue_kb: float | None = None,
    high_queue_kb: float | None = None,
    quota_period_sec: float | None = None,
    backlog_budget_fraction: float | None = None,
) -> SimulationConfig:
    """Scale generation from edge-1, and optionally override edge schedules and advanced settings.

    S3 stays skewed because the other edges keep their ratio to edge-1.
    With no per-edge times, disconnect times stay in the scenario file and
    reconnect is disconnect plus ``outage_sec``.
    A preset backlog is extra bytes inserted at that edge's disconnect instant.
    """

    config = load_scenario(scenario)
    base = config.edges[0].generation_rate_bytes_per_sec
    if base <= 0 or generation_kbps <= 0 or link_kbps <= 0 or central_kbps <= 0:
        raise ValueError("rates must be positive")
    selected = _sized_edges(config, len(config.edges) if edge_count is None else edge_count)
    count = len(selected)
    eff_duration = (
        config.simulation_duration_sec if duration_sec is None else float(duration_sec)
    )
    if disconnects is None and reconnects is None:
        if outage_sec <= 0:
            raise ValueError("outage duration must be positive")
        windows_per_edge = []
        for edge in selected:
            if not edge.outages:
                windows_per_edge.append(())
                continue
            first_end = edge.outages[0].disconnect_at + outage_sec
            first = ConnectionWindow(edge.outages[0].disconnect_at, first_end)
            later = tuple(
                w
                for w in edge.outages[1:]
                if w.disconnect_at >= first_end and w.disconnect_at < eff_duration
            )
            windows_per_edge.append((first, *later))
    elif (
        disconnects is None
        or reconnects is None
        or len(disconnects) != count
        or len(reconnects) != count
    ):
        raise ValueError("disconnect and reconnect times are required for every edge")
    else:
        windows_per_edge = []
        for edge, start, end in zip(selected, disconnects, reconnects):
            s_val, e_val = float(start), float(end)
            if not edge.outages and s_val == 0.0 and e_val == 0.0:
                windows_per_edge.append(())
                continue
            first = ConnectionWindow(s_val, e_val)
            if (
                edge.outages
                and abs(s_val - edge.outages[0].disconnect_at) < 1e-9
                and abs(e_val - edge.outages[0].reconnect_at) < 1e-9
            ):
                kept = tuple(w for w in edge.outages if w.disconnect_at < eff_duration)
                windows_per_edge.append(kept or (first,))
            else:
                later = tuple(
                    w
                    for w in edge.outages[1:]
                    if w.disconnect_at >= e_val and w.disconnect_at < eff_duration
                )
                windows_per_edge.append((first, *later))
    if preset_backlog_kb is None:
        presets = [0.0] * count
    elif len(preset_backlog_kb) != count or any(value < 0 for value in preset_backlog_kb):
        raise ValueError("preset backlog must be zero or positive for every edge")
    else:
        presets = list(preset_backlog_kb)
    scale = (generation_kbps * 1000.0) / base
    edges = []
    for edge, windows, preset_kb in zip(selected, windows_per_edge, presets):
        edges.append(
            replace(
                edge,
                generation_rate_bytes_per_sec=edge.generation_rate_bytes_per_sec * scale,
                link_rate_bytes_per_sec=link_kbps * 1000.0,
                outages=windows,
                preset_backlog_bytes=int(round(preset_kb * 1000.0)),
            )
        )
    central = replace(
        config.central,
        processing_rate_bytes_per_sec=central_kbps * 1000.0,
        target_queue_bytes=(
            config.central.target_queue_bytes
            if target_queue_kb is None
            else float(target_queue_kb) * 1000.0
        ),
        high_queue_bytes=(
            config.central.high_queue_bytes
            if high_queue_kb is None
            else float(high_queue_kb) * 1000.0
        ),
    )
    quota = replace(
        config.quota,
        period_sec=(
            config.quota.period_sec if quota_period_sec is None else float(quota_period_sec)
        ),
        backlog_budget_fraction=(
            config.quota.backlog_budget_fraction
            if backlog_budget_fraction is None
            else float(backlog_budget_fraction)
        ),
    )
    return replace(
        config,
        simulation_duration_sec=(
            config.simulation_duration_sec if duration_sec is None else float(duration_sec)
        ),
        fixed_backlog_rate_bytes_per_sec=(
            config.fixed_backlog_rate_bytes_per_sec
            if fixed_backlog_kbps is None
            else float(fixed_backlog_kbps) * 1000.0
        ),
        edges=tuple(edges),
        central=central,
        quota=quota,
    )


def outage_passes_horizon(config: SimulationConfig) -> bool:
    horizon = config.simulation_duration_sec
    return any(window.reconnect_at > horizon + 1e-9 for edge in config.edges for window in edge.outages)


def dropped_later_waves(
    scenario: str,
    edge_count: int,
    reconnects: list[float],
    duration_sec: float | None = None,
) -> list[str]:
    """Return server IDs whose Wave 2+ outage was omitted because Wave 1 overlapped it."""

    config = load_scenario(scenario)
    eff_duration = config.simulation_duration_sec if duration_sec is None else float(duration_sec)
    dropped: list[str] = []
    for edge, end in zip(_sized_edges(config, edge_count), reconnects):
        if len(edge.outages) <= 1:
            continue
        if any(w.disconnect_at < float(end) and w.disconnect_at < eff_duration for w in edge.outages[1:]):
            dropped.append(edge.server_id)
    return dropped


def _outage_bands(fig: go.Figure, config: SimulationConfig, lang: str = "en") -> None:
    seen: set[tuple[float, float]] = set()
    horizon = config.simulation_duration_sec
    first = True
    for edge in config.edges:
        for window in edge.outages:
            key = (window.disconnect_at, window.reconnect_at)
            if key in seen:
                continue
            seen.add(key)
            fig.add_vrect(
                x0=window.disconnect_at,
                x1=min(window.reconnect_at, horizon),
                fillcolor="rgba(148, 163, 184, 0.22)",
                line_width=0,
                annotation_text=tr(lang, "ann_outage") if first else "",
                annotation_position="top left",
            )
            first = False


def _base_layout(fig: go.Figure, x_title: str, y_title: str) -> go.Figure:
    fig.update_layout(
        height=420,
        margin=dict(l=48, r=24, t=32, b=48),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, x=0),
        xaxis_title=x_title,
        yaxis_title=y_title,
        hovermode="closest",
    )
    return fig


def central_queue_figure(
    series: list[tuple[str, pd.DataFrame]],
    config: SimulationConfig,
    show_high_queue: bool | None = None,
    lang: str = "en",
) -> go.Figure:
    fig = go.Figure()
    policy_names = [policy_name for policy_name, _snaps in series]
    q_word = tr(lang, "hover_queue")
    for policy_name, snaps in series:
        policy_id = POLICY_IDS[policy_name]
        fig.add_trace(
            go.Scatter(
                x=snaps["time"],
                y=snaps["queue_bytes"] / 1_000_000,
                mode="lines",
                name=policy_label(policy_name, lang),
                line=dict(color=POLICY_COLORS[policy_id], width=2),
                hovertemplate="t=%{x:.1f} s<br>" + q_word + "=%{y:.3f} MB<extra>" + f"{policy_id}</extra>",
            )
        )
    target_mb = config.central.target_queue_bytes / 1_000_000
    fig.add_hline(
        y=target_mb,
        line_dash="dash",
        line_color="#e2e8f0",
        annotation_text=tr(lang, "ann_target", val=target_mb),
        annotation_position="bottom right",
    )
    draw_high = (
        any(name in {"proportional", "equal"} for name in policy_names)
        if show_high_queue is None
        else show_high_queue
    )
    if draw_high:
        high_mb = config.central.high_queue_bytes / 1_000_000
        fig.add_hline(
            y=high_mb,
            line_dash="dot",
            line_color="#f87171",
            annotation_text=tr(lang, "ann_high", val=high_mb),
            annotation_position="top right",
        )
    _outage_bands(fig, config, lang=lang)
    return _base_layout(fig, tr(lang, "axis_time_s"), tr(lang, "axis_queue_mb"))


def backlog_figure(snapshots: pd.DataFrame, config: SimulationConfig, lang: str = "en") -> go.Figure:
    fig = go.Figure()
    b_word = tr(lang, "hover_backlog")
    if not snapshots.empty:
        for index, (server_id, group) in enumerate(snapshots.groupby("server_id")):
            fig.add_trace(
                go.Scatter(
                    x=group["time"],
                    y=group["backlog_bytes"] / 1_000_000,
                    mode="lines",
                    name=str(server_id),
                    line=dict(color=EDGE_PALETTE[index % len(EDGE_PALETTE)], width=2),
                    hovertemplate="t=%{x:.1f} s<br>" + b_word + "=%{y:.3f} MB<extra>" + str(server_id) + "</extra>",
                )
            )
    _outage_bands(fig, config, lang=lang)
    return _base_layout(fig, tr(lang, "axis_time_s"), tr(lang, "axis_backlog_mb"))


def latency_figure(packets: pd.DataFrame, lang: str = "en") -> go.Figure:
    fig = go.Figure()
    _done, waiting = unfinished_new_count(packets)
    fresh = packets[(~packets["is_backlog"]) & (packets["completed"])] if not packets.empty else packets
    created_word = tr(lang, "hover_created")
    latency_word = tr(lang, "hover_latency")
    unfinished_word = tr(lang, "hover_unfinished")
    if not fresh.empty:
        for index, (server_id, group) in enumerate(fresh.groupby("server_id")):
            fig.add_trace(
                go.Scatter(
                    x=group["created_at"],
                    y=group["e2e_latency_sec"],
                    mode="markers",
                    name=str(server_id),
                    marker=dict(
                        size=6,
                        opacity=0.78,
                        color=EDGE_PALETTE[index % len(EDGE_PALETTE)],
                    ),
                    customdata=list(zip(group["packet_id"], group["server_id"])),
                    hovertemplate=(
                        "%{customdata[0]} · %{customdata[1]}<br>"
                        f"{created_word} %{{x:.2f}} s<br>"
                        f"{latency_word} %{{y:.3f}} s<br>"
                        f"{unfinished_word}: {waiting}<extra></extra>"
                    ),
                )
            )
        mean_lat = float(fresh["e2e_latency_sec"].mean())
        p95_lat = float(fresh["e2e_latency_sec"].quantile(0.95))
        fig.add_hline(
            y=mean_lat,
            line_dash="dash",
            line_color="#e2e8f0",
            annotation_text=tr(lang, "ann_mean", val=mean_lat),
            annotation_position="bottom right",
        )
        fig.add_hline(
            y=p95_lat,
            line_dash="dot",
            line_color="#fbbf24",
            annotation_text=tr(lang, "ann_p95", val=p95_lat),
            annotation_position="top right",
        )
    return _base_layout(fig, tr(lang, "axis_created_s"), tr(lang, "axis_e2e_s"))


def quota_figure(history: pd.DataFrame, lang: str = "en") -> go.Figure:
    fig = go.Figure()
    grant_word = tr(lang, "hover_grant")
    if not history.empty:
        for index, (server_id, group) in enumerate(history.groupby("server_id")):
            fig.add_trace(
                go.Scatter(
                    x=group["time"],
                    y=group["quota_bytes"] / 1000.0,
                    mode="lines",
                    name=str(server_id),
                    line=dict(color=EDGE_PALETTE[index % len(EDGE_PALETTE)], width=2),
                    hovertemplate="t=%{x:.1f} s<br>" + grant_word + "=%{y:.1f} kB<extra>" + str(server_id) + "</extra>",
                )
            )
    return _base_layout(fig, tr(lang, "axis_time_s"), tr(lang, "axis_grant_kb"))


def unfinished_new_count(packets: pd.DataFrame) -> tuple[int, int]:
    if packets.empty:
        return 0, 0
    fresh = packets[~packets["is_backlog"]]
    done = int(fresh["completed"].sum()) if "completed" in fresh else 0
    return done, int(len(fresh) - done)
