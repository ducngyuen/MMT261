"""Streamlit page over the existing simulation engine."""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dashboard.compare import METRIC_HELP, METRICS, comparison_rows, comparison_table, metric_bar_figure
from dashboard.playback import REGIONS, event_times, make_batches, packets_at, playback_figure, region_totals
from dashboard.prepare import (
    POLICY_HELP,
    POLICY_IDS,
    POLICY_ORDER,
    SCENARIO_HELP,
    apply_overrides,
    backlog_figure,
    central_queue_figure,
    edge_form_defaults,
    file_rates_kbps,
    latency_figure,
    outage_passes_horizon,
    quota_figure,
    scenario_defaults,
    scenario_edge_count,
    unfinished_new_count,
)
from src.plotting import POLICY_COLORS
from src.invariants import check_invariants
from src.metrics import edge_metric_rows, packet_metric_rows, run_metrics
from src.sim_engine import run_simulation


@st.cache_data(show_spinner=False)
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
) -> tuple[dict, pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame, tuple[str, ...]]:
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
    )
    result = run_simulation(config, policy, seed)
    errors = tuple(check_invariants(result))
    metrics = run_metrics(result)
    metrics["valid"] = not errors
    return (
        metrics,
        pd.DataFrame(packet_metric_rows(result)),
        pd.DataFrame(result.central_snapshots),
        pd.DataFrame(result.edge_snapshots),
        pd.DataFrame(result.quota_history),
        pd.DataFrame(edge_metric_rows(result)),
        errors,
    )


def _format_seconds(value) -> str:
    if value is None or (isinstance(value, float) and value != value):
        return "Not finished"
    return f"{value:.2f} s"


def _edge_table(rows: pd.DataFrame) -> pd.DataFrame:
    if rows.empty:
        return rows
    show = pd.DataFrame(
        {
            "Edge": rows["server_id"],
            "Backlog created (MB)": rows["backlog_generated_bytes"] / 1_000_000,
            "Still at edge (MB)": rows["remaining_backlog_bytes"] / 1_000_000,
            "Clearance": rows["backlog_clearance_sec"].map(_format_seconds),
        }
    )
    return show


def _compared_policies(params: dict, policy: str) -> list[str]:
    if "compare" in params:
        chosen = [name for name in params["compare"] if name in POLICY_ORDER]
    else:
        chosen = [policy, *[name for name in params.get("extras", []) if name in POLICY_ORDER]]
    if policy not in chosen:
        chosen.append(policy)
    return [name for name in POLICY_ORDER if name in set(chosen)]


def _render_comparison(runs: dict, compare: list[str], config) -> list[str]:
    rows = [row for row in comparison_rows(runs) if row["policy"] in compare]
    st.subheader("Policy comparison")
    st.caption(
        "Each row replays the same scenario, seed, and parameters. "
        "Not finished means that value is undefined because the run ended first. "
        "Select rows to draw only those policies on the queue chart. With no selection, every compared policy is drawn."
    )
    metric_key = st.selectbox(
        "Metric to chart",
        [item[0] for item in METRICS],
        format_func=lambda key: next(f"{title} ({unit})" for key_, title, unit, _source, _scale in METRICS if key_ == key),
        key="compare-metric",
    )
    st.caption(METRIC_HELP[metric_key])
    table = comparison_table(rows)
    selection = st.dataframe(
        table,
        width="stretch",
        hide_index=True,
        on_select="rerun",
        selection_mode="multi-row",
        key=f"compare-table-{config.scenario_id}-{len(rows)}",
    )
    picked = list(getattr(getattr(selection, "selection", None), "rows", []) or [])
    shown = [rows[index]["policy"] for index in picked if index < len(rows)] or compare
    st.plotly_chart(metric_bar_figure(rows, metric_key, shown), width="stretch")
    missing = [row["label"] for row in rows if row["policy"] in shown and row[metric_key] is None]
    if missing:
        st.caption("Omitted from the bar because the value is not finished: " + ", ".join(missing) + ".")
    return shown


