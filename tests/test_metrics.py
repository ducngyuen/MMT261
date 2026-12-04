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


def pytest_approx(value):
    from pytest import approx

    return approx(value)
