"""Genera credenziali locali senza stamparle né sovrascrivere file esistenti."""

import argparse
import os
import secrets
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="database", choices=["database", "postgres"])
    parser.add_argument("--output", type=Path, default=Path(__file__).resolve().parents[1] / ".env")
    parser.add_argument("--aggiungi-anagrafica", action="store_true")
    args = parser.parse_args()
    if args.aggiungi_anagrafica:
        text = args.output.read_text()
        values = dict(
            line.split("=", 1)
            for line in text.splitlines()
            if "=" in line and not line.lstrip().startswith("#")
        )
        if values.get("GESTIONALE_ANAGRAFICA_DATABASE"):
            print("Credenziali anagrafica già presenti: nessuna modifica.")
            return
        reader_url = urlsplit(values["GESTIONALE_DATABASE"])
        writer_url = urlunsplit(
            (
                reader_url.scheme,
                f"gestionale_anagrafica:{secrets.token_hex(32)}@"
                + reader_url.netloc.rsplit("@", 1)[-1],
                reader_url.path,
                reader_url.query,
                reader_url.fragment,
            )
        )
        with args.output.open("a") as stream:
            stream.write(
                ("" if text.endswith("\n") else "\n")
                + f"GESTIONALE_ANAGRAFICA_DATABASE={writer_url}\n"
            )
        args.output.chmod(0o600)
        print(
            "Aggiunte credenziali anagrafica; credenziali esistenti conservate. Eseguire provision."
        )
        return
    owner, reader, secret, admin = (secrets.token_hex(32) for _ in range(4))
    lines = {
        "GESTIONALE_DATABASE_NAME": "gestionale_demo",
        "GESTIONALE_OWNER": "gestionale_owner",
        "GESTIONALE_OWNER_PASSWORD": owner,
        "GESTIONALE_READER": "gestionale_api",
        "GESTIONALE_DATABASE": f"postgresql://gestionale_api:{reader}@{args.host}:5432/gestionale_demo",
        "GESTIONALE_OWNER_DATABASE": (
            f"postgresql://gestionale_owner:{owner}@{args.host}:5432/gestionale_demo"
        ),
        "GESTIONALE_ANAGRAFICA_DATABASE": (
            f"postgresql://gestionale_anagrafica:{secrets.token_hex(32)}@{args.host}:5432/gestionale_demo"
        ),
        "GESTIONALE_JWT_SECRET": secret,
        "GESTIONALE_JWT_ISSUER": "gestionale-demo",
        "GESTIONALE_JWT_AUDIENCE": "gestionale-api",
        "GESTIONALE_DEMO_AUTH": "false",
        "GESTIONALE_PORT": "8004",
        "GESTIONALE_SHARED_NETWORK": "velaria-rag_default",
    }
    if args.host == "postgres":
        lines["GESTIONALE_ADMIN_PASSWORD"] = admin
        lines["GESTIONALE_ADMIN_DATABASE"] = (
            f"postgresql://gestionale_admin:{admin}@postgres:5432/postgres"
        )
    descriptor = os.open(args.output, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(descriptor, "w") as stream:
        stream.write("".join(f"{key}={value}\n" for key, value in lines.items()))
    print(f"Creato {args.output}; accessi demo inizialmente disabilitati.")


if __name__ == "__main__":
    main()
