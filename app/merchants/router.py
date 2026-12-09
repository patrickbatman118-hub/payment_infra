from fastapi import APIRouter, Depends
from uuid import UUID
from app.merchants.service import approve_merchant, reject_merchant, get_submitted_merchants
from app.auth.policy import Actor
from app.auth.service import require_scope
from app.core.database import get_db, AsyncSession
from app.merchants.service import apply_for_merchant
from app.schemas.merchant import MerchantApplyRequest
from app.core.logging import logger

router = APIRouter(tags=['merchants'])


@router.post('/merchants/apply', response_model=None)
async def apply_for_merchant_endpoint(request: MerchantApplyRequest, db: AsyncSession = Depends(get_db)):
    logger.info("merchant_apply_requested")
    return await apply_for_merchant(request.business_name, request.business_type, request.pan, request.gstin,
                                    request.email, request.phone, db)


@router.post('/merchants/{merchant_id}/approve')
async def approve_merchant_endpoint(merchant_id: UUID, db: AsyncSession = Depends(get_db),
                                    actor: Actor = Depends(require_scope('merchants:write'))):
    return await approve_merchant(merchant_id, actor, db)


@router.post('/merchants/{merchant_id}/reject')
async def reject_merchant_endpoint(merchant_id: UUID, db: AsyncSession = Depends(get_db),
                                   actor: Actor = Depends(require_scope('merchants:write'))):
    return await reject_merchant(merchant_id, actor, db)


@router.get('/merchants')
async def get_submitted_merchants_endpoint(db: AsyncSession = Depends(get_db),
                                           actor: Actor = Depends(require_scope('merchants:read'))):
    logger.info("submitted_merchants_requested", actor_user_id=str(actor.user_id), token_jti=actor.jti)
    return await get_submitted_merchants(db, actor)
