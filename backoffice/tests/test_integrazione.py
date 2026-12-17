import base64
import datetime as dt
import json
from email import message_from_bytes
from types import SimpleNamespace
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import httpx
import jwt
import pytest
from fastapi.testclient import TestClient

import demo_appuntamenti as demo
import prova_google
import servizio as modulo
from server import COOKIE, crea_app
from servizio import Configurazione, ErroreServizio, Servizio

SEGRETO = "chiave-firmata-soltanto-per-i-test-1234567890"
TOKEN_REGISTRO = "token-registro-soltanto-per-i-test-12345"
META = {"data_riferimento": "2026-11-24", "versione_dati": "prova"}
MAIL = {
    "mittente": "cliente@example.test",
    "oggetto": "Premio della mia polizza",
    "testo": "Qual è il premio della polizza VA-001?",
    "id": "m1",
    "thread": "t1",
    "message_id": "<m1@example.test>",
}


def analisi(categoria="richiesta_assicurativa"):
    return demo.Analisi(
        categoria=categoria,
        tipo="incontro",
        riferimento="VA-001",
        preferenze=[],
        prima_possibile=True,
        sintesi="Richiesta sulla polizza",
    )


@pytest.fixture
def servizio(tmp_path, monkeypatch):
    richieste = []

    def rispondi(richiesta):
        if richiesta.url.path == "/interno/chat/senza-risposta":
            assert richiesta.url.host == "portale"
            assert richiesta.headers["Authorization"] == "Bearer " + TOKEN_REGISTRO
            assert richiesta.url.params["prima_di"] == "21"
            return httpx.Response(
                200,
                json={
                    "domande": [{"id": 18, "domanda": "Esempio", "motivo": "nessuna_fonte"}],
                    "prima_di": None,
                },
            )
        if richiesta.url.path == "/retrieval":
            corpo = json.loads(richiesta.content)
            assert corpo["product"] == "Velaria Auto" and corpo["edition"] == "07/2025"
            return httpx.Response(
                200,
                json={
                    "hits": [
                        {
                            "id": "fonte-1",
                            "text": "Condizioni",
                            "context": "Contesto",
                            "citation": "fonte",
                        }
                    ]
                },
            )
        claims = jwt.decode(
            richiesta.headers["Authorization"].removeprefix("Bearer "),
            SEGRETO,
            algorithms=["HS256"],
            audience="gestionale-api",
            issuer="gestionale-demo",
        )
        assert claims["role"] == "operatore" and claims["scope"] == "polizze:read:any"
        assert claims["sub"] == "op-01" and claims["exp"] - claims["iat"] == 120
        richieste.append(richiesta.url.path)
        if richiesta.url.path == "/v1/clienti/ricerca-email":
            email = json.loads(richiesta.content)["email"]
            cliente = (
                {
                    "id": "cli-01",
                    "nome": "Cliente",
                    "cognome": "Uno",
                    "email": "cliente@example.test",
                    "numero_polizze": 1,
                }
                if email == "cliente@example.test"
                else None
            )
            return httpx.Response(200, json={"meta": META, "cliente": cliente})
        if richiesta.url.path == "/v1/clienti":
            return httpx.Response(
                200,
                json={
                    "meta": META,
                    "clienti": [
                        {
                            "id": "cli-01",
                            "nome": "Cliente",
                            "cognome": "Uno",
                            "numero_polizze": 1,
                            "email": "cliente@example.test",
                        }
                    ],
                },
            )
        if richiesta.url.path.endswith("/polizze"):
            return httpx.Response(
                200, json={"meta": META, "cliente_id": "cli-01", "polizze": [{"numero": "VA-001"}]}
            )
        if richiesta.url.path.endswith("/rate"):
            return httpx.Response(
                200,
                json={
                    "meta": META,
                    "cliente_id": "cli-01",
                    "rate": [
                        {"scadenza": "2026-12-01", "importo_euro": "316.90", "stato": "da pagare"}
                    ],
                },
            )
        if richiesta.url.path.endswith("/sinistri"):
            return httpx.Response(
                200,
                json={
                    "meta": META,
                    "cliente_id": "cli-01",
                    "sinistri": [
                        {
                            "numero": "SIN-1",
                            "stato": "aperto",
                            "referente": "Da non inoltrare",
                            "telefono_referente": "0000000",
                            "note_interne": "Da non inoltrare",
                        }
                    ],
                },
            )
        return httpx.Response(
            200,
            json={
                "meta": META,
                "cliente_id": "cli-01",
                "polizza": {
                    "numero": "VA-001",
                    "prodotto": "Velaria Auto",
                    "edizione": "07/2025",
                    "stato": "attiva",
                    "decorrenza": "2025-12-01",
                    "scadenza": "2026-12-01",
                    "premio_annuo_euro": "633.80",
                    "frazionamento": "semestrale",
                    "garanzie": [],
                    "pagamento": {"iban_ultime4": "1234"},
                    "note_interne": "non inoltrare",
                },
            },
        )

    config = Configurazione(
        gestionale_url="http://gestionale",
        segreto=SEGRETO,
        password="password-operatore",
        dati=tmp_path / "dati",
        rag_url="http://rag",
        portale_url="http://portale",
        chat_log_segreto=TOKEN_REGISTRO,
    )
    servizio = Servizio(config, httpx.Client(transport=httpx.MockTransport(rispondi)))
    servizio.richieste = richieste
    monkeypatch.setattr(modulo, "valori_google", lambda: {"GEMINI_API_KEY": "chiave-di-test"})
    monkeypatch.setattr(modulo.genai, "Client", lambda **kw: SimpleNamespace(close=lambda: None))
    monkeypatch.setattr(demo, "analizza", lambda *a: analisi())
    monkeypatch.setattr(
        demo, "scrivi_risposta", lambda *a, **kw: ["Il premio annuale è di 633,80 euro."]
    )
    yield servizio
    servizio.http.close()


