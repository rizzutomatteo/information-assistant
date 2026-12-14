import json
from dataclasses import replace

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict

from velaria_gestionale.api import create_app
from velaria_gestionale.auth import issue_demo_token, issue_operator_token
from velaria_gestionale.database import OperatorDisabled
from velaria_gestionale.models import CustomerInput
from velaria_gestionale.seed import seed

DATI = {
    "nome": " Maria ",
    "cognome": "Rossi",
    "email": " MARIA@EXAMPLE.TEST ",
    "telefono": "+39 000",
}


def headers(store, *, scrittura=True, subject="op-01"):
    token = issue_operator_token(store["settings"], subject, manage_customers=scrittura)
    return {"Authorization": f"Bearer {token}"}


def test_scrittura_richiede_operatore_abilitato_e_scope(client, populated):
    assert client.post("/v1/clienti", json=DATI).status_code == 401
    cliente = issue_demo_token(populated["settings"], "cli-01")
    for auth in (
        {"Authorization": f"Bearer {cliente}"},
        headers(populated, scrittura=False),
        headers(populated, subject="op-ignoto"),
    ):
        assert client.post("/v1/clienti", json=DATI, headers=auth).status_code == 403
        assert (
            client.put(
                "/v1/clienti/cli-01", json={**DATI, "revisione": 1}, headers=auth
            ).status_code
            == 403
        )
    populated["owner"].set_operator_active(populated["settings"].issuer, "op-01", False)
    assert client.post("/v1/clienti", json=DATI, headers=headers(populated)).status_code == 403
    assert populated["reader"].status()["conteggi"]["clienti"] == 6


def test_creazione_persistente_con_email_normalizzata_senza_account_o_polizze(
    client, populated, seed_path
):
    prima = populated["reader"].status()
    r = client.post("/v1/clienti", json=DATI, headers=headers(populated))
    assert r.status_code == 201 and r.headers["cache-control"] == "no-store"
    c = r.json()["cliente"]
    assert c["id"].startswith("cli-") and c["revisione"] == 1
    assert c["nome"] == "Maria" and c["email"] == "maria@example.test"
    assert r.json()["meta"]["data_riferimento"] == "2026-11-24"
    assert client.get(f"/v1/clienti/{c['id']}", headers=headers(populated)).json()["cliente"] == c
    assert populated["reader"].customer_by_email(DATI["email"]).cliente.id == c["id"]
    assert populated["reader"].policies(c["id"]).polizze == []
    assert populated["reader"].customer_for_identity(populated["settings"].issuer, c["id"]) is None
    dopo = populated["reader"].status()
    assert dopo["meta"] == prima["meta"]
    assert dopo["conteggi"] == {**prima["conteggi"], "clienti": 7}
    assert (
        seed(populated["owner"], seed_path, populated["settings"].issuer)["status"]
        == "già_caricato"
    )
    assert populated["reader"].customer_record(c["id"]).cliente.nome == "Maria"
    audit = populated["owner"].operator_audit(populated["settings"].issuer)
    crea = next(a for a in audit if a["operazione"] == "crea_cliente")
    assert crea["esito_http"] == 201 and crea["cliente_id"] == c["id"]
    assert "maria@" not in json.dumps(audit, default=str)


def test_aggiornamento_preserva_polizze_identita_e_blocca_scheda_obsoleta(client, populated):
    auth = headers(populated)
    prima = populated["reader"].status()
    vecchio = client.get("/v1/clienti/cli-01", headers=auth).json()["cliente"]
    payload = {**DATI, "revisione": vecchio["revisione"]}
    r = client.put("/v1/clienti/cli-01", json=payload, headers=auth)
    assert r.status_code == 200 and r.json()["cliente"]["revisione"] == vecchio["revisione"] + 1
    assert (
        client.put(
            "/v1/clienti/cli-01", json={**payload, "nome": "Obsoleto"}, headers=auth
        ).status_code
        == 409
    )
    assert populated["reader"].customer_record("cli-01").cliente.nome == "Maria"
    assert populated["reader"].customer_by_email(vecchio["email"]).cliente is None
    assert populated["reader"].customer_by_email("maria@example.test").cliente.id == "cli-01"
    assert populated["reader"].status() == prima
    assert (
        populated["reader"].customer_for_identity(populated["settings"].issuer, "cli-01")
        == "cli-01"
    )


