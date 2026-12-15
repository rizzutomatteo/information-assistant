"""Prova HTTP reale, senza LLM/Google; --scrittura verifica un cliente temporaneo locale."""

import argparse
import json
import os
import subprocess
from http.cookies import SimpleCookie
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from uuid import uuid4


def prova_scrittura(chiama, cookie, radice):
    base = "/api/gestionale/clienti"
    identificativo = uuid4().hex
    email = f"verifica-{identificativo}@test.velaria.example"
    nuova_email = f"aggiornata-{identificativo}@test.velaria.example"
    dati = {"nome": "Verifica", "cognome": "Temporanea", "email": email, "telefono": ""}
    try:
        stato, _, testo = chiama(base, dati, cookie)
        assert stato == 201, f"Creazione cliente fallita ({stato})"
        cliente = json.loads(testo)["cliente"]
        path = base + "/" + cliente["id"]
        assert chiama(base, dati, cookie)[0] == 409
        stato, _, testo = chiama(path, cookie=cookie)
        assert stato == 200 and json.loads(testo)["cliente"] == cliente
        aggiornamento = {**dati, "email": nuova_email, "revisione": cliente["revisione"]}
        stato, _, testo = chiama(path, aggiornamento, cookie, metodo="PUT")
        assert (
            stato == 200 and json.loads(testo)["cliente"]["revisione"] == cliente["revisione"] + 1
        )
        assert chiama(path, aggiornamento, cookie, metodo="PUT")[0] == 409
        assert json.loads(chiama("/api/mittente", {"email": email}, cookie)[2])["cliente"] is None
        assert (
            json.loads(chiama("/api/mittente", {"email": nuova_email}, cookie)[2])["cliente"]["id"]
            == cliente["id"]
        )
        assert (
            json.loads(chiama(f"/api/clienti/{cliente['id']}/polizze", cookie=cookie)[2])["polizze"]
            == []
        )
    finally:
        # Solo contatti di questa prova, senza identità né polizze. L'audit resta.
        cleanup = """
import os,sys
from velaria_gestionale.database import Database
with Database(os.environ['GESTIONALE_OWNER_DATABASE']).connect() as c:
    c.execute(
        "DELETE FROM gestionale.clienti c WHERE c.email=ANY(%s) "
        "AND c.nome='Verifica' AND c.cognome='Temporanea' "
        "AND NOT EXISTS(SELECT 1 FROM gestionale.polizze p WHERE p.cliente_id=c.id) "
        "AND NOT EXISTS(SELECT 1 FROM gestionale.identita i WHERE i.cliente_id=c.id)",
        (sys.argv[1:],),
    )
    assert c.execute("SELECT count(*) AS n FROM gestionale.clienti WHERE email=ANY(%s)",
                     (sys.argv[1:],)).fetchone()['n'] == 0
"""
        subprocess.run(
            [
                "docker",
                "compose",
                "--env-file",
                "gestionale/.env",
                "-f",
                "gestionale/compose.yaml",
                "-f",
                "gestionale/compose.shared.yaml",
                "run",
                "--rm",
                "--no-deps",
                "-T",
                "tools",
                "python",
                "-c",
                cleanup,
                email,
                nuova_email,
            ],
            cwd=radice,
            check=True,
            capture_output=True,
            text=True,
        )
    print("Creazione, modifica, email duplicata, scheda obsoleta e riconoscimento aggiornato: OK.")
    print("Cliente temporaneo rimosso; audit conservato, account e polizze invariati.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://localhost:8005")
    parser.add_argument(
        "--scrittura",
        action="store_true",
        help="Verifica e rimuove un cliente temporaneo nel Docker locale",
    )
    args = parser.parse_args()
    if args.scrittura and urlsplit(args.url).hostname not in ("localhost", "127.0.0.1"):
        parser.error("--scrittura usa il Docker locale: scegliere un URL localhost o 127.0.0.1")
    radice = Path(__file__).resolve().parents[1]
    valori = {}
    file = radice / "segreti_velaria/google.txt"
    if file.exists():
        valori = {
            k.strip(): v.strip()
            for riga in file.read_text().splitlines()
            if "=" in riga and not riga.lstrip().startswith("#")
            for k, v in [riga.split("=", 1)]
        }
    utente = os.environ.get("BACKOFFICE_USER", valori.get("BACKOFFICE_USER", "operatore"))
    password = os.environ.get(
        "BACKOFFICE_PASSWORD", valori.get("BACKOFFICE_PASSWORD", "VelariaOperatore2026!")
    )

    def chiama(path, corpo=None, cookie="", metodo=None):
        richiesta = Request(
            args.url.rstrip("/") + path,
            data=json.dumps(corpo).encode() if corpo is not None else None,
            headers={"Content-Type": "application/json", "Cookie": cookie},
            method=metodo,
        )
        try:
            with urlopen(richiesta, timeout=20) as r:
                return r.status, r.headers, r.read().decode()
        except HTTPError as r:
            return r.code, r.headers, r.read().decode()

    assert chiama("/api/clienti")[0] == 401
    assert chiama("/api/conversazioni")[0] == 401
    assert chiama("/api/gestionale/clienti")[0] == 401
    assert chiama("/api/gestionale/clienti/cli-01/polizze/VA-2025-001101/sinistri")[0] == 401
    assert chiama("/gestionale")[0] == 200
    assert chiama("/api/mittente", {"email": "nessuno@example.test"})[0] == 401
    assert chiama("/api/clienti", cookie="accesso=sessione-cliente")[0] == 401
    stato, headers, _ = chiama("/api/accesso", {"utente": utente, "password": password})
    assert stato == 204, f"Accesso operatore fallito ({stato})"
    c = SimpleCookie()
    c.load(headers["Set-Cookie"])
    sessione = c["velaria_operatore"]
    assert sessione["httponly"] and sessione["secure"]
    # La prova HTTP inoltra esplicitamente il cookie Secure, senza stamparlo.
    cookie = f"velaria_operatore={sessione.value}"
    stato, _, contenuto = chiama("/api/clienti", cookie=cookie)
    assert stato == 200
    clienti = json.loads(contenuto)["clienti"]
    assert len({c["email"].strip().lower() for c in clienti}) == len(clienti)
    for cliente in clienti:
        stato, headers, testo = chiama(
            "/api/mittente", {"email": " " + cliente["email"].upper() + " "}, cookie
        )
        assert stato == 200 and headers["Cache-Control"] == "no-store"
        associazione = json.loads(testo)
        assert associazione["stato"] == "cliente_registrato"
        assert associazione["cliente"]["id"] == cliente["id"]
    email_sconosciuta = "nuovo-contatto@non-registrato.example"
    assert email_sconosciuta not in {c["email"] for c in clienti}
    stato, _, testo = chiama("/api/mittente", {"email": email_sconosciuta}, cookie)
    assert stato == 200 and json.loads(testo)["cliente"] is None
    dataset = json.loads((radice / "evaluation/golden_set/clienti_fittizi.json").read_text())
    assert {c["id"] for c in clienti} >= {c["id"] for c in dataset["clienti"]}
    stato, _, contenuto = chiama("/api/gestionale/clienti?limite=2&offset=0", cookie=cookie)
    assert stato == 200 and len(json.loads(contenuto)["clienti"]) == 2
    totale = 0
    totale_sinistri = 0
    for cliente in dataset["clienti"]:
        stato, headers, testo = chiama(f"/api/clienti/{cliente['id']}/polizze", cookie=cookie)
        assert stato == 200 and headers["Cache-Control"] == "no-store"
        dati = json.loads(testo)
        assert dati["meta"]["data_riferimento"] == dataset["data_riferimento"]
        assert {p["numero"] for p in dati["polizze"]} == {p["numero"] for p in cliente["polizze"]}
        assert all("pagamento" not in p and "note_interne" not in p for p in dati["polizze"])
        totale += len(dati["polizze"])
        for polizza in cliente["polizze"]:
            path = f"/api/gestionale/clienti/{cliente['id']}/polizze/{polizza['numero']}/sinistri"
            stato, headers, testo = chiama(path, cookie=cookie)
            assert stato == 200 and headers["Cache-Control"] == "no-store"
            sinistri = json.loads(testo)
            assert sinistri["cliente_id"] == cliente["id"]
            assert sinistri["numero_polizza"] == polizza["numero"]
            assert {s["numero"] for s in sinistri["sinistri"]} >= {
                s["numero"] for s in polizza["sinistri"]
            }
            assert all(
                "note_interne" not in s and "riserva_euro" not in s for s in sinistri["sinistri"]
            )
            totale_sinistri += len(sinistri["sinistri"])
    stato, _, testo = chiama("/api/stato", cookie=cookie)
    assert stato == 200 and json.loads(testo)["operatore"] == "op-01"
    stato, headers, testo = chiama("/api/conversazioni", cookie=cookie)
    assert stato == 200 and headers["Cache-Control"] == "no-store"
    assert "conversazioni" in json.loads(testo) and "conteggi" in json.loads(testo)
    if args.scrittura:
        prova_scrittura(chiama, cookie, radice)
    assert chiama("/api/uscita", {}, cookie)[0] == 204
    assert chiama("/api/clienti", cookie=cookie)[0] == 401
    print(f"Accesso, abilitazione, {len(clienti)} clienti e {totale} polizze: OK.")
    print("Consultazioni senza dati di pagamento, cache privata e invalidazione logout: OK.")
    print("Email univoche, riconoscimento dei sei mittenti e nuovo contatto senza cliente: OK.")
    print("Accesso riservato alla coda persistente delle conversazioni: OK.")
    print(
        f"Consultazione di {totale_sinistri} sinistri dalle polizze, "
        "senza note interne o riserve: OK."
    )


if __name__ == "__main__":
    main()