@pytest.fixture
def client(servizio):
    with TestClient(crea_app(servizio), base_url="https://backoffice") as client:
        yield client


def accedi(client):
    r = client.post("/api/accesso", json={"utente": "operatore", "password": "password-operatore"})
    assert r.status_code == 204
    assert "HttpOnly" in r.headers["set-cookie"] and "Secure" in r.headers["set-cookie"]


def test_registro_chat_accessibile_solo_all_operatore(client):
    url = "/api/chat/senza-risposta?prima_di=21"
    assert client.get(url).status_code == 401
    assert client.get("/domande").status_code == 200
    accedi(client)
    risposta = client.get(url)
    assert risposta.status_code == 200 and risposta.headers["Cache-Control"] == "no-store"
    assert risposta.json()["domande"][0]["domanda"] == "Esempio"
    assert client.post("/api/uscita").status_code == 204
    assert client.get(url).status_code == 401


def test_login_isolamento_logout_e_abilitazione(client, servizio):
    assert client.get("/").status_code == 200
    assert client.get("/api/clienti").status_code == 401
    client.cookies.set("accesso", "cookie-del-portale-cliente")
    assert client.get("/api/clienti").status_code == 401
    assert servizio.richieste == []
    accedi(client)
    r = client.get("/api/clienti")
    assert r.status_code == 200 and r.json()["clienti"][0]["id"] == "cli-01"
    assert r.headers["cache-control"] == "no-store"
    assert SEGRETO not in r.text and "Bearer" not in r.text
    prima = len(servizio.richieste)
    client.get("/api/stato")
    assert len(servizio.richieste) > prima  # abilitazione riletta, non solo al login
    cookie = client.cookies.get(COOKIE)
    client.post("/api/uscita")
    client.cookies.set(COOKIE, cookie)
    assert client.get("/api/clienti").status_code == 401


