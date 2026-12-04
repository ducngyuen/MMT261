"""Separate logs for packet events, central snapshots, and quota grants."""

from __future__ import annotations

from dataclasses import dataclass, field


PACKET_EVENTS = {
    "GENERATED",
    "TX_START",
    "SENT",
    "RECEIVED",
    "PROCESS_START",
    "PROCESSED",
    "DISCONNECT",
    "CONNECT",
}


@dataclass
class SimulationLogger:
    events: list[dict] = field(default_factory=list)
    central_snapshots: list[dict] = field(default_factory=list)
    edge_snapshots: list[dict] = field(default_factory=list)
    quota_history: list[dict] = field(default_factory=list)

    def event(self, time: float, event_type: str, **fields) -> None:
        if event_type not in PACKET_EVENTS:
            raise ValueError(f"unknown packet event {event_type}")
        row = {"time": time, "event_type": event_type}
        row.update(fields)
        self.events.append(row)

    def central_snapshot(self, **fields) -> None:
        self.central_snapshots.append(fields)

    def edge_snapshot(self, **fields) -> None:
        self.edge_snapshots.append(fields)

    def quota(self, **fields) -> None:
        self.quota_history.append(fields)
