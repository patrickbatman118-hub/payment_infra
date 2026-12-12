import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select, text

from app.auth.utils import decode_access_token
from app.models import AuditLog, Token


from contextlib import asynccontextmanager


def _enhance_fake_session(db_session):
    """Extend the in-memory fake session to support queries used by new auth features.
    Defined in-test (not in conftest) per task rules."""
    original_execute = db_session.execute

    @asynccontextmanager
    async def _begin():
        # mimic SQLAlchemy's session.begin() which commits/rolls back on exit
        try:
            yield db_session
            await db_session.commit()
        except Exception:
            raise

    db_session.begin = _begin

    async def patched_execute(stmt, params=None):
        # Handle raw SQL UPDATE for single-token revoke
        if isinstance(stmt, text.__class__):
            sql_text = stmt.text
        else:
            sql_text = None

        # Detect TextClause
        try:
            from sqlalchemy.sql.elements import TextClause
            is_text = isinstance(stmt, TextClause)
        except Exception:
            is_text = False

        if is_text:
            sql = stmt.text
            # single token revoke
            if "UPDATE tokens" in sql and "AND is_revoked = FALSE" in sql and "token_tree" not in sql:
                p = params or {}
                token_id = str(p.get("token_id"))
                revoked_by = str(p.get("revoked_by"))
                reason = p.get("reason")
                now = datetime.now(timezone.utc).isoformat()
                db_session.conn.execute(
                    """
                    UPDATE tokens
                    SET is_revoked = 1, revoked_at = ?, revoked_by = ?, revocation_reason = ?
                    WHERE id = ? AND is_revoked = 0
                    """,
                    (now, revoked_by, reason, token_id),
                )
                return type("R", (), {"rowcount": 1, "scalars": lambda self=None: type("S", (), {"all": lambda self=None: []})()})()

            # fallback to original for other text (including revoke_token_tree CTE)
            return await original_execute(stmt, params)

        # Handle select(Token) filtered by user_id (list tokens)
        try:
            compiled = stmt.compile()
            sql_str = str(compiled)
        except Exception:
            return await original_execute(stmt, params)

        if "FROM tokens" in sql_str and "WHERE tokens.user_id =" in sql_str:
            # extract params
            raw_params = []
            for v in compiled.params.values():
                if isinstance(v, (list, tuple)):
                    raw_params.extend(str(item) if isinstance(item, uuid.UUID) else item for item in v)
                elif isinstance(v, uuid.UUID):
                    raw_params.append(str(v))
                else:
                    raw_params.append(v)
            user_id = raw_params[0]
            has_revoked_filter = "tokens.is_revoked IS" in sql_str
            # parse limit/offset (last two numeric params typically)
            limit = 50
            offset = 0
            remaining = raw_params[1:]
            if len(remaining) == 2:
                limit, offset = int(remaining[0]), int(remaining[1])
            elif len(remaining) == 1:
                limit = int(remaining[0])

            if has_revoked_filter:
                cur = db_session.conn.execute(
                    "SELECT * FROM tokens WHERE user_id = ? AND is_revoked = 0 ORDER BY created_at DESC LIMIT ? OFFSET ?",
                    (user_id, limit, offset),
                )
            else:
                cur = db_session.conn.execute(
                    "SELECT * FROM tokens WHERE user_id = ? ORDER BY created_at DESC LIMIT ? OFFSET ?",
                    (user_id, limit, offset),
                )
            rows = [db_session._row_to_token(r) for r in cur.fetchall()]
            return type("FR", (), {
                "scalars": lambda self=None: type("FS", (), {"all": lambda self=None: rows})(),
                "all": lambda self=None: rows,
                "scalar_one_or_none": lambda self=None: rows[0] if rows else None,
            })()

        # Handle select(Token.jti, Token.id).where(Token.id.in_(...)) for parent jti resolution
        if "FROM tokens" in sql_str and "tokens.id IN" in sql_str and "tokens.jti" in sql_str:
            raw_params = []
            for v in compiled.params.values():
                if isinstance(v, (list, tuple)):
                    raw_params.extend(str(item) if isinstance(item, uuid.UUID) else item for item in v)
                elif isinstance(v, uuid.UUID):
                    raw_params.append(str(v))
                else:
                    raw_params.append(v)
            if raw_params:
                placeholders = ",".join("?" for _ in raw_params)
                cur = db_session.conn.execute(
                    f"SELECT jti, id FROM tokens WHERE id IN ({placeholders})", raw_params
                )
                rows = [(r["jti"], uuid.UUID(r["id"])) for r in cur.fetchall()]
                return type("RR", (), {"all": lambda self=None: rows})()
            return type("RR", (), {"all": lambda self=None: []})()

        return await original_execute(stmt, params)

    db_session.execute = patched_execute
    return db_session