def test_cliente_non_puo_diventare_operatore_e_limite_tentativi(client):
    dati = {"utente": "cliente01", "password": "password-operatore"}
    assert client.post("/api/accesso", json={**dati, "role": "operatore"}).status_code == 422
    for _ in range(5):
        assert client.post("/api/accesso", json=dati).status_code == 401
    assert (
        client.post(
            "/api/accesso", json={"utente": "operatore", "password": "password-operatore"}
        ).status_code
        == 429
    )


def test_revoca_operatore_impedisce_le_consultazioni(client, servizio):
    accedi(client)
    vecchio = servizio.http
    servizio.http = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(403)))
    try:
        assert client.get("/api/clienti").status_code == 403
        assert client.post("/api/anteprime", json={**MAIL, "cliente": "cli-01"}).status_code == 403
    finally:
        servizio.http.close()
        servizio.http = vecchio


def test_contesto_senza_dati_di_pagamento_o_note_interne(client):
    accedi(client)
    r = client.get("/api/clienti/cli-01/polizze")
    assert r.status_code == 200 and r.json()["polizze"][0]["premio_annuo_euro"] == "633.80"
    assert "pagamento" not in r.text and "note_interne" not in r.text and "1234" not in r.text
    assert client.get("/api/clienti/altro/polizze").status_code == 422


def test_anteprima_non_scrive_su_google_e_usa_contesto(client, servizio, monkeypatch):
    google = Mock(
        side_effect=AssertionError("Google non deve essere chiamato per una semplice anteprima")
    )
    monkeypatch.setattr(servizio, "google", google)
    compone = Mock(return_value=["Il premio è di 633,80 euro."])
    monkeypatch.setattr(demo, "scrivi_risposta", compone)
    accedi(client)
    r = client.post("/api/anteprime", json={**MAIL, "cliente": "cli-01"})
    assert r.status_code == 201 and r.json()["fase"] == "pronta"
    contesto = compone.call_args.kwargs["contesto"]
    assert contesto["cliente"] == "cli-01" and contesto["meta"] == META
    assert contesto["fonti_documentali"][0]["id"] == "fonte-1"
    assert contesto["polizze"][0]["rate"][0]["importo_euro"] == "316.90"
    assert contesto["polizze"][0]["sinistri"][0] == {"numero": "SIN-1", "stato": "aperto"}
    assert google.call_count == 0
    file = servizio.config.dati / "anteprime" / (r.json()["id"] + ".json")
    assert file.exists() and file.stat().st_mode & 0o777 == 0o600


def test_google_e_llm_fittizi_vengono_rifiutati(client, servizio, monkeypatch, tmp_path):
    monkeypatch.setattr(
        modulo, "valori_google", lambda: {"GEMINI_API_KEY": "FITTIZIA_DA_SOSTITUIRE"}
    )
    token = tmp_path / "token.json"
    token.write_text(json.dumps({"refresh_token": "FITTIZIO_DA_SOSTITUIRE"}))
    monkeypatch.setattr(modulo, "FILE_TOKEN", token)
    accedi(client)
    assert not client.get("/api/stato").json()["gemini_configurato"]
    assert not client.get("/api/stato").json()["google_collegato"]
    assert client.post("/api/anteprime", json=MAIL).status_code == 409


def test_approvazione_esplicita_senza_doppioni_anche_dopo_riavvio(client, servizio, monkeypatch):
    accedi(client)
    a = client.post("/api/anteprime", json={**MAIL, "cliente": "cli-01"}).json()
    monkeypatch.setattr(servizio, "google", lambda: (object(), object()))
    salva = Mock(return_value="bozza-1")
    evento = Mock(side_effect=AssertionError("Nessun appuntamento richiesto"))
    monkeypatch.setattr(demo, "crea_bozza", salva)
    monkeypatch.setattr(demo, "crea_evento", evento)
    url = f"/api/anteprime/{a['id']}/applica"
    assert (
        client.post(url, json={"testo": "Bozza controllata dall'operatore"}).json()["fase"]
        == "completata"
    )
    assert salva.call_args.args[2] == "Bozza controllata dall'operatore"
    assert client.post(url, json={"testo": "Non deve creare un'altra bozza"}).status_code == 200
    nuovo = Servizio(servizio.config, servizio.http)
    assert nuovo.applica(a["id"], "altra bozza")["fase"] == "completata"
    assert salva.call_count == 1 and evento.call_count == 0


