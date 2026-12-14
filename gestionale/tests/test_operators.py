import json

import jwt
import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict

from velaria_gestionale.auth import issue_demo_token, issue_operator_token
from velaria_gestionale.seed import load_dataset, seed

POLICY = "VA-2025-001101"
PATHS = [
    "/v1/clienti",
    "/v1/clienti/cli-01/polizze",
    f"/v1/clienti/cli-01/polizze/{POLICY}",
    f"/v1/clienti/cli-01/polizze/{POLICY}/rate",
    f"/v1/clienti/cli-01/polizze/{POLICY}/sinistri",
]


def operator_headers(store, subject="op-01"):
    return {"Authorization": f"Bearer {issue_operator_token(store['settings'], subject)}"}


def test_operator_paths_reject_guests_and_customers(client, populated):
    customer = {"Authorization": f"Bearer {issue_demo_token(populated['settings'], 'cli-01')}"}
    for path in PATHS:
        assert client.get(path).status_code == 401
        assert client.get(path, headers=customer).status_code == 403
    assert populated["owner"].operator_audit(populated["settings"].issuer) == []


def test_jwt_role_alone_does_not_grant_operator_access(client, populated):
    # Anche un token correttamente firmato richiede l'abilitazione lato database.
    for subject in ("cli-01", "op-unknown"):
        assert (
            client.get("/v1/clienti", headers=operator_headers(populated, subject)).status_code
            == 403
        )
    response = client.get(
        "/v1/clienti",
        headers={
            "Authorization": f"Bearer {issue_demo_token(populated['settings'], 'cli-01')}",
            "X-Role": "operatore",
            "X-Cliente": "cli-02",
        },
    )
    assert response.status_code == 403


def test_expired_forged_and_unscoped_operator_tokens(client, populated):
    settings = populated["settings"]
    claims = jwt.decode(
        issue_operator_token(settings, "op-01"), options={"verify_signature": False}
    )
    for changes, key, status in (
        ({"exp": 1}, settings.jwt_secret, 401),
        ({}, "wrong-secret" * 4, 401),
        ({"scope": "polizze:read"}, settings.jwt_secret, 403),
    ):
        token = jwt.encode({**claims, **changes}, key, algorithm="HS256")
        assert (
            client.get("/v1/clienti", headers={"Authorization": f"Bearer {token}"}).status_code
            == status
        )


def test_operator_can_list_and_search_every_customer(client, populated):
    auth = operator_headers(populated)
    response = client.get("/v1/clienti", headers=auth)
    assert response.status_code == 200
    data = response.json()
    assert data["totale"] == 6
    assert [c["id"] for c in data["clienti"]] == [f"cli-{n:02d}" for n in range(1, 7)]
    assert data["clienti"][1]["numero_polizze"] == 3
    assert data["meta"]["data_riferimento"] == "2026-11-24"
    for query in ("CLI-01", POLICY):
        results = client.get("/v1/clienti", params={"q": query}, headers=auth).json()
        assert [c["id"] for c in results["clienti"]] == ["cli-01"]
    page = client.get("/v1/clienti", params={"limite": 2, "offset": 2}, headers=auth).json()
    assert [c["id"] for c in page["clienti"]] == ["cli-03", "cli-04"]
    assert page["totale"] == 6
    for query in ("%", "_", "' OR '1'='1"):
        assert client.get("/v1/clienti", params={"q": query}, headers=auth).json()["clienti"] == []


@pytest.mark.parametrize(
    "params", [{"limite": 0}, {"limite": 101}, {"offset": -1}, {"q": "x" * 255}]
)
def test_search_bounds(client, populated, params):
    assert (
        client.get("/v1/clienti", params=params, headers=operator_headers(populated)).status_code
        == 422
    )


def test_operator_reads_all_policies_rates_and_claims(client, populated, seed_path):
    dataset, _ = load_dataset(seed_path)
    auth = operator_headers(populated)
    policies_count = claims_count = rates_count = 0
    for customer in dataset.clienti:
        base = f"/v1/clienti/{customer.id}/polizze"
        listing = client.get(base, headers=auth).json()
        assert listing["cliente_id"] == customer.id
        assert {p["numero"] for p in listing["polizze"]} == {p.numero for p in customer.polizze}
        for policy in customer.polizze:
            response = client.get(f"{base}/{policy.numero}", headers=auth)
            assert response.status_code == 200
            data = response.json()
            assert data["cliente_id"] == customer.id
            assert data["polizza"]["edizione"] == policy.edizione
            assert data["polizza"]["stato"] == policy.stato
            rates = client.get(f"{base}/{policy.numero}/rate", headers=auth).json()
            assert rates["cliente_id"] == customer.id
            assert len(rates["rate"]) == len(policy.rate)
            claims = client.get(f"{base}/{policy.numero}/sinistri", headers=auth).json()
            assert claims["cliente_id"] == customer.id
            assert {s["numero"] for s in claims["sinistri"]} == {s.numero for s in policy.sinistri}
            opened = client.get(
                f"{base}/{policy.numero}/sinistri",
                params={"solo_aperti": True},
                headers=auth,
            ).json()["sinistri"]
            assert all(s["stato"] not in {"liquidato", "respinto", "chiuso"} for s in opened)
            policies_count += 1
            rates_count += len(rates["rate"])
            claims_count += len(claims["sinistri"])
    assert (policies_count, rates_count, claims_count) == (9, 26, 3)


