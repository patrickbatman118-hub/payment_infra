from fastapi import APIRouter, Depends, Body

from app.auth.service import get_current_actor, require_scope, check_access
from app.core.database import AsyncSession, get_db
from app.core.exceptions import ResourceNotFound
from app.payments.service import initiate_payment, process_payment
from app.schemas.payments import PaymentInitiateRequest, PaymentInitiateResponse, PaymentProcessRequest, \
    PaymentProcessResponse
from app.payments.repository import get_payment_with_id
from app.core.logging import logger
import uuid

router = APIRouter(tags=['Payments'])


@router.post('/payments/initiate', response_model=PaymentInitiateResponse)
async def initiate_payment_endpoint(request: PaymentInitiateRequest, db: AsyncSession = Depends(get_db),
                                    actor=Depends(require_scope('payments:initiate'))):
    logger.info("payment_initiate_requested", actor_user_id=str(actor.user_id), token_jti=actor.jti)
    return await initiate_payment(
        db,
        actor,
        merchant_id=actor.merchant_id,
        customer_id=request.customer_id,
        amount=request.amount,
        payment_method=request.payment_method,
        idempotency_key=request.idempotency_key,
        payment_method_meta=request.payment_method_meta,
        currency=request.currency
    )


@router.post('/payments/{payment_id}/process', response_model=PaymentProcessResponse)
async def process_payment_request(payment_id: uuid.UUID, request: PaymentProcessRequest | None = Body(default=None),
                                  db: AsyncSession = Depends(get_db), actor=Depends(require_scope('payments:process'))):
    logger.info("payment_process_requested", payment_id=str(payment_id), actor_user_id=str(actor.user_id), token_jti=actor.jti)
    payment = await get_payment_with_id(db, payment_id)
    if not payment:
        raise ResourceNotFound()
    await check_access(db, actor, "payments:process", payment.merchant_id, "payment", payment_id)
    return await process_payment(db, payment_id, actor)


@router.get('/payments/{payment_id}', response_model=PaymentProcessResponse)
async def get_payment_details(payment_id: uuid.UUID, db: AsyncSession = Depends(get_db),
                              actor=Depends(require_scope('payments:read'))):
    payment = await get_payment_with_id(db, payment_id)
    if not payment:
        raise ResourceNotFound()
    await check_access(db, actor, "payments:read", payment.merchant_id, "payment", payment_id)
    return payment
