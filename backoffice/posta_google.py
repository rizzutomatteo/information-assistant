"""Lettura dei thread e invio esplicito. Nessuna scrittura durante la sincronizzazione."""

import base64
import datetime as dt
import hashlib
import re
from email.header import decode_header, make_header
from email.message import EmailMessage
from email.utils import parseaddr
from html.parser import HTMLParser

from googleapiclient.errors import HttpError

from appuntamenti import verifica_proposta
from servizio import ErroreServizio


class TestoHTML(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parti, self.ignora = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.ignora += 1
        if tag in ("br", "p", "div", "li") and not self.ignora:
            self.parti.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.ignora = max(0, self.ignora - 1)

    def handle_data(self, data):
        if not self.ignora:
            self.parti.append(data)


def decodifica(value):
    try:
        return str(make_header(decode_header(value)))
    except (LookupError, UnicodeError):
        return value


def testo_parte(payload, mime):
    if payload.get("mimeType") == mime and payload.get("body", {}).get("data"):
        encoded = payload["body"]["data"]
        raw = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))
        content_type = next(
            (h["value"] for h in payload.get("headers", []) if h["name"].lower() == "content-type"),
            "",
        )
        charset = re.search(r"""charset=["']?([^;\s"']+)""", content_type, re.I)
        try:
            return raw.decode(charset[1] if charset else "utf-8", "replace")
        except LookupError:
            return raw.decode("utf-8", "replace")
    for part in payload.get("parts", []):
        if not part.get("filename"):
            text = testo_parte(part, mime)
            if text:
                return text
    return ""


def allegati(payload):
    found = []
    if payload.get("filename"):
        found.append({"nome": payload["filename"], "tipo": payload.get("mimeType", "")})
    for part in payload.get("parts", []):
        found.extend(allegati(part))
    return found


def normalizza_thread(thread, account):
    messages = []
    for message in sorted(thread.get("messages", []), key=lambda m: int(m.get("internalDate", 0))):
        labels = message.get("labelIds", [])
        if "DRAFT" in labels:
            continue
        payload = message.get("payload", {})
        headers = {h["name"].lower(): decodifica(h["value"]) for h in payload.get("headers", [])}
        sender = parseaddr(headers.get("from", ""))[1].strip().lower()
        text = testo_parte(payload, "text/plain")
        if not text:
            parser = TestoHTML()
            parser.feed(testo_parte(payload, "text/html"))
            text = "".join(parser.parti).strip() or message.get("snippet", "")
        messages.append(
            {
                "id": message["id"],
                "thread": thread["id"],
                "mittente": sender,
                "da": headers.get("from", sender),
                "a": headers.get("to", ""),
                "oggetto": " ".join(headers.get("subject", "(senza oggetto)").split()),
                "testo": text,
                "message_id": headers.get("message-id", ""),
                "references": headers.get("references", ""),
                "allegati": allegati(payload),
                "direzione": "inviato" if "SENT" in labels or sender == account else "ricevuto",
                "data": dt.datetime.fromtimestamp(
                    int(message.get("internalDate", 0)) / 1000, dt.UTC
                ).isoformat(),
            }
        )
    incoming = [m for m in messages if m["direzione"] == "ricevuto"]
    if not incoming:
        return None
    return {
        "account": account,
        "thread": thread["id"],
        "messaggi": messages,
        "mail": incoming[-1],
        "versione": hashlib.sha256("\n".join(m["id"] for m in messages).encode()).hexdigest(),
        "ultima_direzione": messages[-1]["direzione"],
        "ultimo_il": messages[-1]["data"],
        "oggetto": messages[0]["oggetto"],
    }


