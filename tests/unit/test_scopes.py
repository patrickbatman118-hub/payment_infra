import pytest

from app.auth.scopes import (
    MERCHANT_ROLE_SCOPES,
    PLATFORM_ROLE_SCOPES,
    build_scopes,
    covers,
    is_subset,
    is_valid_scope,
)
from app.core.exceptions import InvalidRole, UserHasNoRole


class TestCovers:
    def test_wildcard_covers_anything(self):
        assert covers("*", "payments:read") is True
        assert covers("*", "payments:*") is True
        assert covers("*", "*") is True

    def test_exact_match(self):
        assert covers("payments:read", "payments:read") is True
        assert covers("payments:read", "payments:write") is False

    def test_resource_wildcard_covers_action(self):
        assert covers("payments:*", "payments:read") is True

    def test_resource_wildcard_does_not_cover_other_resource(self):
        assert covers("payments:*", "refunds:write") is False

    def test_specific_does_not_cover_wildcard(self):
        assert covers("payments:read", "payments:*") is False
        assert covers("payments:read", "*") is False
        assert covers("payments:*", "*") is False

    def test_prefix_bug_pay_wildcard_does_not_cover_payments_read(self):
        assert covers("pay:*", "payments:read") is False


class TestIsValidScope:
    @pytest.mark.parametrize(
        "bad_scope",
        ["payments", ":read", "*:read", "pay*:read", "", "payments:read:x"],
    )
    def test_rejects_malformed_scopes(self, bad_scope):
        assert is_valid_scope(bad_scope) is False

    def test_all_role_map_scopes_are_valid(self):
        for role_map in (MERCHANT_ROLE_SCOPES, PLATFORM_ROLE_SCOPES):
            for role, scopes in role_map.items():
                for scope in scopes:
                    assert is_valid_scope(scope) is True, f"{role}: {scope}"


class TestIsSubset:
    def test_empty_requested_returns_false(self):
        assert is_subset([], ["payments:read"]) is False

    def test_empty_parent_returns_false(self):
        assert is_subset(["payments:read"], []) is False

    def test_malformed_scope_returns_false(self):
        assert is_subset(["payments"], ["*"]) is False
        assert is_subset(["payments:read"], ["badscope"]) is False


class TestBuildScopes:
    def test_each_platform_role_returns_its_list(self):
        for role, expected in PLATFORM_ROLE_SCOPES.items():
            assert build_scopes(role, None) == expected

    def test_each_merchant_role_returns_its_list(self):
        for role, expected in MERCHANT_ROLE_SCOPES.items():
            assert build_scopes(None, role) == expected

    def test_returns_a_copy_platform_role(self):
        original = list(PLATFORM_ROLE_SCOPES["platform_support"])
        result = build_scopes("platform_support", None)
        result.append("extra:scope")
        assert PLATFORM_ROLE_SCOPES["platform_support"] == original

    def test_returns_a_copy_merchant_role(self):
        original = list(MERCHANT_ROLE_SCOPES["staff"])
        result = build_scopes(None, "staff")
        result.append("extra:scope")
        assert MERCHANT_ROLE_SCOPES["staff"] == original

    def test_no_roles_raises_user_has_no_role(self):
        with pytest.raises(UserHasNoRole):
            build_scopes(None, None)

    def test_unknown_role_raises_invalid_role(self):
        with pytest.raises(InvalidRole):
            build_scopes("unknown_platform", None)
        with pytest.raises(InvalidRole):
            build_scopes(None, "unknown_merchant")
