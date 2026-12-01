import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.auth.service import issue_child_token
from app.auth.utils import decode_access_token
from app.core.exceptions import (
    InvalidExpiry,
    InvalidParentToken,
    InvalidScope,
    InvalidTokenName,
    NonDelegableScope,
    ScopeEscalation,
    TokenExpired,
    TokenNotFound,
    TokenRevoked,
)
from app.models import Token


async def _create_parent_token(
    db_session,
    user_id: uuid.UUID,
    merchant_id: uuid.UUID | None,
    scopes: list[str],
    *,
    token_type: str = "session",
    name: str | None = None,
    is_revoked: bool = False,
    expires_delta: timedelta = timedelta(minutes=60),
) -> Token:
    tok = Token(
        jti=str(uuid.uuid4()),
        user_id=user_id,
        merchant_id=merchant_id,
        parent_token_id=None,
        scopes=scopes,
        token_type=token_type,
        name=name,
        is_revoked=is_revoked,
        expires_at=datetime.now(timezone.utc) + expires_delta,
    )
    db_session.add(tok)
    await db_session.commit()
    return tok


@pytest.mark.asyncio
async def test_issue_child_success_copies_parent_fields(db_session, seeded_env):
    user = seeded_env.users["merchant_admin"]
    parent = await _create_parent_token(
        db_session, user.id, seeded_env.merchant_f.id, ["payments:*"]
    )

    child_jwt = await issue_child_token(
        db_session, parent.jti, ["payments:read"], "session", None, 15
    )
    claims = decode_access_token(child_jwt.access_token)
    res = await db_session.execute(select(Token).where(Token.jti == claims["jti"]))
    child = res.scalar_one()

    assert child.parent_token_id == parent.id
    assert child.merchant_id == parent.merchant_id
    assert child.user_id == parent.user_id
    assert child.scopes == ["payments:read"]


@pytest.mark.asyncio
async def test_issue_child_escalation_read_to_wildcard(db_session, seeded_env):
    user = seeded_env.users["staff"]
    parent = await _create_parent_token(
        db_session, user.id, seeded_env.merchant_f.id, ["payments:read"]
    )
    with pytest.raises(ScopeEscalation):
        await issue_child_token(db_session, parent.jti, ["payments:*"], "session", None, 10)


@pytest.mark.asyncio
async def test_issue_child_escalation_resource_to_global_wildcard(db_session, seeded_env):
    user = seeded_env.users["merchant_admin"]
    parent = await _create_parent_token(
        db_session, user.id, seeded_env.merchant_f.id, ["payments:*"]
    )
    with pytest.raises(ScopeEscalation):
        await issue_child_token(db_session, parent.jti, ["*"], "session", None, 10)


@pytest.mark.asyncio
async def test_issue_child_from_api_key_parent_rejected(db_session, seeded_env):
    user = seeded_env.users["merchant_admin"]
    parent = await _create_parent_token(
        db_session,
        user.id,
        seeded_env.merchant_f.id,
        ["payments:*"],
        token_type="api_key",
        name="parent-key",
    )
    with pytest.raises(InvalidParentToken):
        await issue_child_token(db_session, parent.jti, ["payments:read"], "session", None, 10)


@pytest.mark.asyncio
@pytest.mark.parametrize("scope", ["tokens:issue", "users:invite"])
async def test_api_key_non_delegable_scopes_rejected(db_session, seeded_env, scope):
    user = seeded_env.users["merchant_admin"]
    parent = await _create_parent_token(
        db_session, user.id, seeded_env.merchant_f.id, ["tokens:issue", "users:invite"]
    )
    with pytest.raises(NonDelegableScope):
        await issue_child_token(db_session, parent.jti, [scope], "api_key", "my-key", 60)


@pytest.mark.asyncio
async def test_api_key_without_name_raises_clean_error(db_session, seeded_env):
    user = seeded_env.users["merchant_admin"]
    parent = await _create_parent_token(
        db_session, user.id, seeded_env.merchant_f.id, ["payments:read"]
    )
    with pytest.raises(InvalidTokenName):
        await issue_child_token(db_session, parent.jti, ["payments:read"], "api_key", None, 60)


