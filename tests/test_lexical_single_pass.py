"""The ranker reads each candidate's evidence once for its three lexical signals.

``_calibrated_score`` used to tokenise a candidate's evidence three times and
normalise it twice: once each for the lexical, phrase and proximity signals,
with the lexical signal recomputing the other two inside it. One pass now
yields all three. It is a pure refactor, so it is held to a verbatim copy of the
three-pass code, compared as exact floats, on several thousand generated pairs.
"""

from __future__ import annotations

import random
import re
from datetime import date

import pytest

from thoughtpins.memory import search_analysis
from thoughtpins.memory.search_analysis import _analyze_query, _proximity_score, _token_sequence
from thoughtpins.memory.search_types import QueryAnalysis, SearchResult

# --- The three-pass code as it stood at be36fdf, kept verbatim as the reference ---


def _reference_normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").lower()).strip()


def _reference_token_score(text: str, query_tokens: set[str]) -> float:
    if not query_tokens:
        return 0.0
    haystack = set(_token_sequence(text))
    if not haystack:
        return 0.0
    overlap = len(query_tokens & haystack)
    if overlap == 0:
        return 0.0
    return min(0.9, 0.45 + (overlap / max(len(query_tokens), 1)) * 0.45)


def _reference_phrase_score(text: str, analysis: QueryAnalysis) -> float:
    if not analysis.phrases:
        return 0.0
    normalized = _reference_normalize_text(text)
    if not normalized:
        return 0.0
    matched = 0
    weighted = 0.0
    for phrase in analysis.phrases:
        if phrase and phrase in normalized:
            matched += 1
            weighted += min(1.0, 0.45 + len(_token_sequence(phrase)) * 0.10)
    if matched == 0:
        return 0.0
    return min(1.0, weighted / max(len(analysis.phrases), 1))


def _reference_lexical_signal(text: str, analysis: QueryAnalysis) -> float:
    token_score = _reference_token_score(text, analysis.tokens)
    if token_score == 0:
        return max(_reference_phrase_score(text, analysis), 0.0)
    phrase = _reference_phrase_score(text, analysis)
    proximity = _proximity_score(_token_sequence(text), analysis.tokens)
    return min(1.0, (0.70 * token_score) + (0.18 * phrase) + (0.12 * proximity))


def _reference_components(text: str, analysis: QueryAnalysis) -> tuple[float, float, float]:
    return (
        _reference_lexical_signal(text, analysis),
        _reference_phrase_score(text, analysis),
        _proximity_score(_token_sequence(text), analysis.tokens),
    )


# --- Generated texts and queries -------------------------------------------------

_VOCABULARY = (
    "harbour market lease tide tables copper lantern atlas cafe priya northstar launch quarterly budget "
    "violet proposal maple report quartz draft cedar outline q3-plan v2_notes 2026 7pm "
    "the a of and to in is was were it with on at for by from über café naïve 日本 emoji🙂"
).split()


def _sentence(rng: random.Random, low: int, high: int) -> str:
    words = [rng.choice(_VOCABULARY) for _ in range(rng.randint(low, high))]
    punctuation = rng.choice(["", ".", ",", "!", "  ", "\n"])
    return f" {punctuation}".join(" ".join(words[i : i + 4]) for i in range(0, len(words), 4))


def _pairs(count: int) -> list[tuple[str, str]]:
    rng = random.Random(20261207)
    pairs = [
        ("", ""),
        ("", "harbour market"),
        ("Walked the harbour market", ""),
        ("the and of", "the and of"),
        ("Walked the Harbour Market with Priya", '"harbour market" priya'),
        ("copper lantern at Atlas Cafe, copper lantern again", "copper lantern atlas cafe"),
    ]
    for _ in range(count):
        text = _sentence(rng, 0, 60)
        query = _sentence(rng, 1, 9)
        if rng.random() < 0.3 and text.split():
            start = rng.randrange(len(text.split()))
            query = f'"{" ".join(text.split()[start : start + rng.randint(2, 4)])}" {query}'
        pairs.append((text, query))
    return pairs


@pytest.mark.parametrize("chunk", range(4))
def test_one_pass_matches_the_three_pass_reference_exactly(chunk):
    from thoughtpins.memory.search_analysis import _lexical_components

    pairs = _pairs(3_000)[chunk::4]
    for text, query in pairs:
        analysis = _analyze_query(query)
        assert _lexical_components(text, analysis) == _reference_components(text, analysis), (text, query)


def test_the_calibrated_score_tokenises_and_normalises_the_evidence_once(monkeypatch):
    from thoughtpins.memory import ranking

    evidence = "Walked the Harbour Market with Priya and planned the Northstar launch over copper lanterns."
    seen = {"tokenised": 0, "normalised": 0}
    tokenise = search_analysis._token_sequence
    normalise = search_analysis._normalize_text

    def counting_tokenise(text: str) -> tuple[str, ...]:
        seen["tokenised"] += text == evidence
        return tokenise(text)

    def counting_normalise(text: str) -> str:
        seen["normalised"] += text == evidence
        return normalise(text)

    for module in (search_analysis, ranking):
        monkeypatch.setattr(module, "_token_sequence", counting_tokenise, raising=False)
        monkeypatch.setattr(module, "_normalize_text", counting_normalise, raising=False)
    monkeypatch.setattr(ranking, "build_ranking_evidence", lambda result: evidence)
    result = SearchResult(
        memory_id="m1",
        text=evidence,
        memory_type="event",
        local_date="2026-12-01",
        confidence="high",
        sensitivity="normal",
        source_entry_id="e1",
        score=0.5,
        retrieval_sources=["lexical"],
        source_ranks={"lexical": 1},
    )
    context = ranking._RankingContext.build("harbour market priya northstar launch", date(2026, 12, 7))

    ranking._calibrated_score(result, context, ranking.DEFAULT_RANKING_POLICY)

    assert seen == {"tokenised": 1, "normalised": 1}
