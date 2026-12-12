"""Benchmark riproducibile del solo retrieval sul golden set italiano."""

import csv
import json
import logging
import math
import re
from collections import defaultdict
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean
from time import perf_counter
from uuid import uuid4

from .chunking import HEADING
from .config import Settings
from .retrieval import Filters, Retriever
from .sources import PAGE, load_sources
from .types import digest

log = logging.getLogger(__name__)
VERSION = "golden-retrieval-v2"
MATCHING_RULES = "text; adjacent_text; source_heading_verified_from_source"
CUTOFFS = (1, 3, 5, 8)
MODES = ("text", "vector", "hybrid")


def normalize(text):
    text = re.sub(r"<!--.*?-->", " ", text, flags=re.S)
    for old, new in (("’", "'"), ("‘", "'"), ("“", '"'), ("”", '"')):
        text = text.replace(old, new)
    return re.sub(r"\s+", " ", re.sub(r"[*_]{1,3}", "", text)).strip().lower()


def references(case):
    unique = {}
    for source in case["fonti_attese"]:
        if "faq" in source:
            ref = {"source_id": "faq:" + source["faq"], "quote": None, "page": None}
        elif "file" in source and len(normalize(source.get("citazione", ""))) >= 20:
            ref = {
                "source_id": "doc:" + source["file"],
                "quote": normalize(source["citazione"]),
                "page": source.get("pagina"),
            }
        else:
            raise ValueError(f"{case['id']}: fonte non pubblica o citazione non valida")
        ref["id"] = digest(json.dumps(ref, sort_keys=True))[:20]
        unique[ref["id"]] = ref
    return list(unique.values())


def select_cases(data, split="sviluppo", verified_only=False, limit=None):
    if split not in {"sviluppo", "test"}:
        raise ValueError("Split non valido")
    if limit is not None and limit < 1:
        raise ValueError("Il limite deve essere positivo")
    cases, seen = [], set()
    for case in data["domande"]:
        if case["id"] in seen:
            raise ValueError(f"ID ripetuto: {case['id']}")
        seen.add(case["id"])
        if (
            case["split"] != split
            or case["intento"] != "prodotto"
            or case["esito_atteso"] not in {"risposta", "nessuna_fonte"}
            or (verified_only and case["stato"] != "verificata")
        ):
            continue
        refs = references(case)
        if (case["esito_atteso"] == "risposta") != bool(refs):
            raise ValueError(f"{case['id']}: fonti incompatibili con l'esito atteso")
        cases.append(case)
    cases = cases[:limit] if limit else cases
    if not cases:
        raise ValueError("Nessun caso pubblico selezionato")
    return cases


def page_matches(ref, hits):
    if ref["page"] is None:
        return True
    pages = [h["metadata"].get(k) for h in hits for k in ("page_start", "page_end")]
    pages = [p for p in pages if p is not None]
    return bool(pages) and min(pages) <= ref["page"] <= max(pages)


def heading_references(cases, texts):
    """Intestazioni originali con provenienza, non prefissi generati dai metadati."""
    headings = defaultdict(list)
    for source_id in {r["source_id"] for c in cases for r in references(c) if r["quote"]}:
        page = None
        for line in texts[source_id].splitlines():
            if marker := PAGE.search(line):
                page = int(marker[1])
            elif title := HEADING.match(line):
                headings[source_id].append({"text": normalize(title[2]), "page": page})
    verified = {}
    for case in cases:
        for ref in references(case):
            if ref["quote"]:
                verified[ref["id"]] = [
                    h
                    for h in headings[ref["source_id"]]
                    if ref["quote"] in h["text"]
                    and (ref["page"] is None or h["page"] == ref["page"])
                ]
    return verified


def heading_matches(ref, hit, verified_headings):
    if hit["source_id"] != ref["source_id"]:
        return False
    path = {normalize(v) for v in hit["metadata"].get("section_path", [])}
    context_lines = {normalize(v) for v in hit.get("context", "").splitlines()}
    return any(
        h["text"] in path and h["text"] in context_lines
        for h in (verified_headings or {}).get(ref["id"], [])
    )


