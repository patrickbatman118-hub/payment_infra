from datetime import datetime, timezone
from app.auth.policy import actor_type
from app.auth.repository import get_user_by_email
from app.auth.utils import generate_random_password
from app.core.exceptions import DuplicateMerchant, MerchantNotFound, InvalidMerchantState, UserEmailAlreadyExists
from app.core.logging import logger
from app.merchants.repository import get_merchant_by_email, create_merchant, get_merchant_for_update, add_user, \
    add_merchant_user, add_audit_log, get_submitted_merchants_all
from app.models import Merchant, User, MerchantUser, AuditLog
from app.schemas.merchant import MerchantType
from sqlalchemy.ext.asyncio import AsyncSession
from uuid import UUID


async def apply_for_merchant(business_name: str, business_type: MerchantType, pan: str, gstin: str | None, email: str,
                             phone: str, db: AsyncSession):
    merchant = await get_merchant_by_email(email.lower(), db)
    if merchant:
        logger.warning("merchant_apply_failed", reason="merchant_already_exists")
        raise DuplicateMerchant()
    merchant = Merchant(business_name=business_name, business_type=business_type.value, pan=pan, gstin=gstin,
                        email=email.lower(),
                        phone=phone,
                        kyc_status='submitted',
                        status='inactive'
                        )
    merchant = await create_merchant(merchant, db)
    logger.info("merchant_application_created", merchant_id=str(merchant.id), kyc_status=merchant.kyc_status)
    return {"id": merchant.id, "kyc_status": merchant.kyc_status}


async def approve_merchant(merchant_id: UUID, actor, db: AsyncSession):
    async with db.begin():
        merchant = await get_merchant_for_update(merchant_id, db)
        if not merchant:
            logger.warning("merchant_approve_failed", reason="merchant_not_found", merchant_id=str(merchant_id))
            raise MerchantNotFound()
        old = {"kyc_status": merchant.kyc_status, "status": merchant.status}
        if not merchant.kyc_status == "submitted":
            logger.warning("merchant_approve_failed", reason="invalid_kyc_state", merchant_id=str(merchant_id), kyc_status=merchant.kyc_status)
            raise InvalidMerchantState()
        if await get_user_by_email(merchant.email, db):
            logger.warning("merchant_approve_failed", reason="user_already_exists", merchant_id=str(merchant_id))
            raise UserEmailAlreadyExists()
        raw_pass, hashed_pass = generate_random_password()
        merchant.kyc_status = 'verified'
        merchant.kyc_verified_at = datetime.now(timezone.utc)
        merchant.status = 'active'
        user = User(email=merchant.email, password_hash=hashed_pass, phone=merchant.phone, )
        user = await add_user(user, db)
        merchant_user = MerchantUser(merchant_id=merchant.id, role="merchant_admin", user_id=user.id,
                                     invited_by=actor.user_id)
        merchant_user = await add_merchant_user(merchant_user, db)
        new = {"kyc_status": merchant.kyc_status, "status": merchant.status}
        audit_log = AuditLog(entity_type="merchant",
                             entity_id=merchant.id,
                             action="merchant_approved",
                             old_value=old,
                             new_value=new,
                             policy_decision="allowed",
                             actor_id=actor.user_id,
                             actor_type=actor_type(actor),
                             token_jti=actor.jti,
                             )
        await add_audit_log(db, audit_log)

    return {'id': merchant.id, 'kyc_status': merchant.kyc_status, 'email': merchant.email, 'password': raw_pass}


async def reject_merchant(merchant_id: UUID, actor, db: AsyncSession):
    async with db.begin():
        merchant = await get_merchant_for_update(merchant_id, db)
        if not merchant:
            logger.warning("merchant_reject_failed", reason="merchant_not_found", merchant_id=str(merchant_id))
            raise MerchantNotFound()
        old = {"kyc_status": merchant.kyc_status, "status": merchant.status}
        if not merchant.kyc_status == "submitted":
            logger.warning("merchant_reject_failed", reason="invalid_kyc_state", merchant_id=str(merchant_id), kyc_status=merchant.kyc_status)
            raise InvalidMerchantState()
        merchant.kyc_status = 'rejected'
        merchant.status = 'inactive'
        new = {"kyc_status": merchant.kyc_status, "status": merchant.status}
        audit_log = AuditLog(entity_type="merchant",
                             entity_id=merchant.id,
                             action="merchant_rejected",
                             old_value=old,
                             new_value=new,
                             policy_decision="allowed",
                             actor_id=actor.user_id,
                             actor_type=actor_type(actor),
                             )
        await add_audit_log(db, audit_log)
    return {'id': merchant.id, 'kyc_status': merchant.kyc_status}


async def get_submitted_merchants(db: AsyncSession, actor):
    merchants = await  get_submitted_merchants_all(db)
    return merchants
