import asyncio
import importlib.util
import json
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from velaria_rag.config import Settings
from velaria_rag.golden import (
    benchmark,
    filter_exclusions,
    filters_for,
    heading_references,
    normalize,
    ragas_sample,
    references,
    rescore,
    score_hits,
    select_cases,
)
from velaria_rag.ragas_eval import evaluate_contexts
from velaria_rag.sources import load_sources

QUOTE = "La garanzia copre i danni da grandine."


def case(**changes):
    return {
        "id": "gs-001",
        "domanda": "Sono coperto per grandine?",
        "split": "sviluppo",
        "intento": "prodotto",
        "esito_atteso": "risposta",
        "stato": "bozza",
        "area": "auto_e_altri_veicoli",
        "tipo": "copertura",
        "prodotto": "Velaria Auto",
        "edizione": "07/2026",
        "risposta_attesa": QUOTE,
        "fonti_attese": [{"file": "auto_e_altri_veicoli/test.md", "citazione": QUOTE, "pagina": 1}],
        **changes,
    }


def hit(text=QUOTE, **changes):
    return {
        "id": "chunk-1",
        "source_id": "doc:auto_e_altri_veicoli/test.md",
        "parent_id": "art-1",
        "text": text,
        "context": "Auto, copertura",
        "kind": "cga",
        "similarity": 0.8,
        "metadata": {"part": 1, "page_start": 1, "page_end": 1},
        **changes,
    }


def test_evidence_needs_quote_source_and_page_not_just_document():
    for wrong in (
        hit("Il documento contiene anche molte altre clausole."),
        hit(source_id="doc:altra-edizione.md"),
        hit(metadata={"page_start": 2, "page_end": 2}),
    ):
        metrics, _ = score_hits(case(), [wrong])
        assert metrics["evidence_recall_at_8"] == 0
    metrics, _ = score_hits(case(), [hit("Altra clausola"), hit()])
    assert metrics["source_recall_at_8"] == 1
    assert metrics["hit_at_1"] == 0
    assert metrics["hit_at_3"] == 1
    assert metrics["mrr_at_8"] == 0.5


def test_quote_normalization_and_consecutive_chunks():
    first = hit("La **garanzia** copre")
    second = hit(
        "i danni da grandine.", id="chunk-2", metadata={"part": 2, "page_start": 1, "page_end": 2}
    )
    metrics, evidence = score_hits(case(), [second, first])
    assert metrics["evidence_recall_at_1"] == 0
    assert metrics["evidence_recall_at_3"] == 1
    assert evidence[0]["hit_ids"] == ["chunk-1", "chunk-2"]
    second["metadata"]["part"] = 3
    assert score_hits(case(), [first, second])[0]["evidence_recall_at_8"] == 0
    second["metadata"]["part"] = 2
    second["parent_id"] = "altro-articolo"
    assert score_hits(case(), [first, second])[0]["evidence_recall_at_8"] == 0
    assert normalize("L’assicurato\n**paga** 10%.") == "l'assicurato paga 10%."


def test_heading_requires_original_source_page_and_actual_payload():
    value = case()
    source_id = "doc:auto_e_altri_veicoli/test.md"
    texts = {source_id: "<!-- pagina 1 -->\n# " + QUOTE + "\nDettagli della copertura."}
    verified = heading_references([value], texts)
    passage = hit(
        "Dettagli della copertura.",
        context="Prodotto\n" + QUOTE,
        metadata={"section_path": [QUOTE], "page_start": 1, "page_end": 1},
    )
    metrics, evidence = score_hits(value, [passage], verified)
    assert metrics["hit_at_1"] == 1
    assert evidence[0]["match_field"] == "source_heading"
    # Il solo contesto o un prefisso generato non costituiscono prova di un'intestazione originale.
    assert score_hits(value, [passage])[0]["hit_at_1"] == 0
    no_heading = heading_references([value], {source_id: QUOTE})
    assert score_hits(value, [passage], no_heading)[0]["hit_at_1"] == 0
    wrong_page = heading_references([value], {source_id: "<!-- pagina 2 -->\n# " + QUOTE})
    assert score_hits(value, [passage], wrong_page)[0]["hit_at_1"] == 0
    passage["metadata"]["section_path"] = ["Altro argomento"]
    assert score_hits(value, [passage], verified)[0]["hit_at_1"] == 0


def test_multiple_evidence_and_linked_faq_not_double_counted():
    value = case(fonti_attese=[*case()["fonti_attese"], {"faq": "grandine"}, {"faq": "grandine"}])
    assert len(references(value)) == 2
    metrics, _ = score_hits(value, [hit()])
    assert metrics["evidence_recall_at_8"] == 0.5
    assert metrics["all_evidence_at_8"] == 0
    faq = hit(id="faq-chunk", source_id="faq:grandine", kind="faq")
    metrics, _ = score_hits(value, [hit(), faq])
    assert metrics["all_evidence_at_8"] == 1


