"""Il sito legge le polizze per l'identità associata dal server all'account.

Credenziali demo HS256 solo tra servizi: nessun JWT del gestionale va nel browser.
Il client non usa gli endpoint operatore e non ripiega sulle polizze locali.
"""

import asyncio
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Literal
from urllib.parse import quote

import httpx
import jwt
from pydantic import BaseModel, Field, ValidationError

from assistente.accesso.utenti import Polizza
from assistente.config import Impostazioni


class GestionaleNonDisponibile(Exception):
    pass


class Metadati(BaseModel):
    data_riferimento: date
    versione_dati: str


class Oggetto(BaseModel):
    descrizione: str | None = None
    targa_mascherata: str | None = None
    indirizzo_mascherato: str | None = None
    assicurato: str | None = None


class Garanzia(BaseModel):
    nome: str


class Dettaglio(BaseModel):
    numero: str
    prodotto: str
    edizione: str | None
    stato: Literal["attiva", "scaduta", "sospesa per mancato pagamento"]
    scadenza: date
    oggetto: Oggetto
    premio_annuo_euro: Decimal = Field(ge=0, allow_inf_nan=False)
    garanzie: list[Garanzia]

    def scheda(self) -> Polizza:
        oggetto = self.oggetto
        descrizione = " · ".join(
            v
            for v in (
                oggetto.descrizione,
                oggetto.targa_mascherata,
                oggetto.indirizzo_mascherato,
                oggetto.assicurato,
            )
            if v
        )
        return Polizza(
            prodotto=self.prodotto,
            numero=self.numero,
            oggetto=descrizione,
            scadenza=self.scadenza,
            premio=self.premio_annuo_euro,
            garanzie=tuple(g.nome for g in self.garanzie),
            stato=self.stato,
            edizione=self.edizione,
        )


class Elenco(BaseModel):
    meta: Metadati
    polizze: list[dict[str, object]]


class RispostaDettaglio(BaseModel):
    meta: Metadati
    polizza: Dettaglio


@dataclass(frozen=True)
class Prodotti:
    meta: Metadati
    polizze: tuple[Polizza, ...]


class ClientGestionale:
    def __init__(self, imp: Impostazioni, http: httpx.AsyncClient | None = None):
        if not imp.gestionale_url or len(imp.gestionale_segreto.encode()) < 32:
            raise ValueError("Configurare URL e segreto del gestionale (almeno 32 byte)")
        self._imp = imp
        self._http = http or httpx.AsyncClient(timeout=imp.gestionale_attesa)

    def _token(self, cliente: str) -> str:
        ora = datetime.now(UTC)
        return jwt.encode(
            {
                "iss": self._imp.gestionale_issuer,
                "aud": self._imp.gestionale_audience,
                "sub": cliente,
                "role": "cliente",
                "scope": "polizze:read",
                "iat": ora,
                "nbf": ora,
                "exp": ora + timedelta(minutes=2),
            },
            self._imp.gestionale_segreto,
            algorithm="HS256",
        )

    async def polizze(self, cliente: str) -> Prodotti:
        intestazioni = {"Authorization": f"Bearer {self._token(cliente)}"}

        async def leggi(percorso: str) -> dict:
            risposta = await self._http.get(
                self._imp.gestionale_url.rstrip("/") + percorso, headers=intestazioni
            )
            risposta.raise_for_status()
            return risposta.json()

        try:
            # Un limite copre anche il tempo totale delle richieste di dettaglio.
            async with asyncio.timeout(self._imp.gestionale_attesa):
                elenco = Elenco.model_validate(await leggi("/v1/me/polizze"))
                schede = []
                for voce in elenco.polizze:
                    numero = voce["numero"]
                    if not isinstance(numero, str) or not numero:
                        raise ValueError("Numero polizza mancante")
                    dettaglio = RispostaDettaglio.model_validate(
                        await leggi(f"/v1/me/polizze/{quote(numero, safe='')}")
                    )
                    if dettaglio.polizza.numero != numero or dettaglio.meta != elenco.meta:
                        raise ValueError("Risposte del gestionale incoerenti")
                    schede.append(dettaglio.polizza.scheda())
                return Prodotti(elenco.meta, tuple(schede))
        except (httpx.HTTPError, TimeoutError, ValidationError, ValueError, KeyError, TypeError):
            # Non propagare URL, JWT o dati personali nelle risposte del sito.
            raise GestionaleNonDisponibile() from None

    async def chiudi(self):
        await self._http.aclose()
