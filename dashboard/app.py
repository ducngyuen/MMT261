"""Streamlit page over the existing simulation engine."""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dashboard.compare import METRICS, comparison_rows, comparison_table, metric_bar_figure
from dashboard.i18n import (
    LANG_LABELS,
    POLICY_IDS,
    SUPPORTED_LANGS,
    metric_help,
    metric_title,
    normalize_lang,
    policy_help,
    policy_label,
    region_title,
    scenario_help,
    tr,
)
from dashboard.playback import (
    REGIONS,
    connection_status_line,
    event_times,
    make_batches,
    packets_at,
    playback_figure,
    region_totals,
)
from dashboard.prepare import (
    POLICY_ORDER,
    apply_overrides,
    backlog_figure,
    central_queue_figure,
    dropped_later_waves,
    edge_form_defaults,
    file_rates_kbps,
    latency_figure,
    outage_passes_horizon,
    quota_figure,
    scenario_defaults,
    scenario_edge_count,
    scenario_max_waves,
    unfinished_new_count,
)
from src.config_loader import available_scenarios
from src.invariants import check_invariants
from src.metrics import edge_metric_rows, packet_metric_rows, run_metrics
from src.models import WorkloadTrace
from src.plotting import POLICY_COLORS
from src.sim_engine import run_simulation
from src.workload import WorkloadGenerator

DEFAULT_PROCESSED_LIMIT = 12


@st.cache_data(show_spinner=False, max_entries=32)
def _trace_cached(
    scenario: str,
    seed: int,
    generation_kbps: float,
    link_kbps: float,
    central_kbps: float,
    outage_sec: float,
    edge_count: int,
    disconnects: tuple[float, ...],
    reconnects: tuple[float, ...],
    preset_backlog_kb: tuple[float, ...],
    duration_sec: float,
) -> WorkloadTrace:
    config = apply_overrides(
        scenario,
        generation_kbps,
        link_kbps,
        central_kbps,
        outage_sec,
        edge_count=edge_count,
        disconnects=list(disconnects),
        reconnects=list(reconnects),
        preset_backlog_kb=list(preset_backlog_kb),
        duration_sec=duration_sec,
    )
    return WorkloadGenerator(config).generate(seed)


@st.cache_data(show_spinner=False, max_entries=64)
def _run_cached(
    scenario: str,
    policy: str,
    seed: int,
    generation_kbps: float,
    link_kbps: float,
    central_kbps: float,
    outage_sec: float,
    edge_count: int,
    disconnects: tuple[float, ...],
    reconnects: tuple[float, ...],
    preset_backlog_kb: tuple[float, ...],
    duration_sec: float,
    fixed_backlog_kbps: float,
    target_queue_kb: float,
    high_queue_kb: float,
    quota_period_sec: float,
    backlog_budget_fraction: float,
) -> tuple[dict, pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame, tuple[str, ...]]:
    config = apply_overrides(
        scenario,
        generation_kbps,
        link_kbps,
        central_kbps,
        outage_sec,
        edge_count=edge_count,
        disconnects=list(disconnects),
        reconnects=list(reconnects),
        preset_backlog_kb=list(preset_backlog_kb),
        duration_sec=duration_sec,
        fixed_backlog_kbps=fixed_backlog_kbps,
        target_queue_kb=target_queue_kb,
        high_queue_kb=high_queue_kb,
        quota_period_sec=quota_period_sec,
        backlog_budget_fraction=backlog_budget_fraction,
    )
    trace = _trace_cached(
        scenario,
        seed,
        generation_kbps,
        link_kbps,
        central_kbps,
        outage_sec,
        edge_count,
        disconnects,
        reconnects,
        preset_backlog_kb,
        duration_sec,
    )
    result = run_simulation(config, policy, seed, trace=trace)
    errors = tuple(check_invariants(result))
    pkt_rows = packet_metric_rows(result)
    e_rows = edge_metric_rows(result)
    metrics = run_metrics(result, packet_rows=pkt_rows, edge_rows=e_rows)
    metrics["valid"] = not errors
    return (
        metrics,
        pd.DataFrame(pkt_rows),
        pd.DataFrame(result.central_snapshots),
        pd.DataFrame(result.edge_snapshots),
        pd.DataFrame(result.quota_history),
        pd.DataFrame(e_rows),
        errors,
    )


