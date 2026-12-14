import hashlib
from decimal import Decimal
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from velaria_gestionale.database import SCHEMA, Database
from velaria_gestionale.provision import provision
from velaria_gestionale.seed import seed


def test_upgrade_from_original_schema_preserves_contracts_and_identities(store, seed_path):
    # Questo è il checksum effettivamente installato nella prima versione del servizio.
    legacy_sql = SCHEMA.read_text(encoding="utf-8")
    legacy_checksum = hashlib.sha256(legacy_sql.encode()).hexdigest()
    assert legacy_checksum == "2fc9acd13e55de928d6928898ba3210f97ba3b717a6fbf187dbf62a29d76619b"
    name = f"gestionale_legacy_{uuid4().hex[:12]}"
    owner_parameters = conninfo_to_dict(store["owner"].dsn)
    reader_parameters = conninfo_to_dict(store["reader"].dsn)
    owner_dsn = make_conninfo(**{**owner_parameters, "dbname": name})
    reader_dsn = make_conninfo(**{**reader_parameters, "dbname": name})
    db = Database(owner_dsn)
    with psycopg.connect(store["admin"], autocommit=True) as admin:
        admin.execute(
            sql.SQL("CREATE DATABASE {} OWNER {}").format(
                sql.Identifier(name),
                sql.Identifier(owner_parameters["user"]),
            )
        )
    try:
        with db.connect() as connection:
            connection.execute(legacy_sql)
            connection.execute(
                "INSERT INTO gestionale.versione_schema VALUES(1,%s)", (legacy_checksum,)
            )
        seed(db, seed_path, store["settings"].issuer)
        # I duplicati reali non vanno corretti scegliendo arbitrariamente un proprietario.
        with db.connect() as connection:
            connection.execute(
                "UPDATE gestionale.clienti SET email=CASE id WHEN 'cli-01' "
                "THEN 'DUPLICATA@example.test' ELSE 'duplicata@example.test' END "
                "WHERE id IN ('cli-01','cli-02')"
            )
        with pytest.raises(psycopg.errors.UniqueViolation):
            db.migrate()
        with db.read() as connection:
            assert [
                r["versione"]
                for r in connection.execute(
                    "SELECT versione FROM gestionale.versione_schema"
                ).fetchall()
            ] == [1]
            assert (
                connection.execute(
                    "SELECT email FROM gestionale.clienti WHERE id='cli-01'"
                ).fetchone()["email"]
                == "DUPLICATA@example.test"
            )
        # Simula i vecchi contatti condivisi del golden set, prima dell'unicità.
        with db.connect() as connection:
            connection.execute("UPDATE gestionale.clienti SET email='[EMAIL]'")
        before = db.status()
        assert db.migrate()["versione"] == 4
        assert db.migrate()["versione"] == 4
        provision(store["admin"], owner_dsn, reader_dsn)
        reader = Database(reader_dsn)
        assert reader.status() == before
        assert reader.customer_for_identity(store["settings"].issuer, "cli-01") == "cli-01"
        assert reader.policy("cli-01", "VA-2025-001101").polizza.premio_annuo_euro == Decimal(
            "633.80"
        )
        assert reader.operators(store["settings"].issuer) == []
        with db.read() as connection:
            emails = connection.execute("SELECT email FROM gestionale.clienti").fetchall()
        assert len({r["email"] for r in emails}) == 6
    finally:
        with psycopg.connect(store["admin"], autocommit=True) as admin:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))
