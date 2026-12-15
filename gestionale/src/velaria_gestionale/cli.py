import argparse
import json
import os
from pathlib import Path

import psycopg

from .auth import issue_demo_token, issue_operator_token
from .config import Settings
from .database import Database
from .provision import provision
from .seed import seed


def required(name):
    value = os.environ.get(name)
    if not value:
        raise ValueError(f"Variabile obbligatoria: {name}")
    return value


def main(argv=None):
    parser = argparse.ArgumentParser(description="Gestionale assicurativo simulato")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("server")
    commands.add_parser("provision")
    commands.add_parser("migrate")
    commands.add_parser("status")
    email = commands.add_parser("imposta-email")
    email.add_argument("cliente")
    email.add_argument("--email", required=True)
    importer = commands.add_parser("seed")
    importer.add_argument("path", type=Path)
    importer.add_argument("--replace", action="store_true")
    token = commands.add_parser("token")
    token.add_argument("cliente")
    token.add_argument("--minuti", type=int, default=15)
    operator_token = commands.add_parser("token-operatore")
    operator_token.add_argument("operatore")
    operator_token.add_argument("--minuti", type=int, default=15)
    operator_token.add_argument("--anagrafica", action="store_true")
    operator_token.add_argument("--sinistri", action="store_true")
    operator_add = commands.add_parser("crea-operatore")
    operator_add.add_argument("operatore")
    operator_add.add_argument("--nome", required=True)
    for action in ("abilita-operatore", "disabilita-operatore"):
        command = commands.add_parser(action)
        command.add_argument("operatore")
    commands.add_parser("operatori")
    audit = commands.add_parser("audit")
    audit.add_argument("--limite", type=int, default=20)
    args = parser.parse_args(argv)
    try:
        if args.command == "provision":
            result = provision(
                required("GESTIONALE_ADMIN_DATABASE"),
                required("GESTIONALE_OWNER_DATABASE"),
                required("GESTIONALE_DATABASE"),
                os.environ.get("GESTIONALE_ANAGRAFICA_DATABASE") or None,
            )
        elif args.command == "migrate":
            result = Database(required("GESTIONALE_OWNER_DATABASE")).migrate()
        elif args.command == "seed":
            result = seed(
                Database(required("GESTIONALE_OWNER_DATABASE")),
                args.path,
                os.environ.get("GESTIONALE_JWT_ISSUER", "gestionale-demo"),
                replace=args.replace,
            )
        elif args.command == "status":
            result = Database(required("GESTIONALE_DATABASE")).status()
        elif args.command == "imposta-email":
            result = Database(required("GESTIONALE_OWNER_DATABASE")).set_customer_email(
                args.cliente,
                args.email,
            )
        elif args.command in ("crea-operatore", "abilita-operatore", "disabilita-operatore"):
            owner = Database(required("GESTIONALE_OWNER_DATABASE"))
            issuer = os.environ.get("GESTIONALE_JWT_ISSUER", "gestionale-demo")
            if args.command == "crea-operatore":
                result = owner.add_operator(issuer, args.operatore, args.nome)
            else:
                result = owner.set_operator_active(
                    issuer,
                    args.operatore,
                    args.command == "abilita-operatore",
                )
        elif args.command in ("operatori", "audit"):
            db = Database(required("GESTIONALE_DATABASE"))
            issuer = os.environ.get("GESTIONALE_JWT_ISSUER", "gestionale-demo")
            result = (
                db.operators(issuer)
                if args.command == "operatori"
                else db.operator_audit(
                    issuer,
                    limit=args.limite,
                )
            )
        else:
            settings = Settings.from_env()
            if args.command == "token":
                if not Database(settings.database).customer_for_identity(
                    settings.issuer,
                    args.cliente,
                ):
                    raise ValueError("Cliente demo non presente")
                print(issue_demo_token(settings, args.cliente, minutes=args.minuti))
                return
            if args.command == "token-operatore":
                if not Database(settings.database).operator_for_identity(
                    settings.issuer,
                    args.operatore,
                ):
                    raise ValueError("Operatore demo non presente o disabilitato")
                print(
                    issue_operator_token(
                        settings,
                        args.operatore,
                        minutes=args.minuti,
                        manage_customers=args.anagrafica,
                        manage_claims=args.sinistri,
                    )
                )
                return
            import uvicorn

            from .api import create_app

            uvicorn.run(create_app(settings), host="0.0.0.0", port=8004, access_log=False)
            return
    except ValueError as error:
        parser.exit(2, f"{error}\n")
    except psycopg.Error:
        parser.exit(2, "Operazione PostgreSQL fallita: verificare connessione e permessi.\n")
    print(json.dumps(result, ensure_ascii=False, default=str, indent=2))


if __name__ == "__main__":
    main()
