"""Giudizio opzionale sui contesti salvati: non esegue retrieval o generazione."""

import asyncio
import json
import math
import os
from datetime import UTC, datetime
from importlib.metadata import version
from statistics import mean
from uuid import uuid4

from .types import digest


def evaluate_contexts(directory, *, scorers=None):
    report = json.loads((directory / "report.json").read_text())
    if report["status"] != "complete":
        raise ValueError("Ragas richiede un benchmark completato")
    dataset = directory / "ragas.jsonl"
    samples = [json.loads(line) for line in dataset.read_text().splitlines() if line.strip()]
    if not samples:
        raise ValueError("Nessun caso con risposta attesa da valutare")
    client = None
    judge = {"model": "injected-test-scorer"}
    if scorers is None:
        names = ("RAG_EVAL_LLM_KEY", "RAG_EVAL_LLM_URL", "RAG_EVAL_LLM_MODEL")
        if missing := [key for key in names if not os.environ.get(key)]:
            raise ValueError("Configurare il giudice dei contesti: " + ", ".join(missing))
        from openai import AsyncOpenAI
        from ragas.llms import llm_factory
        from ragas.metrics.collections import ContextPrecision, ContextRecall

        client = AsyncOpenAI(
            api_key=os.environ[names[0]], base_url=os.environ[names[1]], max_retries=2
        )
        judge = {
            "model": os.environ[names[2]],
            "ragas_version": version("ragas"),
            "openai_version": version("openai"),
            "temperature": 0,
        }
        llm = llm_factory(judge["model"], client=client, temperature=0)
        scorers = {
            "context_precision": ContextPrecision(llm=llm),
            "context_recall": ContextRecall(llm=llm),
        }
    output = (
        directory / "ragas" / (datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:6])
    )
    output.mkdir(parents=True, exist_ok=False)
    results = []
    metadata = {
        "build_id": report["build_id"],
        "split": report["split"],
        "judge": judge,
        "dataset_sha256": digest(dataset.read_text()),
        "generated_answers": False,
        "draft_cases": report["draft_cases"],
    }

    async def run():
        try:
            with (output / "results.jsonl").open("w", encoding="utf-8") as stream:
                for sample in samples:
                    scores = {}
                    for name, scorer in scorers.items():
                        if not sample["retrieved_contexts"]:
                            scores[name] = 0.0
                            continue
                        value = await scorer.ascore(
                            user_input=sample["user_input"],
                            reference=sample["reference"],
                            retrieved_contexts=sample["retrieved_contexts"],
                        )
                        number = float(value.value)
                        if not math.isfinite(number):
                            raise ValueError("Il giudice ha restituito un punteggio non finito")
                        scores[name] = number
                    row = {"case_id": sample["case_id"], "mode": sample["mode"], **scores}
                    stream.write(json.dumps(row, ensure_ascii=False) + "\n")
                    stream.flush()
                    results.append(row)
        finally:
            if client:
                await client.close()

    try:
        asyncio.run(run())
    except Exception as error:
        (output / "report.json").write_text(
            json.dumps(
                {
                    **metadata,
                    "status": "failed",
                    "completed": len(results),
                    "error_type": type(error).__name__,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        raise
    summary = {
        mode: {key: mean(row[key] for row in results if row["mode"] == mode) for key in scorers}
        for mode in sorted({row["mode"] for row in results})
    }
    result = {**metadata, "status": "complete", "cases": len(results), "summary": summary}
    (output / "report.json").write_text(json.dumps(result, ensure_ascii=False, indent=2))
    return {"output": str(output), **result}
