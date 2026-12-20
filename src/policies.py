"""Scheduling policies P1–P5. Edge servers call this interface only."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import Enum

import simpy

from src.allocation import AllocationRequest, allocate_quota, allowable_backlog_budget
from src.logger import SimulationLogger
from src.models import QuotaConfig


class Decision(str, Enum):
    NEW = "new"
    BACKLOG = "backlog"
    WAIT = "wait"


@dataclass(frozen=True)
class EdgeView:
    now: float
    connected: bool
    new_count: int
    backlog_count: int
    new_bytes: int
    backlog_bytes: int
    next_new_size: int | None
    next_backlog_size: int | None
    link_rate_bytes_per_sec: float


class Policy(ABC):
    name: str
    policy_id: str

    @abstractmethod
    def choose(self, view: EdgeView) -> tuple[Decision, float | None]:
        """Return the queue to serve, or WAIT and an optional timeout."""

    def on_transmission_started(self, decision: Decision, size_bytes: int, now: float) -> None:
        return None

    def on_transmission_finished(self, decision: Decision, size_bytes: int, now: float) -> None:
        return None

    def set_quota(self, quota_bytes: float, cycle_id: int, now: float) -> None:
        return None

    def update_quota(self, quota_bytes: float, now: float) -> None:
        return None

    def reset(self) -> None:
        return None

    @property
    def uses_quota(self) -> bool:
        return False


class BurstPolicy(Policy):
    """P1: backlog first, limited only by the physical link."""

    name = "burst"
    policy_id = "P1"

    def choose(self, view: EdgeView) -> tuple[Decision, float | None]:
        if view.backlog_count:
            return Decision.BACKLOG, None
        if view.new_count:
            return Decision.NEW, None
        return Decision.WAIT, None

    def reset(self) -> None:
        return None


class FixedRatePolicy(Policy):
    """P2: backlog is paced to a configured average rate.

    Spacing is measured from the start of one backlog transmission to the
    earliest start of the next: size / fixed_rate. The physical send still
    takes size / link_rate. During the remaining cooldown the sender may
    serve the new-data queue.
    """

    name = "fixed-rate"
    policy_id = "P2"

    def __init__(self, fixed_rate_bytes_per_sec: float) -> None:
        if fixed_rate_bytes_per_sec <= 0:
            raise ValueError("fixed backlog rate must be positive")
        self.fixed_rate_bytes_per_sec = fixed_rate_bytes_per_sec
        self.next_backlog_at = 0.0

    def choose(self, view: EdgeView) -> tuple[Decision, float | None]:
        backlog_ready = view.backlog_count > 0 and view.now + 1e-9 >= self.next_backlog_at
        if backlog_ready:
            return Decision.BACKLOG, None
        if view.new_count:
            return Decision.NEW, None
        if view.backlog_count:
            return Decision.WAIT, max(0.0, self.next_backlog_at - view.now)
        return Decision.WAIT, None

    def on_transmission_started(self, decision: Decision, size_bytes: int, now: float) -> None:
        if decision == Decision.BACKLOG:
            self.next_backlog_at = now + size_bytes / self.fixed_rate_bytes_per_sec

    def reset(self) -> None:
        self.next_backlog_at = 0.0


class QuotaBacklogPolicy(Policy):
    """Shared edge behavior for P3 and P4.

    Backlog is eligible only when the current grant covers the next packet.
    Otherwise the sender may serve new data. A grant replaces the previous
    remainder; it does not accumulate.
    """

    uses_quota = True

    def __init__(self, name: str, policy_id: str) -> None:
        self.name = name
        self.policy_id = policy_id
        self.quota_remaining = 0.0
        self.quota_granted = 0.0
        self.cycle_id = -1
        self.bytes_started_this_cycle = 0

    def choose(self, view: EdgeView) -> tuple[Decision, float | None]:
        size = view.next_backlog_size
        if size is not None and self.quota_remaining + 1e-6 >= size:
            return Decision.BACKLOG, None
        if view.new_count:
            return Decision.NEW, None
        return Decision.WAIT, None

    def on_transmission_started(self, decision: Decision, size_bytes: int, now: float) -> None:
        if decision == Decision.BACKLOG:
            self.quota_remaining -= size_bytes
            self.bytes_started_this_cycle += size_bytes

    def set_quota(self, quota_bytes: float, cycle_id: int, now: float) -> None:
        if quota_bytes < 0:
            raise ValueError("quota cannot be negative")
        self.quota_remaining = float(quota_bytes)
        self.quota_granted = float(quota_bytes)
        self.cycle_id = cycle_id
        self.bytes_started_this_cycle = 0

    def update_quota(self, quota_bytes: float, now: float) -> None:
        """Replace remaining grant mid-cycle without clearing bytes already started."""
        if quota_bytes < 0:
            raise ValueError("quota cannot be negative")
        self.quota_remaining = float(quota_bytes)
        self.quota_granted = float(quota_bytes)

    def reset(self) -> None:
        self.quota_remaining = 0.0
        self.quota_granted = 0.0
        self.cycle_id = -1
        self.bytes_started_this_cycle = 0


class FreshDataPolicy(Policy):
    """P5: strict new-data first. An in-flight packet is never preempted."""

    name = "fresh"
    policy_id = "P5"

    def choose(self, view: EdgeView) -> tuple[Decision, float | None]:
        if view.new_count:
            return Decision.NEW, None
        if view.backlog_count:
            return Decision.BACKLOG, None
        return Decision.WAIT, None

    def reset(self) -> None:
        return None


def make_policy(name: str, fixed_rate_bytes_per_sec: float) -> Policy:
    key = name.strip().lower()
    aliases = {
        "p1": "burst",
        "burst": "burst",
        "p2": "fixed-rate",
        "fixed-rate": "fixed-rate",
        "fixed_rate": "fixed-rate",
        "fixed": "fixed-rate",
        "p3": "proportional",
        "proportional": "proportional",
        "p4": "equal",
        "equal": "equal",
        "p5": "fresh",
        "fresh": "fresh",
        "fresh-data": "fresh",
    }
    canonical = aliases.get(key)
    if canonical is None:
        raise ValueError(f"unknown policy {name}")
    if canonical == "burst":
        return BurstPolicy()
    if canonical == "fixed-rate":
        return FixedRatePolicy(fixed_rate_bytes_per_sec)
    if canonical == "proportional":
        return QuotaBacklogPolicy("proportional", "P3")
    if canonical == "equal":
        return QuotaBacklogPolicy("equal", "P4")
    return FreshDataPolicy()


class QuotaController:
    """Periodic central grant process shared by P3 and P4."""

    def __init__(
        self,
        env: simpy.Environment,
        central,
        edges: list,
        quota: QuotaConfig,
        mode: str,
        logger: SimulationLogger,
    ) -> None:
        self.env = env
        self.central = central
        self.edges = edges
        self.quota = quota
        self.mode = mode
        self.logger = logger
        self.cycle_id = -1
        self.cycle_start = 0.0
        self.cycle_end = 0.0
        self.cycle_budget = 0.0
        self._last_realloc_time: float | None = None
        env.process(self.run())

    def run(self):
        while True:
            self.allocate()
            yield self.env.timeout(self.quota.period_sec)

    @staticmethod
    def _edge_connected(edge, now: float) -> bool:
        return not edge.config.disconnected_at(now)

    def allocate(self) -> None:
        now = self.env.now
        central_cfg = self.central.config
        self.cycle_id += 1
        self.cycle_start = now
        self.cycle_end = now + self.quota.period_sec
        self._last_realloc_time = None
        self.cycle_budget = allowable_backlog_budget(
            queue_bytes=self.central.queue_bytes,
            processing_rate=central_cfg.processing_rate_bytes_per_sec,
            period_sec=self.quota.period_sec,
            target_queue_bytes=central_cfg.target_queue_bytes,
            high_queue_bytes=central_cfg.high_queue_bytes,
            backlog_budget_fraction=self.quota.backlog_budget_fraction,
            max_backlog_budget_bytes=self.quota.max_backlog_budget_bytes,
        )
        requests = []
        conn_by_id: dict[str, bool] = {}
        for edge in self.edges:
            conn = self._edge_connected(edge, now)
            conn_by_id[edge.server_id] = conn
            requests.append(
                AllocationRequest(
                    server_id=edge.server_id,
                    backlog_bytes=edge.backlog_bytes,
                    link_cap_bytes=edge.link_rate_bytes_per_sec * self.quota.period_sec,
                    connected=conn,
                )
            )
        granted = allocate_quota(requests, self.cycle_budget, self.mode)
        for edge in self.edges:
            amount = granted[edge.server_id]
            edge.policy.set_quota(amount, self.cycle_id, now)
            edge.wake()
            self.logger.quota(
                time=now,
                cycle_id=self.cycle_id,
                server_id=edge.server_id,
                quota_bytes=amount,
                allowable_budget=self.cycle_budget,
                central_queue_bytes=self.central.queue_bytes,
                backlog_bytes=edge.backlog_bytes,
                connected=conn_by_id[edge.server_id],
                mode=self.mode,
            )

    def reallocate(self) -> None:
        """Re-split unused budget from the current cycle when connectivity changes mid-cycle."""
        if self.cycle_id < 0:
            return
        now = self.env.now
        time_left = self.cycle_end - now
        if time_left <= 1e-9 or abs(now - self.cycle_start) < 1e-9:
            return
        if self._last_realloc_time is not None and abs(now - self._last_realloc_time) < 1e-9:
            return
        self._last_realloc_time = now
        used = sum(getattr(edge.policy, "bytes_started_this_cycle", 0) for edge in self.edges)
        remaining = max(0.0, self.cycle_budget - used)
        requests = []
        conn_by_id: dict[str, bool] = {}
        for edge in self.edges:
            conn = self._edge_connected(edge, now)
            conn_by_id[edge.server_id] = conn
            requests.append(
                AllocationRequest(
                    server_id=edge.server_id,
                    backlog_bytes=edge.backlog_bytes,
                    link_cap_bytes=edge.link_rate_bytes_per_sec * time_left,
                    connected=conn,
                )
            )
        granted = allocate_quota(requests, remaining, self.mode)
        for edge in self.edges:
            amount = granted[edge.server_id]
            edge.policy.update_quota(amount, now)
            edge.wake()
            self.logger.quota(
                time=now,
                cycle_id=self.cycle_id,
                server_id=edge.server_id,
                quota_bytes=amount,
                allowable_budget=self.cycle_budget,
                central_queue_bytes=self.central.queue_bytes,
                backlog_bytes=edge.backlog_bytes,
                connected=conn_by_id[edge.server_id],
                mode=self.mode,
            )
