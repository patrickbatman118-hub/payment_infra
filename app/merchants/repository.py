from sqlalchemy.exc import IntegrityError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from uuid import UUID
from app.core.exceptions import DuplicateMerchant
from app.models import MerchantUser, User
from app.models.merchant import Merchant


async def get_merchant_by_email(email: str, db: AsyncSession) -> Merchant | None:
    merchant = await db.execute(select(Merchant).where(Merchant.email == email))
    result = merchant.scalar_one_or_none()
    return result


async def create_merchant(merchant: Merchant, db: AsyncSession) -> Merchant:
    try:
        db.add(merchant)
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise DuplicateMerchant()
    return merchant


async def get_merchant_for_update(merchant_id: UUID, db: AsyncSession) -> Merchant | None:
    merchant = await db.execute(select(Merchant).where(Merchant.id == merchant_id).with_for_update())
    return merchant.scalar_one_or_none()


async def add_user(user: User, db: AsyncSession):
    db.add(user)
    await db.flush()
    return user


async def add_merchant_user(merchant_user: MerchantUser, db: AsyncSession):
    db.add(merchant_user)
    await db.flush()
    return merchant_user


async def add_audit_log(db: AsyncSession, log):
    db.add(log)
    await db.commit()


async def get_submitted_merchants_all(db: AsyncSession):
    merchants = await db.execute(select(Merchant).where(Merchant.kyc_status == 'submitted'))
    result = merchants.scalars().all()
    return result
