"""Shared constructors for short deterministic simulations."""

from __future__ import annotations

from src.models import (
    CentralConfig,
    ConnectionWindow,
    PacketSizeConfig,
    PacketSpec,
    QuotaConfig,
    ServerConfig,
    SimulationConfig,
    WorkloadTrace,
)


def server(
    server_id: str = "edge-1",
    generation: float = 20000,
    link: float = 100000,
    outages: tuple[tuple[float, float], ...] = (),
) -> ServerConfig:
    return ServerConfig(
        server_id=server_id,
        generation_rate_bytes_per_sec=generation,
        link_rate_bytes_per_sec=link,
        outages=tuple(ConnectionWindow(start, end) for start, end in outages),
    )


def make_config(
    edges: tuple[ServerConfig, ...] | None = None,
    duration: float = 8,
    central_rate: float = 200000,
    fixed_rate: float = 20000,
    period: float = 1.0,
    fraction: float = 0.5,
    target: float = 20000,
    high: float = 1_000_000,
    max_budget: float | None = None,
    scenario_id: str = "TEST",
) -> SimulationConfig:
    return SimulationConfig(
        scenario_id=scenario_id,
        simulation_duration_sec=duration,
        edges=edges or (server(),),
        central=CentralConfig(central_rate, target, high, snapshot_interval_sec=0.5),
        quota=QuotaConfig(period, fraction, max_budget),
        packet_size=PacketSizeConfig(4000, 0.0, 2000, 8000),
        fixed_backlog_rate_bytes_per_sec=fixed_rate,
        description="unit-test config",
    )


def make_trace(scenario_id: str, seed: int, specs: list[PacketSpec]) -> WorkloadTrace:
    grouped: dict[str, list[PacketSpec]] = {}
    for spec in specs:
        grouped.setdefault(spec.server_id, []).append(spec)
    return WorkloadTrace(
        scenario_id,
        seed,
        {server_id: tuple(items) for server_id, items in grouped.items()},
    )


def spec(server_id: str, sequence: int, created_at: float, size: int = 1000) -> PacketSpec:
    return PacketSpec(server_id, sequence, created_at, size)
