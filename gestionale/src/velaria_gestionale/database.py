"""Accesso al solo schema gestionale; le letture contrattuali filtrano sempre il cliente."""

import hashlib
import re
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo

import psycopg
from psycopg.rows import dict_row

from .emails import normalize_email
from .models import (
    ClaimsResponse,
    CreatedClaimResponse,
    CustomerRecordResponse,
    CustomersResponse,
    DetailResponse,
    EmailMatchResponse,
    InstalmentsResponse,
    PoliciesResponse,
)
from .projections import coverage_public, extras_public, payment_public, summary

SCHEMA = Path(__file__).with_name("schema.sql")
MIGRATIONS = (
    (1, SCHEMA),
    (2, SCHEMA.parent / "migrations/002_operatori.sql"),
    (3, SCHEMA.parent / "migrations/003_email_clienti.sql"),
    (4, SCHEMA.parent / "migrations/004_anagrafica.sql"),
    (5, SCHEMA.parent / "migrations/005_sinistri.sql"),
)
CLAIM_COLUMNS = (
    "s.numero,s.data_evento,s.aperto_il,s.garanzia,s.stato,s.descrizione,s.referente,"
    "s.telefono_referente,s.motivo,s.importo_liquidato_euro,s.liquidato_il"
)


class NotFound(Exception):
    pass


class NotReady(Exception):
    pass


class CustomerNotFound(NotFound):
    pass


class OperatorDisabled(Exception):
    pass


class CustomerConflict(Exception):
    pass


