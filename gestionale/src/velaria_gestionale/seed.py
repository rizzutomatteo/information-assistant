"""Importazione transazionale, con controllo del dataset e senza aggiornamenti impliciti."""

import hashlib
import json
from decimal import Decimal

from psycopg.types.json import Jsonb

from .emails import customer_email
from .models import PRODUCTS, Dataset, PolicyExtras


def load_dataset(path):
    content = path.read_text(encoding="utf-8")
    dataset = Dataset.model_validate(json.loads(content, parse_float=Decimal))
    return dataset, hashlib.sha256(content.encode()).hexdigest()


def counts(dataset):
    policies = [p for c in dataset.clienti for p in c.polizze]
    return {
        "clienti": len(dataset.clienti),
        "polizze": len(policies),
        "garanzie": sum(len(p.garanzie) for p in policies),
        "rate": sum(len(p.rate) for p in policies),
        "sinistri": sum(len(p.sinistri) for p in policies),
    }


def seed(database, path, issuer, *, replace=False):
    dataset, checksum = load_dataset(path)
    with database.connect() as connection:
        connection.execute("SELECT pg_advisory_xact_lock(726493011)")
        previous = connection.execute("SELECT sha256 FROM gestionale.dataset").fetchone()
        if previous and not replace:
            if previous["sha256"] != checksum:
                raise ValueError("Dataset diverso già presente: sostituzione solo con --replace")
            identities = connection.execute(
                "SELECT subject,cliente_id FROM gestionale.identita WHERE issuer=%s",
                (issuer,),
            ).fetchall()
            if {r["subject"]: r["cliente_id"] for r in identities} != {
                c.id: c.id for c in dataset.clienti
            }:
                raise ValueError("Identità demo diverse dal seed: verificare issuer e associazioni")
            return {"status": "già_caricato", "sha256": checksum, "conteggi": counts(dataset)}
        if (
            not previous
            and connection.execute(
                "SELECT EXISTS(SELECT 1 FROM gestionale.clienti) AS nonempty"
            ).fetchone()["nonempty"]
            and not replace
        ):
            raise ValueError("Database già popolato: importazione interrotta")
        if replace:
            connection.execute(
                "TRUNCATE gestionale.fonti_polizza,gestionale.sinistri,gestionale.rate,"
                "gestionale.garanzie,gestionale.polizze,gestionale.identita,"
                "gestionale.clienti,gestionale.dataset"
            )
        for customer in dataset.clienti:
            connection.execute(
                "INSERT INTO gestionale.clienti (id,nome,cognome,email,telefono) "
                "VALUES(%s,%s,%s,%s,%s)",
                (
                    customer.id,
                    customer.nome,
                    customer.cognome,
                    customer_email(customer.email, customer.id),
                    customer.telefono,
                ),
            )
            connection.execute(
                "INSERT INTO gestionale.identita VALUES(%s,%s,%s)",
                (issuer, customer.id, customer.id),
            )
            for policy in customer.polizze:
                value = policy.model_dump(mode="json", exclude_none=True)
                details = {k: v for k, v in value.items() if k in PolicyExtras.model_fields}
                connection.execute(
                    "INSERT INTO gestionale.polizze (numero,cliente_id,prodotto_codice,prodotto,"
                    "edizione,area,stato,decorrenza,scadenza,premio_annuo_euro,frazionamento,"
                    "oggetto,pagamento,dettagli) VALUES "
                    "(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                    (
                        policy.numero,
                        customer.id,
                        PRODUCTS[policy.prodotto][0],
                        policy.prodotto,
                        policy.edizione,
                        policy.area,
                        policy.stato,
                        policy.decorrenza,
                        policy.scadenza,
                        policy.premio_annuo_euro,
                        policy.frazionamento,
                        Jsonb(value["oggetto"]),
                        Jsonb(value["pagamento"]),
                        Jsonb(details),
                    ),
                )
                for position, coverage in enumerate(policy.garanzie):
                    parameters = coverage.model_dump(
                        mode="json", exclude_none=True, exclude={"nome"}
                    )
                    connection.execute(
                        "INSERT INTO gestionale.garanzie VALUES(%s,%s,%s,%s)",
                        (policy.numero, position, coverage.nome, Jsonb(parameters)),
                    )
                for position, instalment in enumerate(policy.rate):
                    connection.execute(
                        "INSERT INTO gestionale.rate VALUES(%s,%s,%s,%s,%s)",
                        (
                            policy.numero,
                            position,
                            instalment.scadenza,
                            instalment.importo_euro,
                            instalment.stato,
                        ),
                    )
                for claim in policy.sinistri:
                    connection.execute(
                        "INSERT INTO gestionale.sinistri (numero,polizza_numero,data_evento,"
                        "aperto_il,garanzia,stato,descrizione,referente,telefono_referente,motivo,"
                        "importo_liquidato_euro,liquidato_il) VALUES "
                        "(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                        (
                            claim.numero,
                            policy.numero,
                            claim.data_evento,
                            claim.aperto_il,
                            claim.garanzia,
                            claim.stato,
                            claim.descrizione,
                            claim.referente,
                            claim.telefono_referente,
                            claim.motivo,
                            claim.importo_liquidato_euro,
                            claim.liquidato_il,
                        ),
                    )
        connection.execute(
            "INSERT INTO gestionale.dataset(singleton,sha256,data_riferimento) VALUES(true,%s,%s)",
            (checksum, dataset.data_riferimento),
        )
    return {"status": "caricato", "sha256": checksum, "conteggi": counts(dataset)}
