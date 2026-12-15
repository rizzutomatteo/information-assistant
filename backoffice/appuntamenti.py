"""Disponibilità del cliente: vincoli applicati dal backend, prima della proposta."""

import datetime as dt
import re
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field, model_validator

VERSIONE_APPUNTAMENTI = 2
Fascia = Literal["mattina", "pomeriggio", "qualsiasi"]
MESI = {
    mese: i + 1
    for i, mese in enumerate(
        (
            "gennaio",
            "febbraio",
            "marzo",
            "aprile",
            "maggio",
            "giugno",
            "luglio",
            "agosto",
            "settembre",
            "ottobre",
            "novembre",
            "dicembre",
        )
    )
}


class Disponibilita(BaseModel):
    dal: dt.date | None = Field(default=None, description="Primo giorno disponibile, incluso")
    al: dt.date | None = Field(default=None, description="Ultimo giorno disponibile, incluso")
    fascia: Fascia = "qualsiasi"

    @model_validator(mode="after")
    def intervallo_valido(self):
        if self.dal and self.al and self.al < self.dal:
            raise ValueError("Intervallo di disponibilità non valido")
        return self


def testo_corrente(testo):
    """Le citazioni restano visibili nello storico, ma non duplicano la voce del mittente."""
    testo = re.split(
        r"(?im)^\s*(?:Il giorno .{0,500}ha scritto:|On .{0,500}wrote:|"
        r"[- ]{2,}(?:Messaggio originale|Original Message)[- ]*)\s*$",
        testo,
        maxsplit=1,
    )[0]
    return "\n".join(
        line for line in testo.splitlines() if not line.lstrip().startswith(">")
    ).strip()


def limiti_espliciti(testo, riferimento):
    """Riscontro indipendente per limiti numerici italiani, inclusivi o esclusivi.

    Non interpreta disponibilità complesse: quelle restano nello schema del modello.
    Qui si impedisce che un limite esplicito 'dal/entro' venga perso durante l'estrazione.
    """
    mesi = "|".join(MESI)
    data = rf"(?P<giorno>\d{{1,2}})\s+(?P<mese>{mesi})(?:\s+(?P<anno>\d{{4}}))?"
    pattern = (
        r"\b(?P<limite>dal|a partire dal|non prima del|dopo il|entro il|fino al|prima del)"
        rf"\s+{data}\b"
    )
    minimo, massimo = None, None
    for match in re.finditer(pattern, testo_corrente(testo).lower()):
        anno = int(match["anno"]) if match["anno"] else riferimento.year
        giorno = dt.date(anno, MESI[match["mese"]], int(match["giorno"]))
        if not match["anno"] and giorno.month < riferimento.month:
            giorno = giorno.replace(year=anno + 1)
        tipo = match["limite"]
        if tipo in ("dal", "a partire dal", "non prima del", "dopo il"):
            if tipo == "dopo il":
                giorno += dt.timedelta(days=1)
            minimo = max(minimo, giorno) if minimo else giorno
        else:
            if tipo == "prima del":
                giorno -= dt.timedelta(days=1)
            massimo = min(massimo, giorno) if massimo else giorno
    return minimo, massimo


def consolida_disponibilita(analisi, testo, riferimento):
    if analisi.categoria != "appuntamento":
        return analisi
    minimo, massimo = limiti_espliciti(testo, riferimento)
    if minimo is None and massimo is None:
        return analisi
    finestre = analisi.disponibilita or [Disponibilita()]
    aggiornate = []
    for finestra in finestre:
        dal = max(d for d in (minimo, finestra.dal) if d) if minimo or finestra.dal else None
        al = min(d for d in (massimo, finestra.al) if d) if massimo or finestra.al else None
        if dal and al and al < dal:
            continue
        aggiornate.append(Disponibilita(dal=dal, al=al, fascia=finestra.fascia))
    if not aggiornate:
        raise ValueError("Disponibilità estratta incompatibile con il messaggio")
    return analisi.model_copy(update={"disponibilita": aggiornate})


def compatibile(inizio, analisi):
    inizio = inizio.astimezone(ZoneInfo("Europe/Rome"))
    if analisi.disponibilita:
        return any(
            (not f.dal or inizio.date() >= f.dal)
            and (not f.al or inizio.date() <= f.al)
            and (
                f.fascia == "qualsiasi"
                or (f.fascia == "mattina" and inizio.hour < 13)
                or (f.fascia == "pomeriggio" and inizio.hour >= 13)
            )
            for f in analisi.disponibilita
        )
    # Compatibilità prudente: le vecchie date puntuali non possono essere ignorate.
    return not analisi.preferenze or any(
        p.data == inizio.date().isoformat()
        and (
            p.fascia == "qualsiasi"
            or (p.fascia == "mattina" and inizio.hour < 13)
            or (p.fascia == "pomeriggio" and inizio.hour >= 13)
        )
        for p in analisi.preferenze
    )


