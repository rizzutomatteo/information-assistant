"""Prepara il database e gli account del portale locale, senza modificare il gestionale.

Eseguire solo tramite il servizio Compose «prepara», non dal server HTTP.
"""

import asyncio
import os

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict

from assistente.accesso.utenti import Anagrafe
from assistente.config import Impostazioni


def prepara_database(indirizzo: str, amministratore: str):
    dati = conninfo_to_dict(indirizzo)
    # Il bootstrap può creare soltanto il database locale dedicato, mai RAG o gestionale.
    if dati.get("dbname") != "assistente_demo" or dati.get("user") != "assistente_demo":
        raise ValueError("Il bootstrap richiede database e ruolo assistente_demo")
    ruolo, database = dati["user"], dati["dbname"]
    with psycopg.connect(amministratore, autocommit=True) as c:
        if not c.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (ruolo,)).fetchone():
            c.execute(
                sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                    sql.Identifier(ruolo), sql.Literal(dati["password"])
                )
            )
        proprietario = c.execute(
            "SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname = %s", (database,)
        ).fetchone()
        if proprietario and proprietario[0] != ruolo:
            raise ValueError("Database esistente di un altro proprietario: nessuna modifica")
        if not proprietario:
            c.execute(
                sql.SQL("CREATE DATABASE {} OWNER {}").format(
                    sql.Identifier(database), sql.Identifier(ruolo)
                )
            )


async def prepara_utenti(imp: Impostazioni):
    password = os.environ.get("ASSISTENTE_DEMO_PASSWORD", "VelariaDemo2026!")
    if len(password) < 8:
        raise ValueError("La password demo richiede almeno 8 caratteri")
    anagrafe = Anagrafe(imp.database)
    await anagrafe.apri()
    try:
        creati = await anagrafe.prepara_demo_gestionale(password)
        print(f"Account creati: {creati}. Pronti cliente01 … cliente06 (cli-01 … cli-06).")
    finally:
        await anagrafe.chiudi()


def main():
    imp = Impostazioni.da_ambiente()
    amministratore = os.environ.get("ASSISTENTE_ADMIN_DATABASE")
    if amministratore:
        prepara_database(imp.database, amministratore)
    asyncio.run(prepara_utenti(imp))


if __name__ == "__main__":
    main()
