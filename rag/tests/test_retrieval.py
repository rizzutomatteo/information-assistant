import pytest

from velaria_rag.config import Settings
from velaria_rag.database import vector_literal
from velaria_rag.generation import Draft, answer, validate_draft
from velaria_rag.retrieval import fuse


def hit(key, kind="faq", similarity=0.9, **metadata):
    return {
        "id": key,
        "source_id": "faq:" + key,
        "kind": kind,
        "text": "Il limite è 500 euro.",
        "context": "Auto",
        "url": "/faq/" + key,
        "citation": f"[Fonte](/faq/{key})",
        "metadata": metadata,
        "channel_score": similarity,
        "similarity": similarity,
    }


def test_fusion_groups_representations_and_near_duplicate_faqs():
    result = fuse(
        {
            "question": [hit("a", duplicate_group="same"), hit("b", duplicate_group="same")],
            "content": [hit("a", duplicate_group="same")],
            "text": [hit("doc", "cga")],
        },
        8,
    )
    assert len(result) == 2
    assert result[0]["channels"] == ["question", "content"]
    assert result[0]["score"] == pytest.approx(1 / 61)


def test_generator_rejects_unknown_sources_and_unsupported_numbers():
    with pytest.raises(ValueError, match="fonti recuperate"):
        validate_draft(Draft(answerable=True, answer="Testo", source_ids=["missing"]), [hit("a")])
    with pytest.raises(ValueError, match="numeri assenti"):
        validate_draft(
            Draft(answerable=True, answer="Il limite è 900 euro.", source_ids=["a"]), [hit("a")]
        )
    assert validate_draft(
        Draft(answerable=True, answer="Il limite è 500 euro.", source_ids=["a"]), [hit("a")]
    )


def test_no_source_or_low_similarity_abstains():
    result = answer(Settings(), "Domanda", [hit("a", similarity=0.1)])
    assert result["modalita"] == "nessuna_fonte"
    assert result["citazioni"] == []


def test_extracts_original_source_without_llm_key():
    result = answer(Settings(), "Domanda", [hit("a")])
    assert result["modalita"] == "estrattiva"
    assert hit("a")["text"] in result["testo"]


def test_vector_validation():
    with pytest.raises(ValueError):
        vector_literal([float("nan")] * 1024)
