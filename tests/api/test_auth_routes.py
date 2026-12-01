import uuid
from datetime import datetime, timedelta, timezone

import pytest
from jose import jwt
from sqlalchemy import select

from app.auth.service import revoke_token
from app.auth.utils import decode_access_token
from app.core.config import settings
from app.models import Token


@pytest.mark.asyncio
async def test_login_ok_and_wrong_password_unknown_email_identical_401(api_client, seeded_env):
    user = seeded_env.users["merchant_admin"]

    ok_resp = await api_client.post(
        "/auth/login", json={"email": user.email, "password": seeded_env.password}
    )
    assert ok_resp.status_code == 200
    assert "access_token" in ok_resp.json()

    wrong_pw_resp = await api_client.post(
        "/auth/login", json={"email": user.email, "password": "WrongPassword123!"}
    )
    unknown_email_resp = await api_client.post(
        "/auth/login",
        json={"email": f"unknown_{uuid.uuid4().hex}@example.com", "password": seeded_env.password},
    )
    assert wrong_pw_resp.status_code == 401
    assert unknown_email_resp.status_code == 401
    assert wrong_pw_resp.json() == unknown_email_resp.json()


@pytest.mark.asyncio
async def test_auth_tokens_no_token_returns_401(api_client):
    resp = await api_client.post(
        "/auth/tokens",
        json={
            "requested_scopes": ["tokens:issue"],
            "token_type": "session",
            "expires_in_minutes": 10,
        },
    )
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_auth_tokens_garbage_token_returns_401(api_client):
    resp = await api_client.post(
        "/auth/tokens",
        headers={"Authorization": "Bearer not.a.valid.jwt"},
        json={
            "requested_scopes": ["tokens:issue"],
            "token_type": "session",
            "expires_in_minutes": 10,
        },
    )
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_auth_tokens_expired_token_returns_401(api_client, seeded_env):
    user = seeded_env.users["merchant_admin"]
    expired_jwt = jwt.encode(
        {
            "sub": str(user.id),
            "jti": str(uuid.uuid4()),
            "scopes": ["tokens:issue"],
            "merchant_id": str(seeded_env.merchant_f.id),
            "exp": datetime.now(timezone.utc) - timedelta(minutes=5),
            "type": "access",
            "iat": datetime.now(timezone.utc) - timedelta(minutes=35),
        },
        settings.secret_key,
        algorithm=settings.algorithm,
    )
    resp = await api_client.post(
        "/auth/tokens",
        headers={"Authorization": f"Bearer {expired_jwt}"},
        json={
            "requested_scopes": ["tokens:issue"],
            "token_type": "session",
            "expires_in_minutes": 10,
        },
    )
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_auth_tokens_revoked_token_returns_401(api_client, db_session, seeded_env, login_as):
    user = seeded_env.users["merchant_admin"]
    tok = await login_as(user.email, seeded_env.password)
    jti = decode_access_token(tok)["jti"]

    await revoke_token(db_session, jti, user.id, "test revoked api")

    resp = await api_client.post(
        "/auth/tokens",
        headers={"Authorization": f"Bearer {tok}"},
        json={
            "requested_scopes": ["tokens:issue"],
            "token_type": "session",
            "expires_in_minutes": 10,
        },
    )
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_auth_tokens_staff_returns_403_and_merchant_admin_returns_200(
    api_client, seeded_env, login_as
):
    staff_tok = await login_as(seeded_env.users["staff"].email, seeded_env.password)
    staff_resp = await api_client.post(
        "/auth/tokens",
        headers={"Authorization": f"Bearer {staff_tok}"},
        json={
            "requested_scopes": ["payments:read"],
            "token_type": "session",
            "expires_in_minutes": 10,
        },
    )
    assert staff_resp.status_code == 403

    admin_tok = await login_as(seeded_env.users["merchant_admin"].email, seeded_env.password)
    admin_resp = await api_client.post(
        "/auth/tokens",
        headers={"Authorization": f"Bearer {admin_tok}"},
        json={
            "requested_scopes": ["tokens:issue"],
            "token_type": "session",
            "expires_in_minutes": 10,
        },
    )
    assert admin_resp.status_code == 200


@pytest.mark.asyncio
async def test_revoking_parent_causes_child_to_get_401_on_next_request(
    api_client, db_session, seeded_env, login_as
):
    admin = seeded_env.users["merchant_admin"]
    parent_tok = await login_as(admin.email, seeded_env.password)
    parent_jti = decode_access_token(parent_tok)["jti"]

    child_resp = await api_client.post(
        "/auth/tokens",
        headers={"Authorization": f"Bearer {parent_tok}"},
        json={
            "requested_scopes": ["tokens:issue"],
            "token_type": "session",
            "expires_in_minutes": 10,
        },
    )
    assert child_resp.status_code == 200
    child_tok = child_resp.json()["access_token"]

    await revoke_token(db_session, parent_jti, admin.id, "parent compromised")

    next_resp = await api_client.post(
        "/auth/tokens",
        headers={"Authorization": f"Bearer {child_tok}"},
        json={
            "requested_scopes": ["tokens:issue"],
            "token_type": "session",
            "expires_in_minutes": 5,
        },
    )
    assert next_resp.status_code == 401
