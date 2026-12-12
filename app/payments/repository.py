from sqlalchemy.ext.asyncio import AsyncSession
from app.models.payment import Payment, PaymentStatusHistory
from app.models.merchant import Merchant
from app.models.customer import Customer
from app.core.logging import logger
from sqlalchemy import select
import uuid
from decimal import Decimal
from datetime import datetime, timezone
from app.models.ledger import LedgerTransaction, LedgerEntry
from app.models.outbox import OutboxEvent


async def get_merchant(merchant_id: uuid.UUID, db: AsyncSession) -> Merchant | None:
    merchant = await db.get(Merchant, merchant_id)
    return merchant


async def get_customer(customer_id: uuid.UUID, merchant_id: uuid.UUID, db: AsyncSession) -> Customer | None:
    result = await db.execute(select(Customer).where(Customer.id == customer_id, Customer.merchant_id == merchant_id))
    customer = result.scalar_one_or_none()
    return customer


async def get_payment(merchant_id: uuid.UUID, idempotency_key: str, db: AsyncSession) -> Payment | None:
    result = await db.execute(
        select(Payment).where(Payment.merchant_id == merchant_id, Payment.idempotency_key == idempotency_key))
    payment = result.scalar_one_or_none()
    return payment


async def create_payment_with_history(payment: Payment, history: PaymentStatusHistory, db: AsyncSession) -> Payment:
    db.add(payment)
    await db.flush()
    history.payment_id = payment.id
    db.add(history)
    await db.commit()
    return payment


async def update_payment_status(payment: Payment, new_status: str):
    payment.status = new_status
    payment.updated_at = datetime.now(timezone.utc)


async def create_payment_status_history(history: PaymentStatusHistory, db: AsyncSession):
    db.add(history)
    await db.flush()


async def create_ledger_transaction(payment_id: uuid.UUID, entry_type: str, description: str, effective_date: datetime,
                                    idempotency_key: str, db: AsyncSession):
    ledger_transaction = LedgerTransaction(
        payment_id=payment_id,
        entry_type=entry_type,
        description=description,
        effective_at=effective_date,
        idempotency_key=idempotency_key
    )
    db.add(ledger_transaction)
    await db.flush()
    logger.info("ledger_transaction_created", ledger_transaction_id=str(ledger_transaction.id), payment_id=str(payment_id))
    return ledger_transaction


async def create_ledger_entry(db: AsyncSession, ledger_entries: list[LedgerEntry]):
    db.add_all(ledger_entries)
    await db.flush()
    logger.info("ledger_entries_created", entry_count=len(ledger_entries), ledger_transaction_id=str(ledger_entries[0].ledger_transaction_id))
    return ledger_entries


async def create_outbox_event(topic: str, payload: dict, aggregate_type: str, aggregate_id: uuid.UUID,
                              db: AsyncSession):
    outbox_event = OutboxEvent(
        topic=topic,
        payload=payload,
        aggregate_type=aggregate_type,
        aggregate_id=aggregate_id
    )
    db.add(outbox_event)
    await db.flush()
    logger.info("outbox_event_created", outbox_event_id=str(outbox_event.id), aggregate_type=aggregate_type, aggregate_id=str(aggregate_id))


async def get_last_running_balance(db: AsyncSession, account_id: uuid.UUID) -> Decimal:
    result = await db.execute(
        select(LedgerEntry.running_balance)
        .where(LedgerEntry.account_id == account_id)
        .order_by(LedgerEntry.entry_sequence.desc())
        .limit(1)
        .with_for_update()
    )
    balance = result.scalar_one_or_none()
    return balance if balance is not None else Decimal("0.00")


async def get_payment_with_id(db: AsyncSession, payment_id: uuid.UUID):
    return await db.get(Payment, payment_id)