def test_email_duplicata_e_cliente_inesistente_non_modificano_dati(client, populated):
    auth = headers(populated)
    prima = populated["reader"].customer_record("cli-02").cliente.model_dump()
    duplicate = {**DATI, "email": " CLI-01@CLIENTI.VELARIA.EXAMPLE "}
    assert client.post("/v1/clienti", json=duplicate, headers=auth).status_code == 409
    assert (
        client.put(
            "/v1/clienti/cli-02", json={**duplicate, "revisione": 1}, headers=auth
        ).status_code
        == 409
    )
    assert populated["reader"].customer_record("cli-02").cliente.model_dump() == prima
    assert (
        client.put(
            "/v1/clienti/cli-inesistente", json={**DATI, "revisione": 1}, headers=auth
        ).status_code
        == 404
    )
    assert populated["reader"].status()["conteggi"]["clienti"] == 6


@pytest.mark.parametrize(
    "modifica",
    [
        {"nome": " "},
        {"cognome": ""},
        {"email": "[EMAIL]"},
        {"telefono": "x" * 41},
        {"role": "operatore"},
        {"id": "cli-01"},
    ],
)
def test_validazione_prima_della_scrittura(client, populated, modifica):
    assert (
        client.post(
            "/v1/clienti", json={**DATI, **modifica}, headers=headers(populated)
        ).status_code
        == 422
    )
    assert populated["reader"].status()["conteggi"]["clienti"] == 6


def test_letture_anagrafiche_riservate_e_scrittura_disabilitabile(populated):
    settings = replace(populated["settings"], anagrafica_database="")
    with TestClient(create_app(settings)) as client:
        assert client.get("/v1/clienti/cli-01").status_code == 401
        cliente = issue_demo_token(settings, "cli-01")
        assert (
            client.get(
                "/v1/clienti/cli-01", headers={"Authorization": f"Bearer {cliente}"}
            ).status_code
            == 403
        )
        assert (
            client.get(
                "/v1/clienti/cli-01", headers=headers(populated, scrittura=False)
            ).status_code
            == 200
        )
        assert client.post("/v1/clienti", json=DATI, headers=headers(populated)).status_code == 503


def test_ruolo_anagrafica_non_puo_scrivere_account_polizze_o_privilegi(populated):
    writer = populated["writer"]
    for query in (
        "DELETE FROM gestionale.clienti",
        "UPDATE gestionale.clienti SET id='altro'",
        "UPDATE gestionale.polizze SET stato='scaduta'",
        "DELETE FROM gestionale.audit_operatori",
        "INSERT INTO gestionale.identita VALUES('x','x','cli-01')",
        "UPDATE gestionale.operatori SET attivo=true",
        "CREATE TABLE gestionale.intrusa(id int)",
    ):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with writer.connect() as connection:
                connection.execute(query)
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        populated["reader"].save_customer(CustomerInput(**DATI), {"issuer": "x", "subject": "x"})


def test_audit_e_scrittura_atomici_anche_con_revoca(populated, client):
    writer = populated["writer"]
    role = conninfo_to_dict(writer.dsn)["user"]
    with populated["owner"].connect() as connection:
        connection.execute(
            sql.SQL("REVOKE INSERT ON gestionale.audit_operatori FROM {}").format(
                sql.Identifier(role)
            )
        )
    try:
        assert client.post("/v1/clienti", json=DATI, headers=headers(populated)).status_code == 503
        assert populated["reader"].customer_by_email("maria@example.test").cliente is None
    finally:
        with populated["owner"].connect() as connection:
            connection.execute(
                sql.SQL("GRANT INSERT ON gestionale.audit_operatori TO {}").format(
                    sql.Identifier(role)
                )
            )
    actor = {"issuer": populated["settings"].issuer, "subject": "op-01"}
    populated["owner"].set_operator_active(actor["issuer"], actor["subject"], False)
    with pytest.raises(OperatorDisabled):
        writer.save_customer(CustomerInput(**DATI), actor)
    assert populated["reader"].customer_by_email("maria@example.test").cliente is None
