from app.core.exceptions import DuplicateMerchant, MerchantAlreadyExists
from app.core.logging import logger
from app.merchants.repository import get_merchant_by_email, create_merchant
from app.models import Merchant
from app.schemas.merchant import MerchantType
from app.core.database import AsyncSession


async def apply_for_merchant(business_name: str, business_type: MerchantType, pan: str, gstin: str | None, email: str,
                             phone: str, db: AsyncSession):
    merchant = await get_merchant_by_email(email, db)
    if merchant:
        logger.warning(f"Merchant already exists")
        raise MerchantAlreadyExists(email)
    merchant = Merchant(business_name=business_name, business_type=business_type, pan=pan, gstin=gstin, email=email,
                        phone=phone, kyc_status='submitted')
    merchant = await create_merchant(merchant, db)
    logger.info(f"Created new merchant with id {merchant.id}")
    return {'id': merchant.id, 'kyc_status': merchant.kyc_status}