def match_reference(ref, hits, verified_headings=None):
    """Nessuna unione fra fonti, padri o parti non consecutive."""
    candidates = [h for h in hits if h["source_id"] == ref["source_id"]]
    if ref["quote"] is None:
        return [candidates[0]["id"]] if candidates else []
    for hit in candidates:
        if ref["quote"] in normalize(hit["text"]) and page_matches(ref, [hit]):
            return [hit["id"]]
        if heading_matches(ref, hit, verified_headings):
            return [hit["id"]]
    parents = defaultdict(list)
    for hit in candidates:
        if hit.get("parent_id") and isinstance(hit["metadata"].get("part"), int):
            parents[hit["parent_id"]].append(hit)
    for group in parents.values():
        group.sort(key=lambda h: h["metadata"]["part"])
        chain = []
        for hit in group:
            if chain and hit["metadata"]["part"] != chain[-1]["metadata"]["part"] + 1:
                chain = []
            chain.append(hit)
            if (
                len(chain) > 1
                and ref["quote"] in normalize(" ".join(h["text"] for h in chain))
                and page_matches(ref, chain)
            ):
                return [h["id"] for h in chain]
    return []


def score_hits(case, hits, verified_headings=None):
    refs = references(case)
    if not refs:
        return None, []
    evidence = []
    for ref in refs:
        match = {**ref, "rank": None, "hit_ids": [], "match_field": None}
        for rank in range(1, min(len(hits), 8) + 1):
            if ids := match_reference(ref, hits[:rank], verified_headings):
                match.update(rank=rank, hit_ids=ids)
                if ref["quote"] is None:
                    match["match_field"] = "faq_id"
                elif len(ids) > 1:
                    match["match_field"] = "adjacent_text"
                else:
                    found = next(h for h in hits[:rank] if h["id"] == ids[0])
                    match["match_field"] = (
                        "text"
                        if ref["quote"] in normalize(found["text"]) and page_matches(ref, [found])
                        else "source_heading"
                    )
                break
        evidence.append(match)
    metrics = {}
    for k in CUTOFFS:
        count = sum(e["rank"] is not None and e["rank"] <= k for e in evidence)
        metrics[f"hit_at_{k}"] = float(count > 0)
        metrics[f"evidence_recall_at_{k}"] = count / len(evidence)
    ranks = [e["rank"] for e in evidence if e["rank"] is not None]
    metrics["mrr_at_8"] = 1 / min(ranks) if ranks else 0.0
    metrics["all_evidence_at_8"] = float(len(ranks) == len(evidence))
    expected_sources = {r["source_id"] for r in refs}
    metrics["source_recall_at_8"] = len(
        expected_sources.intersection(h["source_id"] for h in hits[:8])
    ) / len(expected_sources)
    return metrics, evidence


def percentile(values, quantile):
    """Quantile empirico con rango ceil(q*n), esplicitato nel report."""
    values = sorted(values)
    return values[max(0, math.ceil(quantile * len(values)) - 1)] if values else None


def summarize(rows, threshold):
    result = {}
    for mode in MODES:
        current = [r for r in rows if r["mode"] == mode]
        positive = [r for r in current if r["metrics"] is not None]
        negative = [r for r in current if r["metrics"] is None]
        metrics = {
            key: mean(r["metrics"][key] for r in positive)
            for key in (positive[0]["metrics"] if positive else [])
        }
        breakdown = {}
        for field in ("area", "tipo"):
            groups = sorted({r[field] for r in positive})
            breakdown[field] = {
                group: {
                    "cases": sum(r[field] == group for r in positive),
                    "evidence_recall_at_8": mean(
                        r["metrics"]["evidence_recall_at_8"] for r in positive if r[field] == group
                    ),
                }
                for group in groups
            }
        result[mode] = {
            "answerable_cases": len(positive),
            "unanswerable_cases": len(negative),
            "cases_with_filter_exclusions": sum(bool(r["filter_exclusions"]) for r in positive),
            "metrics": metrics,
            "latency_ms": {
                field: {
                    "p50": percentile([r["timings_ms"][field] for r in current], 0.5),
                    "p95": percentile([r["timings_ms"][field] for r in current], 0.95),
                }
                for field in ("embedding", "search", "total")
            },
            "negative_diagnostics": {
                "with_hits": sum(bool(r["hits"]) for r in negative),
                "with_similarity_above_threshold": None
                if mode == "text"
                else sum(
                    any((h.get("similarity") or 0) >= threshold for h in r["hits"])
                    for r in negative
                ),
                "threshold": threshold,
                "note": "Punteggi diagnostici, non misura di astensione o correttezza.",
            },
            "breakdown": breakdown,
        }
    return result


