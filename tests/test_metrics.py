from src.metrics import packet_metric_rows, run_metrics, summarize_runs
from src.models import DataPacket
from src.sim_engine import SimulationResult
from tests.helpers import make_config, make_trace


def test_latency_definitions_ignore_incomplete_packets():
    config = make_config(duration=10)
    done = DataPacket("edge-1-1", "edge-1", 1, 1, 1000, False, 2, 2.1, 2.1, 3, 4)
    pending = DataPacket("edge-1-2", "edge-1", 2, 1.5, 1000, True, 5, 5.2, 5.2, None, None)
    result = SimulationResult(
        scenario_id="TEST",
        policy_name="burst",
        policy_id="P1",
        seed=1,
        duration_sec=10,
        packets=[done, pending],
        events=[],
        central_snapshots=[{"time": 0, "queue_bytes": 0}, {"time": 10, "queue_bytes": 1000}],
        edge_snapshots=[],
        quota_history=[],
        final_state={},
        trace=make_trace("TEST", 1, []),
        config=config,
    )
    rows = {row["packet_id"]: row for row in packet_metric_rows(result)}
    assert rows["edge-1-1"]["edge_wait_sec"] == 1
    assert rows["edge-1-1"]["central_queue_wait_sec"] == pytest_approx(0.9)
    assert rows["edge-1-1"]["e2e_latency_sec"] == 3
    assert rows["edge-1-2"]["e2e_latency_sec"] is None
    metrics = run_metrics(result)
    assert metrics["new_latency_mean_sec"] == 3
    assert metrics["max_central_queue_bytes"] == 1000


def test_summary_ignores_missing_numbers():
    rows = [
        {
            "scenario_id": "S1",
            "policy_id": "P2",
            "seed": 1,
            "global_backlog_clearance_sec": None,
            "max_central_queue_bytes": 10,
        },
        {
            "scenario_id": "S1",
            "policy_id": "P2",
            "seed": 2,
            "global_backlog_clearance_sec": float("nan"),
            "max_central_queue_bytes": 30,
        },
    ]
    summary = {row["metric"]: row for row in summarize_runs(rows)}
    assert summary["global_backlog_clearance_sec"]["n"] == 0
    assert summary["global_backlog_clearance_sec"]["mean"] is None
    assert summary["max_central_queue_bytes"]["n"] == 2
    assert summary["max_central_queue_bytes"]["mean"] == 20


def test_summary_keeps_columns_when_first_row_is_nan_and_uses_student_t():
    rows = [
        {
            "scenario_id": "S1",
            "policy_id": "P2",
            "seed": 1,
            "global_backlog_clearance_sec": float("nan"),
        },
        {
            "scenario_id": "S1",
            "policy_id": "P1",
            "seed": 1,
            "global_backlog_clearance_sec": 10.0,
        },
        {
            "scenario_id": "S1",
            "policy_id": "P1",
            "seed": 2,
            "global_backlog_clearance_sec": 20.0,
        },
    ]
    by_policy = {(row["policy_id"], row["metric"]): row for row in summarize_runs(rows)}
    assert ("P1", "global_backlog_clearance_sec") in by_policy
    p1 = by_policy[("P1", "global_backlog_clearance_sec")]
    assert p1["n"] == 2
    assert p1["mean"] == pytest_approx(15.0)
    # For n=2 (df=1), t_0.975,1 = 12.7062; std/sqrt(2) = 5.0 -> half-width ~63.531
    assert p1["ci95_high"] - p1["mean"] > 60.0


def pytest_approx(value):
    from pytest import approx

    return approx(value)


def test_time_above_target_uses_exact_events_between_snapshots():
    config = make_config(duration=5.0)
    target = config.central.target_queue_bytes
    spike = int(target) + 500
    result = SimulationResult(
        scenario_id="TEST",
        policy_name="burst",
        policy_id="P1",
        seed=1,
        duration_sec=5.0,
        packets=[],
        events=[
            {"time": 1.2, "event_type": "RECEIVED", "size_bytes": spike},
            {"time": 1.7, "event_type": "PROCESS_START", "size_bytes": spike},
            {"time": 3.0, "event_type": "RECEIVED", "size_bytes": int(target)},
            {"time": 4.0, "event_type": "PROCESS_START", "size_bytes": int(target)},
        ],
        central_snapshots=[{"time": float(t), "queue_bytes": 0} for t in range(6)],
        edge_snapshots=[],
        quota_history=[],
        final_state={},
        trace=make_trace("TEST", 1, []),
        config=config,
    )
    metrics = run_metrics(result)
    # 1.2 -> 1.7 is strictly above target (0.5 s); 3.0 -> 4.0 is equal to target (0.0 s).
    assert metrics["time_above_target_sec"] == pytest_approx(0.5)
