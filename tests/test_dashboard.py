import pandas as pd

from dashboard.prepare import (
    apply_overrides,
    central_queue_figure,
    latency_figure,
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


def test_importing_dashboard_app_does_not_execute_main():
    import dashboard.app as app_module

    assert callable(app_module.main)


def test_advanced_overrides_and_high_queue_line():
    config = apply_overrides(
        "S1",
        generation_kbps=25,
        link_kbps=100,
        central_kbps=150,
        outage_sec=20,
        duration_sec=60,
        fixed_backlog_kbps=45,
        target_queue_kb=90,
        high_queue_kb=350,
        quota_period_sec=1.5,
        backlog_budget_fraction=0.5,
    )
    assert config.simulation_duration_sec == 60
    assert config.fixed_backlog_rate_bytes_per_sec == 45_000
    assert config.central.target_queue_bytes == 90_000
    assert config.central.high_queue_bytes == 350_000
    assert config.quota.period_sec == 1.5
    assert config.quota.backlog_budget_fraction == 0.5

    snaps = pd.DataFrame({"time": [0, 1], "queue_bytes": [0, 500_000]})
    fig_no_quota = central_queue_figure([("burst", snaps)], config)
    fig_with_quota = central_queue_figure([("proportional", snaps)], config)
    assert len(fig_with_quota.layout.shapes) == len(fig_no_quota.layout.shapes) + 1


def test_latency_figure_groups_by_edge_and_draws_mean_p95():
    packets = pd.DataFrame(
        [
            {"packet_id": "e1-1", "server_id": "edge-1", "is_backlog": False, "completed": True, "created_at": 1.0, "e2e_latency_sec": 0.5},
            {"packet_id": "e2-1", "server_id": "edge-2", "is_backlog": False, "completed": True, "created_at": 2.0, "e2e_latency_sec": 1.5},
            {"packet_id": "e2-2", "server_id": "edge-2", "is_backlog": False, "completed": False, "created_at": 3.0, "e2e_latency_sec": None},
        ]
    )
    fig = latency_figure(packets)
    assert {trace.name for trace in fig.data} == {"edge-1", "edge-2"}
    assert len(fig.layout.shapes) == 2
    assert "unfinished new packets: 1" in fig.data[0].hovertemplate


def test_stale_fields_detects_scenario_policy_and_edge_count():
    from dashboard.app import _stale_fields

    last_run = {"scenario": "S1", "policy": "burst", "edge_count": 4}
    assert _stale_fields(last_run, "S1", "burst", 4) == []
    assert _stale_fields(last_run, "S2", "fresh", 5) == ["Scenario", "Policy", "Edge servers"]
    assert _stale_fields(last_run, "S2", "fresh", 5, lang="vi") == [
        "Kịch bản",
        "Chính sách chính",
        "Số server biên",
    ]


def test_multi_wave_s5_preserved_and_cleanly_overridden():
    from dashboard.prepare import edge_form_defaults, scenario_max_waves

    assert scenario_max_waves("S5") == 2
    defaults = edge_form_defaults("S5", 4)
    unchanged = apply_overrides(
        "S5",
        generation_kbps=22,
        link_kbps=100,
        central_kbps=150,
        outage_sec=12,
        edge_count=4,
        disconnects=[row["disconnect_at"] for row in defaults],
        reconnects=[row["reconnect_at"] for row in defaults],
        preset_backlog_kb=[row["preset_backlog_kb"] for row in defaults],
    )
    assert all(len(edge.outages) == 2 for edge in unchanged.edges)

    overlapped = apply_overrides(
        "S5",
        generation_kbps=22,
        link_kbps=100,
        central_kbps=150,
        outage_sec=30,
        edge_count=4,
        disconnects=[6, 6, 6, 6],
        reconnects=[36, 36, 36, 36],
        preset_backlog_kb=[0, 0, 0, 0],
    )
    assert all(len(edge.outages) == 1 for edge in overlapped.edges)


def test_i18n_completeness_and_vietnamese_figures():
    from dashboard.compare import comparison_rows, comparison_table
    from dashboard.i18n import (
        METRIC_HELP_I18N,
        METRIC_TITLES_I18N,
        POLICY_HELP_I18N,
        POLICY_LABELS,
        REGION_TITLES_I18N,
        SCENARIO_HELP_I18N,
        STRINGS,
    )
    from dashboard.playback import Batch, playback_figure

    assert set(STRINGS["en"]) == set(STRINGS["vi"])
    for mapping in (
        POLICY_LABELS,
        POLICY_HELP_I18N,
        SCENARIO_HELP_I18N,
        METRIC_TITLES_I18N,
        METRIC_HELP_I18N,
        REGION_TITLES_I18N,
    ):
        assert set(mapping["en"]) == set(mapping["vi"])

    snaps = pd.DataFrame({"time": [0, 1], "queue_bytes": [0, 1_000_000]})
    config = apply_overrides("S4", 15, 100, 150, 16)
    q_fig = central_queue_figure([("proportional", snaps)], config, lang="vi")
    assert q_fig.layout.yaxis.title.text == "Hàng đợi (MB)"
    assert q_fig.layout.xaxis.title.text == "Thời gian (s)"

    metrics = {
        "max_central_queue_bytes": 1_000_000,
        "new_latency_mean_sec": None,
        "new_latency_p95_sec": 1.0,
        "global_backlog_clearance_sec": None,
        "remaining_backlog_bytes": 500_000,
    }
    rows_vi = comparison_rows({"burst": (metrics, None, None, None, None, None, ())}, lang="vi")
    table_vi = comparison_table(rows_vi, lang="vi")
    assert "Chính sách" in table_vi.columns
    assert table_vi.loc[0, "Thời gian giải tỏa (s)"] == "Chưa xong"
    assert rows_vi[0]["status"] == "Hợp lệ · chưa xong"

    pb_fig = playback_figure(
        [Batch("edge", "edge-1", True, ("e1-1",), 5_000, 1.0, 1.0)],
        "P1",
        "#d62728",
        lang="vi",
    )
    assert pb_fig.layout.annotations[0].text == "Hàng đợi biên"


def test_streamlit_apptest_switches_language_and_runs_smoke():
    from pathlib import Path
    from streamlit.testing.v1 import AppTest

    app_path = Path(__file__).resolve().parents[1] / "dashboard" / "app.py"
    at = AppTest.from_file(str(app_path), default_timeout=30).run()
    assert not at.exception
    assert at.sidebar.header[0].value == "Setup"
    assert set(at.sidebar.selectbox[0].options) >= {"S1", "S2", "S3", "S4", "S5", "smoke"}

    at.sidebar.selectbox[0].select("smoke").run()
    at.sidebar.button[0].click().run()
    assert not at.exception
    assert [tab.label for tab in at.tabs] == [
        "Overview & Comparison",
        "Selected Policy (P1)",
        "Batch Playback",
    ]

    at.sidebar.button_group[0].select("vi").run()
    assert not at.exception
    assert at.sidebar.header[0].value == "Thiết lập"
    assert [tab.label for tab in at.tabs] == [
        "Tổng quan & So sánh",
        "Chính sách đang chọn (P1)",
        "Phát lại dòng gói tin",
    ]


def test_chart_reference_lines_avoid_dark_colors():
    snaps = pd.DataFrame({"time": [0, 1], "queue_bytes": [0, 1_000_000]})
    config = apply_overrides("S1", 25, 100, 150, 20)
    q_fig = central_queue_figure([("proportional", snaps)], config)
    dark_hex = {"#000", "#000000", "#1c1917", "#0f172a", "black"}
    for shape in q_fig.layout.shapes:
        if getattr(shape, "type", None) == "line":
            assert shape.line.color.lower() not in dark_hex

    packets = pd.DataFrame(
        [
            {"packet_id": "e1-1", "server_id": "edge-1", "is_backlog": False, "completed": True, "created_at": 1.0, "e2e_latency_sec": 0.5},
            {"packet_id": "e2-1", "server_id": "edge-2", "is_backlog": False, "completed": True, "created_at": 2.0, "e2e_latency_sec": 1.5},
        ]
    )
    lat_fig = latency_figure(packets)
    for shape in lat_fig.layout.shapes:
        if getattr(shape, "type", None) == "line":
            assert shape.line.color.lower() not in dark_hex


def test_batch_playback_always_exposes_p4_and_p5():
    from pathlib import Path
    from streamlit.testing.v1 import AppTest

    app_path = Path(__file__).resolve().parents[1] / "dashboard" / "app.py"
    at = AppTest.from_file(str(app_path), default_timeout=30).run()
    assert not at.exception
    at.sidebar.selectbox[0].select("smoke").run()
    assert list(at.sidebar.multiselect[0].value) == ["fixed-rate", "proportional", "equal", "fresh"]
    # Compare only P2 alongside primary P1, then verify P4 (equal) and P5 (fresh) still appear in Batch Playback.
    at.sidebar.multiselect[0].select(["fixed-rate"]).run()
    at.sidebar.button[0].click().run()
    assert not at.exception
    # With on_change="rerun" and .open guards, Batch Playback only renders when opened.
    assert not at.tabs[2].selectbox
    at.session_state["main_tabs"] = "Batch Playback"
    at.run()
    assert not at.exception
    pb_policy = next(sb for sb in at.tabs[2].selectbox if sb.label == "Playback policy")
    assert "P4 equal" in pb_policy.options
    assert "P5 fresh" in pb_policy.options
    pb_policy.select("P4 equal").run()
    assert not at.exception
    pb_policy = next(sb for sb in at.tabs[2].selectbox if sb.label == "Playback policy")
    pb_policy.select("P5 fresh").run()
    assert not at.exception


def test_compare_policies_excludes_primary_and_updates_on_change():
    from pathlib import Path
    from streamlit.testing.v1 import AppTest

    app_path = Path(__file__).resolve().parents[1] / "dashboard" / "app.py"
    at = AppTest.from_file(str(app_path), default_timeout=30).run()
    assert not at.exception
    at.sidebar.selectbox[1].select("proportional").run()
    assert not at.exception
    assert list(at.sidebar.multiselect[0].value) == ["burst", "fixed-rate", "equal", "fresh"]


def test_dropped_later_waves_detects_wave1_overlap_on_s5():
    from dashboard.prepare import dropped_later_waves

    assert dropped_later_waves("S5", 4, [18.0, 18.0, 18.0, 18.0]) == []
    assert dropped_later_waves("S5", 4, [32.0, 18.0, 35.0, 18.0]) == ["edge-1", "edge-3"]
