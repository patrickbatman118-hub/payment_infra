import pytest
from fastapi.routing import APIRoute
from sqlalchemy import select

from app.auth.service import get_current_actor, require_scope
from app.auth.utils import decode_access_token
from app.main import app
from app.models import AuditLog

ALLOWLIST_PATHS = {
    "/login",
    "/auth/login",
    "/register",
    "/docs",
    "/docs/oauth2-redirect",
    "/openapi.json",
    "/redoc",
    "/health",
    "/health/ready",
}


def _collect_dependencies(dependant) -> list:
    calls = []
    if dependant is None:
        return calls
    if dependant.call is not None:
        calls.append(dependant.call)
    for sub in getattr(dependant, "dependencies", []):
        calls.extend(_collect_dependencies(sub))
    return calls


def _is_protected_route(route: APIRoute) -> bool:
    deps = _collect_dependencies(route.dependant)
    return any(
        d is get_current_actor or isinstance(d, require_scope)
        for d in deps
    )


def _iter_api_routes(routes):
    for route in routes:
        if isinstance(route, APIRoute):
            yield route
        elif hasattr(route, "original_router"):
            yield from _iter_api_routes(route.original_router.routes)
        elif hasattr(route, "routes"):
            yield from _iter_api_routes(route.routes)


def test_all_non_allowlisted_routes_are_protected():
    unprotected = []
    for route in _iter_api_routes(app.routes):
        if route.path in ALLOWLIST_PATHS:
            continue
        if not _is_protected_route(route):
            unprotected.append(f"{','.join(sorted(route.methods or []))} {route.path}")

    assert not unprotected, f"Unprotected routes found: {unprotected}"


@pytest.mark.asyncio
async def test_audit_logs_exist_for_allowed_and_denied_api_calls(
    api_client, db_session, seeded_env, login_as
):
    admin_tok = await login_as(seeded_env.users["merchant_admin"].email, seeded_env.password)
    admin_jti = decode_access_token(admin_tok)["jti"]

    allowed_resp = await api_client.post(
        "/auth/tokens",
        headers={"Authorization": f"Bearer {admin_tok}"},
        json={
            "requested_scopes": ["tokens:issue"],
            "token_type": "session",
            "expires_in_minutes": 10,
        },
    )
    assert allowed_resp.status_code == 200

    staff_tok = await login_as(seeded_env.users["staff"].email, seeded_env.password)
    staff_jti = decode_access_token(staff_tok)["jti"]

    denied_resp = await api_client.post(
        "/auth/tokens",
        headers={"Authorization": f"Bearer {staff_tok}"},
        json={
            "requested_scopes": ["payments:read"],
            "token_type": "session",
            "expires_in_minutes": 10,
        },
    )
    assert denied_resp.status_code == 403

    res = await db_session.execute(
        select(AuditLog).where(AuditLog.token_jti.in_([admin_jti, staff_jti]))
    )
    logs_by_jti = {row.token_jti: row for row in res.scalars().all()}

    assert logs_by_jti[admin_jti].policy_decision == "allowed"
    assert logs_by_jti[staff_jti].policy_decision == "denied"
