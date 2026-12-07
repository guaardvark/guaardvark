"""backend/utils/outbound_policy.py: allow by default, any refusal wins."""

import pytest

from backend.utils import outbound_policy as op


@pytest.fixture(autouse=True)
def _clean():
    yield
    for name in op.registered_policies():
        op.unregister_outbound_policy(name)


def test_nothing_registered_allows():
    assert op.check_outbound("api.github.com", purpose="update-check").allowed


def test_a_policy_sees_the_request_and_can_refuse():
    seen = []

    def policy(request):
        seen.append(request)
        return "not on the allow list" if request.host == "github.com" else None

    op.register_outbound_policy("guard", policy)
    assert op.check_outbound("api.github.com", purpose="update-check").allowed
    decision = op.check_outbound("github.com", purpose="update-check")
    assert (decision.allowed, decision.policy, decision.reason) == (False, "guard", "not on the allow list")
    assert seen[0] == op.OutboundRequest(host="api.github.com", port=443, scheme="https", purpose="update-check")


def test_one_refusal_among_several_policies_wins():
    op.register_outbound_policy("a", lambda request: None)
    op.register_outbound_policy("b", lambda request: "no")
    assert not op.check_outbound("github.com").allowed


def test_a_policy_that_raises_refuses():
    op.register_outbound_policy("broken", lambda request: 1 / 0)
    decision = op.check_outbound("github.com")
    assert not decision.allowed and decision.policy == "broken"


def test_unregistering_restores_the_default():
    op.register_outbound_policy("guard", lambda request: "no")
    assert op.unregister_outbound_policy("guard")
    assert op.check_outbound("github.com").allowed


def test_a_policy_needs_a_name_and_a_callable():
    with pytest.raises(ValueError):
        op.register_outbound_policy("", lambda request: None)
    with pytest.raises(ValueError):
        op.register_outbound_policy("guard", None)
