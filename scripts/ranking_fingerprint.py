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

When the rankings digest differs, write each rerank's order with
``--cases-output`` on both trees and compare the two files to see which cases
moved, and where:

    python scripts/ranking_fingerprint.py --src /tmp/base/src --cases-output reports/base-cases.jsonl
    python scripts/ranking_fingerprint.py --cases-output reports/head-cases.jsonl
    python scripts/ranking_fingerprint.py --compare reports/base-cases.jsonl reports/head-cases.jsonl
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
    parser.add_argument("--cases-output", type=Path, help="write each rerank's order, one JSON line per call")
    parser.add_argument(
        "--compare", nargs=2, type=Path, metavar=("BASE", "HEAD"), help="compare two --cases-output files"
    )
    args = parser.parse_args()
    if args.compare:
        return compare_cases(*args.compare)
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
    cases: list[dict[str, Any]] = []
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
            harness = current["harness"]
            order = [result.memory_id for result in ranked]
            cases.append({"harness": harness, "call": len(timings[harness]) - 1, "order": order})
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
    if args.cases_output:
        args.cases_output.parent.mkdir(parents=True, exist_ok=True)
        args.cases_output.write_text("".join(json.dumps(case) + "\n" for case in cases), encoding="utf-8")
    return 0


def compare_cases(base_path: Path, head_path: Path, *, shown: int = 10) -> int:
    """Print which reranks changed order between two runs; return 1 if any did."""

    def load(path: Path) -> dict[tuple[str, int], list[str]]:
        rows = (json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip())
        return {(row["harness"], row["call"]): row["order"] for row in rows}

    base, head = load(base_path), load(head_path)
    if base.keys() != head.keys():
        print(f"The runs made different reranks: {len(base)} in base, {len(head)} in head.")
        return 1
    changed = sorted(key for key in base if base[key] != head[key])
    totals: dict[str, list[int]] = {}
    for harness, _call in base:
        totals.setdefault(harness, [0, 0])[0] += 1
    for harness, _call in changed:
        totals[harness][1] += 1
    for harness, (total, moved) in sorted(totals.items()):
        print(f"{harness}: {moved} of {total} reranks changed order")
    for harness, call in changed[:shown]:
        before, after = base[(harness, call)], head[(harness, call)]
        first = next(
            (i for i, (a, b) in enumerate(zip(before, after, strict=False)) if a != b), min(len(before), len(after))
        )
        print(f"  {harness} #{call}: first difference at rank {first + 1}; top 3 {before[:3]} -> {after[:3]}")
    if len(changed) > shown:
        print(f"  ... and {len(changed) - shown} more")
    return 1 if changed else 0


if __name__ == "__main__":
    raise SystemExit(main())
