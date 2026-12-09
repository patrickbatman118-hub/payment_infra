import uuid
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from app.core.exceptions import UserEmailAlreadyExists
from app.models import MerchantUser, AuditLog
from app.models.auth import User, Token
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select


async def get_user_by_email(email: str, db: AsyncSession) -> User | None:
    result = await db.execute(select(User).where(User.email == email))
    user = result.scalar_one_or_none()
    return user


async def create_user(user: User, db: AsyncSession) -> User:
    db.add(user)
    await db.commit()
    return user


async def create_token_record(token: Token, db: AsyncSession) -> Token:
    db.add(token)
    await db.commit()
    return token


async def get_token_by_jti(jti: str, db: AsyncSession) -> Token | None:
    result = await db.execute(select(Token).where(Token.jti == jti))
    token = result.scalar_one_or_none()
    return token


async def revoke_token_tree(token_id: uuid.UUID, revoked_by: uuid.UUID, reason: str, db: AsyncSession) -> int:
    result = await db.execute(
        text("""
             WITH RECURSIVE token_tree AS (SELECT id
                                           FROM tokens
                                           WHERE id = :token_id
                                           UNION ALL
                                           SELECT t.id
                                           FROM tokens t
                                                    JOIN token_tree tt ON t.parent_token_id = tt.id)
             UPDATE tokens
             SET is_revoked        = TRUE,
                 revoked_at        = NOW(),
                 revoked_by        = :revoked_by,
                 revocation_reason = :reason
             WHERE id IN (SELECT id FROM token_tree)
               AND is_revoked = FALSE RETURNING id
             """),
        {"token_id": str(token_id), "revoked_by": str(revoked_by), "reason": reason}
    )
    await db.commit()
    revoked_ids = result.scalars().all()
    return len(revoked_ids)


async def get_merchant_user_by_user_id(user_id: uuid.UUID, db: AsyncSession) -> MerchantUser | None:
    result = await db.execute(select(MerchantUser).where(MerchantUser.user_id == user_id))
    return result.scalar_one_or_none()
    # user is associated to only one merchant


async def create_audit_log(db: AsyncSession, log: AuditLog):
    db.add(log)
    await db.commit()


async def add_user(user: User, db: AsyncSession):
    try:
        db.add(user)
        await db.flush()
        return user
    except IntegrityError:
        await db.rollback()
        raise UserEmailAlreadyExists()


async def add_merchant_user(merchant_user: MerchantUser, db: AsyncSession):
    db.add(merchant_user)
    await db.flush()
    return merchant_user


async def add_audit_log(db: AsyncSession, log):
    db.add(log)
    await db.commit()

async def revoke_single_token(token_id: uuid.UUID, revoked_by: uuid.UUID, reason: str, db: AsyncSession) -> None:
    result = await db.execute(
        text("""
             UPDATE tokens
             SET is_revoked        = TRUE,
                 revoked_at        = NOW(),
                 revoked_by        = :revoked_by,
                 revocation_reason = :reason
             WHERE id = :token_id
               AND is_revoked = FALSE
             """),
        {"token_id": str(token_id), "revoked_by": str(revoked_by), "reason": reason},
    )
    await db.flush()


async def add_audit_log_flush(db: AsyncSession, log: AuditLog) -> AuditLog:
    db.add(log)
    await db.flush()
    return log


async def list_tokens_by_user_id(
    user_id: uuid.UUID,
    db: AsyncSession,
    include_revoked: bool = False,
    limit: int = 50,
    offset: int = 0,
) -> list[Token]:
    stmt = select(Token).where(Token.user_id == user_id)
    if not include_revoked:
        stmt = stmt.where(Token.is_revoked.is_(False))
    stmt = stmt.order_by(Token.created_at.desc()).limit(limit).offset(offset)
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def get_token_id_by_jti(jti: str, db: AsyncSession) -> Token | None:
    # reuse get_token_by_jti semantics; kept explicit for clarity
    result = await db.execute(select(Token).where(Token.jti == jti))
    return result.scalar_one_or_none()