def _format_seconds(value, lang: str = "en") -> str:
    if value is None or (isinstance(value, float) and value != value):
        return tr(lang, "not_finished")
    return f"{value:.2f} s"


def _edge_table(rows: pd.DataFrame, lang: str = "en") -> pd.DataFrame:
    if rows.empty:
        return rows
    return pd.DataFrame(
        {
            tr(lang, "col_edge"): rows["server_id"],
            tr(lang, "edge_col_created"): rows["backlog_generated_bytes"] / 1_000_000,
            tr(lang, "edge_col_remaining"): rows["remaining_backlog_bytes"] / 1_000_000,
            tr(lang, "edge_col_clearance"): rows["backlog_clearance_sec"].map(
                lambda val: _format_seconds(val, lang=lang)
            ),
        }
    )


def _compared_policies(params: dict, policy: str) -> list[str]:
    if "compare" in params:
        chosen = [name for name in params["compare"] if name in POLICY_ORDER]
    else:
        chosen = [policy, *[name for name in params.get("extras", []) if name in POLICY_ORDER]]
    if policy not in chosen:
        chosen.append(policy)
    return [name for name in POLICY_ORDER if name in set(chosen)]


def _stale_fields(
    last_run: dict,
    scenario: str,
    policy: str,
    edge_count: int,
    lang: str = "en",
) -> list[str]:
    changed: list[str] = []
    if last_run.get("scenario") != scenario:
        changed.append(tr(lang, "scenario_label"))
    if last_run.get("policy") != policy:
        changed.append("Policy" if normalize_lang(lang) == "en" else tr(lang, "policy_label"))
    if int(last_run.get("edge_count", 0)) != int(edge_count):
        changed.append(tr(lang, "edge_servers_label"))
    return changed


def _ordered_scenarios() -> list[str]:
    all_names = available_scenarios()
    main_names = [name for name in all_names if name != "smoke"]
    return [*main_names, "smoke"] if "smoke" in all_names else main_names


def _render_comparison(runs: dict, compare: list[str], config, lang: str) -> list[str]:
    rows = [row for row in comparison_rows(runs, lang=lang) if row["policy"] in compare]
    st.subheader(tr(lang, "comparison_subheader"))
    st.caption(tr(lang, "comparison_caption"))
    metric_key = st.selectbox(
        tr(lang, "metric_to_chart"),
        [item[0] for item in METRICS],
        format_func=lambda key: next(
            f"{metric_title(key_, lang)} ({unit})"
            for key_, _title, unit, _source, _scale in METRICS
            if key_ == key
        ),
        key="compare-metric",
    )
    st.caption(metric_help(metric_key, lang))
    table = comparison_table(rows, lang=lang)
    selection = st.dataframe(
        table,
        width="stretch",
        hide_index=True,
        on_select="rerun",
        selection_mode="multi-row",
        key=f"compare-table-{config.scenario_id}-{'-'.join(compare)}",
    )
    picked = list(getattr(getattr(selection, "selection", None), "rows", []) or [])
    shown = [rows[index]["policy"] for index in picked if index < len(rows)] or compare
    st.plotly_chart(
        metric_bar_figure(rows, metric_key, shown, lang=lang),
        width="stretch",
        alt=f"{metric_title(metric_key, lang)} ({len(shown)})",
    )
    missing = [row["label"] for row in rows if row["policy"] in shown and row[metric_key] is None]
    if missing:
        st.caption(tr(lang, "omitted_bar_caption", missing=", ".join(missing)))
    return shown


