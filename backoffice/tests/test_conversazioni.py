import copy
import datetime as dt
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from test_integrazione import accedi
from test_integrazione import servizio as servizio

import demo_appuntamenti as demo
from conversazioni import Archivio, CodaConversazioni
from posta_google import normalizza_thread
from server import crea_app
from servizio import ErroreServizio


def messaggio(identificativo, ordine=1, testo="Qual è il premio della polizza?", inviato=False):
    import base64

    return {
        "id": identificativo,
        "internalDate": str(1800000000000 + ordine * 1000),
        "labelIds": ["SENT"] if inviato else ["INBOX"],
        "payload": {
            "mimeType": "text/plain",
            "headers": [
                {
                    "name": "From",
                    "value": "agenzia@example.test"
                    if inviato
                    else "Cliente <cliente@example.test>",
                },
                {
                    "name": "To",
                    "value": "cliente@example.test" if inviato else "agenzia@example.test",
                },
                {"name": "Subject", "value": "Premio polizza"},
                {"name": "Message-ID", "value": f"<{identificativo}@example.test>"},
            ],
            "body": {"data": base64.urlsafe_b64encode(testo.encode()).decode()},
        },
    }


class PostaFinta:
    def __init__(self):
        self.account = "agenzia@example.test"
        self.raw = {"id": "t1", "messages": [messaggio("m1")]}
        self.inviati = []
        self.timeout = False
        self.verifica_orario = Mock()
        self.crea_evento = Mock(return_value={"id": "evento-1"})

    def snapshot(self):
        return normalizza_thread(copy.deepcopy(self.raw), self.account)

    def sincronizza(self, conosciuti):
        return self.account, [self.snapshot()]

    def leggi(self, thread, account):
        if account != self.account:
            raise ErroreServizio(409, "Account Google diverso dalla conversazione.")
        return self.snapshot()

    def aggiungi(self, inviato=False):
        numero = len(self.raw["messages"]) + 1
        self.raw["messages"].append(
            messaggio(f"m{numero}", numero, "Messaggio successivo", inviato)
        )

    def invia(self, snapshot, testo, identificativo):
        self.inviati.append((snapshot, testo, identificativo))
        self.aggiungi(inviato=True)
        if self.timeout:
            raise TimeoutError()
        return {"id": self.raw["messages"][-1]["id"], "threadId": "t1"}

    def cerca_invio(self, account, identificativo):
        if any(s[2] == identificativo for s in self.inviati):
            return {"id": "inviata-1", "threadId": "t1"}
        return None


@pytest.fixture
def coda(servizio):
    return CodaConversazioni(servizio, PostaFinta())


@pytest.fixture
def http(servizio, coda):
    with TestClient(crea_app(servizio, coda), base_url="https://backoffice") as client:
        yield client


def pronta(coda):
    coda.sincronizza()
    assert coda.prepara_una()
    row = coda.archivio.elenco()[0]
    assert row["stato"] == "da_revisionare"
    return row


def test_sincronizzazione_deduplicata_e_storico_al_modello(coda, monkeypatch):
    coda.posta.aggiungi(inviato=True)
    coda.posta.aggiungi()
    analizza = Mock(wraps=demo.analizza)
    monkeypatch.setattr(demo, "analizza", analizza)
    row = pronta(coda)
    coda.sincronizza()
    assert len(coda.archivio.elenco()) == 1
    assert coda.archivio.leggi(row["id"])["revisione"] == row["revisione"]
    assert not coda.prepara_una()
    assert len(row["snapshot"]["messaggi"]) == 3
    testo = analizza.call_args.args[1]
    assert "Agenzia" in testo and "Interlocutore" in testo and "ultimo messaggio" in testo
    assert "cliente@example.test" not in testo
    assert coda.posta.inviati == [] and not coda.posta.crea_evento.called


def test_riepilogo_progressivo_conserva_tutti_i_blocchi_mascherati(coda, monkeypatch):
    coda.posta.raw["messages"] = [
        messaggio(f"m{i}", i, "cliente@example.test " + "a" * 9000) for i in range(12)
    ]
    chiamate = []

    def riassumi(client, testo, config):
        chiamate.append(testo)
        return SimpleNamespace(text="Riepilogo richieste precedenti")

    monkeypatch.setattr(demo, "chiedi_a_gemini", riassumi)
    row = pronta(coda)
    assert len(chiamate) >= 3 and all("cliente@example.test" not in c for c in chiamate)
    assert row["anteprima"]["riepilogo_storico"] == "Riepilogo richieste precedenti"


