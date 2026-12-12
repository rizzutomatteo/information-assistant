from dataclasses import replace
from datetime import UTC, datetime, timedelta

import jwt
import pytest

from velaria_gestionale.auth import (
    InsufficientScope,
    InvalidIdentity,
    issue_demo_token,
    issue_operator_token,
    verify_token,
)
from velaria_gestionale.config import Settings

SETTINGS = Settings(database="postgresql://example/db", jwt_secret="a" * 64, demo_auth=True)


def test_demo_off_by_default():
    settings = replace(SETTINGS, demo_auth=False)
    with pytest.raises(ValueError, match="disabilitati"):
        issue_demo_token(settings, "cli-01")
    with pytest.raises(InvalidIdentity):
        verify_token(settings, issue_demo_token(SETTINGS, "cli-01"))


def test_valid_token_uses_real_clock():
    token = issue_demo_token(SETTINGS, "cli-01")
    assert verify_token(SETTINGS, token) == (SETTINGS.issuer, "cli-01")
    claims = jwt.decode(
        token, SETTINGS.jwt_secret, algorithms=["HS256"], audience=SETTINGS.audience
    )
    assert claims["exp"] - claims["iat"] == 900
    assert abs(claims["iat"] - datetime.now(UTC).timestamp()) < 5


@pytest.mark.parametrize(
    "change",
    [
        {"iss": "altro"},
        {"aud": "altro"},
        {"exp": 1},
        {"sub": None},
        {"nbf": int((datetime.now(UTC) + timedelta(days=1)).timestamp())},
    ],
)
def test_wrong_claims_rejected(change):
    token = issue_demo_token(SETTINGS, "cli-01")
    claims = jwt.decode(token, options={"verify_signature": False})
    token = jwt.encode({**claims, **change}, SETTINGS.jwt_secret, algorithm="HS256")
    with pytest.raises(InvalidIdentity):
        verify_token(SETTINGS, token)


@pytest.mark.parametrize("missing", ["iss", "aud", "sub", "iat", "nbf", "exp"])
def test_required_claims(missing):
    claims = jwt.decode(issue_demo_token(SETTINGS, "cli-01"), options={"verify_signature": False})
    del claims[missing]
    with pytest.raises(InvalidIdentity):
        verify_token(SETTINGS, jwt.encode(claims, SETTINGS.jwt_secret, algorithm="HS256"))


def test_forged_and_unsigned_rejected():
    claims = jwt.decode(issue_demo_token(SETTINGS, "cli-01"), options={"verify_signature": False})
    for token in (
        jwt.encode(claims, "b" * 64, algorithm="HS256"),
        jwt.encode(claims, key="", algorithm="none"),
        "not-a-jwt",
    ):
        with pytest.raises(InvalidIdentity):
            verify_token(SETTINGS, token)


def test_missing_scope_rejected():
    claims = jwt.decode(issue_demo_token(SETTINGS, "cli-01"), options={"verify_signature": False})
    claims["scope"] = "altro:read"
    with pytest.raises(InsufficientScope):
        verify_token(SETTINGS, jwt.encode(claims, SETTINGS.jwt_secret, algorithm="HS256"))


def test_operator_requires_distinct_role_and_scope():
    token = issue_operator_token(SETTINGS, "op-01")
    assert verify_token(SETTINGS, token, role="operatore") == (SETTINGS.issuer, "op-01")
    with pytest.raises(InsufficientScope):
        verify_token(SETTINGS, token)
    with pytest.raises(InsufficientScope):
        verify_token(SETTINGS, issue_demo_token(SETTINGS, "cli-01"), role="operatore")


@pytest.mark.parametrize("role", ["cliente", "operatore"])
def test_role_claim_mandatory_for_elevated_access(role):
    claims = jwt.decode(issue_demo_token(SETTINGS, "cli-01"), options={"verify_signature": False})
    claims["scope"] = "polizze:read polizze:read:any"
    claims["role"] = role
    token = jwt.encode(claims, SETTINGS.jwt_secret, algorithm="HS256")
    wrong_role = "operatore" if role == "cliente" else "cliente"
    with pytest.raises(InsufficientScope):
        verify_token(SETTINGS, token, role=wrong_role)


def test_legacy_token_is_only_accepted_for_customer_routes():
    claims = jwt.decode(issue_demo_token(SETTINGS, "cli-01"), options={"verify_signature": False})
    del claims["role"]
    claims["scope"] = "polizze:read polizze:read:any"
    token = jwt.encode(claims, SETTINGS.jwt_secret, algorithm="HS256")
    assert verify_token(SETTINGS, token) == (SETTINGS.issuer, "cli-01")
    with pytest.raises(InsufficientScope):
        verify_token(SETTINGS, token, role="operatore")
