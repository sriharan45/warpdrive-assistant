"""Embedding provider abstraction, Gemini adapter, and deterministic dev embedder (Phase 22)."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import math
import re
from typing import Literal, Protocol

import httpx


EMBEDDING_DIM = 768
_WORD_RE = re.compile(r"[a-z0-9]+")


class EmbeddingError(RuntimeError):
    """Base error for embedding provider execution failures."""


class EmbeddingConfigError(EmbeddingError):
    """Raised when required provider credentials or settings are missing."""


@dataclass(frozen=True)
class EmbeddingResult:
    """Batch embedding output with explicit semantic-quality metadata."""

    vectors: list[list[float]]
    provider_name: str
    model_name: str
    dimensions: int
    is_semantic: bool


class EmbeddingProvider(Protocol):
    """Pluggable embedding interface decoupling ingestion/retrieval from providers."""

    provider_name: str
    model_name: str
    dimensions: int
    is_semantic: bool

    def embed_texts(
        self,
        texts: list[str],
        task_type: Literal["document", "query"] = "document",
    ) -> EmbeddingResult: ...

    def embed_query(self, query: str) -> list[float]: ...


def l2_normalize(vec: list[float]) -> list[float]:
    """Normalize a vector to unit L2 norm cleanly."""
    norm = math.sqrt(sum(v * v for v in vec))
    if norm <= 0.0:
        return [0.0 for _ in vec]
    return [v / norm for v in vec]


def cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
    """Compute cosine similarity between two same-dimension vectors."""
    if len(vec_a) != len(vec_b):
        raise ValueError(f"Vector dimension mismatch: {len(vec_a)} != {len(vec_b)}.")
    dot = sum(a * b for a, b in zip(vec_a, vec_b))
    norm_a = math.sqrt(sum(a * a for a in vec_a))
    norm_b = math.sqrt(sum(b * b for b in vec_b))
    if norm_a <= 0.0 or norm_b <= 0.0:
        return 0.0
    return max(-1.0, min(1.0, dot / (norm_a * norm_b)))


class DeterministicHashEmbeddingProvider:
    """Offline deterministic feature-hashing embedder for local tests and CI ONLY.

    WARNING: This implementation does NOT capture semantic synonyms and must NEVER be
    represented as production semantic embedding quality.
    """

    provider_name = "deterministic_hash"
    model_name = "blake2b-ngram-hash-768"
    is_semantic = False

    def __init__(self, dimensions: int = EMBEDDING_DIM) -> None:
        if isinstance(dimensions, bool) or not isinstance(dimensions, int) or dimensions <= 0:
            raise ValueError(f"'dimensions' must be a positive integer, got {dimensions!r}.")
        self.dimensions = dimensions

    def _embed_one(self, text: str) -> list[float]:
        if not isinstance(text, str) or not text.strip():
            raise ValueError("Cannot embed empty or whitespace-only text.")

        words = _WORD_RE.findall(text.lower())
        features: list[tuple[str, float]] = []
        for w in words:
            features.append((f"w:{w}", 1.0))
            if len(w) >= 4:
                for i in range(len(w) - 2):
                    features.append((f"c3:{w[i : i + 3]}", 0.35))
        for i in range(len(words) - 1):
            features.append((f"b:{words[i]}_{words[i + 1]}", 1.25))

        if not features:
            features.append((f"raw:{text.strip().lower()}", 1.0))

        vec = [0.0] * self.dimensions
        for feat, weight in features:
            digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
            idx = int.from_bytes(digest[:4], "big") % self.dimensions
            sign = 1.0 if (digest[4] & 1) == 0 else -1.0
            vec[idx] += sign * weight

        return l2_normalize(vec)

    def embed_texts(
        self,
        texts: list[str],
        task_type: Literal["document", "query"] = "document",
    ) -> EmbeddingResult:
        if not texts:
            return EmbeddingResult(
                vectors=[],
                provider_name=self.provider_name,
                model_name=self.model_name,
                dimensions=self.dimensions,
                is_semantic=self.is_semantic,
            )
        vectors = [self._embed_one(t) for t in texts]
        return EmbeddingResult(
            vectors=vectors,
            provider_name=self.provider_name,
            model_name=self.model_name,
            dimensions=self.dimensions,
            is_semantic=self.is_semantic,
        )

    def embed_query(self, query: str) -> list[float]:
        return self.embed_texts([query], task_type="query").vectors[0]


class GeminiEmbeddingProvider:
    """Google Gemini API embedding provider (`gemini-embedding-001`, 768 dims).

    Reads API key strictly from backend environment / constructor without URL query leakage.
    """

    provider_name = "gemini"
    is_semantic = True

    def __init__(
        self,
        api_key: str | None,
        model_name: str = "gemini-embedding-001",
        dimensions: int = EMBEDDING_DIM,
        timeout_sec: float = 15.0,
        http_client: httpx.Client | None = None,
    ) -> None:
        if not isinstance(api_key, str) or not api_key.strip():
            raise EmbeddingConfigError(
                "GEMINI_API_KEY is missing. Configure GEMINI_API_KEY in backend environment variables."
            )
        if dimensions <= 0:
            raise ValueError(f"'dimensions' must be positive, got {dimensions!r}.")
        self._api_key = api_key.strip()
        self.model_name = model_name
        self.dimensions = dimensions
        self.timeout_sec = timeout_sec
        self._external_client = http_client

    def _endpoint(self) -> str:
        return f"https://generativelanguage.googleapis.com/v1beta/models/{self.model_name}:batchEmbedContents"

    def embed_texts(
        self,
        texts: list[str],
        task_type: Literal["document", "query"] = "document",
    ) -> EmbeddingResult:
        if not texts:
            return EmbeddingResult(
                vectors=[],
                provider_name=self.provider_name,
                model_name=self.model_name,
                dimensions=self.dimensions,
                is_semantic=self.is_semantic,
            )

        gemini_task = "RETRIEVAL_DOCUMENT" if task_type == "document" else "RETRIEVAL_QUERY"
        requests_payload = [
            {
                "model": f"models/{self.model_name}",
                "content": {"parts": [{"text": t}]},
                "taskType": gemini_task,
                "outputDimensionality": self.dimensions,
            }
            for t in texts
        ]

        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": self._api_key,
        }

        try:
            if self._external_client is not None:
                resp = self._external_client.post(
                    self._endpoint(),
                    headers=headers,
                    json={"requests": requests_payload},
                    timeout=self.timeout_sec,
                )
            else:
                with httpx.Client(timeout=self.timeout_sec) as client:
                    resp = client.post(
                        self._endpoint(),
                        headers=headers,
                        json={"requests": requests_payload},
                    )
        except httpx.TimeoutException as exc:
            raise EmbeddingError("Gemini embedding request timed out.") from exc
        except httpx.HTTPError as exc:
            raise EmbeddingError(f"Gemini embedding transport error: {type(exc).__name__}") from exc

        if resp.status_code in {401, 403}:
            raise EmbeddingConfigError("Gemini API authentication failed (check GEMINI_API_KEY).")
        if resp.status_code == 429:
            raise EmbeddingError("Gemini embedding quota/rate limit exceeded (HTTP 429).")
        if resp.status_code >= 400:
            raise EmbeddingError(f"Gemini embedding API returned HTTP {resp.status_code}.")

        try:
            body = resp.json()
            raw_embeddings = body["embeddings"]
            vectors: list[list[float]] = []
            for entry in raw_embeddings:
                vals = [float(v) for v in entry["values"]]
                if len(vals) != self.dimensions:
                    raise EmbeddingError(
                        f"Expected {self.dimensions}-dim vector from {self.model_name}, got {len(vals)}."
                    )
                vectors.append(l2_normalize(vals))
            if len(vectors) != len(texts):
                raise EmbeddingError("Mismatch between requested texts and returned embeddings count.")
        except (KeyError, TypeError, ValueError) as exc:
            raise EmbeddingError("Malformed embedding payload returned by Gemini API.") from exc

        return EmbeddingResult(
            vectors=vectors,
            provider_name=self.provider_name,
            model_name=self.model_name,
            dimensions=self.dimensions,
            is_semantic=self.is_semantic,
        )

    def embed_query(self, query: str) -> list[float]:
        return self.embed_texts([query], task_type="query").vectors[0]


def create_embedding_provider(
    provider_name: str = "deterministic",
    *,
    dimensions: int = EMBEDDING_DIM,
    api_key: str | None = None,
    model_name: str = "gemini-embedding-001",
) -> EmbeddingProvider:
    """Explicitly instantiate the configured embedding provider without silent external fallback."""
    if provider_name == "deterministic":
        return DeterministicHashEmbeddingProvider(dimensions=dimensions)
    if provider_name == "gemini":
        return GeminiEmbeddingProvider(
            api_key=api_key,
            model_name=model_name,
            dimensions=dimensions,
        )
    raise EmbeddingConfigError(f"Unsupported embedding provider {provider_name!r}.")
