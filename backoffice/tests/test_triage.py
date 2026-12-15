from unittest.mock import Mock

import pytest
from test_conversazioni import coda as coda
from test_conversazioni import pronta
from test_integrazione import MAIL, analisi
from test_integrazione import servizio as servizio

import demo_appuntamenti as demo
from servizio import ErroreServizio
from triage import VERSIONE_FILTRO


@pytest.mark.parametrize("categoria", ["spam", "pubblicita", "non_pertinente"])
@pytest.mark.parametrize("mittente", ["cliente@example.test", "sconosciuto@example.test"])
def test_classificazione_esclude_prima_di_polizze_rag_generazione_e_google(
    servizio, monkeypatch, categoria, mittente
):
    monkeypatch.setattr(demo, "analizza", lambda *args: analisi(categoria))
    rispondi = Mock(side_effect=AssertionError("Risposta non consentita"))
    polizze = Mock(side_effect=AssertionError("Nessun dato assicurativo per messaggi esclusi"))
    fonti = Mock(side_effect=AssertionError("Retrieval non necessario"))
    google = Mock(side_effect=AssertionError("Nessuna scrittura Google"))
    monkeypatch.setattr(demo, "scrivi_risposta", rispondi)
    monkeypatch.setattr(servizio, "contesto_cliente", polizze)
    monkeypatch.setattr(servizio, "_fonti", fonti)
    monkeypatch.setattr(servizio, "google", google)
    p = servizio.anteprima({**MAIL, "mittente": mittente})
    assert p["fase"] == "esclusa" and not p["risposta_necessaria"]
    assert p["bozza"] == "" and p["orario"] is None and p["contesto"]["polizze"] == []
    with pytest.raises(ErroreServizio, match="escluso"):
        servizio.applica(p["id"], "Testo arbitrario")
    assert not any(m.called for m in (rispondi, polizze, fonti, google))


@pytest.mark.parametrize("categoria", ["spam", "pubblicita", "non_pertinente"])
def test_coda_esclusa_non_risponde_e_non_riprova_in_loop(coda, monkeypatch, categoria):
    monkeypatch.setattr(demo, "analizza", lambda *args: analisi(categoria))
    coda.sincronizza()
    coda.prepara_una()
    row = coda.archivio.elenco()[0]
    assert row["stato"] == "esclusa" and row["anteprima"]["bozza"] == ""
    assert not coda.prepara_una()
    with pytest.raises(ErroreServizio):
        coda.invia(row["id"], "Testo arbitrario", row["revisione"])
    assert coda.posta.inviati == []


def test_migrazione_rimuove_risposte_vecchie_e_conserva_modifiche_operatore(coda):
    row = pronta(coda)

    def legacy(data):
        data.pop("versione_filtro", None)
        data["testo_operatore"] = "Correzione manuale"
        data["anteprima"]["analisi"]["categoria"] = "spam"

    coda.archivio.modifica(row["id"], legacy)
    coda.aggiorna_filtro()
    aggiornata = coda.archivio.leggi(row["id"])
    assert aggiornata["stato"] == "esclusa" and aggiornata["anteprima"]["bozza"] == ""
    assert aggiornata["testo_operatore"] is None
    assert aggiornata["bozza_precedente"] == "Correzione manuale"
    revisione = aggiornata["revisione"]
    coda.aggiorna_filtro()
    assert coda.archivio.leggi(row["id"])["revisione"] == revisione


def test_migrazione_preserva_rinvii_e_rivaluta_alla_riapertura(coda):
    row = pronta(coda)
    row = coda.azione(row["id"], "rimanda", row["revisione"])
    coda.archivio.modifica(row["id"], lambda d: d.pop("versione_filtro", None))
    coda.aggiorna_filtro()
    row = coda.archivio.leggi(row["id"])
    assert row["stato"] == "rimandata" and row["filtro_da_rivalutare"]
    assert coda.azione(row["id"], "riapri", row["revisione"])["stato"] == "da_rispondere"


def test_vecchia_bozza_spam_pronta_non_aggira_blocco_invio(coda):
    row = pronta(coda)
    row = coda.archivio.modifica(
        row["id"], lambda d: d["anteprima"]["analisi"].update(categoria="spam")
    )
    with pytest.raises(ErroreServizio):
        coda.invia(row["id"], "Testo arbitrario", row["revisione"])
    assert coda.posta.inviati == []


def test_operatore_puo_recuperare_falso_positivo_solo_per_messaggio_corrente(coda, monkeypatch):
    monkeypatch.setattr(demo, "analizza", lambda *args: analisi("pubblicita"))
    coda.sincronizza()
    coda.prepara_una()
    row = coda.archivio.elenco()[0]
    assert row["stato"] == "esclusa"
    row = coda.azione(row["id"], "includi", row["revisione"])
    assert row["inclusa_manualmente"]
    coda.prepara_una()
    row = coda.archivio.leggi(row["id"])
    assert row["stato"] == "da_revisionare"
    assert row["anteprima"]["categoria_originale"] == "pubblicita"
    assert row["anteprima"]["analisi"]["categoria"] == "richiesta_assicurativa"
    assert row["versione_filtro"] == VERSIONE_FILTRO
    coda.posta.aggiungi()
    coda.sincronizza()
    coda.prepara_una()
    row = coda.archivio.leggi(row["id"])
    assert not row["inclusa_manualmente"] and row["stato"] == "esclusa"
    assert coda.posta.inviati == []


@pytest.mark.parametrize("categoria", ["spam", "pubblicita", "non_pertinente"])
def test_cli_non_genera_cortesia_anche_per_cliente_registrato(monkeypatch, categoria):
    monkeypatch.setattr(demo, "analizza", lambda *args: analisi(categoria))
    rispondi = Mock(side_effect=AssertionError("Nessuna bozza per spam"))
    modifica = Mock(side_effect=AssertionError("Nessuna modifica della casella"))
    monkeypatch.setattr(demo, "prepara_bozza", rispondi)
    monkeypatch.setattr(demo, "modifica", modifica)
    demo.gestisci(
        MAIL,
        (object(), object(), object()),
        lambda mittente: {"codice": "cli-01", "nome": "Cliente Uno"},
        {},
        False,
    )
    assert not rispondi.called and not modifica.called
