"""Prima prova di collegamento a Gmail e Google Calendar con l'account dell'agenzia.

Non scrive niente: legge il profilo Gmail, gli oggetti delle ultime mail, i prossimi eventi
del calendario e gli orari occupati della settimana.

Le chiavi le legge da Desktop\\segreti_velaria\\google.txt (GOOGLE_CLIENT_ID e
GOOGLE_CLIENT_SECRET). Dopo il primo login salva il token in
Desktop\\segreti_velaria\\token_google.json: anche quello è segreto e non va su GitHub.

Uso:
    python prova_google.py
"""
import datetime as dt
import json
import os
import sys
from pathlib import Path

from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

# Cartella dei segreti: di default Desktop\segreti_velaria, oppure quella indicata
# nella variabile d'ambiente VELARIA_SEGRETI. Non deve MAI stare dentro il repository.
SEGRETI = Path(os.environ.get("VELARIA_SEGRETI", Path.home() / "Desktop" / "segreti_velaria"))
FILE_CHIAVI = SEGRETI / "google.txt"
FILE_TOKEN = SEGRETI / "token_google.json"

SCOPE = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.compose",
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/calendar.events.owned",
    "https://www.googleapis.com/auth/calendar.events.freebusy",
]


def leggi_chiavi():
    """Legge ID client e secret dal file di testo nella cartella dei segreti."""
    if not FILE_CHIAVI.exists():
        sys.exit(f"Non trovo {FILE_CHIAVI}: controlla nome e cartella del file.")
    valori = {}
    for riga in FILE_CHIAVI.read_text(encoding="utf-8-sig").splitlines():
        if "=" in riga:
            chiave, valore = riga.split("=", 1)
            valori[chiave.strip()] = valore.strip()
    mancanti = [k for k in ("GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET") if not valori.get(k)]
    if mancanti:
        sys.exit(f"Nel file {FILE_CHIAVI.name} mancano: {', '.join(mancanti)}")
    return valori["GOOGLE_CLIENT_ID"], valori["GOOGLE_CLIENT_SECRET"]


def credenziali():
    """Riusa il token salvato; se manca o è scaduto, apre il browser per il login."""
    cred = None
    salvati = json.loads(FILE_TOKEN.read_text(encoding="utf-8")).get("scopes", []) \
        if FILE_TOKEN.exists() else []
    if FILE_TOKEN.exists() and not set(SCOPE) <= set(salvati):
        print("I permessi richiesti sono cambiati: rifaccio il login.")
    elif FILE_TOKEN.exists():
        cred = Credentials.from_authorized_user_file(str(FILE_TOKEN), SCOPE)
        if cred.expired and cred.refresh_token:
            try:
                cred.refresh(Request())
            except RefreshError:
                # In modalità test il collegamento scade dopo 7 giorni: si rifà il login
                cred = None
    if not cred or not cred.valid:
        id_client, secret = leggi_chiavi()
        configurazione = {
            "web": {
                "client_id": id_client,
                "client_secret": secret,
                "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                "token_uri": "https://oauth2.googleapis.com/token",
                "redirect_uris": ["http://localhost:8080/"],
            }
        }
        flusso = InstalledAppFlow.from_client_config(configurazione, SCOPE)
        print("Si apre il browser: accedi con l'account dell'agenzia.")
        cred = flusso.run_local_server(port=8080, access_type="offline", prompt="consent")
    FILE_TOKEN.write_text(cred.to_json(), encoding="utf-8")
    return cred


def controlla_permessi(cred):
    concessi = set(cred.granted_scopes or cred.scopes or [])
    mancanti = [s.rsplit("/", 1)[-1] for s in SCOPE if s not in concessi]
    if mancanti:
        print(f"ATTENZIONE: non hai concesso questi permessi: {', '.join(mancanti)}")
        print("Cancella token_google.json, rilancia e spunta tutte le caselle.")
    else:
        print(f"Permessi concessi: tutti e {len(SCOPE)}.")


def prova_gmail(cred):
    gmail = build("gmail", "v1", credentials=cred)
    profilo = gmail.users().getProfile(userId="me").execute()
    print(f"\nGMAIL: collegato a {profilo['emailAddress']} ({profilo['messagesTotal']} mail)")
    elenco = gmail.users().messages().list(userId="me", maxResults=3).execute()
    for voce in elenco.get("messages", []):
        mail = gmail.users().messages().get(
            userId="me", id=voce["id"], format="metadata", metadataHeaders=["Subject"]
        ).execute()
        oggetto = next(
            (h["value"] for h in mail["payload"]["headers"] if h["name"] == "Subject"),
            "(senza oggetto)",
        )
        print(f"  - {oggetto}")


def prova_calendar(cred):
    calendario = build("calendar", "v3", credentials=cred)
    adesso = dt.datetime.now(dt.timezone.utc)
    tra_una_settimana = adesso + dt.timedelta(days=7)

    eventi = calendario.events().list(
        calendarId="primary", timeMin=adesso.isoformat(), maxResults=5,
        singleEvents=True, orderBy="startTime",
    ).execute().get("items", [])
    print(f"\nCALENDAR: {len(eventi)} eventi in arrivo")
    for evento in eventi:
        inizio = evento["start"].get("dateTime", evento["start"].get("date"))
        print(f"  - {inizio}: {evento.get('summary', '(senza titolo)')}")

    occupato = calendario.freebusy().query(body={
        "timeMin": adesso.isoformat(),
        "timeMax": tra_una_settimana.isoformat(),
        "timeZone": "Europe/Rome",
        "items": [{"id": "primary"}],
    }).execute()
    blocchi = occupato["calendars"]["primary"].get("busy", [])
    print(f"  Orari occupati nei prossimi 7 giorni: {len(blocchi)}")


def main():
    SEGRETI.mkdir(exist_ok=True)
    cred = credenziali()
    controlla_permessi(cred)
    prova_gmail(cred)
    prova_calendar(cred)
    print("\nTutto ok: il collegamento con Google funziona.")


if __name__ == "__main__":
    main()
