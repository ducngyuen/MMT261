"""Pure quota allocation used by P3 and P4."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class AllocationRequest:
    server_id: str
    backlog_bytes: int
    link_cap_bytes: float
    connected: bool


def allocate_quota(requests: list[AllocationRequest], budget: float, mode: str) -> dict[str, float]:
    """Split a non-negative backlog budget.

    Proportional mode weights edges by current backlog. Equal mode gives the
    same share to every connected edge that still has backlog. Both modes cap
    an edge by its backlog and by the bytes its link can send in the cycle,
    then redistribute unused budget to edges that still have room.
    """

    if mode not in {"proportional", "equal"}:
        raise ValueError(f"unsupported allocation mode {mode}")
    assigned = {request.server_id: 0.0 for request in requests}
    if budget <= 0:
        return assigned

    active = [request for request in requests if request.connected and request.backlog_bytes > 0]
    capacity = {
        request.server_id: min(float(request.backlog_bytes), float(request.link_cap_bytes))
        for request in active
    }
    unmet = [request for request in active if capacity[request.server_id] > 1e-9]
    remaining = float(budget)
    for _ in range(len(active) + 2):
        if not unmet or remaining <= 1e-6:
            break
        if mode == "equal":
            weights = {request.server_id: 1.0 for request in unmet}
        else:
            weights = {request.server_id: float(request.backlog_bytes) for request in unmet}
        weight_sum = sum(weights.values())
        if weight_sum <= 0:
            break
        shares = {server_id: remaining * weight / weight_sum for server_id, weight in weights.items()}
        leftover = 0.0
        still: list[AllocationRequest] = []
        capped_any = False
        for request in unmet:
            room = capacity[request.server_id] - assigned[request.server_id]
            share = shares[request.server_id]
            if share >= room - 1e-9:
                assigned[request.server_id] += max(0.0, room)
                leftover += max(0.0, share - room)
                capped_any = True
            else:
                assigned[request.server_id] += share
                still.append(request)
        remaining = leftover
        unmet = still
        if not capped_any:
            break

    for server_id, amount in list(assigned.items()):
        assigned[server_id] = max(0.0, amount)
    return assigned


def allowable_backlog_budget(
    queue_bytes: float,
    processing_rate: float,
    period_sec: float,
    target_queue_bytes: float,
    high_queue_bytes: float,
    backlog_budget_fraction: float,
    max_backlog_budget_bytes: float | None,
) -> float:
    """Bytes of backlog the center is willing to admit during the next cycle.

    Headroom is the gap between the target queue and the bytes already waiting.
    A fraction of the bytes the processor can drain during the cycle is added
    on top. At or above the high threshold the backlog budget is zero so new
    data is not competing with a fresh burst.
    """

    if queue_bytes >= high_queue_bytes:
        budget = 0.0
    else:
        headroom = max(0.0, target_queue_bytes - queue_bytes)
        drain_allowance = processing_rate * period_sec * backlog_budget_fraction
        budget = headroom + drain_allowance
    if max_backlog_budget_bytes is not None:
        budget = min(budget, max_backlog_budget_bytes)
    return max(0.0, budget)
