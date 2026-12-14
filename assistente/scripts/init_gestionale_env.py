"""Configura la demo locale senza stampare segreti né sovrascrivere configurazioni."""

import os
import secrets
from pathlib import Path


def main():
    radice = Path(__file__).resolve().parents[2]
    sorgente = radice / "gestionale/.env"
    valori = dict(
        riga.split("=", 1)
        for riga in sorgente.read_text().splitlines()
        if riga.strip() and not riga.lstrip().startswith("#")
    )
    segreto = valori["GESTIONALE_JWT_SECRET"]
    if len(segreto.encode()) < 32 or valori.get("GESTIONALE_DEMO_AUTH") != "true":
        raise ValueError("Preparare prima il gestionale con accessi demo abilitati")
    password = secrets.token_hex(32)
    ambiente = {
        "ASSISTENTE_DATABASE": (
            f"postgresql://assistente_demo:{password}@database:5432/assistente_demo"
        ),
        "ASSISTENTE_GESTIONALE_URL": "http://velaria-gestionale-api-1:8004",
        "ASSISTENTE_GESTIONALE_SEGRETO": segreto,
        "ASSISTENTE_GESTIONALE_ISSUER": valori.get("GESTIONALE_JWT_ISSUER", "gestionale-demo"),
        "ASSISTENTE_GESTIONALE_AUDIENCE": valori.get("GESTIONALE_JWT_AUDIENCE", "gestionale-api"),
        "PORTALE_SHARED_NETWORK": valori.get("GESTIONALE_SHARED_NETWORK", "velaria-rag_default"),
    }
    destinazione = radice / "assistente/.env.gestionale.local"
    fd = os.open(destinazione, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write("".join(f"{chiave}={valore}\n" for chiave, valore in ambiente.items()))
    print(f"Creato {destinazione.name}; segreti conservati solo nel file locale.")


if __name__ == "__main__":
    main()
