import json
from dataclasses import replace

import jwt
import psycopg
import pytest
from fastapi.testclient import TestClient

from velaria_gestionale.api import create_app
from velaria_gestionale.auth import issue_demo_token, issue_operator_token
from velaria_gestionale.seed import load_dataset, seed


def headers(store, customer="cli-01"):
    return {"Authorization": f"Bearer {issue_demo_token(store['settings'], customer)}"}


def test_every_policy_endpoint_requires_identity(client):
    for path in ("", "/VA-2025-001101", "/VA-2025-001101/rate", "/VA-2025-001101/sinistri"):
        response = client.get(f"/v1/me/polizze{path}")
        assert response.status_code == 401
        assert response.headers["WWW-Authenticate"] == "Bearer"
        assert response.headers["Cache-Control"] == "no-store"


def test_auth_errors(client, populated):
    settings = populated["settings"]
    assert client.get("/v1/me/polizze", headers=headers(populated, "unknown")).status_code == 403
    token = issue_demo_token(settings, "cli-01")
    claims = jwt.decode(token, options={"verify_signature": False})
    for changes, status in (({"scope": "other:read"}, 403), ({"exp": 1}, 401)):
        value = jwt.encode({**claims, **changes}, settings.jwt_secret, algorithm="HS256")
        assert (
            client.get(
                "/v1/me/polizze",
                headers={"Authorization": f"Bearer {value}"},
            ).status_code
            == status
        )


def test_demo_disabled_cannot_read(populated):
    with TestClient(create_app(replace(populated["settings"], demo_auth=False))) as http:
        assert http.get("/v1/me/polizze", headers=headers(populated)).status_code == 401


def test_all_six_customers_only_see_their_contracts(client, populated, seed_path):
    dataset, _ = load_dataset(seed_path)
    for customer in dataset.clienti:
        response = client.get("/v1/me/polizze", headers=headers(populated, customer.id))
        assert response.status_code == 200
        assert {p["numero"] for p in response.json()["polizze"]} == {
            p.numero for p in customer.polizze
        }
        assert response.json()["meta"]["data_riferimento"] == "2026-11-24"


@pytest.mark.parametrize("suffix", ["", "/rate", "/sinistri"])
def test_foreign_and_nonexistent_policy_are_indistinguishable(client, populated, suffix):
    foreign = client.get(
        f"/v1/me/polizze/VA-2025-001101{suffix}", headers=headers(populated, "cli-02")
    )
    missing = client.get(f"/v1/me/polizze/NON-ESISTE{suffix}", headers=headers(populated, "cli-02"))
    assert foreign.status_code == missing.status_code == 404
    assert foreign.json() == missing.json() == {"detail": "Polizza non trovata"}


def test_contract_values_and_missing_source_mapping(client, populated):
    response = client.get("/v1/me/polizze/VA-2025-001101", headers=headers(populated))
    assert response.status_code == 200
    policy = response.json()["polizza"]
    assert policy["premio_annuo_euro"] == "633.80"
    assert policy["edizione"] == "07/2025"
    assert policy["riferimenti_documentali"] == {"stato": "da_associare", "source_ids": []}
    rates = client.get("/v1/me/polizze/VA-2025-001101/rate", headers=headers(populated)).json()
    assert len(rates["rate"]) == 2
    assert rates["rate"][0]["importo_euro"] == "316.90"


def test_null_editions_and_suspension_are_preserved(client, populated, seed_path):
    dataset, _ = load_dataset(seed_path)
    for customer in dataset.clienti:
        for policy in customer.polizze:
            result = client.get(
                f"/v1/me/polizze/{policy.numero}",
                headers=headers(populated, customer.id),
            ).json()["polizza"]
            assert result["edizione"] == policy.edizione
            assert result["stato"] == policy.stato
            if policy.sospesa_dal:
                assert result["dettagli"]["sospesa_dal"] == policy.sospesa_dal
                assert len(result["dettagli"]["tentativi_addebito_falliti"]) == 3


