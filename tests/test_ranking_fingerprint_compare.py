"""The per-case digest names the reranks that moved, so a changed fingerprint is legible."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _script():
    spec = importlib.util.spec_from_file_location("ranking_fingerprint", ROOT / "scripts" / "ranking_fingerprint.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _write(path: Path, cases: list[tuple[str, int, list[str]]]) -> Path:
    path.write_text("".join(json.dumps({"harness": h, "call": c, "order": o}) + "\n" for h, c, o in cases))
    return path


def test_identical_runs_report_no_change(tmp_path, capsys):
    cases = [("longmemeval", 0, ["a", "b", "c"]), ("social", 0, ["x", "y"])]
    base, head = _write(tmp_path / "base.jsonl", cases), _write(tmp_path / "head.jsonl", cases)

    assert _script().compare_cases(base, head) == 0
    out = capsys.readouterr().out
    assert "longmemeval: 0 of 1 reranks changed order" in out
    assert "social: 0 of 1 reranks changed order" in out


def test_a_moved_case_is_named_with_its_first_difference(tmp_path, capsys):
    base = _write(tmp_path / "base.jsonl", [("litbank", 0, ["a", "b"]), ("litbank", 1, ["p", "q", "r", "s"])])
    head = _write(tmp_path / "head.jsonl", [("litbank", 0, ["a", "b"]), ("litbank", 1, ["p", "q", "s", "r"])])

    assert _script().compare_cases(base, head) == 1
    out = capsys.readouterr().out
    assert "litbank: 1 of 2 reranks changed order" in out
    assert "litbank #1: first difference at rank 3; top 3 ['p', 'q', 'r'] -> ['p', 'q', 's']" in out


def test_runs_that_made_different_reranks_are_not_compared_case_by_case(tmp_path, capsys):
    base = _write(tmp_path / "base.jsonl", [("social", 0, ["x"])])
    head = _write(tmp_path / "head.jsonl", [("social", 0, ["x"]), ("social", 1, ["y"])])

    assert _script().compare_cases(base, head) == 1
    assert "different reranks: 1 in base, 2 in head" in capsys.readouterr().out