def test_stati_persistono_e_nuova_risposta_riapre_la_conversazione(coda):
    row = pronta(coda)
    row = coda.azione(row["id"], "rimanda", row["revisione"])
    row = coda.azione(row["id"], "riapri", row["revisione"])
    assert row["stato"] == "da_revisionare"
    row = coda.azione(row["id"], "concludi", row["revisione"])
    assert row["stato"] == "conclusa"
    coda.posta.aggiungi()
    coda.sincronizza()
    row = coda.archivio.leggi(row["id"])
    assert row["stato"] == "da_rispondere" and row["anteprima"] is None
    nuovo = CodaConversazioni(coda.servizio, coda.posta)
    assert nuovo.archivio.leggi(row["id"]) == row
    assert nuovo.archivio.path.stat().st_mode & 0o777 == 0o600


def test_messaggi_inviati_da_gmail_passano_in_attesa_senza_rigenerare(coda):
    row = pronta(coda)
    coda.posta.aggiungi(inviato=True)
    coda.sincronizza()
    assert coda.archivio.leggi(row["id"])["stato"] == "in_attesa"
    assert not coda.prepara_una()


def test_modifiche_preservate_se_arriva_un_nuovo_messaggio(coda):
    row = pronta(coda)
    row = coda.modifica_bozza(
        row["id"], "Testo modificato", row["snapshot"]["versione"], row["revisione"]
    )
    coda.posta.aggiungi()
    coda.sincronizza()
    current = coda.archivio.leggi(row["id"])
    assert current["bozza_precedente"] == "Testo modificato" and current["testo_operatore"] is None
    current = coda.modifica_bozza(
        row["id"], "Ultima modifica locale", row["snapshot"]["versione"], row["revisione"]
    )
    assert (
        current["bozza_precedente"] == "Ultima modifica locale"
        and current["testo_operatore"] is None
    )
    assert coda.prepara_una()
    assert coda.archivio.leggi(row["id"])["bozza_precedente"] == "Ultima modifica locale"


def test_generazione_superata_non_sovrascrive_la_nuova_versione(coda, monkeypatch):
    originale = coda.servizio.anteprima

    def durante(*a, **kw):
        preview = originale(*a, **kw)
        coda.posta.aggiungi()
        coda.sincronizza()
        return preview

    monkeypatch.setattr(coda.servizio, "anteprima", durante)
    coda.sincronizza()
    coda.prepara_una()
    row = coda.archivio.elenco()[0]
    assert row["stato"] == "da_rispondere" and row["anteprima"] is None


def test_errori_generazione_non_espongono_dati_e_richiedono_rigenera(coda, monkeypatch):
    monkeypatch.setattr(coda.servizio, "anteprima", Mock(side_effect=RuntimeError("dato-segreto")))
    coda.sincronizza()
    coda.prepara_una()
    row = coda.archivio.elenco()[0]
    assert row["stato"] == "errore" and "dato-segreto" not in row["errore"]
    assert not coda.prepara_una()
    assert coda.azione(row["id"], "rigenera", row["revisione"])["stato"] == "da_rispondere"


def test_invio_esplicito_idempotente_e_nessun_calendario_senza_consenso(coda):
    row = pronta(coda)
    result = coda.invia(row["id"], "Risposta controllata", row["revisione"])
    assert result["stato"] == "in_attesa" and result["invio"]["message_id"]
    assert coda.invia(row["id"], "Retry", row["revisione"])["stato"] == "in_attesa"
    nuovo = CodaConversazioni(coda.servizio, coda.posta)
    nuovo.invia(row["id"], "Retry dopo riavvio", row["revisione"])
    assert len(coda.posta.inviati) == 1 and coda.posta.inviati[0][1] == "Risposta controllata"
    assert coda.posta.inviati[0][0]["mail"]["mittente"] == "cliente@example.test"
    assert not coda.posta.crea_evento.called


def test_due_invi_concorrenti_non_spediscono_due_email(coda):
    row = pronta(coda)

    def invia():
        try:
            coda.invia(row["id"], "Risposta", row["revisione"])
            return 200
        except ErroreServizio as error:
            return error.status

    with ThreadPoolExecutor(max_workers=2) as pool:
        risultati = list(pool.map(lambda _: invia(), range(2)))
    assert 200 in risultati and set(risultati) <= {200, 409}
    assert len(coda.posta.inviati) == 1


def test_nuova_email_blocca_invio_e_conserva_la_bozza(coda):
    row = pronta(coda)
    row = coda.modifica_bozza(
        row["id"], "Risposta corretta", row["snapshot"]["versione"], row["revisione"]
    )
    coda.posta.aggiungi()
    with pytest.raises(ErroreServizio, match="Nuovi messaggi"):
        coda.invia(row["id"], "Risposta corretta", row["revisione"])
    current = coda.archivio.leggi(row["id"])
    assert (
        current["bozza_precedente"] == "Risposta corretta" and current["stato"] == "da_rispondere"
    )
    assert coda.posta.inviati == []


