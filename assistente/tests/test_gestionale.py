"""Identità, isolamento dei clienti, errori del gestionale e migrazione degli account."""

from dataclasses import replace

import httpx
import jwt
import psycopg
import pytest
from pydantic import ValidationError

from assistente.accesso.utenti import Anagrafe, Conflitto, ModificaUtente, Registrazione
from assistente.config import Impostazioni
from assistente.gestionale import ClientGestionale, GestionaleNonDisponibile
from assistente.rag.client import ClientAssistente
from assistente.server import crea_app

SEGRETO = "segreto-per-i-test-del-portale-1234567890"
PASSWORD = "password-demo-per-i-test"
META = {"data_riferimento": "2026-11-24", "versione_dati": "prova"}
POLIZZE = {
    "cli-01": ["VA-2025-001101"],
    "cli-02": ["VA-2026-002201", "VC-2026-002203", "VM-2026-002202"],
    "cli-03": [],
}
IMPOSTAZIONI = Impostazioni(
    voce_attiva=False, gestionale_url="http://gestionale", gestionale_segreto=SEGRETO
)


def dettaglio(numero):
    return {
        "numero": numero,
        "prodotto": "Velaria Auto",
        "edizione": "07/2025",
        "stato": "attiva",
        "scadenza": "2026-12-01",
        "premio_annuo_euro": "633.80",
        "oggetto": {"descrizione": "Auto di prova", "targa_mascherata": "AB***CD"},
        "garanzie": [{"nome": "RC Auto"}],
    }


@pytest.fixture
def richieste():
    return []


@pytest.fixture
async def gestionale(richieste):
    def rispondi(richiesta):
        token = richiesta.headers["Authorization"].removeprefix("Bearer ")
        identita = jwt.decode(
            token,
            SEGRETO,
            algorithms=["HS256"],
            issuer="gestionale-demo",
            audience="gestionale-api",
            options={"require": ["iss", "aud", "sub", "iat", "nbf", "exp"]},
        )
        assert identita["scope"] == "polizze:read" and identita["role"] == "cliente"
        assert 0 < identita["exp"] - identita["iat"] <= 120
        assert identita["nbf"] == identita["iat"]
        richieste.append((identita["sub"], richiesta.url.path))
        numeri = POLIZZE[identita["sub"]]
        if richiesta.url.path == "/v1/me/polizze":
            return httpx.Response(
                200, json={"meta": META, "polizze": [{"numero": n} for n in numeri]}
            )
        numero = richiesta.url.path.rsplit("/", 1)[-1]
        if numero not in numeri:
            return httpx.Response(404)
        return httpx.Response(200, json={"meta": META, "polizza": dettaglio(numero)})

    client = ClientGestionale(
        IMPOSTAZIONI, httpx.AsyncClient(transport=httpx.MockTransport(rispondi))
    )
    yield client
    await client.chiudi()


@pytest.fixture
async def server(anagrafe, gestionale):
    await anagrafe.prepara_demo_gestionale(PASSWORD)
    rag = ClientAssistente("http://127.0.0.1:9")
    app = crea_app(IMPOSTAZIONI, client=rag, anagrafe=anagrafe, gestionale=gestionale)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://portale"
    ) as http:
        yield http
    await rag.chiudi()


async def accedi(server, numero=1):
    utente = "MarioRossi" if numero == 1 else f"cliente{numero:02d}"
    risposta = await server.post(
        "/api/accesso/password", json={"utente": utente, "password": PASSWORD}
    )
    assert risposta.status_code == 200
    assert "cliente_gestionale" not in risposta.json()
    assert SEGRETO not in risposta.text


