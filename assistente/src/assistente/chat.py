"""Contesto e storico della chat legati alla sessione verificata dal sito."""

import asyncio
import hashlib
import secrets
import time
from dataclasses import dataclass, field

from assistente.gestionale import GestionaleNonDisponibile
from assistente.rag.client import ErroreAPI, Evento

COOKIE = "velaria_chat_ospite"


@dataclass
class Conversation:
    updated: float = field(default_factory=time.monotonic)
    messages: list[dict] = field(default_factory=list)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


class ChatFrontOffice:
    def __init__(self, sessioni, gestionale, client, segreto):
        self.sessioni, self.gestionale, self.client, self.segreto = (
            sessioni,
            gestionale,
            client,
            segreto,
        )
        self.conversations = {}

    async def prepara(self, request, sessione):
        token = self.sessioni.token(request)
        user = await self.sessioni.utente(token)
        guest = request.cookies.get(COOKIE, "")
        if len(guest) != 64:
            guest = secrets.token_hex(32)
        customer = user.cliente_gestionale if user else None
        owner = f"cliente:{token}:{customer}" if user else f"ospite:{guest}"
        key = hashlib.sha256((owner + "\0" + sessione).encode()).hexdigest()
        now = time.monotonic()
        self.conversations = {
            k: v for k, v in self.conversations.items() if v.lock.locked() or now - v.updated < 1800
        }
        if key not in self.conversations:
            if len(self.conversations) >= 128:
                raise ErroreAPI("Troppe conversazioni attive")
            self.conversations[key] = Conversation()
        conversation = self.conversations[key]
        conversation.updated = now
        return conversation, guest, token, customer, bool(user)

    async def eventi(self, prepared, messaggio, lingua):
        conversation, _, token, customer, logged = prepared
        async with conversation.lock:
            context = None
            status = "ospite"
            if logged:
                status = "non_associato"
                if customer and self.gestionale:
                    try:
                        context = await self.gestionale.contesto(customer)
                        status = "cliente"
                    except GestionaleNonDisponibile:
                        status = "indisponibile"
            body = {
                "messaggio": messaggio,
                "lingua": lingua,
                "stato_cliente": status,
                "contesto": context,
                "storico": conversation.messages[-8:],
            }
            async for event in self.client.frontoffice(body, self.segreto):
                if event.tipo == "risposta":
                    current = await self.sessioni.utente(token)
                    if logged and (not current or current.cliente_gestionale != customer):
                        yield Evento(
                            "errore",
                            {
                                "codice": "sessione_cambiata",
                                "testo": "Sessione aggiornata. Accedi nuovamente."
                                if lingua == "it"
                                else "Session changed. Please sign in again."
                            },
                        )
                        return
                    conversation.messages.extend(
                        [
                            {"role": "user", "content": messaggio},
                            {
                                "role": "assistant",
                                "content": str(event.dati.get("testo", ""))[:12000],
                            },
                        ]
                    )
                    conversation.messages = conversation.messages[-8:]
                    conversation.updated = time.monotonic()
                yield event
