from app.core.exceptions import UserHasNoRole, InvalidRole

PLATFORM_ROLE_SCOPES: dict[str, list[str]] = {
    "platform_admin": ["*"],
    "platform_risk": ["fraud:*", "payments:read", "disputes:read"],
    "platform_settlement": ["settlements:*", "payments:read"],
    "platform_support": ["payments:read", "refunds:read", "disputes:read", "customers:read"]

}

MERCHANT_ROLE_SCOPES: dict[str, list[str]] = {
    "merchant_admin": ["tokens:issue", "users:invite", "payments:read"],
    "refund_manager": ["refund:read"],
    "settlement_viewer": ["settlements:read"],
    "staff": ["payments:read"],
}

NON_DELEGABLE_FOR_KEYS = {"tokens:issue", "users:invite"}
API_KEY_DEFAULT_DAYS = 90
API_KEY_MAX_DAYS = 365


def build_scopes(platform_role: str | None, merchant_role: str | None) -> list[str]:
    if platform_role:
        if not platform_role in PLATFORM_ROLE_SCOPES:
            raise InvalidRole()
        return PLATFORM_ROLE_SCOPES[platform_role].copy()
    elif merchant_role:
        if not merchant_role in MERCHANT_ROLE_SCOPES:
            raise InvalidRole()
        return MERCHANT_ROLE_SCOPES[merchant_role].copy()
    else:
        raise UserHasNoRole()


def is_valid_scope(scope: str) -> bool:
    if scope == "*":
        return True
    parts = scope.split(":")
    if len(parts) != 2:
        return False
    resource, action = parts
    if not resource or not action:
        return False
    if resource == "*" or "*" in resource:
        return False
    if "*" in action and action != "*":
        return False
    return True


def covers(parent_scope: str, child_scope: str) -> bool:
    if not is_valid_scope(parent_scope) or not is_valid_scope(child_scope):
        return False
    if parent_scope == "*":
        return True
    if parent_scope == child_scope:
        return True
    if parent_scope.endswith(":*"):
        parent_resource = parent_scope.split(":")[0]
        child_resource = child_scope.split(":")[0]
        return parent_resource == child_resource
    return False


def is_subset(requested: list[str], parent_scopes: list[str]) -> bool:
    if not requested or not parent_scopes:
        return False
    if any(not covers(scope, scope) for scope in requested + parent_scopes):
        return False
    return all(
        any(covers(parent, child) for parent in parent_scopes)
        for child in requested
    )
