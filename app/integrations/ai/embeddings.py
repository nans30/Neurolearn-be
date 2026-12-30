import hashlib
import math
import re
from collections.abc import Sequence
from functools import lru_cache

import httpx

from app.core.config import get_settings
from app.integrations.ai.base import EmbeddingProvider

TOKEN_RE = re.compile(r"[a-z0-9]{2,}", re.IGNORECASE)


def _normalize_vector(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(v * v for v in vec))
    if norm == 0.0:
        return vec
    return [v / norm for v in vec]


class LocalHashEmbeddingProvider(EmbeddingProvider):
    """Lightweight deterministic feature-hashing embedder (0 extra RAM, offline-ready).

    Projects unigrams, bigrams, and character 3-grams into a normalized dense vector
    compatible with pgvector cosine similarity so local development and automated tests
    exercise the real vector index without external credentials or heavy local ML models.
    """

    def __init__(self, dimensions: int = 1536, model_name: str = "local-hash-1536") -> None:
        self.dimensions = dimensions
        self.model_name = model_name

    def _embed_one(self, text: str) -> list[float]:
        vec = [0.0] * self.dimensions
        tokens = TOKEN_RE.findall(text.lower())
        if not tokens:
            return vec

        features: list[tuple[str, float]] = []
        for idx, tok in enumerate(tokens):
            features.append((f"u:{tok}", 1.0))
            if idx + 1 < len(tokens):
                features.append((f"b:{tok}_{tokens[idx + 1]}", 1.25))
            if len(tok) >= 4:
                for start in range(len(tok) - 2):
                    features.append((f"c:{tok[start : start + 3]}", 0.35))

        for feat, weight in features:
            digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
            raw_int = int.from_bytes(digest, "little")
            bucket = raw_int % self.dimensions
            sign = 1.0 if ((raw_int >> 63) & 1) == 0 else -1.0
            vec[bucket] += sign * weight

        return _normalize_vector(vec)

    async def embed_texts(
        self,
        texts: Sequence[str],
        *,
        model: str | None = None,
    ) -> list[list[float]]:
        _ = model
        return [self._embed_one(t) for t in texts]


class OpenAIEmbeddingProvider(EmbeddingProvider):
    """OpenAI REST embeddings provider via httpx."""

    def __init__(self, *, api_key: str, model: str, dimensions: int) -> None:
        self.api_key = api_key
        self.model_name = model
        self.dimensions = dimensions

    async def embed_texts(
        self,
        texts: Sequence[str],
        *,
        model: str | None = None,
    ) -> list[list[float]]:
        if not texts:
            return []
        target_model = model or self.model_name
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(
                "https://api.openai.com/v1/embeddings",
                headers={"Authorization": f"Bearer {self.api_key}"},
                json={
                    "model": target_model,
                    "input": list(texts),
                    "dimensions": self.dimensions,
                },
            )
            resp.raise_for_status()
            data = resp.json()["data"]
            data.sort(key=lambda item: item["index"])
            return [list(map(float, item["embedding"])) for item in data]


class GeminiEmbeddingProvider(EmbeddingProvider):
    """Google Gemini REST embeddings provider via httpx."""

    def __init__(self, *, api_key: str, model: str, dimensions: int) -> None:
        self.api_key = api_key
        self.model_name = model
        self.dimensions = dimensions

    async def embed_texts(
        self,
        texts: Sequence[str],
        *,
        model: str | None = None,
    ) -> list[list[float]]:
        if not texts:
            return []
        target_model = model or self.model_name
        if not target_model.startswith("models/"):
            target_model = f"models/{target_model}"
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/"
            f"{target_model}:batchEmbedContents?key={self.api_key}"
        )
        requests_payload = [
            {
                "model": target_model,
                "content": {"parts": [{"text": text}]},
                "outputDimensionality": self.dimensions,
            }
            for text in texts
        ]
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(url, json={"requests": requests_payload})
            resp.raise_for_status()
            embeddings = resp.json()["embeddings"]
            return [list(map(float, item["values"])) for item in embeddings]


@lru_cache(maxsize=1)
def get_embedding_provider() -> EmbeddingProvider:
    settings = get_settings()
    provider = settings.AI_EMBEDDING_PROVIDER

    if provider == "openai":
        if not settings.OPENAI_API_KEY:
            raise RuntimeError("AI_EMBEDDING_PROVIDER=openai requires OPENAI_API_KEY.")
        return OpenAIEmbeddingProvider(
            api_key=settings.OPENAI_API_KEY,
            model=settings.AI_EMBEDDING_MODEL,
            dimensions=settings.AI_EMBEDDING_DIMENSIONS,
        )

    if provider == "gemini":
        if not settings.GEMINI_API_KEY:
            raise RuntimeError("AI_EMBEDDING_PROVIDER=gemini requires GEMINI_API_KEY.")
        return GeminiEmbeddingProvider(
            api_key=settings.GEMINI_API_KEY,
            model=settings.AI_EMBEDDING_MODEL,
            dimensions=settings.AI_EMBEDDING_DIMENSIONS,
        )

    return LocalHashEmbeddingProvider(
        dimensions=settings.AI_EMBEDDING_DIMENSIONS,
        model_name=settings.AI_EMBEDDING_MODEL,
    )
