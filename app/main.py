# app/main.py
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from app.core.exceptions import PaymentInfraException, payment_infra_exception_handler, AuthException, \
    auth_exception_handler, MerchantException, merchant_exception_handler
from app.core.logging import logger
from app.payments import router as payment_router
from app.auth import router as auth_router
from app.merchants import router as merchant_router
from app.core import health as health_router
from app.core.middleware import RequestIdMiddleware

app = FastAPI()
app.add_middleware(RequestIdMiddleware)
app.include_router(payment_router.router)
app.include_router(auth_router.router)
app.include_router(merchant_router.router)
app.include_router(health_router.router)

app.add_exception_handler(PaymentInfraException, payment_infra_exception_handler)
app.add_exception_handler(AuthException, auth_exception_handler)
app.add_exception_handler(MerchantException, merchant_exception_handler)


@app.exception_handler(Exception)
async def unhandled_exception_handler(request, exc):
    logger.error("unhandled_exception", error_type=type(exc).__name__)
    return JSONResponse(status_code=500, content={"message": "Internal server error"})
