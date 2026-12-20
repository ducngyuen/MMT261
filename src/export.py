"""CSV writers for one run and for a batch of runs."""

from __future__ import annotations

import csv
from pathlib import Path

from src.metrics import edge_metric_rows, packet_metric_rows, run_metrics
from src.sim_engine import SimulationResult

EVENT_COLUMNS = ("time", "event_type", "packet_id", "server_id", "size_bytes", "is_backlog", "sequence_number", "queue")
CENTRAL_SNAPSHOT_COLUMNS = (
    "time",
    "queue_bytes",
    "processing_bytes",
    "bytes_received",
    "bytes_processed",
    "packets_received",
    "packets_processed",
)
EDGE_SNAPSHOT_COLUMNS = ("time", "server_id", "connected", "new_bytes", "backlog_bytes", "in_flight_bytes")
QUOTA_HISTORY_COLUMNS = (
    "time",
    "cycle_id",
    "server_id",
    "quota_bytes",
    "allowable_budget",
    "central_queue_bytes",
    "backlog_bytes",
    "connected",
    "mode",
)
EDGE_METRIC_COLUMNS = (
    "scenario_id",
    "policy_id",
    "policy_name",
    "seed",
    "server_id",
    "generated_bytes",
    "backlog_generated_bytes",
    "backlog_generated_packets",
    "remaining_backlog_bytes",
    "unprocessed_backlog_bytes",
    "reconnect_at",
    "backlog_clearance_sec",
    "backlog_cleared",
    "link_rate_bytes_per_sec",
    "sent_bytes",
)


def _write_csv(path: Path, rows: list[dict], default_columns: tuple[str, ...] = ()) -> None:
    if rows:
        fieldnames = list(dict.fromkeys(key for row in rows for key in row))
    else:
        fieldnames = list(default_columns)
    with path.open("w", newline="", encoding="utf-8") as handle:
        if not fieldnames:
            return
        writer = csv.DictWriter(handle, fieldnames=fieldnames, restval="")
        writer.writeheader()
        if rows:
            writer.writerows(rows)


def write_run(
    result: SimulationResult,
    directory: Path,
    *,
    packet_rows: list[dict] | None = None,
    edge_rows: list[dict] | None = None,
    metrics: dict | None = None,
) -> dict:
    directory.mkdir(parents=True, exist_ok=True)
    if packet_rows is None:
        packet_rows = packet_metric_rows(result)
    if edge_rows is None:
        edge_rows = edge_metric_rows(result)
    if metrics is None:
        metrics = run_metrics(result, packet_rows=packet_rows, edge_rows=edge_rows)
    _write_csv(directory / "events.csv", result.events, EVENT_COLUMNS)
    _write_csv(directory / "packet_metrics.csv", packet_rows)
    _write_csv(directory / "central_snapshots.csv", result.central_snapshots, CENTRAL_SNAPSHOT_COLUMNS)
    _write_csv(directory / "edge_snapshots.csv", result.edge_snapshots, EDGE_SNAPSHOT_COLUMNS)
    _write_csv(directory / "quota_history.csv", result.quota_history, QUOTA_HISTORY_COLUMNS)
    _write_csv(directory / "run_metrics.csv", [metrics])
    _write_csv(directory / "edge_metrics.csv", edge_rows, EDGE_METRIC_COLUMNS)
    return metrics
