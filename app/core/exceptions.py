from fastapi import Request
from fastapi.responses import JSONResponse


class PaymentInfraException(Exception):
    status_code: int = 500
    detail: str = "Request could not be processed"


class MerchantNotFound(PaymentInfraException):
    status_code = 404
    detail = "Merchant not found"


class MerchantNotActive(PaymentInfraException):
    status_code = 409
    detail = "Merchant is not active"


class KYCNotApproved(PaymentInfraException):
    status_code = 409
    detail = "Merchant KYC not approved"


class CustomerNotFound(PaymentInfraException):
    status_code = 404
    detail = "Customer not found"


class CustomerBlocked(PaymentInfraException):
    status_code = 403
    detail = "Customer is blocked"


class TransactionLimitExceeded(PaymentInfraException):
    status_code = 422
    detail = "Transaction amount exceeds limit"


class PaymentNotFound(PaymentInfraException):
    status_code = 404
    detail = "Payment not found"


class DuplicatePayment(PaymentInfraException):
    status_code = 409
    detail = "Duplicate payment request"


class InvalidPaymentStatus(PaymentInfraException):
    status_code = 409
    detail = "Invalid payment status"


class LedgerImbalanceError(PaymentInfraException):
    status_code = 500
    detail = "Internal server error"


async def payment_infra_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse(
        status_code=getattr(exc, "status_code", 500),
        content={"message": getattr(exc, "detail", "Request could not be processed")},
    )


class AuthException(Exception):
    status_code = 401
    detail = "Authentication failed"


class UserEmailAlreadyExists(AuthException):
    status_code = 409
    detail = "Unable to process request"


class UserNotFound(AuthException):
    status_code = 404
    detail = "User not found"


class InvalidCredentials(AuthException):
    status_code = 401
    detail = "Invalid credentials"


class TokenNotFound(AuthException):
    status_code = 404
    detail = "Token not found"


class TokenAlreadyRevoked(AuthException):
    status_code = 409
    detail = "Token already revoked"


class UserHasNoRole(AuthException):
    status_code = 403
    detail = "User has no role"


class InvalidRole(AuthException):
    status_code = 500
    detail = "Invalid role configuration"


class InvalidScope(AuthException):
    status_code = 422
    detail = "Invalid scope"


class TokenExpired(AuthException):
    status_code = 401
    detail = "Token expired"


class ScopeEscalation(AuthException):
    status_code = 403
    detail = "Scope escalation not allowed"


class InvalidParentToken(AuthException):
    status_code = 403
    detail = "Invalid parent token"


class NonDelegableScope(AuthException):
    status_code = 403
    detail = "Non-delegable scope"


class InvalidExpiry(AuthException):
    status_code = 422
    detail = "Invalid expiry"


class TokenRevoked(AuthException):
    status_code = 401
    detail = "Token revoked"


class InvalidTokenName(AuthException):
    status_code = 422
    detail = "Invalid token name"


class ResourceNotFound(AuthException):
    status_code = 404
    detail = "Resource not found"


class PermissionDenied(AuthException):
    status_code = 403
    detail = "Permission denied"


class MissingResourceContext(AuthException):
    status_code = 500
    detail = "Missing resource context"


async def auth_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse(
        status_code=getattr(exc, "status_code", 500),
        content={"message": getattr(exc, "detail", "Authentication failed")},
    )


class MerchantException(Exception):
    status_code = 500
    detail = "Merchant request could not be processed"


class DuplicateMerchant(MerchantException):
    status_code = 409
    detail = "Merchant already exists"


class InvalidMerchantState(MerchantException):
    status_code = 409
    detail = "Merchant is not in a valid state for this action"


async def merchant_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse(
        status_code=getattr(exc, "status_code", 500),
        content={"message": getattr(exc, "detail", "Merchant request could not be processed")},
    )