def _render_playback(
    packets_by_policy: dict[str, pd.DataFrame],
    duration: float,
    server_ids: list[str],
    detail: str,
    token: str,
    lang: str,
    policy_options: list[str] | None = None,
    load_packets=None,
    edges=None,
) -> None:
    st.subheader(tr(lang, "pb_subheader"))
    st.caption(tr(lang, "pb_caption"))
    options = policy_options or list(packets_by_policy)
    top_cols = st.columns(2)
    policy = top_cols[0].selectbox(
        tr(lang, "pb_policy"),
        options,
        index=options.index(detail) if detail in options else 0,
        format_func=lambda name: policy_label(name, lang),
        key=f"pb-policy-{token}",
    )
    if policy not in packets_by_policy and load_packets is not None:
        packets_by_policy[policy] = load_packets(policy)
    servers = top_cols[1].multiselect(
        tr(lang, "pb_servers"),
        server_ids,
        default=server_ids,
        key=f"pb-servers-{token}",
    )
    limits = st.columns(4)
    max_packets = int(
        limits[0].number_input(
            tr(lang, "pb_packets_per_batch"),
            min_value=1,
            max_value=200,
            value=5,
            step=1,
            key=f"pb-pk-{token}",
        )
    )
    max_kb = float(
        limits[1].number_input(
            tr(lang, "pb_kb_per_batch"),
            min_value=1.0,
            value=25.0,
            step=5.0,
            key=f"pb-kb-{token}",
        )
    )
    gap = float(
        limits[2].number_input(
            tr(lang, "pb_split_gap"),
            min_value=0.0,
            value=1.0,
            step=0.5,
            key=f"pb-gap-{token}",
        )
    )
    speed = limits[3].selectbox(
        tr(lang, "pb_step"),
        [0.5, 1.0, 2.0, 5.0],
        index=1,
        format_func=lambda value: tr(lang, "pb_step_fmt", val=value),
        key=f"pb-speed-{token}",
    )
    show_all_processed = st.checkbox(
        tr(lang, "pb_show_all_proc", limit=DEFAULT_PROCESSED_LIMIT),
        value=False,
        key=f"pb-all-proc-{token}",
    )
    slider_key = f"pb-time-{token}"
    playing_key = f"pb-playing-{token}"
    st.session_state.setdefault(slider_key, 0.0)
    st.session_state.setdefault(playing_key, False)
    if float(st.session_state[slider_key]) > float(duration):
        st.session_state[slider_key] = float(duration)
    times = event_times(packets_by_policy[policy])

    def _set_playing(flag: bool) -> None:
        st.session_state[playing_key] = flag

    def _step(direction: int) -> None:
        now = float(st.session_state[slider_key])
        st.session_state[playing_key] = False
        if direction > 0:
            later = [item for item in times if item > now + 1e-9]
            st.session_state[slider_key] = later[0] if later else float(duration)
        else:
            earlier = [item for item in times if item < now - 1e-9]
            st.session_state[slider_key] = earlier[-1] if earlier else 0.0

    controls = st.columns(4)
    controls[0].button(tr(lang, "pb_play"), on_click=_set_playing, args=(True,), key=f"pb-play-{token}", width="stretch")
    controls[1].button(tr(lang, "pb_pause"), on_click=_set_playing, args=(False,), key=f"pb-pause-{token}", width="stretch")
    controls[2].button(tr(lang, "pb_prev"), on_click=_step, args=(-1,), key=f"pb-prev-{token}", width="stretch")
    controls[3].button(tr(lang, "pb_next"), on_click=_step, args=(1,), key=f"pb-next-{token}", width="stretch")

    @st.fragment(run_every=0.6 if st.session_state[playing_key] else None)
    def _player() -> None:
        if st.session_state[playing_key]:
            nxt = min(float(duration), float(st.session_state[slider_key]) + float(speed))
            st.session_state[slider_key] = nxt
            if nxt >= float(duration) - 1e-9:
                st.session_state[playing_key] = False
        current = st.slider(tr(lang, "pb_time"), min_value=0.0, max_value=float(duration), key=slider_key)
        chosen = set(servers)
        grouped = packets_at(packets_by_policy[policy], float(current), chosen)
        batches = make_batches(grouped, max_packets, int(round(max_kb * 1000)), gap)
        totals = region_totals(grouped)
        summary = " · ".join(
            f"{region_title(key, lang)}: {totals[key][0]} pkt, {totals[key][1] / 1000:.1f} kB"
            for key, _title in REGIONS
        )
        st.caption(f"t = {float(current):.2f} s · {policy_label(policy, lang)} · {summary}")
        if edges is not None:
            conn_line = connection_status_line(edges, float(current), chosen, lang=lang)
            if conn_line:
                st.caption(conn_line)
        processed_count = sum(1 for batch in batches if batch.region == "processed")
        processed_limit = None if show_all_processed else DEFAULT_PROCESSED_LIMIT
        if processed_limit is not None and processed_count > processed_limit:
            st.caption(tr(lang, "pb_proc_trunc_note", limit=processed_limit, total=processed_count))
        st.plotly_chart(
            playback_figure(
                batches,
                POLICY_IDS[policy],
                POLICY_COLORS[POLICY_IDS[policy]],
                max_processed_batches=processed_limit,
                lang=lang,
            ),
            width="stretch",
            alt=f"{tr(lang, 'pb_subheader')} - {policy_label(policy, lang)} (t={float(current):.2f}s)",
        )
        if not batches:
            st.caption(tr(lang, "pb_no_packets"))
            return
        kind_short = {
            True: tr(lang, "kind_backlog_short"),
            False: tr(lang, "kind_new_short"),
        }
        labels = [
            f"#{index + 1} · {region_title(batch.region, lang)} · {batch.server_id} · "
            f"{kind_short[batch.is_backlog]} · {batch.count} pkt · {batch.size_bytes / 1000:.1f} kB"
            for index, batch in enumerate(batches)
        ]
        pick_index = st.selectbox(
            tr(lang, "pb_inspector"),
            list(range(len(batches))),
            format_func=lambda idx: labels[idx],
            key=f"pb-batch-{token}-{policy}",
        )
        batch = batches[pick_index]
        members = packets_by_policy[policy]
        members = members[members["packet_id"].isin(batch.packet_ids)][
            [
                "packet_id",
                "server_id",
                "size_bytes",
                "is_backlog",
                "created_at",
                "transmission_started_at",
                "received_at",
                "processing_started_at",
                "processed_at",
            ]
        ]
        st.dataframe(
            members,
            width="stretch",
            hide_index=True,
            column_config={
                "packet_id": st.column_config.TextColumn(tr(lang, "pkt_col_id")),
                "server_id": st.column_config.TextColumn(tr(lang, "pkt_col_server")),
                "size_bytes": st.column_config.NumberColumn(tr(lang, "pkt_col_size")),
                "is_backlog": st.column_config.CheckboxColumn(tr(lang, "pkt_col_backlog")),
                "created_at": st.column_config.NumberColumn(tr(lang, "pkt_col_created"), format="%.3f"),
                "transmission_started_at": st.column_config.NumberColumn(tr(lang, "pkt_col_tx"), format="%.3f"),
                "received_at": st.column_config.NumberColumn(tr(lang, "pkt_col_recv"), format="%.3f"),
                "processing_started_at": st.column_config.NumberColumn(tr(lang, "pkt_col_proc_start"), format="%.3f"),
                "processed_at": st.column_config.NumberColumn(tr(lang, "pkt_col_processed"), format="%.3f"),
            },
        )

    _player()


