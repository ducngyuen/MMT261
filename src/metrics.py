"""Metrics computed only from logs, packet timestamps, and snapshots."""

from __future__ import annotations

import math
from collections import defaultdict


def _finite(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)

from src.models import DataPacket, SimulationConfig
from src.sim_engine import SimulationResult


def _percentile(values: list[float], percentile: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    rank = (len(ordered) - 1) * percentile / 100.0
    low = math.floor(rank)
    high = math.ceil(rank)
    if low == high:
        return ordered[low]
    weight = rank - low
    return ordered[low] * (1 - weight) + ordered[high] * weight


def _mean(values: list[float]) -> float | None:
    if not values:
        return None
    return sum(values) / len(values)


def packet_metric_rows(result: SimulationResult) -> list[dict]:
    rows = []
    for packet in result.packets:
        completed = packet.processed_at is not None
        rows.append(
            {
                "scenario_id": result.scenario_id,
                "policy_id": result.policy_id,
                "policy_name": result.policy_name,
                "seed": result.seed,
                "packet_id": packet.packet_id,
                "server_id": packet.server_id,
                "sequence_number": packet.sequence_number,
                "size_bytes": packet.size_bytes,
                "is_backlog": packet.is_backlog,
                "created_at": packet.created_at,
                "transmission_started_at": packet.transmission_started_at,
                "sent_at": packet.sent_at,
                "received_at": packet.received_at,
                "processing_started_at": packet.processing_started_at,
                "processed_at": packet.processed_at,
                "completed": completed,
                "edge_wait_sec": _delta(packet.transmission_started_at, packet.created_at),
                "transmission_sec": _delta(packet.sent_at, packet.transmission_started_at),
                "central_queue_wait_sec": _delta(packet.processing_started_at, packet.received_at),
                "processing_sec": _delta(packet.processed_at, packet.processing_started_at),
                "e2e_latency_sec": _delta(packet.processed_at, packet.created_at) if completed else None,
            }
        )
    return rows


def _delta(end: float | None, start: float | None) -> float | None:
    if end is None or start is None:
        return None
    return end - start


def _time_weighted_queue(result: SimulationResult) -> tuple[float | None, float]:
    snaps = sorted(result.central_snapshots, key=lambda row: row["time"])
    if not snaps:
        return None, 0.0
    target = result.config.central.target_queue_bytes
    weighted = 0.0
    covered = 0.0
    above = 0.0
    for current, nxt in zip(snaps, snaps[1:]):
        dt = nxt["time"] - current["time"]
        if dt < 0:
            continue
        weighted += current["queue_bytes"] * dt
        covered += dt
        if current["queue_bytes"] > target:
            above += dt
    if covered == 0:
        return float(snaps[-1]["queue_bytes"]), above
    return weighted / covered, above


def edge_metric_rows(result: SimulationResult) -> list[dict]:
    by_server: dict[str, list[DataPacket]] = defaultdict(list)
    for packet in result.packets:
        by_server[packet.server_id].append(packet)
    rows = []
    for edge in result.config.edges:
        packets = by_server.get(edge.server_id, [])
        backlog = [packet for packet in packets if packet.is_backlog]
        processed_backlog = [packet for packet in backlog if packet.processed_at is not None]
        remaining = [packet for packet in backlog if packet.sent_at is None]
        reconnect = _reference_reconnect(edge.outages, processed_backlog)
        clearance = None
        if processed_backlog and reconnect is not None and len(processed_backlog) == len(backlog):
            clearance = max(packet.processed_at for packet in processed_backlog) - reconnect
        rows.append(
            {
                "scenario_id": result.scenario_id,
                "policy_id": result.policy_id,
                "policy_name": result.policy_name,
                "seed": result.seed,
                "server_id": edge.server_id,
                "generated_bytes": sum(packet.size_bytes for packet in packets),
                "backlog_generated_bytes": sum(packet.size_bytes for packet in backlog),
                "backlog_generated_packets": len(backlog),
                "remaining_backlog_bytes": sum(packet.size_bytes for packet in remaining),
                "unprocessed_backlog_bytes": sum(
                    packet.size_bytes for packet in backlog if packet.processed_at is None
                ),
                "reconnect_at": reconnect,
                "backlog_clearance_sec": clearance,
                "backlog_cleared": clearance is not None,
                "link_rate_bytes_per_sec": edge.link_rate_bytes_per_sec,
                "sent_bytes": sum(packet.size_bytes for packet in packets if packet.sent_at is not None),
            }
        )
    return rows


def _reference_reconnect(outages, processed_backlog: list[DataPacket]) -> float | None:
    if not outages:
        return None
    if not processed_backlog:
        return outages[0].reconnect_at
    last = max(processed_backlog, key=lambda packet: packet.created_at)
    for window in outages:
        if window.contains(last.created_at):
            return window.reconnect_at
    return outages[0].reconnect_at


def run_metrics(result: SimulationResult) -> dict:
    rows = packet_metric_rows(result)
    edge_rows = edge_metric_rows(result)
    new_completed = [row for row in rows if (not row["is_backlog"]) and row["completed"]]
    new_latency = [row["e2e_latency_sec"] for row in new_completed]
    new_central_wait = [
        row["central_queue_wait_sec"]
        for row in new_completed
        if row["central_queue_wait_sec"] is not None
    ]
    mean_queue, time_above = _time_weighted_queue(result)
    queue_samples = [row["queue_bytes"] for row in result.central_snapshots]
    received_bytes = sum(packet.size_bytes for packet in result.packets if packet.received_at is not None)
    processed_bytes = sum(packet.size_bytes for packet in result.packets if packet.processed_at is not None)
    received_packets = sum(1 for packet in result.packets if packet.received_at is not None)
    processed_packets = sum(1 for packet in result.packets if packet.processed_at is not None)
    duration = result.duration_sec
    capacity = result.config.central.processing_rate_bytes_per_sec * duration
    clearances = [row["backlog_clearance_sec"] for row in edge_rows if row["backlog_cleared"]]
    edges_with_backlog = [row for row in edge_rows if row["backlog_generated_bytes"] > 0]
    global_clearance = None
    if edges_with_backlog and all(row["backlog_cleared"] for row in edges_with_backlog):
        earliest = min(row["reconnect_at"] for row in edges_with_backlog)
        last_done = max(
            packet.processed_at
            for packet in result.packets
            if packet.is_backlog and packet.processed_at is not None
        )
        global_clearance = last_done - earliest
    spread = None
    if len(clearances) >= 2:
        spread = max(clearances) - min(clearances)
    sent_bytes = sum(row["sent_bytes"] for row in edge_rows)
    link_capacity = sum(edge.link_rate_bytes_per_sec for edge in result.config.edges) * duration
    return {
        "scenario_id": result.scenario_id,
        "policy_id": result.policy_id,
        "policy_name": result.policy_name,
        "seed": result.seed,
        "packets_generated": len(result.packets),
        "packets_received": received_packets,
        "packets_processed": processed_packets,
        "bytes_generated": sum(packet.size_bytes for packet in result.packets),
        "bytes_received": received_bytes,
        "bytes_processed": processed_bytes,
        "max_central_queue_bytes": max(queue_samples) if queue_samples else 0,
        "mean_central_queue_bytes": mean_queue,
        "time_above_target_sec": time_above,
        "new_latency_mean_sec": _mean(new_latency),
        "new_latency_p50_sec": _percentile(new_latency, 50),
        "new_latency_p95_sec": _percentile(new_latency, 95),
        "new_latency_p99_sec": _percentile(new_latency, 99),
        "new_central_wait_mean_sec": _mean(new_central_wait),
        "new_central_wait_p95_sec": _percentile(new_central_wait, 95),
        "global_backlog_clearance_sec": global_clearance,
        "completion_spread_sec": spread,
        "remaining_backlog_bytes": sum(row["remaining_backlog_bytes"] for row in edge_rows),
        "central_utilization": (processed_bytes / capacity) if capacity else None,
        "link_utilization": (sent_bytes / link_capacity) if link_capacity else None,
    }


def summarize_runs(rows: list[dict], group_keys: tuple[str, ...] = ("scenario_id", "policy_id")) -> list[dict]:
    """Mean, median, sample std, and 95% CI for numeric run metrics."""

    skip = set(group_keys) | {"policy_name", "seed", "experiment_id", "valid", "error"}
    numeric_keys = []
    if rows:
        for key, value in rows[0].items():
            if key in skip:
                continue
            if value is None or _finite(value):
                numeric_keys.append(key)
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for row in rows:
        groups[tuple(row[key] for key in group_keys)].append(row)
    summary = []
    for identity, members in sorted(groups.items()):
        for metric in numeric_keys:
            values = [float(member[metric]) for member in members if _finite(member.get(metric))]
            mean = _mean(values)
            std = None
            low = None
            high = None
            if len(values) >= 2 and mean is not None:
                variance = sum((value - mean) ** 2 for value in values) / (len(values) - 1)
                std = math.sqrt(variance)
                half = 1.96 * std / math.sqrt(len(values))
                low = mean - half
                high = mean + half
            elif len(values) == 1:
                low = high = values[0]
                std = 0.0
            summary.append(
                {
                    **{key: value for key, value in zip(group_keys, identity)},
                    "metric": metric,
                    "n": len(values),
                    "mean": mean,
                    "median": _percentile(values, 50),
                    "std": std,
                    "ci95_low": low,
                    "ci95_high": high,
                }
            )
    return summary


def conservation_bytes(result: SimulationResult) -> dict[str, int]:
    generated = 0
    sent = 0
    queued = 0
    in_flight = 0
    received = 0
    processed = 0
    waiting = 0
    processing = 0
    for packet in result.packets:
        generated += packet.size_bytes
        if packet.sent_at is not None:
            sent += packet.size_bytes
        elif packet.transmission_started_at is not None:
            in_flight += packet.size_bytes
        else:
            queued += packet.size_bytes
        if packet.received_at is not None:
            received += packet.size_bytes
        if packet.processed_at is not None:
            processed += packet.size_bytes
        elif packet.processing_started_at is not None:
            processing += packet.size_bytes
        elif packet.received_at is not None:
            waiting += packet.size_bytes
    return {
        "generated": generated,
        "sent": sent,
        "queued_at_edge": queued,
        "in_flight_at_edge": in_flight,
        "received": received,
        "processed": processed,
        "central_waiting": waiting,
        "central_currently_processing": processing,
    }


def reference_config(result: SimulationResult) -> SimulationConfig:
    return result.config
