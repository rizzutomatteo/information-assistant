import datetime as dt
from types import SimpleNamespace
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import httplib2
import pytest
from googleapiclient.errors import HttpError
from test_conversazioni import coda as coda
from test_conversazioni import messaggio, pronta
from test_integrazione import analisi
from test_integrazione import servizio as servizio

import demo_appuntamenti as demo
from appuntamenti import VERSIONE_APPUNTAMENTI, seleziona_conferma
from posta_google import PostaGoogle
from servizio import ErroreServizio

ORA = (dt.datetime.now(ZoneInfo("Europe/Rome")) + dt.timedelta(days=7)).replace(
    hour=9, minute=0, second=0, microsecond=0
)
ALTERNATIVA = ORA + dt.timedelta(hours=1)


def conferma(orario=ORA):
    return analisi("appuntamento").model_copy(
        update={"azione_appuntamento": "conferma", "orario_confermato": orario}
    )


def riferimento():
    return {
        "chiave": "proposta-inviata",
        "proposte": [ORA.isoformat(), ALTERNATIVA.isoformat()],
        "azione": "conferma",
    }


@pytest.mark.parametrize(
    "testo,orario,atteso",
    [
        (f"Confermo il {ORA.day} alle 09:00", ORA, ORA),
        (f"Confermo il {ORA.day} alle 10:00", ALTERNATIVA, ALTERNATIVA),
        ("Confermo, grazie.", None, ORA),
        ("Forse, devo verificare", None, None),
        ("Confermo oppure potrei alle 11?", ORA, None),
        (f"Confermo il {ORA.day} alle 10:00", ORA, None),
        ("Confermo", ORA + dt.timedelta(days=1), None),
        ("Confermo il 1/1/2001 alle 09:00", ORA, None),
    ],
)
def test_scelta_collegata_agli_orari_inviati(testo, orario, atteso):
    assert seleziona_conferma(conferma(orario), testo, riferimento()) == atteso
    assert seleziona_conferma(conferma(orario), testo, None) is None


def prepara_conferma(coda, monkeypatch, testo=None):
    monkeypatch.setattr(demo, "analizza", lambda *a: analisi("appuntamento"))
    scelta = Mock(return_value=(ORA, [ALTERNATIVA], False))
    monkeypatch.setattr(demo, "scegli_orari", scelta)
    monkeypatch.setattr(coda.servizio, "google", lambda: (Mock(), Mock()))
    row = pronta(coda)
    sent = coda.invia(row["id"], "Proponiamo un appuntamento.", row["revisione"])
    chiave = sent["invio"]["id"]
    coda.posta.raw["messages"].append(
        messaggio("conferma", 3, testo or f"Confermo il {ORA.day} alle 09:00")
    )
    coda.sincronizza()
    monkeypatch.setattr(demo, "analizza", lambda *a: conferma())
    assert coda.prepara_una()
    row = coda.archivio.leggi(row["id"])
    assert scelta.call_count == 1
    return row, chiave


def test_conferma_salva_calendar_prima_email_e_riusa_proposta(coda, monkeypatch):
    row, chiave = prepara_conferma(coda, monkeypatch)
    assert row["anteprima"]["orario"] == ORA.isoformat()
    assert row["anteprima"]["calendario"]["chiave"] == chiave
    assert "Confermiamo" in row["anteprima"]["bozza"]
    with pytest.raises(ErroreServizio, match="salvataggio"):
        coda.invia(row["id"], row["anteprima"]["bozza"], row["revisione"])

    def evento(*args):
        assert len(coda.posta.inviati) == 1
        return {"id": "stesso-evento"}

    coda.posta.crea_evento.side_effect = evento
    sent = coda.invia(row["id"], row["anteprima"]["bozza"], row["revisione"], True)
    assert sent["invio"]["evento_id"] == "stesso-evento" and len(coda.posta.inviati) == 2
    coda.invia(row["id"], "Non duplicare", row["revisione"], True)
    assert len(coda.posta.inviati) == 2 and coda.posta.crea_evento.call_count == 1


