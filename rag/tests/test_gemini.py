import json
import os

import httpx
import pytest

from velaria_rag import generation
from velaria_rag.config import Settings


@pytest.fixture(autouse=True)
def ambiente_pulito(monkeypatch):
    for nome in list(os.environ):
        if nome.startswith("RAG_LLM_") or nome in ("GEMINI_API_KEY", "GEMINI_MODELLO"):
            monkeypatch.delenv(nome)


def fonte():
    return {
        "id": "faq-1",
        "text": "La franchigia è 500 euro.",
        "context": "Velaria Auto",
        "similarity": 0.9,
        "citation": "[Fonte](/faq/faq-1)",
    }


def test_default_gemini_senza_chiave():
    impostazioni = Settings.from_env()
    assert impostazioni.llm_url == "https://generativelanguage.googleapis.com/v1beta/openai"
    assert impostazioni.llm_model == "gemini-3.5-flash-lite"
    assert impostazioni.fallback_model == "gemini-3.1-flash-lite"
    assert impostazioni.llm_key == ""


def test_chiave_e_modello_condivisi_con_backoffice(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "chiave-unit-test")
    monkeypatch.setenv("GEMINI_MODELLO", "gemini-configurato")
    monkeypatch.setenv("RAG_LLM_KEY", "")
    monkeypatch.setenv("RAG_LLM_MODEL", "")
    monkeypatch.setenv("RAG_LLM_URL", "")
    impostazioni = Settings.from_env()
    assert impostazioni.llm_key == "chiave-unit-test"
    assert impostazioni.llm_model == "gemini-configurato"
    assert impostazioni.llm_url == Settings().llm_url


def test_override_del_rag_ha_precedenza(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "chiave-condivisa")
    monkeypatch.setenv("GEMINI_MODELLO", "gemini-condiviso")
    monkeypatch.setenv("RAG_LLM_KEY", "chiave-specifica-rag")
    monkeypatch.setenv("RAG_LLM_MODEL", "gemini-specifico-rag")
    impostazioni = Settings.from_env()
    assert impostazioni.llm_key == "chiave-specifica-rag"
    assert impostazioni.llm_model == "gemini-specifico-rag"


def test_fallback_provider_personalizzato(monkeypatch):
    monkeypatch.setenv("RAG_LLM_URL", "https://example.test/v1")
    assert Settings.from_env().fallback_model == ""
    monkeypatch.setenv("RAG_LLM_FALLBACK_MODEL", "modello-secondario")
    assert Settings.from_env().fallback_model == "modello-secondario"


@pytest.mark.parametrize("valore", ["CHIAVE_FITTIZIA_DA_SOSTITUIRE", "PLACEHOLDER", ""])
def test_chiavi_fittizie_non_abilitano_chiamate_esterne(monkeypatch, valore):
    monkeypatch.setenv("GEMINI_API_KEY", valore)
    monkeypatch.setenv("RAG_LLM_KEY", valore)
    impostazioni = Settings.from_env()
    monkeypatch.setattr(
        generation.httpx, "Client", lambda **kw: pytest.fail("Chiamata esterna con segnaposto")
    )
    assert impostazioni.llm_key == ""
    assert (
        generation.answer(impostazioni, "Qual è la franchigia?", [fonte()])["modalita"]
        == "estrattiva"
    )


def test_segnaposto_rag_non_nasconde_la_chiave_gemini(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "chiave-unit-test")
    monkeypatch.setenv("RAG_LLM_KEY", "CHIAVE_LLM_FITTIZIA_DA_SOSTITUIRE")
    assert Settings.from_env().llm_key == "chiave-unit-test"


@pytest.mark.parametrize("valida", [True, False])
def test_contratto_http_gemini_e_validazione_fonti(monkeypatch, valida):
    monkeypatch.setenv("GEMINI_API_KEY", "chiave-unit-test")
    originale = httpx.Client
    richieste = []

    def rispondi(richiesta):
        richieste.append(richiesta)
        assert str(richiesta.url) == (
            "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
        )
        assert richiesta.headers["Authorization"] == "Bearer chiave-unit-test"
        corpo = json.loads(richiesta.content)
        assert corpo["model"] == "gemini-3.5-flash-lite"
        dati = json.loads(corpo["messages"][1]["content"])
        assert dati["sources"][0]["id"] == "faq-1"
        contenuto = {
            "answerable": True,
            "answer": "La franchigia è 500 euro.",
            "source_ids": ["faq-1" if valida else "fonte-inventata"],
        }
        return httpx.Response(
            200, json={"choices": [{"message": {"content": json.dumps(contenuto)}}]}
        )

    monkeypatch.setattr(
        generation.httpx,
        "Client",
        lambda **kw: originale(transport=httpx.MockTransport(rispondi), **kw),
    )
    if valida:
        risultato = generation.answer(Settings.from_env(), "Qual è la franchigia?", [fonte()])
        assert risultato["modalita"] == "generativa"
        assert risultato["citazioni"] == [fonte()["citation"]]
    else:
        with pytest.raises(ValueError, match="fonti recuperate"):
            generation.answer(Settings.from_env(), "Qual è la franchigia?", [fonte()])
    assert len(richieste) == 1


@pytest.mark.parametrize("status", [503, 429, 400, 401])
def test_tentativi_limitati_solo_sugli_errori_temporanei(monkeypatch, status):
    originale = httpx.Client
    requests = []

    def reply(request):
        requests.append(request)
        return httpx.Response(status)

    monkeypatch.setattr(
        generation.httpx,
        "Client",
        lambda **kw: originale(transport=httpx.MockTransport(reply), **kw),
    )
    monkeypatch.setattr(generation.time, "sleep", lambda delay: None)
    with pytest.raises(httpx.HTTPStatusError):
        generation.completion(Settings(llm_key="test"), "system", {}, generation.Draft)
    assert [json.loads(r.content)["model"] for r in requests] == (
        ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite"]
        if status in (429, 503)
        else ["gemini-3.5-flash-lite"]
    )


@pytest.mark.parametrize("failure", [503, 429, "timeout"])
def test_risposta_e_citazioni_dal_fallback(monkeypatch, failure):
    originale = httpx.Client
    richieste = []

    def rispondi(richiesta):
        richieste.append(json.loads(richiesta.content))
        if len(richieste) == 1:
            if failure == "timeout":
                raise httpx.ReadTimeout("timeout simulato", request=richiesta)
            return httpx.Response(failure)
        contenuto = {
            "answerable": True,
            "answer": "La franchigia è 500 euro.",
            "source_ids": ["faq-1"],
        }
        return httpx.Response(
            200, json={"choices": [{"message": {"content": json.dumps(contenuto)}}]}
        )

    monkeypatch.setattr(
        generation.httpx,
        "Client",
        lambda **kw: originale(transport=httpx.MockTransport(rispondi), **kw),
    )
    risultato = generation.answer(
        Settings(llm_key="test"), "Qual è la franchigia?", [fonte()]
    )
    assert [richiesta["model"] for richiesta in richieste] == [
        "gemini-3.5-flash-lite",
        "gemini-3.1-flash-lite",
    ]
    assert richieste[0]["messages"] == richieste[1]["messages"]
    assert risultato["modalita"] == "generativa"
    assert risultato["citazioni"] == [fonte()["citation"]]
