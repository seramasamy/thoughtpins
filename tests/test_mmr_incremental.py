"""Diversification keeps a running best similarity instead of recomputing it.

Each selection round used to compare every remaining candidate with every item
already selected, so a limit-160 rerank cost seconds of CPU per chat message.
Only the newest selection can raise a candidate's highest similarity, so the
selection now keeps that value per candidate. It is a pure speedup, so it is
held to a verbatim copy of the old loop, compared exactly on generated pools
that include tied scores, identical texts and shared source entries.
"""

from __future__ import annotations

import random
from datetime import date

import pytest

from thoughtpins.memory import ranking
from thoughtpins.memory.ranking import (
    DEFAULT_RANKING_POLICY,
    RankingPolicy,
    _ensure_narrative_coverage,
    _ensure_query_aspect_coverage,
    _jaccard,
    _maximal_marginal_relevance,
    _RankingContext,
)
from thoughtpins.memory.search_analysis import _tokens
from thoughtpins.memory.search_types import SearchResult

AS_OF = date(2026, 12, 10)

# --- The selection loop as it stood before the running maximum, kept verbatim ---


def _reference_mmr(
    candidates: list[SearchResult],
    limit: int,
    context: _RankingContext,
    policy: RankingPolicy,
) -> list[SearchResult]:
    if len(candidates) <= limit:
        return candidates[:limit]

    all_candidates = candidates[:]
    selected: list[SearchResult] = []
    remaining = candidates[:]
    token_cache = {
        candidate.memory_id: _tokens(f"{candidate.text} {candidate.evidence_text}") for candidate in candidates
    }
    lambda_score = policy.diversity_lambda if policy.diversity_lambda is not None else 1.0
    requested_facets = context.requested_facets()
    covered_facets: set[str] = set()

    while remaining and len(selected) < limit:
        if not selected:
            first = remaining.pop(0)
            selected.append(first)
            covered_facets.update(context.facets(first))
            continue
        best_index = 0
        best_score = float("-inf")
        for index, candidate in enumerate(remaining):
            similarity = max(
                _jaccard(token_cache[candidate.memory_id], token_cache[chosen.memory_id]) for chosen in selected
            )
            mmr_score = (lambda_score * candidate.score) - ((1 - lambda_score) * similarity)
            if policy.narrative_coverage and requested_facets:
                marginal_facets = (context.facets(candidate) & requested_facets) - covered_facets
                mmr_score += 0.24 * (len(marginal_facets) / len(requested_facets))
            if any(
                candidate.source_entry_id and candidate.source_entry_id == chosen.source_entry_id for chosen in selected
            ):
                mmr_score -= 0.025
            if mmr_score > best_score:
                best_index = index
                best_score = mmr_score
        chosen = remaining.pop(best_index)
        selected.append(chosen)
        covered_facets.update(context.facets(chosen))

    if not policy.aspect_coverage:
        return _ensure_narrative_coverage(selected, all_candidates, context, policy)
    selected = _ensure_query_aspect_coverage(selected, all_candidates, token_cache, context, limit)
    return _ensure_narrative_coverage(selected, all_candidates, context, policy)


# --- Generated pools ----------------------------------------------------------------

_WORDS = (
    "maya priya steve sarah koyo harbour market launch review budget festival lantern copper atlas "
    "said told because met cafe office dinner plan quarterly report rumour apparently decided"
).split()
_QUERIES = (
    "what did Steve and Sarah say about the festival and why",
    "where did I meet Maya",
    "launch review budget",
    "harbour market",
    "",
)


def _pool(rng: random.Random, size: int) -> list[SearchResult]:
    texts = [" ".join(rng.choice(_WORDS) for _ in range(rng.randint(0, 12))) for _ in range(max(1, size // 3))]
    scores = [round(rng.random(), 2) for _ in range(max(1, size // 4))]
    pool: list[SearchResult] = []
    for index in range(size):
        # Drawing from small sets makes identical texts and tied scores common.
        text = rng.choice(texts)
        pool.append(
            SearchResult(
                memory_id=f"m{index}",
                text=text,
                memory_type=rng.choice(["event", "quote", "relationship", "decision"]),
                local_date=rng.choice(["", "2026-11-01", "2026-12-09"]),
                confidence=rng.choice(["observed_by_user", "hearsay_from_person"]),
                sensitivity="personal",
                source_entry_id=rng.choice(["", f"e{index % 7}", f"e{index}"]),
                score=rng.choice(scores),
                entity_names=rng.sample(["Maya", "Steve", "Sarah"], rng.randint(0, 2)),
                evidence_text=rng.choice(["", text, rng.choice(texts)]),
                predicate=rng.choice(["", "", "met_at", "said"]),
            )
        )
    return pool


def _ids(results: list[SearchResult]) -> list[str]:
    return [result.memory_id for result in results]


@pytest.mark.parametrize("seed", range(40))
def test_the_running_maximum_selects_exactly_what_the_full_comparison_did(seed: int):
    rng = random.Random(seed)
    size = rng.choice([5, 12, 40, 90])
    limit = rng.choice([1, 2, 4, 10, 30, 60])
    query = rng.choice(_QUERIES)
    policy = rng.choice(
        [
            DEFAULT_RANKING_POLICY,
            RankingPolicy(name="no-aspects", aspect_coverage=False),
            RankingPolicy(name="no-narrative", narrative_coverage=False),
            RankingPolicy(name="all-relevance", diversity_lambda=1.0),
            RankingPolicy(name="all-diversity", diversity_lambda=0.0),
        ]
    )
    pool = sorted(_pool(rng, size), key=lambda result: (result.score, result.local_date), reverse=True)
    context = _RankingContext.build(query, AS_OF)

    expected = _reference_mmr(pool[:], limit, context, policy)
    actual = _maximal_marginal_relevance(pool[:], limit, context, policy)

    assert _ids(actual) == _ids(expected)


def test_identical_texts_with_tied_scores_select_the_same_order():
    pool = [
        SearchResult(
            memory_id=f"m{index}",
            text="Lunch with Sam at the cafe",
            memory_type="event",
            local_date="2026-11-01",
            confidence="observed_by_user",
            sensitivity="personal",
            source_entry_id=f"e{index % 2}",
            score=0.7,
        )
        for index in range(8)
    ]
    context = _RankingContext.build("where did Sam go", AS_OF)

    expected = _reference_mmr(pool[:], 5, context, DEFAULT_RANKING_POLICY)
    actual = _maximal_marginal_relevance(pool[:], 5, context, DEFAULT_RANKING_POLICY)

    assert _ids(actual) == _ids(expected)


def test_each_round_compares_candidates_with_the_newest_selection_only(monkeypatch):
    """The cost now grows with pool size times limit, not times limit squared."""
    calls = {"count": 0}

    def counting_jaccard(left: set[str], right: set[str]) -> float:
        calls["count"] += 1
        return _jaccard(left, right)

    monkeypatch.setattr(ranking, "_jaccard", counting_jaccard)
    pool = sorted(_pool(random.Random(7), 200), key=lambda result: result.score, reverse=True)
    context = _RankingContext.build("launch review budget", AS_OF)

    _maximal_marginal_relevance(pool, 50, context, DEFAULT_RANKING_POLICY)

    assert calls["count"] <= 50 * 200
