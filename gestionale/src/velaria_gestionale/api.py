"""API di sola lettura per il futuro adattatore dell'assistente."""

from typing import Annotated

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .auth import InsufficientScope, InvalidIdentity, verify_token
from .config import Settings
from .database import CustomerNotFound, Database, NotFound, NotReady, OperatorDisabled
from .models import (
    ClaimsResponse,
    CustomersResponse,
    DetailResponse,
    InstalmentsResponse,
    OperatorClaimsResponse,
    OperatorDetailResponse,
    OperatorInstalmentsResponse,
    OperatorPoliciesResponse,
    PoliciesResponse,
)

bearer = HTTPBearer(auto_error=False)


def create_app(settings: Settings, database=None):
    db = database or Database(settings.database)
    app = FastAPI(
        title="Gestionale assicurativo simulato",
        version="0.2.0",
        description=(
            "API di lettura sui clienti fittizi del golden set. "
            "Cliente: /v1/me. Operatore autorizzato: /v1/clienti. Accessi demo espliciti."
        ),
    )

    @app.middleware("http")
    async def no_store(request: Request, call_next):
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(NotFound)
    async def not_found(request, error):
        return JSONResponse(status_code=404, content={"detail": "Polizza non trovata"})

    @app.exception_handler(CustomerNotFound)
    async def customer_not_found(request, error):
        return JSONResponse(status_code=404, content={"detail": "Cliente non trovato"})

    @app.exception_handler(OperatorDisabled)
    async def disabled_operator(request, error):
        return JSONResponse(status_code=403, content={"detail": "Operatore non autorizzato"})

    @app.exception_handler(NotReady)
    @app.exception_handler(psycopg.Error)
    async def unavailable(request, error):
        # Non esporre DSN, query o dettagli dei record in risposta a un errore SQL.
        return JSONResponse(status_code=503, content={"detail": "Gestionale non disponibile"})

    def identity(credentials, role):
        unauthorized = HTTPException(
            status_code=401,
            detail="Accesso non valido o scaduto",
            headers={"WWW-Authenticate": "Bearer"},
        )
        if credentials is None:
            raise unauthorized
        try:
            return verify_token(settings, credentials.credentials, role=role)
        except InvalidIdentity:
            raise unauthorized from None
        except InsufficientScope:
            raise HTTPException(status_code=403, detail="Permessi insufficienti") from None

    def current_customer(
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    ):
        issuer, subject = identity(credentials, "cliente")
        customer = db.customer_for_identity(issuer, subject)
        if customer is None:
            raise HTTPException(status_code=403, detail="Cliente non associato")
        return customer

    def current_operator(
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    ):
        issuer, subject = identity(credentials, "operatore")
        operator = db.operator_for_identity(issuer, subject)
        if operator is None:
            raise HTTPException(status_code=403, detail="Operatore non autorizzato")
        return operator

    def operator_access(actor, action, callback, *, customer=None, number=None):
        try:
            value = callback()
        except NotFound:
            db.record_operator_access(actor, action, customer=customer, number=number, status=404)
            raise
        # Se il registro non è scrivibile, non viene restituito il contenuto consultato.
        db.record_operator_access(actor, action, customer=customer, number=number)
        return value

    customer_dependency = Annotated[str, Depends(current_customer)]
    operator_dependency = Annotated[dict, Depends(current_operator)]

    @app.get("/salute", tags=["servizio"])
    def health():
        meta = db.status()["meta"]
        return {"status": "ok", "data_riferimento": meta["data_riferimento"]}

    @app.get("/v1/me/polizze", response_model=PoliciesResponse, tags=["polizze"])
    def policies(customer: customer_dependency):
        return db.policies(customer)

    @app.get("/v1/me/polizze/{numero}", response_model=DetailResponse, tags=["polizze"])
    def detail(numero: str, customer: customer_dependency):
        return db.policy(customer, numero)

    @app.get(
        "/v1/me/polizze/{numero}/rate",
        response_model=InstalmentsResponse,
        tags=["polizze"],
    )
    def instalments(numero: str, customer: customer_dependency):
        return db.instalments(customer, numero)

    @app.get(
        "/v1/me/polizze/{numero}/sinistri",
        response_model=ClaimsResponse,
        tags=["polizze"],
    )
    def claims(
        numero: str,
        customer: customer_dependency,
        solo_aperti: Annotated[
            bool, Query(description="Esclude liquidati, respinti e chiusi")
        ] = False,
    ):
        return db.claims(customer, numero, open_only=solo_aperti)

    @app.get("/v1/clienti", response_model=CustomersResponse, tags=["operatore"])
    def customers(
        operator: operator_dependency,
        q: Annotated[str, Query(max_length=120, description="ID, nome o numero polizza")] = "",
        limite: Annotated[int, Query(ge=1, le=100)] = 20,
        offset: Annotated[int, Query(ge=0)] = 0,
    ):
        return operator_access(
            operator,
            "cerca_clienti",
            lambda: db.customers(q, limit=limite, offset=offset),
        )

    @app.get(
        "/v1/clienti/{cliente_id}/polizze",
        response_model=OperatorPoliciesResponse,
        tags=["operatore"],
    )
    def customer_policies(cliente_id: str, operator: operator_dependency):
        result = operator_access(
            operator,
            "elenca_polizze",
            lambda: db.policies(cliente_id),
            customer=cliente_id,
        )
        return OperatorPoliciesResponse(**result.model_dump(), cliente_id=cliente_id)

    @app.get(
        "/v1/clienti/{cliente_id}/polizze/{numero}",
        response_model=OperatorDetailResponse,
        tags=["operatore"],
    )
    def customer_detail(cliente_id: str, numero: str, operator: operator_dependency):
        result = operator_access(
            operator,
            "dettaglio_polizza",
            lambda: db.policy(cliente_id, numero),
            customer=cliente_id,
            number=numero,
        )
        return OperatorDetailResponse(**result.model_dump(), cliente_id=cliente_id)

    @app.get(
        "/v1/clienti/{cliente_id}/polizze/{numero}/rate",
        response_model=OperatorInstalmentsResponse,
        tags=["operatore"],
    )
    def customer_instalments(cliente_id: str, numero: str, operator: operator_dependency):
        result = operator_access(
            operator,
            "rate",
            lambda: db.instalments(cliente_id, numero),
            customer=cliente_id,
            number=numero,
        )
        return OperatorInstalmentsResponse(**result.model_dump(), cliente_id=cliente_id)

    @app.get(
        "/v1/clienti/{cliente_id}/polizze/{numero}/sinistri",
        response_model=OperatorClaimsResponse,
        tags=["operatore"],
    )
    def customer_claims(
        cliente_id: str,
        numero: str,
        operator: operator_dependency,
        solo_aperti: Annotated[
            bool, Query(description="Esclude liquidati, respinti e chiusi")
        ] = False,
    ):
        result = operator_access(
            operator,
            "sinistri",
            lambda: db.claims(cliente_id, numero, open_only=solo_aperti),
            customer=cliente_id,
            number=numero,
        )
        return OperatorClaimsResponse(**result.model_dump(), cliente_id=cliente_id)

    return app