def _render_playback(packets_by_policy: dict[str, pd.DataFrame], duration: float, server_ids: list[str], detail: str, token: str) -> None:
    st.subheader("Batch playback")
    st.caption(
        "A view of the finished packet trace. Batches are only a display grouping: "
        "they do not change packet order, timestamps, or byte counts. "
        "Orange is backlog, blue is new data, and the border is the policy color."
    )
    policy = st.selectbox(
        "Playback policy",
        list(packets_by_policy),
        index=list(packets_by_policy).index(detail) if detail in packets_by_policy else 0,
        format_func=lambda name: f"{POLICY_IDS[name]} {name}",
        key=f"pb-policy-{token}",
    )
    servers = st.multiselect("Servers in the diagram", server_ids, default=server_ids, key=f"pb-servers-{token}")
    limits = st.columns(3)
    max_packets = int(
        limits[0].number_input("Packets per batch", min_value=1, max_value=200, value=5, step=1, key=f"pb-pk-{token}")
    )
    max_kb = float(limits[1].number_input("kB per batch", min_value=1.0, value=25.0, step=5.0, key=f"pb-kb-{token}"))
    gap = float(limits[2].number_input("Split after gap (s)", min_value=0.0, value=1.0, step=0.5, key=f"pb-gap-{token}"))
    speed = st.selectbox(
        "Playback step",
        [0.5, 1.0, 2.0, 5.0],
        index=1,
        format_func=lambda value: f"{value:g} s each tick",
        key=f"pb-speed-{token}",
    )
    slider_key = f"pb-time-{token}"
    playing_key = f"pb-playing-{token}"
    st.session_state.setdefault(slider_key, 0.0)
    st.session_state.setdefault(playing_key, False)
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
    controls[0].button("Play", on_click=_set_playing, args=(True,), key=f"pb-play-{token}")
    controls[1].button("Pause", on_click=_set_playing, args=(False,), key=f"pb-pause-{token}")
    controls[2].button("Previous", on_click=_step, args=(-1,), key=f"pb-prev-{token}")
    controls[3].button("Next", on_click=_step, args=(1,), key=f"pb-next-{token}")

    @st.fragment(run_every=0.6 if st.session_state[playing_key] else None)
    def _player() -> None:
        if st.session_state[playing_key]:
            nxt = min(float(duration), float(st.session_state[slider_key]) + float(speed))
            st.session_state[slider_key] = nxt
            if nxt >= float(duration) - 1e-9:
                st.session_state[playing_key] = False
        current = st.slider("Time (s)", min_value=0.0, max_value=float(duration), key=slider_key)
        chosen = set(servers)
        grouped = packets_at(packets_by_policy[policy], float(current), chosen)
        batches = make_batches(grouped, max_packets, int(round(max_kb * 1000)), gap)
        totals = region_totals(grouped)
        summary = " · ".join(f"{title}: {totals[key][0]} pkt, {totals[key][1] / 1000:.1f} kB" for key, title in REGIONS)
        st.caption(f"t = {float(current):.2f} s · {POLICY_IDS[policy]} {policy} · {summary}")
        st.plotly_chart(
            playback_figure(batches, POLICY_IDS[policy], POLICY_COLORS[POLICY_IDS[policy]]),
            width="stretch",
        )
        if not batches:
            st.caption("No packets are in view at this time.")
            return
        labels = [
            f"{batch.region} · {batch.server_id} · {KIND_LABEL[batch.is_backlog]} · {batch.count} pkt · {batch.size_bytes / 1000:.1f} kB"
            for batch in batches
        ]
        pick = st.selectbox("Packets inside a batch", labels, key=f"pb-batch-{token}-{policy}")
        batch = batches[labels.index(pick)]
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
        st.dataframe(members, width="stretch", hide_index=True)

    _player()


KIND_LABEL = {True: "backlog", False: "new"}


