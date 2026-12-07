"""Our own benchmarks don't get to cheat.

Three checks that a measurement reflects retrieval, not an accident of how it
was taken: a re-rank from recorded signals keeps full precision; the
public-domain evaluator's candidate order cannot depend on where the target
sits; and benchmark BM25 scores are bit-identical under any hash seed.
"""

from __future__ import annotations

import os
import subprocess
import sys
from datetime import date
from pathlib import Path

from thoughtpins.memory.search_types import SearchResult

SRC = Path(__file__).resolve().parents[1] / "src"


def _candidate(memory_id: str, base: float) -> SearchResult:
    return SearchResult(
        memory_id=memory_id,
        text="Planned the harbour market launch with Priya.",
        memory_type="event",
        local_date="2026-06-01",
        confidence="high",
        sensitivity="normal",
        source_entry_id=memory_id,
        score=base,
        retrieval_sources=["lexical"],
        source_ranks={"lexical": 1},
    )


def test_a_rerank_from_recorded_signals_keeps_near_equal_bases_in_order():
    from thoughtpins.memory.ranking import clone_candidates_for_rerank, rerank_results

    query, today = "harbour market launch", date(2026, 12, 7)
    # Both bases round to 0.5123; "higher" is genuinely ahead.
    first = rerank_results(
        [_candidate("higher", 0.512349), _candidate("lower", 0.512341)], query=query, limit=2, as_of_date=today
    )
    assert [result.memory_id for result in first] == ["higher", "lower"]

    # A replay need not see candidates in the order the first ranking returned them.
    replay = clone_candidates_for_rerank(list(reversed(first)))
    replayed = rerank_results(replay, query=query, limit=2, as_of_date=today)

    assert [result.memory_id for result in replayed] == ["higher", "lower"]


def test_signals_recorded_before_full_precision_still_replay():
    from thoughtpins.memory.ranking import clone_candidates_for_rerank

    older = _candidate("older", 0.9)
    older.ranking_signals = {"base": 0.5123}
    unscored = _candidate("unscored", 0.42)

    assert [clone.score for clone in clone_candidates_for_rerank([older, unscored])] == [0.5123, 0.42]


def _passages(count: int):
    from thoughtpins.memory.public_domain_eval import CatalogBook, SocialPassage

    texts = [
        "The ferryman spoke of copper lanterns and the harbour at dawn.",
        "Nothing here mentions the harbour; it is a letter about wheat prices.",
        "Copper lanterns lined the harbour wall where the ferryman waited.",
        "An inventory of furniture, carpets and a broken clock.",
        "She remembered the harbour, the lanterns, and the ferryman's song.",
        "A sermon on patience, delivered in winter.",
    ]
    return [
        SocialPassage(
            book=CatalogBook(book_id=100 + index, title=f"Book {index}", authors="", subjects="", bookshelves=""),
            text=texts[index % len(texts)],
            speaker="",
            query_terms=("ferryman", "copper", "lanterns", "harbour"),
            first_person_ratio=0.5,
            content_sha256=f"{index}",
        )
        for index in range(count)
    ]


def test_the_public_domain_pool_order_does_not_depend_on_the_target():
    from thoughtpins.memory.public_domain_eval import _candidate_pool

    passages = _passages(6)
    # Every passage carries the same query, so only the target's position differs.
    orders = []
    for target_index in range(len(passages)):
        pool = _candidate_pool(passages, target_index, size=len(passages))
        orders.append({result.memory_id: result.source_ranks["public_domain_lexical"] for result in pool})

    assert all(order == orders[0] for order in orders)
    # A target with none of the query's words is not handed rank 1 for being the target.
    unrelated = _candidate_pool(passages, 3, size=len(passages))
    assert next(r for r in unrelated if r.memory_id == "book:103").source_ranks["public_domain_lexical"] != 1


def test_benchmark_bm25_scores_are_bit_identical_under_any_hash_seed():
    code = (
        "from thoughtpins.memory.benchmark_retrieval import rank_documents_bm25;"
        "docs=['the harbour market at dawn with copper lanterns','priya planned the launch near the harbour',"
        "'copper budget review and quarterly report','lanterns market harbour launch priya copper dawn'];"
        "print(repr(rank_documents_bm25('harbour copper lanterns launch priya dawn market', docs)))"
    )
    outputs = set()
    for seed in range(6):
        env = {**os.environ, "PYTHONHASHSEED": str(seed), "PYTHONPATH": str(SRC)}
        outputs.add(subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True).stdout)
    assert len(outputs) == 1, outputs
