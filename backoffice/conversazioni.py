"""Coda persistente per thread. Il worker prepara; soltanto l'endpoint operatore invia."""

import datetime as dt
import fcntl
import hashlib
import json
import logging
import secrets
import sqlite3
import threading
import time
from contextlib import contextmanager

import demo_appuntamenti as demo
from appuntamenti import VERSIONE_APPUNTAMENTI, verifica_proposta
from posta_google import PostaGoogle
from servizio import ErroreServizio
from triage import VERSIONE_FILTRO, risposta_consentita

log = logging.getLogger(__name__)
STATI = {
    "esclusa",
    "da_rispondere",
    "in_preparazione",
    "da_revisionare",
    "in_attesa",
    "rimandata",
    "conclusa",
    "errore",
    "in_invio",
    "verifica_necessaria",
}


def adesso():
    return dt.datetime.now(dt.UTC).isoformat()


class Archivio:
    def __init__(self, path, operatore):
        self.path, self.operatore = path, operatore

    @contextmanager
    def db(self):
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        connection = sqlite3.connect(self.path, timeout=10)
        self.path.chmod(0o600)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute(
                "CREATE TABLE IF NOT EXISTS conversazioni ("
                "id TEXT PRIMARY KEY,operatore TEXT NOT NULL,account TEXT NOT NULL,"
                "thread TEXT NOT NULL,stato TEXT NOT NULL,revisione INTEGER NOT NULL,"
                "aggiornata TEXT NOT NULL,dati TEXT NOT NULL,UNIQUE(operatore,account,thread))"
            )
            connection.execute(
                "CREATE TABLE IF NOT EXISTS meta (chiave TEXT PRIMARY KEY,dati TEXT)"
            )
            connection.commit()
            connection.execute("BEGIN IMMEDIATE")
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _leggi(self, connection, key):
        row = connection.execute(
            "SELECT dati FROM conversazioni WHERE id=? AND operatore=?", (key, self.operatore)
        ).fetchone()
        if not row:
            raise ErroreServizio(404, "Conversazione non trovata.")
        return json.loads(row["dati"])

    @staticmethod
    def _salva(connection, data):
        data["revisione"] += 1
        data["aggiornata_il"] = adesso()
        connection.execute(
            "INSERT INTO conversazioni VALUES(?,?,?,?,?,?,?,?) "
            "ON CONFLICT(id) DO UPDATE SET stato=excluded.stato,revisione=excluded.revisione,"
            "aggiornata=excluded.aggiornata,dati=excluded.dati",
            (
                data["id"],
                data["operatore"],
                data["snapshot"]["account"],
                data["snapshot"]["thread"],
                data["stato"],
                data["revisione"],
                data["aggiornata_il"],
                json.dumps(data, ensure_ascii=False),
            ),
        )
        return data

    def leggi(self, key):
        with self.db() as connection:
            return self._leggi(connection, key)

    def modifica(self, key, callback, revisione=None):
        with self.db() as connection:
            data = self._leggi(connection, key)
            if revisione is not None and data["revisione"] != revisione:
                raise ErroreServizio(409, "Conversazione aggiornata.")
            callback(data)
            return self._salva(connection, data)

    def elenco(self):
        with self.db() as connection:
            return [
                json.loads(row["dati"])
                for row in connection.execute(
                    "SELECT dati FROM conversazioni WHERE operatore=? "
                    "ORDER BY json_extract(dati,'$.snapshot.ultimo_il') DESC,aggiornata DESC",
                    (self.operatore,),
                ).fetchall()
            ]

    def metadati(self, values=None):
        with self.db() as connection:
            key = "worker:" + self.operatore
            if values is not None:
                connection.execute(
                    "INSERT INTO meta VALUES(?,?) ON CONFLICT(chiave) "
                    "DO UPDATE SET dati=excluded.dati",
                    (key, json.dumps(values)),
                )
                return values
            row = connection.execute("SELECT dati FROM meta WHERE chiave=?", (key,)).fetchone()
            return json.loads(row[0]) if row else {}

    @staticmethod
    def conserva_bozza(data):
        text = data.get("testo_operatore")
        if text is None:
            text = (data.get("anteprima") or {}).get("bozza", "")
        if text:
            data["bozza_precedente"] = text
        data["testo_operatore"], data["anteprima"] = None, None

    def importa(self, snapshot):
        key = hashlib.sha256(
            (self.operatore + "\0" + snapshot["account"] + "\0" + snapshot["thread"]).encode()
        ).hexdigest()[:32]
        with self.db() as connection:
            try:
                data = self._leggi(connection, key)
            except ErroreServizio as error:
                if error.status != 404:
                    raise
                data = {
                    "id": key,
                    "operatore": self.operatore,
                    "revisione": 0,
                    "anteprima": None,
                    "testo_operatore": None,
                    "bozza_precedente": "",
                    "errore": "",
                    "invio": None,
                }
            previous = data.get("snapshot")
            if previous and previous["versione"] == snapshot["versione"]:
                return data
            # Un risultato di invio incerto resta bloccato anche se nel frattempo arriva posta.
            protected = data.get("stato") in ("in_invio", "verifica_necessaria")
            if not protected:
                self.conserva_bozza(data)
                data["stato"] = (
                    "da_rispondere" if snapshot["ultima_direzione"] == "ricevuto" else "in_attesa"
                )
                data["errore"] = ""
                data["inclusa_manualmente"] = False
            data["snapshot"] = snapshot
            return self._salva(connection, data)

    def reclama(self):
        with self.db() as connection:
            row = connection.execute(
                "SELECT id FROM conversazioni WHERE operatore=? "
                "AND stato='da_rispondere' "
                "ORDER BY coalesce(json_extract(dati,'$.priorita'),0) DESC,"
                "json_extract(dati,'$.snapshot.ultimo_il') DESC LIMIT 1",
                (self.operatore,),
            ).fetchone()
            if not row:
                return None
            data = self._leggi(connection, row["id"])
            data["stato"] = "in_preparazione"
            data["priorita"] = 0
            return self._salva(connection, data)

    def recupera_interrotte(self):
        for data in self.elenco():
            if data["stato"] in ("in_preparazione", "in_invio"):

                def recover(current):
                    current["stato"] = (
                        "da_rispondere"
                        if current["stato"] == "in_preparazione"
                        else "verifica_necessaria"
                    )

                self.modifica(data["id"], recover)


