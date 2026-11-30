import uuid
from datetime import datetime, timezone, timedelta
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.functions import user

from app.auth import scopes
from app.core.logging import logger
from app.auth.repository import get_user_by_email, create_token_record, create_user, get_token_by_jti, \
    revoke_token_tree, get_merchant_user_by_user_id
from app.core.exceptions import UserEmailAlreadyExists, UserNotFound, InvalidCredentials, TokenNotFound, \
    TokenAlreadyRevoked, InvalidScope, InvalidExpiry, InvalidParentToken, TokenExpired, TokenRevoked, ScopeEscalation, \
    NonDelegableScope, InvalidTokenName
from app.auth.utils import hash_password, create_access_token, verify_password
from app.models.auth import User, Token
from app.core.config import settings
from app.auth.scopes import build_scopes, is_valid_scope, is_subset, NON_DELEGABLE_FOR_KEYS, API_KEY_DEFAULT_DAYS, \
    API_KEY_MAX_DAYS


async def register_user(db: AsyncSession, email: str, password: str, name: str | None,
                        phone_number: str | None) -> User | None:
    user = await get_user_by_email(email, db)
    if user:
        logger.warning(f"User with email {email} already exists")
        raise UserEmailAlreadyExists(email)
    hashed_pass = hash_password(password)
    user = User(
        email=email,
        password_hash=hashed_pass,
        name=name,
        phone=phone_number
    )
    user = await create_user(user, db)
    logger.info(f"Created new user with email {email}")
    return user


async def login(db: AsyncSession, email: str, password: str):
    user = await get_user_by_email(email, db)
    if not user or not user.is_active or not verify_password(password, user.password_hash):
        logger.warning(f"Invalid credentials")
        raise InvalidCredentials()
    jti = str(uuid.uuid4())
    merchant_user = await get_merchant_user_by_user_id(user.id, db)
    scopes = build_scopes(user.platform_role, merchant_user.role if merchant_user else None)
    token = Token(jti=jti,
                  user_id=user.id,
                  merchant_id=merchant_user.merchant_id if merchant_user else None,
                  parent_token_id=None,
                  scopes=scopes,
                  token_type='session',
                  expires_at=datetime.now(timezone.utc) + timedelta(minutes=settings.access_token_expire_minutes)
                  )
    token = await create_token_record(token, db)
    jwt = create_access_token(user.id, jti, token.scopes, token.merchant_id)
    logger.info(f'jwt created for user with email {user.id}, jti: {jti}')
    return jwt


async def revoke_token(db: AsyncSession, jti: str, revoked_by: uuid.UUID, reason: str) -> int:
    token = await get_token_by_jti(jti, db)
    if not token:
        logger.warning(f"Token with jti {jti} does not exist")
        raise TokenNotFound(jti)
    if token.is_revoked:
        logger.warning(f"Token with jti {jti} already revoked")
        raise TokenAlreadyRevoked(jti)
    revoked_tkns = await revoke_token_tree(token.id, revoked_by, reason, db)
    logger.info(f'revoked {revoked_tkns} tokens with jti {jti}')
    return revoked_tkns


async def issue_child_token(db: AsyncSession, parent_jti: str, requested_scopes: list[str], token_type: str,
                            name: str | None, expires_in_minutes: int | None):
    parent_token = await get_token_by_jti(parent_jti, db)
    if not parent_token:
        logger.warning(f"Token with jti {parent_jti} does not exist")
        raise TokenNotFound()
    if parent_token.is_revoked:
        logger.warning(f"Token with jti {parent_jti} already revoked")
        raise TokenRevoked()
    if parent_token.expires_at < datetime.now(timezone.utc):
        logger.warning(f'Token with jti {parent_jti} is expired')
        raise TokenExpired()
    if parent_token.token_type == 'api_key':
        logger.warning(f"Token with jti {parent_jti} is an api_key")
        raise InvalidParentToken()
    if any(not is_valid_scope(scope) for scope in requested_scopes) or requested_scopes == []:
        logger.warning(f"Token with jti {parent_jti} is an invalid scope")
        raise InvalidScope()
    if not is_subset(requested_scopes, parent_token.scopes):
        logger.warning(f"Token with jti {parent_jti} is an cannot escalate")
        raise ScopeEscalation()
    if token_type == 'api_key':
        if any(requested_scope in NON_DELEGABLE_FOR_KEYS for requested_scope in requested_scopes):
            logger.warning(f"Token Type doesn't support for delegation")
            raise NonDelegableScope()
        if name is None:
            logger.warning(f"Token with jti {parent_jti} is an invalid/No name")
            raise InvalidTokenName()
        delta = (timedelta(minutes=expires_in_minutes) if expires_in_minutes else timedelta(days=API_KEY_DEFAULT_DAYS))
        expiry = datetime.now(timezone.utc) + delta
        if delta > timedelta(days=API_KEY_MAX_DAYS):
            logger.warning(f"Expiry Limit reached")
            raise InvalidExpiry()
    elif token_type == 'session':
        expiry = datetime.now(timezone.utc) + (
            timedelta(minutes=expires_in_minutes) if expires_in_minutes else timedelta(
                minutes=settings.access_token_expire_minutes))
        if expiry > parent_token.expires_at:
            logger.warning(f"Expiry Limit reached")
            raise InvalidExpiry()
    jti = str(uuid.uuid4())
    token = Token(jti=jti,
                  user_id=parent_token.user_id,
                  merchant_id=parent_token.merchant_id,
                  parent_token_id=parent_token.id,
                  scopes=requested_scopes,
                  token_type=token_type,
                  name=name,
                  expires_at=expiry)
    token = await create_token_record(token, db)
    jwt = create_access_token(parent_token.user_id, jti=token.jti, scopes=requested_scopes,
                              merchant_id=token.merchant_id)
    logger.info(f'created new {token_type} token with jti {token.jti} with parent jti {parent_jti}')
    return jwt
