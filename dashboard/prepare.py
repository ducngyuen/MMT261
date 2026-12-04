"""Parameter overrides and Plotly figures for the Streamlit page.

The simulation itself stays in src.sim_engine. This module only reshapes a
scenario config and draws charts from a finished run.
"""

from __future__ import annotations

from dataclasses import replace

import pandas as pd
import plotly.graph_objects as go

from src.config_loader import load_scenario
from src.models import ConnectionWindow, SimulationConfig
from src.plotting import POLICY_COLORS

POLICY_ORDER = ["burst", "fixed-rate", "proportional", "equal", "fresh"]
POLICY_IDS = {
    "burst": "P1",
    "fixed-rate": "P2",
    "proportional": "P3",
    "equal": "P4",
    "fresh": "P5",
}
POLICY_HELP = {
    "burst": "P1. Send backlog first, as fast as the link allows.",
    "fixed-rate": "P2. Pace backlog. New data can use the link during the wait.",
    "proportional": "P3. Central splits a backlog budget by how much each edge is holding.",
    "equal": "P4. Same budget as P3, split evenly across edges that still have backlog.",
    "fresh": "P5. Send new data first. Backlog waits until the new queue is empty.",
}
SCENARIO_HELP = {
    "smoke": "Two edges, 10 seconds. Use this to confirm the page works.",
    "S1": "All four edges disconnect and reconnect together.",
    "S2": "Same outage length, reconnects offset in time.",
    "S3": "Two edges generate much more during the outage.",
}


def scenario_defaults(scenario: str) -> dict[str, float | int]:
    config = load_scenario(scenario)
    window = config.edges[0].outages[0]
    return {
        "generation_kbps": config.edges[0].generation_rate_bytes_per_sec / 1000.0,
        "link_kbps": config.edges[0].link_rate_bytes_per_sec / 1000.0,
        "central_kbps": config.central.processing_rate_bytes_per_sec / 1000.0,
        "outage_sec": window.reconnect_at - window.disconnect_at,
        "seed": 42 if scenario == "smoke" else 1001,
        "target_bytes": config.central.target_queue_bytes,
        "duration_sec": config.simulation_duration_sec,
    }


def file_rates_kbps(scenario: str) -> list[float]:
    config = load_scenario(scenario)
    return [edge.generation_rate_bytes_per_sec / 1000.0 for edge in config.edges]


def scenario_edge_count(scenario: str) -> int:
    return len(load_scenario(scenario).edges)