class CodaConversazioni:
    def __init__(self, servizio, posta=None):
        self.servizio = servizio
        self.posta = posta or PostaGoogle(servizio)
        self.archivio = Archivio(
            servizio.config.dati / "conversazioni.sqlite3", servizio.config.operatore
        )
        self.stop = threading.Event()
        self.sveglia = threading.Event()
        self.thread = None
        self.forza_sync = threading.Event()

    def avvia(self):
        if self.thread and self.thread.is_alive():
            return
        self.stop.clear()
        self.thread = threading.Thread(target=self._worker, name="posta-velaria", daemon=True)
        self.thread.start()

    def ferma(self):
        self.stop.set()
        self.sveglia.set()
        if self.thread:
            self.thread.join(timeout=3)

    def _worker(self):
        self.servizio.config.dati.mkdir(parents=True, exist_ok=True, mode=0o700)
        with (self.servizio.config.dati / "posta-worker.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return
            self.archivio.recupera_interrotte()
            self.aggiorna_filtro()
            self.aggiorna_appuntamenti()
            prossima = 0
            while not self.stop.is_set():
                try:
                    self.servizio.verifica_operatore()
                    stato = self.servizio.stato()
                    if not stato["google_collegato"]:
                        raise ErroreServizio(409, "Account Google non collegato.")
                    if time.monotonic() >= prossima or self.forza_sync.is_set():
                        self.forza_sync.clear()
                        self.sincronizza()
                        prossima = time.monotonic() + self.servizio.config.intervallo_posta
                    if stato["gemini_configurato"] and self.prepara_una():
                        continue
                except Exception as error:
                    self.archivio.metadati(
                        {
                            **self.archivio.metadati(),
                            "errore": error.messaggio
                            if isinstance(error, ErroreServizio)
                            else "Sincronizzazione non disponibile.",
                        }
                    )
                    log.warning("Posta: %s", type(error).__name__)
                    prossima = time.monotonic() + self.servizio.config.intervallo_posta
                self.sveglia.wait(5)
                self.sveglia.clear()

    def sincronizza(self):
        def known(account):
            return [
                d["snapshot"]["thread"]
                for d in self.archivio.elenco()
                if d["snapshot"]["account"] == account and d["stato"] != "conclusa"
            ]

        account, snapshots = self.posta.sincronizza(known)
        for snapshot in snapshots:
            self.archivio.importa(snapshot)
        self.archivio.metadati({"account": account, "sincronizzata_il": adesso(), "errore": ""})
        return len(snapshots)

    def richiedi_sync(self):
        self.forza_sync.set()
        self.sveglia.set()

    def aggiorna_filtro(self):
        for row in self.archivio.elenco():
            if row.get("versione_filtro") == VERSIONE_FILTRO or row["stato"] in (
                "in_invio",
                "verifica_necessaria",
                "in_attesa",
                "conclusa",
            ):
                continue

            def aggiorna(data):
                preview = data.get("anteprima")
                if preview and not risposta_consentita(preview):
                    if data.get("testo_operatore"):
                        data["bozza_precedente"] = data["testo_operatore"]
                    data["testo_operatore"] = None
                    preview.update(
                        bozza="",
                        fase="esclusa",
                        risposta_necessaria=False,
                        contesto={"polizze": [], "fonti_documentali": []},
                        orario=None,
                        alternative=[],
                        avvisi=[],
                    )
                    data["stato"], data["errore"] = "esclusa", ""
                elif data["stato"] == "rimandata":
                    data["filtro_da_rivalutare"] = True
                else:
                    self.archivio.conserva_bozza(data)
                    data["stato"], data["errore"] = "da_rispondere", ""
                data["versione_filtro"] = VERSIONE_FILTRO

            self.archivio.modifica(row["id"], aggiorna)

    def aggiorna_appuntamenti(self):
        for row in self.archivio.elenco():
            preview = row.get("anteprima") or {}
            if (
                preview.get("analisi", {}).get("categoria") != "appuntamento"
                or preview.get("versione_appuntamenti") == VERSIONE_APPUNTAMENTI
                or row["stato"] in ("in_attesa", "in_invio", "verifica_necessaria", "conclusa")
            ):
                continue

            def aggiorna(data):
                if data["stato"] == "rimandata":
                    data["anteprima_da_aggiornare"] = True
                else:
                    self.archivio.conserva_bozza(data)
                    data["stato"], data["errore"] = "da_rispondere", ""

            self.archivio.modifica(row["id"], aggiorna)

    def prepara_una(self):
        data = self.archivio.reclama()
        if data is None:
            return False
        version = data["snapshot"]["versione"]
        try:
            precedente = data.get("proposta_inviata") or data.get("invio") or {}
            proposta = precedente.get("anteprima") or {}
            collegamento = None
            ultime_inviate = [
                m["id"] for m in data["snapshot"]["messaggi"] if m["direzione"] == "inviato"
            ]
            if (
                ultime_inviate
                and ultime_inviate[-1] == precedente.get("message_id")
                and proposta.get("orario")
                and proposta.get("analisi", {}).get("categoria") == "appuntamento"
                and precedente.get("snapshot", {}).get("mail", {}).get("mittente")
                == data["snapshot"]["mail"]["mittente"]
            ):
                collegamento = proposta.get("calendario") or {
                    "chiave": precedente["id"],
                    "proposte": [proposta["orario"], *proposta.get("alternative", [])],
                }
            preview = self.servizio.anteprima(
                data["snapshot"]["mail"],
                storico=data["snapshot"]["messaggi"],
                inclusa_manualmente=data.get("inclusa_manualmente", False),
                proposta_precedente=collegamento,
            )

            def success(current):
                if (
                    current["stato"] != "in_preparazione"
                    or current["snapshot"]["versione"] != version
                ):
                    raise ErroreServizio(409, "Conversazione aggiornata.")
                current["anteprima"], current["stato"], current["errore"] = (
                    preview,
                    "da_revisionare" if risposta_consentita(preview) else "esclusa",
                    "",
                )
                current["versione_filtro"] = VERSIONE_FILTRO
                current["filtro_da_rivalutare"] = False
                current["anteprima_da_aggiornare"] = False

            self.archivio.modifica(data["id"], success)
        except Exception as error:
            code = getattr(error, "code", None)
            code = code if isinstance(code, int) else None
            log.warning("Preparazione posta: %s (%s)", type(error).__name__, code)
            message = (
                error.messaggio
                if isinstance(error, ErroreServizio)
                else {
                    401: "Gemini non autorizzato.",
                    403: "Gemini non autorizzato.",
                    404: "Modello Gemini non disponibile.",
                    429: "Limite Gemini raggiunto.",
                }.get(code, "Preparazione della risposta non riuscita.")
            )

            def failed(current):
                if (
                    current["stato"] == "in_preparazione"
                    and current["snapshot"]["versione"] == version
                ):
                    current["stato"] = "errore"
                    current["errore"] = message

            self.archivio.modifica(data["id"], failed)
        return True

    def elenco(self, stato="", q=""):
        data = self.archivio.elenco()
        counts = {state: sum(d["stato"] == state for d in data) for state in STATI}
        rows = []
        for d in data:
            snap = d["snapshot"]
            if stato and d["stato"] != stato:
                continue
            if q.lower() not in (snap["oggetto"] + " " + snap["mail"]["mittente"]).lower():
                continue
            rows.append(
                {
                    "id": d["id"],
                    "revisione": d["revisione"],
                    "stato": d["stato"],
                    "oggetto": snap["oggetto"],
                    "mittente": snap["mail"]["mittente"],
                    "ultimo_il": snap["ultimo_il"],
                    "messaggi": len(snap["messaggi"]),
                    "estratto": snap["messaggi"][-1]["testo"][:140],
                }
            )
        return {
            "conversazioni": rows,
            "conteggi": counts,
            "sincronizzazione": self.archivio.metadati(),
            "automatica": self.servizio.config.automazione_posta,
        }

    def modifica_bozza(self, key, testo, versione, revisione):
        def patch(data):
            if data["stato"] in (
                "in_invio",
                "verifica_necessaria",
                "in_attesa",
                "conclusa",
                "esclusa",
            ):
                raise ErroreServizio(409, "Conversazione non modificabile.")
            if data["snapshot"]["versione"] != versione:
                data["bozza_precedente"] = testo
            else:
                if data["revisione"] != revisione:
                    raise ErroreServizio(409, "Conversazione aggiornata.")
                data["testo_operatore"] = testo

        return self.archivio.modifica(key, patch)

    def azione(self, key, azione, revisione):
        def patch(data):
            if data["stato"] in ("in_invio", "verifica_necessaria"):
                raise ErroreServizio(409, "Esito dell'invio da verificare.")
            if azione == "rigenera":
                if data["snapshot"]["ultima_direzione"] != "ricevuto" or data["stato"] not in (
                    "da_revisionare",
                    "rimandata",
                    "errore",
                    "esclusa",
                ):
                    raise ErroreServizio(409, "Conversazione in attesa del cliente.")
                self.archivio.conserva_bozza(data)
                data["stato"], data["errore"] = "da_rispondere", ""
                data["priorita"] = 1
            elif azione == "includi":
                if data["stato"] != "esclusa":
                    raise ErroreServizio(409, "Conversazione non esclusa.")
                self.archivio.conserva_bozza(data)
                data["inclusa_manualmente"] = True
                data["stato"], data["errore"], data["priorita"] = "da_rispondere", "", 1
            elif azione == "rimanda":
                data["stato"] = "rimandata"
            elif azione == "concludi":
                data["stato"] = "conclusa"
            elif azione == "riapri":
                if data.get("filtro_da_rivalutare") or data.get("anteprima_da_aggiornare"):
                    self.archivio.conserva_bozza(data)
                data["stato"] = (
                    "in_attesa"
                    if data["snapshot"]["ultima_direzione"] == "inviato"
                    else "da_revisionare"
                    if risposta_consentita(data.get("anteprima"))
                    else "esclusa"
                    if data.get("anteprima")
                    else "da_rispondere"
                )

        result = self.archivio.modifica(key, patch, revisione)
        self.sveglia.set()
        return result

    def invia(self, key, testo, revisione, appuntamento=False):
        data = self.archivio.leggi(key)
        if data["stato"] == "in_attesa" and (data.get("invio") or {}).get("message_id"):
            return data
        if (
            data["revisione"] != revisione
            or data["stato"] != "da_revisionare"
            or not data.get("anteprima")
            or not risposta_consentita(data["anteprima"])
        ):
            raise ErroreServizio(409, "Risposta non disponibile per l'invio.")
        if data["anteprima"]["analisi"]["categoria"] == "appuntamento":
            try:
                verifica_proposta(
                    data["anteprima"], demo.Analisi.model_validate(data["anteprima"]["analisi"])
                )
            except ValueError:
                self.azione(key, "rigenera", revisione)
                raise ErroreServizio(409, "Proposta appuntamento da aggiornare.") from None
        fresh = self.posta.leggi(data["snapshot"]["thread"], data["snapshot"]["account"])
        if fresh["versione"] != data["snapshot"]["versione"]:
            self.archivio.importa(fresh)
            raise ErroreServizio(409, "Nuovi messaggi nella conversazione. Risposta da aggiornare.")
        cliente = self.servizio.mittente_cliente(fresh["mail"]["mittente"])["cliente"]
        cliente_id = cliente["id"] if cliente else None
        preview = data["anteprima"]
        conferma = (preview.get("calendario") or {}).get("azione") == "conferma"
        if conferma and not appuntamento:
            raise ErroreServizio(409, "La conferma richiede il salvataggio dell'appuntamento.")
        if cliente_id != preview["cliente"]:
            self.azione(key, "rigenera", revisione)
            raise ErroreServizio(409, "Associazione cliente aggiornata. Nuova risposta necessaria.")
        if cliente_id:
            contesto = self.servizio.contesto_cliente(cliente_id, completo=True)
            precedente = {k: v for k, v in preview["contesto"].items() if k != "fonti_documentali"}
            if contesto != precedente:
                self.azione(key, "rigenera", revisione)
                raise ErroreServizio(
                    409, "Dati contrattuali aggiornati. Nuova risposta necessaria."
                )
        if appuntamento:
            if not preview.get("orario"):
                raise ErroreServizio(422, "Nessun appuntamento proposto.")
            self.posta.verifica_orario(fresh, preview)

        def claim(current):
            if current["stato"] != "da_revisionare":
                raise ErroreServizio(409, "Invio già avviato.")
            old = current.get("invio") or {}
            if old.get("message_id") and old.get("appuntamento") and not old.get("evento_id"):
                current.setdefault("eventi_pendenti", []).append(
                    {
                        "id": old["id"],
                        "message_id": old["message_id"],
                        "appuntamento": True,
                        "snapshot": old["snapshot"],
                        "anteprima": old["anteprima"],
                    }
                )
            current["stato"] = "in_invio"
            current["testo_operatore"] = testo
            current["invio"] = {
                "id": secrets.token_hex(16),
                "avviato_il": adesso(),
                "appuntamento": appuntamento,
                "evento_id": None,
                "message_id": None,
                "snapshot": fresh,
                "anteprima": preview,
            }

        claimed = self.archivio.modifica(key, claim, revisione)
        if conferma:
            try:
                event = self.posta.crea_evento(fresh, preview, claimed["invio"]["id"])

                def calendar_done(current):
                    current["invio"]["evento_id"] = event["id"]
                    chiave = preview["calendario"]["chiave"]
                    current["eventi_pendenti"] = [
                        e for e in current.get("eventi_pendenti", []) if e["id"] != chiave
                    ]

                self.archivio.modifica(key, calendar_done)
            except Exception:

                def calendar_failed(current):
                    current["stato"] = "da_revisionare"
                    current["errore"] = "Conferma Calendar da verificare. Email non inviata."

                self.archivio.modifica(key, calendar_failed)
                raise ErroreServizio(
                    409, "Conferma Calendar da verificare. Email non inviata."
                ) from None
        try:
            sent = self.posta.invia(fresh, testo, claimed["invio"]["id"])
            if not sent.get("id") or sent.get("threadId") != fresh["thread"]:
                raise ValueError("Risposta Gmail incoerente")

            def completed(current):
                nuovo = (
                    current["snapshot"]["versione"] != fresh["versione"]
                    and current["snapshot"]["ultima_direzione"] == "ricevuto"
                )
                current["stato"] = "da_rispondere" if nuovo else "in_attesa"
                if nuovo:
                    self.archivio.conserva_bozza(current)
                current["invio"]["message_id"] = sent["id"]
                if preview.get("orario") and preview["analisi"]["categoria"] == "appuntamento":
                    current["proposta_inviata"] = dict(current["invio"])
                current["errore"] = ""

            self.archivio.modifica(key, completed)
        except Exception:

            def uncertain(current):
                current["stato"] = "verifica_necessaria"
                current["errore"] = "Esito dell'invio non verificato. Reinvio bloccato."

            self.archivio.modifica(key, uncertain)
            raise ErroreServizio(502, "Esito dell'invio non verificato.") from None
        if appuntamento and not conferma:
            self.evento(key)
        self.richiedi_sync()
        return self.archivio.leggi(key)

    def verifica_invio(self, key):
        data = self.archivio.leggi(key)
        if data["stato"] != "verifica_necessaria" or not data.get("invio"):
            raise ErroreServizio(409, "Nessun invio da verificare.")
        found = self.posta.cerca_invio(data["snapshot"]["account"], data["invio"]["id"])
        if not found or found.get("threadId") != data["snapshot"]["thread"]:
            raise ErroreServizio(409, "Invio non riscontrato. Verifica in Gmail necessaria.")

        def recovered(current):
            current["invio"]["message_id"] = found["id"]
            preview = current["invio"]["anteprima"]
            if preview.get("orario") and preview["analisi"]["categoria"] == "appuntamento":
                current["proposta_inviata"] = dict(current["invio"])
            nuovi = (
                current["snapshot"]["versione"] != current["invio"]["snapshot"]["versione"]
                and current["snapshot"]["ultima_direzione"] == "ricevuto"
            )
            current["stato"], current["errore"] = "da_rispondere" if nuovi else "in_attesa", ""
            if nuovi:
                self.archivio.conserva_bozza(current)

        return self.archivio.modifica(key, recovered, data["revisione"])

    def evento(self, key):
        data = self.archivio.leggi(key)
        invio = data.get("invio") or {}
        if not (
            invio.get("message_id") and invio.get("appuntamento") and not invio.get("evento_id")
        ):
            invio = next(iter(data.get("eventi_pendenti", [])), invio)
        if not invio.get("message_id") or not invio.get("appuntamento"):
            raise ErroreServizio(409, "Appuntamento non approvato.")
        if invio.get("evento_id"):
            return data
        try:
            event = self.posta.crea_evento(invio["snapshot"], invio["anteprima"], invio["id"])

            def done(current):
                if current["invio"]["id"] == invio["id"]:
                    current["invio"]["evento_id"] = event["id"]
                else:
                    current["eventi_pendenti"] = [
                        e for e in current.get("eventi_pendenti", []) if e["id"] != invio["id"]
                    ]
                current["errore"] = ""

            return self.archivio.modifica(key, done)
        except Exception:

            def failed(current):
                current["errore"] = "Email inviata. Appuntamento da verificare."

            return self.archivio.modifica(key, failed)