@pytest.fixture
def enhanced_db(db_session):
    return _enhance_fake_session(db_session)


@pytest.mark.asyncio
async def test_logout_revokes_only_current_token(api_client, enhanced_db, seeded_env, login_as):
    user = seeded_env.users["merchant_admin"]
    tok1 = await login_as(user.email, seeded_env.password)
    tok2 = await login_as(user.email, seeded_env.password)
    jti1 = decode_access_token(tok1)["jti"]
    jti2 = decode_access_token(tok2)["jti"]

    # tok1 works before logout
    me_before = await api_client.get("/auth/me", headers={"Authorization": f"Bearer {tok1}"})
    assert me_before.status_code == 200

    # logout tok1
    resp = await api_client.post("/auth/logout", headers={"Authorization": f"Bearer {tok1}"})
    assert resp.status_code == 200
    assert resp.json() == {"message": "logged out"}

    # tok1 now rejected
    me_after = await api_client.get("/auth/me", headers={"Authorization": f"Bearer {tok1}"})
    assert me_after.status_code == 401

    # tok2 (other token of same user) still works
    me_other = await api_client.get("/auth/me", headers={"Authorization": f"Bearer {tok2}"})
    assert me_other.status_code == 200
    assert me_other.json()["jti"] == jti2


@pytest.mark.asyncio
async def test_logout_does_not_revoke_child_api_key(api_client, enhanced_db, seeded_env, login_as):
    admin = seeded_env.users["merchant_admin"]
    parent_tok = await login_as(admin.email, seeded_env.password)

    # issue a child api_key
    child_resp = await api_client.post(
        "/auth/tokens",
        headers={"Authorization": f"Bearer {parent_tok}"},
        json={
            "requested_scopes": ["payments:read"],
            "token_type": "api_key",
            "name": "test-key",
            "expires_in_minutes": 60,
        },
    )
    assert child_resp.status_code == 200
    child_tok = child_resp.json()["access_token"]

    # logout parent
    logout_resp = await api_client.post("/auth/logout", headers={"Authorization": f"Bearer {parent_tok}"})
    assert logout_resp.status_code == 200

    # child api_key still works
    me_child = await api_client.get("/auth/me", headers={"Authorization": f"Bearer {child_tok}"})
    assert me_child.status_code == 200
    assert me_child.json()["token_type"] == "api_key"


@pytest.mark.asyncio
async def test_logout_writes_audit_log(api_client, enhanced_db, db_session, seeded_env, login_as):
    user = seeded_env.users["merchant_admin"]
    tok = await login_as(user.email, seeded_env.password)
    jti = decode_access_token(tok)["jti"]

    resp = await api_client.post("/auth/logout", headers={"Authorization": f"Bearer {tok}"})
    assert resp.status_code == 200

    res = await db_session.execute(select(AuditLog).where(AuditLog.token_jti == jti))
    logs = res.scalars().all()
    logout_logs = [l for l in logs if l.action == "token_logout"]
    assert len(logout_logs) == 1
    log = logout_logs[0]
    assert log.policy_decision == "allowed"
    assert log.entity_type == "token"
    assert str(log.actor_id) == str(user.id)