@pytest.mark.parametrize("suffix", ["", "/rate", "/sinistri"])
def test_operator_still_requires_policy_belonging_to_selected_customer(client, populated, suffix):
    auth = operator_headers(populated)
    foreign = client.get(f"/v1/clienti/cli-02/polizze/{POLICY}{suffix}", headers=auth)
    missing = client.get(f"/v1/clienti/cli-02/polizze/NON-ESISTE{suffix}", headers=auth)
    assert foreign.status_code == missing.status_code == 404
    assert foreign.json() == missing.json() == {"detail": "Polizza non trovata"}


def test_nonexistent_customer_vs_customer_without_policies(client, populated):
    auth = operator_headers(populated)
    assert client.get("/v1/clienti/non-esiste/polizze", headers=auth).status_code == 404
    with populated["owner"].connect() as connection:
        connection.execute(
            "INSERT INTO gestionale.clienti (id,nome,cognome,email,telefono) "
            "VALUES('cli-empty','Nome','Cognome',"
            "'vuoto@clienti.velaria.example','')"
        )
    assert client.get("/v1/clienti/cli-empty/polizze", headers=auth).json()["polizze"] == []


def test_revocation_is_immediate_and_recreation_does_not_reenable(client, populated):
    settings = populated["settings"]
    auth = operator_headers(populated)
    assert client.get("/v1/clienti", headers=auth).status_code == 200
    populated["owner"].set_operator_active(settings.issuer, "op-01", False)
    existing = populated["owner"].add_operator(settings.issuer, "op-01", "Un altro nome")
    assert existing["attivo"] is False
    assert existing["nome"] == "Operatore demo"
    for path in PATHS:
        assert client.get(path, headers=auth).status_code == 403
    populated["owner"].set_operator_active(settings.issuer, "op-01", True)
    assert client.get("/v1/clienti", headers=auth).status_code == 200
    assert client.get("/v1/me/polizze", headers=auth).status_code == 403


def test_audit_tracks_verified_actor_target_and_outcome_without_tokens(client, populated):
    auth = operator_headers(populated)
    auth["X-Operatore"] = "op-falso"
    client.get("/v1/clienti", params={"q": "ricerca-privata"}, headers=auth)
    client.get(f"/v1/clienti/cli-01/polizze/{POLICY}/rate", headers=auth)
    client.get(f"/v1/clienti/cli-02/polizze/{POLICY}", headers=auth)
    rows = populated["owner"].operator_audit(populated["settings"].issuer)
    assert len(rows) == 3
    assert {row["subject"] for row in rows} == {"op-01"}
    assert {row["operazione"] for row in rows} == {"cerca_clienti", "rate", "dettaglio_polizza"}
    denied = next(row for row in rows if row["esito_http"] == 404)
    assert (denied["cliente_id"], denied["polizza_numero"]) == ("cli-02", POLICY)
    serialized = json.dumps(rows, default=str)
    assert "ricerca-privata" not in serialized
    assert auth["Authorization"] not in serialized


def test_business_tables_and_audit_history_cannot_be_modified_by_api(populated):
    for statement in (
        "DELETE FROM gestionale.audit_operatori",
        "UPDATE gestionale.audit_operatori SET esito_http=200",
        "INSERT INTO gestionale.operatori(issuer,subject,nome) VALUES('x','op-falso','Falso')",
    ):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with populated["reader"].connect() as connection:
                connection.execute(statement)


def test_audit_failure_prevents_returning_customer_data(client, populated):
    reader = conninfo_to_dict(populated["reader"].dsn)["user"]
    with populated["owner"].connect() as connection:
        connection.execute(
            sql.SQL("REVOKE INSERT ON gestionale.audit_operatori FROM {}").format(
                sql.Identifier(reader),
            )
        )
    try:
        response = client.get(
            f"/v1/clienti/cli-01/polizze/{POLICY}", headers=operator_headers(populated)
        )
        assert response.status_code == 503
        assert response.json() == {"detail": "Gestionale non disponibile"}
    finally:
        with populated["owner"].connect() as connection:
            connection.execute(
                sql.SQL("GRANT INSERT ON gestionale.audit_operatori TO {}").format(
                    sql.Identifier(reader),
                )
            )


def test_seed_replacement_preserves_operators_and_audit(client, populated, seed_path):
    client.get("/v1/clienti", headers=operator_headers(populated))
    before = populated["owner"].operator_audit(populated["settings"].issuer)
    seed(populated["owner"], seed_path, populated["settings"].issuer, replace=True)
    assert populated["owner"].operator_for_identity(populated["settings"].issuer, "op-01")
    assert populated["owner"].operator_audit(populated["settings"].issuer) == before