def test_timeout_blocca_ripetizione_automatica(servizio, monkeypatch):
    a = servizio.anteprima(MAIL, "cli-01")
    monkeypatch.setattr(servizio, "google", lambda: (object(), object()))
    salva = Mock(side_effect=TimeoutError())
    monkeypatch.setattr(demo, "crea_bozza", salva)
    with pytest.raises(ErroreServizio, match="controllare Bozze"):
        servizio.applica(a["id"], "bozza")
    with pytest.raises(ErroreServizio, match="Verificare Gmail"):
        Servizio(servizio.config, servizio.http).applica(a["id"], "bozza")
    assert salva.call_count == 1


def test_appuntamento_riverifica_disponibilita_e_approvazione(servizio, monkeypatch):
    monkeypatch.setattr(demo, "analizza", lambda *a: analisi("appuntamento"))
    monkeypatch.setattr(servizio, "google", lambda: (object(), object()))
    domani = dt.datetime.now(dt.UTC) + dt.timedelta(days=1)
    monkeypatch.setattr(demo, "scegli_orari", lambda *a: (domani, [], False))
    a = servizio.anteprima(MAIL, "cli-01")
    evento, bozza = Mock(return_value={"id": "evento-1"}), Mock(return_value="bozza-1")
    monkeypatch.setattr(demo, "crea_evento", evento)
    monkeypatch.setattr(demo, "crea_bozza", bozza)
    assert evento.call_count == bozza.call_count == 0
    monkeypatch.setattr(
        demo, "periodi_occupati", lambda *a: [(domani, domani + dt.timedelta(hours=1))]
    )
    with pytest.raises(ErroreServizio, match="non è più libero"):
        servizio.applica(a["id"], "controllata")
    assert evento.call_count == bozza.call_count == 0
    monkeypatch.setattr(demo, "periodi_occupati", lambda *a: [])
    assert servizio.applica(a["id"], "controllata")["fase"] == "completata"
    assert evento.call_count == bozza.call_count == 1


def test_anteprima_scaduta_o_non_valida_non_scrive(servizio, monkeypatch):
    a = servizio.anteprima(MAIL, None)
    a["creata_il"] = (dt.datetime.now(dt.UTC) - dt.timedelta(hours=1)).isoformat()
    servizio._salva(a["id"], a)
    with pytest.raises(ErroreServizio, match="scaduta"):
        servizio.applica(a["id"], "testo")
    with pytest.raises(ErroreServizio) as e:
        servizio.applica("../../google.txt", "testo")
    assert e.value.status == 404


def test_orari_usano_il_fuso_italiano_anche_se_docker_e_utc():
    adesso = dt.datetime(2026, 12, 14, 6, tzinfo=dt.UTC)
    candidati = list(demo.orari_candidati(adesso))
    assert candidati[0].hour == 9 and candidati[0].utcoffset() == dt.timedelta(hours=1)
    assert all(c.weekday() < 5 and c.tzinfo == ZoneInfo("Europe/Rome") for c in candidati)


def test_bozza_senza_thread_non_usa_un_id_vuoto():
    gmail = Mock()
    gmail.users.return_value.drafts.return_value.create.return_value.execute.return_value = {
        "id": "draft"
    }
    assert demo.crea_bozza(gmail, {**MAIL, "thread": ""}, "Testo approvato") == "draft"
    body = gmail.users.return_value.drafts.return_value.create.call_args.kwargs["body"]["message"]
    assert "threadId" not in body
    messaggio = message_from_bytes(base64.urlsafe_b64decode(body["raw"]))
    assert messaggio["To"] == MAIL["mittente"] and messaggio["In-Reply-To"] == MAIL["message_id"]