def edge_form_defaults(scenario: str, edge_count: int) -> list[dict[str, float | str]]:
    """Disconnect, reconnect, and a zero preset for the edges the form will show."""

    config = load_scenario(scenario)
    rows = []
    for edge in _sized_edges(config, edge_count):
        window = edge.outages[0]
        rows.append(
            {
                "server_id": edge.server_id,
                "disconnect_at": window.disconnect_at,
                "reconnect_at": window.reconnect_at,
                "preset_backlog_kb": 0.0,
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
) -> SimulationConfig:
    """Scale generation from edge-1, and optionally set each edge's outage and preset backlog.

    S3 stays skewed because the other edges keep their ratio to edge-1.
    With no per-edge times, disconnect times stay in the scenario file and
    reconnect is disconnect plus ``outage_sec``.
    A preset backlog is extra bytes inserted at that edge's disconnect instant.
    """

    config = load_scenario(scenario)
    base = config.edges[0].generation_rate_bytes_per_sec
    if base <= 0 or generation_kbps <= 0 or link_kbps <= 0 or central_kbps <= 0 or outage_sec <= 0:
        raise ValueError("rates and outage duration must be positive")
    selected = _sized_edges(config, len(config.edges) if edge_count is None else edge_count)
    count = len(selected)
    if disconnects is None and reconnects is None:
        windows = [
            ConnectionWindow(edge.outages[0].disconnect_at, edge.outages[0].disconnect_at + outage_sec)
            for edge in selected
        ]
    elif (
        disconnects is None
        or reconnects is None
        or len(disconnects) != count
        or len(reconnects) != count
    ):
        raise ValueError("disconnect and reconnect times are required for every edge")
    else:
        windows = [ConnectionWindow(float(start), float(end)) for start, end in zip(disconnects, reconnects)]
    if preset_backlog_kb is None:
        presets = [0.0] * count
    elif len(preset_backlog_kb) != count or any(value < 0 for value in preset_backlog_kb):
        raise ValueError("preset backlog must be zero or positive for every edge")
    else:
        presets = list(preset_backlog_kb)
    scale = (generation_kbps * 1000.0) / base
    edges = []
    for edge, window, preset_kb in zip(selected, windows, presets):
        edges.append(
            replace(
                edge,
                generation_rate_bytes_per_sec=edge.generation_rate_bytes_per_sec * scale,
                link_rate_bytes_per_sec=link_kbps * 1000.0,
                outages=(window,),
                preset_backlog_bytes=int(round(preset_kb * 1000.0)),
            )
        )
    return replace(
        config,
        edges=tuple(edges),
        central=replace(config.central, processing_rate_bytes_per_sec=central_kbps * 1000.0),
    )


def outage_passes_horizon(config: SimulationConfig) -> bool:
    horizon = config.simulation_duration_sec
    return any(window.reconnect_at > horizon + 1e-9 for edge in config.edges for window in edge.outages)


def _outage_bands(fig: go.Figure, config: SimulationConfig) -> None:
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
                fillcolor="rgba(120, 113, 108, 0.18)",
                line_width=0,
                annotation_text="outage" if first else "",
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


def central_queue_figure(series: list[tuple[str, pd.DataFrame]], config: SimulationConfig) -> go.Figure:
    fig = go.Figure()
    for policy_name, snaps in series:
        policy_id = POLICY_IDS[policy_name]
        fig.add_trace(
            go.Scatter(
                x=snaps["time"],
                y=snaps["queue_bytes"] / 1_000_000,
                mode="lines",
                name=f"{policy_id} {policy_name}",
                line=dict(color=POLICY_COLORS[policy_id], width=2),
                hovertemplate="t=%{x:.1f} s<br>queue=%{y:.3f} MB<extra>" + f"{policy_id}</extra>",
            )
        )
    target_mb = config.central.target_queue_bytes / 1_000_000
    fig.add_hline(
        y=target_mb,
        line_dash="dash",
        line_color="#1c1917",
        annotation_text=f"target {target_mb:.3f} MB",
        annotation_position="bottom right",
    )
    _outage_bands(fig, config)
    return _base_layout(fig, "Time (s)", "Queue (MB)")


def backlog_figure(snapshots: pd.DataFrame, config: SimulationConfig) -> go.Figure:
    fig = go.Figure()
    if not snapshots.empty:
        for server_id, group in snapshots.groupby("server_id"):
            fig.add_trace(
                go.Scatter(
                    x=group["time"],
                    y=group["backlog_bytes"] / 1_000_000,
                    mode="lines",
                    name=str(server_id),
                    hovertemplate="t=%{x:.1f} s<br>backlog=%{y:.3f} MB<extra>" + str(server_id) + "</extra>",
                )
            )
    _outage_bands(fig, config)
    return _base_layout(fig, "Time (s)", "Backlog (MB)")


def latency_figure(packets: pd.DataFrame) -> go.Figure:
    fig = go.Figure()
    fresh = packets[(~packets["is_backlog"]) & (packets["completed"])] if not packets.empty else packets
    if not fresh.empty:
        fig.add_trace(
            go.Scatter(
                x=fresh["created_at"],
                y=fresh["e2e_latency_sec"],
                mode="markers",
                name="finished new packets",
                marker=dict(size=7, color="#2563eb"),
                customdata=list(zip(fresh["packet_id"], fresh["server_id"])),
                hovertemplate="%{customdata[0]} · %{customdata[1]}<br>created %{x:.2f} s<br>latency %{y:.3f} s<extra></extra>",
            )
        )
    return _base_layout(fig, "Created at (s)", "End-to-end latency (s)")


def quota_figure(history: pd.DataFrame) -> go.Figure:
    fig = go.Figure()
    if not history.empty:
        for server_id, group in history.groupby("server_id"):
            fig.add_trace(
                go.Scatter(
                    x=group["time"],
                    y=group["quota_bytes"] / 1000.0,
                    mode="lines",
                    name=str(server_id),
                    hovertemplate="t=%{x:.1f} s<br>grant=%{y:.1f} kB<extra>" + str(server_id) + "</extra>",
                )
            )
    return _base_layout(fig, "Time (s)", "Grant (kB)")


def unfinished_new_count(packets: pd.DataFrame) -> tuple[int, int]:
    if packets.empty:
        return 0, 0
    fresh = packets[~packets["is_backlog"]]
    done = int(fresh["completed"].sum()) if "completed" in fresh else 0
    return done, int(len(fresh) - done)
