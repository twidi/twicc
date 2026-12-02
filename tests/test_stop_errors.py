import pytest
from openai_codex.generated.v2_all import CodexErrorInfo, CodexErrorInfoValue
from twicc.providers.stop_errors import (
    STOP_ERROR_CATEGORIES, claude_stop_error, codex_stop_error, http_status_stop_error,
)

def test_the_categories_are_the_seven_of_the_spec():
    assert STOP_ERROR_CATEGORIES == ("auth", "limit", "unavailable", "context", "refused", "provider", "crash")

@pytest.mark.parametrize(("error", "category"), [
    ("authentication_failed", "auth"), ("oauth_org_not_allowed", "auth"), ("verification_required", "auth"),
    ("cloud_credential_error", "auth"), ("rate_limit", "limit"), ("billing_error", "limit"),
    ("overloaded", "unavailable"), ("server_error", "unavailable"), ("invalid_request", "refused"),
    ("model_not_found", "refused"), ("account_on_hold", "refused"), ("max_output_tokens", "provider"),
    ("unknown", "provider"),
])
def test_every_claude_cli_value_maps_to_its_category(error, category):
    assert claude_stop_error(error) == category

def test_a_context_overflow_needs_the_api_error_marker():
    assert claude_stop_error("invalid_request", api_error="message_over_context_limit") == "context"
    assert claude_stop_error("invalid_request", api_error="something_else") == "refused"
    assert claude_stop_error("rate_limit", api_error="message_over_context_limit") == "limit"

@pytest.mark.parametrize(("error", "status", "category"), [
    ("unknown", 529, "unavailable"), (None, 401, "auth"), (None, 403, "auth"), ("future_value", 429, "limit"),
    ("unknown", 500, "unavailable"), (None, 599, "unavailable"), (None, 404, "refused"), (None, 400, "refused"),
    (None, 302, "provider"), (None, 600, "provider"), (None, None, "provider"),
])
def test_the_http_status_rule_applies_to_unknown_and_absent_errors(error, status, category):
    assert claude_stop_error(error, api_error_status=status) == category

def test_a_known_claude_value_wins_over_the_status():
    assert claude_stop_error("rate_limit", api_error_status=500) == "limit"

@pytest.mark.parametrize(("value", "category"), [
    ("unauthorized", "auth"), ("usageLimitExceeded", "limit"), ("rateLimitExceeded", "limit"),
    ("sessionBudgetExceeded", "limit"), ("apiKeySpendLimitExceeded", "limit"),
    ("projectSpendLimitExceeded", "limit"), ("organizationSpendLimitExceeded", "limit"),
    ("serverOverloaded", "unavailable"), ("internalServerError", "unavailable"),
    ("flexUnavailable", "unavailable"), ("policyCapacityUnavailable", "unavailable"),
    ("contextWindowExceeded", "context"), ("badRequest", "refused"), ("modelNotFound", "refused"),
    ("cyberPolicy", "refused"), ("bioPolicy", "refused"), ("misalignmentPolicyViolation", "refused"),
    ("inferenceHookDenied", "refused"),
    ("tooManyDenials", "refused"), ("threadRollbackFailed", "provider"), ("sandboxError", "provider"),
    ("other", "provider"), (None, "provider"),
])
def test_every_codex_error_info_value_maps_to_its_category(value, category):
    assert codex_stop_error(value) == category
    if value is not None:
        assert codex_stop_error(CodexErrorInfo.model_validate(value)) == category

def test_every_codex_enum_member_is_in_the_table():
    # A new SDK value must be classified on purpose: it reads "provider" until then.
    known = {member.value for member in CodexErrorInfoValue}
    assert known == {"contextWindowExceeded", "sessionBudgetExceeded", "usageLimitExceeded", "rateLimitExceeded",
                     "apiKeySpendLimitExceeded", "projectSpendLimitExceeded", "organizationSpendLimitExceeded",
                     "bioPolicy", "flexUnavailable", "serverOverloaded", "modelNotFound", "policyCapacityUnavailable",
                     "cyberPolicy", "misalignmentPolicyViolation", "tooManyDenials", "internalServerError",
                     "unauthorized", "badRequest", "threadRollbackFailed", "sandboxError", "other"}

@pytest.mark.parametrize(("value", "category"), [
    ({"httpConnectionFailed": {"httpStatusCode": 503}}, "unavailable"),
    ({"responseStreamConnectionFailed": {"httpStatusCode": 401}}, "auth"),
    ({"responseStreamDisconnected": {"httpStatusCode": 429}}, "limit"),
    ({"responseTooManyFailedAttempts": {"httpStatusCode": 400}}, "refused"),
    ({"httpConnectionFailed": {"httpStatusCode": None}}, "unavailable"),
    ({"responseStreamDisconnected": {}}, "unavailable"),
    ({"activeTurnNotSteerable": {"turnKind": "review"}}, "provider"),
])
def test_codex_object_variants_use_their_status_or_are_unavailable(value, category):
    assert codex_stop_error(value) == category
    assert codex_stop_error(CodexErrorInfo.model_validate(value)) == category

def test_the_unauthorized_check_wins():
    assert codex_stop_error("other", unauthorized=True) == "auth"
    assert codex_stop_error({"httpConnectionFailed": {"httpStatusCode": 503}}, unauthorized=True) == "auth"

def test_unknown_and_malformed_values_never_raise():
    for error in (5, ["rate_limit"], {"a": 1}, True, "constructor", "toString", ""):
        assert claude_stop_error(error) == "provider"
    for status in ("429", True, 4.29, -1, [429]):
        assert http_status_stop_error(status) == "provider"
        assert claude_stop_error("unknown", api_error_status=status) == "provider"
    for info in (5, [], {"a": 1}, {"a": 1, "b": 2}, "futureValue", "constructor"):
        assert codex_stop_error(info) == "provider"
    # A connection variant with a malformed body has no usable status: still a connection failure.
    assert codex_stop_error({"httpConnectionFailed": "x"}) == "unavailable"
    assert codex_stop_error({"httpConnectionFailed": {"httpStatusCode": "503"}}) == "unavailable"
    assert codex_stop_error({"httpConnectionFailed": {"httpStatusCode": True}}) == "unavailable"
