import datetime as dt
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import pytest
from pydantic import ValidationError
from test_conversazioni import coda as coda
from test_conversazioni import messaggio, pronta
from test_integrazione import analisi
from test_integrazione import servizio as servizio

import demo_appuntamenti as demo
from appuntamenti import (
    VERSIONE_APPUNTAMENTI,
    Disponibilita,
    compatibile,
    consolida_disponibilita,
    limiti_espliciti,
    verifica_proposta,
)
from appuntamenti import testo_corrente as estrai_testo
from demo_appuntamenti import scrivi_risposta as componi_appuntamento
from servizio import ErroreServizio

ROMA = ZoneInfo("Europe/Rome")
ADESSO = dt.datetime(2026, 12, 15, 12, 35, tzinfo=ROMA)
RICHIESTA = "Vorrei richiedere un appuntamento: sono libera dal 20 dicembre in poi."
SOLLECITO = (
    "Come le avevo detto, sono libera dal 20 dicembre in poi.\n\n"
    "Il giorno mar 15 dic 2026 alle ore 12:36 <agenzia@example.test> ha scritto:\n"
    "> Le proponiamo martedì 15 dicembre alle ore 14:00.\n"
    "> Alternative 16 dicembre alle ore 09:00 e 10:00."
)


def calendario(busy=()):
    c = Mock()
    c.freebusy.return_value.query.return_value.execute.return_value = {
        "calendars": {
            "primary": {
                "busy": [{"start": a.isoformat(), "end": b.isoformat()} for a, b in busy],
            }
        }
    }
    return c


def richiesta(primitive=False, finestre=None, preferenze=None):
    return analisi("appuntamento").model_copy(
        update={
            "prima_possibile": primitive,
            "disponibilita": finestre or [],
            "preferenze": preferenze or [],
        }
    )


@pytest.mark.parametrize(
    "testo,dal,al",
    [
        ("dal 20 dicembre in poi", "2026-12-20", None),
        ("a partire dal 20 dicembre", "2026-12-20", None),
        ("non prima del 20 dicembre", "2026-12-20", None),
        ("dopo il 20 dicembre", "2026-12-21", None),
        ("entro il 23 dicembre", None, "2026-12-23"),
        ("prima del 23 dicembre", None, "2026-12-22"),
        ("dal 20 dicembre fino al 23 dicembre", "2026-12-20", "2026-12-23"),
        ("dal 10 gennaio in poi", "2027-01-10", None),
        ("dal 20 dicembre 2025 in poi", "2025-12-20", None),
    ],
)
def test_limiti_temporali_espliciti(testo, dal, al):
    a, b = limiti_espliciti(testo, ADESSO.date())
    assert (a.isoformat() if a else None, b.isoformat() if b else None) == (dal, al)


@pytest.mark.parametrize("testo", [RICHIESTA, SOLLECITO])
def test_caso_reale_dal_20_domenica_prima_proposta_lunedi_21(testo):
    # Riproduce l'estrazione effettiva del vecchio modello: soltanto la data puntuale.
    old = richiesta(preferenze=[demo.Preferenza(data="2026-12-20", fascia="qualsiasi")])
    a = consolida_disponibilita(old, testo, ADESSO.date())
    proposto, alternative, _ = demo.scegli_orari(calendario(), a, adesso=ADESSO)
    assert proposto == dt.datetime(2026, 12, 21, 9, tzinfo=ROMA)
    assert all(o.date() >= dt.date(2026, 12, 20) for o in [proposto, *alternative])
    assert a.disponibilita[0].dal == dt.date(2026, 12, 20)


def test_giorno_esatto_non_disponibile_non_ripiega_su_altri_giorni():
    a = richiesta(preferenze=[demo.Preferenza(data="2026-12-20", fascia="qualsiasi")])
    assert demo.scegli_orari(calendario(), a, adesso=ADESSO)[0] is None
    a.prima_possibile = True
    assert demo.scegli_orari(calendario(), a, adesso=ADESSO)[0] is None


def test_intervalli_e_fasce_non_sono_annullati_dal_prima_possibile():
    a = richiesta(
        True,
        [Disponibilita(dal=dt.date(2026, 12, 21), al=dt.date(2026, 12, 22), fascia="pomeriggio")],
    )
    busy = [(dt.datetime(2026, 12, 21, 0, tzinfo=ROMA), dt.datetime(2026, 12, 22, 0, tzinfo=ROMA))]
    proposto, alternative, _ = demo.scegli_orari(calendario(busy), a, adesso=ADESSO)
    assert proposto == dt.datetime(2026, 12, 22, 14, tzinfo=ROMA)
    assert all(o.date() == dt.date(2026, 12, 22) and o.hour >= 14 for o in [proposto, *alternative])


def test_nessuno_slot_nell_intervallo_o_oltre_orizzonte_chiede_disponibilita():
    for finestra in (
        Disponibilita(dal=dt.date(2026, 12, 20), al=dt.date(2026, 12, 20)),
        Disponibilita(dal=dt.date(2027, 1, 20)),
    ):
        a = richiesta(finestre=[finestra])
        slot, alternative, _ = demo.scegli_orari(calendario(), a, adesso=ADESSO)
        assert slot is None and alternative == []
        gemini = Mock()
        corpo = componi_appuntamento(
            gemini, "appuntamento", a, proposto=slot, alternative=alternative
        )
        assert "non risultano orari compatibili" in corpo[0]
        gemini.models.generate_content.assert_not_called()


