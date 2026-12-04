import simpy

from src.invariants import check_invariants
from src.metrics import conservation_bytes, packet_metric_rows, run_metrics
from src.sim_engine import run_simulation
from tests.helpers import make_config, make_trace, server, spec


def _run(config, policy, specs, seed=1):
    trace = make_trace(config.scenario_id, seed, specs)
    return run_simulation(config, policy, seed, trace=trace)


def test_one_edge_delivers_and_processes_without_outage():
    config = make_config(duration=3, central_rate=100000)
    result = _run(config, "burst", [spec("edge-1", 1, 0.2, 1000), spec("edge-1", 2, 0.4, 1000)])
    assert result.final_state["packets_processed"] == 2
    assert check_invariants(result) == []
    packet = result.packets[0]
    assert packet.created_at <= packet.transmission_started_at <= packet.sent_at
    assert packet.received_at <= packet.processing_started_at <= packet.processed_at


def test_burst_sends_backlog_before_new_when_both_are_waiting():
    config = make_config(
        edges=(server(outages=((0, 5),), link=100000),),
        duration=8,
        central_rate=100000,
    )
    result = _run(
        config,
        "burst",
        [spec("edge-1", 1, 1.0, 1000), spec("edge-1", 2, 5.0, 1000)],
    )
    by_id = {packet.packet_id: packet for packet in result.packets}
    assert by_id["edge-1-1"].is_backlog
    assert not by_id["edge-1-2"].is_backlog
    assert by_id["edge-1-1"].transmission_started_at < by_id["edge-1-2"].transmission_started_at


def test_fresh_sends_new_before_backlog_when_both_are_waiting():
    config = make_config(
        edges=(server(outages=((0, 5),), link=100000),),
        duration=8,
        central_rate=100000,
    )
    result = _run(
        config,
        "fresh",
        [spec("edge-1", 1, 1.0, 1000), spec("edge-1", 2, 5.0, 1000)],
    )
    by_id = {packet.packet_id: packet for packet in result.packets}
    assert by_id["edge-1-2"].transmission_started_at < by_id["edge-1-1"].transmission_started_at


def test_fixed_rate_paces_backlog_and_interleaves_new_data():
    config = make_config(
        edges=(server(outages=((0, 1),), link=10_000),),
        duration=6,
        fixed_rate=1_000,
        central_rate=100_000,
    )
    result = _run(
        config,
        "fixed-rate",
        [
            spec("edge-1", 1, 0.2, 1000),
            spec("edge-1", 2, 0.4, 1000),
            spec("edge-1", 3, 1.2, 1000),
        ],
    )
    by_id = {packet.packet_id: packet for packet in result.packets}
    assert by_id["edge-1-3"].transmission_started_at < by_id["edge-1-2"].transmission_started_at
    assert by_id["edge-1-2"].transmission_started_at >= 2 - 1e-9
    assert check_invariants(result) == []


def test_oversized_quota_does_not_send_backlog_but_sends_new_data():
    config = make_config(
        edges=(server(outages=((0, 2),), link=100000),),
        duration=6,
        max_budget=100,
        central_rate=100000,
        target=0,
        fraction=0,
    )
    result = _run(
        config,
        "proportional",
        [spec("edge-1", 1, 0.5, 2000), spec("edge-1", 2, 3.0, 2000)],
    )
    by_id = {packet.packet_id: packet for packet in result.packets}
    assert by_id["edge-1-1"].sent_at is None
    assert by_id["edge-1-2"].sent_at is not None
    assert result.final_state["edges"]["edge-1"]["backlog_bytes"] == 2000


def test_four_edges_share_one_central_queue():
    edges = tuple(server(f"edge-{i}", outages=((1, 2),)) for i in range(1, 5))
    config = make_config(edges=edges, duration=6, central_rate=50000)
    specs = [spec(f"edge-{i}", 1, 1.2, 1000) for i in range(1, 5)]
    specs += [spec(f"edge-{i}", 2, 2.2, 1000) for i in range(1, 5)]
    result = _run(config, "burst", specs)
    assert {packet.server_id for packet in result.packets} == {f"edge-{i}" for i in range(1, 5)}
    assert result.final_state["packets_received"] == 8
    assert check_invariants(result) == []


def test_same_trace_is_reused_for_two_policies():
    config = make_config(duration=4)
    specs = [spec("edge-1", 1, 0.2, 1500), spec("edge-1", 2, 0.8, 1500)]
    trace = make_trace(config.scenario_id, 3, specs)
    burst = run_simulation(config, "burst", 3, trace=trace)
    fresh = run_simulation(config, "fresh", 3, trace=trace)
    assert [(p.packet_id, p.created_at, p.size_bytes) for p in burst.packets] == [
        (p.packet_id, p.created_at, p.size_bytes) for p in fresh.packets
    ]


def test_repeated_run_is_reproducible():
    config = make_config(duration=4)
    specs = [spec("edge-1", 1, 0.3, 800), spec("edge-1", 2, 1.1, 900)]
    first = _run(config, "burst", specs, seed=9)
    second = _run(config, "burst", specs, seed=9)
    assert [p.processed_at for p in first.packets] == [p.processed_at for p in second.packets]


def test_unfinished_packets_stay_out_of_completed_latency():
    config = make_config(duration=0.5, central_rate=100)
    result = _run(config, "burst", [spec("edge-1", 1, 0.05, 1000)])
    rows = packet_metric_rows(result)
    assert rows[0]["completed"] is False
    assert rows[0]["e2e_latency_sec"] is None
    metrics = run_metrics(result)
    assert metrics["new_latency_mean_sec"] is None
    totals = conservation_bytes(result)
    assert totals["generated"] == totals["sent"] + totals["queued_at_edge"] + totals["in_flight_at_edge"]
    assert check_invariants(result) == []


def test_slow_central_keeps_a_waiting_queue():
    config = make_config(edges=(server(link=100000),), duration=2, central_rate=100)
    specs = [spec("edge-1", index, 0.05 * index, 1000) for index in range(1, 6)]
    result = _run(config, "burst", specs)
    assert result.final_state["packets_received"] > result.final_state["packets_processed"]
    assert result.final_state["central_queue_bytes"] > 0 or result.final_state["central_processing_bytes"] > 0
    assert check_invariants(result) == []