@pytest.mark.parametrize("variazione", ["account", "cliente", "polizze"])
def test_account_e_dati_cliente_ricontrollati_prima_di_inviare(coda, monkeypatch, variazione):
    row = pronta(coda)
    if variazione == "account":
        coda.posta.account = "altra@example.test"
    elif variazione == "cliente":
        monkeypatch.setattr(coda.servizio, "mittente_cliente", lambda email: {"cliente": None})
    else:
        originale = coda.servizio.contesto_cliente

        def cambiato(*a, **kw):
            d = originale(*a, **kw)
            d["meta"] = {"versione_dati": "cambiata"}
            return d

        monkeypatch.setattr(coda.servizio, "contesto_cliente", cambiato)
    with pytest.raises(ErroreServizio):
        coda.invia(row["id"], "Risposta", row["revisione"])
    assert coda.posta.inviati == []


def test_timeout_blocca_retry_e_riconcilia_invii_gia_accettati(coda):
    row = pronta(coda)
    coda.posta.timeout = True
    with pytest.raises(ErroreServizio, match="non verificato"):
        coda.invia(row["id"], "Risposta", row["revisione"])
    current = coda.archivio.leggi(row["id"])
    assert current["stato"] == "verifica_necessaria"
    for action in ("rigenera", "riapri", "concludi"):
        with pytest.raises(ErroreServizio):
            coda.azione(row["id"], action, current["revisione"])
    with pytest.raises(ErroreServizio):
        coda.invia(row["id"], "Retry", current["revisione"])
    assert coda.verifica_invio(row["id"])["stato"] == "in_attesa"
    assert len(coda.posta.inviati) == 1


def test_riavvio_recupera_generazioni_ma_non_riprova_invio(coda):
    coda.sincronizza()
    row = coda.archivio.reclama()
    coda.archivio.recupera_interrotte()
    assert coda.archivio.leggi(row["id"])["stato"] == "da_rispondere"
    coda.archivio.modifica(row["id"], lambda d: d.update(stato="in_invio"))
    coda.archivio.recupera_interrotte()
    assert coda.archivio.leggi(row["id"])["stato"] == "verifica_necessaria"
    assert coda.posta.inviati == []


def test_calendario_parziale_non_causa_reinvio_e_conserva_proposta(coda):
    row = pronta(coda)
    futura = (dt.datetime.now(dt.UTC) + dt.timedelta(days=1)).isoformat()
    row = coda.archivio.modifica(row["id"], lambda d: d["anteprima"].update(orario=futura))
    coda.posta.crea_evento.side_effect = [TimeoutError(), {"id": "evento-1"}]
    result = coda.invia(row["id"], "Risposta", row["revisione"], True)
    assert result["stato"] == "in_attesa" and "Appuntamento" in result["errore"]
    coda.sincronizza()  # Il messaggio inviato invalida la vecchia anteprima.
    assert coda.archivio.leggi(row["id"])["anteprima"] is None
    assert coda.evento(row["id"])["invio"]["evento_id"] == "evento-1"
    assert len(coda.posta.inviati) == 1 and coda.posta.crea_evento.call_count == 2
    assert (
        coda.posta.crea_evento.call_args_list[0].args[2]
        == coda.posta.crea_evento.call_args_list[1].args[2]
    )


def test_api_isolamento_validazione_editor_e_invii(http, coda):
    row = pronta(coda)
    key = row["id"]
    assert http.get("/api/conversazioni").status_code == 401
    assert (
        http.post(
            f"/api/conversazioni/{key}/invia",
            json={"testo": "Risposta", "revisione": row["revisione"]},
        ).status_code
        == 401
    )
    accedi(http)
    assert http.get("/api/conversazioni").headers["cache-control"] == "no-store"
    assert http.get("/api/conversazioni?stato=ignoto").status_code == 422
    assert http.get(f"/api/conversazioni/{key}").json()["snapshot"]["thread"] == "t1"
    altro = Archivio(coda.archivio.path, "op-altro")
    altro_key = altro.importa(coda.posta.snapshot())["id"]
    assert http.get(f"/api/conversazioni/{altro_key}").status_code == 404
    assert (
        http.post(
            f"/api/conversazioni/{key}/invia",
            json={"testo": "x", "revisione": 1, "to": "altro@example.test"},
        ).status_code
        == 422
    )
    assert (
        http.post(
            f"/api/conversazioni/{key}/invia", json={"testo": " ", "revisione": row["revisione"]}
        ).status_code
        == 422
    )
    r = http.patch(
        f"/api/conversazioni/{key}/bozza",
        json={
            "testo": "Testo operatore",
            "versione": row["snapshot"]["versione"],
            "revisione": row["revisione"],
        },
    )
    assert r.status_code == 200
    assert (
        http.post(
            f"/api/conversazioni/{key}/invia",
            json={"testo": "Testo operatore", "revisione": r.json()["revisione"]},
        ).status_code
        == 200
    )
    assert len(coda.posta.inviati) == 1


