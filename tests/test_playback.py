import pandas as pd

from dashboard.compare import comparison_rows, comparison_table, metric_bar_figure
from dashboard.playback import (
    Batch,
    PacketView,
    connection_status_line,
    make_batches,
    packets_at,
    playback_figure,
    region_totals,
    timeline_events,
)
from dashboard.prepare import apply_overrides
from src.metrics import packet_metric_rows
from src.sim_engine import run_simulation
from src.workload import WorkloadGenerator

PACKET_EVENTS = {"GENERATED", "TX_START", "RECEIVED", "PROCESS_START", "PROCESSED"}


def _smoke_frame(policy: str, trace=None):
    config = apply_overrides("smoke", 20, 80, 60, 3)
    result = run_simulation(config, policy, 42, trace)
    return result, pd.DataFrame(packet_metric_rows(result))


def test_timeline_matches_the_simulation_log():
    result, frame = _smoke_frame("burst")
    built = {
        (row["event_type"], row["packet_id"], round(row["time"], 9), row["size_bytes"])
        for row in timeline_events(frame)
    }
    logged = {
        (row["event_type"], row["packet_id"], round(row["time"], 9), row["size_bytes"])
        for row in result.events
        if row["event_type"] in PACKET_EVENTS
    }
    assert built == logged


def test_each_generated_packet_is_in_one_region_and_bytes_match_snapshots():
    result, frame = _smoke_frame("burst")
    for instant in (0.0, 2.0, 4.0, 7.0, 10.0):
        grouped = packets_at(frame, instant)
        views = [packet for items in grouped.values() for packet in items]
        assert len(views) == len({packet.packet_id for packet in views})
        generated = frame[frame["created_at"] <= instant + 1e-9]
        assert len(views) == len(generated)
        assert sum(packet.size_bytes for packet in views) == int(generated["size_bytes"].sum())
    for snap in result.central_snapshots:
        grouped = packets_at(frame, snap["time"])
        waiting = sum(packet.size_bytes for packet in grouped["central"])
        processing = sum(packet.size_bytes for packet in grouped["processing"])
        assert waiting == snap["queue_bytes"]
        assert processing == snap["processing_bytes"]


def test_batches_keep_packet_identity_and_respect_the_size_limit():
    _result, frame = _smoke_frame("fresh")
    grouped = packets_at(frame, frame["created_at"].max())
    batches = make_batches(grouped, max_packets=3, max_bytes=12_000, max_gap_sec=0.4)
    original = [packet.packet_id for items in grouped.values() for packet in items]
    grouped_ids = [packet_id for batch in batches for packet_id in batch.packet_ids]
    assert sorted(grouped_ids) == sorted(original)
    assert sum(batch.size_bytes for batch in batches) == sum(packet.size_bytes for items in grouped.values() for packet in items)
    assert all(batch.count <= 3 for batch in batches)
    for batch in batches:
        times = []
        for packet_id in batch.packet_ids:
            match = next(packet for items in grouped.values() for packet in items if packet.packet_id == packet_id)
            times.append(match.entered_at)
        assert times == sorted(times)
    totals = region_totals(grouped)
    assert sum(count for count, _bytes in totals.values()) == len(original)


def test_policies_share_the_workload_and_can_differ_in_service_time():
    config = apply_overrides("smoke", 20, 80, 60, 3)
    trace = WorkloadGenerator(config).generate(42)
    burst, burst_frame = _smoke_frame("burst", trace)
    fresh, fresh_frame = _smoke_frame("fresh", trace)
    assert burst.trace.packet_count == fresh.trace.packet_count
    burst_ids = set(zip(burst_frame["packet_id"], burst_frame["size_bytes"], burst_frame["created_at"]))
    fresh_ids = set(zip(fresh_frame["packet_id"], fresh_frame["size_bytes"], fresh_frame["created_at"]))
    assert burst_ids == fresh_ids


