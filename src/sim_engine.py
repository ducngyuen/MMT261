"""Assemble SimPy processes and run one scenario/policy/seed."""

from __future__ import annotations

from dataclasses import dataclass, field

import simpy

from src.central_receiver import CentralReceiver
from src.edge_server import EdgeServer
from src.logger import SimulationLogger
from src.models import DataPacket, SimulationConfig, WorkloadTrace
from src.policies import Policy, QuotaController, make_policy
from src.workload import WorkloadGenerator


@dataclass
class SimulationResult:
    scenario_id: str
    policy_name: str
    policy_id: str
    seed: int
    duration_sec: float
    packets: list[DataPacket]
    events: list[dict]
    central_snapshots: list[dict]
    edge_snapshots: list[dict]
    quota_history: list[dict]
    final_state: dict
    trace: WorkloadTrace
    config: SimulationConfig = field(repr=False)


def run_simulation(
    config: SimulationConfig,
    policy_name: str,
    seed: int,
    trace: WorkloadTrace | None = None,
) -> SimulationResult:
    if trace is None:
        trace = WorkloadGenerator(config).generate(seed)
    elif trace.seed != seed or trace.scenario_id != config.scenario_id:
        raise ValueError("workload trace does not match scenario and seed")

    env = simpy.Environment()
    logger = SimulationLogger()
    central = CentralReceiver(env, config.central, logger)
    edges: list[EdgeServer] = []
    sample_policy: Policy | None = None
    for edge_cfg in config.edges:
        policy = make_policy(policy_name, config.fixed_backlog_rate_bytes_per_sec)
        sample_policy = policy
        edges.append(
            EdgeServer(
                env=env,
                config=edge_cfg,
                specs=trace.specs_for(edge_cfg.server_id),
                central=central,
                policy=policy,
                logger=logger,
                duration=config.simulation_duration_sec,
            )
        )
    assert sample_policy is not None
    if sample_policy.uses_quota:
        mode = "proportional" if sample_policy.policy_id == "P3" else "equal"
        controller = QuotaController(env, central, edges, config.quota, mode, logger)
        for edge in edges:
            edge.on_connectivity_change = controller.reallocate

    def _snapshots():
        while True:
            _record_snapshots(env, central, edges, logger)
            yield env.timeout(config.central.snapshot_interval_sec)

    env.process(_snapshots())
    env.run(until=config.simulation_duration_sec)
    _record_snapshots(env, central, edges, logger)

    packets: list[DataPacket] = []
    for edge in edges:
        packets.extend(edge.packets)
    return SimulationResult(
        scenario_id=config.scenario_id,
        policy_name=sample_policy.name,
        policy_id=sample_policy.policy_id,
        seed=seed,
        duration_sec=config.simulation_duration_sec,
        packets=packets,
        events=logger.events,
        central_snapshots=logger.central_snapshots,
        edge_snapshots=logger.edge_snapshots,
        quota_history=logger.quota_history,
        final_state=_final_state(central, edges),
        trace=trace,
        config=config,
    )


def _record_snapshots(env, central: CentralReceiver, edges: list[EdgeServer], logger: SimulationLogger) -> None:
    snap = central.snapshot()
    if logger.central_snapshots and logger.central_snapshots[-1]["time"] == snap["time"]:
        logger.central_snapshots[-1] = snap
    else:
        logger.central_snapshot(**snap)
    now = env.now
    edge_tail: dict[str, dict] = {}
    if logger.edge_snapshots and logger.edge_snapshots[-1]["time"] == now:
        for item in logger.edge_snapshots[-len(edges) :]:
            if item["time"] == now:
                edge_tail[item["server_id"]] = item
    for edge in edges:
        row = {
            "time": now,
            "server_id": edge.server_id,
            "connected": edge.connected,
            "new_bytes": edge.new_bytes,
            "backlog_bytes": edge.backlog_bytes,
            "in_flight_bytes": edge.in_flight_bytes,
        }
        existing = edge_tail.get(edge.server_id)
        if existing is not None:
            existing.update(row)
        else:
            logger.edge_snapshot(**row)


def _final_state(central: CentralReceiver, edges: list[EdgeServer]) -> dict:
    return {
        "central_queue_bytes": central.queue_bytes,
        "central_processing_bytes": central.processing_bytes,
        "bytes_received": central.bytes_received,
        "bytes_processed": central.bytes_processed,
        "packets_received": central.packets_received,
        "packets_processed": central.packets_processed,
        "max_queue_bytes_observed": central.max_queue_bytes,
        "edges": {
            edge.server_id: {
                "new_bytes": edge.new_bytes,
                "backlog_bytes": edge.backlog_bytes,
                "in_flight_bytes": edge.in_flight_bytes,
                "connected": edge.connected,
                "generated_packets": len(edge.packets),
            }
            for edge in edges
        },
    }