class Database:
    def __init__(self, dsn):
        self.dsn = dsn

    def connect(self):
        return psycopg.connect(self.dsn, connect_timeout=5, row_factory=dict_row)

    @contextmanager
    def read(self):
        with self.connect() as connection:
            connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            yield connection

    def migrate(self):
        applied = []
        with self.connect() as connection:
            connection.execute("SELECT pg_advisory_xact_lock(726493011)")
            installed = connection.execute(
                "SELECT to_regclass('gestionale.versione_schema') AS table_name"
            ).fetchone()["table_name"]
            previous = (
                {
                    row["versione"]: row["checksum"]
                    for row in connection.execute(
                        "SELECT versione,checksum FROM gestionale.versione_schema"
                    ).fetchall()
                }
                if installed
                else {}
            )
            if set(previous) - {version for version, _ in MIGRATIONS}:
                raise ValueError(
                    "Il database usa una versione dello schema più recente del servizio"
                )
            for version, path in MIGRATIONS:
                schema = path.read_text(encoding="utf-8")
                checksum = hashlib.sha256(schema.encode()).hexdigest()
                if version in previous and previous[version] != checksum:
                    raise ValueError(
                        f"Schema {version} già installato con checksum diverso: "
                        "serve una migrazione"
                    )
                if version not in previous:
                    connection.execute(schema)
                    connection.execute(
                        "INSERT INTO gestionale.versione_schema VALUES(%s,%s)",
                        (version, checksum),
                    )
                applied.append({"versione": version, "checksum": checksum})
        return {"versione": applied[-1]["versione"], "migrazioni": applied}

    @staticmethod
    def metadata(connection):
        row = connection.execute(
            "SELECT data_riferimento,sha256 AS versione_dati FROM gestionale.dataset"
        ).fetchone()
        if not row:
            raise NotReady("Dataset non caricato")
        return row

    def status(self):
        with self.read() as connection:
            meta = self.metadata(connection)
            counts = {
                table: connection.execute(
                    f"SELECT count(*) AS n FROM gestionale.{table}"
                ).fetchone()["n"]
                for table in ("clienti", "polizze", "garanzie", "rate", "sinistri")
            }
        return {"meta": meta, "conteggi": counts}

    def customer_for_identity(self, issuer, subject):
        with self.read() as connection:
            row = connection.execute(
                "SELECT cliente_id FROM gestionale.identita WHERE issuer=%s AND subject=%s",
                (issuer, subject),
            ).fetchone()
        return row["cliente_id"] if row else None

    def operator_for_identity(self, issuer, subject):
        with self.read() as connection:
            return connection.execute(
                "SELECT issuer,subject,nome FROM gestionale.operatori "
                "WHERE issuer=%s AND subject=%s AND attivo",
                (issuer, subject),
            ).fetchone()

    def add_operator(self, issuer, subject, name):
        if not re.fullmatch(r"op-[A-Za-z0-9._-]{1,60}", subject):
            raise ValueError(
                "Identificativo operatore non valido: usare op- seguito da lettere o numeri"
            )
        if not 1 <= len(name.strip()) <= 120:
            raise ValueError("Nome operatore obbligatorio, massimo 120 caratteri")
        with self.connect() as connection:
            connection.execute(
                "INSERT INTO gestionale.operatori(issuer,subject,nome) VALUES(%s,%s,%s) "
                "ON CONFLICT DO NOTHING",
                (issuer, subject, name.strip()),
            )
            return connection.execute(
                "SELECT issuer,subject,nome,attivo FROM gestionale.operatori "
                "WHERE issuer=%s AND subject=%s",
                (issuer, subject),
            ).fetchone()

    def set_operator_active(self, issuer, subject, active):
        with self.connect() as connection:
            row = connection.execute(
                "UPDATE gestionale.operatori SET attivo=%s WHERE issuer=%s AND subject=%s "
                "RETURNING issuer,subject,nome,attivo",
                (active, issuer, subject),
            ).fetchone()
            if not row:
                raise ValueError("Operatore non presente")
            return row

    def operators(self, issuer):
        with self.read() as connection:
            return connection.execute(
                "SELECT issuer,subject,nome,attivo FROM gestionale.operatori "
                "WHERE issuer=%s ORDER BY subject",
                (issuer,),
            ).fetchall()

    def customers(self, query="", *, limit=20, offset=0):
        if not 1 <= limit <= 100 or offset < 0:
            raise ValueError("Paginazione non valida")
        query = query.strip()
        pattern = "%" + query.replace("!", "!!").replace("%", "!%").replace("_", "!_") + "%"
        predicate = (
            "(%s='' OR c.id ILIKE %s ESCAPE '!' "
            "OR concat_ws(' ',c.nome,c.cognome) ILIKE %s ESCAPE '!' "
            "OR c.email ILIKE %s ESCAPE '!' "
            "OR EXISTS(SELECT 1 FROM gestionale.polizze p WHERE p.cliente_id=c.id "
            "AND p.numero ILIKE %s ESCAPE '!'))"
        )
        parameters = (query, pattern, pattern, pattern, pattern)
        with self.read() as connection:
            total = connection.execute(
                f"SELECT count(*) AS n FROM gestionale.clienti c WHERE {predicate}",
                parameters,
            ).fetchone()["n"]
            rows = connection.execute(
                "SELECT c.id,c.nome,c.cognome,c.email,(SELECT count(*) FROM gestionale.polizze p "
                "WHERE p.cliente_id=c.id) AS numero_polizze FROM gestionale.clienti c "
                f"WHERE {predicate} ORDER BY c.id LIMIT %s OFFSET %s",
                (*parameters, limit, offset),
            ).fetchall()
            return CustomersResponse(
                meta=self.metadata(connection),
                clienti=rows,
                totale=total,
                limite=limit,
                offset=offset,
            )

    def customer_by_email(self, email):
        email = normalize_email(email)
        with self.read() as connection:
            rows = connection.execute(
                "SELECT c.id,c.nome,c.cognome,c.email,(SELECT count(*) FROM gestionale.polizze p "
                "WHERE p.cliente_id=c.id) AS numero_polizze FROM gestionale.clienti c "
                "WHERE lower(btrim(c.email))=%s LIMIT 2",
                (email,),
            ).fetchall()
            if len(rows) > 1:
                raise NotReady("Email duplicata: anagrafica da verificare")
            return EmailMatchResponse(
                meta=self.metadata(connection),
                cliente=rows[0] if rows else None,
            )

    def set_customer_email(self, customer, email):
        """Comando amministrativo owner; il ruolo HTTP conserva i permessi di sola lettura."""
        email = normalize_email(email)
        try:
            with self.connect() as connection:
                row = connection.execute(
                    "UPDATE gestionale.clienti SET email=%s,revisione=revisione+1 "
                    "WHERE id=%s RETURNING id,email",
                    (email, customer),
                ).fetchone()
                if row is None:
                    raise ValueError("Cliente non presente")
                return row
        except psycopg.errors.UniqueViolation:
            raise ValueError("Email già associata a un altro cliente") from None

    def record_operator_access(self, actor, action, *, customer=None, number=None, status=200):
        with self.connect() as connection:
            self._record_access(connection, actor, action, customer, number, status)

    @staticmethod
    def _record_access(connection, actor, action, customer, number=None, status=200, claim=None):
        result = connection.execute(
            "INSERT INTO gestionale.audit_operatori "
            "(id,issuer,subject,operazione,cliente_id,polizza_numero,esito_http,sinistro_numero) "
            "SELECT %s,issuer,subject,%s,%s,%s,%s,%s FROM gestionale.operatori "
            "WHERE issuer=%s AND subject=%s AND attivo",
            (uuid4(), action, customer, number, status, claim, actor["issuer"], actor["subject"]),
        )
        if result.rowcount != 1:
            raise OperatorDisabled()

    def customer_record(self, customer):
        with self.read() as connection:
            row = connection.execute(
                "SELECT id,nome,cognome,email,telefono,revisione "
                "FROM gestionale.clienti WHERE id=%s",
                (customer,),
            ).fetchone()
            if row is None:
                raise CustomerNotFound()
            return CustomerRecordResponse(meta=self.metadata(connection), cliente=row)

    def save_customer(self, data, actor, *, customer=None, revision=None):
        """Anagrafica e audit nella stessa transazione; nessuna scrittura su account o polizze."""
        try:
            with self.connect() as connection:
                values = (data.nome, data.cognome, data.email, data.telefono)
                if customer is None:
                    customer = f"cli-{uuid4().hex}"
                    row = connection.execute(
                        "INSERT INTO gestionale.clienti (id,nome,cognome,email,telefono) "
                        "VALUES(%s,%s,%s,%s,%s) RETURNING id,nome,cognome,email,telefono,revisione",
                        (customer, *values),
                    ).fetchone()
                    action, status = "crea_cliente", 201
                else:
                    row = connection.execute(
                        "UPDATE gestionale.clienti SET nome=%s,cognome=%s,email=%s,telefono=%s,"
                        "revisione=revisione+1 WHERE id=%s AND revisione=%s "
                        "RETURNING id,nome,cognome,email,telefono,revisione",
                        (*values, customer, revision),
                    ).fetchone()
                    if row is None:
                        exists = connection.execute(
                            "SELECT 1 FROM gestionale.clienti WHERE id=%s",
                            (customer,),
                        ).fetchone()
                        if not exists:
                            raise CustomerNotFound()
                        raise CustomerConflict(
                            "Cliente modificato da un altro operatore: ricaricare la scheda."
                        )
                    action, status = "modifica_cliente", 200
                self._record_access(connection, actor, action, customer, status=status)
                return CustomerRecordResponse(meta=self.metadata(connection), cliente=row)
        except psycopg.errors.UniqueViolation:
            raise CustomerConflict("Email già associata a un altro cliente") from None

    def operator_audit(self, issuer, *, limit=20):
        if not 1 <= limit <= 100:
            raise ValueError("Limite audit ammesso: 1–100")
        with self.read() as connection:
            return connection.execute(
                "SELECT id,registrato_il,subject,operazione,cliente_id,polizza_numero,"
                "esito_http,sinistro_numero "
                "FROM gestionale.audit_operatori WHERE issuer=%s "
                "ORDER BY registrato_il DESC,id LIMIT %s",
                (issuer, limit),
            ).fetchall()

    @staticmethod
    def owned_policy(connection, customer, number):
        row = connection.execute(
            "SELECT * FROM gestionale.polizze WHERE cliente_id=%s AND numero=%s",
            (customer, number),
        ).fetchone()
        if not row:
            raise NotFound()
        return row

    def policies(self, customer):
        with self.read() as connection:
            if not connection.execute(
                "SELECT 1 FROM gestionale.clienti WHERE id=%s",
                (customer,),
            ).fetchone():
                raise CustomerNotFound()
            rows = connection.execute(
                "SELECT * FROM gestionale.polizze WHERE cliente_id=%s ORDER BY numero",
                (customer,),
            ).fetchall()
            return PoliciesResponse(
                meta=self.metadata(connection), polizze=[summary(r) for r in rows]
            )

    def policy(self, customer, number):
        with self.read() as connection:
            row = self.owned_policy(connection, customer, number)
            coverages = connection.execute(
                "SELECT nome,parametri FROM gestionale.garanzie "
                "WHERE polizza_numero=%s ORDER BY posizione",
                (number,),
            ).fetchall()
            documents = [
                r["source_id"]
                for r in connection.execute(
                    "SELECT source_id FROM gestionale.fonti_polizza "
                    "WHERE polizza_numero=%s ORDER BY source_id",
                    (number,),
                ).fetchall()
            ]
            return DetailResponse(
                meta=self.metadata(connection),
                polizza={
                    **summary(row),
                    "premio_annuo_euro": row["premio_annuo_euro"],
                    "frazionamento": row["frazionamento"],
                    "garanzie": [coverage_public(r) for r in coverages],
                    "pagamento": payment_public(row["pagamento"]),
                    "dettagli": extras_public(row["dettagli"]),
                    "riferimenti_documentali": {
                        "stato": "associati" if documents else "da_associare",
                        "source_ids": documents,
                    },
                },
            )

    def instalments(self, customer, number):
        with self.read() as connection:
            self.owned_policy(connection, customer, number)
            rows = connection.execute(
                "SELECT scadenza,importo_euro,stato FROM gestionale.rate "
                "WHERE polizza_numero=%s ORDER BY posizione",
                (number,),
            ).fetchall()
            return InstalmentsResponse(
                meta=self.metadata(connection), numero_polizza=number, rate=rows
            )

    def claims(self, customer, number, *, open_only=False):
        with self.read() as connection:
            self.owned_policy(connection, customer, number)
            rows = connection.execute(
                f"SELECT {CLAIM_COLUMNS} FROM gestionale.sinistri s "
                "WHERE s.polizza_numero=%s AND (NOT %s OR s.stato NOT IN "
                "('liquidato','respinto','chiuso')) ORDER BY s.aperto_il,s.numero",
                (number, open_only),
            ).fetchall()
            return ClaimsResponse(
                meta=self.metadata(connection), numero_polizza=number, sinistri=rows
            )

    def create_claim(self, customer, number, data, actor):
        """Apertura e audit atomici. Lo stesso identificativo non duplica un invio ritentato."""
        claim = f"SIN-{data.id_richiesta.hex}"
        fields = (
            data.data_evento,
            data.garanzia,
            data.descrizione,
            data.referente,
            data.telefono_referente,
        )
        with self.connect() as connection:
            self.owned_policy(connection, customer, number)
            connection.execute(
                "INSERT INTO gestionale.sinistri "
                "(numero,polizza_numero,data_evento,garanzia,descrizione,referente,"
                "telefono_referente,aperto_il,stato) "
                "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,'aperto') ON CONFLICT(numero) DO NOTHING",
                (claim, number, *fields, datetime.now(ZoneInfo("Europe/Rome")).date()),
            )
            row = connection.execute(
                f"SELECT s.polizza_numero,{CLAIM_COLUMNS} "
                "FROM gestionale.sinistri s WHERE s.numero=%s",
                (claim,),
            ).fetchone()
            if (
                row["polizza_numero"] != number
                or tuple(
                    row[k]
                    for k in (
                        "data_evento",
                        "garanzia",
                        "descrizione",
                        "referente",
                        "telefono_referente",
                    )
                )
                != fields
            ):
                raise CustomerConflict("Identificativo di apertura già utilizzato con altri dati")
            row.pop("polizza_numero")
            self._record_access(connection, actor, "crea_sinistro", customer, number, 201, claim)
            return CreatedClaimResponse(
                meta=self.metadata(connection),
                cliente_id=customer,
                numero_polizza=number,
                sinistro=row,
            )