def test_selection_preserves_test_and_personal_cases_and_negatives():
    negative = case(id="gs-002", esito_atteso="nessuna_fonte", fonti_attese=[])
    data = {
        "domande": [
            case(),
            negative,
            case(id="gs-003", split="test"),
            case(id="gs-004", intento="polizza"),
        ]
    }
    assert [c["id"] for c in select_cases(data)] == ["gs-001", "gs-002"]
    assert score_hits(negative, [hit()]) == (None, [])
    with pytest.raises(ValueError, match="Nessun caso"):
        select_cases(data, verified_only=True)
    with pytest.raises(ValueError, match="ID ripetuto"):
        select_cases({"domande": [case(), case()]})
    assert asdict(filters_for(case(), "none")) == {
        "area": None,
        "product": None,
        "edition": None,
        "kind": None,
    }
    assert filters_for(case(), "oracle").edition == "07/2026"


def test_oracle_filter_reports_excluded_faq_instead_of_hiding_missing_metadata():
    value = case(fonti_attese=[{"faq": "grandine"}])
    sources = {"faq:grandine": {"metadata": {"products": [], "edition": None}}}
    assert filter_exclusions(value, filters_for(value, "none"), sources) == []
    excluded = filter_exclusions(value, filters_for(value, "oracle"), sources)
    assert excluded[0]["fields"] == ["product", "edition"]


@pytest.fixture
def environment(tmp_path):
    documents = tmp_path / "documents"
    (documents / "auto_e_altri_veicoli").mkdir(parents=True)
    (documents / "auto_e_altri_veicoli/test.md").write_text("<!-- pagina 1 -->\n" + QUOTE)
    (documents / "faq.json").write_text('{"faq": []}')
    settings = Settings(
        documents=documents, output=tmp_path / "results", overrides=tmp_path / "overrides.json"
    )
    sources, _ = load_sources(documents, settings.overrides)
    active = {
        "id": "snapshot-1",
        "manifest": {
            "scope": "full",
            "sources": [asdict(s) for s in sources],
            "model_id": "test-model",
        },
    }
    retriever = SimpleNamespace(
        database=SimpleNamespace(active=lambda: active),
        close=lambda: None,
    )
    retriever.search = lambda *a, **k: {
        "build_id": "snapshot-1",
        "hits": [hit()],
        "timings_ms": {"embedding": 10.0, "search": 5.0, "total": 15.0},
    }
    golden = tmp_path / "golden.json"
    golden.write_text(
        json.dumps(
            {
                "versione": "0.3",
                "domande": [
                    case(),
                    case(id="gs-002", esito_atteso="nessuna_fonte", fonti_attese=[]),
                ],
            }
        )
    )
    return settings, retriever, golden


def test_benchmark_writes_durable_results_and_ragas_without_generated_response(environment):
    settings, retriever, golden = environment
    result = benchmark(settings, golden, retriever=retriever)
    folder = Path(result["output"])
    report = json.loads((folder / "report.json").read_text())
    assert report["status"] == "complete"
    assert report["queries_completed"] == 6
    assert report["draft_cases"] == 2
    assert (folder / "metrics.csv").exists()
    assert (folder / "README.md").exists()
    rows = [json.loads(line) for line in (folder / "results.jsonl").read_text().splitlines()]
    samples = [json.loads(line) for line in (folder / "ragas.jsonl").read_text().splitlines()]
    assert len(rows) == 6 and len(samples) == 3
    assert "response" not in samples[0]
    assert samples[0]["reference"] == QUOTE
    assert ragas_sample(rows[0])["retrieved_contexts"] == ["Auto, copertura\n\n" + QUOTE]
    assert (
        report["summary"]["hybrid"]["negative_diagnostics"]["with_similarity_above_threshold"] == 1
    )
    assert (
        report["summary"]["text"]["negative_diagnostics"]["with_similarity_above_threshold"] is None
    )


def test_stale_corpus_and_changed_build_are_not_reported_as_success(environment):
    settings, retriever, golden = environment
    original = retriever.search
    calls = []

    def changing(*args, **kwargs):
        calls.append(1)
        return {**original(), "build_id": "changed" if len(calls) > 3 else "snapshot-1"}

    retriever.search = changing
    with pytest.raises(RuntimeError, match="Build cambiata"):
        benchmark(settings, golden, retriever=retriever)
    report_file = next(settings.output.rglob("report.json"))
    assert json.loads(report_file.read_text())["status"] == "failed"
    (settings.documents / "auto_e_altri_veicoli/test.md").write_text("Modificato")
    with pytest.raises(ValueError, match="reindicizzare"):
        benchmark(settings, golden, retriever=retriever)


