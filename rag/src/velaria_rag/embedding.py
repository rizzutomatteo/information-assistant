import math

import httpx

from .config import Settings

QUERY_INSTRUCTION = (
    "Given an insurance customer question, retrieve relevant passages or FAQ questions "
    "that help answer the question."
)


class Embeddings:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.client = httpx.Client(base_url=settings.ollama_url, timeout=300)

    def close(self):
        self.client.close()

    def identity(self) -> str:
        response = self.client.get("/api/tags")
        response.raise_for_status()
        models = response.json()["models"]
        model = next((m for m in models if m["name"] == self.settings.embedding_model), None)
        if not model:
            raise RuntimeError("Modello embedding assente: eseguire «velaria-rag modelli»")
        return f"{model['digest']}:1024:ctx4096:normalized:v1"

    def encode(self, texts: list[str]) -> list[list[float]]:
        response = self.client.post(
            "/api/embed",
            json={
                "model": self.settings.embedding_model,
                "input": texts,
                "truncate": False,
                "dimensions": self.settings.dimensions,
                "keep_alive": "5m",
                "options": {"num_ctx": 4096, "num_thread": 2},
            },
        )
        response.raise_for_status()
        vectors = response.json()["embeddings"]
        if len(vectors) != len(texts):
            raise ValueError("Numero di embedding diverso dal numero dei testi")
        result = []
        for vector in vectors:
            if len(vector) != self.settings.dimensions or not all(map(math.isfinite, vector)):
                raise ValueError("Embedding con dimensioni o valori non validi")
            norm = math.sqrt(sum(x * x for x in vector))
            if norm == 0:
                raise ValueError("Embedding nullo")
            result.append([x / norm for x in vector])
        return result

    def query(self, question: str):
        return self.encode([f"Instruct: {QUERY_INSTRUCTION}\nQuery: {question}"])[0]

    def pull(self):
        with self.client.stream(
            "POST",
            "/api/pull",
            json={
                "model": self.settings.embedding_model,
                "stream": True,
            },
            timeout=900,
        ) as response:
            response.raise_for_status()
            previous = ""
            import json

            for line in response.iter_lines():
                if not line:
                    continue
                item = json.loads(line)
                if "error" in item:
                    raise RuntimeError(item["error"])
                status = item.get("status", "")
                if item.get("total"):
                    status += f" {int(item.get('completed', 0) / item['total'] * 10) * 10}%"
                if status != previous:
                    print(status, flush=True)
                    previous = status
