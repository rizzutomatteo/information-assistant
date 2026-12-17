import copy
from unittest.mock import Mock

import httpx
import pytest

from velaria_rag import frontoffice as f
from velaria_rag.api import create_app
from velaria_rag.config import Settings
from velaria_rag.generation import Draft

TOKEN = "internal-token-only-for-tests-1234567890"


def context(number="VA-2025-001101"):
    return {
        "cliente_id": "cli-01",
        "meta": {"data_riferimento": "2026-11-24", "versione_dati": "test"},
        "polizze": [
            {
                "numero": number,
                "prodotto": "Velaria Auto",
                "prodotto_codice": "velaria-auto",
                "edizione": "07/2025",
                "area": "auto_e_altri_veicoli",
                "stato": "attiva",
                "scadenza": "2026-12-01",
                "premio_annuo_euro": "633.80",
                "rate": [],
                "sinistri": [{"numero": "SIN-2026-004512", "stato": "in perizia"}],
            }
        ],
    }


def body(question="Qual è il mio premio?", status="cliente", data=None):
    return f.FrontTurn(
        messaggio=question,
        stato_cliente=status,
        contesto=(data or context()) if status == "cliente" else None,
    )


def planner(
    monkeypatch,
    *,
    intent="personal",
    number=None,
    answer="Il premio annuo è 633,80 euro.",
    ids=None,
    needs=False,
    subject="self",
):
    mock = Mock(
        side_effect=[
            f.Plan(
                intent=intent,
                question="franchigia cristalli",
                policy_number=number,
                needs_policy=needs,
                subject=subject,
            ),
            Draft(answerable=True, answer=answer, source_ids=ids or ["gestionale:VA-2025-001101"]),
        ]
    )
    monkeypatch.setattr(f, "completion", mock)
    return mock


def test_personale_non_richiede_embedding_e_cita_gestionale(monkeypatch):
    mock = planner(monkeypatch)
    retriever = Mock()
    out = f.answer_frontoffice(Settings(), retriever, body())
    assert out["modalita"] == "gestionale" and "633,80" in out["testo"]
    assert "Gestionale" in out["citazioni"][0]
    retriever.search.assert_not_called()
    payload = mock.call_args.args[2]
    assert any("633,80" in s["text"] and "24/11/2026" in s["text"] for s in payload["sources"])


@pytest.mark.parametrize(
    "question", ["Mostra VA-2026-002201", "Mostra il cliente cli-02", "Stato SIN-2026-999999"]
)
def test_identificativi_altrui_bloccati_prima_llm(monkeypatch, question):
    mock = planner(monkeypatch)
    out = f.answer_frontoffice(Settings(), Mock(), body(question))
    assert out["modalita"] == "accesso_negato"
    mock.assert_not_called()


def test_ospite_chiede_login_e_non_riceve_contesto(monkeypatch):
    mock = planner(monkeypatch)
    out = f.answer_frontoffice(Settings(), Mock(), body("Le mie polizze", status="ospite"))
    assert out["accesso"] and "Accedi" in out["testo"]
    assert mock.call_count == 1 and mock.call_args.args[2]["catalogue"] == []


def test_richiesta_per_altra_persona_non_usa_dati_del_chiamante(monkeypatch):
    mock = planner(monkeypatch, subject="other")
    assert (
        f.answer_frontoffice(Settings(), Mock(), body("Mostra le polizze di un altro cliente"))[
            "modalita"
        ]
        == "accesso_negato"
    )
    assert mock.call_count == 1


