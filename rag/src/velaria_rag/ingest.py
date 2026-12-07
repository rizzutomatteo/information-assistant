import json
import logging
from collections import Counter
from dataclasses import asdict
from pathlib import Path

from .chunking import VERSION, QwenTokenizer, chunk_document, chunk_faq
from .config import Settings
from .database import Database, manifest_hash
from .embedding import Embeddings
from .sources import load_sources
from .types import digest

log = logging.getLogger(__name__)


def prepare(
    settings: Settings, tokenizer=None, faqs_only=False, document_limit=None, source_paths=None
):
    tokenizer = tokenizer or QwenTokenizer(settings.tokenizer_model, settings.tokenizer_revision)
    sources, texts = load_sources(settings.documents, settings.overrides)
    documents = [s for s in sources if s.kind != "faq"]
    if faqs_only:
        documents = []
    elif document_limit is not None:
        documents = documents[:document_limit]
    elif source_paths:
        available = {s.path for s in documents}
        if missing := set(source_paths) - available:
            raise ValueError(f"Fonti non trovate: {sorted(missing)}")
        documents = [s for s in documents if s.path in source_paths]
    selected_ids = {s.id for s in documents}
    sources = [s for s in sources if s.kind == "faq" or s.id in selected_ids]
    passages, parents, report = [], [], []
    for source in sources:
        if source.kind == "faq":
            current = [chunk_faq(source, texts[source.id], tokenizer)]
            omitted = []
        else:
            try:
                current, logical, omitted = chunk_document(
                    source,
                    texts[source.id],
                    tokenizer,
                    settings.max_tokens,
                )
            except ValueError as error:
                raise ValueError(f"{source.path}: {error}") from error
            parents.extend(logical)
        if not current:
            raise ValueError(f"Fonte senza passaggi: {source.path}")
        passages.extend(current)
        report.append(
            {
                "source": source.id,
                "kind": source.kind,
                "chunks": len(current),
                "tokens": [p.metadata["tokens"] for p in current],
                "excluded": omitted,
                "table_overflow": sum(bool(p.metadata.get("table_overflow")) for p in current),
                "warnings": [
                    name for name in ("products", "edition") if not source.metadata.get(name)
                ],
            }
        )
    manifest = {
        "chunker": VERSION,
        "implementation_hash": digest(
            "".join(
                Path(__file__).with_name(name).read_text(encoding="utf-8")
                for name in ("chunking.py", "sources.py")
            )
        ),
        "max_tokens": settings.max_tokens,
        "tokenizer": settings.tokenizer_model,
        "tokenizer_revision": tokenizer.revision,
        "sources": [asdict(s) for s in sources],
        "counts": {
            "sources": len(sources),
            "documents": len(documents),
            "faq": sum(s.kind == "faq" for s in sources),
            "passages": len(passages),
            "representations": sum(len(p.representations) for p in passages),
            "by_type": dict(Counter(p.kind for p in passages)),
        },
        "scope": "faq"
        if faqs_only
        else "sample"
        if (document_limit is not None or source_paths)
        else "full",
    }
    output = settings.output / "preparazioni" / manifest_hash(manifest)[:16]
    output.mkdir(parents=True, exist_ok=True)
    outputs = {
        "manifest.json": manifest,
        "report.json": report,
    }
    for name, content in outputs.items():
        (output / name).write_text(
            json.dumps(content, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    for name, records in (
        ("chunks.jsonl", [p.record() for p in passages]),
        ("parents.jsonl", parents),
    ):
        (output / name).write_text(
            "".join(json.dumps(p, ensure_ascii=False) + "\n" for p in records),
            encoding="utf-8",
        )
    log.info("Preparazione completata: %s; artefatti: %s", manifest["counts"], output)
    return manifest, sources, parents, passages


def index(settings: Settings, bundle, embeddings=None, database=None):
    embeddings = embeddings or Embeddings(settings)
    database = database or Database(settings.database)
    manifest, sources, parents, passages = bundle
    model_id = embeddings.identity()
    manifest = {**manifest, "embedding_model": settings.embedding_model, "model_id": model_id}
    build_id = manifest_hash(manifest)
    database.initialize()
    database.begin_build(build_id, manifest)
    database.save_sources(build_id, sources, parents)
    representations = {digest(r["text"]): r["text"] for p in passages for r in p.representations}
    done = database.cached(model_id, list(representations))
    pending = [(h, text) for h, text in representations.items() if h not in done]
    log.info("Build %s: %s testi in cache, %s da calcolare", build_id[:12], len(done), len(pending))
    for start in range(0, len(pending), settings.batch_size):
        batch = pending[start : start + settings.batch_size]
        vectors = embeddings.encode([text for _, text in batch])
        database.save_vectors(model_id, [h for h, _ in batch], vectors)
        log.info("Embedding %s/%s", min(start + len(batch), len(pending)), len(pending))
    # I passaggi diventano visibili insieme: le query usano soltanto la build attiva.
    database.save_passages(build_id, passages, model_id)
    database.activate(build_id, len(passages), sum(len(p.representations) for p in passages))
    log.info("Build attivata: %s", build_id)
    embeddings.close()
    return {"build_id": build_id, **manifest["counts"]}
