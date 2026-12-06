"""The pinned local encoder: offline, verified, reproducible, and closed on failure.

These tests load the vendored all-MiniLM-L6-v2 files under models/, so they hold
the shipped weights, not a stub, to the contract. The reference vectors come
from sentence-transformers on PyTorch at the same revision
(scripts/generate_encoder_reference_vectors.py).
"""

from __future__ import annotations

import json
import math
import os
import shutil
import socket
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
MODEL_DIR = ROOT / "models" / "all-MiniLM-L6-v2"
REFERENCE = Path(__file__).parent / "fixtures" / "encoder_reference_vectors.json"


def _refuse_hosted(_texts: list[str]) -> list[list[float]]:
    raise AssertionError("the local encoder must never call a hosted provider")


@pytest.fixture
def provider(monkeypatch):
    from thoughtpins.config import config

    def use(name: str, **settings) -> None:
        for target in (config, type(config)):
            monkeypatch.setattr(target, "EMBEDDING_PROVIDER", name)
            for key, value in settings.items():
                monkeypatch.setattr(target, key, value)

    return use


@pytest.fixture
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("the local encoder must not open a network connection")

    for target, attribute in (
        (socket, "create_connection"),
        (socket, "getaddrinfo"),
        (socket.socket, "connect"),
        (socket.socket, "connect_ex"),
    ):
        monkeypatch.setattr(target, attribute, refuse)


def test_vendored_files_are_the_pinned_ones():
    from thoughtpins.memory.embeddings import MODEL_SHA256, PREPROCESSING_SHA256, _hash_file

    assert _hash_file(MODEL_DIR / "model.onnx") == MODEL_SHA256
    for name, digest in PREPROCESSING_SHA256.items():
        assert _hash_file(MODEL_DIR / name) == digest, name
    # The one change from upstream: sentence-transformers' own max_seq_length.
    assert json.loads((MODEL_DIR / "tokenizer_config.json").read_text(encoding="utf-8"))["max_length"] == 256


def test_the_local_encoder_reproduces_sentence_transformers_offline(provider, no_network):
    # The runtime installs only where onnxruntime publishes wheels (see pyproject.toml).
    pytest.importorskip("fastembed")
    from thoughtpins.memory.embeddings import MODEL, REVISION, DedicatedEncoder

    reference = json.loads(REFERENCE.read_text(encoding="utf-8"))
    assert (reference["model"], reference["revision"]) == (MODEL, REVISION)
    # Texts past the 256-token limit pin truncation, not only the weights.
    assert max(reference["tokens"]) > reference["max_seq_length"] == 256
    provider("local")

    encoder = DedicatedEncoder(_refuse_hosted, offline_only=True)
    vectors = encoder.encode(reference["texts"])

    assert encoder.status() == {
        "dense": "available",
        "reason": "verified",
        "actual_dimension": 384,
        "embedding_identity": encoder.identity,
        "lexical_fallback": True,
        "synthetic_fallback": False,
    }
    assert len(encoder.identity) == 64
    for text, ours, expected in zip(reference["texts"], vectors, reference["vectors"], strict=True):
        assert max(abs(a - b) for a, b in zip(ours, expected, strict=True)) < 1e-6, text[:40]


def _tamper_tokenizer(directory: Path) -> None:
    path = directory / "tokenizer_config.json"
    path.write_text(
        path.read_text(encoding="utf-8").replace('"max_length": 256', '"max_length": 512'), encoding="utf-8"
    )


def _drop_weights(directory: Path) -> None:
    (directory / "model.onnx").unlink()


@pytest.mark.parametrize(
    "damage", [_tamper_tokenizer, _drop_weights], ids=["tampered-preprocessing", "missing-weights"]
)
def test_a_changed_or_missing_file_leaves_the_encoder_unavailable(provider, tmp_path, damage):
    from thoughtpins.memory.embeddings import DedicatedEncoder, EmbeddingUnavailable

    copy = tmp_path / "model"
    copy.mkdir()
    for item in MODEL_DIR.iterdir():
        try:
            os.link(item, copy / item.name)
        except OSError:
            shutil.copy2(item, copy / item.name)
    (copy / "tokenizer_config.json").unlink()
    shutil.copy2(MODEL_DIR / "tokenizer_config.json", copy / "tokenizer_config.json")
    damage(copy)
    provider("local", LOCAL_EMBEDDING_PATH=str(copy))

    encoder = DedicatedEncoder(_refuse_hosted)

    assert (encoder.available, encoder.reason, encoder.identity) == (False, "local_encoder_unavailable", "unavailable")
    assert encoder.status()["dense"] == "unavailable"
    assert encoder.status()["synthetic_fallback"] is False
    with pytest.raises(EmbeddingUnavailable):
        encoder.encode(["no vector may stand in for this"])


def test_verified_files_whose_runtime_fails_lend_no_identity(provider, monkeypatch):
    fastembed = pytest.importorskip("fastembed")
    from thoughtpins.memory.embeddings import DedicatedEncoder

    def broken_runtime(*args, **kwargs):
        raise RuntimeError("onnxruntime could not create a session")

    monkeypatch.setattr(fastembed, "TextEmbedding", broken_runtime)
    provider("local")

    encoder = DedicatedEncoder(_refuse_hosted)

    # The hashes passed, but no working encoder stands behind them.
    assert (encoder.available, encoder.reason, encoder.identity) == (False, "local_encoder_unavailable", "unavailable")