def test_date_nella_risposta_sono_formattate_dal_backend():
    a = richiesta(finestre=[Disponibilita(dal=dt.date(2026, 12, 20))])
    slot, alternative, _ = demo.scegli_orari(calendario(), a, adesso=ADESSO)
    gemini = Mock()
    corpo = "\n".join(
        componi_appuntamento(gemini, "appuntamento", a, proposto=slot, alternative=alternative)
    )
    assert "lunedì 21 dicembre alle 09:00" in corpo
    assert "15 dicembre" not in corpo and "16 dicembre" not in corpo
    gemini.models.generate_content.assert_not_called()


def test_validazione_prima_di_invio_protegge_proposta_e_alternative():
    a = richiesta(finestre=[Disponibilita(dal=dt.date(2026, 12, 20))])
    p = {
        "versione_appuntamenti": VERSIONE_APPUNTAMENTI,
        "orario": "2026-12-21T09:00:00+01:00",
        "alternative": [],
    }
    verifica_proposta(p, a, adesso=ADESSO)
    with pytest.raises(ValueError):
        verifica_proposta({**p, "alternative": ["2026-12-16T09:00:00+01:00"]}, a, adesso=ADESSO)
    with pytest.raises(ValueError):
        verifica_proposta({**p, "versione_appuntamenti": None}, a, adesso=ADESSO)
    with pytest.raises(ValueError):
        verifica_proposta(p, a, adesso=dt.datetime(2026, 12, 22, tzinfo=ROMA))


def test_intervalli_invalidi_o_estrazione_contraddittoria_non_creano_proposte():
    with pytest.raises(ValidationError):
        Disponibilita(dal=dt.date(2026, 12, 23), al=dt.date(2026, 12, 20))
    a = richiesta(finestre=[Disponibilita(al=dt.date(2026, 12, 18))])
    with pytest.raises(ValueError):
        consolida_disponibilita(a, RICHIESTA, ADESSO.date())


def test_storico_non_duplica_proposte_citate_e_usa_data_del_messaggio(coda, monkeypatch):
    import base64

    def con_testo(id, ordine, testo, inviato=False):
        m = messaggio(id, ordine, inviato=inviato)
        m["payload"]["body"]["data"] = base64.urlsafe_b64encode(testo.encode()).decode()
        m["internalDate"] = str(int(ADESSO.timestamp() * 1000) + ordine * 1000)
        return m

    coda.posta.raw["messages"] = [
        con_testo("m1", 1, RICHIESTA),
        con_testo("m2", 2, "Le proponiamo il 15 dicembre.", True),
        con_testo("m3", 3, SOLLECITO),
    ]
    a = richiesta(preferenze=[demo.Preferenza(data="2026-12-20", fascia="qualsiasi")])
    analizza = Mock(return_value=a)
    monkeypatch.setattr(demo, "analizza", analizza)
    originale = demo.scegli_orari
    monkeypatch.setattr(demo, "scegli_orari", lambda c, a: originale(c, a, adesso=ADESSO))
    monkeypatch.setattr(coda.servizio, "google", lambda: (object(), calendario()))
    monkeypatch.setattr(demo, "scrivi_risposta", componi_appuntamento)
    row = pronta(coda)
    assert row["anteprima"]["orario"] == "2026-12-21T09:00:00+01:00"
    assert row["anteprima"]["analisi"]["disponibilita"][0]["dal"] == "2026-12-20"
    assert analizza.call_args.args[3] == ADESSO.date()
    assert analizza.call_args.args[1].count("Le proponiamo il 15 dicembre.") == 1
    assert "ha scritto:" not in analizza.call_args.args[1]
    assert "21 dicembre" in row["anteprima"]["bozza"]


def test_aggiornamento_coda_invalida_vecchie_proposte_senza_inviare(coda):
    row = pronta(coda)

    def vecchia(data):
        data["anteprima"]["analisi"]["categoria"] = "appuntamento"
        data["anteprima"].pop("versione_appuntamenti", None)
        data["anteprima"]["orario"] = "2026-12-15T14:00:00+01:00"
        data["testo_operatore"] = "Modifica precedente"

    row = coda.archivio.modifica(row["id"], vecchia)
    with pytest.raises(ErroreServizio, match="aggiornare"):
        coda.invia(row["id"], "Testo", row["revisione"])
    row = coda.archivio.leggi(row["id"])
    assert row["stato"] == "da_rispondere" and row["bozza_precedente"] == "Modifica precedente"
    assert coda.posta.inviati == []


def test_citazioni_restano_separate_dalle_disponibilita():
    assert "15 dicembre" not in estrai_testo(SOLLECITO)
    a = richiesta(finestre=[Disponibilita(dal=dt.date(2026, 12, 20))])
    assert not compatibile(dt.datetime(2026, 12, 15, 14, tzinfo=ROMA), a)
