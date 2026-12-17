"""Prova HTTP reale: accesso, prodotti e isolamento per tutti e sei i clienti demo.

Solo libreria standard; nessun token viene stampato. Non modifica polizze o account.
Per il test HTTP locale inoltra esplicitamente il cookie Secure ricevuto dal login.
"""

import argparse
import json
import os
from decimal import Decimal
from http.cookies import SimpleCookie
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://localhost:8002")
    args = parser.parse_args()
    base = args.url.rstrip("/")
    password = os.environ.get("ASSISTENTE_DEMO_PASSWORD", "VelariaDemo2026!")
    sorgente = Path(__file__).resolve().parents[2] / "evaluation/golden_set/clienti_fittizi.json"
    dataset = json.loads(sorgente.read_text())

    def chiama(percorso, metodo="GET", corpo=None, cookie=""):
        dati = json.dumps(corpo).encode() if corpo is not None else None
        richiesta = Request(
            base + percorso,
            data=dati,
            method=metodo,
            headers={"Content-Type": "application/json", "Cookie": cookie},
        )
        try:
            with urlopen(richiesta, timeout=15) as risposta:
                return risposta.status, risposta.headers, risposta.read().decode()
        except HTTPError as errore:
            return errore.code, errore.headers, errore.read().decode()

    assert chiama("/api/polizze")[0] == 401, "Un visitatore vede polizze senza accesso"
    for numero, cliente in enumerate(dataset["clienti"], start=1):
        utente = "MarioRossi" if numero == 1 else f"cliente{numero:02d}"
        stato, intestazioni, _ = chiama(
            "/api/accesso/password",
            "POST",
            {
                "utente": utente,
                "password": password,
            },
        )
        assert stato == 200, f"Accesso {utente} fallito ({stato})"
        biscotti = SimpleCookie()
        biscotti.load(intestazioni["Set-Cookie"])
        sessione = biscotti["accesso"]
        assert sessione["httponly"] and sessione["secure"]
        cookie = f"accesso={sessione.value}"
        stato, _, testo = chiama("/api/polizze?cliente=cli-99", cookie=cookie)
        assert stato == 200, f"Lettura polizze {cliente['id']} fallita ({stato})"
        risposta = json.loads(testo)
        attese = {p["numero"] for p in cliente["polizze"]}
        assert risposta["fonte"] == "gestionale"
        assert risposta["meta"]["data_riferimento"] == dataset["data_riferimento"]
        assert {p["numero"] for p in risposta["polizze"]} == attese
        for polizza in cliente["polizze"]:
            ottenuta = next(p for p in risposta["polizze"] if p["numero"] == polizza["numero"])
            assert ottenuta["stato"] == polizza["stato"]
            assert ottenuta["edizione"] == polizza.get("edizione")
            assert Decimal(ottenuta["premio"]) == Decimal(str(polizza["premio_annuo_euro"]))
        stato, _, pagina = chiama("/", cookie=cookie)
        assert stato == 200 and pagina.count('<article class="scheda polizza ') == len(attese)
        assert all(n in pagina for n in attese)
        altrui = {
            p["numero"]
            for c in dataset["clienti"]
            if c["id"] != cliente["id"]
            for p in c["polizze"]
        }
        assert not any(n in pagina for n in altrui)
        assert "data-nuova-polizza" not in pagina and "data-togli-polizza" not in pagina
        assert chiama("/api/uscita", "POST", cookie=cookie)[0] == 204
        assert chiama("/api/polizze", cookie=cookie)[0] == 401
        print(f"{utente} → {cliente['id']}: {len(attese)} polizze, isolamento e logout OK")


if __name__ == "__main__":
    main()
