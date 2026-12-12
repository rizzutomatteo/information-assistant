from dataclasses import dataclass
from time import perf_counter

from .config import Settings
from .database import Database, vector_literal
from .embedding import Embeddings

FILTERS = """
p.build_id=%(build)s
AND (%(area)s::text IS NULL OR p.metadata->>'area'=%(area)s)
AND (%(product)s::text IS NULL OR p.metadata->'products' ? %(product)s)
AND (%(edition)s::text IS NULL OR p.metadata->>'edition'=%(edition)s)
AND (%(kind)s::text IS NULL OR p.kind=%(kind)s)
"""


@dataclass
class Filters:
    area: str | None = None
    product: str | None = None
    edition: str | None = None
    kind: str | None = None


def fuse(channels: dict[str, list[dict]], limit: int, text_weight: float = 0.25):
    """RRF sulle posizioni; rappresentazioni e FAQ quasi duplicate occupano un solo posto."""
    results = {}
    for channel, rows in channels.items():
        seen = set()
        for rank, row in enumerate(rows, 1):
            group = row["metadata"].get("duplicate_group") if row["kind"] == "faq" else None
            key = group or row["id"]
            if key not in results:
                results[key] = {
                    **row,
                    "score": 0.0,
                    "channels": [],
                    "similarity": None,
                    "text_rank": None,
                    "contributions": {},
                }
            hit = results[key]
            if channel != "text":
                hit["similarity"] = max(hit["similarity"] or -1, float(row["channel_score"]))
            else:
                hit["text_rank"] = float(row["channel_score"])
            if key in seen:
                continue
            seen.add(key)
            branch = "text" if channel == "text" else "semantic"
            weight = text_weight if branch == "text" else 1.0
            hit["contributions"][branch] = max(
                hit["contributions"].get(branch, 0), weight / (60 + rank)
            )
            hit["score"] = sum(hit["contributions"].values())
            hit["channels"].append(channel)
    for hit in results.values():
        hit.pop("channel_score", None)
        hit.pop("contributions", None)
    return sorted(results.values(), key=lambda h: (-h["score"], h["id"]))[:limit]


class Retriever:
    def __init__(self, settings: Settings, database=None, embeddings=None):
        self.settings = settings
        self.database = database or Database(settings.database)
        self.embeddings = embeddings or Embeddings(settings)

    def close(self):
        self.embeddings.close()

    def search(
        self,
        question: str,
        filters: Filters | None = None,
        limit=None,
        mode="hybrid",
        *,
        include_candidates=False,
    ):
        started = perf_counter()
        embedding_ms = 0.0
        filters = filters or Filters()
        active = self.database.active()
        manifest = active["manifest"]
        params = {
            "build": active["id"],
            "area": filters.area,
            "product": filters.product,
            "edition": filters.edition,
            "kind": filters.kind,
            "question": question,
            "candidates": self.settings.candidates,
            "model": manifest["model_id"],
        }
        channels = {}
        if mode != "text":
            embedding_start = perf_counter()
            if self.embeddings.identity() != manifest["model_id"]:
                raise RuntimeError("Il modello è cambiato: reindicizzare prima di cercare")
            params["vector"] = vector_literal(self.embeddings.query(question))
            embedding_ms = (perf_counter() - embedding_start) * 1000
        search_started = perf_counter()
        with self.database.connect() as connection:
            if mode != "text":
                for name, kinds in (
                    ("question", ["question"]),
                    ("content", ["document", "question_answer"]),
                ):
                    params["representations"] = kinds
                    channels[name] = connection.execute(
                        "SELECT p.*, 1-(e.embedding <=> %(vector)s::public.vector) AS channel_score"
                        " FROM kb.passages p JOIN kb.representations r"
                        " ON r.build_id=p.build_id AND r.passage_id=p.id"
                        " JOIN kb.embedding_cache e ON e.model_id=r.model_id"
                        " AND e.text_hash=r.text_hash WHERE "
                        + FILTERS
                        + " AND r.model_id=%(model)s AND r.kind=ANY(%(representations)s)"
                        " ORDER BY e.embedding <=> %(vector)s::public.vector, p.id"
                        " LIMIT %(candidates)s",
                        params,
                    ).fetchall()
            if mode != "vector":
                channels["text"] = connection.execute(
                    "WITH q AS (SELECT regexp_replace(plainto_tsquery('italian',"
                    " %(question)s)::text, ' & ', ' | ', 'g')::tsquery AS query)"
                    " SELECT p.*, ts_rank_cd(p.search_text,q.query,1) AS channel_score"
                    " FROM kb.passages p CROSS JOIN q WHERE "
                    + FILTERS
                    + " AND p.search_text @@ q.query ORDER BY channel_score DESC,p.id"
                    " LIMIT %(candidates)s",
                    params,
                ).fetchall()
        hits = fuse(channels, limit or self.settings.top_k, self.settings.text_weight)
        for hit in hits:
            hit.pop("search_text", None)
            hit["citation"] = citation(hit)
        result = {
            "build_id": active["id"],
            "mode": mode,
            "hits": hits,
            "timings_ms": {
                "embedding": round(embedding_ms, 2),
                "search": round((perf_counter() - search_started) * 1000, 2),
                "total": round((perf_counter() - started) * 1000, 2),
            },
        }
        if include_candidates:
            result["candidates"] = {
                name: [{k: v for k, v in row.items() if k != "search_text"} for row in rows]
                for name, rows in channels.items()
            }
        return result


def citation(hit: dict):
    meta = hit["metadata"]
    title = (
        hit["text"].splitlines()[0]
        if hit["kind"] == "faq" or not hit["context"]
        else hit["context"].splitlines()[0]
    )
    if meta.get("edition"):
        title += f", ed. {meta['edition']}"
    if meta.get("article"):
        title += f", art. {meta['article']}"
    if meta.get("page_start"):
        title += f", p. {meta['page_start']}"
        if meta.get("page_end") != meta["page_start"]:
            title += f"–{meta['page_end']}"
    return f"[{title.replace('[', '').replace(']', '')}]({hit['url']})"