def test_token_finto_non_tenta_login_interattivo_o_rinnovo(tmp_path, monkeypatch):
    file = tmp_path / "token.json"
    file.write_text(json.dumps({"refresh_token": "FITTIZIO_DA_SOSTITUIRE"}))
    monkeypatch.setattr(prova_google, "FILE_TOKEN", file)
    with pytest.raises(RuntimeError, match="OAuth"):
        prova_google.credenziali(interattivo=False)


def test_cli_modalita_prova_non_crea_etichette_o_stato(tmp_path, monkeypatch):
    monkeypatch.setattr(
        modulo, "Servizio", lambda: SimpleNamespace(verifica_operatore=lambda: None)
    )
    monkeypatch.setattr(demo, "FILE_GESTITE", tmp_path / "gestite.json")
    monkeypatch.setattr(demo, "leggi_valore", lambda *a, **kw: "test")
    monkeypatch.setattr(demo, "credenziali", lambda: object())
    gmail = Mock()
    gmail.users.return_value.getProfile.return_value.execute.return_value = {
        "emailAddress": "agenzia@example.test"
    }
    gmail.users.return_value.labels.return_value.list.return_value.execute.return_value = {
        "labels": []
    }
    monkeypatch.setattr(demo, "build", lambda *a, **kw: gmail)
    monkeypatch.setattr(demo, "mail_nuove", lambda *a: [])
    monkeypatch.setattr("sys.argv", ["demo_appuntamenti.py", "--prova"])
    demo.main()
    assert gmail.users.return_value.labels.return_value.create.call_count == 0
    assert not demo.FILE_GESTITE.exists()


@pytest.mark.parametrize("campo", ["cliente_id", "numero", "meta"])
def test_dati_incoerenti_non_arrivano_al_modello(servizio, monkeypatch, campo):
    originale = servizio.gestionale

    def alterata(percorso, **parametri):
        dati = originale(percorso, **parametri)
        if percorso.endswith("VA-001"):
            if campo == "numero":
                dati["polizza"]["numero"] = "ALTRA-POLIZZA"
            elif campo == "meta":
                dati["meta"] = {**META, "versione_dati": "altra"}
            else:
                dati["cliente_id"] = "cli-02"
        return dati

    monkeypatch.setattr(servizio, "gestionale", alterata)
    llm = Mock()
    monkeypatch.setattr(demo, "scrivi_risposta", llm)
    with pytest.raises(ErroreServizio, match="non coerenti"):
        servizio.anteprima(MAIL, "cli-01")
    assert llm.call_count == 0


def test_errore_esterno_non_espone_credenziali(servizio, monkeypatch):
    with TestClient(
        crea_app(servizio), base_url="https://backoffice", raise_server_exceptions=False
    ) as client:
        accedi(client)
        monkeypatch.setattr(servizio, "clienti", Mock(side_effect=RuntimeError(SEGRETO)))
        r = client.get("/api/clienti")
        assert r.status_code == 502 and SEGRETO not in r.text


def test_mittente_cercato_nel_gestionale_e_riconosciuto_senza_scelta_manual(client, servizio):
    assert client.post("/api/mittente", json={"email": MAIL["mittente"]}).status_code == 401
    accedi(client)
    r = client.post("/api/mittente", json={"email": "  CLIENTE@EXAMPLE.TEST "})
    assert r.status_code == 200 and r.json()["cliente"]["id"] == "cli-01"
    assert r.json()["stato"] == "cliente_registrato"
    a = client.post("/api/anteprime", json=MAIL)
    assert a.status_code == 201 and a.json()["cliente"] == "cli-01"