def verifica_proposta(anteprima, analisi, *, adesso=None):
    if anteprima.get("versione_appuntamenti") != VERSIONE_APPUNTAMENTI:
        raise ValueError("Proposta appuntamento da aggiornare")
    if not anteprima.get("orario"):
        if anteprima.get("alternative"):
            raise ValueError("Alternative senza proposta principale")
        return
    orari = [anteprima["orario"], *anteprima.get("alternative", [])]
    if analisi.azione_appuntamento == "conferma":
        riferimento = anteprima.get("calendario") or {}
        if (
            riferimento.get("azione") != "conferma"
            or not riferimento.get("chiave")
            or len(orari) != 1
            or anteprima["orario"] not in riferimento.get("proposte", [])
        ):
            raise ValueError("Conferma non collegata alla proposta inviata")
    now = adesso or dt.datetime.now(dt.UTC)
    if not all(
        compatibile(dt.datetime.fromisoformat(orario), analisi)
        and dt.datetime.fromisoformat(orario) > now
        for orario in orari
    ):
        raise ValueError("Proposta incompatibile con la disponibilità del cliente")


def seleziona_conferma(analisi, testo, proposta):
    """Il modello interpreta la frase; il backend consente solo un orario già inviato.

    I giorni e le ore espliciti vengono riscontrati anche sul testo corrente.
    Una conferma senza data si riferisce alla proposta principale, mai a un'alternativa.
    """
    if not proposta or not proposta.get("proposte"):
        return None
    testo = testo_corrente(testo).lower()
    orari = [
        dt.datetime.fromisoformat(o).astimezone(ZoneInfo("Europe/Rome"))
        for o in proposta["proposte"]
    ]
    richiesto = analisi.orario_confermato
    if richiesto and (richiesto.tzinfo is None or richiesto.utcoffset() is None):
        return None
    giorni = re.findall(
        r"\b(?:il|lunedì|martedì|mercoledì|giovedì|venerdì|sabato|domenica)\s+(\d{1,2})\b", testo
    )
    giorni += re.findall(r"\b(\d{1,2})\s+(?:" + "|".join(MESI) + r")\b", testo)
    numeriche = re.findall(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{4}))?\b", testo)
    giorni += [d[0] for d in numeriche]
    mesi = re.findall(r"\b(" + "|".join(MESI) + r")\b", testo)
    ore = re.findall(r"\b(?:alle|ore|h)\s*(\d{1,2})(?:[:.](\d{2}))?\b", testo)
    if len(set(giorni)) > 1 or len(set(ore)) > 1:
        return None
    if not giorni and not ore:
        # Richieste articolate e riferimenti relativi richiedono un chiarimento.
        if not re.fullmatch(
            r"(?:buongiorno[,!.]?\s*)?(?:sì[,!.]?\s*)?"
            r"(?:confermo|va bene|perfetto|d'accordo)"
            r"(?:\s+(?:l'appuntamento|l’appuntamento|la proposta|il primo orario|il primo))?"
            r"[,!.]?\s*(?:grazie[,!.]?)?",
            testo.strip(),
        ):
            return None
        scelto = orari[0]
        if richiesto and richiesto != scelto:
            return None
    else:
        if richiesto is None:
            return None
        scelto = richiesto.astimezone(ZoneInfo("Europe/Rome"))
        if giorni and scelto.day != int(giorni[0]):
            return None
        if any(scelto.month != MESI[mese] for mese in mesi):
            return None
        if any(
            scelto.month != int(mese) or (anno and scelto.year != int(anno))
            for _, mese, anno in numeriche
        ):
            return None
        if ore and (scelto.hour, scelto.minute) != (int(ore[0][0]), int(ore[0][1] or 0)):
            return None
        candidati = [
            o
            for o in orari
            if (not giorni or o.day == int(giorni[0]))
            and (not ore or (o.hour, o.minute) == (int(ore[0][0]), int(ore[0][1] or 0)))
        ]
        if len(candidati) != 1:
            return None
    if scelto not in orari or not compatibile(scelto, analisi) or scelto <= dt.datetime.now(dt.UTC):
        return None
    return scelto
