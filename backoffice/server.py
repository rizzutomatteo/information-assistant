"""Pannello operatore del prototipo. Nessun endpoint invia email."""

import hmac
import logging
import re
import secrets
import time
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from servizio import ErroreServizio, Servizio

log = logging.getLogger(__name__)
COOKIE = "velaria_operatore"
CLIENTE_PATTERN = r"^cli-[A-Za-z0-9._-]{1,60}$"


class Accesso(BaseModel):
    model_config = ConfigDict(extra="forbid")
    utente: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=200)


class Mail(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    cliente: str | None = Field(default=None, pattern=CLIENTE_PATTERN)
    mittente: str = Field(max_length=254, pattern=r'^[^@\s<>"]+@[^@\s<>"]+\.[^@\s<>"]+$')
    oggetto: str = Field(min_length=1, max_length=300)
    testo: str = Field(min_length=1, max_length=20000)
    id: str = Field(default="", max_length=100)
    thread: str = Field(default="", max_length=100)
    message_id: str = Field(default="", max_length=300)


class Approvazione(BaseModel):
    model_config = ConfigDict(extra="forbid")
    testo: str = Field(min_length=1, max_length=12000)


class Mittente(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    email: str = Field(max_length=254, pattern=r'^[^@\s<>"]+@[^@\s<>"]+\.[^@\s<>"]+$')


class Cliente(Mittente):
    nome: str = Field(min_length=1, max_length=100)
    cognome: str = Field(min_length=1, max_length=100)
    telefono: str = Field(default="", max_length=40)


class ModificaCliente(Cliente):
    revisione: int = Field(ge=1)


def valida_cliente(cliente):
    if not re.fullmatch(CLIENTE_PATTERN, cliente):
        raise HTTPException(422, "Cliente non valido.")


def crea_app(servizio=None):
    servizio = servizio or Servizio()
    app = FastAPI(title="Velaria — Back office", version="0.1.0")
    sessioni, tentativi = {}, {}

    @app.middleware("http")
    async def cache_privata(richiesta, call_next):
        try:
            risposta = await call_next(richiesta)
        except Exception as errore:
            # Non lasciare che una risposta SDK contenente dati personali finisca nel log.
            log.warning("Back office: %s", type(errore).__name__)
            risposta = JSONResponse(
                status_code=502,
                content={"detail": "Servizio esterno non disponibile. Riprova tra poco."},
            )
        risposta.headers["Cache-Control"] = "no-store"
        return risposta

    @app.exception_handler(ErroreServizio)
    async def errore_servizio(richiesta, errore):
        return JSONResponse(status_code=errore.status, content={"detail": errore.messaggio})

    def operatore(richiesta: Request):
        token = richiesta.cookies.get(COOKIE)
        if not token or sessioni.get(token, 0) <= time.monotonic():
            sessioni.pop(token, None)
            raise HTTPException(401, "Serve l'accesso operatore.")
        servizio.verifica_operatore()

    @app.get("/salute")
    def salute():
        return {"ok": True}

    @app.get("/", include_in_schema=False)
    def pagina():
        return FileResponse(Path(__file__).parent / "pagine/operatore.html")

    @app.get("/gestionale", include_in_schema=False)
    def pagina_gestionale():
        return FileResponse(Path(__file__).parent / "pagine/gestionale.html")

    @app.post("/api/accesso", status_code=204)
    def accesso(corpo: Accesso, richiesta: Request, risposta: Response):
        indirizzo = richiesta.client.host if richiesta.client else "locale"
        ora = time.monotonic()
        precedenti = [t for t in tentativi.get(indirizzo, []) if ora - t < 900]
        tentativi[indirizzo] = precedenti
        if len(precedenti) >= 5:
            raise HTTPException(429, "Troppi tentativi: riprova tra qualche minuto.")
        config = servizio.config
        if not config.password:
            raise HTTPException(503, "Accesso operatore non configurato.")
        utente_ok = hmac.compare_digest(corpo.utente.encode(), config.utente.encode())
        password_ok = hmac.compare_digest(corpo.password.encode(), config.password.encode())
        if not (utente_ok and password_ok):
            precedenti.append(ora)
            raise HTTPException(401, "Utente o password non validi.")
        servizio.verifica_operatore()
        tentativi.pop(indirizzo, None)
        token = secrets.token_urlsafe(32)
        sessioni[token] = ora + 8 * 3600
        risposta.set_cookie(
            COOKIE, token, httponly=True, secure=True, samesite="strict", max_age=8 * 3600
        )

    @app.post("/api/uscita", status_code=204)
    def uscita(richiesta: Request, risposta: Response):
        sessioni.pop(richiesta.cookies.get(COOKIE), None)
        risposta.delete_cookie(COOKIE, httponly=True, secure=True, samesite="strict")

    @app.get("/api/stato", dependencies=[Depends(operatore)])
    def stato():
        return servizio.stato()

    @app.get("/api/clienti", dependencies=[Depends(operatore)])
    def clienti(q: str = ""):
        if len(q) > 254:
            raise HTTPException(422, "Ricerca troppo lunga.")
        return servizio.clienti(q)

    @app.post("/api/mittente", dependencies=[Depends(operatore)])
    def associa_mittente(corpo: Mittente):
        return servizio.mittente_cliente(corpo.email)

    @app.get("/api/clienti/{cliente}/polizze", dependencies=[Depends(operatore)])
    def polizze(cliente: str):
        valida_cliente(cliente)
        return servizio.contesto_cliente(cliente)

    @app.get("/api/gestionale/clienti", dependencies=[Depends(operatore)])
    def anagrafica_clienti(
        q: str = Query(default="", max_length=254),
        limite: int = Query(default=20, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
    ):
        return servizio.clienti(q, limite=limite, offset=offset)

    @app.get("/api/gestionale/clienti/{cliente}", dependencies=[Depends(operatore)])
    def scheda_cliente(cliente: str):
        valida_cliente(cliente)
        return servizio.scheda_cliente(cliente)

    @app.post("/api/gestionale/clienti", status_code=201, dependencies=[Depends(operatore)])
    def crea_cliente(corpo: Cliente):
        return servizio.salva_cliente(corpo.model_dump())

    @app.put("/api/gestionale/clienti/{cliente}", dependencies=[Depends(operatore)])
    def modifica_cliente(cliente: str, corpo: ModificaCliente):
        valida_cliente(cliente)
        return servizio.salva_cliente(corpo.model_dump(), cliente)

    @app.get("/api/mail", dependencies=[Depends(operatore)])
    def mail():
        return {"mail": servizio.mail()}

    @app.post("/api/anteprime", status_code=201, dependencies=[Depends(operatore)])
    def anteprima(corpo: Mail):
        mail = corpo.model_dump(exclude={"cliente"})
        return servizio.anteprima(mail, corpo.cliente)

    @app.post("/api/anteprime/{identificativo}/applica", dependencies=[Depends(operatore)])
    def applica(identificativo: str, corpo: Approvazione):
        return servizio.applica(identificativo, corpo.testo)

    return app


app = crea_app()
