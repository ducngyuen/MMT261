"""Seeded workload traces shared by every policy."""

from __future__ import annotations

import math

import numpy as np

from src.models import PacketSpec, PacketSizeConfig, ServerConfig, SimulationConfig, WorkloadTrace


def sample_packet_size(rng: np.random.Generator, spec: PacketSizeConfig) -> int:
    mean = spec.mean_bytes
    if spec.cv == 0:
        value = mean
    else:
        variance = (spec.cv * mean) ** 2
        sigma2 = math.log1p(variance / (mean * mean))
        mu = math.log(mean) - 0.5 * sigma2
        value = float(rng.lognormal(mu, math.sqrt(sigma2)))
    bounded = min(spec.max_bytes, max(spec.min_bytes, int(round(value))))
    return int(bounded)


def _with_preset_backlog(edge: ServerConfig, specs: list[PacketSpec], packet_size: PacketSizeConfig) -> list[PacketSpec]:
    """Insert whole packets at the disconnect instant until the preset byte count is met.

    Packets created then are backlog because that instant is inside the outage.
    Sequence numbers are rewritten so creation times stay non-decreasing.
    """

    target = int(edge.preset_backlog_bytes)
    if target == 0:
        return specs
    if not edge.outages:
        raise ValueError(f"{edge.server_id} has preset backlog but no outage")
    created_at = edge.outages[0].disconnect_at
    mean = max(1, int(round(packet_size.mean_bytes)))
    min_b = max(1, int(packet_size.min_bytes))
    max_b = max(min_b, int(packet_size.max_bytes))
    sizes: list[int] = []
    remaining = target
    while remaining > 0:
        if remaining < min_b and sizes:
            if sizes[-1] + remaining <= max_b:
                sizes[-1] += remaining
            else:
                total = sizes[-1] + remaining
                first_half = total // 2
                sizes[-1] = first_half
                sizes.append(total - first_half)
            break
        chunk = min(mean, remaining)
        sizes.append(chunk)
        remaining -= chunk
    extra = [
        PacketSpec(
            server_id=edge.server_id,
            sequence_number=0,
            created_at=created_at,
            size_bytes=size,
        )
        for size in sizes
    ]
    merged = sorted([*specs, *extra], key=lambda item: (item.created_at, item.sequence_number))
    return [
        PacketSpec(
            server_id=item.server_id,
            sequence_number=index,
            created_at=item.created_at,
            size_bytes=item.size_bytes,
        )
        for index, item in enumerate(merged, start=1)
    ]


class WorkloadGenerator:
    """Build a PacketSpec trace with numpy.random.default_rng(seed)."""

    def __init__(self, config: SimulationConfig) -> None:
        self.config = config

    def generate(self, seed: int) -> WorkloadTrace:
        rng = np.random.default_rng(seed)
        specs_by_server: dict[str, tuple[PacketSpec, ...]] = {}
        for edge in self.config.edges:
            edge_seed = int(rng.integers(0, 2**63 - 1))
            specs = self._trace_for_edge(edge.server_id, edge.generation_rate_bytes_per_sec, edge_seed)
            specs_by_server[edge.server_id] = tuple(_with_preset_backlog(edge, specs, self.config.packet_size))
        return WorkloadTrace(self.config.scenario_id, seed, specs_by_server)

    def _trace_for_edge(self, server_id: str, generation_rate: float, seed: int) -> list[PacketSpec]:
        rng = np.random.default_rng(seed)
        mean_size = self.config.packet_size.mean_bytes
        mean_dt = mean_size / generation_rate
        specs: list[PacketSpec] = []
        t = 0.0
        sequence = 0
        duration = self.config.simulation_duration_sec
        while True:
            t += float(rng.exponential(mean_dt))
            if t >= duration:
                break
            sequence += 1
            specs.append(
                PacketSpec(
                    server_id=server_id,
                    sequence_number=sequence,
                    created_at=t,
                    size_bytes=sample_packet_size(rng, self.config.packet_size),
                )
            )
        return specs
