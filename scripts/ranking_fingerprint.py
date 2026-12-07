"""Fingerprint every calibrated score and final ranking the offline benchmarks produce.

A ranking refactor that claims to change nothing should leave this fingerprint
byte-identical. Every ``_calibrated_score`` result (as ``repr``, so the exact
float) and every ``rerank_results`` output order across LongMemEval (all
partitions), LitBank (all partitions) and the synthetic social benchmark is
hashed, along with each harness's report. Each rerank call is timed as well.

Compare two trees by pointing ``--src`` at each (for example a ``git archive``
of the base commit), and alternate the runs so machine drift affects both.
Fix ``PYTHONHASHSEED`` (any value) for every run: benchmark BM25 sums in set
order, so the last bit of some scores follows the hash seed. Rankings and
reports do not; that code is a pinned input of the published study.

    python scripts/prepare_memory_benchmarks.py
    export PYTHONHASHSEED=0
    python scripts/ranking_fingerprint.py --src /tmp/base/src --output reports/base-1.json
    python scripts/ranking_fingerprint.py --output reports/head-1.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import statistics
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CORPUS_ROOT = ROOT / ".tmp" / "benchmark-corpora"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--src", type=Path, default=ROOT / "src", help="the src/ directory to import thoughtpins from")
    parser.add_argument("--corpus-root", type=Path, default=DEFAULT_CORPUS_ROOT)
    parser.add_argument("--social-cases", type=int, default=5_000)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    sys.path.insert(0, str(args.src.resolve()))

    from thoughtpins.memory import litbank_benchmark, longmemeval_benchmark, ranking, social_benchmark

    long_path = args.corpus_root / "longmemeval-data" / "longmemeval_s_cleaned.json"
    litbank_path = args.corpus_root / "litbank" / "quotations" / "tsv"
    if not long_path.is_file() or not litbank_path.is_dir():
        print("External corpora are missing. Run scripts/prepare_memory_benchmarks.py first.")
        return 2

    digests = {"scores": hashlib.sha256(), "rankings": hashlib.sha256(), "reports": hashlib.sha256()}
    timings: dict[str, list[float]] = {}
    counts = {"rerank_calls": 0, "scored_candidates": 0}
    current = {"harness": ""}
    calibrated = ranking._calibrated_score

    def recording_score(result: Any, context: Any, policy: Any) -> float:
        score = calibrated(result, context, policy)
        digests["scores"].update(f"{result.memory_id}|{score!r}\n".encode())
        counts["scored_candidates"] += 1
        return score

    ranking._calibrated_score = recording_score

    def timed(original: Any) -> Any:
        def rerank(results: Any, **kwargs: Any) -> Any:
            started = time.perf_counter()
            ranked = original(results, **kwargs)
            timings.setdefault(current["harness"], []).append(time.perf_counter() - started)
            digests["rankings"].update(("|".join(result.memory_id for result in ranked) + "\n").encode())
            counts["rerank_calls"] += 1
            return ranked

        return rerank

    for module in (longmemeval_benchmark, litbank_benchmark, social_benchmark):
        module.rerank_results = timed(module.rerank_results)  # type: ignore[attr-defined]

    runs = [
        ("longmemeval", lambda: longmemeval_benchmark.evaluate_longmemeval(long_path, partition=None).as_dict()),
        ("litbank", lambda: litbank_benchmark.evaluate_litbank(litbank_path, partition=None).as_dict()),
        ("social", lambda: social_benchmark.run_social_benchmark(case_count=args.social_cases).as_dict()),
    ]
    reports: dict[str, Any] = {}
    for name, run in runs:
        current["harness"] = name
        reports[name] = run()
        digests["reports"].update(f"{name}|{json.dumps(reports[name], sort_keys=True)}\n".encode())

    summary = {
        **{f"{name}_sha256": digest.hexdigest() for name, digest in digests.items()},
        "python_hash_seed": os.environ.get("PYTHONHASHSEED", "random"),
        **counts,
        "rerank_ms": {
            name: {
                "calls": len(values),
                "median": round(statistics.median(values) * 1000, 4),
                "p95": round(sorted(values)[int(len(values) * 0.95) - 1] * 1000, 4),
                "total": round(sum(values) * 1000, 1),
            }
            for name, values in timings.items()
        },
    }
    rendered = json.dumps(summary, indent=2, sort_keys=True)
    print(rendered)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
