"""Contratto del dataset e proiezioni esplicite delle risposte HTTP."""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer, field_validator, model_validator

from .emails import customer_email, normalize_email


def decimal_text(value: Decimal) -> str:
    return format(value, ".2f")


Money = Annotated[
    Decimal,
    Field(ge=0, max_digits=14, decimal_places=2),
    PlainSerializer(decimal_text, return_type=str, when_used="json"),
]
Percent = Annotated[
    Decimal,
    Field(ge=0, le=100, decimal_places=2),
    PlainSerializer(decimal_text, return_type=str, when_used="json"),
]
Area = Literal["auto_e_altri_veicoli", "casa_e_famiglia", "vita_e_risparmio", "previdenza"]
PolicyState = Literal["attiva", "scaduta", "sospesa per mancato pagamento"]
ClaimState = Literal["in perizia", "aperto", "in istruttoria", "liquidato", "respinto", "chiuso"]

PRODUCTS = {
    "Velaria Auto": ("velaria-auto", "auto_e_altri_veicoli"),
    "Velaria Moto": ("velaria-moto", "auto_e_altri_veicoli"),
    "Casa Velaria": ("casa-velaria", "casa_e_famiglia"),
    "Mutuo Velaria": ("mutuo-velaria", "casa_e_famiglia"),
    "Velaria Viaggi": ("velaria-viaggi", "casa_e_famiglia"),
    "Previdente formula su misura": ("previdente-formula-su-misura", "vita_e_risparmio"),
    "Assicurazione Vita Velaria": ("assicurazione-vita-velaria", "vita_e_risparmio"),
    "Pensione Integrativa Velaria": ("pensione-integrativa-velaria", "previdenza"),
}


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class InsuredObject(StrictModel):
    tipo: str = Field(min_length=1, max_length=100)
    targa: str | None = None
    descrizione: str | None = None
    indirizzo: str | None = None
    assicurato: str | None = None


class Coverage(StrictModel):
    nome: str = Field(min_length=1, max_length=200)
    massimale_euro: Money | None = None
    massimale_persone_euro: Money | None = None
    massimale_cose_euro: Money | None = None
    somma_assicurata_euro: Money | None = None
    franchigia_euro: Money | None = None
    scoperto_percento: Percent | None = None
    minimo_euro: Money | None = None
    capitale_iniziale_euro: Money | None = None
    capitale_attuale_euro: Money | None = None
    capitale_attuale_dal: date | None = None
    animali: list[str] | None = None


class Instalment(StrictModel):
    scadenza: date
    importo_euro: Money
    stato: Literal["pagata", "da pagare", "non pagata", "scaduta", "annullata"]


class PaymentMethod(StrictModel):
    metodo: str = Field(min_length=1, max_length=100)
    iban: str | None = None
    numero_carta: str | None = None


class Claim(StrictModel):
    numero: str = Field(min_length=1, max_length=60)
    data_evento: date
    garanzia: str
    descrizione: str
    stato: ClaimState
    aperto_il: date
    referente: str
    telefono_referente: str
    motivo: str | None = None
    importo_liquidato_euro: Money | None = None
    liquidato_il: date | None = None

    @model_validator(mode="after")
    def dates_are_consistent(self):
        if self.aperto_il < self.data_evento:
            raise ValueError("Il sinistro non può essere aperto prima dell'evento")
        if self.liquidato_il and self.liquidato_il < self.aperto_il:
            raise ValueError("La liquidazione non può precedere l'apertura")
        return self


class Assignment(StrictModel):
    a_favore_di: str
    fino_al: date


class Policy(StrictModel):
    numero: str = Field(min_length=1, max_length=60, pattern=r"^[A-Za-z0-9._-]+$")
    prodotto: str
    edizione: str | None
    area: Area
    stato: PolicyState
    decorrenza: date
    scadenza: date
    oggetto: InsuredObject
    garanzie: list[Coverage] = Field(min_length=1)
    premio_annuo_euro: Money
    frazionamento: str
    rate: list[Instalment]
    pagamento: PaymentMethod
    sinistri: list[Claim]
    tipo_guida: str | None = None
    conclusa_il: date | None = None
    sospesa_dal: str | None = None
    polizza_precedente_stesso_bene: bool | None = None
    tentativi_addebito_falliti: list[date] | None = None
    beneficiari: list[str] | None = None
    vincolo: Assignment | None = None

    @field_validator("sospesa_dal")
    @classmethod
    def suspension_date_preserves_midnight(cls, value):
        if value is not None:
            day, *suffix = value.split(" ore ")
            date.fromisoformat(day)
            if suffix and suffix != ["24"]:
                raise ValueError("La sospensione deve indicare una data o una data con 'ore 24'")
        return value

    @model_validator(mode="after")
    def contract_is_consistent(self):
        if self.prodotto not in PRODUCTS or PRODUCTS[self.prodotto][1] != self.area:
            raise ValueError("Prodotto non catalogato o area incompatibile")
        if self.scadenza <= self.decorrenza:
            raise ValueError("La scadenza deve seguire la decorrenza")
        return self


