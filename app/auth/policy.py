from dataclasses import dataclass
from uuid import UUID
from app.auth.scopes import covers


@dataclass(frozen=True)
class Actor:
    user_id: UUID
    merchant_id: UUID | None
    scopes: list[str]
    jti: str
    token_type: str
    is_platform: bool


def decision(actor: Actor, required_scope, resource_merchant_id) -> tuple[bool, str]:
    if not any(covers(scope, required_scope) for scope in actor.scopes):
        return False, "missing_scope"
    if actor.is_platform:
        return True, "platform"
    if resource_merchant_id is None:
        return False, "missing_resource_merchant_id"
    if actor.merchant_id != resource_merchant_id:
        return False, "not_owner"
    return True, "owner"


def actor_type(actor: Actor) -> str:
    if actor.token_type == "api_key":
        return "api_key"
    return "platform_user" if actor.is_platform else "merchant_user"