def test_mittente_sconosciuto_non_riceve_dati_personali(client, servizio, monkeypatch):
    accedi(client)
    compone = Mock(return_value=["Grazie, un consulente prenderà in carico la richiesta."])
    monkeypatch.setattr(demo, "scrivi_risposta", compone)
    a = client.post("/api/anteprime", json={**MAIL, "mittente": "nuovo@example.test"})
    assert a.status_code == 201 and a.json()["cliente"] is None
    assert a.json()["associazione"]["stato"] == "nuovo_contatto"
    assert compone.call_args.args[1] == "richiesta_nuovo"
    assert compone.call_args.kwargs["contesto"]["polizze"] == []
    assert not any("/polizze" in p for p in servizio.richieste)


@pytest.mark.parametrize(
    "mittente,cliente",
    [
        ("cliente@example.test", "cli-02"),
        ("nuovo@example.test", "cli-01"),
    ],
)
def test_non_si_puo_forzare_un_cliente_per_un_altro_mittente(
    client, monkeypatch, mittente, cliente
):
    accedi(client)
    llm = Mock(side_effect=AssertionError("Il modello non deve ricevere dati del cliente errato"))
    monkeypatch.setattr(demo, "analizza", llm)
    r = client.post("/api/anteprime", json={**MAIL, "mittente": mittente, "cliente": cliente})
    assert r.status_code == 409 and llm.call_count == 0


def test_modifica_anagrafica_invalida_l_anteprima_prima_delle_scritture(servizio, monkeypatch):
    a = servizio.anteprima(MAIL)
    monkeypatch.setattr(
        servizio, "mittente_cliente", lambda email: {"cliente": None, "stato": "nuovo_contatto"}
    )
    google = Mock(side_effect=AssertionError("Nessuna scrittura dopo cambio associazione"))
    monkeypatch.setattr(servizio, "google", google)
    with pytest.raises(ErroreServizio, match="associazione del mittente è cambiata"):
        servizio.applica(a["id"], "bozza controllata")
    assert google.call_count == 0


def test_risposta_lookup_incoerente_viene_rifiutata(servizio, monkeypatch):
    originale = servizio.gestionale

    def alterata(percorso, **kw):
        r = originale(percorso, **kw)
        if percorso.endswith("ricerca-email"):
            r["cliente"]["email"] = "altra@example.test"
        return r

    monkeypatch.setattr(servizio, "gestionale", alterata)
    with pytest.raises(ErroreServizio, match="associazione non coerente"):
        servizio.anteprima(MAIL)


def test_gestionale_pagina_e_crud_riservati_con_scope_solo_sulle_scritture(client, servizio):
    assert client.get("/gestionale").status_code == 200
    dati = {"nome": "Maria", "cognome": "Rossi", "email": "maria@example.test", "telefono": ""}
    base = "/api/gestionale/clienti"
    assert client.get(base).status_code == 401
    assert client.get(base + "/cli-01").status_code == 401
    assert client.post(base, json=dati).status_code == 401
    assert client.put(base + "/cli-01", json={**dati, "revisione": 1}).status_code == 401
    originale = servizio.http
    operazioni = []

    def upstream(r):
        if r.url.path == "/v1/clienti" and r.method == "GET":
            return originale.send(r)
        token = jwt.decode(
            r.headers["Authorization"].removeprefix("Bearer "),
            SEGRETO,
            algorithms=["HS256"],
            audience="gestionale-api",
        )
        assert token["role"] == "operatore" and token["sub"] == "op-01"
        assert ("clienti:write" in token["scope"].split()) == (r.method in ("POST", "PUT"))
        operazioni.append((r.method, r.url.path))
        corpo = json.loads(r.content) if r.content else dati
        return httpx.Response(
            201 if r.method == "POST" else 200,
            json={"meta": META, "cliente": {**corpo, "id": "cli-nuovo", "revisione": 2}},
        )

    servizio.http = httpx.Client(transport=httpx.MockTransport(upstream))
    try:
        accedi(client)
        assert client.get(base + "?limite=20&offset=0").status_code == 200
        r = client.post(base, json=dati)
        assert r.status_code == 201 and r.json()["cliente"]["id"] == "cli-nuovo"
        assert SEGRETO not in r.text and r.headers["cache-control"] == "no-store"
        assert client.get(base + "/cli-nuovo").status_code == 200
        assert client.put(base + "/cli-nuovo", json={**dati, "revisione": 1}).status_code == 200
        assert operazioni == [
            ("POST", "/v1/clienti"),
            ("GET", "/v1/clienti/cli-nuovo"),
            ("PUT", "/v1/clienti/cli-nuovo"),
        ]
        assert client.put(base + "/cli-nuovo", json=dati).status_code == 422
        assert client.post(base, json={**dati, "id": "cli-01"}).status_code == 422
        assert client.get(base + "?offset=-1").status_code == 422
        assert client.get(base + "/altro").status_code == 422
    finally:
        servizio.http.close()
        servizio.http = originale


