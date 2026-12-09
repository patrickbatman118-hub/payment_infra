import uuid
from datetime import datetime, timezone, timedelta
from fastapi import Depends
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.database import AsyncSessionFactory, get_db
from app.core.logging import logger
from app.auth.repository import (
    get_user_by_email,
    create_token_record,
    create_user,
    get_token_by_jti,
    revoke_token_tree,
    get_merchant_user_by_user_id,
    create_audit_log,
    add_user,
    add_merchant_user,
    add_audit_log,
    revoke_single_token,
    add_audit_log_flush,
    list_tokens_by_user_id,
)
from app.core.exceptions import UserEmailAlreadyExists, UserNotFound, InvalidCredentials, TokenNotFound, \
    TokenAlreadyRevoked, InvalidScope, InvalidExpiry, InvalidParentToken, TokenExpired, TokenRevoked, ScopeEscalation, \
    NonDelegableScope, InvalidTokenName, ResourceNotFound, PermissionDenied, MissingResourceContext
from app.auth.utils import hash_password, create_access_token, verify_password, decode_access_token, \
    generate_random_password
from app.models import User, Token, AuditLog, MerchantUser
from sqlalchemy import select
from app.core.config import settings
from app.auth.scopes import build_scopes, is_valid_scope, is_subset, covers, NON_DELEGABLE_FOR_KEYS, \
    API_KEY_DEFAULT_DAYS, \
    API_KEY_MAX_DAYS
from app.auth.policy import *


async def register_user(db: AsyncSession, email: str, password: str, name: str | None,
                        phone_number: str | None) -> User | None:
    user = await get_user_by_email(email, db)
    if user:
        logger.warning("user_registration_failed", reason="email_already_exists")
        raise UserEmailAlreadyExists()
    hashed_pass = hash_password(password)
    user = User(
        email=email,
        password_hash=hashed_pass,
        name=name,
        phone=phone_number
    )
    user = await create_user(user, db)
    logger.info("user_registered", user_id=str(user.id))
    return user


async def login(db: AsyncSession, email: str, password: str):
    user = await get_user_by_email(email, db)
    if not user or not user.is_active or not verify_password(password, user.password_hash):
        logger.warning("login_failed", reason="invalid_credentials")
        raise InvalidCredentials()
    jti = str(uuid.uuid4())
    merchant_user = await get_merchant_user_by_user_id(user.id, db)
    if merchant_user and not merchant_user.is_active:
        logger.warning("login_failed", reason="inactive_merchant_membership", user_id=str(user.id))
        raise InvalidCredentials()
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
    logger.info("login_succeeded", user_id=str(user.id), token_jti=jti, token_type=token.token_type)
    return jwt


async def revoke_token(db: AsyncSession, jti: str, revoked_by: uuid.UUID, reason: str) -> int:
    token = await get_token_by_jti(jti, db)
    if not token:
        logger.warning("token_revoke_failed", reason="token_not_found")
        raise TokenNotFound()
    if token.is_revoked:
        logger.warning("token_revoke_failed", reason="token_already_revoked", token_jti=jti)
        raise TokenAlreadyRevoked()
    revoked_tkns = await revoke_token_tree(token.id, revoked_by, reason, db)
    logger.info("tokens_revoked", revoked_count=revoked_tkns, token_jti=jti)
    return revoked_tkns