def test_offline_rescore_preserves_original_hits_and_timings(environment, monkeypatch):
    settings, retriever, golden = environment
    original = Path(benchmark(settings, golden, retriever=retriever)["output"])
    before = (original / "results.jsonl").read_bytes()

    def forbidden(*args, **kwargs):
        raise AssertionError("La rivalutazione non deve creare un retriever")

    monkeypatch.setattr("velaria_rag.golden.Retriever", forbidden)
    output = Path(rescore(settings, original, golden)["output"])
    old_rows = [json.loads(r) for r in before.decode().splitlines()]
    new_rows = [json.loads(r) for r in (output / "results.jsonl").read_text().splitlines()]
    assert (original / "results.jsonl").read_bytes() == before
    assert [r["hits"] for r in old_rows] == [r["hits"] for r in new_rows]
    assert [r["timings_ms"] for r in old_rows] == [r["timings_ms"] for r in new_rows]
    report = json.loads((output / "report.json").read_text())
    assert report["source_run"] == str(original)
    assert report["version"] == "golden-retrieval-v2"
    assert report["queries_completed"] == 6
    data = json.loads(golden.read_text())
    data["versione"] = "changed"
    golden.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="golden è cambiato"):
        rescore(settings, original, golden)


def test_rescore_rejects_missing_or_duplicate_queries(environment):
    settings, retriever, golden = environment
    original = Path(benchmark(settings, golden, retriever=retriever)["output"])
    file = original / "results.jsonl"
    lines = file.read_text().splitlines()
    file.write_text("\n".join(lines[:-1]) + "\n")
    with pytest.raises(ValueError, match="incompleti o duplicati"):
        rescore(settings, original, golden)


def test_ragas_uses_only_question_reference_and_retrieved_contexts(environment, monkeypatch):
    settings, retriever, golden = environment
    folder = Path(benchmark(settings, golden, retriever=retriever)["output"])
    for key in ("RAG_EVAL_LLM_KEY", "RAG_EVAL_LLM_URL", "RAG_EVAL_LLM_MODEL"):
        monkeypatch.delenv(key, raising=False)
    with pytest.raises(ValueError, match="Configurare il giudice"):
        evaluate_contexts(folder)
    calls = []

    class Scorer:
        async def ascore(self, **kwargs):
            assert set(kwargs) == {"user_input", "reference", "retrieved_contexts"}
            calls.append(kwargs)
            return SimpleNamespace(value=0.75)

    result = evaluate_contexts(folder, scorers={"context_recall": Scorer()})
    assert len(calls) == 3
    assert result["generated_answers"] is False
    assert result["summary"]["hybrid"]["context_recall"] == 0.75


def test_real_ragas_collections_with_mocked_judge_transport(environment, monkeypatch):
    if importlib.util.find_spec("ragas") is None:
        pytest.skip("Ragas disponibile nello stage evaluation")
    monkeypatch.setenv("RAGAS_DO_NOT_TRACK", "true")
    from openai import AsyncOpenAI
    from ragas.llms import llm_factory
    from ragas.metrics.collections import ContextPrecision, ContextRecall

    settings, retriever, golden = environment
    folder = Path(benchmark(settings, golden, retriever=retriever)["output"])
    requests = []

    def judge(request):
        body = json.loads(request.content)
        requests.append(body)
        if "classifications" in json.dumps(body):
            content = {
                "classifications": [
                    {
                        "statement": QUOTE,
                        "reason": "Presente nel contesto",
                        "attributed": 1,
                    }
                ]
            }
        else:
            content = {"reason": "Il contesto contiene il riferimento", "verdict": 1}
        if body.get("tools"):
            name = body["tools"][0]["function"]["name"]
            message = {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call-test",
                        "type": "function",
                        "function": {"name": name, "arguments": json.dumps(content)},
                    }
                ],
            }
            finish = "tool_calls"
        else:
            message = {"role": "assistant", "content": json.dumps(content)}
            finish = "stop"
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-test",
                "object": "chat.completion",
                "created": 0,
                "model": "judge-contract",
                "choices": [
                    {"index": 0, "message": message, "finish_reason": finish},
                ],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
            },
        )

    client = AsyncOpenAI(
        api_key="test-key",
        base_url="http://judge.invalid/v1",
        max_retries=0,
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(judge)),
    )
    try:
        llm = llm_factory("judge-contract", client=client, temperature=0)
        result = evaluate_contexts(
            folder,
            scorers={
                "context_precision": ContextPrecision(llm=llm),
                "context_recall": ContextRecall(llm=llm),
            },
        )
    finally:
        asyncio.run(client.close())
    assert len(requests) == 6
    assert result["summary"]["hybrid"]["context_precision"] == pytest.approx(1.0)
    assert result["summary"]["hybrid"]["context_recall"] == pytest.approx(1.0)
