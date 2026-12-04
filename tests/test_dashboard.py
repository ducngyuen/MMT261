import pandas as pd

from dashboard.prepare import (
    apply_overrides,
    central_queue_figure,
    outage_passes_horizon,
    scenario_defaults,
)


def test_smoke_outage_default_fits_the_short_horizon():
    defaults = scenario_defaults("smoke")
    assert defaults["outage_sec"] == 3
    assert defaults["seed"] == 42
    assert defaults["duration_sec"] == 10


def test_generation_rate_scales_from_edge_1_and_keeps_s3_skew():
    config = apply_overrides("S3", generation_kbps=30, link_kbps=120, central_kbps=150, outage_sec=22)
    rates = [edge.generation_rate_bytes_per_sec for edge in config.edges]
    assert rates[0] == 30_000
    assert rates[1] == 30_000
    assert rates[2] == 140_000
    assert rates[3] == 180_000
    assert config.edges[0].outages[0].disconnect_at == 8
    assert config.edges[0].outages[0].reconnect_at == 30
    assert config.edges[3].link_rate_bytes_per_sec == 120_000
    assert config.central.processing_rate_bytes_per_sec == 150_000


def test_staggered_disconnects_keep_their_start_times():
    config = apply_overrides("S2", generation_kbps=25, link_kbps=100, central_kbps=150, outage_sec=10)
    starts = [edge.outages[0].disconnect_at for edge in config.edges]
    assert starts == [5, 10, 15, 20]
    assert [edge.outages[0].reconnect_at for edge in config.edges] == [15, 20, 25, 30]


def test_outage_past_the_horizon_is_flagged():
    config = apply_overrides("smoke", generation_kbps=20, link_kbps=80, central_kbps=60, outage_sec=15)
    assert outage_passes_horizon(config)


def test_fewer_edges_keep_the_first_schedules():
    config = apply_overrides(
        "S2",
        25,
        100,
        150,
        15,
        edge_count=2,
        disconnects=[5, 10],
        reconnects=[20, 25],
        preset_backlog_kb=[0, 0],
    )
    assert [edge.server_id for edge in config.edges] == ["edge-1", "edge-2"]
    assert [edge.outages[0].reconnect_at for edge in config.edges] == [20, 25]


def test_added_edge_copies_the_last_server_and_can_carry_preset_backlog():
    config = apply_overrides(
        "S1",
        25,
        100,
        150,
        20,
        edge_count=5,
        disconnects=[8, 8, 8, 8, 1],
        reconnects=[28, 28, 28, 28, 6],
        preset_backlog_kb=[0, 0, 0, 0, 10],
    )
    assert [edge.server_id for edge in config.edges] == [f"edge-{index}" for index in range(1, 6)]
    assert config.edges[4].generation_rate_bytes_per_sec == 25_000
    assert config.edges[4].outages[0].disconnect_at == 1
    assert config.edges[4].outages[0].reconnect_at == 6
    assert config.edges[4].preset_backlog_bytes == 10_000


def test_central_queue_figure_draws_one_line_per_policy():
    snaps = pd.DataFrame({"time": [0, 1], "queue_bytes": [0, 1_000_000]})
    config = apply_overrides("S1", 25, 100, 150, 20)
    figure = central_queue_figure([("burst", snaps), ("fresh", snaps)], config)
    assert len(figure.data) == 2
    assert figure.layout.yaxis.title.text == "Queue (MB)"
