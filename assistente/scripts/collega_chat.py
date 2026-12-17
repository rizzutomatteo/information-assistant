"""Configura il collegamento Docker della chat e del registro operatore."""

import os
import secrets
from pathlib import Path


def leggi(path):
    return dict(
        line.split("=", 1)
        for line in path.read_text().splitlines()
        if "=" in line and not line.lstrip().startswith("#")
    )


def aggiorna(path, values):
    lines = path.read_text().splitlines()
    found = set()
    for i, line in enumerate(lines):
        key = line.split("=", 1)[0].strip()
        if not line.lstrip().startswith("#") and key in values:
            lines[i] = key + "=" + values[key]
            found.add(key)
    lines.extend(k + "=" + v for k, v in values.items() if k not in found)
    path.write_text("\n".join(lines) + "\n")
    os.chmod(path, 0o600)


def main():
    root = Path(__file__).resolve().parents[2]
    google = root / "segreti_velaria/google.txt"
    portal = root / "assistente/.env.gestionale.local"
    if not google.is_file() or not portal.is_file():
        raise SystemExit("Preparare google.txt e .env.gestionale.local prima del collegamento.")
    token = leggi(google).get("RAG_INTERNAL_TOKEN", "")
    if not token:
        token = secrets.token_hex(32)
    if len(token) < 32:
        raise SystemExit("RAG_INTERNAL_TOKEN esistente troppo breve: correggere il file locale.")
    token_registro = leggi(portal).get("ASSISTENTE_CHAT_LOG_TOKEN") or secrets.token_urlsafe(32)
    if len(token_registro) < 32:
        raise SystemExit("ASSISTENTE_CHAT_LOG_TOKEN troppo breve: correggere il file locale.")
    aggiorna(google, {"RAG_INTERNAL_TOKEN": token})
    aggiorna(
        portal,
        {
            "ASSISTENTE_RAG_TOKEN": token,
            "ASSISTENTE_API_URL": "http://velaria-rag-api-1:8001",
            "ASSISTENTE_CHAT_LOG_TOKEN": token_registro,
        },
    )
    print("Collegamento chat configurato. Credenziali esistenti conservate; token non mostrato.")


if __name__ == "__main__":
    main()
