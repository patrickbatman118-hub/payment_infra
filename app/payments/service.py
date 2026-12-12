from decimal import ROUND_HALF_UP, Decimal
from app.auth.policy import Actor, actor_type
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.config import settings
from app.core.exceptions import MerchantNotFound, MerchantNotActive, KYCNotApproved, CustomerNotFound, CustomerBlocked, \
    TransactionLimitExceeded, DuplicatePayment, PaymentNotFound, InvalidPaymentStatus, LedgerImbalanceError, \
    PermissionDenied
from app.models import AuditLog
from app.models.payment import Payment, PaymentStatusHistory
from app.models.ledger import LedgerEntry
from app.core.logging import logger
import uuid, decimal
from datetime import datetime, timezone
import random
from typing import Any

from app.payments.repository import get_merchant, get_customer, get_payment, create_payment_with_history, \
    update_payment_status, create_payment_status_history, get_last_running_balance, create_ledger_transaction, \
    create_ledger_entry, create_outbox_event, get_payment_with_id


async def simulate_gateway_call(payment: Payment) -> dict[str, Any]:
    success = random.choice([True, False])
    return {
        "status": "success" if success else "failed",
        "gateway_payment_id": f"gw_{uuid.uuid4().hex[:16]}",
        "confirmed_at": datetime.now(timezone.utc),
        "raw_response": {"code": "00" if success else "51"}
    }


async def initiate_payment(db: AsyncSession, actor: Actor, merchant_id: uuid.UUID, customer_id: uuid.UUID,
                           amount: decimal.Decimal,
                           payment_method: str, idempotency_key: str, payment_method_meta: dict[str, Any] | None = None,
                           currency: str = "INR") -> Payment:
    if actor.merchant_id is None:
        logger.warning("payment_initiate_denied", reason="missing_merchant_context", actor_user_id=str(actor.user_id))
        raise PermissionDenied()
    if merchant_id != actor.merchant_id:
        logger.warning("payment_initiate_denied", reason="merchant_mismatch", actor_user_id=str(actor.user_id), token_jti=actor.jti)
        audit_log = AuditLog(entity_type="payment",
                             entity_id=merchant_id,
                             action="payment_initiate",
                             policy_decision="denied",
                             policy_reason="different_merchant",
                             actor_id=actor.user_id,
                             actor_type=actor_type(actor),
                             token_jti=actor.jti,
                             )
        # audit log is created for traceability; not persisted here to avoid behavior change in this flow
        raise PermissionDenied()
    merchant = await get_merchant(merchant_id, db)
    if not merchant:
        logger.warning("payment_initiate_failed", reason="merchant_not_found", merchant_id=str(merchant_id))
        raise MerchantNotFound()
    if merchant.status != "active":
        logger.warning("payment_initiate_failed", reason="merchant_not_active", merchant_id=str(merchant_id))
        raise MerchantNotActive()
    if merchant.kyc_status != "verified":
        logger.warning("payment_initiate_failed", reason="kyc_not_approved", merchant_id=str(merchant_id))
        raise KYCNotApproved()
    if amount > merchant.max_transaction_amt:
        logger.warning("payment_initiate_failed", reason="transaction_limit_exceeded", merchant_id=str(merchant_id))
        raise TransactionLimitExceeded()
    customer = await get_customer(customer_id, merchant_id, db)
    if not customer:
        logger.warning("payment_initiate_failed", reason="customer_not_found", merchant_id=str(merchant_id), customer_id=str(customer_id))
        raise CustomerNotFound()
    if customer.is_blocked:
        logger.warning("payment_initiate_failed", reason="customer_blocked", merchant_id=str(merchant_id), customer_id=str(customer_id))
        raise CustomerBlocked()
    if await get_payment(merchant_id, idempotency_key, db):
        logger.warning("payment_initiate_failed", reason="duplicate_idempotency_key", merchant_id=str(merchant_id))
        raise DuplicatePayment()
    payment = Payment(
        merchant_id=merchant_id,
        customer_id=customer_id,
        amount=amount,
        currency=currency,
        status="initiated",
        idempotency_key=idempotency_key,
        payment_method=payment_method,
        payment_method_meta=payment_method_meta
    )

    payment_history = PaymentStatusHistory(
        from_status=None,
        to_status="initiated",
        triggered_by="customer",
        reason="Payment initiated",
        actor_id=actor.user_id,
    )
    payment = await create_payment_with_history(payment, payment_history, db)
    logger.info("payment_initiated", payment_id=str(payment.id), merchant_id=str(merchant_id), customer_id=str(customer_id))
    return payment


