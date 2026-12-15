import base64
from email import message_from_bytes
from types import SimpleNamespace
from unittest.mock import Mock

import httplib2
import pytest
from googleapiclient.errors import HttpError
from test_conversazioni import messaggio

from posta_google import PostaGoogle, normalizza_thread
from posta_google import testo_parte as decodifica_parte
from servizio import ErroreServizio


def test_storico_ordinato_senza_bozze_con_html_sicuro_e_allegati():
    first = messaggio("m1", 1)
    first["payload"] = {
        "mimeType": "multipart/mixed",
        "headers": first["payload"]["headers"],
        "parts": [
            {
                "mimeType": "text/html",
                "body": {
                    "data": base64.urlsafe_b64encode(
                        b"<p>Corpo messaggio</p><script>segreto()</script><style>css</style>"
                    ).decode()
                },
            },
            {
                "mimeType": "text/plain",
                "filename": "documento.txt",
                "body": {"data": base64.urlsafe_b64encode(b"ALLEGATO NON LETTO").decode()},
            },
        ],
    }
    sent = messaggio("m2", 2, inviato=True)
    sent["payload"]["headers"][0]["value"] = "alias@example.test"
    draft = messaggio("draft", 3, testo="BOZZA NON APPROVATA")
    draft["labelIds"] = ["DRAFT"]
    result = normalizza_thread(
        {"id": "t1", "messages": [draft, sent, first]}, "agenzia@example.test"
    )
    assert [m["id"] for m in result["messaggi"]] == ["m1", "m2"]
    assert result["messaggi"][1]["direzione"] == "inviato"
    assert result["mail"]["id"] == "m1" and result["ultima_direzione"] == "inviato"
    assert result["mail"]["testo"] == "Corpo messaggio"
    assert result["mail"]["allegati"] == [{"nome": "documento.txt", "tipo": "text/plain"}]


def test_charset_e_base64_senza_padding():
    payload = {
        "mimeType": "text/plain",
        "headers": [{"name": "Content-Type", "value": "text/plain; charset=iso-8859-1"}],
        "body": {
            "data": base64.urlsafe_b64encode("Polizza già attiva".encode("iso-8859-1"))
            .decode()
            .rstrip("=")
        },
    }
    assert decodifica_parte(payload, "text/plain") == "Polizza già attiva"


def test_reply_mime_nel_thread_destinatario_server_e_nessun_retry():
    gmail = Mock()
    gmail.users.return_value.getProfile.return_value.execute.return_value = {
        "emailAddress": "agenzia@example.test"
    }
    gmail.users.return_value.messages.return_value.send.return_value.execute.return_value = {
        "id": "out",
        "threadId": "t1",
    }
    posta = PostaGoogle(SimpleNamespace(google=lambda: (gmail, object())))
    data = normalizza_thread({"id": "t1", "messages": [messaggio("m1")]}, "agenzia@example.test")
    data["mail"]["references"] = "<older@example.test>"
    posta.invia(data, "Testo controllato", "a" * 32)
    call = gmail.users.return_value.messages.return_value.send
    body = call.call_args.kwargs["body"]
    parsed = message_from_bytes(base64.urlsafe_b64decode(body["raw"]))
    assert body["threadId"] == "t1"
    assert parsed["To"] == "cliente@example.test" and parsed["From"] == "agenzia@example.test"
    assert parsed["In-Reply-To"] == "<m1@example.test>"
    assert parsed["References"] == "<older@example.test> <m1@example.test>"
    assert parsed["Message-ID"] == "<velaria-" + "a" * 32 + "@mail.velaria.example>"
    call.return_value.execute.assert_called_once_with(num_retries=0)
    gmail.users.return_value.drafts.assert_not_called()


def test_account_cambiato_impedisce_accesso_thread_e_invio():
    gmail = Mock()
    gmail.users.return_value.getProfile.return_value.execute.return_value = {
        "emailAddress": "altra@example.test"
    }
    posta = PostaGoogle(SimpleNamespace(google=lambda: (gmail, object())))
    with pytest.raises(ErroreServizio, match="Account Google diverso"):
        posta.leggi("t1", "agenzia@example.test")
    gmail.users.return_value.threads.assert_not_called()


def test_sincronizza_paginazione_e_conversazioni_gia_tracciate():
    gmail = Mock()
    gmail.users.return_value.getProfile.return_value.execute.return_value = {
        "emailAddress": "agenzia@example.test"
    }
    threads = gmail.users.return_value.threads.return_value
    threads.list.return_value.execute.side_effect = [
        {"threads": [{"id": "t1"}], "nextPageToken": "pagina2"},
        {"threads": [{"id": "t2"}]},
    ]
    threads.get.side_effect = lambda **kw: SimpleNamespace(
        execute=lambda: {"id": kw["id"], "messages": [messaggio("m" + kw["id"])]}
    )
    posta = PostaGoogle(SimpleNamespace(google=lambda: (gmail, object())))
    account, data = posta.sincronizza(lambda account: ["t3"])
    assert account == "agenzia@example.test" and {d["thread"] for d in data} == {"t1", "t2", "t3"}
    assert threads.list.call_args_list[1].kwargs["pageToken"] == "pagina2"
    gmail.users.return_value.messages.return_value.send.assert_not_called()


def test_calendario_id_stabile_senza_inviti_e_recupero_evento_esistente(monkeypatch):
    gmail, calendar = Mock(), Mock()
    posta = PostaGoogle(SimpleNamespace(google=lambda: (gmail, calendar)))
    monkeypatch.setattr(posta, "sessione", lambda account: (gmail, calendar, account))
    monkeypatch.setattr(posta, "verifica_orario", Mock())
    events = calendar.events.return_value
    events.get.return_value.execute.side_effect = HttpError(
        httplib2.Response({"status": "404"}), b"{}"
    )
    events.insert.return_value.execute.return_value = {"id": "evento-1"}
    preview = {
        "orario": "2027-01-15T10:00:00+01:00",
        "cliente": "cli-01",
        "analisi": {"sintesi": "Incontro"},
    }
    posta.crea_evento({"account": "agenzia@example.test"}, preview, "abc")
    kwargs = events.insert.call_args.kwargs
    event_id = kwargs["body"]["id"]
    assert all(c in "0123456789abcdefghijklmnopqrstuv" for c in event_id)
    assert kwargs["sendUpdates"] == "none" and "attendees" not in kwargs["body"]
    assert kwargs["body"]["status"] == "tentative"
    events.get.return_value.execute.side_effect = None
    events.get.return_value.execute.return_value = {"id": event_id}
    assert posta.crea_evento({"account": "agenzia@example.test"}, preview, "abc")["id"] == event_id
    assert events.insert.call_count == 1