@pytest.mark.asyncio
async def test_list_tokens_only_callers_tokens_and_no_raw_jwt(api_client, enhanced_db, seeded_env, login_as):
    admin = seeded_env.users["merchant_admin"]
    staff = seeded_env.users["staff"]
    admin_tok = await login_as(admin.email, seeded_env.password)
    staff_tok = await login_as(staff.email, seeded_env.password)

    resp = await api_client.get("/auth/tokens", headers={"Authorization": f"Bearer {admin_tok}"})
    assert resp.status_code == 200
    data = resp.json()
    assert "tokens" in data
    assert len(data["tokens"]) >= 1
    # no raw JWT field
    for t in data["tokens"]:
        assert "access_token" not in t
        assert "token" not in t
        assert "raw_jwt" not in t
        assert "jwt" not in t
        # required fields present
        assert "jti" in t
        assert "token_type" in t
        assert "scopes" in t
        assert "merchant_id" in t
        assert "parent_jti" in t
        assert "created_at" in t
        assert "expires_at" in t
        assert "is_revoked" in t

    # ensure none of staff's tokens show up
    staff_jti = decode_access_token(staff_tok)["jti"]
    admin_jtis = {t["jti"] for t in data["tokens"]}
    assert staff_jti not in admin_jtis


@pytest.mark.asyncio
async def test_list_tokens_hides_revoked_by_default(api_client, enhanced_db, seeded_env, login_as):
    user = seeded_env.users["merchant_admin"]
    tok1 = await login_as(user.email, seeded_env.password)
    tok2 = await login_as(user.email, seeded_env.password)
    jti1 = decode_access_token(tok1)["jti"]

    # revoke tok1 via logout
    r = await api_client.post("/auth/logout", headers={"Authorization": f"Bearer {tok1}"})
    assert r.status_code == 200

    # list with tok2 (still active)
    resp = await api_client.get("/auth/tokens", headers={"Authorization": f"Bearer {tok2}"})
    assert resp.status_code == 200
    jtis = {t["jti"] for t in resp.json()["tokens"]}
    assert jti1 not in jtis

    # include_revoked=true shows it
    resp2 = await api_client.get(
        "/auth/tokens?include_revoked=true", headers={"Authorization": f"Bearer {tok2}"}
    )
    assert resp2.status_code == 200
    jtis2 = {t["jti"] for t in resp2.json()["tokens"]}
    assert jti1 in jtis2


@pytest.mark.asyncio
async def test_list_tokens_limit_capped(api_client, enhanced_db, seeded_env, login_as):
    user = seeded_env.users["merchant_admin"]
    tok = await login_as(user.email, seeded_env.password)
    # request over max; endpoint should cap to 100 (Query le=100 will reject >100 with 422)
    resp = await api_client.get("/auth/tokens?limit=101", headers={"Authorization": f"Bearer {tok}"})
    assert resp.status_code == 422
    # within bounds works
    resp2 = await api_client.get("/auth/tokens?limit=100", headers={"Authorization": f"Bearer {tok}"})
    assert resp2.status_code == 200


@pytest.mark.asyncio
async def test_me_matches_token(api_client, enhanced_db, seeded_env, login_as):
    user = seeded_env.users["merchant_admin"]
    tok = await login_as(user.email, seeded_env.password)
    payload = decode_access_token(tok)

    resp = await api_client.get("/auth/me", headers={"Authorization": f"Bearer {tok}"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["user_id"] == str(user.id)
    assert body["jti"] == payload["jti"]
    assert body["scopes"] == payload["scopes"]
    assert body["token_type"] == "session"
    assert body["is_platform"] is False
    assert body["merchant_id"] == str(seeded_env.merchant_f.id)
