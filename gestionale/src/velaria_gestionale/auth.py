"""Identità demo firmate; nessun endpoint HTTP genera token per conto del cliente."""

from datetime import UTC, datetime, timedelta

import jwt

from .config import Settings

SCOPE = "polizze:read"
OPERATOR_SCOPE = "polizze:read:any"
CLIENTS_WRITE_SCOPE = "clienti:write"
CLAIMS_WRITE_SCOPE = "sinistri:write"


class InvalidIdentity(Exception):
    pass


class InsufficientScope(Exception):
    pass


def _issue_token(settings: Settings, subject: str, role: str, scope: str, minutes: int):
    if not settings.demo_auth:
        raise ValueError("Accessi demo disabilitati: impostare GESTIONALE_DEMO_AUTH=true")
    if not 1 <= minutes <= 60:
        raise ValueError("Durata del token ammessa: 1–60 minuti")
    now = datetime.now(UTC)
    return jwt.encode(
        {
            "iss": settings.issuer,
            "aud": settings.audience,
            "sub": subject,
            "role": role,
            "scope": scope,
            "iat": now,
            "nbf": now,
            "exp": now + timedelta(minutes=minutes),
        },
        settings.jwt_secret,
        algorithm="HS256",
    )


def issue_demo_token(settings: Settings, customer: str, *, minutes=15):
    return _issue_token(settings, customer, "cliente", SCOPE, minutes)


def issue_operator_token(
    settings: Settings, operator: str, *, minutes=15, manage_customers=False, manage_claims=False
):
    scope = OPERATOR_SCOPE + (f" {CLIENTS_WRITE_SCOPE}" if manage_customers else "")
    scope += f" {CLAIMS_WRITE_SCOPE}" if manage_claims else ""
    return _issue_token(settings, operator, "operatore", scope, minutes)


def verify_token(
    settings: Settings, token: str, *, role="cliente", manage_customers=False, manage_claims=False
):
    if not settings.demo_auth:
        raise InvalidIdentity()
    try:
        claims = jwt.decode(
            token,
            settings.jwt_secret,
            algorithms=["HS256"],
            issuer=settings.issuer,
            audience=settings.audience,
            options={"require": ["iss", "aud", "sub", "iat", "nbf", "exp"]},
        )
    except jwt.InvalidTokenError as error:
        raise InvalidIdentity() from error
    if not isinstance(claims["sub"], str) or not claims["sub"]:
        raise InvalidIdentity()
    required_scope = {"cliente": SCOPE, "operatore": OPERATOR_SCOPE}.get(role)
    # I token cliente della v0.1 senza role restano validi soltanto per /me.
    if claims.get("role", "cliente") != role or required_scope is None:
        raise InsufficientScope()
    scope = claims.get("scope")
    if not isinstance(scope, str) or required_scope not in scope.split():
        raise InsufficientScope()
    if manage_customers and (role != "operatore" or CLIENTS_WRITE_SCOPE not in scope.split()):
        raise InsufficientScope()
    if manage_claims and (role != "operatore" or CLAIMS_WRITE_SCOPE not in scope.split()):
        raise InsufficientScope()
    return claims["iss"], claims["sub"]
