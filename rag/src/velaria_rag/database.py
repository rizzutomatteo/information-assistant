import json
import math

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

SCHEMA = """
CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public;
CREATE SCHEMA IF NOT EXISTS kb;
CREATE TABLE IF NOT EXISTS kb.builds (
    id text PRIMARY KEY, manifest jsonb NOT NULL,
    status text NOT NULL DEFAULT 'building' CHECK (status IN ('building', 'ready')),
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS kb.sources (
    build_id text REFERENCES kb.builds(id), id text, kind text NOT NULL,
    title text NOT NULL, path text NOT NULL, content_hash text NOT NULL, metadata jsonb NOT NULL,
    PRIMARY KEY (build_id, id)
);
CREATE TABLE IF NOT EXISTS kb.parents (
    build_id text, id text, source_id text NOT NULL, title text NOT NULL, text text NOT NULL,
    metadata jsonb NOT NULL,
    PRIMARY KEY (build_id, id),
    FOREIGN KEY (build_id, source_id) REFERENCES kb.sources(build_id, id)
);
CREATE TABLE IF NOT EXISTS kb.passages (
    build_id text, id text, source_id text NOT NULL, parent_id text NOT NULL,
    kind text NOT NULL, text text NOT NULL, context text NOT NULL, url text NOT NULL,
    metadata jsonb NOT NULL,
    search_text tsvector GENERATED ALWAYS AS (
        setweight(to_tsvector('italian', context), 'A') ||
        setweight(to_tsvector('italian', text), 'B')
    ) STORED,
    PRIMARY KEY (build_id, id),
    FOREIGN KEY (build_id, source_id) REFERENCES kb.sources(build_id, id)
);
CREATE INDEX IF NOT EXISTS kb_passages_text ON kb.passages USING gin(search_text);
CREATE INDEX IF NOT EXISTS kb_passages_metadata ON kb.passages USING gin(metadata);
CREATE TABLE IF NOT EXISTS kb.embedding_cache (
    model_id text, text_hash text, embedding public.vector(1024) NOT NULL,
    PRIMARY KEY (model_id, text_hash)
);
CREATE TABLE IF NOT EXISTS kb.representations (
    build_id text, passage_id text, kind text, model_id text, text_hash text,
    PRIMARY KEY (build_id, passage_id, kind),
    FOREIGN KEY (build_id, passage_id) REFERENCES kb.passages(build_id, id),
    FOREIGN KEY (model_id, text_hash) REFERENCES kb.embedding_cache(model_id, text_hash)
);
CREATE TABLE IF NOT EXISTS kb.state (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    build_id text NOT NULL REFERENCES kb.builds(id)
);
"""


def vector_literal(vector):
    if len(vector) != 1024 or not all(math.isfinite(x) for x in vector):
        raise ValueError("Vettore di ricerca non valido")
    return "[" + ",".join(str(float(x)) for x in vector) + "]"


class Database:
    def __init__(self, dsn: str):
        self.dsn = dsn

    def connect(self):
        return psycopg.connect(self.dsn, row_factory=dict_row)

    def initialize(self):
        with self.connect() as connection:
            connection.execute("SELECT pg_advisory_xact_lock(815630421)")
            connection.execute(SCHEMA)

    def active(self):
        with self.connect() as connection:
            row = connection.execute(
                "SELECT b.* FROM kb.builds b JOIN kb.state s ON s.build_id=b.id"
                " WHERE b.status='ready'"
            ).fetchone()
        if not row:
            raise RuntimeError("Knowledge base vuota: eseguire prima l'indicizzazione")
        return row

    def begin_build(self, build_id: str, manifest: dict):
        with self.connect() as connection:
            connection.execute(
                "INSERT INTO kb.builds(id, manifest) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                (build_id, Jsonb(manifest)),
            )

    def save_sources(self, build_id, sources, parents):
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.executemany(
                    "INSERT INTO kb.sources VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                    [
                        (build_id, s.id, s.kind, s.title, s.path, s.content_hash, Jsonb(s.metadata))
                        for s in sources
                    ],
                )
                cursor.executemany(
                    "INSERT INTO kb.parents VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                    [
                        (
                            build_id,
                            p["id"],
                            p["source_id"],
                            p["title"],
                            p["text"],
                            Jsonb({k: v for k, v in p.items() if k not in {"id", "text", "title"}}),
                        )
                        for p in parents
                    ],
                )

    def cached(self, model_id: str, hashes: list[str]) -> set[str]:
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT text_hash FROM kb.embedding_cache WHERE model_id=%s AND text_hash=ANY(%s)",
                (model_id, hashes),
            ).fetchall()
        return {row["text_hash"] for row in rows}

    def save_vectors(self, model_id, hashes, vectors):
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.executemany(
                    "INSERT INTO kb.embedding_cache VALUES (%s,%s,%s::public.vector)"
                    " ON CONFLICT DO NOTHING",
                    [
                        (model_id, h, vector_literal(v))
                        for h, v in zip(hashes, vectors, strict=True)
                    ],
                )

    def save_passages(self, build_id, passages, model_id):
        from .types import digest

        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.executemany(
                    "INSERT INTO kb.passages"
                    " (build_id,id,source_id,parent_id,kind,text,context,url,metadata)"
                    " VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                    [
                        (
                            build_id,
                            p.id,
                            p.source_id,
                            p.parent_id,
                            p.kind,
                            p.text,
                            p.context,
                            p.url,
                            Jsonb(p.metadata),
                        )
                        for p in passages
                    ],
                )
                cursor.executemany(
                    "INSERT INTO kb.representations VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                    [
                        (build_id, p.id, r["kind"], model_id, digest(r["text"]))
                        for p in passages
                        for r in p.representations
                    ],
                )

    def activate(self, build_id, expected_passages, expected_representations):
        with self.connect() as connection:
            row = connection.execute(
                "SELECT (SELECT count(*) FROM kb.passages WHERE build_id=%s) AS passages,"
                " (SELECT count(*) FROM kb.representations WHERE build_id=%s) AS representations",
                (build_id, build_id),
            ).fetchone()
            if (row["passages"], row["representations"]) != (
                expected_passages,
                expected_representations,
            ):
                raise ValueError("Build incompleta: il puntatore attivo rimane invariato")
            connection.execute("UPDATE kb.builds SET status='ready' WHERE id=%s", (build_id,))
            connection.execute(
                "INSERT INTO kb.state VALUES (true,%s)"
                " ON CONFLICT (singleton) DO UPDATE SET build_id=EXCLUDED.build_id",
                (build_id,),
            )

    def export_status(self):
        active = self.active()
        return {"build_id": active["id"], **active["manifest"]}


def manifest_hash(manifest):
    from .types import digest

    return digest(json.dumps(manifest, ensure_ascii=False, sort_keys=True))