def test_revoca_impedisce_invio_e_lettura_coda(http, coda, monkeypatch):
    row = pronta(coda)
    accedi(http)
    monkeypatch.setattr(
        coda.servizio, "verifica_operatore", Mock(side_effect=ErroreServizio(403, "Revocato"))
    )
    assert http.get("/api/conversazioni").status_code == 403
    assert (
        http.post(
            f"/api/conversazioni/{row['id']}/invia",
            json={"testo": "Risposta", "revisione": row["revisione"]},
        ).status_code
        == 403
    )
    assert coda.posta.inviati == []


def test_worker_prepara_automaticamente_senza_azioni_google(coda, monkeypatch):
    import threading

    pronto = threading.Event()
    originale = coda.servizio.anteprima

    def genera(*a, **kw):
        result = originale(*a, **kw)
        pronto.set()
        return result

    coda.servizio.config = replace(coda.servizio.config, automazione_posta=True)
    monkeypatch.setattr(
        coda.servizio, "stato", lambda: {"google_collegato": True, "gemini_configurato": True}
    )
    monkeypatch.setattr(coda.servizio, "anteprima", genera)
    coda.avvia()
    try:
        assert pronto.wait(3)
    finally:
        coda.ferma()
    assert coda.archivio.elenco()[0]["stato"] == "da_revisionare"
    assert coda.posta.inviati == [] and not coda.posta.crea_evento.called


def test_retrieval_usa_anche_il_contesto_del_dialogo(coda, monkeypatch):
    coda.posta.raw["messages"][0]["payload"]["body"]["data"] = "UXVhbGUgZnJhbmNoaWdpYSBhdXRvPw=="
    coda.posta.aggiungi()
    fonti = Mock(wraps=coda.servizio._fonti)
    monkeypatch.setattr(coda.servizio, "_fonti", fonti)
    pronta(coda)
    domanda = fonti.call_args.args[0]
    assert "Messaggio successivo" in domanda and "franchigia auto" in domanda


def test_verifica_invio_con_risposta_successiva_non_perde_la_richiesta(coda):
    row = pronta(coda)
    coda.posta.timeout = True
    with pytest.raises(ErroreServizio):
        coda.invia(row["id"], "Risposta", row["revisione"])
    coda.posta.aggiungi()
    coda.sincronizza()
    assert coda.archivio.leggi(row["id"])["stato"] == "verifica_necessaria"
    assert coda.verifica_invio(row["id"])["stato"] == "da_rispondere"
    assert len(coda.posta.inviati) == 1


def test_due_editor_stessa_versione_non_sovrascrivono_modifiche(coda):
    row = pronta(coda)
    coda.modifica_bozza(row["id"], "Primo editor", row["snapshot"]["versione"], row["revisione"])
    with pytest.raises(ErroreServizio, match="aggiornata"):
        coda.modifica_bozza(
            row["id"], "Secondo editor", row["snapshot"]["versione"], row["revisione"]
        )
    assert coda.archivio.leggi(row["id"])["testo_operatore"] == "Primo editor"


def test_coda_prepara_prima_le_conversazioni_piu_recenti(coda):
    vecchia = coda.posta.snapshot()
    recente = copy.deepcopy(vecchia)
    recente["thread"] = "t2"
    recente["ultimo_il"] = "2030-01-01T10:00:00+00:00"
    seconda = coda.archivio.importa(recente)
    coda.archivio.importa(vecchia)  # Inserita per ultima ma con messaggi più vecchi.
    assert coda.archivio.reclama()["id"] == seconda["id"]


def test_appuntamento_pendente_sopravvive_a_un_nuovo_scambio(coda):
    row = pronta(coda)
    futura = (dt.datetime.now(dt.UTC) + dt.timedelta(days=1)).isoformat()
    row = coda.archivio.modifica(row["id"], lambda d: d["anteprima"].update(orario=futura))
    coda.posta.crea_evento.side_effect = [TimeoutError(), {"id": "evento-1"}]
    primo = coda.invia(row["id"], "Prima risposta", row["revisione"], True)
    coda.posta.aggiungi()
    coda.sincronizza()
    coda.prepara_una()
    nuovo = coda.archivio.leggi(row["id"])
    secondo = coda.invia(row["id"], "Seconda risposta", nuovo["revisione"])
    assert secondo["eventi_pendenti"][0]["id"] == primo["invio"]["id"]
    assert coda.evento(row["id"])["eventi_pendenti"] == []
    assert coda.posta.crea_evento.call_args.args[2] == primo["invio"]["id"]
    assert len(coda.posta.inviati) == 2