def test_comparison_table_uses_not_finished_for_missing_values():
    metrics = {
        "max_central_queue_bytes": 1_500_000,
        "new_latency_mean_sec": None,
        "new_latency_p95_sec": 1.25,
        "global_backlog_clearance_sec": None,
        "remaining_backlog_bytes": 2_000,
    }
    runs = {"burst": (metrics, None, None, None, None, None, ())}
    rows = comparison_rows(runs)
    assert rows[0]["status"] == "Valid · not finished"
    assert rows[0]["max_queue_mb"] == 1.5
    assert rows[0]["clearance_s"] is None
    table = comparison_table(rows)
    assert table.loc[0, "Clearance (s)"] == "Not finished"
    assert table.loc[0, "Mean new latency (s)"] == "Not finished"
    figure = metric_bar_figure(rows, "clearance_s", ["burst"])
    assert len(figure.data) == 0
    figure = metric_bar_figure(rows, "max_queue_mb", ["burst"])
    assert len(figure.data) == 1
    assert figure.data[0].marker.color == "#d62728"


def test_playback_figure_keeps_distinct_y_labels_for_similar_batches():
    batches = [
        Batch("edge", "edge-1", True, ("e1-1", "e1-2"), 10_000, 1.01, 1.02),
        Batch("edge", "edge-1", True, ("e1-3", "e1-4"), 10_000, 1.01, 1.03),
    ]
    figure = playback_figure(batches, "P1", "#d62728")
    y_labels = [trace.y[0] for trace in figure.data]
    assert len(y_labels) == 2
    assert len(set(y_labels)) == 2


def test_playback_figure_truncates_processed_batches_and_scales_height():
    batches = [
        Batch("processed", "edge-1", False, (f"e1-{i}",), 5_000, float(i), float(i))
        for i in range(1, 21)
    ]
    limited = playback_figure(batches, "P1", "#d62728", max_processed_batches=12)
    full = playback_figure(batches, "P1", "#d62728", max_processed_batches=None)
    assert len(limited.data) == 12
    assert len(full.data) == 20
    assert full.layout.height > limited.layout.height


def test_make_batches_orders_chronologically_across_edges():
    grouped = {
        "edge": [],
        "transmitting": [],
        "central": [],
        "processing": [],
        "processed": [
            PacketView("e1-1", "edge-1", 4000, False, 1.0),
            PacketView("e2-1", "edge-2", 4000, False, 2.0),
            PacketView("e1-2", "edge-1", 4000, False, 5.0),
        ],
    }
    batches = make_batches(grouped, max_packets=5, max_bytes=25_000, max_gap_sec=1.0)
    assert [(batch.server_id, batch.entered_at) for batch in batches] == [
        ("edge-1", 1.0),
        ("edge-2", 2.0),
        ("edge-1", 5.0),
    ]


def test_connection_status_line_shows_outages_and_respects_half_open_window():
    config = apply_overrides("S2", 20, 80, 60, 2)
    down_line = connection_status_line(config.edges, 6.0, lang="vi")
    assert "e1: Mất kết nối [5–7s]" in down_line
    assert "e2: Đang kết nối" in down_line

    up_at_reconnect = connection_status_line(config.edges, 7.0, servers={"edge-1"}, lang="en")
    assert up_at_reconnect == "Link status: 🟢 e1: Connected"


def test_playback_figure_uses_uniform_yaxis_span_across_columns():
    batches = [
        Batch("edge", "edge-1", True, (f"e1-{i}",), 5_000, float(i), float(i))
        for i in range(1, 13)
    ] + [
        Batch("processing", "edge-1", True, ("e1-0",), 5_000, 0.5, 0.5)
    ]
    fig = playback_figure(batches, "P1", "#d62728")
    y1_range = fig.layout.yaxis.range
    y4_range = fig.layout.yaxis4.range
    assert (y1_range[1] - y1_range[0]) == 12.0
    assert (y4_range[1] - y4_range[0]) == 12.0


def test_playback_figure_keeps_constant_pixels_per_row_across_time():
    def _px_per_row(n: int) -> float:
        batches = [Batch("edge", "edge-1", True, (f"e1-{i}",), 5_000, float(i), float(i)) for i in range(n)]
        fig = playback_figure(batches, "P1", "#d62728")
        plot_px = fig.layout.height - fig.layout.margin.t - fig.layout.margin.b
        span = fig.layout.yaxis.range[1] - fig.layout.yaxis.range[0]
        return plot_px / span

    assert _px_per_row(5) == _px_per_row(12) == _px_per_row(40) == 18.0
