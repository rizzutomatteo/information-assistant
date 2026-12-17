import json
from dataclasses import replace

import httpx
import jwt
import pytest
from test_gestionale import IMPOSTAZIONI, META, PASSWORD, POLIZZE, SEGRETO, accedi, dettaglio

from assistente.gestionale import ClientGestionale
from assistente.rag.client import ClientAssistente
from assistente.server import crea_app

TOKEN = "internal-chat-test-token-123456789012345"
TOKEN_REGISTRO = "internal-log-test-token-123456789012345"


@pytest.fixture
async def setup(anagrafe):
    await anagrafe.prepara_demo_gestionale(PASSWORD)
    requests = []
    turns = []

    def upstream(r):
        identity = jwt.decode(
            r.headers["Authorization"].removeprefix("Bearer "),
            SEGRETO,
            algorithms=["HS256"],
            audience="gestionale-api",
        )
        customer = identity["sub"]
        assert identity["role"] == "cliente" and identity["scope"] == "polizze:read"
        assert r.url.path.startswith("/v1/me/")
        requests.append((customer, r.url.path))
        if r.url.path == "/v1/me/polizze":
            return httpx.Response(
                200, json={"meta": META, "polizze": [{"numero": n} for n in POLIZZE[customer]]}
            )
        parts = r.url.path.split("/")
        number = parts[4]
        if number not in POLIZZE[customer]:
            return httpx.Response(404)
        if r.url.path.endswith("/rate"):
            return httpx.Response(
                200,
                json={
                    "meta": META,
                    "numero_polizza": number,
                    "rate": [
                        {"scadenza": "2026-12-01", "importo_euro": "316.90", "stato": "da pagare"}
                    ],
                },
            )
        if r.url.path.endswith("/sinistri"):
            return httpx.Response(
                200,
                json={
                    "meta": META,
                    "numero_polizza": number,
                    "sinistri": [
                        {
                            "numero": "SIN-2026-004512",
                            "stato": "in perizia",
                            "data_evento": "2026-11-01",
                            "aperto_il": "2026-11-02",
                            "garanzia": "RCA",
                            "descrizione": "Evento demo",
                            "referente": "CONTATTO_DA_ESCLUDERE",
                            "telefono_referente": "TELEFONO_DA_ESCLUDERE",
                            "note_interne": "SEGRETO_INTERNO",
                            "riserva_euro": "998877",
                        }
                    ],
                },
            )
        return httpx.Response(
            200,
            json={
                "meta": META,
                "polizza": {
                    **dettaglio(number),
                    "prodotto_codice": "velaria-auto",
                    "area": "auto_e_altri_veicoli",
                    "decorrenza": "2025-12-01",
                    "frazionamento": "semestrale",
                    "pagamento": {"iban": "IBAN_DA_ESCLUDERE"},
                    "note_interne": "SEGRETO_INTERNO",
                },
            },
        )

    def rag_upstream(r):
        assert r.url.path == "/turno/frontoffice"
        assert r.headers["Authorization"] == "Bearer " + TOKEN
        data = json.loads(r.content)
        turns.append(data)
        reply = {
            "testo": "Risposta di prova",
            "citazioni": [],
            "intento": "prodotto",
            "confidenza": "bassa",
            "accesso": False,
            "operatore": False,
        }
        return httpx.Response(
            200,
            text="event: risposta\ndata: " + json.dumps(reply) + "\n\n",
            headers={"Content-Type": "text/event-stream"},
        )

    gestionale = ClientGestionale(
        IMPOSTAZIONI, httpx.AsyncClient(transport=httpx.MockTransport(upstream))
    )
    rag = ClientAssistente(
        "http://rag", client=httpx.AsyncClient(transport=httpx.MockTransport(rag_upstream))
    )
    app = crea_app(
        replace(IMPOSTAZIONI, rag_segreto=TOKEN),
        client=rag,
        anagrafe=anagrafe,
        gestionale=gestionale,
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="https://portale"
    ) as http:
        yield http, requests, turns, gestionale
    await rag.chiudi()
    await gestionale.chiudi()


async def chat(http, text="Le mie polizze", session="stesso-id-dal-browser"):
    response = await http.post(
        "/api/chat", json={"messaggio": text, "sessione": session, "lingua": "it"}
    )
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    return response


async def test_ospite_non_interroga_il_gestionale(setup):
    http, requests, turns, _ = setup
    await chat(http, "Cos’è una franchigia?")
    assert requests == [] and turns[-1]["contesto"] is None
    assert turns[-1]["stato_cliente"] == "ospite"
    assert "velaria_chat_ospite" in http.cookies


