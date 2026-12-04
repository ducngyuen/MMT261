import pandas as pd

from src.config_loader import available_scenarios, load_scenario
from src.models import ConfigError
from src.plotting import plot_central_queue, plot_latency_boxplot


def test_required_scenarios_load():
    names = available_scenarios()
    assert names == ["smoke", "S1", "S2", "S3"]
    smoke = load_scenario("smoke")
    assert len(smoke.edges) == 2
    for scenario in ("S1", "S2", "S3"):
        config = load_scenario(scenario)
        assert len(config.edges) == 4
        assert config.scenario_id == scenario
    assert load_scenario("S1").edges[0].outages == load_scenario("S1").edges[3].outages
    assert load_scenario("S2").edges[0].outages != load_scenario("S2").edges[3].outages
    rates = [edge.generation_rate_bytes_per_sec for edge in load_scenario("S3").edges]
    assert max(rates) > 4 * min(rates)


def test_unknown_scenario_is_rejected():
    try:
        load_scenario("missing")
    except KeyError as exc:
        assert "missing" in str(exc)
    else:
        raise AssertionError("expected KeyError")


def test_plot_helpers_write_pngs(tmp_path):
    queue = pd.DataFrame(
        [
            {"policy_id": "P1", "time": 0, "queue_bytes": 0},
            {"policy_id": "P1", "time": 1, "queue_bytes": 2000},
            {"policy_id": "P2", "time": 0, "queue_bytes": 0},
            {"policy_id": "P2", "time": 1, "queue_bytes": 500},
        ]
    )
    latency = pd.DataFrame(
        [
            {"policy_id": "P1", "is_backlog": False, "completed": True, "e2e_latency_sec": 1.2},
            {"policy_id": "P1", "is_backlog": False, "completed": True, "e2e_latency_sec": 1.8},
            {"policy_id": "P5", "is_backlog": False, "completed": True, "e2e_latency_sec": 0.4},
            {"policy_id": "P5", "is_backlog": True, "completed": True, "e2e_latency_sec": 9},
        ]
    )
    queue_path = tmp_path / "queue.png"
    latency_path = tmp_path / "latency.png"
    plot_central_queue(queue, 1000, queue_path, "queue")
    plot_latency_boxplot(latency, latency_path, "latency")
    assert queue_path.stat().st_size > 0
    assert latency_path.stat().st_size > 0


def test_invalid_overlay_still_validates():
    with_bad = load_scenario("smoke")
    assert with_bad.central.processing_rate_bytes_per_sec > 0
    try:
        load_scenario("smoke").central.processing_rate_bytes_per_sec = 0
    except Exception:
        pass
    with pytest_raises():
        from src.models import CentralConfig

        CentralConfig(0, 1, 1, 1)


def pytest_raises():
    import pytest

    return pytest.raises(ConfigError)