def _render_run(params: dict, lang: str) -> None:
    scenario = params["scenario"]
    policy = params["policy"]
    compare = _compared_policies(params, policy)
    defaults = scenario_defaults(scenario)
    duration_sec = float(params.get("duration_sec", defaults["duration_sec"]))
    fixed_backlog_kbps = float(params.get("fixed_backlog_kbps", defaults["fixed_backlog_kbps"]))
    target_queue_kb = float(params.get("target_queue_kb", defaults["target_queue_kb"]))
    high_queue_kb = float(params.get("high_queue_kb", defaults["high_queue_kb"]))
    quota_period_sec = float(params.get("quota_period_sec", defaults["quota_period_sec"]))
    backlog_budget_fraction = float(
        params.get("backlog_budget_fraction", defaults["backlog_budget_fraction"])
    )
    try:
        config = apply_overrides(
            scenario,
            params["generation_kbps"],
            params["link_kbps"],
            params["central_kbps"],
            params["outage_sec"],
            edge_count=params["edge_count"],
            disconnects=params["disconnects"],
            reconnects=params["reconnects"],
            preset_backlog_kb=params["preset_backlog_kb"],
            duration_sec=duration_sec,
            fixed_backlog_kbps=fixed_backlog_kbps,
            target_queue_kb=target_queue_kb,
            high_queue_kb=high_queue_kb,
            quota_period_sec=quota_period_sec,
            backlog_budget_fraction=backlog_budget_fraction,
        )
    except ValueError as exc:
        st.error(str(exc))
        return

    try:
        runs = {
            name: _run_cached(
                scenario,
                name,
                int(params["seed"]),
                float(params["generation_kbps"]),
                float(params["link_kbps"]),
                float(params["central_kbps"]),
                float(params["outage_sec"]),
                int(params["edge_count"]),
                tuple(params["disconnects"]),
                tuple(params["reconnects"]),
                tuple(params["preset_backlog_kb"]),
                duration_sec,
                fixed_backlog_kbps,
                target_queue_kb,
                high_queue_kb,
                quota_period_sec,
                backlog_budget_fraction,
            )
            for name in compare
        }
    except Exception as exc:
        st.error(tr(lang, "sim_error", exc=exc))
        return

    metrics, packets, _central, edge_snaps, quota, edge_rows, errors = runs[policy]
    if errors:
        st.error(
            tr(lang, "byte_check_failed")
            + "\n\n"
            + "\n".join(f"- {item}" for item in errors)
        )

    dropped_edges = dropped_later_waves(
        scenario, int(params["edge_count"]), list(params["reconnects"]), duration_sec=duration_sec
    )
    if dropped_edges:
        st.warning(tr(lang, "dropped_waves_warning", edges=", ".join(dropped_edges)))
    rates = ", ".join(f"{edge.generation_rate_bytes_per_sec / 1000:.1f}" for edge in config.edges)
    reconnect_note = tr(lang, "no_reconnect_note") if outage_passes_horizon(config) else ""
    st.caption(
        tr(
            lang,
            "run_summary_caption",
            scenario=config.scenario_id,
            policy=policy_label(policy, lang),
            seed=int(params["seed"]),
            duration=config.simulation_duration_sec,
            gen=metrics["packets_generated"],
            recv=metrics["packets_received"],
            proc=metrics["packets_processed"],
            rates=rates,
            note=reconnect_note,
        )
    )

    clearance = metrics["global_backlog_clearance_sec"]
    latency = metrics["new_latency_mean_sec"]
    tiles = st.columns(4)
    tiles[0].metric(metric_title("max_queue_mb", lang), f"{metrics['max_central_queue_observed_bytes'] / 1_000_000:.3f} MB")
    tiles[1].metric(metric_title("mean_latency_s", lang), _format_seconds(latency, lang=lang))
    tiles[2].metric(metric_title("clearance_s", lang), _format_seconds(clearance, lang=lang))
    tiles[3].metric(metric_title("backlog_left_mb", lang), f"{metrics['remaining_backlog_bytes'] / 1_000_000:.3f} MB")
    st.caption(tr(lang, "kpi_caption"))

    tab_overview, tab_details, tab_playback = st.tabs(
        [
            tr(lang, "tab_overview"),
            tr(lang, "tab_selected", pid=POLICY_IDS[policy]),
            tr(lang, "tab_playback"),
        ],
        key="main_tabs",
        on_change="rerun",
    )

    with tab_overview:
        if tab_overview.open:
            shown = _render_comparison(runs, compare, config, lang=lang)
            st.subheader(tr(lang, "central_queue_subheader"))
            st.caption(tr(lang, "central_queue_caption"))
            st.caption(tr(lang, "central_queue_filter_caption"))
            queue_series = [(name, runs[name][2]) for name in shown]
            st.plotly_chart(
                central_queue_figure(queue_series, config, lang=lang),
                width="stretch",
                alt=f"{tr(lang, 'central_queue_subheader')} ({config.scenario_id})",
            )

    with tab_details:
        if tab_details.open:
            st.subheader(tr(lang, "backlog_subheader"))
            st.caption(tr(lang, "backlog_caption", policy=policy_label(policy, lang)))
            st.plotly_chart(
                backlog_figure(edge_snaps, config, lang=lang),
                width="stretch",
                alt=f"{tr(lang, 'backlog_subheader')} ({policy_label(policy, lang)})",
            )

            done, waiting = unfinished_new_count(packets)
            st.subheader(tr(lang, "latency_subheader"))
            st.caption(tr(lang, "latency_caption", done=done, waiting=waiting))
            st.plotly_chart(
                latency_figure(packets, lang=lang),
                width="stretch",
                alt=f"{tr(lang, 'latency_subheader')} ({done}, {waiting})",
            )

            if policy in {"proportional", "equal"}:
                st.subheader(tr(lang, "quota_subheader"))
                st.caption(tr(lang, "quota_caption"))
                st.plotly_chart(
                    quota_figure(quota, lang=lang),
                    width="stretch",
                    alt=f"{tr(lang, 'quota_subheader')} ({policy_label(policy, lang)})",
                )

            st.subheader(tr(lang, "edges_subheader"))
            st.dataframe(_edge_table(edge_rows, lang=lang), width="stretch", hide_index=True)

            run_csv = pd.DataFrame([metrics]).to_csv(index=False).encode("utf-8")
            packet_csv = packets.to_csv(index=False).encode("utf-8")
            edge_csv = edge_rows.to_csv(index=False).encode("utf-8")
            downloads = st.columns(3)
            downloads[0].download_button(tr(lang, "dl_run_csv"), run_csv, "run_metrics.csv", width="stretch")
            downloads[1].download_button(tr(lang, "dl_packet_csv"), packet_csv, "packet_metrics.csv", width="stretch")
            downloads[2].download_button(tr(lang, "dl_edge_csv"), edge_csv, "edge_metrics.csv", width="stretch")

    with tab_playback:
        if tab_playback.open:
            packets_by_policy = {name: runs[name][1] for name in compare}

            def _load_playback_packets(policy_name: str) -> pd.DataFrame:
                payload = _run_cached(
                    scenario,
                    policy_name,
                    int(params["seed"]),
                    float(params["generation_kbps"]),
                    float(params["link_kbps"]),
                    float(params["central_kbps"]),
                    float(params["outage_sec"]),
                    int(params["edge_count"]),
                    tuple(params["disconnects"]),
                    tuple(params["reconnects"]),
                    tuple(params["preset_backlog_kb"]),
                    duration_sec,
                    fixed_backlog_kbps,
                    target_queue_kb,
                    high_queue_kb,
                    quota_period_sec,
                    backlog_budget_fraction,
                )
                return payload[1]

            token = f"{config.scenario_id}-{int(params['seed'])}-{int(params['edge_count'])}-{config.simulation_duration_sec:g}"
            _render_playback(
                packets_by_policy,
                float(config.simulation_duration_sec),
                [edge.server_id for edge in config.edges],
                policy,
                token,
                lang=lang,
                policy_options=list(POLICY_ORDER),
                load_packets=_load_playback_packets,
                edges=config.edges,
            )


