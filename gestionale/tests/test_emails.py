import json

import psycopg
import pytest
from pydantic import ValidationError

from velaria_gestionale.auth import issue_demo_token, issue_operator_token
from velaria_gestionale.emails import customer_email, normalize_email
from velaria_gestionale.models import Dataset
from velaria_gestionale.seed import seed


def operatore(store):
    return {"Authorization": f"Bearer {issue_operator_token(store['settings'], 'op-01')}"}


@pytest.mark.parametrize(
    "value", ["", "[EMAIL]", "a@b", "x y@example.test", "a@b.example\nx", "<a@b.example>"]
)
def test_invalid_email_rejected(value):
    with pytest.raises(ValueError):
        normalize_email(value)


def test_normalization_and_demo_addresses():
    assert normalize_email("  Mario.Rossi+prova@Example.Test  ") == "mario.rossi+prova@example.test"
    assert customer_email("[EMAIL]", "cli-01") == "cli-01@clienti.velaria.example"
    assert customer_email("[EMAIL]", "cli-02") != customer_email("[EMAIL]", "cli-01")


def test_dataset_rejects_repeated_real_email(seed_path):
    dati = json.loads(seed_path.read_text())
    dati["clienti"][0]["email"] = "  Cliente@Example.Test "
    dati["clienti"][1]["email"] = "cliente@example.test"
    with pytest.raises(ValidationError, match="Email duplicate"):
        Dataset.model_validate(dati)


def test_seed_stores_unique_emails_and_keeps_source_unchanged(populated, seed_path):
    prima = seed_path.read_bytes()
    with populated["owner"].read() as connection:
        emails = connection.execute("SELECT email FROM gestionale.clienti ORDER BY id").fetchall()
    assert [r["email"] for r in emails] == [
        f"cli-{n:02d}@clienti.velaria.example" for n in range(1, 7)
    ]
    assert seed_path.read_bytes() == prima


def test_database_enforces_unique_email_even_for_direct_sql(populated):
    with pytest.raises(psycopg.errors.UniqueViolation):
        with populated["owner"].connect() as connection:
            connection.execute(
                "UPDATE gestionale.clienti SET email=%s WHERE id='cli-02'",
                ("  CLI-01@CLIENTI.VELARIA.EXAMPLE  ",),
            )
    with pytest.raises(psycopg.errors.CheckViolation):
        with populated["owner"].connect() as connection:
            connection.execute("UPDATE gestionale.clienti SET email='[EMAIL]' WHERE id='cli-01'")


def test_lookup_requires_enabled_operator_and_does_not_log_email(client, populated):
    path = "/v1/clienti/ricerca-email"
    body = {"email": "CLI-01@CLIENTI.VELARIA.EXAMPLE"}
    assert client.post(path, json=body).status_code == 401
    cliente = issue_demo_token(populated["settings"], "cli-01")
    assert (
        client.post(path, json=body, headers={"Authorization": f"Bearer {cliente}"}).status_code
        == 403
    )
    response = client.post(path, json=body, headers=operatore(populated))
    assert response.status_code == 200 and response.json()["cliente"]["id"] == "cli-01"
    assert response.headers["cache-control"] == "no-store"
    audit = populated["owner"].operator_audit(populated["settings"].issuer)
    assert audit[0]["operazione"] == "cerca_cliente_email" and audit[0]["cliente_id"] == "cli-01"
    assert "@" not in json.dumps(audit, default=str)
    populated["owner"].set_operator_active(populated["settings"].issuer, "op-01", False)
    assert client.post(path, json=body, headers=operatore(populated)).status_code == 403


def test_email_matching_is_exact_and_unknown_is_null(client, populated):
    auth = operatore(populated)
    for email in (
        "sconosciuto@example.test",
        "cli-01+alias@clienti.velaria.example",
        "x'@example.test",
    ):
        r = client.post("/v1/clienti/ricerca-email", json={"email": email}, headers=auth)
        assert r.status_code == 200 and r.json()["cliente"] is None
    for email in ("[EMAIL]", "' OR '1'='1", ""):
        assert (
            client.post(
                "/v1/clienti/ricerca-email", json={"email": email}, headers=auth
            ).status_code
            == 422
        )


def test_owner_can_change_email_without_changing_policies_or_seed(populated, client, seed_path):
    db = populated["owner"]
    prima = db.status()
    assert (
        db.set_customer_email("cli-01", " Mittente@Example.Test ")["email"]
        == "mittente@example.test"
    )
    assert db.customer_by_email("MITTENTE@example.test").cliente.id == "cli-01"
    assert db.customer_by_email("cli-01@clienti.velaria.example").cliente is None
    assert db.customers("mittente@example.test").clienti[0].id == "cli-01"
    with pytest.raises(ValueError, match="già associata"):
        db.set_customer_email("cli-02", "mittente@example.test")
    with pytest.raises(ValueError, match="non presente"):
        db.set_customer_email("non-esiste", "altro@example.test")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        populated["reader"].set_customer_email("cli-01", "altro@example.test")
    assert seed(db, seed_path, populated["settings"].issuer)["status"] == "già_caricato"
    assert db.customer_by_email("mittente@example.test").cliente.id == "cli-01"
    assert db.status() == prima
