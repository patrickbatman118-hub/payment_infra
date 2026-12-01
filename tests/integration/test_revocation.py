import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.auth.service import revoke_token
from app.core.exceptions import TokenAlreadyRevoked, TokenNotFound
from app.models import Token


def _make_db_token(
    user_id: uuid.UUID,
    merchant_id: uuid.UUID | None,
    *,
    parent_token_id: uuid.UUID | None = None,
    is_revoked: bool = False,
    revoked_at: datetime | None = None,
    revoked_by: uuid.UUID | None = None,
    revocation_reason: str | None = None,
) -> Token:
    return Token(
        id=uuid.uuid4(),
        jti=str(uuid.uuid4()),
        user_id=user_id,
        merchant_id=merchant_id,
        parent_token_id=parent_token_id,
        scopes=["payments:read"],
        token_type="session",
        is_revoked=is_revoked,
        revoked_at=revoked_at,
        revoked_by=revoked_by,
        revocation_reason=revocation_reason,
        expires_at=datetime.now(timezone.utc) + timedelta(minutes=60),
    )


@pytest.mark.asyncio
async def test_revoke_parent_cascades_3_levels_and_leaves_siblings_untouched(db_session, seeded_env):
    user = seeded_env.users["merchant_admin"]
    other_user = seeded_env.users["staff"]
    m_f = seeded_env.merchant_f.id

    root_a = _make_db_token(user.id, m_f)
    child_a1 = _make_db_token(user.id, m_f, parent_token_id=root_a.id)
    child_a2 = _make_db_token(user.id, m_f, parent_token_id=root_a.id)
    grandchild_a1 = _make_db_token(user.id, m_f, parent_token_id=child_a1.id)

    unrelated_root = _make_db_token(other_user.id, m_f)
    unrelated_child = _make_db_token(other_user.id, m_f, parent_token_id=unrelated_root.id)

    db_session.add_all([root_a, child_a1, child_a2, grandchild_a1, unrelated_root, unrelated_child])
    await db_session.commit()

    count = await revoke_token(db_session, root_a.jti, user.id, "compromised")
    assert count == 4
    db_session.expire_all()

    res = await db_session.execute(
        select(Token).where(
            Token.id.in_([root_a.id, child_a1.id, child_a2.id, grandchild_a1.id, unrelated_root.id, unrelated_child.id])
        )
    )
    rows = {r.id: r for r in res.scalars().all()}

    for tid in (root_a.id, child_a1.id, child_a2.id, grandchild_a1.id):
        assert rows[tid].is_revoked is True
        assert rows[tid].revocation_reason == "compromised"

    assert rows[unrelated_root.id].is_revoked is False
    assert rows[unrelated_child.id].is_revoked is False


@pytest.mark.asyncio
async def test_revoke_sibling_does_not_affect_other_sibling(db_session, seeded_env):
    user = seeded_env.users["merchant_admin"]
    m_f = seeded_env.merchant_f.id

    root = _make_db_token(user.id, m_f)
    sib1 = _make_db_token(user.id, m_f, parent_token_id=root.id)
    sib2 = _make_db_token(user.id, m_f, parent_token_id=root.id)
    db_session.add_all([root, sib1, sib2])
    await db_session.commit()

    count = await revoke_token(db_session, sib1.jti, user.id, "revoke sib1")
    assert count == 1
    db_session.expire_all()

    res = await db_session.execute(select(Token).where(Token.id.in_([root.id, sib1.id, sib2.id])))
    rows = {r.id: r for r in res.scalars().all()}
    assert rows[sib1.id].is_revoked is True
    assert rows[root.id].is_revoked is False
    assert rows[sib2.id].is_revoked is False


@pytest.mark.asyncio
async def test_already_revoked_descendant_keeps_original_metadata_and_excluded_from_count(db_session, seeded_env):
    user = seeded_env.users["merchant_admin"]
    original_revoker = seeded_env.users["platform_admin"]
    m_f = seeded_env.merchant_f.id
    original_time = datetime.now(timezone.utc) - timedelta(minutes=10)

    root = _make_db_token(user.id, m_f)
    already_revoked_child = _make_db_token(
        user.id,
        m_f,
        parent_token_id=root.id,
        is_revoked=True,
        revoked_at=original_time,
        revoked_by=original_revoker.id,
        revocation_reason="earlier reason",
    )
    active_grandchild = _make_db_token(user.id, m_f, parent_token_id=already_revoked_child.id)
    db_session.add_all([root, already_revoked_child, active_grandchild])
    await db_session.commit()

    count = await revoke_token(db_session, root.jti, user.id, "new cascade")
    # Only root and active_grandchild are newly revoked (2, not 3)
    assert count == 2

    res = await db_session.execute(select(Token).where(Token.id == already_revoked_child.id))
    child_row = res.scalar_one()
    assert child_row.is_revoked is True
    assert child_row.revoked_at == original_time
    assert child_row.revoked_by == original_revoker.id
    assert child_row.revocation_reason == "earlier reason"


@pytest.mark.asyncio
async def test_revoke_already_revoked_token_raises(db_session, seeded_env):
    user = seeded_env.users["merchant_admin"]
    tok = _make_db_token(
        user.id,
        seeded_env.merchant_f.id,
        is_revoked=True,
        revoked_at=datetime.now(timezone.utc),
        revoked_by=user.id,
        revocation_reason="done",
    )
    db_session.add(tok)
    await db_session.commit()

    with pytest.raises(TokenAlreadyRevoked):
        await revoke_token(db_session, tok.jti, user.id, "again")


@pytest.mark.asyncio
async def test_revoke_unknown_jti_raises_token_not_found(db_session, seeded_env):
    user = seeded_env.users["merchant_admin"]
    with pytest.raises(TokenNotFound):
        await revoke_token(db_session, str(uuid.uuid4()), user.id, "missing")