def _sync_lang() -> None:
    picked = st.session_state.get("lang_selector")
    if picked in SUPPORTED_LANGS:
        st.session_state["lang"] = picked
    else:
        st.session_state["lang_selector"] = normalize_lang(st.session_state.get("lang", "en"))


def main() -> None:
    st.set_page_config(page_title="EdgeBackfill Lab", layout="wide")
    st.session_state.setdefault("lang", "en")
    lang = normalize_lang(st.session_state.get("lang", "en"))

    scenario_names = _ordered_scenarios()
    with st.sidebar:
        picked_lang = st.segmented_control(
            tr(lang, "lang_picker"),
            options=list(SUPPORTED_LANGS),
            default=lang,
            format_func=lambda code: LANG_LABELS[code],
            key="lang_selector",
            on_change=_sync_lang,
            width="stretch",
        )
        if picked_lang in SUPPORTED_LANGS and picked_lang != lang:
            st.session_state["lang"] = picked_lang
            lang = picked_lang

        st.header(tr(lang, "setup_header"))
        scenario = st.selectbox(
            tr(lang, "scenario_label"),
            scenario_names,
            index=0,
            help=tr(lang, "scenario_help"),
        )
        st.caption(scenario_help(scenario, lang))
        defaults = scenario_defaults(scenario)
        rates = file_rates_kbps(scenario)
        rate_text = ", ".join(f"{rate:.0f}" for rate in rates)
        edge_count = st.number_input(
            tr(lang, "edge_servers_label"),
            min_value=1,
            max_value=8,
            value=scenario_edge_count(scenario),
            step=1,
            key=f"edges-{scenario}",
            help=tr(lang, "edge_servers_help"),
        )
        edge_rows = edge_form_defaults(scenario, int(edge_count))
        max_waves = scenario_max_waves(scenario, int(edge_count))
        policy = st.selectbox(
            tr(lang, "policy_label"),
            POLICY_ORDER,
            format_func=lambda name: policy_label(name, lang),
            key=f"policy-{scenario}",
            help=tr(lang, "policy_help"),
        )
        st.caption(policy_help(policy, lang))

        compare_options = [name for name in POLICY_ORDER if name != policy]
        with st.form("run_form"):
            compare = st.multiselect(
                tr(lang, "compare_label"),
                compare_options,
                default=compare_options,
                format_func=lambda name: policy_label(name, lang),
                key=f"compare-{scenario}-{policy}",
                help=tr(lang, "compare_help"),
            )
            seed = st.number_input(
                tr(lang, "seed_label"),
                min_value=0,
                max_value=10_000_000,
                value=int(defaults["seed"]),
                step=1,
                key=f"seed-{scenario}",
            )
            generation_kbps = st.number_input(
                tr(lang, "gen_rate_label"),
                min_value=0.1,
                value=float(defaults["generation_kbps"]),
                step=1.0,
                key=f"gen-{scenario}",
                help=tr(lang, "gen_rate_help", rates=rate_text),
            )
            st.caption(tr(lang, "file_rates_caption", rates=rate_text))
            link_kbps = st.number_input(
                tr(lang, "link_rate_label"),
                min_value=0.1,
                value=float(defaults["link_kbps"]),
                step=1.0,
                key=f"link-{scenario}",
            )
            central_kbps = st.number_input(
                tr(lang, "central_rate_label"),
                min_value=0.1,
                value=float(defaults["central_kbps"]),
                step=1.0,
                key=f"central-{scenario}",
            )

            with st.expander(tr(lang, "schedule_expander"), expanded=False):
                st.caption(tr(lang, "schedule_caption"))
                if max_waves > 1:
                    st.caption(tr(lang, "multi_wave_note", waves=max_waves))
                schedule_df = pd.DataFrame(
                    [
                        {
                            "edge": row["server_id"],
                            "disconnect_s": float(row["disconnect_at"]),
                            "reconnect_s": float(row["reconnect_at"]),
                            "preset_kb": float(row["preset_backlog_kb"]),
                        }
                        for row in edge_rows
                    ]
                )
                edited_edges = st.data_editor(
                    schedule_df,
                    hide_index=True,
                    num_rows="fixed",
                    disabled=["edge"],
                    column_config={
                        "edge": st.column_config.TextColumn(tr(lang, "col_edge")),
                        "disconnect_s": st.column_config.NumberColumn(
                            tr(lang, "col_disconnect"), min_value=0.0, step=0.5, format="%.1f"
                        ),
                        "reconnect_s": st.column_config.NumberColumn(
                            tr(lang, "col_reconnect"), min_value=0.0, step=0.5, format="%.1f"
                        ),
                        "preset_kb": st.column_config.NumberColumn(
                            tr(lang, "col_preset_backlog"), min_value=0.0, step=10.0, format="%.1f"
                        ),
                    },
                    key=f"edge-table-{scenario}-{int(edge_count)}",
                )

            with st.expander(tr(lang, "advanced_expander"), expanded=False):
                duration_sec = st.number_input(
                    tr(lang, "duration_label"),
                    min_value=1.0,
                    value=float(defaults["duration_sec"]),
                    step=5.0,
                    key=f"dur-{scenario}",
                )
                fixed_backlog_kbps = st.number_input(
                    tr(lang, "p2_rate_label"),
                    min_value=0.1,
                    value=float(defaults["fixed_backlog_kbps"]),
                    step=5.0,
                    key=f"fixed-rate-{scenario}",
                )
                target_queue_kb = st.number_input(
                    tr(lang, "target_queue_label"),
                    min_value=0.0,
                    value=float(defaults["target_queue_kb"]),
                    step=10.0,
                    key=f"target-q-{scenario}",
                )
                high_queue_kb = st.number_input(
                    tr(lang, "high_queue_label"),
                    min_value=0.0,
                    value=float(defaults["high_queue_kb"]),
                    step=20.0,
                    key=f"high-q-{scenario}",
                    help=tr(lang, "high_queue_help"),
                )
                quota_period_sec = st.number_input(
                    tr(lang, "quota_period_label"),
                    min_value=0.1,
                    value=float(defaults["quota_period_sec"]),
                    step=0.5,
                    key=f"q-period-{scenario}",
                )
                backlog_budget_fraction = st.number_input(
                    tr(lang, "budget_fraction_label"),
                    min_value=0.0,
                    max_value=2.0,
                    value=float(defaults["backlog_budget_fraction"]),
                    step=0.05,
                    key=f"q-frac-{scenario}",
                )

            submitted = st.form_submit_button(tr(lang, "run_button"), type="primary", width="stretch")

    st.title("EdgeBackfill Lab")
    st.markdown(tr(lang, "app_intro"))

    if submitted:
        disconnects = [float(v) for v in edited_edges["disconnect_s"].tolist()]
        reconnects = [float(v) for v in edited_edges["reconnect_s"].tolist()]
        presets = [float(v) for v in edited_edges["preset_kb"].tolist()]
        outage_sec = max(0.1, reconnects[0] - disconnects[0]) if disconnects else 1.0
        st.session_state["run"] = {
            "scenario": scenario,
            "policy": policy,
            "compare": list(compare),
            "seed": int(seed),
            "generation_kbps": float(generation_kbps),
            "link_kbps": float(link_kbps),
            "central_kbps": float(central_kbps),
            "outage_sec": float(outage_sec),
            "edge_count": int(edge_count),
            "disconnects": disconnects,
            "reconnects": reconnects,
            "preset_backlog_kb": presets,
            "duration_sec": float(duration_sec),
            "fixed_backlog_kbps": float(fixed_backlog_kbps),
            "target_queue_kb": float(target_queue_kb),
            "high_queue_kb": float(high_queue_kb),
            "quota_period_sec": float(quota_period_sec),
            "backlog_budget_fraction": float(backlog_budget_fraction),
        }

    if "run" not in st.session_state or "edge_count" not in st.session_state["run"]:
        st.session_state.pop("run", None)
        st.info(tr(lang, "empty_info"))
        return

    stale = _stale_fields(st.session_state["run"], scenario, policy, int(edge_count), lang=lang)
    if stale and not submitted:
        st.warning(tr(lang, "stale_warning", fields=", ".join(stale)))

    with st.spinner(tr(lang, "spinner_running")):
        _render_run(st.session_state["run"], lang=lang)


if __name__ == "__main__":
    main()
