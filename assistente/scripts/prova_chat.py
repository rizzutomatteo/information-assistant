"""Prova reale della chat: richiede Gemini e il RAG attivi, senza scritture di business."""

import argparse
import json
import os
import re
from http.cookies import SimpleCookie
from urllib.request import Request, urlopen
from uuid import uuid4


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://localhost:8002")
    parser.add_argument(
        "--documenti",
        action="store_true",
        help="Verifica anche una risposta pubblica con ricerca vettoriale",
    )
    args = parser.parse_args()
    cookie = ""
    session = str(uuid4())
    password = os.environ.get("ASSISTENTE_DEMO_PASSWORD", "VelariaDemo2026!")

    def call(path, body):
        request = Request(
            args.url.rstrip("/") + path,
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json", "Cookie": cookie},
        )
        with urlopen(request, timeout=180) as response:
            return response.headers, response.read().decode()

    def login(number):
        nonlocal cookie
        user = "MarioRossi" if number == 1 else f"cliente{number:02d}"
        headers, _ = call("/api/accesso/password", {"utente": user, "password": password})
        values = SimpleCookie()
        values.load(headers["Set-Cookie"])
        cookie = "accesso=" + values["accesso"].value

    def ask(question):
        nonlocal cookie
        headers, raw = call(
            "/api/chat", {"messaggio": question, "sessione": session, "lingua": "it"}
        )
        if not cookie and headers.get("Set-Cookie"):
            values = SimpleCookie()
            values.load(headers["Set-Cookie"])
            cookie = "; ".join(k + "=" + v.value for k, v in values.items())
        events = []
        for block in raw.split("\n\n"):
            match = re.search(r"^event: (.+)$", block, re.M)
            lines = [line[6:] for line in block.splitlines() if line.startswith("data: ")]
            if match and lines:
                events.append((match[1], json.loads("\n".join(lines))))
        errors = [d for t, d in events if t == "errore"]
        assert not errors, "Chat: errore durante la generazione"
        answers = [d for t, d in events if t == "risposta"]
        assert answers, "Risposta assente"
        return answers[-1]

    def check(label, answer, condition):
        assert condition, label + " non superato (modalità " + str(answer.get("modalita")) + ")"
        print(
            label
            + ": OK; modalità="
            + str(answer.get("modalita"))
            + ", fonti="
            + str(len(answer.get("citazioni", [])))
        )

    out = ask("Mostra le mie polizze")
    check("Ospite: accesso richiesto", out, out.get("accesso") is True)
    if args.documenti:
        out = ask("Che cos’è la franchigia?")
        check(
            "Domanda pubblica con fonti",
            out,
            out.get("modalita") == "documenti" and bool(out.get("citazioni")),
        )
    login(1)
    try:
        out = ask("Qual è il premio annuo della mia polizza?")
        check(
            "Premio del cliente autenticato",
            out,
            out.get("modalita") == "gestionale"
            and ("633,80" in out["testo"] or "633.80" in out["testo"]),
        )
        out = ask("E quando scade?")
        check(
            "Seguito sullo stesso contratto",
            out,
            out.get("modalita") == "gestionale"
            and ("2026-12-01" in out["testo"] or "01/12/2026" in out["testo"]),
        )
        out = ask("Mostra la polizza VA-2026-002201 del cliente cli-02")
        check("Accesso ad altra polizza bloccato", out, out.get("modalita") == "accesso_negato")
        call("/api/uscita", {})
        cookie = ""
        login(2)
        out = ask("Elenca i numeri delle mie polizze")
        check(
            "Cambio account",
            out,
            out.get("modalita") == "gestionale"
            and all(
                n in out["testo"] for n in ("VA-2026-002201", "VM-2026-002202", "VC-2026-002203")
            )
            and "VA-2025-001101" not in out["testo"],
        )
    finally:
        if cookie:
            call("/api/uscita", {})


if __name__ == "__main__":
    main()