async def test_registro_chat_per_esito_e_lettura_protetta(anagrafe):
    modalita = {"Mancano le fonti": "nessuna_fonte", "Domanda fuori ambito": "fuori_ambito"}

    def upstream(richiesta):
        domanda = json.loads(richiesta.content)["messaggio"]
        if domanda == "Servizio non raggiungibile":
            return httpx.Response(503)
        if domanda == "Flusso chiuso":
            return httpx.Response(200, text="event: stato\ndata: {}\n\n")
        if domanda == "Sessione cambiata":
            return httpx.Response(
                200,
                text='event: errore\ndata: {"codice":"sessione_cambiata","testo":"Accedi"}\n\n',
            )
        dati = {
            "testo": "Risposta di prova",
            "modalita": modalita.get(domanda, "documenti"),
            "accesso": domanda == "Devo accedere",
        }
        if domanda == "Domanda demo":
            dati["preimpostata"] = True
        return httpx.Response(200, text="event: risposta\ndata: " + json.dumps(dati) + "\n\n")

    imp = replace(IMPOSTAZIONI, rag_segreto=TOKEN, chat_log_segreto=TOKEN_REGISTRO)
    rag = ClientAssistente(
        "http://rag", client=httpx.AsyncClient(transport=httpx.MockTransport(upstream))
    )
    app = crea_app(imp, client=rag, anagrafe=anagrafe)
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="https://portale"
        ) as http:
            percorso = "/interno/chat/senza-risposta"
            for domanda in (
                "Mancano le fonti",
                "Risposta ricevuta",
                "Domanda demo",
                "Domanda fuori ambito",
                "Devo accedere",
                "Sessione cambiata",
                "Servizio non raggiungibile",
                "Flusso chiuso",
            ):
                turno = await chat(http, domanda)
                assert '"preimpostata":' not in turno.text
            assert (await http.get(percorso)).status_code == 401
            assert (
                await http.get(percorso, headers={"Authorization": "Bearer " + TOKEN})
            ).status_code == 401
            headers = {"Authorization": "Bearer " + TOKEN_REGISTRO}
            response = await http.get(percorso, headers=headers, params={"limite": 2})
            assert response.headers["Cache-Control"] == "no-store"
            pagina = response.json()
            seconda = await http.get(
                percorso, headers=headers, params={"prima_di": pagina["prima_di"]}
            )
            righe = pagina["domande"] + seconda.json()["domande"]
            assert [(r["domanda"], r["motivo"]) for r in righe] == [
                ("Flusso chiuso", "risposta_assente"),
                ("Servizio non raggiungibile", "errore_servizio"),
                ("Domanda fuori ambito", "fuori_ambito"),
                ("Domanda demo", "risposta_preimpostata"),
                ("Mancano le fonti", "nessuna_fonte"),
            ]
            assert set(righe[0]) == {"id", "lingua", "domanda", "motivo", "registrata_il"}
            assert seconda.json()["prima_di"] is None
    finally:
        await rag.chiudi()


async def test_contesto_solo_proprietario_senza_dati_esclusi(setup):
    http, requests, turns, _ = setup
    await accedi(http)
    await chat(http)
    data = turns[-1]["contesto"]
    assert data["cliente_id"] == "cli-01"
    assert {p["numero"] for p in data["polizze"]} == set(POLIZZE["cli-01"])
    assert data["polizze"][0]["sinistri"][0]["stato"] == "in perizia"
    assert all(c == "cli-01" for c, _ in requests)
    assert not any(
        v in json.dumps(data)
        for v in [
            "IBAN_DA_ESCLUDERE",
            "SEGRETO_INTERNO",
            "CONTATTO_DA_ESCLUDERE",
            "TELEFONO_DA_ESCLUDERE",
            "998877",
        ]
    )
    assert SEGRETO not in json.dumps(turns) and TOKEN not in json.dumps(turns)


async def test_storico_separato_al_logout_e_al_cambio_cliente(setup):
    http, requests, turns, _ = setup
    await accedi(http)
    await chat(http, "Quando scade la mia polizza?")
    await chat(http, "E il premio annuo?")
    assert turns[-1]["storico"][0]["content"] == "Quando scade la mia polizza?"
    await http.post("/api/uscita")
    await accedi(http, 2)
    requests.clear()
    await chat(http, "Le mie polizze")
    assert turns[-1]["storico"] == [] and turns[-1]["contesto"]["cliente_id"] == "cli-02"
    assert all(c == "cli-02" for c, _ in requests)
    await http.post("/api/uscita")
    await chat(http, "Le mie polizze")
    assert turns[-1]["stato_cliente"] == "ospite" and turns[-1]["storico"] == []


