"""Dataclasses and validation for the edge-backfill simulation."""

from __future__ import annotations

from dataclasses import dataclass, field


class ConfigError(ValueError):
    """Raised when a simulation parameter is invalid."""


@dataclass
class DataPacket:
    packet_id: str
    server_id: str
    sequence_number: int
    created_at: float
    size_bytes: int
    is_backlog: bool
    transmission_started_at: float | None = None
    sent_at: float | None = None
    received_at: float | None = None
    processing_started_at: float | None = None
    processed_at: float | None = None

    def __post_init__(self) -> None:
        if not self.packet_id:
            raise ConfigError("packet_id must be non-empty")
        if not self.server_id:
            raise ConfigError("server_id must be non-empty")
        if self.sequence_number < 1:
            raise ConfigError("sequence_number must start at 1")
        if self.created_at < 0:
            raise ConfigError("created_at must be >= 0")
        if self.size_bytes <= 0:
            raise ConfigError("size_bytes must be positive")


@dataclass(frozen=True)
class PacketSpec:
    server_id: str
    sequence_number: int
    created_at: float
    size_bytes: int


@dataclass(frozen=True)
class ConnectionWindow:
    """Half-open outage interval [disconnect_at, reconnect_at)."""

    disconnect_at: float
    reconnect_at: float

    def __post_init__(self) -> None:
        if self.disconnect_at < 0:
            raise ConfigError("disconnect_at must be >= 0")
        if self.reconnect_at <= self.disconnect_at:
            raise ConfigError("reconnect_at must be greater than disconnect_at")

    def contains(self, t: float) -> bool:
        return self.disconnect_at <= t < self.reconnect_at


@dataclass(frozen=True)
class ServerConfig:
    server_id: str
    generation_rate_bytes_per_sec: float
    link_rate_bytes_per_sec: float
    outages: tuple[ConnectionWindow, ...] = ()
    preset_backlog_bytes: int = 0

    def __post_init__(self) -> None:
        if not self.server_id:
            raise ConfigError("server_id must be non-empty")
        if self.generation_rate_bytes_per_sec <= 0:
            raise ConfigError("generation_rate_bytes_per_sec must be positive")
        if self.link_rate_bytes_per_sec <= 0:
            raise ConfigError("link_rate_bytes_per_sec must be positive")
        if self.preset_backlog_bytes < 0:
            raise ConfigError("preset_backlog_bytes must be >= 0")
        ordered = tuple(sorted(self.outages, key=lambda item: item.disconnect_at))
        object.__setattr__(self, "outages", ordered)
        for previous, current in zip(ordered, ordered[1:]):
            if current.disconnect_at < previous.reconnect_at:
                raise ConfigError(f"outages overlap on {self.server_id}")

    def disconnected_at(self, t: float) -> bool:
        return any(window.contains(t) for window in self.outages)

    @property
    def primary_reconnect_at(self) -> float | None:
        if not self.outages:
            return None
        return self.outages[0].reconnect_at


@dataclass(frozen=True)
class CentralConfig:
    processing_rate_bytes_per_sec: float
    target_queue_bytes: float
    high_queue_bytes: float
    snapshot_interval_sec: float

    def __post_init__(self) -> None:
        if self.processing_rate_bytes_per_sec <= 0:
            raise ConfigError("processing_rate_bytes_per_sec must be positive")
        if self.target_queue_bytes < 0:
            raise ConfigError("target_queue_bytes must be >= 0")
        if self.high_queue_bytes < self.target_queue_bytes:
            raise ConfigError("high_queue_bytes must be >= target_queue_bytes")
        if self.snapshot_interval_sec <= 0:
            raise ConfigError("snapshot_interval_sec must be positive")


@dataclass(frozen=True)
class QuotaConfig:
    period_sec: float
    backlog_budget_fraction: float
    max_backlog_budget_bytes: float | None = None

    def __post_init__(self) -> None:
        if self.period_sec <= 0:
            raise ConfigError("quota period_sec must be positive")
        if self.backlog_budget_fraction < 0:
            raise ConfigError("backlog_budget_fraction must be >= 0")
        if self.max_backlog_budget_bytes is not None and self.max_backlog_budget_bytes < 0:
            raise ConfigError("max_backlog_budget_bytes must be >= 0")


@dataclass(frozen=True)
class PacketSizeConfig:
    mean_bytes: float
    cv: float
    min_bytes: int
    max_bytes: int

    def __post_init__(self) -> None:
        if self.mean_bytes <= 0:
            raise ConfigError("mean packet size must be positive")
        if self.cv < 0:
            raise ConfigError("packet size cv must be >= 0")
        if self.min_bytes <= 0 or self.max_bytes < self.min_bytes:
            raise ConfigError("packet size bounds are invalid")
        if not (self.min_bytes <= self.mean_bytes <= self.max_bytes):
            raise ConfigError("mean packet size must lie inside min/max")


@dataclass(frozen=True)
class SimulationConfig:
    scenario_id: str
    simulation_duration_sec: float
    edges: tuple[ServerConfig, ...]
    central: CentralConfig
    quota: QuotaConfig
    packet_size: PacketSizeConfig
    fixed_backlog_rate_bytes_per_sec: float
    description: str = ""

    def __post_init__(self) -> None:
        if not self.scenario_id:
            raise ConfigError("scenario_id must be non-empty")
        if self.simulation_duration_sec <= 0:
            raise ConfigError("simulation_duration_sec must be positive")
        if not self.edges:
            raise ConfigError("at least one edge is required")
        if self.fixed_backlog_rate_bytes_per_sec <= 0:
            raise ConfigError("fixed_backlog_rate_bytes_per_sec must be positive")
        ids = [edge.server_id for edge in self.edges]
        if len(ids) != len(set(ids)):
            raise ConfigError("edge server ids must be unique")
        for edge in self.edges:
            if 0 < edge.preset_backlog_bytes < self.packet_size.min_bytes:
                raise ConfigError(
                    f"preset_backlog_bytes on {edge.server_id} must be 0 or >= min_bytes ({self.packet_size.min_bytes})"
                )
            for window in edge.outages:
                if window.disconnect_at >= self.simulation_duration_sec:
                    raise ConfigError("outage starts after the simulation ends")

    def edge(self, server_id: str) -> ServerConfig:
        for edge in self.edges:
            if edge.server_id == server_id:
                return edge
        raise KeyError(server_id)


@dataclass
class WorkloadTrace:
    scenario_id: str
    seed: int
    specs_by_server: dict[str, tuple[PacketSpec, ...]] = field(default_factory=dict)

    def specs_for(self, server_id: str) -> tuple[PacketSpec, ...]:
        return self.specs_by_server.get(server_id, ())

    def all_specs(self) -> list[PacketSpec]:
        specs: list[PacketSpec] = []
        for server_id in sorted(self.specs_by_server):
            specs.extend(self.specs_by_server[server_id])
        return specs

    @property
    def packet_count(self) -> int:
        return sum(len(items) for items in self.specs_by_server.values())
