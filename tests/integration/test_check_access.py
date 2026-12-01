import uuid

import pytest
from sqlalchemy import select

from app.auth.policy import Actor
from app.auth.service import check_access
from app.core.exceptions import MissingResourceContext, PermissionDenied, ResourceNotFound
from app.models import AuditLog


def _actor_for(
    user_id: uuid.UUID,
    merchant_id: uuid.UUID | None,
    scopes: list[str],
    *,
    token_type: str = "session",
    is_platform: bool = False,
) -> Actor:
    return Actor(
        user_id=user_id,
        merchant_id=merchant_id,
        scopes=scopes,
        jti=f"jti-{uuid.uuid4()}",
        token_type=token_type,
        is_platform=is_platform,
    )


@pytest.mark.asyncio
async def test_check_access_own_resource_allowed_and_audit_logged(db_session, seeded_env):
    user = seeded_env.users["staff"]
    actor = _actor_for(user.id, seeded_env.merchant_f.id, ["payments:read"])
    entity_id = uuid.uuid4()

    returned = await check_access(
        db_session, actor, "payments:read", seeded_env.merchant_f.id, "payment", entity_id
    )
    assert returned == actor

    res = await db_session.execute(select(AuditLog).where(AuditLog.token_jti == actor.jti))
    log = res.scalar_one()
    assert log.policy_decision == "allowed"
    assert log.policy_reason == "owner"
    assert log.actor_id == actor.user_id
    assert log.actor_type == "merchant_user"
    assert log.token_jti == actor.jti
    assert log.entity_type == "payment"
    assert log.entity_id == entity_id


@pytest.mark.asyncio
async def test_check_access_other_merchant_raises_404_and_logs_not_owner(db_session, seeded_env):
    user = seeded_env.users["staff"]
    actor = _actor_for(user.id, seeded_env.merchant_f.id, ["payments:read"])
    entity_id = uuid.uuid4()

    with pytest.raises(ResourceNotFound):
        await check_access(
            db_session, actor, "payments:read", seeded_env.merchant_z.id, "payment", entity_id
        )

    res = await db_session.execute(select(AuditLog).where(AuditLog.token_jti == actor.jti))
    log = res.scalar_one()
    assert log.policy_decision == "denied"
    assert log.policy_reason == "not_owner"


@pytest.mark.asyncio
async def test_check_access_missing_scope_raises_and_denial_audit_survives(db_session, seeded_env):
    user = seeded_env.users["staff"]
    actor = _actor_for(user.id, seeded_env.merchant_f.id, ["payments:read"])
    entity_id = uuid.uuid4()

    with pytest.raises(PermissionDenied):
        await check_access(
            db_session, actor, "refunds:write", seeded_env.merchant_f.id, "refund", entity_id
        )

    res = await db_session.execute(select(AuditLog).where(AuditLog.token_jti == actor.jti))
    log = res.scalar_one()
    assert log.policy_decision == "denied"
    assert log.policy_reason == "missing_scope"


@pytest.mark.asyncio
async def test_check_access_missing_resource_merchant_id_raises(db_session, seeded_env):
    user = seeded_env.users["staff"]
    actor = _actor_for(user.id, seeded_env.merchant_f.id, ["payments:read"])
    entity_id = uuid.uuid4()

    with pytest.raises(MissingResourceContext):
        await check_access(db_session, actor, "payments:read", None, "payment", entity_id)

    res = await db_session.execute(select(AuditLog).where(AuditLog.token_jti == actor.jti))
    log = res.scalar_one()
    assert log.policy_decision == "denied"
    assert log.policy_reason == "missing_resource_merchant_id"


@pytest.mark.asyncio
async def test_check_access_platform_actor_crosses_merchants(db_session, seeded_env):
    user = seeded_env.users["platform_support"]
    actor = _actor_for(user.id, None, ["payments:read"], is_platform=True)
    entity_id = uuid.uuid4()

    returned = await check_access(
        db_session, actor, "payments:read", seeded_env.merchant_z.id, "payment", entity_id
    )
    assert returned == actor

    res = await db_session.execute(select(AuditLog).where(AuditLog.token_jti == actor.jti))
    log = res.scalar_one()
    assert log.policy_decision == "allowed"
    assert log.policy_reason == "platform"
    assert log.actor_type == "platform_user"
