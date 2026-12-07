import json
import time
from pathlib import Path

from .config import Settings
from .retrieval import Filters, Retriever


def evaluate(settings: Settings, file: Path):
    cases = [json.loads(line) for line in file.read_text().splitlines() if line.strip()]
    if not cases:
        raise ValueError("Set di valutazione vuoto")
    retriever = Retriever(settings)
    results = []
    build_id = None
    try:
        for case in cases:
            for mode in ("text", "vector", "hybrid"):
                start = time.perf_counter()
                result = retriever.search(
                    case["question"], Filters(**case.get("filters", {})), mode=mode
                )
                if build_id is not None and result["build_id"] != build_id:
                    raise RuntimeError("Build cambiata durante la valutazione: ripetere il comando")
                build_id = result["build_id"]
                retrieved = [h["source_id"] for h in result["hits"]]
                expected = set(case["expected_sources"])
                results.append(
                    {
                        "question": case["question"],
                        "mode": mode,
                        "recall_at_8": len(expected.intersection(retrieved)) / len(expected),
                        "retrieved": retrieved,
                        "seconds": round(time.perf_counter() - start, 4),
                    }
                )
    finally:
        retriever.close()
    summary = {
        mode: sum(r["recall_at_8"] for r in results if r["mode"] == mode) / len(cases)
        for mode in ("text", "vector", "hybrid")
    }
    report = {"build_id": build_id, "cases": len(cases), "recall_at_8": summary, "details": results}
    (settings.output / "evaluation.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return report
