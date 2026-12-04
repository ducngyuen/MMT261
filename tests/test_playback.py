import pandas as pd

from dashboard.compare import comparison_rows, comparison_table, metric_bar_figure
from dashboard.playback import make_batches, packets_at, region_totals, timeline_events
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