@pytest.mark.asyncio
async def test_api_key_expiry_beyond_365_days_rejected_and_exact_365_allowed(db_session, seeded_env):
    user = seeded_env.users["merchant_admin"]
    parent = await _create_parent_token(
        db_session, user.id, seeded_env.merchant_f.id, ["payments:read"]
    )

    with pytest.raises(InvalidExpiry):
        await issue_child_token(
            db_session, parent.jti, ["payments:read"], "api_key", "too-long", 365 * 24 * 60 + 1
        )

    ok_jwt = await issue_child_token(
        db_session, parent.jti, ["payments:read"], "api_key", "exact-365", 365 * 24 * 60
    )
    assert ok_jwt.access_token


@pytest.mark.asyncio
async def test_session_child_expiry_beyond_parent_rejected(db_session, seeded_env):
    user = seeded_env.users["merchant_admin"]
    parent = await _create_parent_token(
        db_session,
        user.id,
        seeded_env.merchant_f.id,
        ["payments:read"],
        expires_delta=timedelta(minutes=15),
    )
    with pytest.raises(InvalidExpiry):
        await issue_child_token(db_session, parent.jti, ["payments:read"], "session", None, 60)


@pytest.mark.asyncio
async def test_revoked_expired_unknown_parent(db_session, seeded_env):
    user = seeded_env.users["merchant_admin"]
    revoked = await _create_parent_token(
        db_session, user.id, seeded_env.merchant_f.id, ["payments:read"], is_revoked=True
    )
    expired = await _create_parent_token(
        db_session,
        user.id,
        seeded_env.merchant_f.id,
        ["payments:read"],
        expires_delta=timedelta(minutes=-5),
    )

    with pytest.raises(TokenRevoked):
        await issue_child_token(db_session, revoked.jti, ["payments:read"], "session", None, 10)

    with pytest.raises(TokenExpired):
        await issue_child_token(db_session, expired.jti, ["payments:read"], "session", None, 10)

    with pytest.raises(TokenNotFound):
        await issue_child_token(db_session, str(uuid.uuid4()), ["payments:read"], "session", None, 10)


@pytest.mark.asyncio
async def test_empty_and_malformed_scopes_rejected(db_session, seeded_env):
    user = seeded_env.users["merchant_admin"]
    parent = await _create_parent_token(
        db_session, user.id, seeded_env.merchant_f.id, ["payments:*"]
    )
    with pytest.raises(InvalidScope):
        await issue_child_token(db_session, parent.jti, [], "session", None, 10)

    with pytest.raises(InvalidScope):
        await issue_child_token(db_session, parent.jti, ["bad_scope"], "session", None, 10)


@pytest.mark.asyncio
async def test_unknown_token_type_raises_clean_error_not_unbound_local(db_session, seeded_env):
    user = seeded_env.users["merchant_admin"]
    parent = await _create_parent_token(
        db_session, user.id, seeded_env.merchant_f.id, ["payments:*"]
    )
    try:
        await issue_child_token(
            db_session, parent.jti, ["payments:read"], "unknown_type", None, 10
        )
        pytest.fail("Expected a clean validation/auth error for unknown token_type")
    except UnboundLocalError as exc:
        pytest.fail(f"Raised UnboundLocalError instead of a clean error: {exc}")
    except Exception:
        pass


@pytest.mark.asyncio
async def test_child_cannot_have_different_merchant_id_than_parent(db_session, seeded_env):
    user = seeded_env.users["merchant_admin"]
    parent = await _create_parent_token(
        db_session, user.id, seeded_env.merchant_f.id, ["payments:*"]
    )
    child_jwt = await issue_child_token(
        db_session, parent.jti, ["payments:read"], "session", None, 10
    )
    claims = decode_access_token(child_jwt.access_token)
    res = await db_session.execute(select(Token).where(Token.jti == claims["jti"]))
    child = res.scalar_one()
    assert child.merchant_id == parent.merchant_id
    assert child.merchant_id != seeded_env.merchant_z.id
