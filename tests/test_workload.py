from collections import Counter

from dashboard.prepare import apply_overrides
from src.config_loader import load_scenario
from src.sim_engine import run_simulation
from src.workload import WorkloadGenerator


def test_same_seed_replays_the_same_trace():
    config = load_scenario("smoke")
    first = WorkloadGenerator(config).generate(42)
    second = WorkloadGenerator(config).generate(42)
    assert first.all_specs() == second.all_specs()
    assert first.packet_count > 0


def test_different_seeds_can_change_the_trace():
    config = load_scenario("S1")
    first = WorkloadGenerator(config).generate(1001).all_specs()
    second = WorkloadGenerator(config).generate(1002).all_specs()
    assert first != second


def test_trace_is_independent_of_policy_choice():
    config = load_scenario("smoke")
    trace = WorkloadGenerator(config).generate(7)
    assert set(trace.specs_by_server) == {"edge-1", "edge-2"}
    for specs in trace.specs_by_server.values():
        assert specs == tuple(sorted(specs, key=lambda item: item.created_at))


def test_preset_backlog_is_extra_bytes_at_the_disconnect_instant():
    plain = apply_overrides("smoke", 20, 80, 60, 3)
    preset = apply_overrides(
        "smoke",
        20,
        80,
        60,
        3,
        edge_count=2,
        disconnects=[2, 2],
        reconnects=[5, 5],
        preset_backlog_kb=[12, 0],
    )
    plain_specs = WorkloadGenerator(plain).generate(42).specs_for("edge-1")
    preset_specs = WorkloadGenerator(preset).generate(42).specs_for("edge-1")
    assert [item.sequence_number for item in preset_specs] == list(range(1, len(preset_specs) + 1))
    assert preset_specs == tuple(sorted(preset_specs, key=lambda item: item.created_at))
    assert sum(item.size_bytes for item in preset_specs) - sum(item.size_bytes for item in plain_specs) == 12_000
    extra_times = Counter(item.created_at for item in preset_specs) - Counter(item.created_at for item in plain_specs)
    assert extra_times == Counter({2.0: 3})
    result = run_simulation(preset, "burst", 42)
    created = [packet for packet in result.packets if packet.server_id == "edge-1" and packet.created_at == 2.0]
    assert sum(packet.size_bytes for packet in created) >= 12_000
    assert all(packet.is_backlog for packet in created if packet.size_bytes == 4_000 and packet.created_at == 2.0)


def test_preset_backlog_merges_small_remainder_above_min_bytes():
    preset = apply_overrides(
        "smoke",
        20,
        80,
        60,
        3,
        edge_count=2,
        disconnects=[2, 2],
        reconnects=[5, 5],
        preset_backlog_kb=[12.5, 0],
    )
    specs = [s for s in WorkloadGenerator(preset).generate(42).specs_for("edge-1") if s.created_at == 2.0]
    sizes = [s.size_bytes for s in specs]
    assert sum(sizes) == 12_500
    assert all(preset.packet_size.min_bytes <= size <= preset.packet_size.max_bytes for size in sizes)


def test_preset_backlog_below_min_bytes_is_rejected():
    import pytest
    from src.models import ConfigError

    for kb in (0.5, 1.5):
        with pytest.raises(ConfigError):
            apply_overrides(
                "smoke",
                20,
                80,
                60,
                3,
                edge_count=2,
                disconnects=[2, 2],
                reconnects=[5, 5],
                preset_backlog_kb=[kb, 0],
            )
