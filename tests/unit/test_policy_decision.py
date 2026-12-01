import uuid

from app.auth.policy import Actor, actor_type, decision


def _make_actor(
    *,
    merchant_id: uuid.UUID | None = None,
    scopes: list[str] | None = None,
    token_type: str = "session",
    is_platform: bool = False,
) -> Actor:
    return Actor(
        user_id=uuid.uuid4(),
        merchant_id=merchant_id,
        scopes=scopes or [],
        jti=str(uuid.uuid4()),
        token_type=token_type,
        is_platform=is_platform,
    )


class TestPolicyDecision:
    def test_merchant_actor_own_resource_allowed(self):
        m_id = uuid.uuid4()
        actor = _make_actor(merchant_id=m_id, scopes=["payments:read"])
        assert decision(actor, "payments:read", m_id) == (True, "owner")

    def test_merchant_actor_other_merchant_denied_not_owner(self):
        m_f = uuid.uuid4()
        m_z = uuid.uuid4()
        actor = _make_actor(merchant_id=m_f, scopes=["payments:read"])
        allowed, reason = decision(actor, "payments:read", m_z)
        assert allowed is False
        assert reason == "not_owner"

    def test_missing_scope_checked_before_ownership(self):
        m_f = uuid.uuid4()
        m_z = uuid.uuid4()
        actor = _make_actor(merchant_id=m_f, scopes=["refunds:read"])
        # Even though merchant differs (not_owner), missing_scope must be returned first
        allowed, reason = decision(actor, "payments:read", m_z)
        assert allowed is False
        assert reason == "missing_scope"

    def test_wildcard_scope_allows_specific_action(self):
        m_id = uuid.uuid4()
        actor = _make_actor(merchant_id=m_id, scopes=["payments:*"])
        allowed, reason = decision(actor, "payments:initiate", m_id)
        assert allowed is True
        assert reason == "owner"

    def test_platform_actor_with_scope_any_merchant_allowed(self):
        actor = _make_actor(merchant_id=None, scopes=["payments:read"], is_platform=True)
        allowed, reason = decision(actor, "payments:read", uuid.uuid4())
        assert allowed is True
        assert reason == "platform"

    def test_platform_actor_without_scope_denied(self):
        actor = _make_actor(merchant_id=None, scopes=["settlements:*"], is_platform=True)
        allowed, reason = decision(actor, "payments:read", uuid.uuid4())
        assert allowed is False
        assert reason == "missing_scope"

    def test_merchant_actor_missing_resource_merchant_id(self):
        actor = _make_actor(merchant_id=uuid.uuid4(), scopes=["payments:read"])
        allowed, reason = decision(actor, "payments:read", None)
        assert allowed is False
        assert "missing_resource" in reason


class TestActorType:
    def test_actor_type_variants(self):
        api_actor = _make_actor(merchant_id=uuid.uuid4(), token_type="api_key", is_platform=False)
        platform_actor = _make_actor(merchant_id=None, token_type="session", is_platform=True)
        merchant_actor = _make_actor(merchant_id=uuid.uuid4(), token_type="session", is_platform=False)

        assert actor_type(api_actor) == "api_key"
        assert actor_type(platform_actor) == "platform_user"
        assert actor_type(merchant_actor) == "merchant_user"
