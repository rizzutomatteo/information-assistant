import os
import secrets
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from velaria_gestionale.api import create_app
from velaria_gestionale.config import Settings
from velaria_gestionale.database import Database
from velaria_gestionale.provision import provision
from velaria_gestionale.seed import seed


@pytest.fixture(scope="session")
def seed_path():
    return Path(
        os.environ.get(
            "GESTIONALE_TEST_SEED",
            str(Path(__file__).resolve().parents[2] / "evaluation/golden_set/clienti_fittizi.json"),
        )
    )


@pytest.fixture(scope="session")
def store(seed_path):
    admin = os.environ.get("GESTIONALE_TEST_ADMIN_DATABASE")
    if not admin:
        pytest.skip("Impostare GESTIONALE_TEST_ADMIN_DATABASE per i test PostgreSQL/API")
    suffix = uuid4().hex[:12]
    dbname = f"gestionale_test_{suffix}"
    owner_role, reader_role = f"gestionale_owner_{suffix}", f"gestionale_reader_{suffix}"
    writer_role = f"gestionale_anagrafica_{suffix}"
    parameters = conninfo_to_dict(admin)
    owner = make_conninfo(
        **{**parameters, "dbname": dbname, "user": owner_role, "password": secrets.token_hex(24)},
    )
    reader = make_conninfo(
        **{**parameters, "dbname": dbname, "user": reader_role, "password": secrets.token_hex(24)},
    )
    writer = make_conninfo(
        **{**parameters, "dbname": dbname, "user": writer_role, "password": secrets.token_hex(24)},
    )
    try:
        provision(admin, owner, reader, writer)
        # L'avvio ripetuto non ricrea il DB e non cambia password o dati esistenti.
        provision(admin, owner, reader, writer)
        settings = Settings(
            database=reader,
            jwt_secret=secrets.token_hex(32),
            demo_auth=True,
            anagrafica_database=writer,
        )
        yield {
            "owner": Database(owner),
            "reader": Database(reader),
            "writer": Database(writer),
            "settings": settings,
            "admin": admin,
        }
    finally:
        # Solo risorse usa e getta con suffisso generato in questa sessione di test.
        with psycopg.connect(admin, autocommit=True) as connection:
            connection.execute(
                sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(
                    sql.Identifier(dbname),
                )
            )
            for role in (writer_role, reader_role, owner_role):
                connection.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(role)))


@pytest.fixture
def populated(store, seed_path):
    seed(store["owner"], seed_path, store["settings"].issuer, replace=True)
    store["owner"].add_operator(store["settings"].issuer, "op-01", "Operatore demo")
    store["owner"].set_operator_active(store["settings"].issuer, "op-01", True)
    with store["owner"].connect() as connection:
        connection.execute("TRUNCATE gestionale.audit_operatori")
    return store


@pytest.fixture
def client(populated):
    with TestClient(create_app(populated["settings"])) as http:
        yield http
