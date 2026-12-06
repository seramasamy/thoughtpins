"""Dedicated encoders: pinned offline local weights, explicit capability, no fake vectors.

The local encoder is sentence-transformers/all-MiniLM-L6-v2 at one pinned
revision, run on ONNX Runtime through FastEmbed from the files vendored under
``models/all-MiniLM-L6-v2``. Every file it reads is checked against the SHA-256
below before loading, nothing is fetched (``local_files_only``), and a failure
leaves the encoder unavailable instead of substituting another model.

The embedding identity hashes the weights, preprocessing, runtime versions and
normalisation. It names the vector collection, so changing any of them forces a
reindex instead of mixing vectors from two encoders at the same dimension. A
hosted identity covers what the client can observe (base URL, model name,
dimension); a provider changing the weights behind a model name is not visible.

These vectors match sentence-transformers on the same revision to within the
tested 1e-6 (1.6e-7 measured; ``tests/fixtures/encoder_reference_vectors.json``).
One vendored file differs
from upstream: ``tokenizer_config.json`` gains ``"max_length": 256``, the
model's own ``max_seq_length`` from its ``sentence_bert_config.json``. Without
it FastEmbed truncates at ``model_max_length`` (512), and any text longer than
256 tokens drifts from sentence-transformers (cosine 0.957 at 1,082 tokens).
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Callable
from importlib.metadata import version
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit, urlunsplit

from loguru import logger

from thoughtpins.config import config
from thoughtpins.usage import UsageBudgetExceeded

if TYPE_CHECKING:
    from fastembed import TextEmbedding

MODEL = "sentence-transformers/all-MiniLM-L6-v2"
REVISION = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"
LOCAL_DIMENSION = 384
MODEL_SHA256 = "6fd5d72fe4589f189f8ebc006442dbb529bb7ce38f8082112682524616046452"
# Equal dimensions do not imply equal meaning: preprocessing is pinned like the weights.
PREPROCESSING_SHA256 = {
    "config.json": "953f9c0d463486b10a6871cc2fd59f223b2c70184f49815e7efbcab5d8908b41",
    "special_tokens_map.json": "303df45a03609e4ead04bc3dc1536d0ab19b5358db685b6f3da123d05ec200e3",
    "tokenizer.json": "be50c3628f2bf5bb5e3a7f17b1f74611b2561a3a27eeab05e5aa30f411572037",
    "tokenizer_config.json": "abc1197221aa5ad094bd36ccab94a4a6e6df23727783161a0ca9e8ad736a1a65",
    "vocab.txt": "07eced375cec144d27c900241f3e339478dec958f92fddbc551f295c992038a3",
}
NORMALIZATION = "unit-normalization-v1"


class EmbeddingUnavailable(RuntimeError):
    """Safe fixed error: lexical retrieval may continue, indexing must retry."""


def validate_vectors(vectors: Any, count: int, dimension: int) -> list[list[float]]:
    """Return unit-length copies, refusing a wrong count, shape, non-finite value or zero norm."""
    if len(vectors) != count:
        raise EmbeddingUnavailable("Invalid embedding batch size")
    result = []
    for vector in vectors:
        if len(vector) != dimension or any(
            isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value)
            for value in vector
        ):
            raise EmbeddingUnavailable("Invalid embedding dimension or values")
        norm = math.sqrt(sum(value * value for value in vector))
        if not math.isfinite(norm) or norm <= 0:
            raise EmbeddingUnavailable("Invalid embedding norm")
        result.append([float(value / norm) for value in vector])
    return result


def openai_embedding_dimension() -> int:
    configured = getattr(config, "OPENAI_EMBEDDING_DIMENSIONS", 1536)
    if configured > 0:
        return configured
    model = getattr(config, "OPENAI_EMBEDDING_MODEL", "text-embedding-3-small")
    if model == "text-embedding-3-large":
        return 3072
    return 1536


def _hosted_endpoint() -> str:
    """The base URL in one spelling, so services that differ only by case, a
    trailing slash or an unset default still share an identity and a collection."""
    raw = (config.OPENAI_BASE_URL or "").strip() or "https://api.openai.com/v1"
    parts = urlsplit(raw)
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip("/"), parts.query, ""))


def _openai_model_supports_dimensions(model: str) -> bool:
    return model.startswith("text-embedding-3")


def embed_openai(texts: list[str]) -> list[list[float]]:
    from openai import OpenAI

    from thoughtpins.tenancy import get_current_tenant_id
    from thoughtpins.usage import ensure_budget_available, record_llm_usage

    if not getattr(config, "OPENAI_API_KEY", ""):
        raise RuntimeError("OPENAI_API_KEY is required for EMBEDDING_PROVIDER=openai")

    # This is a separate billed path from the LLM client's embed(); it must be
    # metered here or hosted-embedding spend goes untracked entirely.
    tenant_id = get_current_tenant_id()
    ensure_budget_available(tenant_id)

    client = OpenAI(
        api_key=config.OPENAI_API_KEY,
        base_url=config.OPENAI_BASE_URL,
        timeout=max(5, config.LLM_TIMEOUT_SECONDS),
        max_retries=max(0, config.LLM_MAX_RETRIES),
    )
    kwargs: dict[str, object] = {
        "model": config.OPENAI_EMBEDDING_MODEL,
        "input": texts,
    }
    dimensions = getattr(config, "OPENAI_EMBEDDING_DIMENSIONS", 1536)
    if dimensions > 0 and _openai_model_supports_dimensions(config.OPENAI_EMBEDDING_MODEL):
        kwargs["dimensions"] = dimensions
    response = client.embeddings.create(**kwargs)
    usage = getattr(response, "usage", None)
    if usage is not None:
        record_llm_usage(
            user_id=tenant_id,
            provider="openai",
            model=getattr(response, "model", "") or config.OPENAI_EMBEDDING_MODEL,
            operation="embedding",
            prompt_tokens=getattr(usage, "prompt_tokens", 0) or 0,
        )
    return [list(item.embedding) for item in response.data]


def _hash_file(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _identity(parts: list[Any]) -> str:
    return hashlib.sha256(json.dumps(parts).encode("utf-8")).hexdigest()


class DedicatedEncoder:
    """The configured hosted or pinned local encoder, with a verifiable identity.

    ``hosted`` embeds for EMBEDDING_PROVIDER=openai. ``offline_only`` refuses
    anything but the local encoder, before and during encoding.
    """

    def __init__(self, hosted: Callable[[list[str]], list[list[float]]], *, offline_only: bool = False):
        self.dimension = LOCAL_DIMENSION
        self.identity = "unavailable"
        self.available = False
        self.reason = "not_configured"
        self._model: TextEmbedding | None = None
        self._hosted = hosted
        self._provider = config.EMBEDDING_PROVIDER
        self._offline_only = offline_only
        if offline_only and self._provider != "local":
            raise EmbeddingUnavailable("Offline local encoder required")
        if self._provider == "openai":
            self.dimension = openai_embedding_dimension()
            self.identity = _identity(
                [
                    "dedicated-openai-v1",
                    _hosted_endpoint(),
                    config.OPENAI_EMBEDDING_MODEL,
                    self.dimension,
                    NORMALIZATION,
                ]
            )
            self.reason = "not_checked"  # Initialization never spends on a hosted probe.
            return
        if self._provider != "local":
            self.reason = "dedicated_encoder_required"
            return
        try:
            self._load_local()
            self.encode(["Dedicated embedding capability probe."])
        except Exception as exc:
            self._model = None
            self.available = False
            self.reason = "local_encoder_unavailable"
            # Verified files that then fail to load or probe have no working
            # encoder behind them, so they lend no identity to index under.
            self.identity = "unavailable"
            # These messages are fixed strings; any other error is named by type only.
            detail = str(exc) if isinstance(exc, EmbeddingUnavailable) else type(exc).__name__
            logger.warning(
                "Local encoder unavailable ({}); dense search and indexing stay off until the pinned files "
                "are back under LOCAL_EMBEDDING_PATH (a git clone includes them) and the process restarts",
                detail,
            )

    def _load_local(self) -> None:
        if config.LOCAL_EMBEDDING_BACKEND != "fastembed":
            raise EmbeddingUnavailable("Unsupported local embedding backend")
        path = config.resolve_path(config.LOCAL_EMBEDDING_PATH)
        if not path.is_dir():
            raise EmbeddingUnavailable("Local embedding directory unavailable")
        for name, expected in {"model.onnx": MODEL_SHA256, **PREPROCESSING_SHA256}.items():
            if not (path / name).is_file():
                raise EmbeddingUnavailable(f"Local embedding file missing: {name}")
            if _hash_file(path / name) != expected:
                raise EmbeddingUnavailable(f"Local embedding identity mismatch: {name}")
        self.identity = _identity(
            [
                "fastembed-v1",
                version("fastembed"),
                version("onnxruntime"),
                version("tokenizers"),
                MODEL,
                REVISION,
                MODEL_SHA256,
                sorted(PREPROCESSING_SHA256.items()),
                NORMALIZATION,
            ]
        )
        from fastembed import TextEmbedding

        self._model = TextEmbedding(
            model_name=MODEL,
            specific_model_path=str(path),
            local_files_only=True,
            providers=["CPUExecutionProvider"],
            threads=max(1, min(4, config.LOCAL_EMBEDDING_THREADS)),
            cache_dir=str(config.resolve_path("data/fastembed")),
        )

    def encode(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        if self._offline_only and self._provider != "local":
            raise EmbeddingUnavailable("Offline local encoder required")
        if self._provider != "openai" and self._model is None:
            # Unavailable from the start: keep the reason that says why.
            raise EmbeddingUnavailable("Dedicated embeddings unavailable")
        try:
            if self._provider == "openai":
                values: Any = self._hosted(texts)
            else:
                assert self._model is not None
                values = [vector.tolist() for vector in self._model.embed(texts, batch_size=16, parallel=None)]
            values = validate_vectors(values, len(texts), self.dimension)
        except UsageBudgetExceeded:
            # A budget pause is not a provider failure; callers wait instead of retrying.
            raise
        except Exception as exc:
            self.available = False
            self.reason = "embedding_failed"
            logger.warning("Dedicated embedding failed ({})", type(exc).__name__)
            raise EmbeddingUnavailable("Dedicated embeddings unavailable") from None
        self.available = True
        self.reason = "verified"
        return values

    def status(self) -> dict[str, Any]:
        return {
            "dense": "available" if self.available else "unavailable",
            "reason": self.reason,
            "actual_dimension": self.dimension if self.available else None,
            "embedding_identity": self.identity,
            "lexical_fallback": True,
            "synthetic_fallback": False,
        }