def test_mista_filtra_nome_prodotto_edizione_e_richiede_due_fonti(monkeypatch):
    planner(
        monkeypatch,
        intent="mixed",
        ids=["gestionale:VA-2025-001101", "doc-1"],
        answer="La polizza risulta attiva. Le condizioni prevedono una franchigia.",
    )
    retriever = Mock()
    retriever.search.return_value = {
        "build_id": "build",
        "hits": [
            {
                "id": "doc-1",
                "text": "È prevista una franchigia.",
                "context": "Cristalli",
                "similarity": 0.9,
                "citation": "[Condizioni](/documenti/auto/condizioni)",
            }
        ],
    }
    out = f.answer_frontoffice(Settings(), retriever, body("La mia polizza copre i cristalli?"))
    filters = retriever.search.call_args.args[1]
    assert filters.product == "Velaria Auto" and filters.edition == "07/2025"
    assert out["modalita"] == "gestionale_documenti" and len(out["citazioni"]) == 2
    planner(
        monkeypatch,
        intent="mixed",
        ids=["gestionale:VA-2025-001101"],
        answer="La polizza risulta attiva.",
    )
    with pytest.raises(ValueError, match="entrambe"):
        f.answer_frontoffice(Settings(), retriever, body("La mia polizza copre i cristalli?"))


def test_edizione_mancante_o_polizza_ambigua_chiedono_chiarimento(monkeypatch):
    data = context()
    data["polizze"][0]["edizione"] = None
    mock = planner(monkeypatch, intent="mixed")
    retriever = Mock()
    assert "edizione" in f.answer_frontoffice(Settings(), retriever, body(data=data))["testo"]
    assert mock.call_count == 1
    data = context()
    data["polizze"].append(copy.deepcopy(data["polizze"][0]))
    data["polizze"][1]["numero"] = "VA-2026-002201"
    planner(monkeypatch, needs=True)
    assert "quale polizza" in f.answer_frontoffice(Settings(), retriever, body(data=data))["testo"]
    retriever.search.assert_not_called()


def test_fonti_inventate_e_importi_non_supportati_bloccati(monkeypatch):
    planner(monkeypatch, answer="Il premio è 999 euro.")
    with pytest.raises(ValueError, match="numeri"):
        f.answer_frontoffice(Settings(), Mock(), body())
    planner(monkeypatch, ids=["gestionale:altrui"])
    with pytest.raises(ValueError, match="fonti"):
        f.answer_frontoffice(Settings(), Mock(), body())


def test_domanda_pubblica_non_passata_con_dati_personali(monkeypatch):
    mock = planner(monkeypatch, intent="public", answer="È prevista una franchigia.", ids=["faq-1"])
    retriever = Mock()
    retriever.search.return_value = {
        "build_id": "build",
        "hits": [
            {
                "id": "faq-1",
                "text": "È prevista una franchigia.",
                "context": "Definizioni",
                "similarity": 0.9,
                "citation": "[FAQ](/faq/1)",
            }
        ],
    }
    out = f.answer_frontoffice(
        Settings(), retriever, body("Cos’è una franchigia?", status="ospite")
    )
    assert out["modalita"] == "documenti"
    assert "gestionale:" not in str(mock.call_args.args[2]["sources"])


@pytest.mark.asyncio
async def test_endpoint_interno_protetto_e_pubblico_non_accetta_contesto(monkeypatch):
    app = create_app(Settings(internal_token=TOKEN), Mock())
    monkeypatch.setattr(
        "velaria_rag.api.answer_frontoffice", lambda *a: f.result("Risposta verificata")
    )
    payload = body().model_dump(mode="json")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://rag"
    ) as client:
        assert (await client.post("/turno/frontoffice", json=payload)).status_code == 401
        assert (
            await client.post(
                "/turno/frontoffice", json=payload, headers={"Authorization": "Bearer sbagliato"}
            )
        ).status_code == 401
        response = await client.post(
            "/turno/frontoffice", json=payload, headers={"Authorization": "Bearer " + TOKEN}
        )
        assert (
            "event: risposta" in response.text and response.headers["cache-control"] == "no-store"
        )
        assert (
            await client.post("/turno", json={"messaggio": "Ciao", "contesto": context()})
        ).status_code == 422


@pytest.mark.parametrize("status", ["non_associato", "indisponibile"])
def test_dati_non_disponibili_non_diventano_fonti_inventate(monkeypatch, status):
    mock = planner(monkeypatch)
    assert (
        f.answer_frontoffice(Settings(), Mock(), body(status=status))["modalita"]
        == "gestionale_non_disponibile"
    )
    assert mock.call_count == 1
