import copy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from velaria_rag.config import Settings
from velaria_rag.ranking import compare_ranking, rank_variants
from velaria_rag.retrieval import fuse
from velaria_rag.sources import load_sources


def channels():
    def row(key, source, body, score):
        return {
            "id": key,
            "source_id": source,
            "kind": "cga",
            "text": body,
            "context": "Auto",
            "url": "/documenti/test",
            "metadata": {
                "page_start": 1,
                "page_end": 1,
            },
            "channel_score": score,
        }

    expected = row(
        "expected",
        "doc:auto_e_altri_veicoli/test.md",
        "La garanzia copre i danni da grandine.",
        0.9,
    )
    noise = row("noise", "doc:other.md", "Altre disposizioni contrattuali.", 0.8)
    return {"question": [], "content": [expected, noise], "text": [noise]}


def test_variants_reuse_unchanged_candidates_and_can_change_ranking():
    pool = channels()
    original = copy.deepcopy(pool)
    variants = rank_variants(pool, [0, 0.25, 1])
    assert pool == original
    assert variants["hybrid_text_0"][0]["id"] == "expected"
    assert variants["hybrid_text_1"][0]["id"] == "noise"
    assert [h["id"] for h in variants["hybrid_text_0.25"]] == [h["id"] for h in fuse(pool, 8, 0.25)]


def test_ranking_records_one_query_per_case_and_separate_variants(tmp_path):
    from dataclasses import asdict

    root = tmp_path / "documents"
    (root / "auto_e_altri_veicoli").mkdir(parents=True)
    (root / "auto_e_altri_veicoli/test.md").write_text(
        "<!-- pagina 1 -->\nLa garanzia copre i danni da grandine."
    )
    (root / "faq.json").write_text('{"faq": []}')
    settings = Settings(documents=root, output=tmp_path / "output", overrides=tmp_path / "none")
    sources, _ = load_sources(root, settings.overrides)
    active = {"id": "build", "manifest": {"scope": "full", "sources": [asdict(s) for s in sources]}}
    case = {
        "id": "gs-001",
        "domanda": "Grandine?",
        "split": "sviluppo",
        "stato": "bozza",
        "intento": "prodotto",
        "area": "auto_e_altri_veicoli",
        "tipo": "copertura",
        "esito_atteso": "risposta",
        "fonti_attese": [
            {
                "file": "auto_e_altri_veicoli/test.md",
                "pagina": 1,
                "citazione": "La garanzia copre i danni da grandine.",
            }
        ],
    }
    golden = tmp_path / "golden.json"
    golden.write_text(json.dumps({"domande": [case]}))
    calls = []

    def search(*args, **kwargs):
        calls.append(kwargs)
        return {
            "build_id": "build",
            "hits": fuse(channels(), 8, 0.25),
            "candidates": channels(),
            "timings_ms": {"embedding": 10.0, "search": 5.0, "total": 15.0},
        }

    retriever = SimpleNamespace(
        database=SimpleNamespace(active=lambda: active), search=search, close=lambda: None
    )
    result = compare_ranking(settings, golden, weights=[0, 0.25, 1], retriever=retriever)
    report = json.loads((Path(result["output"]) / "report.json").read_text())
    assert len(calls) == 2  # warmup e una sola ricerca misurata
    assert report["status"] == "complete" and report["queries_completed"] == 1
    assert len(report["variants"]) == 5
    assert report["candidate_coverage"]["evidence_recall"] == 1
    assert report["variants"]["hybrid_text_0"]["metrics"]["hit_at_1"] == 1
    assert report["variants"]["hybrid_text_1"]["metrics"]["hit_at_1"] == 0
    assert "latency_ms" not in report["variants"]["vector"]


def test_invalid_experiment_parameters_fail_before_retrieval():
    with pytest.raises(ValueError):
        compare_ranking(Settings(), Path("unused"), weights=[float("nan")])
    with pytest.raises(ValueError):
        compare_ranking(Settings(), Path("unused"), candidates=2)
