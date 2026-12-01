import uuid

import pytest
from sqlalchemy import select

from app.auth.scopes import MERCHANT_ROLE_SCOPES, PLATFORM_ROLE_SCOPES
from app.auth.service import login
from app.auth.utils import decode_access_token
from app.core.exceptions import InvalidCredentials, UserHasNoRole
from app.models import Token


@pytest.mark.asyncio
async def test_login_merchant_user_success(db_session, seeded_env):
    user = seeded_env.users["merchant_admin"]
    jwt_token = await login(db_session, user.email, seeded_env.password)
    assert jwt_token.access_token

    claims = decode_access_token(jwt_token.access_token)
    assert "jti" in claims
    assert "role" not in claims

    res = await db_session.execute(select(Token).where(Token.jti == claims["jti"]))
    row = res.scalar_one()
    assert row.user_id == user.id
    assert row.merchant_id == seeded_env.merchant_f.id
    assert row.scopes == MERCHANT_ROLE_SCOPES["merchant_admin"]
    assert row.token_type == "session"
    assert row.parent_token_id is None


@pytest.mark.asyncio
async def test_login_platform_user_merchant_id_null(db_session, seeded_env):
    user = seeded_env.users["platform_settlement"]
    jwt_token = await login(db_session, user.email, seeded_env.password)
    claims = decode_access_token(jwt_token.access_token)

    res = await db_session.execute(select(Token).where(Token.jti == claims["jti"]))
    row = res.scalar_one()
    assert row.merchant_id is None
    assert row.scopes == PLATFORM_ROLE_SCOPES["platform_settlement"]


@pytest.mark.asyncio
async def test_login_wrong_password_and_unknown_email_same_exception(db_session, seeded_env):
    user = seeded_env.users["staff"]
    with pytest.raises(InvalidCredentials):
        await login(db_session, user.email, "WrongPassword123!")

    with pytest.raises(InvalidCredentials):
        await login(db_session, f"nobody_{uuid.uuid4().hex}@example.com", seeded_env.password)


@pytest.mark.asyncio
async def test_login_deactivated_user_rejected(db_session, seeded_env):
    user = seeded_env.users["inactive_user"]
    with pytest.raises(InvalidCredentials):
        await login(db_session, user.email, seeded_env.password)


@pytest.mark.asyncio
async def test_login_deactivated_membership_rejected(db_session, seeded_env):
    user = seeded_env.users["inactive_membership_user"]
    with pytest.raises(InvalidCredentials):
        await login(db_session, user.email, seeded_env.password)


@pytest.mark.asyncio
async def test_login_user_with_no_role_raises(db_session, seeded_env):
    user = seeded_env.users["no_role"]
    with pytest.raises(UserHasNoRole):
        await login(db_session, user.email, seeded_env.password)