def validate_snapshot(settings, active, cases):
    sources, texts = load_sources(settings.documents, settings.overrides)
    current = {s.id: asdict(s) for s in sources}
    previous = {s["id"]: s for s in active["manifest"]["sources"]}
    if active["manifest"].get("scope") != "full" or current != previous:
        raise ValueError(
            "La build attiva non coincide con il corpus/metadati attuali: reindicizzare"
        )
    for case in cases:
        for ref in references(case):
            text = texts.get(ref["source_id"])
            if text is None or (ref["quote"] and ref["quote"] not in normalize(text)):
                raise ValueError(f"{case['id']}: fonte o citazione assente dal corpus attuale")
    return texts


def filters_for(case, policy):
    if policy == "none":
        return Filters()
    if policy != "oracle":
        raise ValueError("Policy filtri non valida")
    return Filters(product=case.get("prodotto"), edition=case.get("edizione"))


def filter_exclusions(case, applied, sources):
    excluded = []
    for ref in references(case):
        meta = sources[ref["source_id"]]["metadata"]
        reasons = []
        if applied.product and applied.product not in meta.get("products", []):
            reasons.append("product")
        if applied.edition and applied.edition != meta.get("edition"):
            reasons.append("edition")
        if reasons:
            excluded.append({"reference_id": ref["id"], "fields": reasons})
    return excluded


def ragas_sample(row):
    """Solo positivi: reference è il golden, nessuna risposta del generatore."""
    return {
        "case_id": row["case_id"],
        "mode": row["mode"],
        "user_input": row["question"],
        "reference": row["reference_answer"],
        "retrieved_contexts": [(h["context"] + "\n\n" + h["text"]).strip() for h in row["hits"]],
    }


