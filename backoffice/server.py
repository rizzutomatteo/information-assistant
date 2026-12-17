"""Pannello operatore: conversazioni, revisione e invio esplicito, anagrafica clienti."""

import hmac
import logging
import re
import secrets
import time
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from typing import Literal
from uuid import UUID

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from conversazioni import STATI, CodaConversazioni
from servizio import ErroreServizio, Servizio

log = logging.getLogger(__name__)
COOKIE = "velaria_operatore"
CLIENTE_PATTERN = r"^cli-[A-Za-z0-9._-]{1,60}$"
CARTELLA = Path(__file__).resolve().parent
TEMA_CONDIVISO = CARTELLA / "tema"
if not TEMA_CONDIVISO.is_dir():
    TEMA_CONDIVISO = CARTELLA.parent / "assistente/src/assistente/sito/statico"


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


class NuovoSinistro(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    id_richiesta: UUID
    data_evento: date
    garanzia: str = Field(min_length=1, max_length=200)
    descrizione: str = Field(min_length=1, max_length=4000)
    referente: str = Field(min_length=1, max_length=150)
    telefono_referente: str = Field(min_length=1, max_length=40)


class BozzaConversazione(BaseModel):
    model_config = ConfigDict(extra="forbid")
    testo: str = Field(max_length=12000)
    versione: str = Field(pattern=r"^[0-9a-f]{64}$")
    revisione: int = Field(ge=1)


class InvioConversazione(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    testo: str = Field(min_length=1, max_length=12000)
    revisione: int = Field(ge=1)
    appuntamento: bool = False


class AzioneConversazione(BaseModel):
    model_config = ConfigDict(extra="forbid")
    azione: Literal["rigenera", "rimanda", "concludi", "riapri", "includi"]
    revisione: int = Field(ge=1)


def valida_cliente(cliente):
    if not re.fullmatch(CLIENTE_PATTERN, cliente):
        raise HTTPException(422, "Cliente non valido.")


def crea_app(servizio=None, coda=None):
    servizio = servizio or Servizio()
    coda = coda or CodaConversazioni(servizio)

    @asynccontextmanager
    async def lifespan(app):
        if servizio.config.automazione_posta:
            coda.avvia()
        try:
            yield
        finally:
            coda.ferma()

    app = FastAPI(title="Velaria — Back office", version="0.2.0", lifespan=lifespan)
    app.mount("/tema", StaticFiles(directory=TEMA_CONDIVISO), name="tema")
    app.mount("/statico", StaticFiles(directory=CARTELLA / "statico"), name="statico")
    app.state.coda = coda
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
        return FileResponse(CARTELLA / "pagine/conversazioni.html")

    @app.get("/gestionale", include_in_schema=False)
    def pagina_gestionale():
        return FileResponse(CARTELLA / "pagine/gestionale.html")

    @app.get("/domande", include_in_schema=False)
    def pagina_domande():
        return FileResponse(CARTELLA / "pagine/domande.html")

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

    @app.get("/api/chat/senza-risposta", dependencies=[Depends(operatore)])
    def log_chat(
        limite: int = Query(default=30, ge=1, le=100),
        prima_di: int | None = Query(default=None, ge=1, le=2**63 - 1),
    ):
        return servizio.chat_senza_risposta(limite, prima_di)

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

    @app.get(
        "/api/gestionale/clienti/{cliente}/polizze/{polizza}/sinistri",
        dependencies=[Depends(operatore)],
    )
    def sinistri(cliente: str, polizza: str):
        valida_cliente(cliente)
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,60}", polizza):
            raise HTTPException(422, "Polizza non valida.")
        return servizio.sinistri(cliente, polizza)

    @app.post(
        "/api/gestionale/clienti/{cliente}/polizze/{polizza}/sinistri",
        status_code=201,
        dependencies=[Depends(operatore)],
    )
    def crea_sinistro(cliente: str, polizza: str, corpo: NuovoSinistro):
        valida_cliente(cliente)
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,60}", polizza):
            raise HTTPException(422, "Polizza non valida.")
        return servizio.sinistri(cliente, polizza, corpo.model_dump(mode="json"))

    @app.post("/api/anteprime", status_code=201, dependencies=[Depends(operatore)])
    def anteprima(corpo: Mail):
        mail = corpo.model_dump(exclude={"cliente"})
        return servizio.anteprima(mail, corpo.cliente)

    @app.post("/api/anteprime/{identificativo}/applica", dependencies=[Depends(operatore)])
    def applica(identificativo: str, corpo: Approvazione):
        return servizio.applica(identificativo, corpo.testo)

    @app.get("/api/conversazioni", dependencies=[Depends(operatore)])
    def conversazioni(stato: str = "", q: str = Query(default="", max_length=254)):
        if stato and stato not in STATI:
            raise HTTPException(422, "Stato non valido.")
        return coda.elenco(stato, q)

    @app.post("/api/conversazioni/sincronizza", status_code=202, dependencies=[Depends(operatore)])
    def sincronizza():
        coda.richiedi_sync()
        return {"richiesta": True}

    @app.get("/api/conversazioni/{identificativo}", dependencies=[Depends(operatore)])
    def conversazione(identificativo: str):
        return coda.archivio.leggi(identificativo)

    @app.patch("/api/conversazioni/{identificativo}/bozza", dependencies=[Depends(operatore)])
    def bozza(identificativo: str, corpo: BozzaConversazione):
        return coda.modifica_bozza(identificativo, corpo.testo, corpo.versione, corpo.revisione)

    @app.post("/api/conversazioni/{identificativo}/azione", dependencies=[Depends(operatore)])
    def azione(identificativo: str, corpo: AzioneConversazione):
        return coda.azione(identificativo, corpo.azione, corpo.revisione)

    @app.post("/api/conversazioni/{identificativo}/invia", dependencies=[Depends(operatore)])
    def invia(identificativo: str, corpo: InvioConversazione):
        return coda.invia(identificativo, corpo.testo, corpo.revisione, corpo.appuntamento)

    @app.post(
        "/api/conversazioni/{identificativo}/verifica-invio", dependencies=[Depends(operatore)]
    )
    def verifica_invio(identificativo: str):
        return coda.verifica_invio(identificativo)

    @app.post("/api/conversazioni/{identificativo}/evento", dependencies=[Depends(operatore)])
    def evento(identificativo: str):
        return coda.evento(identificativo)

    return app


app = crea_app()
