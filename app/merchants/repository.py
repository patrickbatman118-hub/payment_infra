from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.models.merchant import Merchant


async def get_merchant_by_email(email: str, db: AsyncSession) -> Merchant | None:
    merchant = await db.execute(select(Merchant).where(Merchant.email == email))
    result = merchant.scalar_one_or_none()
    return result


async def create_merchant(merchant: Merchant, db: AsyncSession) -> Merchant:
    db.add(merchant)
    await db.commit()
    return merchant
