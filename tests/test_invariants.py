import pytest

from src.config_loader import load_scenario
from src.invariants import check_invariants
from src.metrics import run_metrics
from src.sim_engine import run_simulation
from src.workload import WorkloadGenerator
from tests.helpers import make_config, make_trace, server, spec


POLICIES = ["burst", "fixed-rate", "proportional", "equal", "fresh"]


@pytest.mark.parametrize("policy", POLICIES)
def test_smoke_invariants_for_every_policy(policy):
    config = load_scenario("smoke")
    result = run_simulation(config, policy, 42)
    assert result.trace.packet_count > 0
    assert check_invariants(result) == []
    metrics = run_metrics(result)
    assert metrics["packets_generated"] == result.trace.packet_count
    assert metrics["bytes_received"] == metrics["bytes_processed"] + result.final_state["central_queue_bytes"] + result.final_state["central_processing_bytes"]


def test_no_outage_means_no_backlog_and_conserves_bytes():
    config = make_config(duration=3, central_rate=500000)
    result = run_simulation(config, "burst", 1, trace=WorkloadGenerator(config).generate(1))
    assert result.trace.packet_count > 0
    assert all(not packet.is_backlog for packet in result.packets)
    assert check_invariants(result) == []


def test_fast_central_drains_a_light_load():
    config = make_config(duration=3, central_rate=5_000_000)
    specs = [spec("edge-1", i, 0.2 * i, 1000) for i in range(1, 5)]
    result = run_simulation(config, "fresh", 1, trace=make_trace("TEST", 1, specs))
    assert result.final_state["packets_processed"] == 4
    assert result.final_state["central_queue_bytes"] == 0
    assert check_invariants(result) == []


def test_generation_near_link_rate_stays_consistent():
    config = make_config(
        edges=(server(generation=90_000, link=100_000),),
        duration=3,
        central_rate=5_000_000,
    )
    result = run_simulation(config, "burst", 5)
    assert len(result.packets) > 1
    assert check_invariants(result) == []


def test_backlog_that_cannot_finish_inside_the_horizon():
    config = make_config(
        edges=(server(outages=((0, 1),), link=1000),),
        duration=1.2,
        central_rate=1000,
    )
    specs = [spec("edge-1", i, 0.1 * i, 5000) for i in range(1, 4)]
    result = run_simulation(config, "burst", 1, trace=make_trace("TEST", 1, specs))
    assert any(packet.processed_at is None for packet in result.packets)
    assert check_invariants(result) == []
    metrics = run_metrics(result)
    assert metrics["global_backlog_clearance_sec"] is None


def test_disconnect_does_not_start_a_new_transmission():
    config = make_config(edges=(server(outages=((0.0, 3.0),), link=100000),), duration=4)
    result = run_simulation(
        config,
        "burst",
        1,
        trace=make_trace("TEST", 1, [spec("edge-1", 1, 0.5, 1000), spec("edge-1", 2, 1.5, 1000)]),
    )
    starts = [packet.transmission_started_at for packet in result.packets]
    assert all(start is None or start >= 3 - 1e-9 for start in starts)
    assert check_invariants(result) == []
