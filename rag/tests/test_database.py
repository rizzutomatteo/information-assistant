import os
import uuid

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo

from velaria_rag.config import Settings
from velaria_rag.database import Database
from velaria_rag.ingest import index
from velaria_rag.retrieval import Filters, Retriever
from velaria_rag.types import Passage, Source


@pytest.fixture
def database():
    base = os.environ.get("RAG_TEST_DATABASE")
    if not base:
        pytest.skip("RAG_TEST_DATABASE richiesto per i test PostgreSQL/pgvector")
    name = "rag_test_" + uuid.uuid4().hex[:12]
    with psycopg.connect(base, autocommit=True) as connection:
        connection.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    db = Database(make_conninfo(base, dbname=name))
    try:
        yield db
    finally:
        with psycopg.connect(base, autocommit=True) as connection:
            connection.execute(
                sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name))
            )


class FakeEmbeddings:
    def __init__(self):
        self.calls = 0

    def identity(self):
        return "test-model"

    def encode(self, texts):
        self.calls += len(texts)
        return [[1.0] + [0.0] * 1023 for _ in texts]

    def query(self, question):
        return [1.0] + [0.0] * 1023

    def close(self):
        pass


def bundle():
    sources, passages = [], []
    for i, (product, edition) in enumerate(
        [
            ("Velaria Auto", "2024"),
            ("Velaria Auto", "2026"),
            ("Velaria Moto", "2024"),
        ]
    ):
        meta = {"products": [product], "edition": edition, "area": "auto_e_altri_veicoli"}
        sources.append(Source(str(i), "cga", product, "test.md", str(i), meta))
        passages.append(
            Passage(
                str(i),
                str(i),
                str(i),
                "cga",
                "Franchigia per grandine.",
                product,
                "/documenti/test#pagina-1",
                meta,
                [{"kind": "document", "text": f"Franchigia {i}"}],
            )
        )
    return {"counts": {"passages": 3}}, sources, [], passages


def test_pgvector_hybrid_filters_and_resumable_cache(database):
    embeddings = FakeEmbeddings()
    first = index(Settings(), bundle(), embeddings, database)
    second = index(Settings(), bundle(), embeddings, database)
    assert first["build_id"] == second["build_id"]
    assert embeddings.calls == 3
    retriever = Retriever(Settings(), database, embeddings)
    for mode in ("text", "vector", "hybrid"):
        result = retriever.search(
            "Franchigia grandine",
            Filters(
                product="Velaria Auto",
                edition="2024",
            ),
            mode=mode,
        )
        assert [h["id"] for h in result["hits"]] == ["0"]


def test_incomplete_build_does_not_replace_active(database):
    index(Settings(), bundle(), FakeEmbeddings(), database)
    previous = database.active()["id"]
    database.begin_build("incomplete", {})
    with pytest.raises(ValueError, match="incompleta"):
        database.activate("incomplete", 3, 3)
    assert database.active()["id"] == previous


def test_candidate_export_preserves_results_and_filters(database):
    embeddings = FakeEmbeddings()
    index(Settings(), bundle(), embeddings, database)
    retriever = Retriever(Settings(), database, embeddings)
    filters = Filters(product="Velaria Auto", edition="2024")
    baseline = retriever.search("Franchigia", filters, limit=1)
    exported = retriever.search("Franchigia", filters, limit=1, include_candidates=True)
    assert baseline["hits"] == exported["hits"]
    assert "candidates" not in baseline
    assert set(exported["candidates"]) == {"question", "content", "text"}
    candidates = [row for rows in exported["candidates"].values() for row in rows]
    assert candidates
    assert {row["id"] for row in candidates} == {"0"}
    assert all("search_text" not in row for row in candidates)
    assert all(row["metadata"]["edition"] == "2024" for row in candidates)