async def issue_child_token(db: AsyncSession, parent_jti: str, requested_scopes: list[str], token_type: str,
                            name: str | None, expires_in_minutes: int | None):
    parent_token = await get_token_by_jti(parent_jti, db)
    if not parent_token:
        logger.warning("token_issue_failed", reason="parent_token_not_found")
        raise TokenNotFound()
    if parent_token.is_revoked:
        logger.warning("token_issue_failed", reason="parent_token_revoked", parent_token_jti=parent_jti)
        raise TokenRevoked()
    if parent_token.expires_at < datetime.now(timezone.utc):
        logger.warning("token_issue_failed", reason="parent_token_expired", parent_token_jti=parent_jti)
        raise TokenExpired()
    if parent_token.token_type == 'api_key':
        logger.warning("token_issue_failed", reason="parent_token_not_delegable", parent_token_jti=parent_jti)
        raise InvalidParentToken()
    if any(not is_valid_scope(scope) for scope in requested_scopes) or requested_scopes == []:
        logger.warning("token_issue_failed", reason="invalid_scope", parent_token_jti=parent_jti)
        raise InvalidScope()
    if not is_subset(requested_scopes, parent_token.scopes):
        logger.warning("token_issue_failed", reason="scope_escalation", parent_token_jti=parent_jti)
        raise ScopeEscalation()
    if token_type == 'api_key':
        if any(requested_scope in NON_DELEGABLE_FOR_KEYS for requested_scope in requested_scopes):
            logger.warning("token_issue_failed", reason="non_delegable_scope", parent_token_jti=parent_jti)
            raise NonDelegableScope()
        if name is None:
            logger.warning("token_issue_failed", reason="missing_token_name", parent_token_jti=parent_jti)
            raise InvalidTokenName()
        delta = (timedelta(minutes=expires_in_minutes) if expires_in_minutes else timedelta(days=API_KEY_DEFAULT_DAYS))
        expiry = datetime.now(timezone.utc) + delta
        if delta > timedelta(days=API_KEY_MAX_DAYS):
            logger.warning("token_issue_failed", reason="invalid_expiry", parent_token_jti=parent_jti)
            raise InvalidExpiry()
    elif token_type == 'session':
        expiry = datetime.now(timezone.utc) + (
            timedelta(minutes=expires_in_minutes) if expires_in_minutes else timedelta(
                minutes=settings.access_token_expire_minutes))
        if expiry > parent_token.expires_at:
            logger.warning("token_issue_failed", reason="invalid_expiry", parent_token_jti=parent_jti)
            raise InvalidExpiry()
    else:
        logger.warning("token_issue_failed", reason="invalid_token_type", parent_token_jti=parent_jti)
        raise InvalidCredentials()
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
    logger.info("token_issued", token_jti=token.jti, parent_token_jti=parent_jti, token_type=token_type)
    return jwt


async def invite_user(db: AsyncSession, actor: Actor, email: str, name: str | None,
                      phone: str | None, role: str):
    if actor.merchant_id is None:
        logger.warning("user_invite_failed", reason="missing_merchant_context", actor_user_id=str(actor.user_id))
        raise PermissionDenied()
    role_scopes = build_scopes(None, role)
    if not is_subset(role_scopes, actor.scopes):
        audit_log = AuditLog(entity_type="user",
                             entity_id=actor.user_id,
                             action="user_invite",
                             policy_decision="denied",
                             policy_reason="scope_escalation",
                             actor_id=actor.user_id,
                             actor_type=actor_type(actor),
                             token_jti=actor.jti,
                             )
        await create_audit_log(db, audit_log)
        logger.warning("user_invite_denied", reason="scope_escalation", actor_user_id=str(actor.user_id))
        raise ScopeEscalation()
    async with db.begin():
        user = await get_user_by_email(email, db)
        if user:
            logger.warning("user_invite_failed", reason="email_already_exists")
            raise UserEmailAlreadyExists()
        raw_pass, hashed_pass = generate_random_password()
        user = User(
            email=email,
            password_hash=hashed_pass,
            name=name,
            phone=phone,
        )
        user = await add_user(user, db)
        merchant_user = MerchantUser(merchant_id=actor.merchant_id,
                                     role=role,
                                     user_id=user.id,
                                     invited_by=actor.user_id)
        merchant_user = await add_merchant_user(merchant_user, db)
        audit_log = AuditLog(entity_type="user",
                             entity_id=user.id,
                             action="user_invite",
                             policy_decision="allowed",
                             actor_id=actor.user_id,
                             actor_type=actor_type(actor),
                             token_jti=actor.jti,
                             new_value={"role": "staff", "merchant_id": merchant_user.merchant_id}
                             )
        await add_audit_log(db, audit_log)
    return {'email': user.email, 'generated_password': raw_pass, 'role': merchant_user.role, 'user_id': user.id}


async def check_access(db: AsyncSession, actor: Actor, required_scope, resource_merchant_id, entity_type, entity_id):
    output, reason = decision(actor, required_scope, resource_merchant_id)
    log = AuditLog(entity_type=entity_type,
                   entity_id=entity_id,
                   action=required_scope,
                   policy_decision='allowed' if output else 'denied',
                   policy_reason=reason,
                   actor_id=actor.user_id,
                   actor_type=actor_type(actor),
                   token_jti=actor.jti,
                   )
    await create_audit_log(db, log)
    if output:
        return actor
    else:
        if reason == "missing_scope":
            logger.warning("access_denied", reason=reason, actor_user_id=str(actor.user_id), required_scope=required_scope)
            raise PermissionDenied()
        elif reason == "missing_resource_merchant_id":
            logger.warning("access_denied", reason=reason, actor_user_id=str(actor.user_id), required_scope=required_scope)
            raise MissingResourceContext()
        else:
            logger.warning("access_denied", reason=reason, actor_user_id=str(actor.user_id), required_scope=required_scope)
            raise ResourceNotFound()


oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/auth/login")