class PostaGoogle:
    def __init__(self, servizio):
        self.servizio = servizio

    def sessione(self, atteso=None):
        gmail, calendario = self.servizio.google()
        account = gmail.users().getProfile(userId="me").execute()["emailAddress"].strip().lower()
        if atteso and account != atteso:
            raise ErroreServizio(409, "Account Google diverso dalla conversazione.")
        return gmail, calendario, account

    def leggi(self, thread, account):
        gmail, _, _ = self.sessione(account)
        result = normalizza_thread(
            gmail.users().threads().get(userId="me", id=thread, format="full").execute(),
            account,
        )
        if result is None:
            raise ErroreServizio(409, "Conversazione senza messaggi ricevuti.")
        return result

    def sincronizza(self, conosciuti):
        gmail, _, account = self.sessione()
        references, token = set(conosciuti(account)), None
        for _ in range(5):
            response = (
                gmail.users()
                .threads()
                .list(
                    userId="me",
                    q="in:inbox newer_than:7d",
                    maxResults=50,
                    pageToken=token,
                )
                .execute()
            )
            references.update(t["id"] for t in response.get("threads", []))
            token = response.get("nextPageToken")
            if not token:
                break
        snapshots = []
        for thread in sorted(references):
            try:
                payload = (
                    gmail.users().threads().get(userId="me", id=thread, format="full").execute()
                )
            except HttpError as error:
                if error.resp.status == 404:
                    continue
                raise
            data = normalizza_thread(payload, account)
            if data:
                snapshots.append(data)
        return account, snapshots

    def invia(self, snapshot, testo, identificativo):
        gmail, _, account = self.sessione(snapshot["account"])
        mail = snapshot["mail"]
        if not re.fullmatch(r'[^\s@<>"]+@[^\s@<>"]+\.[^\s@<>"]+', mail["mittente"]):
            raise ErroreServizio(422, "Mittente non valido.")
        reply = EmailMessage()
        reply["From"] = account
        reply["To"] = mail["mittente"]
        subject = mail["oggetto"]
        reply["Subject"] = subject if subject.lower().startswith("re:") else "Re: " + subject
        reply["Message-ID"] = f"<velaria-{identificativo}@mail.velaria.example>"
        if mail["message_id"]:
            reply["In-Reply-To"] = mail["message_id"]
            reply["References"] = " ".join(
                dict.fromkeys((mail.get("references", "") + " " + mail["message_id"]).split())
            )
        reply.set_content(testo)
        return (
            gmail.users()
            .messages()
            .send(
                userId="me",
                body={
                    "raw": base64.urlsafe_b64encode(reply.as_bytes()).decode(),
                    "threadId": snapshot["thread"],
                },
            )
            .execute(num_retries=0)
        )

    def cerca_invio(self, account, identificativo):
        gmail, _, _ = self.sessione(account)
        matches = (
            gmail.users()
            .messages()
            .list(
                userId="me",
                q=f"in:sent rfc822msgid:velaria-{identificativo}@mail.velaria.example",
            )
            .execute()
            .get("messages", [])
        )
        return matches[0] if len(matches) == 1 else None

    def verifica_orario(self, snapshot, anteprima):
        import demo_appuntamenti as demo

        if not anteprima.get("orario"):
            raise ErroreServizio(409, "Nessun appuntamento proposto.")
        try:
            verifica_proposta(anteprima, demo.Analisi.model_validate(anteprima["analisi"]))
        except ValueError:
            raise ErroreServizio(409, "Proposta appuntamento da aggiornare.") from None
        _, calendar, _ = self.sessione(snapshot["account"])
        start = dt.datetime.fromisoformat(anteprima["orario"])
        conferma = (anteprima.get("calendario") or {}).get("azione") == "conferma"
        if conferma:
            # Free/busy non distingue il nostro provvisorio dagli altri impegni.
            own = self.id_evento(anteprima["calendario"]["chiave"])
            token = None
            while True:
                page = (
                    calendar.events()
                    .list(
                        calendarId="primary",
                        timeMin=start.isoformat(),
                        timeMax=(start + dt.timedelta(hours=1)).isoformat(),
                        singleEvents=True,
                        showDeleted=False,
                        maxResults=250,
                        **({"pageToken": token} if token else {}),
                    )
                    .execute()
                )
                if any(
                    e.get("id") != own
                    and e.get("status") != "cancelled"
                    and e.get("transparency") != "transparent"
                    for e in page.get("items", [])
                ):
                    raise ErroreServizio(
                        409, "Orario non più disponibile. Nuova proposta necessaria."
                    )
                token = page.get("nextPageToken")
                if not token:
                    break
            occupato = False
        else:
            occupato = not demo.libero(
                start, demo.periodi_occupati(calendar, start, start + dt.timedelta(hours=1))
            )
        if start <= dt.datetime.now(dt.UTC) or occupato:
            raise ErroreServizio(409, "Orario non più disponibile. Nuova proposta necessaria.")

    @staticmethod
    def id_evento(chiave):
        return "velaria" + hashlib.sha256(chiave.encode()).hexdigest()

    def crea_evento(self, snapshot, anteprima, identificativo):
        _, calendar, _ = self.sessione(snapshot["account"])
        azione = anteprima.get("calendario") or {}
        conferma = azione.get("azione") == "conferma"
        event_id = self.id_evento(azione["chiave"] if conferma else identificativo)
        existing = None
        try:
            existing = calendar.events().get(calendarId="primary", eventId=event_id).execute()
        except HttpError as error:
            if error.resp.status != 404:
                raise
        if existing and existing.get("status") == "cancelled":
            raise ErroreServizio(409, "Appuntamento annullato: verifica necessaria.")
        if existing and not conferma:
            return existing
        self.verifica_orario(snapshot, anteprima)
        start = dt.datetime.fromisoformat(anteprima["orario"])
        body = {
            "id": event_id,
            "summary": f"Appuntamento {anteprima.get('cliente') or 'nuovo contatto'}",
            "description": anteprima["analisi"]["sintesi"],
            "status": "confirmed" if conferma else "tentative",
            "start": {"dateTime": start.isoformat(), "timeZone": "Europe/Rome"},
            "end": {
                "dateTime": (start + dt.timedelta(hours=1)).isoformat(),
                "timeZone": "Europe/Rome",
            },
        }
        if existing:
            if existing.get("attendees") or existing.get("recurrence"):
                raise ErroreServizio(
                    409, "Appuntamento modificato su Calendar: verifica necessaria."
                )
            start_existing = existing.get("start", {}).get("dateTime")
            end_existing = existing.get("end", {}).get("dateTime")
            if (
                existing.get("status") == "confirmed"
                and start_existing
                and end_existing
                and dt.datetime.fromisoformat(start_existing) == start
                and dt.datetime.fromisoformat(end_existing) == start + dt.timedelta(hours=1)
            ):
                return existing
            if not existing.get("etag"):
                raise ErroreServizio(409, "Versione dell'appuntamento da verificare.")
            request = calendar.events().patch(
                calendarId="primary",
                eventId=event_id,
                body={k: body[k] for k in ("status", "start", "end")},
                sendUpdates="none",
            )
            request.headers["If-Match"] = existing["etag"]
            return request.execute(num_retries=0)
        try:
            return (
                calendar.events()
                .insert(calendarId="primary", body=body, sendUpdates="none")
                .execute(num_retries=0)
            )
        except HttpError as error:
            if error.resp.status != 409:
                raise
            found = calendar.events().get(calendarId="primary", eventId=event_id).execute()
            if conferma and (
                found.get("status") != "confirmed"
                or dt.datetime.fromisoformat(found.get("start", {}).get("dateTime", "")) != start
            ):
                raise ErroreServizio(409, "Appuntamento da verificare.") from None
            return found
