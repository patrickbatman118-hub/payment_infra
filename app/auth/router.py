from fastapi import APIRouter, Depends, Query
from fastapi.security import OAuth2PasswordRequestForm

from app.auth.service import (
    register_user,
    login,
    issue_child_token,
    require_scope,
    invite_user,
    logout_current_token,
    list_my_tokens,
    get_me,
    get_current_actor,
)
from app.core.database import get_db, AsyncSession
from app.schemas.auth import (
    RegisterRequest,
    LoginRequest,
    LoginResponse,
    IssueRequest,
    UserInviteRequest,
    UserInviteResponse,
    TokenListResponse,
    MeResponse,
)
from app.core.logging import logger

router = APIRouter(tags=['auth'])


@router.post('/register')
async def user_registration(request: RegisterRequest, db: AsyncSession = Depends(get_db)):
    logger.info("user_registration_requested")
    return await register_user(db, request.email, request.password, request.name, request.phone)


@router.post('/auth/login', response_model=LoginResponse)
async def login_user(request: OAuth2PasswordRequestForm = Depends(), db: AsyncSession = Depends(get_db)):
    logger.info("login_requested")
    return await login(db, request.username, request.password)


@router.post('/auth/tokens', response_model=LoginResponse)
async def token_attenuation(request: IssueRequest, db: AsyncSession = Depends(get_db),
                            actor=Depends(require_scope('tokens:issue'))):
    logger.info("token_issue_requested", actor_user_id=str(actor.user_id), token_jti=actor.jti)
    return await issue_child_token(db, actor.jti, request.requested_scopes, request.token_type, request.name,
                                   request.expires_in_minutes)


@router.post('/auth/invite', response_model=UserInviteResponse)
async def user_invite_endpoint(request: UserInviteRequest, db: AsyncSession = Depends(get_db),
                               actor=Depends(require_scope('users:invite'))):
    logger.info("user_invite_requested", actor_user_id=str(actor.user_id), token_jti=actor.jti)
    return await invite_user(db, actor, request.email, request.name, request.phone, request.role)


@router.post('/auth/logout')
async def logout_endpoint(db: AsyncSession = Depends(get_db), actor=Depends(get_current_actor)):
    logger.info("logout_requested", actor_user_id=str(actor.user_id), token_jti=actor.jti)
    return await logout_current_token(db, actor)


@router.get('/auth/tokens', response_model=TokenListResponse)
async def list_tokens_endpoint(
    include_revoked: bool = False,
    limit: int = Query(50, ge=0, le=100),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
    actor=Depends(get_current_actor),
):
    logger.info("token_list_requested", actor_user_id=str(actor.user_id), token_jti=actor.jti)
    tokens = await list_my_tokens(db, actor, include_revoked=include_revoked, limit=limit, offset=offset)
    return TokenListResponse(tokens=tokens)


@router.get('/auth/me', response_model=MeResponse)
async def me_endpoint(actor=Depends(get_current_actor)):
    logger.info("me_requested", actor_user_id=str(actor.user_id), token_jti=actor.jti)
    return await get_me(actor)
