from fastapi import APIRouter, Depends
from app.core.database import get_db, AsyncSession
from app.merchants.service import apply_for_merchant
from app.schemas.merchant import MerchantApplyRequest
from app.core.logging import logger

router = APIRouter(tags=['merchants'])


@router.post('/merchants/apply', response_model=None)
async def apply_for_merchant_endpoint(request: MerchantApplyRequest, db: AsyncSession = Depends(get_db)):
    logger.info(f"Applying for Merchant {request.business_name}")
    return await apply_for_merchant(request.business_name, request.business_type, request.pan, request.gstin,
                                    request.email, request.phone, db)
