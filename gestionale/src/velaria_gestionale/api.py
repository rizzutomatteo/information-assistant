"""Letture per l'assistente e scritture anagrafiche riservate alla gestione operatore."""

from typing import Annotated

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .auth import InsufficientScope, InvalidIdentity, verify_token
from .config import Settings
from .database import (
    CustomerConflict,
    CustomerNotFound,
    Database,
    NotFound,
    NotReady,
    OperatorDisabled,
)
from .models import (
    ClaimInput,
    ClaimsResponse,
    CreatedClaimResponse,
    CustomerInput,
    CustomerRecordResponse,
    CustomersResponse,
    CustomerUpdate,
    DetailResponse,
    EmailLookup,
    EmailMatchResponse,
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
    writer = Database(settings.anagrafica_database) if settings.anagrafica_database else None
    app = FastAPI(
        title="Gestionale assicurativo simulato",
        version="0.2.0",
        description=(
            "Cliente: /v1/me. Operatore autorizzato: /v1/clienti. "
            "Creazione e modifica anagrafiche: scope clienti:write e connessione dedicata."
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

    @app.exception_handler(CustomerConflict)
    async def conflicting_customer(request, error):
        return JSONResponse(status_code=409, content={"detail": str(error)})

    @app.exception_handler(NotReady)
    @app.exception_handler(psycopg.Error)
    async def unavailable(request, error):
        # Non esporre DSN, query o dettagli dei record in risposta a un errore SQL.
        return JSONResponse(status_code=503, content={"detail": "Gestionale non disponibile"})

    def identity(credentials, role, *, manage_customers=False, manage_claims=False):
        unauthorized = HTTPException(
            status_code=401,
            detail="Accesso non valido o scaduto",
            headers={"WWW-Authenticate": "Bearer"},
        )
        if credentials is None:
            raise unauthorized
        try:
            return verify_token(
                settings,
                credentials.credentials,
                role=role,
                manage_customers=manage_customers,
                manage_claims=manage_claims,
            )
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

    def customer_manager(
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    ):
        issuer, subject = identity(credentials, "operatore", manage_customers=True)
        operator = db.operator_for_identity(issuer, subject)
        if operator is None:
            raise HTTPException(status_code=403, detail="Operatore non autorizzato")
        if writer is None:
            raise HTTPException(status_code=503, detail="Gestione anagrafica non configurata")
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

    def claims_manager(
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    ):
        issuer, subject = identity(credentials, "operatore", manage_claims=True)
        operator = db.operator_for_identity(issuer, subject)
        if operator is None:
            raise HTTPException(403, "Operatore non autorizzato")
        if writer is None:
            raise HTTPException(503, "Gestione sinistri non configurata")
        return operator

    customer_dependency = Annotated[str, Depends(current_customer)]
    operator_dependency = Annotated[dict, Depends(current_operator)]
    manager_dependency = Annotated[dict, Depends(customer_manager)]
    claims_manager_dependency = Annotated[dict, Depends(claims_manager)]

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
        q: Annotated[
            str, Query(max_length=254, description="ID, nome, email o numero polizza")
        ] = "",
        limite: Annotated[int, Query(ge=1, le=100)] = 20,
        offset: Annotated[int, Query(ge=0)] = 0,
    ):
        return operator_access(
            operator,
            "cerca_clienti",
            lambda: db.customers(q, limit=limite, offset=offset),
        )

    @app.post("/v1/clienti/ricerca-email", response_model=EmailMatchResponse, tags=["operatore"])
    def customer_email(body: EmailLookup, operator: operator_dependency):
        result = db.customer_by_email(body.email)
        db.record_operator_access(
            operator,
            "cerca_cliente_email",
            customer=result.cliente.id if result.cliente else None,
        )
        return result

    @app.get("/v1/clienti/{cliente_id}", response_model=CustomerRecordResponse, tags=["anagrafica"])
    def customer_record(cliente_id: str, operator: operator_dependency):
        return operator_access(
            operator,
            "dettaglio_cliente",
            lambda: db.customer_record(cliente_id),
            customer=cliente_id,
        )

    @app.post(
        "/v1/clienti", response_model=CustomerRecordResponse, status_code=201, tags=["anagrafica"]
    )
    def create_customer(body: CustomerInput, operator: manager_dependency):
        return writer.save_customer(body, operator)

    @app.put("/v1/clienti/{cliente_id}", response_model=CustomerRecordResponse, tags=["anagrafica"])
    def update_customer(cliente_id: str, body: CustomerUpdate, operator: manager_dependency):
        return writer.save_customer(body, operator, customer=cliente_id, revision=body.revisione)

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

    @app.post(
        "/v1/clienti/{cliente_id}/polizze/{numero}/sinistri",
        response_model=CreatedClaimResponse,
        status_code=201,
        tags=["sinistri"],
    )
    def create_claim(
        cliente_id: str, numero: str, body: ClaimInput, operator: claims_manager_dependency
    ):
        return writer.create_claim(cliente_id, numero, body, operator)

    return app
