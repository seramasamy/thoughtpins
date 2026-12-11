"""Small deterministic lexical helpers used when semantic retrieval is unavailable."""

from __future__ import annotations

import re
import unicodedata

QUERY_STOP_WORDS = frozenset(
    {
        "a",
        "about",
        "all",
        "am",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "but",
        "by",
        "can",
        "did",
        "do",
        "does",
        "for",
        "from",
        "have",
        "hey",
        "how",
        "i",
        "in",
        "is",
        "it",
        "me",
        "my",
        "of",
        "on",
        "or",
        "remember",
        "show",
        "tell",
        "that",
        "the",
        "there",
        "to",
        "up",
        "was",
        "what",
        "when",
        "where",
        "who",
        "why",
        "with",
        "you",
        "your",
    }
)


def fold_for_matching(text: str) -> str:
    """Lowercase text and strip accents so the ASCII tokenizers can read it.

    The tokenizers only match ``[a-z0-9]``, so "José" used to become "jos" and
    "Zoë" no token at all. Compatibility decomposition also turns ligatures and
    full-width letters into plain ones; as a side effect "™" and superscript
    digits join the word before them. Scripts without a Latin decomposition,
    such as Chinese or Cyrillic, still produce no tokens and are left to vector
    search. ASCII text is returned exactly as ``str.lower`` gives it.
    """

    if text.isascii():
        return text.lower()
    # Only the non-ASCII runs need the slow path; long, mostly-English text
    # with a few curly quotes would otherwise pay for every character.
    return _NON_ASCII_RUN.sub(_fold_non_ascii, text).lower()


_NON_ASCII_RUN = re.compile(r"[^\x00-\x7f]+")


def _fold_non_ascii(match: re.Match[str]) -> str:
    # Decompose, fold case, then decompose again: folding can produce new
    # sequences ("İ" folds to "i" plus a dot above). Then drop the marks.
    folded = unicodedata.normalize("NFKD", unicodedata.normalize("NFKD", match.group()).casefold())
    return "".join(char for char in folded if not unicodedata.combining(char))


def context_tokens(text: str) -> set[str]:
    """Tokenize query text while retaining useful compound identifiers."""

    return {
        token
        for token in re.findall(r"[a-z0-9][a-z0-9_-]{2,}", fold_for_matching(text or ""))
        if token not in QUERY_STOP_WORDS
    }


def fallback_tokens(text: str) -> set[str]:
    """Tokenize text for the conservative local-answer fallback."""

    return {
        token
        for token in re.findall(r"[a-z0-9]+", fold_for_matching(text or ""))
        if len(token) > 2 and token not in QUERY_STOP_WORDS
    }
