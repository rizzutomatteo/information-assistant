from datetime import date, timedelta
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict

from velaria_gestionale.auth import issue_demo_token, issue_operator_token

URL = "/v1/clienti/cli-01/polizze/VA-2025-001101/sinistri"


def dati():
    return dict(
        id_richiesta=str(uuid4()),
        data_evento="2026-11-20",
        garanzia="RC auto",
        descrizione="Tamponamento di prova",
        referente="Operatore demo",
        telefono_referente="+39 000",
    )


def auth(store, *, claims=True, customers=False, subject="op-01"):
    return {
        "Authorization": "Bearer "
        + issue_operator_token(
            store["settings"], subject, manage_claims=claims, manage_customers=customers
        )
    }


def test_apertura_visibile_solo_al_cliente_corretto_e_ritentabile(client, populated):
    body = dati()
    before = populated["reader"].status()
    r = client.post(URL, json=body, headers=auth(populated))
    assert r.status_code == 201
    result = r.json()["sinistro"]
    assert result["stato"] == "aperto" and result["numero"].startswith("SIN-")
    assert client.post(URL, json=body, headers=auth(populated)).json()["sinistro"] == result
    assert (
        populated["reader"].status()["conteggi"]["sinistri"] == before["conteggi"]["sinistri"] + 1
    )
    customer_auth = {"Authorization": "Bearer " + issue_demo_token(populated["settings"], "cli-01")}
    assert (
        result
        in client.get("/v1/me/polizze/VA-2025-001101/sinistri", headers=customer_auth).json()[
            "sinistri"
        ]
    )
    other_auth = {"Authorization": "Bearer " + issue_demo_token(populated["settings"], "cli-02")}
    assert (
        client.get("/v1/me/polizze/VA-2025-001101/sinistri", headers=other_auth).status_code == 404
    )
    assert (
        client.post(
            URL, json={**body, "descrizione": "Altri dati"}, headers=auth(populated)
        ).status_code
        == 409
    )
    log = populated["owner"].operator_audit(populated["settings"].issuer)
    assert any(
        e["operazione"] == "crea_sinistro" and e["sinistro_numero"] == result["numero"] for e in log
    )
    assert "note_interne" not in result and "riserva_euro" not in result


def test_permessi_e_associazione_non_si_possono_aggirare(client, populated):
    assert client.post(URL, json=dati()).status_code == 401
    for token in (
        auth(populated, claims=False),
        auth(populated, claims=False, customers=True),
        auth(populated, subject="inesistente"),
        {"Authorization": "Bearer " + issue_demo_token(populated["settings"], "cli-01")},
    ):
        assert client.post(URL, json=dati(), headers=token).status_code == 403
    assert (
        client.post(
            URL.replace("cli-01", "cli-02"), json=dati(), headers=auth(populated)
        ).status_code
        == 404
    )
    populated["owner"].set_operator_active(populated["settings"].issuer, "op-01", False)
    assert client.post(URL, json=dati(), headers=auth(populated)).status_code == 403
    assert populated["reader"].status()["conteggi"]["sinistri"] == 3


@pytest.mark.parametrize(
    "change",
    [
        {"data_evento": (date.today() + timedelta(days=2)).isoformat()},
        {"stato": "liquidato"},
        {"importo_liquidato_euro": "50"},
        {"descrizione": " "},
        {"garanzia": ""},
        {"id_richiesta": "non-uuid"},
    ],
)
def test_dati_non_validi(client, populated, change):
    assert client.post(URL, json={**dati(), **change}, headers=auth(populated)).status_code == 422


def test_audit_atomico_e_ruoli_limitati(client, populated):
    role = conninfo_to_dict(populated["writer"].dsn)["user"]
    with populated["owner"].connect() as c:
        c.execute(
            sql.SQL("REVOKE INSERT ON gestionale.audit_operatori FROM {}").format(
                sql.Identifier(role)
            )
        )
    try:
        assert client.post(URL, json=dati(), headers=auth(populated)).status_code == 503
        assert populated["reader"].status()["conteggi"]["sinistri"] == 3
    finally:
        with populated["owner"].connect() as c:
            c.execute(
                sql.SQL("GRANT INSERT ON gestionale.audit_operatori TO {}").format(
                    sql.Identifier(role)
                )
            )
    for query in (
        "DELETE FROM gestionale.sinistri",
        "UPDATE gestionale.sinistri SET stato='liquidato'",
    ):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with populated["writer"].connect() as c:
                c.execute(query)