def _render_run(params: dict) -> None:
    scenario = params["scenario"]
    policy = params["policy"]
    compare = _compared_policies(params, policy)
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
        )
    except ValueError as exc:
        st.error(str(exc))
        return

    policies = compare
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
            )
            for name in policies
        }
    except Exception as exc:
        st.error(f"Simulation did not run: {exc}")
        return

    metrics, packets, _central, edge_snaps, quota, edge_rows, errors = runs[policy]
    if errors:
        st.error("Byte checks failed. The charts are still shown, but do not treat this run as valid.\n\n" + "\n".join(f"- {item}" for item in errors))

    rates = ", ".join(f"{edge.generation_rate_bytes_per_sec / 1000:.1f}" for edge in config.edges)
    reconnect_note = " Edges do not reconnect inside this run." if outage_passes_horizon(config) else ""
    st.caption(
        f"Showing the last run. {config.scenario_id} · {POLICY_HELP[policy].split('.')[0]} {policy} · "
        f"seed {int(params['seed'])} · generated {metrics['packets_generated']} · "
        f"received {metrics['packets_received']} · processed {metrics['packets_processed']}. "
        f"Generation rates: {rates} kB/s.{reconnect_note}"
    )

    clearance = metrics["global_backlog_clearance_sec"]
    latency = metrics["new_latency_mean_sec"]
    tiles = st.columns(4)
    tiles[0].metric("Max central queue", f"{metrics['max_central_queue_bytes'] / 1_000_000:.3f} MB")
    tiles[1].metric("Mean new-data latency", _format_seconds(latency))
    tiles[2].metric("Backlog clearance", _format_seconds(clearance))
    tiles[3].metric("Backlog still at edges", f"{metrics['remaining_backlog_bytes'] / 1_000_000:.3f} MB")
    st.caption(
        "Max queue counts bytes waiting, not the packet in service. "
        "Latency and clearance use finished packets only. Not finished means that value is not available yet."
    )

    shown = _render_comparison(runs, compare, config)

    st.subheader("Central queue")
    st.caption("Waiting bytes at the center over time. The dashed line is the target queue. Gray bands are outages.")
    st.caption("Lines follow the policies selected in the comparison table. Backlog, latency, and the edge table stay on the policy chosen in the form.")
    queue_series = [(name, runs[name][2]) for name in shown]
    st.plotly_chart(central_queue_figure(queue_series, config), width="stretch")

    st.subheader("Backlog at the edges")
    st.caption(f"Bytes created while disconnected and not yet sent, for {policy}. Click a name in the legend to hide that edge.")
    st.plotly_chart(backlog_figure(edge_snaps, config), width="stretch")

    done, waiting = unfinished_new_count(packets)
    st.subheader("New-data latency")
    st.caption(f"Each point is one finished new packet. {done} finished, {waiting} unfinished and not drawn.")
    st.plotly_chart(latency_figure(packets), width="stretch")

    if policy in {"proportional", "equal"}:
        st.subheader("Backlog quota")
        st.caption("Grant per cycle for the selected policy. It replaces the previous remainder. A packet larger than the grant is not sent in that cycle.")
        st.plotly_chart(quota_figure(quota), width="stretch")

    st.subheader("Edges")
    st.dataframe(_edge_table(edge_rows), width="stretch", hide_index=True)

    run_csv = pd.DataFrame([metrics]).to_csv(index=False).encode("utf-8")
    packet_csv = packets.to_csv(index=False).encode("utf-8")
    edge_csv = edge_rows.to_csv(index=False).encode("utf-8")
    downloads = st.columns(3)
    downloads[0].download_button("Run metrics (CSV)", run_csv, "run_metrics.csv")
    downloads[1].download_button("Packet metrics (CSV)", packet_csv, "packet_metrics.csv")
    downloads[2].download_button("Edge metrics (CSV)", edge_csv, "edge_metrics.csv")

    packets_by_policy = {name: runs[name][1] for name in compare}
    token = f"{config.scenario_id}-{int(params['seed'])}-{int(params['edge_count'])}"
    _render_playback(
        packets_by_policy,
        float(config.simulation_duration_sec),
        [edge.server_id for edge in config.edges],
        policy,
        token,
    )