@pytest.mark.parametrize(
    "status,detail",
    [
        (409, "Email già associata a un altro cliente"),
        (409, "Cliente modificato da un altro operatore: ricaricare la scheda."),
        (422, [{"input": "dato personale"}]),
    ],
)
def test_conflitti_gestionale_restano_correggibili_senza_esporre_dati(
    client, servizio, status, detail
):
    accedi(client)
    originale = servizio.http
    servizio.http = httpx.Client(
        transport=httpx.MockTransport(
            lambda r: (
                originale.send(r)
                if r.method == "GET"
                else httpx.Response(status, json={"detail": detail})
            )
        )
    )
    try:
        r = client.post(
            "/api/gestionale/clienti",
            json={"nome": "Maria", "cognome": "Rossi", "email": "maria@example.test"},
        )
        assert r.status_code == status and "dato personale" not in r.text
        if status == 409:
            assert r.json()["detail"] == detail
    finally:
        servizio.http.close()
        servizio.http = originale


def test_revoca_blocca_anche_la_scrittura_anagrafica(client, servizio):
    accedi(client)
    originale = servizio.http
    servizio.http = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(403)))
    try:
        assert (
            client.post(
                "/api/gestionale/clienti",
                json={"nome": "Maria", "cognome": "Rossi", "email": "maria@example.test"},
            ).status_code
            == 403
        )
    finally:
        servizio.http.close()
        servizio.http = originale


def test_sinistri_gestionale_scope_solo_sulla_creazione(client, servizio):
    from uuid import uuid4

    base = "/api/gestionale/clienti/cli-01/polizze/VA-001/sinistri"
    body = dict(
        id_richiesta=str(uuid4()),
        data_evento="2026-11-20",
        garanzia="RC auto",
        descrizione="Evento di prova",
        referente="Operatore",
        telefono_referente="000",
    )
    assert client.get(base).status_code == 401
    assert client.post(base, json=body).status_code == 401
    originale = servizio.http
    calls = []

    def upstream(r):
        if r.url.path == "/v1/clienti":
            return originale.send(r)
        claims = jwt.decode(
            r.headers["Authorization"].removeprefix("Bearer "),
            SEGRETO,
            algorithms=["HS256"],
            audience="gestionale-api",
        )
        assert ("sinistri:write" in claims["scope"].split()) == (r.method == "POST")
        assert "clienti:write" not in claims["scope"].split()
        assert r.url.path == "/v1/clienti/cli-01/polizze/VA-001/sinistri"
        calls.append(r.method)
        return httpx.Response(
            201 if r.method == "POST" else 200,
            json={"sinistro": {"numero": "SIN-1"}} if r.method == "POST" else {"sinistri": []},
        )

    servizio.http = httpx.Client(transport=httpx.MockTransport(upstream))
    try:
        accedi(client)
        assert client.get(base).json()["sinistri"] == []
        assert client.post(base, json=body).status_code == 201
        assert calls == ["GET", "POST"]
        assert client.post(base, json={**body, "stato": "liquidato"}).status_code == 422
        assert client.get(base.replace("cli-01", "altro")).status_code == 422
    finally:
        servizio.http.close()
        servizio.http = originale
