"""Small deterministic source/person/template-held-out local retrieval evaluation.

Evaluation only; no product database, provider, generated answer or promotion.
Run it with ``python -m pytest tests/test_embedding_evaluation.py``.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from typing import Any, TypedDict

from thoughtpins.memory.embeddings import DedicatedEncoder, EmbeddingUnavailable

TEMPLATES = (
    ("development", "{name} promised to deliver the {item} on Monday.", "What did {name} agree to deliver?"),
    ("development", "{name} saved a reading note about {item}.", "Which topic did {name} save for reading?"),
    ("development", "{name} moved the discussion of {item} to Tuesday.", "What discussion did {name} reschedule?"),
    ("held_out", "The meeting location for {name}'s {item} review is Cedar Hall.", "Where is {name}'s review?"),
    (
        "held_out",
        "An article selected by {name} disputes the claim about {item}.",
        "What did the article chosen by {name} question?",
    ),
    (
        "held_out",
        "The corrected deadline from {name} for {item} is Friday, superseding Thursday.",
        "What is the updated due date given by {name}?",
    ),
)
ITEMS = (
    "orchid plan",
    "copper budget",
    "violet proposal",
    "maple report",
    "quartz draft",
    "cedar outline",
    "silver agenda",
    "amber design",
    "willow summary",
    "coral schedule",
)


class _EvaluationCase(TypedDict):
    query: str
    expected: str | None
    partition: str


def dataset() -> tuple[list[dict[str, str]], list[_EvaluationCase]]:
    sources = []
    cases: list[_EvaluationCase] = []
    for group, (partition, body, question) in enumerate(TEMPLATES):
        for index, item in enumerate(ITEMS):
            name = f"Person{group}{index}"
            source_id = f"source-{group}-{index}"
            text = body.format(name=name, item=item)
            sources.append({"source_id": source_id, "text": text, "partition": partition})
            cases.append({"query": question.format(name=name), "expected": source_id, "partition": partition})
    for partition in ("development", "held_out"):
        for index in range(20):
            cases.append(
                {
                    "query": f"What is Unknown{partition}{index}'s passport number?",
                    "expected": None,
                    "partition": partition,
                }
            )
    return sources, cases


def _refuse_hosted(_texts: list[str]) -> list[list[float]]:
    raise EmbeddingUnavailable("Offline local encoder required")


def evaluate() -> dict[str, Any]:
    """Construct the reviewed offline encoder; callers cannot inject an encoder.

    Hosted configurations refuse before encoding. The fixed hosted refusal also
    fails closed if configuration changes during construction. Zero hosted-use
    fields follow from this restricted execution path, not caller metadata.
    """
    encoder = DedicatedEncoder(_refuse_hosted, offline_only=True)
    if not encoder.available:
        raise EmbeddingUnavailable("Offline local encoder unavailable")
    sources, cases = dataset()
    digest = hashlib.sha256(json.dumps([sources, cases], sort_keys=True).encode("utf-8")).hexdigest()
    vectors = encoder.encode([source["text"] for source in sources])
    rows: list[dict[str, Any]] = []
    for case in cases:
        started = time.perf_counter()
        query = encoder.encode([case["query"]])[0]
        dense = [sum(a * b for a, b in zip(query, vector, strict=True)) for vector in vectors]
        dense_elapsed = (time.perf_counter() - started) * 1000
        started = time.perf_counter()
        tokens = set(re.findall(r"\w+", case["query"].lower()))
        lexical = [len(tokens & set(re.findall(r"\w+", source["text"].lower()))) for source in sources]
        lexical_elapsed = (time.perf_counter() - started) * 1000
        for mode, scores in (("dense", dense), ("lexical", lexical)):
            order = sorted(range(len(sources)), key=lambda index: (-scores[index], sources[index]["source_id"]))
            expected = case["expected"]
            selected = sources[order[0]]
            rows.append(
                {
                    "partition": case["partition"],
                    "mode": mode,
                    "expected": expected,
                    "top_source": selected["source_id"],
                    "recall_at_3": expected in [sources[i]["source_id"] for i in order[:3]] if expected else None,
                    "abstained": scores[order[0]] < (0.6 if mode == "dense" else 2),
                    "top_score": float(scores[order[0]]),
                    "elapsed_ms": dense_elapsed if mode == "dense" else lexical_elapsed,
                    "passage_version": hashlib.sha256(selected["text"].encode("utf-8")).hexdigest(),
                }
            )
    metrics = {}
    for mode in ("dense", "lexical"):
        for partition in ("development", "held_out"):
            scored = [r for r in rows if r["mode"] == mode and r["partition"] == partition]
            positive = [r for r in scored if r["expected"]]
            negative = [r for r in scored if not r["expected"]]
            latency = sorted(r["elapsed_ms"] for r in scored)
            metrics[f"{partition}_{mode}"] = {
                "answerable": len(positive),
                "unsupported": len(negative),
                "recall_at_3": sum(r["recall_at_3"] for r in positive) / len(positive),
                "top_source_accuracy": sum(r["expected"] == r["top_source"] for r in positive) / len(positive),
                "unsupported_abstention_rate": sum(r["abstained"] for r in negative) / len(negative),
                "answerable_abstention_rate": sum(r["abstained"] for r in positive) / len(positive),
                "abstention_precision": sum(r["abstained"] for r in negative)
                / max(1, sum(r["abstained"] for r in scored)),
                "p50_ms": latency[len(latency) // 2],
                "p95_ms": latency[int(len(latency) * 0.95) - 1],
            }
    return {
        "dataset_sha256": digest,
        "sources": len(sources),
        "tasks": len(cases),
        "encoder": encoder.status(),
        "metrics": metrics,
        "hosted_calls": 0,
        "hosted_cost_usd": 0,
        "generated_answer_quality": "unrun",
        "rows": rows,
    }
