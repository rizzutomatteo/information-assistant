"""Prova le API locali come cliente oppure operatore, senza copiare il token."""

import argparse
import json
import subprocess
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import quote, urlencode


def main():
    parser = argparse.ArgumentParser(description="Prova delle API del gestionale")
    parser.add_argument(
        "cliente", nargs="?", choices=[f"cli-{number:02d}" for number in range(1, 7)]
    )
    parser.add_argument("--operatore", help="Accesso operatore, ad esempio op-01")
    parser.add_argument("--cerca", help="Ricerca clienti per ID, nome o numero polizza")
    parser.add_argument("--polizza", help="Numero di polizza per richiederne il dettaglio")
    parser.add_argument("--sezione", choices=["rate", "sinistri"])
    parser.add_argument("--porta", type=int, default=8004)
    parser.add_argument("--standalone", action="store_true")
    parser.add_argument("--env-file", type=Path)
    parser.add_argument("--progetto", help="Nome del progetto Docker Compose")
    args = parser.parse_args()
    if not args.cliente and not args.operatore:
        parser.error("Indicare un cliente oppure --operatore op-01")
    if args.cerca is not None and (not args.operatore or args.cliente):
        parser.error("--cerca si usa con --operatore e senza cliente selezionato")
    if args.polizza and not args.cliente:
        parser.error("--polizza richiede un cliente selezionato")
    if args.sezione and not args.polizza:
        parser.error("--sezione richiede --polizza")
    directory = Path(__file__).resolve().parents[1]
    overlay = "compose.standalone.yaml" if args.standalone else "compose.shared.yaml"
    command = ["docker", "compose"]
    if args.env_file:
        command.extend(["--env-file", str(args.env_file)])
    if args.progetto:
        command.extend(["--project-name", args.progetto])
    result = subprocess.run(
        command
        + [
            "-f",
            str(directory / "compose.yaml"),
            "-f",
            str(directory / overlay),
            "run",
            "--rm",
            "--no-deps",
            "-T",
            "tools",
            "velaria-gestionale",
            "token-operatore" if args.operatore else "token",
            args.operatore or args.cliente,
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode:
        parser.exit(1, "Impossibile creare l'accesso demo: verificare Docker, .env e seed.\n")
    path = "/v1/me/polizze"
    if args.operatore:
        path = "/v1/clienti"
        if args.cliente:
            path += f"/{quote(args.cliente, safe='')}/polizze"
    if args.polizza:
        path += f"/{quote(args.polizza, safe='')}"
    if args.sezione:
        path += f"/{args.sezione}"
    if args.cerca is not None:
        path += "?" + urlencode({"q": args.cerca})
    request = urllib.request.Request(
        f"http://127.0.0.1:{args.porta}{path}",
        headers={"Authorization": f"Bearer {result.stdout.strip()}"},
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            print(json.dumps(json.load(response), ensure_ascii=False, indent=2))
    except urllib.error.HTTPError as error:
        print(f"HTTP {error.code}")
        print(error.read().decode())
        raise SystemExit(1) from None
    except urllib.error.URLError:
        parser.exit(1, "API non raggiungibile: verificare avvio del servizio e porta.\n")


if __name__ == "__main__":
    main()