async def test_due_clienti_vedono_solo_le_proprie_polizze(server, richieste):
    assert (await server.get("/api/polizze")).status_code == 401
    assert "VA-2025-001101" not in (await server.get("/")).text
    assert richieste == []
    await accedi(server)
    pagina = (await server.get("/")).text
    assert pagina.count('<article class="scheda polizza ') == 1
    assert "VA-2025-001101" in pagina and "€ 633,80" in pagina
    assert "24/11/2026" in pagina and "07/2025" in pagina and "AB***CD" in pagina
    assert "data-nuova-polizza" not in pagina and "data-togli-polizza" not in pagina
    assert 'id="finestra-polizza"' not in pagina and "data-chiama" not in pagina
    prima = await server.get("/api/polizze?cliente=cli-02")
    assert prima.json()["polizze"][0]["numero"] == "VA-2025-001101"
    assert prima.json()["polizze"][0]["premio"] == "633.80"
    assert prima.headers["cache-control"] == "private, no-store"
    assert all(cliente == "cli-01" for cliente, _ in richieste)
    await server.post("/api/uscita")
    assert (await server.get("/api/polizze")).status_code == 401
    await accedi(server, 2)
    seconda = (await server.get("/api/polizze")).json()
    assert {p["numero"] for p in seconda["polizze"]} == set(POLIZZE["cli-02"])
    pagina = (await server.get("/")).text
    assert pagina.count('<article class="scheda polizza ') == 3
    assert "VA-2025-001101" not in pagina
    assert all(percorso.startswith("/v1/me/") for _, percorso in richieste)


async def test_non_si_possono_modificare_le_polizze_dal_portale(server):
    await accedi(server)
    dati = {
        "prodotto": "Velaria Auto",
        "numero": "finta",
        "oggetto": "Auto",
        "scadenza": "2026-12-01",
        "premio": "100",
        "garanzie": [],
    }
    assert (await server.post("/api/polizze", json=dati)).status_code == 403
    assert (await server.delete("/api/polizze/1")).status_code == 403


async def test_registrazione_non_puo_auto_associare_un_cliente(server, richieste):
    dati = {"utente": "nuovo", "password": PASSWORD, "nome": "Nuovo"}
    assert (
        await server.post("/api/registrazione", json={**dati, "cliente_gestionale": "cli-01"})
    ).status_code == 422
    assert (await server.post("/api/registrazione", json=dati)).status_code == 201
    risposta = await server.get("/api/polizze")
    assert risposta.status_code == 409
    assert "non è ancora associato" in (await server.get("/")).text
    assert richieste == []


async def test_nessuna_polizza_e_diverso_da_un_errore(server):
    await accedi(server, 3)
    assert (await server.get("/api/polizze")).json()["polizze"] == []
    assert "Non hai ancora polizze." in (await server.get("/")).text


@pytest.mark.parametrize("codice", [401, 403, 404, 500])
async def test_errore_gestionale_non_mostra_polizze_locali(server, gestionale, anagrafe, codice):
    await accedi(server)
    utenti = await anagrafe.elenco()
    cliente = next(u for u in utenti if u.utente == "mariorossi")
    mario = next(u for u in utenti if u.utente == "mario.rossi")
    await anagrafe.aggiungi_polizza(cliente.id, mario.polizze[0])
    await gestionale._http.aclose()
    gestionale._http = httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda r: httpx.Response(codice, text="errore upstream con dati riservati")
        )
    )
    assert (await server.get("/api/polizze")).status_code == 503
    pagina = (await server.get("/")).text
    assert "non sono disponibili al momento" in pagina
    assert '<article class="scheda polizza ' not in pagina
    assert "dati riservati" not in pagina and SEGRETO not in pagina


@pytest.mark.parametrize("caso", ["timeout", "json", "schema", "metadati", "numero"])
async def test_errori_di_rete_e_risposte_incoerenti(caso):
    def rispondi(richiesta):
        if caso == "timeout":
            raise httpx.ReadTimeout("scaduto")
        if caso == "json":
            return httpx.Response(200, text="non JSON")
        if caso == "schema":
            return httpx.Response(200, json={})
        if richiesta.url.path == "/v1/me/polizze":
            return httpx.Response(200, json={"meta": META, "polizze": [{"numero": "VA-1"}]})
        meta = {**META, "versione_dati": "altra"} if caso == "metadati" else META
        numero = "VA-1" if caso == "metadati" else "VA-2"
        return httpx.Response(200, json={"meta": meta, "polizza": dettaglio(numero)})

    client = ClientGestionale(
        IMPOSTAZIONI, httpx.AsyncClient(transport=httpx.MockTransport(rispondi))
    )
    try:
        with pytest.raises(GestionaleNonDisponibile):
            await client.polizze("cli-01")
    finally:
        await client.chiudi()


