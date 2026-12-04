"""Present a finished packet trace as batches. This does not resimulate the run."""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

STAGES = (
    ("created_at", "GENERATED", "edge"),
    ("transmission_started_at", "TX_START", "transmitting"),
    ("received_at", "RECEIVED", "central"),
    ("processing_started_at", "PROCESS_START", "processing"),
    ("processed_at", "PROCESSED", "processed"),
)

REGIONS = (
    ("edge", "Edge queues"),
    ("transmitting", "Transmitting"),
    ("central", "Central queue"),
    ("processing", "Processing"),
    ("processed", "Processed"),
)

KIND_COLORS = {True: "#c2410c", False: "#1d4ed8"}
KIND_NAMES = {True: "Backlog", False: "New data"}


@dataclass(frozen=True)
class PacketView:
    packet_id: str
    server_id: str
    size_bytes: int
    is_backlog: bool
    entered_at: float


@dataclass(frozen=True)
class Batch:
    region: str
    server_id: str
    is_backlog: bool
    packet_ids: tuple[str, ...]
    size_bytes: int
    entered_at: float
    latest_at: float

    @property
    def count(self) -> int:
        return len(self.packet_ids)


def timeline_events(packets: pd.DataFrame) -> list[dict]:
    """Packet lifecycle events reconstructed from timestamps."""

    events = []
    if packets.empty:
        return events
    for row in packets.itertuples(index=False):
        for field, event_type, _region in STAGES:
            instant = getattr(row, field)
            if instant is None or (isinstance(instant, float) and instant != instant):
                continue
            events.append(
                {
                    "time": float(instant),
                    "event_type": event_type,
                    "packet_id": row.packet_id,
                    "server_id": row.server_id,
                    "size_bytes": int(row.size_bytes),
                    "is_backlog": bool(row.is_backlog),
                }
            )
    events.sort(key=lambda item: (item["time"], item["packet_id"], item["event_type"]))
    return events


def region_at(row, time: float) -> str | None:
    region = None
    for field, _event_type, name in STAGES:
        instant = row[field] if isinstance(row, dict) else getattr(row, field)
        if instant is None or (isinstance(instant, float) and instant != instant):
            continue
        if float(instant) <= time + 1e-9:
            region = name
    return region


def packets_at(packets: pd.DataFrame, time: float, servers: set[str] | None = None) -> dict[str, list[PacketView]]:
    grouped = {key: [] for key, _title in REGIONS}
    if packets.empty:
        return grouped
    for row in packets.itertuples(index=False):
        if servers is not None and row.server_id not in servers:
            continue
        mapping = {field: getattr(row, field) for field, _event, _name in STAGES}
        region = region_at(mapping, time)
        if region is None:
            continue
        field_name = next(field for field, _event, name in STAGES if name == region)
        entered = float(mapping[field_name])
        grouped[region].append(
            PacketView(
                packet_id=row.packet_id,
                server_id=row.server_id,
                size_bytes=int(row.size_bytes),
                is_backlog=bool(row.is_backlog),
                entered_at=entered,
            )
        )
    return grouped


def make_batches(
    grouped: dict[str, list[PacketView]],
    max_packets: int,
    max_bytes: int,
    max_gap_sec: float,
) -> list[Batch]:
    """Group packets for display. Byte totals and packet order inside a batch stay as simulated."""

    if max_packets < 1 or max_bytes < 1 or max_gap_sec < 0:
        raise ValueError("batch limits must be positive")
    batches: list[Batch] = []
    for region, _title in REGIONS:
        by_key: dict[tuple[str, bool], list[PacketView]] = {}
        for packet in sorted(grouped[region], key=lambda item: (item.entered_at, item.packet_id)):
            by_key.setdefault((packet.server_id, packet.is_backlog), []).append(packet)
        for (server_id, is_backlog), items in by_key.items():
            current: list[PacketView] = []
            current_bytes = 0

            def flush() -> None:
                nonlocal current, current_bytes
                if not current:
                    return
                batches.append(
                    Batch(
                        region=region,
                        server_id=server_id,
                        is_backlog=is_backlog,
                        packet_ids=tuple(item.packet_id for item in current),
                        size_bytes=current_bytes,
                        entered_at=current[0].entered_at,
                        latest_at=current[-1].entered_at,
                    )
                )
                current = []
                current_bytes = 0

            for packet in items:
                gap = packet.entered_at - current[-1].entered_at if current else 0.0
                overflows = current and (len(current) >= max_packets or current_bytes + packet.size_bytes > max_bytes)
                if current and (gap > max_gap_sec + 1e-9 or overflows):
                    flush()
                current.append(packet)
                current_bytes += packet.size_bytes
            flush()
    return batches


def region_totals(grouped: dict[str, list[PacketView]]) -> dict[str, tuple[int, int]]:
    return {
        region: (len(items), sum(item.size_bytes for item in items))
        for region, items in grouped.items()
    }


def event_times(packets: pd.DataFrame) -> list[float]:
    times = {0.0}
    for event in timeline_events(packets):
        times.add(event["time"])
    return sorted(times)


def playback_figure(batches: list[Batch], policy_id: str, policy_color: str) -> go.Figure:
    titles = [title for _key, title in REGIONS]
    fig = make_subplots(rows=1, cols=5, subplot_titles=titles, shared_yaxes=False)
    shown = {True: False, False: False}
    for column, (region, _title) in enumerate(REGIONS, start=1):
        region_batches = [batch for batch in batches if batch.region == region]
        if not region_batches:
            fig.add_annotation(
                text="empty",
                xref=f"x{column}" if column > 1 else "x",
                yref=f"y{column}" if column > 1 else "y",
                x=0,
                y=0,
                showarrow=False,
            )
            continue
        for batch in region_batches:
            legend = not shown[batch.is_backlog]
            shown[batch.is_backlog] = True
            fig.add_trace(
                go.Bar(
                    x=[batch.size_bytes / 1000.0],
                    y=[f"{batch.server_id} · {batch.entered_at:.1f}s · {batch.count} pkt"],
                    orientation="h",
                    name=KIND_NAMES[batch.is_backlog],
                    legendgroup=KIND_NAMES[batch.is_backlog],
                    showlegend=legend,
                    marker=dict(
                        color=KIND_COLORS[batch.is_backlog],
                        line=dict(color=policy_color, width=2),
                    ),
                    customdata=[[batch.count, batch.size_bytes, policy_id, "backlog" if batch.is_backlog else "new"]],
                    hovertemplate=(
                        "%{y}<br>%{x:.2f} kB<br>%{customdata[0]} packets"
                        "<br>%{customdata[3]} · %{customdata[2]}<extra></extra>"
                    ),
                ),
                row=1,
                col=column,
            )
    fig.update_layout(
        height=420,
        barmode="group",
        margin=dict(l=24, r=24, t=48, b=24),
        legend=dict(orientation="h", yanchor="bottom", y=1.12, x=0),
    )
    fig.update_xaxes(title_text="kB")
    return fig
