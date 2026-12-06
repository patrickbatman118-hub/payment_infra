from fastapi import APIRouter, Depends
from fastapi.security import OAuth2PasswordRequestForm

from app.auth.service import register_user, login, issue_child_token, require_scope, invite_user
from app.core.database import get_db, AsyncSession
from app.schemas.auth import RegisterRequest, LoginRequest, LoginResponse, IssueRequest, UserInviteRequest, \
    UserInviteResponse
from app.core.logging import logger

router = APIRouter(tags=['auth'])


@router.post('/register')
async def user_registration(request: RegisterRequest, db: AsyncSession = Depends(get_db)):
    logger.info(f'user registration request ')
    return await register_user(db, request.email, request.password, request.name, request.phone)


@router.post('/auth/login', response_model=LoginResponse)
async def login_user(request: OAuth2PasswordRequestForm = Depends(), db: AsyncSession = Depends(get_db)):
    logger.info(f'user login request ')
    return await login(db, request.username, request.password)


@router.post('/auth/tokens', response_model=LoginResponse)
async def token_attenuation(request: IssueRequest, db: AsyncSession = Depends(get_db),
                            actor=Depends(require_scope('tokens:issue'))):
    logger.info(f'user issue token request ')
    return await issue_child_token(db, actor.jti, request.requested_scopes, request.token_type, request.name,
                                   request.expires_in_minutes)


@router.post('/auth/invite', response_model=UserInviteResponse)
async def user_invite_endpoint(request: UserInviteRequest, db: AsyncSession = Depends(get_db),
                               actor=Depends(require_scope('users:invite'))):
    logger.info(f'user invite request ')
    return await invite_user(db, actor, request.email, request.name, request.phone, request.role)
