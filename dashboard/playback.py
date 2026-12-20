"""Present a finished packet trace as batches. This does not resimulate the run."""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from dashboard.i18n import region_title, tr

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

KIND_COLORS = {True: "#fb923c", False: "#38bdf8"}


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
    grouped: dict[str, list[PacketView]] = {key: [] for key, _title in REGIONS}
    if packets.empty:
        return grouped
    cutoff = time + 1e-9
    for row in packets.itertuples(index=False):
        if servers is not None and row.server_id not in servers:
            continue
        # Walk stages newest-to-oldest to avoid allocating a per-packet dict.
        region = None
        entered = 0.0
        for field_name, region_name in (
            ("processed_at", "processed"),
            ("processing_started_at", "processing"),
            ("received_at", "central"),
            ("transmission_started_at", "transmitting"),
            ("created_at", "edge"),
        ):
            instant = getattr(row, field_name)
            if instant is not None and instant == instant and float(instant) <= cutoff:
                region = region_name
                entered = float(instant)
                break
        if region is None:
            continue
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
        region_batches: list[Batch] = []
        for (server_id, is_backlog), items in by_key.items():
            current: list[PacketView] = []
            current_bytes = 0

            def flush() -> None:
                nonlocal current, current_bytes
                if not current:
                    return
                region_batches.append(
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
        region_batches.sort(key=lambda item: (item.entered_at, item.latest_at, item.server_id, item.is_backlog))
        batches.extend(region_batches)
    return batches


def region_totals(grouped: dict[str, list[PacketView]]) -> dict[str, tuple[int, int]]:
    return {
        region: (len(items), sum(item.size_bytes for item in items))
        for region, items in grouped.items()
    }


def connection_status_line(
    edges,
    time: float,
    servers: set[str] | None = None,
    lang: str = "en",
) -> str:
    """Summarize each edge server's connection state at the current playback instant."""

    parts: list[str] = []
    for edge in edges:
        if servers is not None and edge.server_id not in servers:
            continue
        short_server = edge.server_id.replace("edge-", "e")
        active = next((window for window in edge.outages if window.contains(time)), None)
        if active is not None:
            status = tr(lang, "pb_conn_down", start=active.disconnect_at, end=active.reconnect_at)
            parts.append(f"🔴 {short_server}: {status}")
        else:
            parts.append(f"🟢 {short_server}: {tr(lang, 'pb_conn_up')}")
    if not parts:
        return ""
    return f"{tr(lang, 'pb_conn_label')}: " + " · ".join(parts)


def event_times(packets: pd.DataFrame) -> list[float]:
    times = {0.0}
    for event in timeline_events(packets):
        times.add(event["time"])
    return sorted(times)


def playback_figure(
    batches: list[Batch],
    policy_id: str,
    policy_color: str,
    max_processed_batches: int | None = None,
    lang: str = "en",
) -> go.Figure:
    titles = [region_title(key, lang) for key, _title in REGIONS]
    fig = make_subplots(
        rows=1,
        cols=5,
        subplot_titles=titles,
        shared_yaxes=False,
        horizontal_spacing=0.09,
    )
    shown = {True: False, False: False}
    kind_names = {
        True: tr(lang, "kind_backlog_legend"),
        False: tr(lang, "kind_new_legend"),
    }
    kind_short = {
        True: tr(lang, "kind_backlog_short"),
        False: tr(lang, "kind_new_short"),
    }
    entered_word = tr(lang, "pb_entered")
    latest_word = tr(lang, "pb_latest")
    packets_word = tr(lang, "pb_packets_word")
    empty_word = tr(lang, "pb_empty")
    max_rows = 1
    col_counts: dict[int, int] = {}
    for column, (region, _title) in enumerate(REGIONS, start=1):
        region_batches = [batch for batch in batches if batch.region == region]
        offset = 0
        if (
            region == "processed"
            and max_processed_batches is not None
            and len(region_batches) > max_processed_batches
        ):
            offset = len(region_batches) - max_processed_batches
            region_batches = region_batches[-max_processed_batches:]
        if not region_batches:
            fig.add_annotation(
                text=empty_word,
                xref=f"x{column}" if column > 1 else "x",
                yref=f"y{column}" if column > 1 else "y",
                x=0,
                y=0,
                showarrow=False,
            )
            continue
        col_counts[column] = len(region_batches)
        max_rows = max(max_rows, len(region_batches))
        for batch_index, batch in enumerate(region_batches, start=offset + 1):
            legend = not shown[batch.is_backlog]
            shown[batch.is_backlog] = True
            short_server = batch.server_id.replace("edge-", "e")
            legend_name = kind_names[batch.is_backlog]
            fig.add_trace(
                go.Bar(
                    x=[batch.size_bytes / 1000.0],
                    y=[f"#{batch_index} {short_server} {batch.entered_at:.1f}s"],
                    orientation="h",
                    name=legend_name,
                    legendgroup=legend_name,
                    showlegend=legend,
                    marker=dict(
                        color=KIND_COLORS[batch.is_backlog],
                        line=dict(color=policy_color, width=2),
                    ),
                    customdata=[
                        [
                            batch.server_id,
                            batch.entered_at,
                            batch.latest_at,
                            batch.count,
                            batch.size_bytes,
                            policy_id,
                            kind_short[batch.is_backlog],
                        ]
                    ],
                    hovertemplate=(
                        f"%{{customdata[0]}} · {entered_word} %{{customdata[1]:.2f}}s ({latest_word} %{{customdata[2]:.2f}}s)"
                        f"<br>%{{x:.2f}} kB (%{{customdata[4]}} B) · %{{customdata[3]}} {packets_word}"
                        "<br>%{customdata[6]} · %{customdata[5]}<extra></extra>"
                    ),
                ),
                row=1,
                col=column,
            )
    margin_top = 56
    margin_bottom = 36
    row_height_px = 18
    axis_span = max(max_rows, 12)
    height = margin_top + margin_bottom + axis_span * row_height_px
    fig.update_layout(
        height=height,
        barmode="group",
        margin=dict(l=24, r=24, t=margin_top, b=margin_bottom),
        legend=dict(orientation="h", yanchor="bottom", y=1.08, x=0),
    )
    fig.update_xaxes(title_text="kB")
    fig.update_yaxes(automargin=True, tickfont=dict(size=10))
    # Keep every bar the same pixel thickness across all 5 columns and all timestamps.
    for column, count in col_counts.items():
        fig.update_yaxes(range=[count - axis_span - 0.5, count - 0.5], row=1, col=column)
    return fig