def main() -> None:
    st.set_page_config(page_title="EdgeBackfill Lab", layout="wide")
    st.title("EdgeBackfill Lab")
    st.write(
        "Edge servers send backlog to one central receiver after an outage. "
        "Set the inputs, then press **Run**. The charts use that run."
    )

    scenario_names = [name for name in ("S1", "S2", "S3", "smoke") if name in SCENARIO_HELP]
    with st.sidebar:
        st.header("Setup")
        scenario = st.selectbox(
            "Scenario",
            scenario_names,
            index=0,
            help="Choosing a scenario reloads its rates and outage length. It does not start a run.",
        )
        st.caption(SCENARIO_HELP[scenario])
        defaults = scenario_defaults(scenario)
        rates = file_rates_kbps(scenario)
        rate_text = ", ".join(f"{rate:.0f}" for rate in rates)
        edge_count = st.number_input(
            "Edge servers",
            min_value=1,
            max_value=8,
            value=scenario_edge_count(scenario),
            step=1,
            key=f"edges-{scenario}",
            help="How many edge servers send to the center. Added servers copy the last server in the scenario file.",
        )
        edge_rows = edge_form_defaults(scenario, int(edge_count))

        with st.form("run_form"):
            policy = st.selectbox(
                "Policy",
                POLICY_ORDER,
                format_func=lambda name: f"{POLICY_HELP[name].split('.')[0]} {name}",
                help="This policy fills every chart. The queue chart can add more lines below.",
            )
            st.caption(POLICY_HELP[policy])
            compare = st.multiselect(
                "Policies to compare",
                POLICY_ORDER,
                default=list(POLICY_ORDER),
                format_func=lambda name: f"{POLICY_HELP[name].split('.')[0]} {name}",
                key=f"compare-{scenario}",
                help="Same scenario, seed, and parameters for every policy. The policy above fills the backlog, latency, and edge charts.",
            )
            seed = st.number_input(
                "Seed",
                min_value=0,
                max_value=10_000_000,
                value=int(defaults["seed"]),
                step=1,
                key=f"seed-{scenario}",
            )
            generation_kbps = st.number_input(
                "Generation rate (kB/s)",
                min_value=0.1,
                value=float(defaults["generation_kbps"]),
                step=1.0,
                key=f"gen-{scenario}",
                help=f"Sets edge-1 to this rate and scales the others by the same factor. File rates: {rate_text} kB/s.",
            )
            st.caption(f"File rates for this scenario: {rate_text} kB/s. S3 stays skewed when you scale from edge-1.")
            link_kbps = st.number_input(
                "Link rate (kB/s)",
                min_value=0.1,
                value=float(defaults["link_kbps"]),
                step=1.0,
                key=f"link-{scenario}",
            )
            central_kbps = st.number_input(
                "Central processing rate (kB/s)",
                min_value=0.1,
                value=float(defaults["central_kbps"]),
                step=1.0,
                key=f"central-{scenario}",
            )
            st.caption(
                "Each edge has its own disconnect, reconnect, and backlog already waiting at disconnect. "
                "0 kB adds nothing beyond the data generated while the link is down."
            )
            disconnects: list[float] = []
            reconnects: list[float] = []
            presets: list[float] = []
            for row in edge_rows:
                st.markdown(f"**{row['server_id']}**")
                disconnect_col, reconnect_col, backlog_col = st.columns(3)
                disconnects.append(
                    float(
                        disconnect_col.number_input(
                            "Disconnect (s)",
                            min_value=0.0,
                            value=float(row["disconnect_at"]),
                            step=0.5,
                            key=f"disc-{scenario}-{row['server_id']}",
                        )
                    )
                )
                reconnects.append(
                    float(
                        reconnect_col.number_input(
                            "Reconnect (s)",
                            min_value=0.0,
                            value=float(row["reconnect_at"]),
                            step=0.5,
                            key=f"re-{scenario}-{row['server_id']}",
                            help="The link is back at this time. It must be later than disconnect.",
                        )
                    )
                )
                presets.append(
                    float(
                        backlog_col.number_input(
                            "Backlog at disconnect (kB)",
                            min_value=0.0,
                            value=float(row["preset_backlog_kb"]),
                            step=10.0,
                            key=f"backlog-{scenario}-{row['server_id']}",
                            help="Extra bytes placed in the backlog queue at the disconnect instant.",
                        )
                    )
                )
            outage_sec = max(0.1, reconnects[0] - disconnects[0])
            submitted = st.form_submit_button("Run", type="primary")

    if submitted:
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
            "disconnects": [float(value) for value in disconnects],
            "reconnects": [float(value) for value in reconnects],
            "preset_backlog_kb": [float(value) for value in presets],
        }

    if "run" not in st.session_state or "edge_count" not in st.session_state["run"]:
        st.session_state.pop("run", None)
        st.info("Choose a scenario and press **Run**. Nothing has been simulated on this page yet.")
        return

    if st.session_state["run"]["scenario"] != scenario and not submitted:
        st.warning("The scenario menu changed. Press **Run** to refresh the charts. The figures below are still the previous run.")

    with st.spinner("Running the simulation…"):
        _render_run(st.session_state["run"])


if __name__ == "__main__":
    main()
else:
    main()