def test_claims_include_closed_unless_requested(client, populated, seed_path):
    dataset, _ = load_dataset(seed_path)
    total = 0
    for customer in dataset.clienti:
        for policy in customer.polizze:
            url = f"/v1/me/polizze/{policy.numero}/sinistri"
            records = client.get(url, headers=headers(populated, customer.id)).json()["sinistri"]
            assert {s["numero"] for s in records} == {s.numero for s in policy.sinistri}
            opened = client.get(
                url,
                params={"solo_aperti": "true"},
                headers=headers(populated, customer.id),
            ).json()["sinistri"]
            assert all(s["stato"] not in {"liquidato", "respinto", "chiuso"} for s in opened)
            total += len(records)
    assert total == 3


@pytest.mark.parametrize("operator", [False, True])
def test_private_values_and_internal_json_never_leave_api(client, populated, seed_path, operator):
    dataset, _ = load_dataset(seed_path)
    with populated["owner"].connect() as connection:
        connection.execute(
            "UPDATE gestionale.sinistri SET note_interne='SEGRETO',riserva_euro=998877"
        )
        connection.execute(
            'UPDATE gestionale.polizze SET dettagli=dettagli || \'{"note_interne":"SEGRETO"}\''
        )
        connection.execute(
            'UPDATE gestionale.garanzie SET parametri=parametri || \'{"interno":"SEGRETO"}\''
        )
    for customer in dataset.clienti:
        for policy in customer.polizze:
            prefix = f"/v1/clienti/{customer.id}" if operator else "/v1/me"
            auth = (
                {"Authorization": f"Bearer {issue_operator_token(populated['settings'], 'op-01')}"}
                if operator
                else headers(populated, customer.id)
            )
            parts = [
                client.get(
                    f"{prefix}/polizze/{policy.numero}{suffix}",
                    headers=auth,
                ).json()
                for suffix in ("", "/rate", "/sinistri")
            ]
            text = json.dumps(parts)
            for value in (
                policy.oggetto.targa,
                policy.oggetto.indirizzo,
                policy.pagamento.iban,
                policy.pagamento.numero_carta,
                "SEGRETO",
                "note_interne",
                "riserva_euro",
            ):
                if value:
                    assert value not in text


def test_api_database_role_cannot_write(populated):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with populated["reader"].connect() as connection:
            connection.execute("DELETE FROM gestionale.clienti")


def test_seed_idempotence_and_replacement_refusal(populated, seed_path, tmp_path):
    db = populated["owner"]
    before = db.status()
    assert seed(db, seed_path, populated["settings"].issuer)["status"] == "già_caricato"
    assert db.status() == before
    with pytest.raises(ValueError, match="Identità demo diverse"):
        seed(db, seed_path, "altro-issuer")
    modified = tmp_path / "modified.json"
    modified.write_text(seed_path.read_text() + "\n")
    with pytest.raises(ValueError, match="Dataset diverso"):
        seed(db, modified, populated["settings"].issuer)
    assert db.status() == before


def test_sql_injection_does_not_change_ownership(client, populated):
    response = client.get("/v1/me/polizze/' OR '1'='1", headers=headers(populated))
    assert response.status_code == 404
    assert len(client.get("/v1/me/polizze", headers=headers(populated)).json()["polizze"]) == 1


def test_health_and_openapi(client):
    assert client.get("/salute").json() == {"status": "ok", "data_riferimento": "2026-11-24"}
    paths = client.get("/openapi.json").json()["paths"]
    assert len([p for p in paths if p.startswith("/v1/")]) == 11
    assert set(paths["/v1/clienti/ricerca-email"]) == {"post"}
    assert set(paths["/v1/clienti"]) == {"get", "post"}
    assert set(paths["/v1/clienti/{cliente_id}"]) == {"get", "put"}
    claims_path = "/v1/clienti/{cliente_id}/polizze/{numero}/sinistri"
    assert set(paths[claims_path]) == {"get", "post"}
    assert all(
        set(spec) == {"get"}
        for path, spec in paths.items()
        if path
        not in ("/v1/clienti/ricerca-email", "/v1/clienti", "/v1/clienti/{cliente_id}", claims_path)
    )
