"""The held-out local encoder evaluation runs offline and reproduces exactly.

Every figure is pinned: the encoder is pinned by hash, so any change to the
weights, preprocessing or runtime that moves a ranking shows up here. The
smallest score gap any metric depends on is 5e-5, far above the 1e-7 by which
ONNX Runtime and PyTorch differ, so the figures hold across platforms.
"""

from __future__ import annotations

import socket
from fractions import Fraction

import pytest


@pytest.fixture
def offline_local_encoder(monkeypatch):
    from thoughtpins.config import config

    for target in (config, type(config)):
        monkeypatch.setattr(target, "EMBEDDING_PROVIDER", "local")

    def refuse(*args, **kwargs):
        raise AssertionError("the evaluation must not open a network connection")

    for network, attribute in ((socket, "create_connection"), (socket, "getaddrinfo"), (socket.socket, "connect")):
        monkeypatch.setattr(network, attribute, refuse)


def _fraction(value: float, denominator: int) -> Fraction:
    count = round(value * denominator)
    assert abs(value - count / denominator) < 1e-12
    return Fraction(count, denominator)


def test_the_offline_encoder_evaluation_reproduces(offline_local_encoder):
    # The runtime installs only where onnxruntime publishes wheels (see pyproject.toml).
    pytest.importorskip("fastembed")
    from thoughtpins.memory.embedding_evaluation import evaluate

    report = evaluate()

    assert report["dataset_sha256"] == "e607f83aa570bfb4f74a683c94f374609107345b886070ad30ffb892ce16fc95"
    assert (report["sources"], report["tasks"], len(report["rows"])) == (60, 100, 200)
    assert (report["hosted_calls"], report["hosted_cost_usd"]) == (0, 0)
    assert report["encoder"]["reason"] == "verified"
    assert report["encoder"]["synthetic_fallback"] is False
    pinned = {
        # partition_mode: recall@3, top-1 accuracy, answerable abstention (of 30); abstention precision
        "development_dense": (20, 15, 28, Fraction(20, 48)),
        "held_out_dense": (23, 14, 29, Fraction(20, 49)),
        "development_lexical": (30, 30, 0, Fraction(0)),
        "held_out_lexical": (30, 30, 0, Fraction(0)),
    }
    for key, (recall, top, abstained, precision) in pinned.items():
        metrics = report["metrics"][key]
        assert (metrics["answerable"], metrics["unsupported"]) == (30, 20), key
        assert _fraction(metrics["recall_at_3"], 30) == Fraction(recall, 30), key
        assert _fraction(metrics["top_source_accuracy"], 30) == Fraction(top, 30), key
        assert _fraction(metrics["answerable_abstention_rate"], 30) == Fraction(abstained, 30), key
        assert metrics["unsupported_abstention_rate"] == (1.0 if key.endswith("dense") else 0.0), key
        assert abs(metrics["abstention_precision"] - float(precision)) < 1e-12, key


def test_the_evaluation_refuses_a_hosted_configuration(monkeypatch):
    from thoughtpins.config import config
    from thoughtpins.memory.embedding_evaluation import evaluate
    from thoughtpins.memory.embeddings import EmbeddingUnavailable

    for target in (config, type(config)):
        monkeypatch.setattr(target, "EMBEDDING_PROVIDER", "openai")
    with pytest.raises(EmbeddingUnavailable, match="Offline local encoder required"):
        evaluate()