async def process_payment(db: AsyncSession, payment_id: uuid.UUID, actor: Actor) -> Payment:
    async with db.begin():
        payment = await get_payment_with_id(db, payment_id)
        if not payment:
            logger.warning("payment_process_failed", reason="payment_not_found", payment_id=str(payment_id))
            raise PaymentNotFound()
        merchant = await get_merchant(payment.merchant_id, db)
        if not merchant:
            logger.warning("payment_process_failed", reason="merchant_not_found", payment_id=str(payment_id), merchant_id=str(payment.merchant_id))
            raise MerchantNotFound()
        if payment.status != "initiated":
            logger.warning("payment_process_failed", reason="invalid_status", payment_id=str(payment_id), status=payment.status)
            raise InvalidPaymentStatus()
        await update_payment_status(payment, 'processing')
        history = PaymentStatusHistory(
            payment_id=payment_id,
            from_status='initiated',
            to_status='processing',
            triggered_by='system',
            reason='Payment processing started',
            actor_id=actor.user_id,
        )
        await create_payment_status_history(history, db)
        logger.info("payment_processing_started", payment_id=str(payment.id))

    response = await simulate_gateway_call(payment)

    payload = {
        "payment_id": str(payment.id),
        "merchant_id": str(payment.merchant_id),
        "customer_id": str(payment.customer_id),
        "amount": str(payment.amount),
        "currency": payment.currency,
    }

    async with db.begin():
        if response['status'] == 'success':
            payment.gateway_payment_id = response['gateway_payment_id']
            payment.gateway_response = response['raw_response']
            payment.processed_at = datetime.now(timezone.utc)

            await update_payment_status(payment, 'success')
            history = PaymentStatusHistory(
                payment_id=payment_id,
                from_status='processing',
                to_status='success',
                triggered_by='system',
                reason='Gateway Confirmed Payment',
                actor_id=actor.user_id,
            )
            await create_payment_status_history(history, db)

            platform_fee = (payment.amount * merchant.fee_percentage).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            merchant_receives = payment.amount - platform_fee

            customer_balance = await get_last_running_balance(db, payment.customer_id)
            merchant_balance = await get_last_running_balance(db, payment.merchant_id)
            platform_balance = await get_last_running_balance(db, settings.platform_account_id)

            ledger_tx = await create_ledger_transaction(payment.id, 'payment', 'Gateway confirmed payment',
                                                        response['confirmed_at'], payment.idempotency_key, db)
            total_debits = payment.amount
            total_credits = merchant_receives + platform_fee

            if total_debits != total_credits:
                logger.error("ledger_imbalance_detected", payment_id=str(payment.id))
                raise LedgerImbalanceError()

            entries = [
                LedgerEntry(
                    ledger_transaction_id=ledger_tx.id,
                    account_type='customer',
                    account_id=payment.customer_id,
                    direction='debit',
                    amount=payment.amount,
                    currency=payment.currency,
                    running_balance=customer_balance - payment.amount
                ),
                LedgerEntry(
                    ledger_transaction_id=ledger_tx.id,
                    account_type='merchant',
                    account_id=payment.merchant_id,
                    direction='credit',
                    amount=merchant_receives,
                    currency=payment.currency,
                    running_balance=merchant_balance + merchant_receives
                ),
                LedgerEntry(
                    ledger_transaction_id=ledger_tx.id,
                    account_type='platform',
                    account_id=settings.platform_account_id,
                    direction='credit',
                    amount=platform_fee,
                    currency=payment.currency,
                    running_balance=platform_balance + platform_fee
                )
            ]
            await create_ledger_entry(db, entries)
            await create_outbox_event('payment.success', payload, 'payment', payment.id, db)
            logger.info("payment_succeeded", payment_id=str(payment.id))
        else:
            await update_payment_status(payment, 'failed')
            history = PaymentStatusHistory(
                payment_id=payment_id,
                from_status='processing',
                to_status='failed',
                triggered_by='system',
                reason='Gateway Rejected Payment',
                actor_id=actor.user_id,
            )
            await create_payment_status_history(history, db)
            await create_outbox_event('payment.failed', payload, 'payment', payment.id, db)
            logger.info("payment_failed", payment_id=str(payment.id))
    return payment