def write_report(folder, metadata, rows, status):
    summary = summarize(rows, metadata["settings"]["min_similarity"])
    report = {**metadata, "status": status, "queries_completed": len(rows), "summary": summary}
    temporary = folder / "report.tmp"
    temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(folder / "report.json")
    if not rows:
        return report
    with (folder / "metrics.csv").open("w", encoding="utf-8", newline="") as stream:
        metric_keys = list(next((r["metrics"] for r in rows if r["metrics"]), {}))
        fields = [
            "case_id",
            "mode",
            "outcome",
            "area",
            "tipo",
            *metric_keys,
            "embedding_ms",
            "search_ms",
            "total_ms",
        ]
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow(
                {
                    **{k: row[k] for k in fields[:5]},
                    **(row["metrics"] or {}),
                    "embedding_ms": row["timings_ms"]["embedding"],
                    "search_ms": row["timings_ms"]["search"],
                    "total_ms": row["timings_ms"]["total"],
                }
            )
    lines = [
        "# Valutazione del retrieval",
        "",
        f"Stato: **{status}**. Split: `{metadata['split']}`; filtri: `{metadata['filters']}`.",
        f"Build: `{metadata['build_id']}`. "
        f"Risultati preliminari: {metadata['draft_cases']} casi bozza.",
        "",
        "| Modalità | Hit@1 | Hit@8 | Recall evidenze@8 | MRR@8 | Tutte le evidenze@8 |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for mode, value in summary.items():
        m = value["metrics"]
        if m:
            keys = ("hit_at_1", "hit_at_8", "evidence_recall_at_8", "mrr_at_8", "all_evidence_at_8")
            lines.append(f"| {mode} | " + " | ".join(f"{m[k]:.3f}" for k in keys) + " |")
    lines += ["", "## Casi con evidenze mancanti", ""]
    for row in rows:
        if row["metrics"] and row["metrics"]["all_evidence_at_8"] < 1:
            missing = [e["source_id"] for e in row["evidence"] if e["rank"] is None]
            lines.append(f"- {row['case_id']} / {row['mode']}: {', '.join(missing)}")
    lines += [
        "",
        "I negativi sono separati dai positivi. I riferimenti non annotano ogni chunk rilevante:",
        "non viene stimata una precisione assoluta.",
        "Nessun generatore o giudice LLM è stato chiamato.",
    ]
    (folder / "README.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return report


def benchmark(
    settings: Settings,
    golden_file: Path,
    *,
    split="sviluppo",
    filters="none",
    verified_only=False,
    limit=None,
    retriever=None,
):
    data = json.loads(golden_file.read_text(encoding="utf-8"))
    cases = select_cases(data, split, verified_only, limit)
    retriever = retriever or Retriever(settings)
    rows = []
    folder = None
    try:
        active = retriever.database.active()
        texts = validate_snapshot(settings, active, cases)
        verified_headings = heading_references(cases, texts)
        indexed_sources = {s["id"]: s for s in active["manifest"]["sources"]}
        timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        folder = settings.output / "evaluation" / f"{timestamp}-{filters}-{uuid4().hex[:6]}"
        folder.mkdir(parents=True, exist_ok=False)
        metadata = {
            "version": VERSION,
            "matching_rules": MATCHING_RULES,
            "started_at": datetime.now(UTC).isoformat(),
            "build_id": active["id"],
            "manifest": active["manifest"],
            "golden_version": data.get("versione"),
            "golden_sha256": digest(golden_file.read_text(encoding="utf-8")),
            "split": split,
            "filters": filters,
            "case_ids": [c["id"] for c in cases],
            "draft_cases": sum(c["stato"] != "verificata" for c in cases),
            "limited": limit is not None,
            "settings": {
                k: getattr(settings, k)
                for k in ("candidates", "text_weight", "min_similarity", "embedding_model")
            },
            "implementation_sha256": digest(
                Path(__file__).read_text() + Path(__file__).with_name("retrieval.py").read_text()
            ),
            "warmup": "Una richiesta esclusa dalle misure per modalità; esecuzione sequenziale.",
            "percentiles": "nearest rank: ceil(q*n)",
        }
        # Domanda di sviluppo selezionata: nessun accesso alle domande del test riservato.
        for mode in MODES:
            result = retriever.search(cases[0]["domanda"], limit=8, mode=mode)
            if result["build_id"] != active["id"]:
                raise RuntimeError("Build cambiata durante il warmup")
        with (
            (folder / "results.jsonl").open("w", encoding="utf-8") as raw,
            (folder / "ragas.jsonl").open("w", encoding="utf-8") as export,
        ):
            for index, case in enumerate(cases):
                # Rotazione deterministica per ridurre il vantaggio della stessa modalità in coda.
                modes = MODES[index % 3 :] + MODES[: index % 3]
                for mode in modes:
                    started = perf_counter()
                    applied = filters_for(case, filters)
                    result = retriever.search(case["domanda"], applied, limit=8, mode=mode)
                    if result["build_id"] != active["id"]:
                        raise RuntimeError(
                            "Build cambiata durante il benchmark: risultati parziali"
                        )
                    metrics, evidence = score_hits(case, result["hits"], verified_headings)
                    row = {
                        "case_id": case["id"],
                        "question": case["domanda"],
                        "reference_answer": case["risposta_attesa"],
                        "outcome": case["esito_atteso"],
                        "area": case["area"],
                        "tipo": case["tipo"],
                        "mode": mode,
                        "filters": asdict(applied),
                        "filter_exclusions": filter_exclusions(case, applied, indexed_sources),
                        "build_id": result["build_id"],
                        "hits": result["hits"],
                        "evidence": evidence,
                        "metrics": metrics,
                        "timings_ms": result["timings_ms"],
                        "wall_ms": round((perf_counter() - started) * 1000, 2),
                    }
                    raw.write(json.dumps(row, ensure_ascii=False) + "\n")
                    raw.flush()
                    if metrics is not None:
                        export.write(json.dumps(ragas_sample(row), ensure_ascii=False) + "\n")
                        export.flush()
                    rows.append(row)
                    log.info("Golden %s/%s %s %s", index + 1, len(cases), case["id"], mode)
                write_report(folder, metadata, rows, "running")
        if retriever.database.active()["id"] != active["id"]:
            raise RuntimeError("Build cambiata alla fine del benchmark")
        report = write_report(folder, metadata, rows, "complete")
        return {"output": str(folder), "status": report["status"], "summary": report["summary"]}
    except Exception as error:
        if folder is not None:
            metadata["error"] = type(error).__name__ + ": " + str(error)
            write_report(folder, metadata, rows, "failed")
        raise
    finally:
        retriever.close()


def rescore(settings, directory, golden_file):
    """Ricalcola le metriche sugli stessi hit senza interrogare DB o modelli."""
    original_text = (directory / "report.json").read_text(encoding="utf-8")
    original = json.loads(original_text)
    if original["status"] != "complete":
        raise ValueError("La rivalutazione richiede un benchmark completo")
    golden_text = golden_file.read_text(encoding="utf-8")
    if digest(golden_text) != original["golden_sha256"]:
        raise ValueError("Il golden è cambiato: non è una rivalutazione della stessa prova")
    by_id = {c["id"]: c for c in select_cases(json.loads(golden_text), original["split"])}
    cases = [by_id[key] for key in original["case_ids"]]
    texts = validate_snapshot(settings, {"manifest": original["manifest"]}, cases)
    verified_headings = heading_references(cases, texts)
    raw_text = (directory / "results.jsonl").read_text(encoding="utf-8")
    rows = [json.loads(line) for line in raw_text.splitlines() if line.strip()]
    expected = {(c["id"], m) for c in cases for m in MODES}
    actual = {(r["case_id"], r["mode"]) for r in rows}
    if actual != expected or len(rows) != len(expected):
        raise ValueError("Risultati incompleti o duplicati: rivalutazione interrotta")
    if any(r["build_id"] != original["build_id"] for r in rows):
        raise ValueError("Le righe contengono build diverse")
    output = (
        settings.output
        / "evaluation"
        / (datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + "-rescore-" + uuid4().hex[:6])
    )
    output.mkdir(parents=True, exist_ok=False)
    metadata = {
        k: v
        for k, v in original.items()
        if k not in {"summary", "queries_completed", "status", "error"}
    }
    metadata.update(
        version=VERSION,
        source_run=str(directory),
        source_report_sha256=digest(original_text),
        source_results_sha256=digest(raw_text),
        source_matching_version=original["version"],
        rescored_at=datetime.now(UTC).isoformat(),
        matching_rules=MATCHING_RULES,
        latency_origin="Tempi della ricerca originale; nessuna nuova ricerca eseguita.",
        implementation_sha256=digest(
            Path(__file__).read_text() + Path(__file__).with_name("retrieval.py").read_text()
        ),
    )
    with (
        (output / "results.jsonl").open("w", encoding="utf-8") as raw,
        (output / "ragas.jsonl").open("w", encoding="utf-8") as export,
    ):
        for row in rows:
            row["metrics"], row["evidence"] = score_hits(
                by_id[row["case_id"]], row["hits"], verified_headings
            )
            raw.write(json.dumps(row, ensure_ascii=False) + "\n")
            if row["metrics"] is not None:
                export.write(json.dumps(ragas_sample(row), ensure_ascii=False) + "\n")
    report = write_report(output, metadata, rows, "complete")
    return {"output": str(output), "summary": report["summary"]}