async def get_current_actor(token: str = Depends(oauth2_scheme)):
    payload = decode_access_token(token)
    jti = payload.get('jti')
    if jti is None:
        logger.warning("token_auth_failed", reason="missing_jti")
        raise InvalidCredentials()
    async with AsyncSessionFactory() as session:
        token_record = await get_token_by_jti(jti, session)
    if token_record is None:
        logger.warning("token_auth_failed", reason="token_not_found")
        raise InvalidCredentials()
    if token_record.is_revoked:
        logger.warning("token_auth_failed", reason="token_revoked", token_jti=jti)
        raise TokenRevoked()
    if token_record.expires_at < datetime.now(timezone.utc):
        logger.warning("token_auth_failed", reason="token_expired", token_jti=jti)
        raise TokenExpired()
    actor = Actor(user_id=token_record.user_id,
                  merchant_id=token_record.merchant_id,
                  scopes=token_record.scopes,
                  jti=jti,
                  token_type=token_record.token_type,
                  is_platform=token_record.merchant_id is None)
    return actor


class require_scope:
    def __init__(self, scope: str):
        self.scope = scope

    async def __call__(
            self,
            actor: Actor = Depends(get_current_actor),
            db: AsyncSession = Depends(get_db),
    ) -> Actor:
        allowed = any(covers(s, self.scope) for s in actor.scopes)

        if actor.is_platform:
            entity_type, entity_id = "user", actor.user_id
        else:
            entity_type, entity_id = "merchant", actor.merchant_id  # type: ignore[assignment]

        await create_audit_log(db, AuditLog(
            entity_type=entity_type,
            entity_id=entity_id,
            action=self.scope,
            actor_id=actor.user_id,
            actor_type=actor_type(actor),
            token_jti=actor.jti,
            policy_decision="allowed" if allowed else "denied",
            policy_reason="scope_ok" if allowed else f"missing_scope:{self.scope}",
        ))

        if not allowed:
            logger.warning("scope_denied", required_scope=self.scope, actor_user_id=str(actor.user_id), token_jti=actor.jti)
            raise PermissionDenied()
        return actor


async def logout_current_token(db: AsyncSession, actor: Actor) -> dict:
    async with db.begin():
        token = await get_token_by_jti(actor.jti, db)
        if not token:
            logger.warning("logout_failed", reason="token_not_found")
            raise TokenNotFound()
        if token.is_revoked:
            logger.warning("logout_failed", reason="token_already_revoked", token_jti=actor.jti)
            raise TokenAlreadyRevoked()
        await revoke_single_token(token.id, actor.user_id, "logout", db)
        audit_log = AuditLog(
            entity_type="token",
            entity_id=token.id,
            action="token_logout",
            policy_decision="allowed",
            actor_id=actor.user_id,
            actor_type=actor_type(actor),
            token_jti=actor.jti,
        )
        await add_audit_log_flush(db, audit_log)
    logger.info("logout_succeeded", actor_user_id=str(actor.user_id), token_jti=actor.jti)
    return {"message": "logged out"}


async def list_my_tokens(
    db: AsyncSession,
    actor: Actor,
    include_revoked: bool = False,
    limit: int = 50,
    offset: int = 0,
) -> list[dict]:
    if limit < 0:
        limit = 0
    if limit > 100:
        limit = 100
    if offset < 0:
        offset = 0
    tokens = await list_tokens_by_user_id(
        actor.user_id, db, include_revoked=include_revoked, limit=limit, offset=offset
    )
    parent_ids = [t.parent_token_id for t in tokens if t.parent_token_id is not None]
    parent_jti_map: dict[uuid.UUID, str] = {}
    if parent_ids:
        # resolve parent jtis in one query
        result = await db.execute(select(Token.jti, Token.id).where(Token.id.in_(parent_ids)))
        for jti_val, tid_val in result.all():
            parent_jti_map[tid_val] = jti_val
    items: list[dict] = []
    for t in tokens:
        items.append(
            {
                "jti": t.jti,
                "token_type": t.token_type,
                "name": t.name,
                "scopes": t.scopes,
                "merchant_id": t.merchant_id,
                "parent_jti": parent_jti_map.get(t.parent_token_id) if t.parent_token_id else None,
                "created_at": t.created_at.isoformat() if t.created_at else None,
                "expires_at": t.expires_at.isoformat() if t.expires_at else None,
                "is_revoked": t.is_revoked,
            }
        )
    return items


async def get_me(actor: Actor) -> dict:
    return {
        "user_id": actor.user_id,
        "merchant_id": actor.merchant_id,
        "scopes": actor.scopes,
        "token_type": actor.token_type,
        "jti": actor.jti,
        "is_platform": actor.is_platform,
    }