def test_an_unavailable_encoder_keeps_its_reason_after_use(provider, tmp_path):
    from thoughtpins.memory.embeddings import DedicatedEncoder, EmbeddingUnavailable

    provider("local", LOCAL_EMBEDDING_PATH=str(tmp_path / "absent"))
    encoder = DedicatedEncoder(_refuse_hosted)
    with pytest.raises(EmbeddingUnavailable):
        encoder.encode(["a search"])
    # Health must still say why, not that one embed failed.
    assert encoder.status()["reason"] == "local_encoder_unavailable"


def test_equivalent_base_urls_share_one_hosted_identity(provider):
    from thoughtpins.memory.embeddings import DedicatedEncoder

    identities = set()
    for url in ("https://api.openai.com/v1", "https://API.openai.com/v1/", ""):
        provider("openai", OPENAI_BASE_URL=url)
        identities.add(DedicatedEncoder(_refuse_hosted).identity)
    # An api service and a worker that spell the same endpoint differently must
    # still search the collection the other one fills.
    assert len(identities) == 1
    provider("openai", OPENAI_BASE_URL="https://proxy.example.invalid/v1")
    assert DedicatedEncoder(_refuse_hosted).identity not in identities


def test_an_unsupported_backend_or_missing_directory_is_unavailable(provider, tmp_path):
    from thoughtpins.memory.embeddings import DedicatedEncoder

    provider("local", LOCAL_EMBEDDING_BACKEND="sentence-transformers")
    assert DedicatedEncoder(_refuse_hosted).reason == "local_encoder_unavailable"
    provider("local", LOCAL_EMBEDDING_PATH=str(tmp_path / "absent"))
    assert DedicatedEncoder(_refuse_hosted).reason == "local_encoder_unavailable"


def test_offline_only_refuses_a_hosted_configuration(provider):
    from thoughtpins.memory.embeddings import DedicatedEncoder, EmbeddingUnavailable

    provider("openai")
    with pytest.raises(EmbeddingUnavailable):
        DedicatedEncoder(_refuse_hosted, offline_only=True)


def test_a_hosted_failure_raises_a_fixed_error_and_never_a_fake_vector(provider, monkeypatch):
    from thoughtpins.memory.embeddings import DedicatedEncoder, EmbeddingUnavailable

    provider("openai", OPENAI_EMBEDDING_DIMENSIONS=2)
    answers: list = [ConnectionError("provider echoed 'a private sentence'"), [[0.0, 0.0]], [[3.0, 4.0]]]

    def hosted(texts):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    encoder = DedicatedEncoder(hosted)
    assert (encoder.reason, encoder.available) == ("not_checked", False)
    for _ in range(2):
        with pytest.raises(EmbeddingUnavailable) as raised:
            encoder.encode(["a private sentence"])
        assert "private" not in str(raised.value)
        assert (encoder.reason, encoder.available) == ("embedding_failed", False)
    assert encoder.encode(["a private sentence"]) == [[0.6, 0.8]]
    assert (encoder.reason, encoder.available) == ("verified", True)


def test_a_usage_budget_pause_is_not_reported_as_a_provider_failure(provider):
    from thoughtpins.memory.embeddings import DedicatedEncoder
    from thoughtpins.usage import UsageBudgetExceeded

    provider("openai")

    def hosted(texts):
        raise UsageBudgetExceeded("user")

    with pytest.raises(UsageBudgetExceeded):
        DedicatedEncoder(hosted).encode(["paused"])


def test_the_hosted_identity_changes_with_anything_that_changes_meaning(provider):
    from thoughtpins.memory.embeddings import DedicatedEncoder

    provider("openai", OPENAI_EMBEDDING_MODEL="text-embedding-3-small", OPENAI_EMBEDDING_DIMENSIONS=1536)
    baseline = DedicatedEncoder(_refuse_hosted).identity
    assert DedicatedEncoder(_refuse_hosted).identity == baseline
    for change in (
        {"OPENAI_EMBEDDING_MODEL": "text-embedding-3-large"},
        {"OPENAI_EMBEDDING_DIMENSIONS": 512},
        {"OPENAI_BASE_URL": "https://embeddings.example.invalid/v1"},
    ):
        provider("openai", **change)
        assert DedicatedEncoder(_refuse_hosted).identity != baseline, change
        provider("openai", OPENAI_EMBEDDING_MODEL="text-embedding-3-small", OPENAI_EMBEDDING_DIMENSIONS=1536)


@pytest.mark.parametrize(
    "vectors, count, dimension",
    [
        ([[0.0, 0.0]], 1, 2),
        ([[math.nan, 1.0]], 1, 2),
        ([[math.inf, 1.0]], 1, 2),
        ([[True, 1.0]], 1, 2),
        ([[1.0, 2.0, 3.0]], 1, 2),
        ([[1.0, 2.0]], 2, 2),
    ],
    ids=["zero", "nan", "inf", "bool", "wrong-dimension", "wrong-count"],
)
def test_validate_vectors_refuses_what_cannot_be_a_real_embedding(vectors, count, dimension):
    from thoughtpins.memory.embeddings import EmbeddingUnavailable, validate_vectors

    with pytest.raises(EmbeddingUnavailable):
        validate_vectors(vectors, count, dimension)


def test_validate_vectors_returns_unit_length_copies():
    from thoughtpins.memory.embeddings import validate_vectors

    original = [[3.0, 4.0], [0.0, 2.0]]
    assert validate_vectors(original, 2, 2) == [[0.6, 0.8], [0.0, 1.0]]
    assert original == [[3.0, 4.0], [0.0, 2.0]]
