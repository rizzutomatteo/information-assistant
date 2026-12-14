"""Seconda prova: scrittura su Gmail e Google Calendar con l'account dell'agenzia.

Crea due cose di prova, NON invia niente:
1. una BOZZA su Gmail (la trovi nella cartella Bozze dell'account dell'agenzia);
2. un EVENTO "provvisorio" sul calendario principale, domani dalle 10 alle 11,
   dopo aver controllato che l'orario sia libero.

Alla fine chiede se cancellarle. Usa lo stesso token di prova_google.py: va lanciato
dalla stessa cartella.

Uso:
    python prova_scrittura.py
"""

import base64
import datetime as dt
from email.message import EmailMessage

from googleapiclient.discovery import build

from prova_google import controlla_permessi, credenziali

FUSO = "Europe/Rome"


def crea_bozza(gmail, indirizzo_agenzia):
    """Crea una bozza indirizzata all'agenzia stessa: anche se partisse, resterebbe in casa."""
    mail = EmailMessage()
    mail["To"] = indirizzo_agenzia
    mail["Subject"] = "[PROVA] Conferma perizia - sinistro SIN-000001 (CLI-000003)"
    mail.set_content(
        "Gentile [NOME CLIENTE],\n\n"
        "le proponiamo la perizia per il sinistro SIN-000001 domani dalle 10:00 alle 11:00.\n"
        "Ci risponda per confermare o chiedere un altro orario.\n\n"
        "Cordiali saluti,\nAgenzia Velaria\n\n"
        "(Bozza di prova creata dallo script prova_scrittura.py: non inviare.)"
    )
    grezzo = base64.urlsafe_b64encode(mail.as_bytes()).decode()
    bozza = gmail.users().drafts().create(userId="me", body={"message": {"raw": grezzo}}).execute()
    print(f"BOZZA creata (id {bozza['id']}): la trovi in Gmail, cartella Bozze.")
    return bozza["id"]


def orario_libero(calendario, inizio, fine):
    risposta = (
        calendario.freebusy()
        .query(
            body={
                "timeMin": inizio,
                "timeMax": fine,
                "timeZone": FUSO,
                "items": [{"id": "primary"}],
            }
        )
        .execute()
    )
    return not risposta["calendars"]["primary"].get("busy")


def crea_evento(calendario):
    domani = dt.date.today() + dt.timedelta(days=1)
    # Ora locale del PC (in Italia), con il fuso giusto anche quando c'è l'ora legale
    inizio = dt.datetime.combine(domani, dt.time(10)).astimezone().isoformat()
    fine = dt.datetime.combine(domani, dt.time(11)).astimezone().isoformat()
    if not orario_libero(calendario, inizio, fine):
        print("L'orario di domani 10-11 è già occupato: niente evento.")
        return None
    evento = (
        calendario.events()
        .insert(
            calendarId="primary",
            body={
                "summary": "[PROVA] Perizia SIN-000001 (CLI-000003) - proposta",
                "description": "Evento di prova creato da prova_scrittura.py. "
                "Nel sistema vero resta 'provvisorio' finché l'assicuratore non approva.",
                "location": "presso il cliente",
                "start": {"dateTime": inizio, "timeZone": FUSO},
                "end": {"dateTime": fine, "timeZone": FUSO},
                "status": "tentative",
            },
        )
        .execute()
    )
    print(f"EVENTO creato per domani {domani:%d/%m} dalle 10 alle 11 (provvisorio).")
    print(f"  Aprilo qui: {evento['htmlLink']}")
    return evento["id"]


def main():
    cred = credenziali()
    controlla_permessi(cred)
    gmail = build("gmail", "v1", credentials=cred)
    calendario = build("calendar", "v3", credentials=cred)
    indirizzo = gmail.users().getProfile(userId="me").execute()["emailAddress"]

    id_bozza = crea_bozza(gmail, indirizzo)
    id_evento = crea_evento(calendario)

    print("\nControlla su Gmail (Bozze) e su Google Calendar (domani).")
    risposta = input("Vuoi cancellare bozza ed evento di prova? (s/n): ").strip().lower()
    if risposta == "s":
        gmail.users().drafts().delete(userId="me", id=id_bozza).execute()
        print("Bozza cancellata.")
        if id_evento:
            calendario.events().delete(calendarId="primary", eventId=id_evento).execute()
            print("Evento cancellato.")
    else:
        print("Lasciati dove sono: puoi cancellarli a mano da Gmail e Calendar.")
    print("\nTutto ok: la scrittura su Google funziona.")


if __name__ == "__main__":
    main()
