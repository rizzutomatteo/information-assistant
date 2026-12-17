import asyncio
import hmac
import json
import logging
import re
from contextlib import asynccontextmanager
from functools import partial
from typing import Literal

import httpx
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from .config import Settings
from .frontoffice import FrontTurn, answer_frontoffice, demo_answer
from .generation import answer
from .retrieval import Filters, Retriever

log = logging.getLogger(__name__)
DEMO_REPLY_DELAY = 1.2
GREETING = re.compile(r"\W*(ciao|salve|buongiorno|buonasera|hi|hello|hey)\W*", re.I)
OPERATOR = re.compile(r"\b(?:operatore|operator|human agent)\b", re.I)
PERSONAL = re.compile(
    r"\b(?:mie info(?:rmazioni)?|miei dati|mie polizze|miei sinistri|mio premio|"
    r"my policies|my claims|my details)\b",
    re.I,
)


class Search(BaseModel):
    question: str = Field(min_length=2, max_length=2000)
    area: str | None = None
    product: str | None = None
    edition: str | None = None
    kind: str | None = None
    limit: int = Field(default=8, ge=1, le=40)
    mode: Literal["hybrid", "vector", "text"] = "hybrid"


class Turn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    messaggio: str = Field(min_length=1, max_length=2000)
    sessione: str = Field(default="", max_length=200)
    canale: Literal["chat", "voce", "telefono"] = "chat"
    lingua: Literal["it", "en"] = "it"


def sse(event, data):
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def create_app(settings=None, retriever=None):
    settings = settings or Settings.from_env()
    retriever = retriever or Retriever(settings)

    @asynccontextmanager
    async def lifespan(app):
        await asyncio.to_thread(retriever.database.initialize)
        yield
        retriever.close()

    app = FastAPI(title="Velaria RAG — knowledge base pubblica", lifespan=lifespan)
    # Ollama su CPU: serializzare evita che una raffica di richieste esaurisca memoria e thread.
    semaphore = asyncio.Semaphore(1)

    @app.get("/salute")
    async def health():
        try:
            active = await asyncio.to_thread(retriever.database.active)
            return {
                "ok": True,
                "build_id": active["id"],
                "counts": active["manifest"]["counts"],
                "generation": bool(settings.llm_key),
                "frontoffice": len(settings.internal_token) >= 32,
            }
        except Exception as error:
            log.warning("Knowledge base non pronta: %s", type(error).__name__)
            return JSONResponse(
                {"ok": False, "detail": "Knowledge base non pronta"}, status_code=503
            )

    @app.post("/retrieval")
    async def retrieve(body: Search):
        try:
            async with semaphore:
                return await asyncio.to_thread(
                    retriever.search,
                    body.question,
                    Filters(body.area, body.product, body.edition, body.kind),
                    body.limit,
                    body.mode,
                )
        except (RuntimeError, httpx.HTTPError) as error:
            log.warning("Retrieval non disponibile: %s", type(error).__name__)
            raise HTTPException(
                503, "Retrieval non disponibile; verificare modello e indice"
            ) from error

    @app.post("/turno")
    async def turn(body: Turn):
        async def events():
            base = {"citazioni": [], "confidenza": "alta", "operatore": False, "accesso": False}
            if GREETING.fullmatch(body.messaggio):
                yield sse(
                    "risposta",
                    {
                        **base,
                        "intento": "saluto",
                        "testo": (
                            "Ciao, come posso esserti utile?"
                            if body.lingua == "it"
                            else "Hi, how can I help you?"
                        ),
                    },
                )
                return
            if OPERATOR.search(body.messaggio):
                yield sse(
                    "risposta",
                    {
                        **base,
                        "intento": "operatore",
                        "operatore": True,
                        "testo": "Puoi contattare il servizio clienti."
                        if body.lingua == "it"
                        else "Please contact customer service.",
                    },
                )
                return
            if PERSONAL.search(body.messaggio):
                yield sse(
                    "risposta",
                    {
                        **base,
                        "intento": "dati_personali",
                        "confidenza": "bassa",
                        "testo": "Posso consultare la documentazione pubblica. "
                        "L'accesso ai dati personali delle polizze non è ancora "
                        "collegato."
                        if body.lingua == "it"
                        else "I can consult public documentation. Personal policy data "
                        "is not connected yet.",
                    },
                )
                return
            yield sse(
                "stato",
                {
                    "nodo": "retrieve",
                    "testo": "Cerco nelle FAQ e nei documenti"
                    if body.lingua == "it"
                    else "Searching FAQs and documents",
                },
            )
            try:
                async with semaphore:
                    found = await asyncio.to_thread(retriever.search, body.messaggio)
                    yield sse(
                        "stato",
                        {
                            "nodo": "generate",
                            "testo": "Preparo la risposta dalle fonti"
                            if body.lingua == "it"
                            else "Preparing an answer from sources",
                        },
                    )
                    result = await asyncio.to_thread(
                        partial(
                            answer,
                            settings,
                            body.messaggio,
                            found["hits"],
                            body.lingua,
                            body.canale,
                        )
                    )
                yield sse("risposta", {**result, "build_id": found["build_id"]})
            except Exception as error:
                # Nessun testo parziale della generazione viene inviato prima dei controlli.
                log.warning("Turno interrotto: %s", type(error).__name__)
                yield sse(
                    "errore",
                    {
                        "testo": "La ricerca non è disponibile in questo momento."
                        if body.lingua == "it"
                        else "Search is currently unavailable."
                    },
                )

        return StreamingResponse(
            events(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )

    @app.post("/turno/frontoffice")
    async def frontoffice(body: FrontTurn, authorization: str = Header(default="")):
        if len(settings.internal_token) < 32:
            raise HTTPException(503, "Collegamento front office non configurato")
        if not hmac.compare_digest(
            authorization.encode(), ("Bearer " + settings.internal_token).encode()
        ):
            raise HTTPException(401, "Accesso al servizio non valido")

        async def events():
            yield sse(
                "stato",
                {
                    "nodo": "retrieve",
                    "testo": "Consulto le informazioni disponibili"
                    if body.lingua == "it"
                    else "Checking available information",
                },
            )
            try:
                result = demo_answer(body)
                if result is not None:
                    result["preimpostata"] = True
                    await asyncio.sleep(DEMO_REPLY_DELAY)
                else:
                    async with semaphore:
                        result = await asyncio.to_thread(
                            answer_frontoffice, settings, retriever, body
                        )
                yield sse("risposta", result)
            except Exception as error:
                log.warning("Chat front office: %s", type(error).__name__)
                yield sse(
                    "errore",
                    {
                        "testo": "La risposta non è disponibile in questo momento. "
                        "Riprova tra poco."
                        if body.lingua == "it"
                        else "The answer is currently unavailable. Please try again shortly."
                    },
                )

        return StreamingResponse(
            events(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )

    return app
