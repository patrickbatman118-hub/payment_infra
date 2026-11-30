from fastapi import APIRouter, Depends
from app.auth.service import register_user, login, issue_child_token
from app.core.database import get_db, AsyncSession
from app.schemas.auth import RegisterRequest, LoginRequest, LoginResponse, IssueTokenRequest
from app.core.logging import logger

router = APIRouter(tags=['auth'])


@router.post('/register')
async def user_registration(request: RegisterRequest, db: AsyncSession = Depends(get_db)):
    logger.info(f'user registration request ')
    return await register_user(db, request.email, request.password, request.name, request.phone)


@router.post('/login', response_model=LoginResponse)
async def login_user(request: LoginRequest, db: AsyncSession = Depends(get_db)):
    logger.info(f'user login request ')
    return await login(db, request.email, request.password)


@router.post('/auth/tokens', response_model=LoginResponse)
async def token_attenuation(request: IssueTokenRequest, db: AsyncSession = Depends(get_db)):
    logger.info(f'user issue token request ')
    return await issue_child_token(db, request.parent_jti, request.requested_scopes, request.token_type, request.name,
                                   request.expires_in_minutes)  # need to change parentjti
