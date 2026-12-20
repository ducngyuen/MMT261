"""Byte-conservation and timestamp checks. They do not change a run."""

from __future__ import annotations

from bisect import bisect_right
from collections import Counter

from src.metrics import conservation_bytes
from src.sim_engine import SimulationResult


def check_invariants(result: SimulationResult, tolerance: float = 1e-6) -> list[str]:
    errors: list[str] = []
    errors.extend(_packet_rules(result))
    errors.extend(_conservation(result))
    errors.extend(_quota_rules(result, tolerance))
    errors.extend(_snapshot_rules(result))
    return errors


def _packet_rules(result: SimulationResult) -> list[str]:
    errors: list[str] = []
    ids = [packet.packet_id for packet in result.packets]
    counts = Counter(ids)
    for packet_id, count in counts.items():
        if count != 1:
            errors.append(f"packet id {packet_id} appears {count} times")
    processed_events = [row for row in result.events if row["event_type"] == "PROCESSED"]
    processed_ids = [row["packet_id"] for row in processed_events]
    if len(processed_ids) != len(set(processed_ids)):
        errors.append("a packet was processed more than once")
    for packet in result.packets:
        stamps = [
            ("created_at", packet.created_at),
            ("transmission_started_at", packet.transmission_started_at),
            ("sent_at", packet.sent_at),
            ("received_at", packet.received_at),
            ("processing_started_at", packet.processing_started_at),
            ("processed_at", packet.processed_at),
        ]
        present = [(name, value) for name, value in stamps if value is not None]
        for (left_name, left), (right_name, right) in zip(present, present[1:]):
            if right + 1e-9 < left:
                errors.append(f"{packet.packet_id} has {right_name} before {left_name}")
        if packet.sent_at is not None and packet.sent_at + 1e-9 < packet.created_at:
            errors.append(f"{packet.packet_id} sent before it was created")
        if packet.transmission_started_at is not None and packet.sent_at is None:
            # Still in flight at the horizon, or the process was stopped at `until`.
            if packet.transmission_started_at > result.duration_sec + 1e-9:
                errors.append(f"{packet.packet_id} started transmission after the horizon")
        if packet.sent_at is not None and packet.transmission_started_at is not None:
            actual = packet.sent_at - packet.transmission_started_at
            expected = packet.size_bytes / _link_rate(result, packet.server_id)
            if abs(actual - expected) > 1e-6:
                errors.append(
                    f"{packet.packet_id} transmission {actual} does not match link rate ({expected})"
                )
        if packet.processed_at is not None and packet.processing_started_at is not None:
            actual = packet.processed_at - packet.processing_started_at
            expected = packet.size_bytes / result.config.central.processing_rate_bytes_per_sec
            if abs(actual - expected) > 1e-6:
                errors.append(f"{packet.packet_id} processing time {actual} != {expected}")
    return errors


def _link_rate(result: SimulationResult, server_id: str) -> float:
    return result.config.edge(server_id).link_rate_bytes_per_sec


def _conservation(result: SimulationResult) -> list[str]:
    totals = conservation_bytes(result)
    errors = []
    edge_sum = totals["sent"] + totals["queued_at_edge"] + totals["in_flight_at_edge"]
    if edge_sum != totals["generated"]:
        errors.append(f"edge conservation failed: generated {totals['generated']} != {edge_sum}")
    central_sum = totals["processed"] + totals["central_waiting"] + totals["central_currently_processing"]
    if central_sum != totals["received"]:
        errors.append(f"central conservation failed: received {totals['received']} != {central_sum}")
    if totals["sent"] != totals["received"]:
        errors.append("sent bytes differ from received bytes")
    final = result.final_state
    if final["central_queue_bytes"] != totals["central_waiting"]:
        errors.append("final central queue does not match waiting packets")
    if final["central_processing_bytes"] != totals["central_currently_processing"]:
        errors.append("final in-process bytes do not match the packet being processed")
    queued_final = 0
    inflight_final = 0
    for edge_state in final["edges"].values():
        queued_final += edge_state["new_bytes"] + edge_state["backlog_bytes"]
        inflight_final += edge_state["in_flight_bytes"]
        if edge_state["new_bytes"] < 0 or edge_state["backlog_bytes"] < 0 or edge_state["in_flight_bytes"] < 0:
            errors.append("negative edge queue")
    if queued_final != totals["queued_at_edge"]:
        errors.append("final edge queues do not match unsent packets")
    if inflight_final != totals["in_flight_at_edge"]:
        errors.append("final in-flight bytes do not match packets")
    if final["central_queue_bytes"] < 0 or final["central_processing_bytes"] < 0:
        errors.append("negative central counter")
    return errors


def _quota_rules(result: SimulationResult, tolerance: float) -> list[str]:
    if not result.quota_history:
        return []
    errors = []
    # Track both per-window grants [t_k, t_{k+1}) and per-cycle budget ceilings B_cycle.
    window_grants: dict[tuple[float, str], float] = {}
    cycle_by_time: dict[float, int] = {}
    cycle_budget: dict[int, float] = {}
    for row in result.quota_history:
        if row["quota_bytes"] < -tolerance:
            errors.append(f"negative quota for {row['server_id']} at {row['time']}")
        if row["allowable_budget"] < -tolerance:
            errors.append(f"negative cycle budget at {row['time']}")
        t = float(row["time"])
        cid = int(row["cycle_id"])
        server_id = row["server_id"]
        window_grants[(t, server_id)] = float(row["quota_bytes"])
        if t not in cycle_by_time or cid > cycle_by_time[t]:
            cycle_by_time[t] = cid
        if cid in cycle_budget:
            if abs(cycle_budget[cid] - float(row["allowable_budget"])) > tolerance:
                errors.append(
                    f"cycle {cid} changed allowable_budget mid-cycle: "
                    f"{cycle_budget[cid]} vs {row['allowable_budget']}"
                )
        else:
            cycle_budget[cid] = float(row["allowable_budget"])
    window_times = sorted(cycle_by_time)
    window_cycle_ids = [cycle_by_time[t] for t in window_times]
    window_started: dict[tuple[float, str], int] = {}
    cycle_started: dict[int, int] = {}
    for packet in result.packets:
        if not packet.is_backlog or packet.transmission_started_at is None:
            continue
        idx = bisect_right(window_times, packet.transmission_started_at + 1e-9) - 1
        if idx < 0:
            continue
        t_win = window_times[idx]
        cid = window_cycle_ids[idx]
        w_key = (t_win, packet.server_id)
        window_started[w_key] = window_started.get(w_key, 0) + packet.size_bytes
        cycle_started[cid] = cycle_started.get(cid, 0) + packet.size_bytes
    for w_key, used in window_started.items():
        granted = window_grants.get(w_key)
        if granted is None:
            errors.append(f"backlog sent in unknown quota window {w_key}")
        elif used > granted + tolerance:
            errors.append(f"backlog bytes {used} exceed window quota {granted} for {w_key}")
    for cid, used in cycle_started.items():
        budget = cycle_budget.get(cid)
        if budget is None:
            errors.append(f"backlog sent in unknown quota cycle {cid}")
        elif used > budget + tolerance:
            errors.append(f"cycle {cid} total backlog bytes {used} exceed cycle budget {budget}")
    return errors


def _snapshot_rules(result: SimulationResult) -> list[str]:
    errors = []
    previous = -1.0
    for row in result.central_snapshots:
        if row["queue_bytes"] < 0 or row["processing_bytes"] < 0:
            errors.append("negative central snapshot")
        if row["time"] + 1e-9 < previous:
            errors.append("central snapshots are not ordered")
        previous = row["time"]
    return errors