def test_errore_calendar_blocca_email_e_ritenta_sullo_stesso_evento(coda, monkeypatch):
    row, chiave = prepara_conferma(coda, monkeypatch)
    coda.posta.crea_evento.side_effect = [TimeoutError(), {"id": "stesso-evento"}]
    with pytest.raises(ErroreServizio, match="Email non inviata"):
        coda.invia(row["id"], row["anteprima"]["bozza"], row["revisione"], True)
    assert len(coda.posta.inviati) == 1
    row = coda.archivio.leggi(row["id"])
    assert row["stato"] == "da_revisionare"
    coda.invia(row["id"], row["anteprima"]["bozza"], row["revisione"], True)
    assert len(coda.posta.inviati) == 2
    assert all(
        c.args[1]["calendario"]["chiave"] == chiave for c in coda.posta.crea_evento.call_args_list
    )


def test_conferma_ambigua_chiede_chiarimento(coda, monkeypatch):
    row, _ = prepara_conferma(coda, monkeypatch, "Va bene forse ma devo verificare")
    assert row["anteprima"]["orario"] is None
    assert "Può confermare" in row["anteprima"]["bozza"]
    coda.posta.crea_evento.assert_not_called()


def provider(monkeypatch, *, esistente=True):
    calendar = Mock()
    p = PostaGoogle(SimpleNamespace())
    monkeypatch.setattr(p, "sessione", lambda account: (Mock(), calendar, account))
    preview = {
        "orario": ORA.isoformat(),
        "alternative": [],
        "cliente": "cli-01",
        "analisi": conferma().model_dump(mode="json"),
        "versione_appuntamenti": VERSIONE_APPUNTAMENTI,
        "calendario": riferimento(),
    }
    event = {
        "id": p.id_evento("proposta-inviata"),
        "status": "tentative",
        "start": {"dateTime": ORA.isoformat()},
        "end": {"dateTime": (ORA + dt.timedelta(hours=1)).isoformat()},
        "etag": "versione1",
    }
    events = calendar.events.return_value
    events.list.return_value.execute.return_value = {"items": [event] if esistente else []}
    if esistente:
        events.get.return_value.execute.return_value = event
    else:
        events.get.return_value.execute.side_effect = HttpError(
            httplib2.Response({"status": "404"}), b"{}"
        )
    events.patch.return_value.headers = {}
    events.patch.return_value.execute.return_value = {**event, "status": "confirmed"}
    events.insert.return_value.execute.return_value = {**event, "status": "confirmed"}
    return p, preview, event, events


def test_conferma_evento_esistente_esclude_solo_il_proprio_provvisorio(monkeypatch):
    p, preview, event, events = provider(monkeypatch)
    assert (
        p.crea_evento({"account": "agenzia@example.test"}, preview, "nuovo-invio")["id"]
        == event["id"]
    )
    events.insert.assert_not_called()
    assert events.patch.call_args.kwargs["eventId"] == event["id"]
    assert events.patch.call_args.kwargs["body"]["status"] == "confirmed"
    assert events.patch.return_value.headers["If-Match"] == "versione1"
    events.list.return_value.execute.return_value = {
        "items": [event, {**event, "id": "altro-impegno"}]
    }
    with pytest.raises(ErroreServizio, match="non più disponibile"):
        p.verifica_orario({"account": "agenzia@example.test"}, preview)


def test_senza_provvisorio_crea_un_solo_evento_confermato(monkeypatch):
    p, preview, event, events = provider(monkeypatch, esistente=False)
    p.crea_evento({"account": "agenzia@example.test"}, preview, "nuovo-invio")
    assert events.insert.call_args.kwargs["body"]["status"] == "confirmed"
    assert events.insert.call_args.kwargs["body"]["id"] == event["id"]
    events.get.return_value.execute.side_effect = None
    events.get.return_value.execute.return_value = {**event, "status": "confirmed"}
    p.crea_evento({"account": "agenzia@example.test"}, preview, "ulteriore-tentativo")
    assert events.insert.call_count == 1
    events.patch.assert_not_called()


def test_alternativa_aggiorna_lo_stesso_evento(monkeypatch):
    p, preview, event, events = provider(monkeypatch)
    preview["orario"] = ALTERNATIVA.isoformat()
    preview["analisi"] = conferma(ALTERNATIVA).model_dump(mode="json")
    p.crea_evento({"account": "agenzia@example.test"}, preview, "nuovo-invio")
    assert events.patch.call_args.kwargs["eventId"] == event["id"]
    assert events.patch.call_args.kwargs["body"]["start"]["dateTime"] == ALTERNATIVA.isoformat()
    events.insert.assert_not_called()