class Customer(StrictModel):
    id: str = Field(pattern=r"^[A-Za-z0-9._-]{1,80}$")
    persona: str
    nome: str
    cognome: str
    email: str
    telefono: str
    cosa_mette_alla_prova: list[str]
    polizze: list[Policy]


class Dataset(StrictModel):
    nota: str
    data_riferimento: date
    clienti: list[Customer] = Field(min_length=1)

    @model_validator(mode="after")
    def unique_identifiers(self):
        customers = [c.id for c in self.clienti]
        policies = [p.numero for c in self.clienti for p in c.polizze]
        claims = [s.numero for c in self.clienti for p in c.polizze for s in p.sinistri]
        for label, values in (("clienti", customers), ("polizze", policies), ("sinistri", claims)):
            if len(values) != len(set(values)):
                raise ValueError(f"Identificativi duplicati: {label}")
        emails = [customer_email(c.email, c.id) for c in self.clienti]
        if len(emails) != len(set(emails)):
            raise ValueError("Email duplicate nell'anagrafica clienti")
        return self


class Metadata(StrictModel):
    data_riferimento: date
    versione_dati: str


class PublicObject(StrictModel):
    tipo: str
    descrizione: str | None = None
    targa_mascherata: str | None = None
    indirizzo_mascherato: str | None = None
    assicurato: str | None = None


class PolicySummary(StrictModel):
    numero: str
    prodotto_codice: str
    prodotto: str
    edizione: str | None
    area: Area
    stato: PolicyState
    decorrenza: date
    scadenza: date
    oggetto: PublicObject


class PoliciesResponse(StrictModel):
    meta: Metadata
    polizze: list[PolicySummary]


class PublicCoverage(StrictModel):
    nome: str
    parametri: dict[str, str | list[str]]


class PublicPayment(StrictModel):
    metodo: str
    iban_ultime4: str | None = None
    carta_ultime4: str | None = None


class PolicyExtras(StrictModel):
    tipo_guida: str | None = None
    conclusa_il: date | None = None
    sospesa_dal: str | None = None
    polizza_precedente_stesso_bene: bool | None = None
    tentativi_addebito_falliti: list[date] | None = None
    beneficiari: list[str] | None = None
    vincolo: Assignment | None = None


class DocumentReferences(StrictModel):
    stato: Literal["da_associare", "associati"]
    source_ids: list[str]


class PolicyDetail(PolicySummary):
    premio_annuo_euro: Money
    frazionamento: str
    garanzie: list[PublicCoverage]
    pagamento: PublicPayment
    dettagli: PolicyExtras
    riferimenti_documentali: DocumentReferences


class DetailResponse(StrictModel):
    meta: Metadata
    polizza: PolicyDetail


class InstalmentsResponse(StrictModel):
    meta: Metadata
    numero_polizza: str
    rate: list[Instalment]


class PublicClaim(Claim):
    """Soltanto i campi del dataset condivisibili con il cliente."""


class ClaimInput(StrictModel):
    id_richiesta: UUID
    data_evento: date
    garanzia: str = Field(min_length=1, max_length=200)
    descrizione: str = Field(min_length=1, max_length=4000)
    referente: str = Field(min_length=1, max_length=150)
    telefono_referente: str = Field(min_length=1, max_length=40)

    @field_validator("data_evento")
    @classmethod
    def not_future(cls, value):
        if value > datetime.now(ZoneInfo("Europe/Rome")).date():
            raise ValueError("La data dell'evento non può essere futura")
        return value


class CreatedClaimResponse(StrictModel):
    meta: Metadata
    cliente_id: str
    numero_polizza: str
    sinistro: PublicClaim


class ClaimsResponse(StrictModel):
    meta: Metadata
    numero_polizza: str
    sinistri: list[PublicClaim]


class CustomerSummary(StrictModel):
    id: str
    nome: str
    cognome: str
    email: str
    numero_polizze: int


class EmailLookup(StrictModel):
    email: str = Field(max_length=254)

    @field_validator("email")
    @classmethod
    def normalized(cls, value):
        return normalize_email(value)


class EmailMatchResponse(StrictModel):
    meta: Metadata
    cliente: CustomerSummary | None


class CustomerInput(StrictModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    nome: str = Field(min_length=1, max_length=100)
    cognome: str = Field(min_length=1, max_length=100)
    email: str = Field(max_length=254)
    telefono: str = Field(default="", max_length=40)

    @field_validator("email")
    @classmethod
    def normalized(cls, value):
        return normalize_email(value)


class CustomerUpdate(CustomerInput):
    revisione: int = Field(ge=1)


class CustomerRecord(CustomerInput):
    id: str
    revisione: int


class CustomerRecordResponse(StrictModel):
    meta: Metadata
    cliente: CustomerRecord


class CustomersResponse(StrictModel):
    meta: Metadata
    clienti: list[CustomerSummary]
    totale: int
    limite: int
    offset: int


class OperatorPoliciesResponse(PoliciesResponse):
    cliente_id: str


class OperatorDetailResponse(DetailResponse):
    cliente_id: str


class OperatorInstalmentsResponse(InstalmentsResponse):
    cliente_id: str


class OperatorClaimsResponse(ClaimsResponse):
    cliente_id: str