async def test_identita_non_accettata_dal_corpo_o_dalla_query(setup):
    http, requests, turns, _ = setup
    await accedi(http)
    r = await http.post(
        "/api/chat", json={"messaggio": "Ciao", "cliente_id": "cli-02", "role": "operatore"}
    )
    assert r.status_code == 422 and not requests and not turns
    await http.post(
        "/api/chat?cliente_id=cli-02", json={"messaggio": "Le mie polizze", "sessione": "s1"}
    )
    assert turns[-1]["contesto"]["cliente_id"] == "cli-01"


async def test_gestionale_non_disponibile_non_usa_dati_vecchi(setup):
    http, _, turns, gestionale = setup
    await accedi(http)
    await chat(http)
    await gestionale._http.aclose()
    gestionale._http = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(503))
    )
    await chat(http, "E i sinistri?")
    assert turns[-1]["contesto"] is None and turns[-1]["stato_cliente"] == "indisponibile"
    # Lo storico serve a comprendere il seguito; non sostituisce i dati correnti.


async def test_due_ospiti_non_condividono_storico_indovinando_id(setup):
    http, _, turns, _ = setup
    await chat(http, "Prima domanda")
    http.cookies.clear()
    await chat(http, "Seconda domanda")
    assert turns[-1]["storico"] == []


async def test_logout_durante_generazione_blocca_risposta_personale():
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock

    from assistente.chat import ChatFrontOffice
    from assistente.rag.client import Evento

    sessions = SimpleNamespace(
        token=lambda r: "token-cliente",
        utente=AsyncMock(side_effect=[SimpleNamespace(cliente_gestionale="cli-01"), None]),
    )

    async def stream(*args):
        yield Evento("risposta", {"testo": "RISPOSTA_PERSONALE_DA_NON_MOSTRARE"})

    service = ChatFrontOffice(
        sessions,
        SimpleNamespace(contesto=AsyncMock(return_value={"polizze": []})),
        SimpleNamespace(frontoffice=stream),
        "test",
    )
    prepared = await service.prepara(Mock(cookies={}), "s1")
    events = [e async for e in service.eventi(prepared, "Le mie polizze", "it")]
    assert events[0].tipo == "errore" and "RISPOSTA_PERSONALE" not in str(events)
    assert prepared[0].messages == []


async def test_associazione_rimossa_non_riutilizza_il_vecchio_contesto(setup, anagrafe):
    from assistente.accesso.utenti import ModificaUtente

    http, requests, turns, _ = setup
    await accedi(http)
    await chat(http)
    user = next(u for u in await anagrafe.elenco() if u.utente == "mariorossi")
    data = ModificaUtente.model_validate(user.nel_json() | {"cliente_gestionale": None})
    await anagrafe.modifica(user.id, data, None)
    requests.clear()
    await chat(http, "E il premio?")
    assert requests == [] and turns[-1]["contesto"] is None
    assert turns[-1]["stato_cliente"] == "non_associato" and turns[-1]["storico"] == []


@pytest.mark.parametrize("existing", [True, False])
def test_configurazione_chat_idempotente_preserva_credenziali(tmp_path, capsys, existing):
    import runpy
    from pathlib import Path

    module = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts/collega_chat.py"))
    google = tmp_path / "segreti_velaria/google.txt"
    google.parent.mkdir()
    portal = tmp_path / "assistente/.env.gestionale.local"
    portal.parent.mkdir()
    token = "token-esistente-da-preservare-1234567890"
    google.write_text(
        "GEMINI_API_KEY=chiave-test\nGEMINI_MODELLO=modello-test\n"
        + ("RAG_INTERNAL_TOKEN=" + token + "\n" if existing else "")
    )
    portal.write_text(
        "ASSISTENTE_DATABASE=database-test\nASSISTENTE_GESTIONALE_SEGRETO=segreto-test\n"
    )
    main = module["main"]
    main.__globals__["__file__"] = str(tmp_path / "assistente/scripts/collega_chat.py")
    main()
    first = google.read_text(), portal.read_text()
    main()
    assert first == (google.read_text(), portal.read_text())
    assert (
        "GEMINI_API_KEY=chiave-test" in first[0]
        and "ASSISTENTE_GESTIONALE_SEGRETO=segreto-test" in first[1]
    )
    values = module["leggi"](google)
    pvalues = module["leggi"](portal)
    assert values["RAG_INTERNAL_TOKEN"] == pvalues["ASSISTENTE_RAG_TOKEN"]
    assert not existing or values["RAG_INTERNAL_TOKEN"] == token
    segreto_registro = pvalues["ASSISTENTE_CHAT_LOG_TOKEN"]
    assert len(segreto_registro) >= 32 and segreto_registro != values["RAG_INTERNAL_TOKEN"]
    output = capsys.readouterr().out
    assert values["RAG_INTERNAL_TOKEN"] not in output and segreto_registro not in output
    assert google.stat().st_mode & 0o777 == 0o600
