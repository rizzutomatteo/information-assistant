"""Il server dell'assistente assicurativo: il sito di Velaria con la chat, l'accesso e la voce.

Mette insieme le parti, ognuna con le sue rotte:

    sito/       le pagine, i documenti, le FAQ e la chat scritta
    accesso/    registrazione, accesso, polizze e la pagina /a degli utenti di prova
    voce/       le chiamate dal sito e le telefonate
    rag/        il client dell'API dell'assistente (il RAG), che chat e voce usano

    GET /salute   chiamate in corso e massimo
"""

import hmac
import sys
from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, HTTPException, Query, Response
from fastapi.responses import RedirectResponse
from loguru import logger

from assistente.accesso.amministrazione import Amministrazione, router_amministrazione
from assistente.accesso.google import AccessoGoogle
from assistente.accesso.rotte import router_accesso
from assistente.accesso.sessioni import Sessioni
from assistente.accesso.utenti import Anagrafe
from assistente.chat import ChatFrontOffice
from assistente.config import Impostazioni
from assistente.gestionale import ClientGestionale
from assistente.rag.client import ClientAssistente
from assistente.sito.documenti import Archivio
from assistente.sito.faq import RaccoltaFaq
from assistente.sito.rotte import STATICO, FileStatici, router_sito
from assistente.voce.turn import TurnCloudflare


def crea_app(
    imp: Impostazioni | None = None,
    precarica: bool = True,
    client: ClientAssistente | None = None,
    google: AccessoGoogle | None = None,
    turn: TurnCloudflare | None = None,
    anagrafe: Anagrafe | None = None,
    gestionale: ClientGestionale | None = None,
) -> FastAPI:
    """precarica: se caricare i modelli della voce all'avvio (i test non li caricano).
    anagrafe: già aperta, per i test; altrimenti si apre all'avvio con ASSISTENTE_DATABASE."""
    imp = imp or Impostazioni.da_ambiente()
    registro_chat = len(imp.chat_log_segreto.encode()) >= 32
    client = client or ClientAssistente(imp.url_api)
    anagrafe = anagrafe or Anagrafe(imp.database)
    sessioni = Sessioni(anagrafe)
    if google is None and imp.google_client_id and imp.google_client_secret:
        google = AccessoGoogle(imp.google_client_id, imp.google_client_secret)
    amministrazione = Amministrazione(imp.amministrazione_password)
    if gestionale is None and (imp.gestionale_url or imp.gestionale_segreto):
        gestionale = ClientGestionale(imp)
    voce = None
    if imp.voce_attiva:
        from assistente.voce.canale import CanaleVoce

        voce = CanaleVoce(imp, client, sessioni, turn, precarica)

    @asynccontextmanager
    async def ciclo_di_vita(_app: FastAPI):
        # Senza database il server non parte: meglio subito che al primo accesso
        await anagrafe.apri()
        try:
            if voce:
                await voce.avvia()
            yield
        finally:
            if voce:
                await voce.chiudi()
            if gestionale:
                await gestionale.chiudi()
            await client.chiudi()
            if google:
                await google.chiudi()
            await anagrafe.chiudi()

    app = FastAPI(title="Assistente assicurativo", lifespan=ciclo_di_vita)
    app.mount("/statico", FileStatici(directory=STATICO), name="statico")
    app.include_router(
        router_sito(
            sessioni,
            Archivio(imp.documenti),
            RaccoltaFaq(imp.documenti),
            amministrazione,
            client,
            google.client_id if google else "",
            registra=voce is not None and voce.registro is not None,
            gestionale=gestionale,
            voce_attiva=imp.voce_attiva,
            backoffice_url=imp.backoffice_url,
            frontoffice=ChatFrontOffice(sessioni, gestionale, client, imp.rag_segreto)
            if imp.rag_segreto
            else None,
            registro_chat=registro_chat,
        )
    )
    app.include_router(router_accesso(sessioni, google, gestionale))
    app.include_router(router_amministrazione(amministrazione, anagrafe))
    if voce:
        app.include_router(voce.router)

    if registro_chat:

        @app.get("/interno/chat/senza-risposta", include_in_schema=False)
        async def log_chat(
            risposta: Response,
            authorization: str = Header(default=""),
            limite: int = Query(default=30, ge=1, le=100),
            prima_di: int | None = Query(default=None, ge=1, le=2**63 - 1),
        ):
            if not hmac.compare_digest(
                authorization.encode(), ("Bearer " + imp.chat_log_segreto).encode()
            ):
                raise HTTPException(401, "Accesso al registro non autorizzato.")
            risposta.headers["Cache-Control"] = "no-store"
            return await anagrafe.chat_senza_risposta(limite, prima_di)

    if imp.backoffice_url:

        @app.get("/operatore", include_in_schema=False)
        async def area_operatore():
            return RedirectResponse(imp.backoffice_url, status_code=303)

    @app.get("/salute")
    async def salute():
        return {
            "ok": True,
            "chiamate": voce.linee.attive if voce else 0,
            "massimo": voce.linee.massimo if voce else 0,
        }

    return app


def main():
    import uvicorn

    imp = Impostazioni.da_ambiente()
    logger.remove()
    logger.add(sys.stderr, level=imp.log)
    uvicorn.run(crea_app(imp), host=imp.host, port=imp.porta, log_level="warning")


if __name__ == "__main__":
    main()
