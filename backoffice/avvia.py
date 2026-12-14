"""Launcher dei container: nessuna logica applicativa o chiamata LLM gira sull'host."""

import argparse
import os
import subprocess
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "azione", choices=["avvia", "ferma", "stato", "login", "test"], default="avvia", nargs="?"
    )
    args = parser.parse_args()
    radice = Path(__file__).resolve().parents[1]
    for file in ["assistente/.env.gestionale.local", "segreti_velaria/google.txt"]:
        if not (radice / file).is_file():
            parser.error(f"Manca {file}: completare la configurazione locale")
    dati = radice / "backoffice/dati"
    dati.mkdir(mode=0o700, exist_ok=True)
    ambiente = os.environ.copy()
    ambiente["VELARIA_LOCAL_UID"] = str(getattr(os, "getuid", lambda: 10004)())
    ambiente["VELARIA_LOCAL_GID"] = str(getattr(os, "getgid", lambda: 10004)())
    valori = {
        k.strip(): v.strip()
        for riga in (radice / "segreti_velaria/google.txt").read_text().splitlines()
        if "=" in riga and not riga.lstrip().startswith("#")
        for k, v in [riga.split("=", 1)]
    }
    ambiente.setdefault(
        "ASSISTENTE_BACKOFFICE_URL",
        valori.get(
            "ASSISTENTE_BACKOFFICE_URL",
            "http://localhost:" + ambiente.get(
                "BACKOFFICE_PORTA", valori.get("BACKOFFICE_PORTA", "8005")
            ),
        ),
    )
    comando = [
        "docker",
        "compose",
        "--env-file",
        "assistente/.env.gestionale.local",
        "--env-file",
        "segreti_velaria/google.txt",
        "-f",
        "backoffice/compose.yaml",
    ]

    def esegui(*argomenti):
        subprocess.run(comando + list(argomenti), cwd=radice, env=ambiente, check=True)

    if args.azione == "avvia":
        esegui("up", "-d", "--build", "--wait", "api")
        sito = comando[:-2] + ["-f", "assistente/compose.gestionale.yaml"]
        subprocess.run(
            sito + ["up", "-d", "--build", "--wait", "sito"], cwd=radice, env=ambiente, check=True
        )
    elif args.azione == "login":
        esegui("run", "--rm", "--service-ports", "oauth")
    elif args.azione == "test":
        esegui("build", "test")
        esegui("run", "--rm", "test")
    elif args.azione == "ferma":
        esegui("stop", "api")
    else:
        esegui("ps")


if __name__ == "__main__":
    main()
