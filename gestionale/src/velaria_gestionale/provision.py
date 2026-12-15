"""Crea esclusivamente database e ruoli dedicati, senza modificare quelli del RAG."""

import re

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict

from .database import Database


def provision(admin_dsn, owner_dsn, reader_dsn, writer_dsn=None):
    owner = conninfo_to_dict(owner_dsn)
    reader = conninfo_to_dict(reader_dsn)
    writer = conninfo_to_dict(writer_dsn) if writer_dsn else None
    roles = [owner, reader] + ([writer] if writer else [])
    name = owner.get("dbname", "")
    if name != reader.get("dbname") or not re.fullmatch(r"gestionale_[a-z0-9_]+", name):
        raise ValueError("Usare lo stesso database dedicato gestionale_* per entrambi i ruoli")
    if any(owner.get(k) != reader.get(k) for k in ("host", "port")):
        raise ValueError("Owner e API devono usare la stessa istanza PostgreSQL")
    if owner.get("user") == reader.get("user"):
        raise ValueError("Il ruolo API deve essere distinto dal proprietario")
    if writer and (
        writer.get("dbname") != name
        or any(writer.get(k) != owner.get(k) for k in ("host", "port"))
        or writer.get("user") in (owner.get("user"), reader.get("user"))
    ):
        raise ValueError(
            "Anagrafica: usare un terzo ruolo distinto sullo stesso database e istanza"
        )
    for role in roles:
        if not re.fullmatch(r"gestionale_[a-z0-9_]+", role.get("user", "")):
            raise ValueError("Sono ammessi solo ruoli dedicati gestionale_*")
        if not role.get("password"):
            raise ValueError("Password dedicate obbligatorie")
    with psycopg.connect(admin_dsn, autocommit=True, connect_timeout=5) as connection:
        if connection.info.dbname == name:
            raise ValueError("La connessione amministrativa deve usare un altro database")
        connection.execute("SELECT pg_advisory_lock(726493012)")
        try:
            for role in roles:
                previous = connection.execute(
                    "SELECT rolsuper,rolcreatedb,rolcreaterole,rolbypassrls FROM pg_roles "
                    "WHERE rolname=%s",
                    (role["user"],),
                ).fetchone()
                if previous and any(previous):
                    raise ValueError("Ruolo esistente privilegiato: operazione interrotta")
                if connection.execute(
                    "SELECT 1 FROM pg_auth_members m JOIN pg_roles r ON r.oid=m.member "
                    "WHERE r.rolname=%s LIMIT 1",
                    (role["user"],),
                ).fetchone():
                    raise ValueError("Ruolo esistente con appartenenze: operazione interrotta")
                if not previous:
                    connection.execute(
                        sql.SQL(
                            "CREATE ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE "
                            "NOBYPASSRLS PASSWORD {}"
                        ).format(sql.Identifier(role["user"]), sql.Literal(role["password"]))
                    )
            previous = connection.execute(
                "SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname=%s",
                (name,),
            ).fetchone()
            if previous and previous[0] != owner["user"]:
                raise ValueError("Database esistente con proprietario diverso: interrotto")
            if not previous:
                connection.execute(
                    sql.SQL("CREATE DATABASE {} OWNER {}").format(
                        sql.Identifier(name),
                        sql.Identifier(owner["user"]),
                    )
                )
        finally:
            connection.execute("SELECT pg_advisory_unlock(726493012)")
    # Verifica le credenziali esistenti: non ruota password di ruoli già presenti.
    result = Database(owner_dsn).migrate()
    with psycopg.connect(owner_dsn, connect_timeout=5) as connection:
        connection.execute(
            sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(
                sql.Identifier(name),
            )
        )
        connection.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
        connection.execute(
            sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
                sql.Identifier(name),
                sql.Identifier(reader["user"]),
            )
        )
        connection.execute(
            sql.SQL("GRANT USAGE ON SCHEMA gestionale TO {}").format(
                sql.Identifier(reader["user"]),
            )
        )
        connection.execute(
            sql.SQL("REVOKE ALL ON ALL TABLES IN SCHEMA gestionale FROM {}").format(
                sql.Identifier(reader["user"]),
            )
        )
        connection.execute(
            sql.SQL("GRANT SELECT ON ALL TABLES IN SCHEMA gestionale TO {}").format(
                sql.Identifier(reader["user"]),
            )
        )
        # Unica scrittura del ruolo API: aggiungere eventi al registro delle consultazioni.
        connection.execute(
            sql.SQL("GRANT INSERT ON gestionale.audit_operatori TO {}").format(
                sql.Identifier(reader["user"]),
            )
        )
        connection.execute(
            sql.SQL(
                "ALTER DEFAULT PRIVILEGES IN SCHEMA gestionale GRANT SELECT ON TABLES TO {}"
            ).format(sql.Identifier(reader["user"]))
        )
        if writer:
            identifier = sql.Identifier(writer["user"])
            connection.execute(
                sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
                    sql.Identifier(name),
                    identifier,
                )
            )
            connection.execute(sql.SQL("GRANT USAGE ON SCHEMA gestionale TO {}").format(identifier))
            connection.execute(
                sql.SQL("REVOKE ALL ON ALL TABLES IN SCHEMA gestionale FROM {}").format(identifier)
            )
            connection.execute(
                sql.SQL(
                    "GRANT SELECT ON gestionale.clienti,gestionale.dataset,"
                    "gestionale.operatori,gestionale.polizze,gestionale.sinistri TO {}"
                ).format(identifier)
            )
            connection.execute(
                sql.SQL(
                    "GRANT INSERT ON gestionale.clienti,gestionale.audit_operatori,"
                    "gestionale.sinistri TO {}"
                ).format(identifier)
            )
            connection.execute(
                sql.SQL(
                    "GRANT UPDATE(nome,cognome,email,telefono,revisione) "
                    "ON gestionale.clienti TO {}"
                ).format(identifier)
            )
    for dsn in [reader_dsn] + ([writer_dsn] if writer_dsn else []):
        with psycopg.connect(dsn, connect_timeout=5):
            pass
    return {"database": name, "owner": owner["user"], "lettore": reader["user"], "schema": result}