async def test_bootstrap_ripetibile_senza_sovrascrivere_account(anagrafe):
    assert await anagrafe.prepara_demo_gestionale(PASSWORD) == 6
    prima = await anagrafe.impronta("MarioRossi")
    assert await anagrafe.prepara_demo_gestionale("una-password-diversa") == 0
    assert await anagrafe.impronta("MarioRossi") == prima
    assert len({u.cliente_gestionale for u in await anagrafe.elenco()}) == 7


async def test_bootstrap_non_associa_un_nome_occupato(anagrafe):
    await anagrafe.registra(
        Registrazione(nome="Altro", utente="cliente03", password=PASSWORD), "hash-non-usato"
    )
    with pytest.raises(Conflitto):
        await anagrafe.prepara_demo_gestionale(PASSWORD)
    assert len(await anagrafe.elenco()) == 2  # rollback anche dei primi due demo


async def test_bootstrap_rinomina_il_vecchio_account_senza_cambiare_password(anagrafe):
    await anagrafe.prepara_demo_gestionale(PASSWORD)
    prima = await anagrafe.impronta("MarioRossi")
    utente = await anagrafe.utente(prima[0])
    vecchio = ModificaUtente.model_validate(
        utente.nel_json() | {"utente": "cliente01", "nome": "Cliente 01", "cognome": "Demo"}
    )
    await anagrafe.modifica(utente.id, vecchio, None)

    assert await anagrafe.prepara_demo_gestionale("una-password-diversa") == 0
    assert await anagrafe.impronta("cliente01") is None
    assert await anagrafe.impronta("MarioRossi") == prima
    nuovo = await anagrafe.utente(utente.id)
    assert (nuovo.nome, nuovo.cognome, nuovo.cliente_gestionale) == ("Mario", "Rossi", "cli-01")


async def test_associazione_gestita_da_admin_e_persistente(anagrafe, indirizzo_db):
    await anagrafe.prepara_demo_gestionale(PASSWORD)
    utente = next(u for u in await anagrafe.elenco() if u.utente == "mariorossi")
    dati = ModificaUtente.model_validate(utente.nel_json() | {"utente": "rinominato"})
    nuovo = await anagrafe.modifica(utente.id, dati, None)
    assert nuovo.cliente_gestionale == "cli-01" and nuovo.id == utente.id
    seconda = Anagrafe(indirizzo_db)
    await seconda.apri()
    try:
        assert (await seconda.utente(utente.id)).cliente_gestionale == "cli-01"
    finally:
        await seconda.chiudi()
    await anagrafe.elimina(utente.id)
    riusato = await anagrafe.registra(
        Registrazione(nome="Nuovo", utente="rinominato", password=PASSWORD), "hash-non-usato"
    )
    assert riusato.id != utente.id and riusato.cliente_gestionale is None


async def test_un_cliente_non_puo_essere_associato_a_due_account(anagrafe):
    await anagrafe.prepara_demo_gestionale(PASSWORD)
    utente = next(u for u in await anagrafe.elenco() if u.utente == "cliente02")
    dati = ModificaUtente.model_validate(utente.nel_json() | {"cliente_gestionale": "cli-01"})
    with pytest.raises(Conflitto):
        await anagrafe.modifica(utente.id, dati, None)
    assert (await anagrafe.utente(utente.id)).cliente_gestionale == "cli-02"


async def test_migrazione_conserva_i_vecchi_utenti(indirizzo_db):
    prima = Anagrafe(indirizzo_db)
    await prima.apri()
    mario = (await prima.elenco())[0]
    await prima.chiudi()
    with psycopg.connect(indirizzo_db) as c:
        c.execute("ALTER TABLE utenti DROP COLUMN cliente_gestionale")
    dopo = Anagrafe(indirizzo_db)
    await dopo.apri()
    try:
        assert await dopo.utente(mario.id) == mario
    finally:
        await dopo.chiudi()


def test_configurazione_incompleta_rifiutata_e_binding_non_pubblico():
    with pytest.raises(ValueError):
        ClientGestionale(replace(IMPOSTAZIONI, gestionale_segreto=""))
    dati = {"utente": "nuovo", "password": PASSWORD, "nome": "Nuovo"}
    with pytest.raises(ValidationError):
        Registrazione.model_validate({**dati, "cliente_gestionale": "cli-01"})
