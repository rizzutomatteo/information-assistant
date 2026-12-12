"""Confronta fusioni sullo stesso insieme di candidati, senza cambiare il servizio."""

import csv
import json
import logging
import math
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean
from uuid import uuid4

from .golden import (
    VERSION as MATCHER_VERSION,
)
from .golden import (
    heading_references,
    match_reference,
    percentile,
    references,
    score_hits,
    select_cases,
    summarize,
    validate_snapshot,
)
from .retrieval import Retriever, citation, fuse
from .types import digest

log = logging.getLogger(__name__)


def rank_variants(channels, weights):
    variants = {
        "text": fuse({"text": channels["text"]}, 8),
        "vector": fuse({k: channels[k] for k in ("question", "content")}, 8),
        **{f"hybrid_text_{w:g}": fuse(channels, 8, w) for w in weights},
    }
    for hits in variants.values():
        for hit in hits:
            hit["citation"] = citation(hit)
    return variants


def compare_ranking(
    settings,
    golden_file,
    *,
    candidates=40,
    weights=(0, 0.25, 0.5, 1),
    split="sviluppo",
    limit=None,
    retriever=None,
):
    if candidates < 8 or not weights or any(not math.isfinite(w) or w < 0 for w in weights):
        raise ValueError("Servono almeno 8 candidati e pesi finiti non negativi")
    weights = tuple(dict.fromkeys(weights))
    settings = replace(settings, candidates=candidates)
    golden_text = golden_file.read_text(encoding="utf-8")
    cases = select_cases(json.loads(golden_text), split, limit=limit)
    retriever = retriever or Retriever(settings)
    rows, coverage, timings = [], [], []
    folder = None
    persist = None
    try:
        active = retriever.database.active()
        texts = validate_snapshot(settings, active, cases)
        headings = heading_references(cases, texts)
        folder = (
            settings.output
            / "evaluation"
            / (
                datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
                + f"-ranking-c{candidates}-"
                + uuid4().hex[:6]
            )
        )
        folder.mkdir(parents=True, exist_ok=False)
        metadata = {
            "version": "ranking-comparison-v1",
            "matcher": MATCHER_VERSION,
            "build_id": active["id"],
            "manifest": active["manifest"],
            "golden_sha256": digest(golden_text),
            "split": split,
            "case_ids": [c["id"] for c in cases],
            "limited": limit is not None,
            "draft_cases": sum(c["stato"] != "verificata" for c in cases),
            "filters": "none",
            "candidates_per_channel": candidates,
            "text_weights": weights,
            "default_text_weight": settings.text_weight,
            "min_similarity": settings.min_similarity,
            "implementation_sha256": digest(
                "".join(
                    Path(__file__).with_name(name).read_text()
                    for name in ("ranking.py", "golden.py", "retrieval.py")
                )
            ),
            "latency_note": "Un'unica ricerca ibrida per domanda, non tempi per variante.",
        }

        def persist(status):
            variant_names = sorted({r["variant"] for r in rows})
            summary = {}
            for name in variant_names:
                values = summarize(
                    [r for r in rows if r["variant"] == name], settings.min_similarity
                )["hybrid"]
                values.pop("latency_ms")
                if name == "text":
                    values["negative_diagnostics"]["with_similarity_above_threshold"] = None
                summary[name] = values
            data = {
                **metadata,
                "status": status,
                "queries_completed": len(timings),
                "variants": summary,
                "candidate_coverage": {
                    "evidence_recall": mean(v["recall"] for v in coverage) if coverage else None,
                    "all_evidence": mean(v["all"] for v in coverage) if coverage else None,
                    "note": "Disponibilità nel pool; non garantisce che tutto entri in otto chunk.",
                },
                "shared_retrieval_latency_ms": {
                    "p50": percentile(timings, 0.5),
                    "p95": percentile(timings, 0.95),
                },
            }
            temporary = folder / "report.tmp"
            temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2))
            temporary.replace(folder / "report.json")
            return data

        warmup = retriever.search(cases[0]["domanda"], limit=8, mode="hybrid")
        if warmup["build_id"] != active["id"]:
            raise RuntimeError("Build cambiata durante il warmup")
        with (
            (folder / "candidates.jsonl").open("w", encoding="utf-8") as raw,
            (folder / "results.jsonl").open("w", encoding="utf-8") as results,
        ):
            for index, case in enumerate(cases):
                found = retriever.search(
                    case["domanda"], limit=8, mode="hybrid", include_candidates=True
                )
                if found["build_id"] != active["id"]:
                    raise RuntimeError("Build cambiata durante il confronto")
                channels = found["candidates"]
                raw.write(json.dumps({"case_id": case["id"], **found}, ensure_ascii=False) + "\n")
                raw.flush()
                timings.append(found["timings_ms"]["total"])
                pool = list({h["id"]: h for hits in channels.values() for h in hits}.values())
                expected = references(case)
                if expected:
                    matched = sum(bool(match_reference(r, pool, headings)) for r in expected)
                    coverage.append(
                        {
                            "case_id": case["id"],
                            "recall": matched / len(expected),
                            "all": float(matched == len(expected)),
                        }
                    )
                variants = rank_variants(channels, weights)
                baseline = f"hybrid_text_{settings.text_weight:g}"
                if baseline in variants and [h["id"] for h in variants[baseline]] != [
                    h["id"] for h in found["hits"]
                ]:
                    raise RuntimeError("La fusione ricostruita non riproduce il retriever")
                for variant, hits in variants.items():
                    metrics, evidence = score_hits(case, hits, headings)
                    row = {
                        "case_id": case["id"],
                        "variant": variant,
                        "mode": "hybrid",
                        "area": case["area"],
                        "tipo": case["tipo"],
                        "outcome": case["esito_atteso"],
                        "question": case["domanda"],
                        "build_id": found["build_id"],
                        "hits": hits,
                        "metrics": metrics,
                        "evidence": evidence,
                        "filter_exclusions": [],
                        "timings_ms": found["timings_ms"],
                    }
                    rows.append(row)
                    results.write(json.dumps(row, ensure_ascii=False) + "\n")
                results.flush()
                persist("running")
                log.info("Ranking c%s %s/%s %s", candidates, index + 1, len(cases), case["id"])
        if retriever.database.active()["id"] != active["id"]:
            raise RuntimeError("Build cambiata alla fine del confronto")
        report = persist("complete")
        with (folder / "metrics.csv").open("w", encoding="utf-8", newline="") as stream:
            fields = ["case_id", "variant", *next((r["metrics"] for r in rows if r["metrics"]), {})]
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader()
            for row in rows:
                writer.writerow(
                    {"case_id": row["case_id"], "variant": row["variant"], **(row["metrics"] or {})}
                )
        return {
            "output": str(folder),
            "status": report["status"],
            "variants": report["variants"],
            "candidate_coverage": report["candidate_coverage"],
        }
    except Exception as error:
        if folder and persist:
            metadata["error"] = type(error).__name__ + ": " + str(error)
            persist("failed")
        raise
    finally:
        retriever.close()
