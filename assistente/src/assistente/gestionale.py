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
    parametri: dict[str, str | list[str]] = Field(default_factory=dict)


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


class RataChat(BaseModel):
    scadenza: date
    importo_euro: Decimal = Field(ge=0, allow_inf_nan=False)
    stato: str


class SinistroChat(BaseModel):
    numero: str
    stato: str
    data_evento: date
    aperto_il: date
    garanzia: str
    descrizione: str
    motivo: str | None = None
    importo_liquidato_euro: Decimal | None = Field(default=None, ge=0, allow_inf_nan=False)
    liquidato_il: date | None = None


class RateChat(BaseModel):
    meta: Metadati
    numero_polizza: str
    rate: list[RataChat]


class SinistriChat(BaseModel):
    meta: Metadati
    numero_polizza: str
    sinistri: list[SinistroChat]


class PolizzaChat(BaseModel):
    numero: str
    prodotto: str
    prodotto_codice: str
    area: str
    edizione: str | None
    stato: str
    decorrenza: date
    scadenza: date
    premio_annuo_euro: Decimal = Field(ge=0, allow_inf_nan=False)
    frazionamento: str
    garanzie: list[Garanzia]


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

    async def contesto(self, cliente: str) -> dict:
        """Proiezione per la chat: solo /me, senza anagrafica, pagamento e note interne."""
        headers = {"Authorization": f"Bearer {self._token(cliente)}"}

        async def leggi(path):
            response = await self._http.get(
                self._imp.gestionale_url.rstrip("/") + path, headers=headers
            )
            response.raise_for_status()
            return response.json()

        try:
            async with asyncio.timeout(self._imp.gestionale_attesa):
                elenco = Elenco.model_validate(await leggi("/v1/me/polizze"))
                rows = []
                for voce in elenco.polizze:
                    number = voce["numero"]
                    if not isinstance(number, str) or not number:
                        raise ValueError("Numero mancante")
                    base = f"/v1/me/polizze/{quote(number, safe='')}"
                    detail = await leggi(base)
                    policy = PolizzaChat.model_validate(detail["polizza"])
                    rates = RateChat.model_validate(await leggi(base + "/rate"))
                    claims = SinistriChat.model_validate(await leggi(base + "/sinistri"))
                    if (
                        policy.numero != number
                        or rates.numero_polizza != number
                        or claims.numero_polizza != number
                        or Metadati.model_validate(detail["meta"]) != elenco.meta
                        or rates.meta != elenco.meta
                        or claims.meta != elenco.meta
                    ):
                        raise ValueError("Contesto non coerente")
                    rows.append(
                        {
                            **policy.model_dump(mode="json"),
                            "rate": [r.model_dump(mode="json") for r in rates.rate],
                            "sinistri": [s.model_dump(mode="json") for s in claims.sinistri],
                        }
                    )
                return {
                    "cliente_id": cliente,
                    "meta": elenco.meta.model_dump(mode="json"),
                    "polizze": rows,
                }
        except (httpx.HTTPError, TimeoutError, ValidationError, ValueError, KeyError, TypeError):
            raise GestionaleNonDisponibile() from None
