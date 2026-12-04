import pytest

from src.allocation import AllocationRequest, allocate_quota
from src.policies import Decision, EdgeView, FixedRatePolicy, FreshDataPolicy, QuotaBacklogPolicy, make_policy


def view(**overrides) -> EdgeView:
    base = dict(
        now=0.0,
        connected=True,
        new_count=0,
        backlog_count=0,
        new_bytes=0,
        backlog_bytes=0,
        next_new_size=None,
        next_backlog_size=None,
        link_rate_bytes_per_sec=10_000,
    )
    base.update(overrides)
    return EdgeView(**base)


def test_burst_prefers_backlog_then_new():
    policy = make_policy("burst", 1000)
    assert policy.choose(view(backlog_count=1, new_count=1, next_backlog_size=100, next_new_size=100))[0] == Decision.BACKLOG
    assert policy.choose(view(new_count=1, next_new_size=100))[0] == Decision.NEW
    assert policy.choose(view())[0] == Decision.WAIT


def test_fixed_rate_cooldown_lets_new_data_use_the_link():
    policy = FixedRatePolicy(fixed_rate_bytes_per_sec=2_000)
    ready = view(now=0, backlog_count=1, new_count=1, next_backlog_size=1000, next_new_size=1000, link_rate_bytes_per_sec=10_000)
    assert policy.choose(ready)[0] == Decision.BACKLOG
    policy.on_transmission_started(Decision.BACKLOG, 1000, 0)
    # physical send takes 0.1s; target spacing is 0.5s
    during = view(now=0.1, backlog_count=1, new_count=1, next_backlog_size=1000, next_new_size=1000)
    decision, wait = policy.choose(during)
    assert decision == Decision.NEW
    assert policy.next_backlog_at == pytest.approx(0.5)
    waiting = view(now=0.1, backlog_count=1, next_backlog_size=1000)
    decision, wait = policy.choose(waiting)
    assert decision == Decision.WAIT
    assert wait == pytest.approx(0.4)


def test_fixed_rate_matching_the_link_has_no_extra_wait():
    policy = FixedRatePolicy(10_000)
    policy.on_transmission_started(Decision.BACKLOG, 1000, 1)
    assert policy.next_backlog_at == pytest.approx(1.1)
    decision, _ = policy.choose(view(now=1.1, backlog_count=1, next_backlog_size=1000, link_rate_bytes_per_sec=10_000))
    assert decision == Decision.BACKLOG


def test_quota_blocks_packet_larger_than_the_grant_and_still_sends_new():
    policy = QuotaBacklogPolicy("proportional", "P3")
    policy.set_quota(500, 1, 0)
    decision, _ = policy.choose(view(backlog_count=1, new_count=1, next_backlog_size=1000, next_new_size=100))
    assert decision == Decision.NEW
    policy.set_quota(1000, 2, 1)
    assert policy.choose(view(backlog_count=1, next_backlog_size=1000))[0] == Decision.BACKLOG
    policy.on_transmission_started(Decision.BACKLOG, 1000, 1)
    assert policy.quota_remaining == pytest.approx(0)
    assert policy.bytes_started_this_cycle == 1000


def test_negative_quota_is_rejected_and_reset_clears_state():
    policy = QuotaBacklogPolicy("equal", "P4")
    with pytest.raises(ValueError):
        policy.set_quota(-1, 0, 0)
    policy.set_quota(50, 3, 1)
    policy.reset()
    assert policy.quota_remaining == 0
    assert policy.cycle_id == -1
    pacing = FixedRatePolicy(100)
    pacing.on_transmission_started(Decision.BACKLOG, 100, 4)
    pacing.reset()
    assert pacing.next_backlog_at == 0


def test_fresh_policy_is_strict_new_first():
    policy = FreshDataPolicy()
    assert policy.choose(view(new_count=2, backlog_count=4, next_new_size=10, next_backlog_size=10))[0] == Decision.NEW
    assert policy.choose(view(backlog_count=1, next_backlog_size=10))[0] == Decision.BACKLOG


def test_proportional_and_equal_allocations_differ_when_backlog_is_skewed():
    requests = [
        AllocationRequest("edge-1", 10, 1000, True),
        AllocationRequest("edge-2", 10, 1000, True),
        AllocationRequest("edge-3", 10, 1000, True),
        AllocationRequest("edge-4", 100, 1000, True),
    ]
    proportional = allocate_quota(requests, 40, "proportional")
    equal = allocate_quota(requests, 40, "equal")
    assert proportional["edge-4"] > proportional["edge-1"]
    assert equal["edge-1"] == pytest.approx(equal["edge-4"])
    assert proportional["edge-4"] != pytest.approx(equal["edge-4"])


def test_allocation_never_goes_negative_and_respects_caps():
    requests = [
        AllocationRequest("edge-1", 0, 1000, True),
        AllocationRequest("edge-2", 100, 30, True),
        AllocationRequest("edge-3", 80, 1000, False),
    ]
    granted = allocate_quota(requests, 100, "proportional")
    assert granted["edge-1"] == 0
    assert granted["edge-3"] == 0
    assert 0 <= granted["edge-2"] <= 30
    assert allocate_quota(requests, 0, "equal")["edge-2"] == 0


def test_policy_names_do_not_change_link_rate_field():
    for name in ("burst", "fixed-rate", "proportional", "equal", "fresh"):
        policy = make_policy(name, 1234)
        policy.reset()
        assert policy.choose(view(link_rate_bytes_per_sec=999))[0] == Decision.WAIT
