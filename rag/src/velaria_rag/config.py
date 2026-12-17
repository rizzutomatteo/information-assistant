import os
from dataclasses import dataclass
from pathlib import Path

GEMINI_LLM_URL = "https://generativelanguage.googleapis.com/v1beta/openai"
GEMINI_FALLBACK_MODELS = ("gemini-3.1-flash-lite",)


@dataclass(frozen=True)
class Settings:
    documents: Path = Path("../assistente/documenti")
    output: Path = Path("dati")
    overrides: Path = Path("config/fonti.json")
    database: str = "postgresql://rag:rag@localhost:5433/rag"
    ollama_url: str = "http://localhost:11434"
    embedding_model: str = "qwen3-embedding:0.6b"
    dimensions: int = 1024
    tokenizer_model: str = "Qwen/Qwen3-Embedding-0.6B"
    tokenizer_revision: str = "97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3"
    max_tokens: int = 1024
    batch_size: int = 4
    candidates: int = 40
    top_k: int = 8
    min_similarity: float = 0.5
    text_weight: float = 0.25
    llm_url: str = GEMINI_LLM_URL
    llm_model: str = "gemini-3.5-flash-lite"
    llm_fallback_models: str = ""
    llm_key: str = ""
    internal_token: str = ""

    @property
    def fallback_models(self) -> tuple[str, ...]:
        if self.llm_fallback_models:
            models = (part.strip() for part in self.llm_fallback_models.split(","))
            return tuple(model for model in models if model)
        return GEMINI_FALLBACK_MODELS if self.llm_url.rstrip("/") == GEMINI_LLM_URL else ()

    @classmethod
    def from_env(cls):
        defaults = cls()
        values = {}
        for name in cls.__dataclass_fields__:
            value = os.environ.get(f"RAG_{name.upper()}")
            if value is None:
                continue
            if name.startswith("llm_") and not value.strip():
                continue
            original = getattr(defaults, name)
            values[name] = type(original)(value)
        # La stessa chiave e lo stesso modello Gemini del back office, salvo override RAG.
        values["llm_key"] = configured(os.environ.get("RAG_LLM_KEY")) or configured(
            os.environ.get("GEMINI_API_KEY")
        )
        values["llm_model"] = (
            configured(os.environ.get("RAG_LLM_MODEL"))
            or configured(os.environ.get("GEMINI_MODELLO"))
            or defaults.llm_model
        )
        values["llm_fallback_models"] = configured(
            os.environ.get("RAG_LLM_FALLBACK_MODELS")
        ) or configured(os.environ.get("RAG_LLM_FALLBACK_MODEL"))
        result = cls(**values)
        if result.dimensions != 1024:
            raise ValueError("Questa baseline richiede embedding a 1024 dimensioni")
        if result.max_tokens < 128 or result.batch_size < 1:
            raise ValueError("Servono max_tokens >= 128 e batch_size >= 1")
        return result


def configured(value: str | None) -> str:
    """I segnaposto dei file locali non sono credenziali utilizzabili."""
    value = (value or "").strip()
    if any(
        marker in value.upper()
        for marker in (
            "FITTIZIO",
            "FITTIZIA",
            "DA_SOSTITUIRE",
            "PLACEHOLDER",
        )
    ):
        return ""
    return value
