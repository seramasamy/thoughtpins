"""A saved entry whose processing failed is resumed, never reported as done.

A provider outage during extraction leaves the entry saved and queued. The job
used to be marked completed with no memories, the relay skipped it, and a
second delivery met the saved text as a duplicate. These tests drive the real
job runner and ingestion pipeline against the database, with only the
classifier and extractor faked.
"""

from __future__ import annotations

import pytest


class _ProviderStatusError(RuntimeError):
    def __init__(self, status_code: int):
        super().__init__("provider failure")
        self.status_code = status_code


class _Extractor:
    """Fails with each scripted status in turn, then extracts one memory."""

    def __init__(self, *failures: int):
        self.failures = list(failures)
        self.calls = 0

    def __call__(self, text, local_datetime):
        from thoughtpins.llm import ExtractedMemory, ExtractionResult

        self.calls += 1
        if self.failures:
            raise _ProviderStatusError(self.failures.pop(0))
        return ExtractionResult(memories=[ExtractedMemory(memory_type="event", text=text)])


@pytest.fixture
def pipeline(isolated_db, monkeypatch):
    from thoughtpins.config import config

    for target in (config, type(config)):
        monkeypatch.setattr(target, "INGESTION_MAX_RETRIES", 3)
    monkeypatch.setattr(
        "thoughtpins.ingestion.pipeline.classify_message", lambda text: {"type": "journal_entry", "intent": "test"}
    )

    def install(extractor: _Extractor) -> _Extractor:
        monkeypatch.setattr("thoughtpins.ingestion.pipeline.extract_from_entry", extractor)
        return extractor

    return install


def _job(text: str = "Lent Priya the atlas on Tuesday.") -> tuple[str, str]:
    from thoughtpins.jobs import create_ingestion_job
    from thoughtpins.store import get_session
    from thoughtpins.users import register_user

    user = register_user(email=f"resume-{abs(hash(text))}@example.invalid")
    with get_session() as session:
        job = create_ingestion_job(session, user_id=user.id, text=text, source="api")
        return user.id, job.id


def _state(user_id: str, job_id: str) -> dict:
    from thoughtpins.db import IngestionJob, Memory, RawEntry
    from thoughtpins.store import get_session

    with get_session() as session:
        job = session.get(IngestionJob, job_id)
        entries = session.query(RawEntry).filter(RawEntry.user_id == user_id).all()
        return {
            "job": job.status,
            "entries": [entry.processed_status for entry in entries],
            "memories": session.query(Memory).filter(Memory.user_id == user_id).count(),
            "job_entry": job.entry_id,
            "entry_ids": [entry.id for entry in entries],
        }


def test_an_outage_then_recovery_resumes_the_same_entry(pipeline):
    from thoughtpins.jobs import run_ingestion_job

    extractor = pipeline(_Extractor(503))
    user_id, job_id = _job()

    run_ingestion_job(job_id, user_id)
    first = _state(user_id, job_id)
    assert (first["job"], first["entries"], first["memories"]) == ("retry", ["queued"], 0)

    run_ingestion_job(job_id, user_id)  # the relay's next delivery
    second = _state(user_id, job_id)
    assert (second["job"], second["entries"], second["memories"]) == ("completed", ["completed"], 1)
    assert second["entry_ids"] == first["entry_ids"] == [second["job_entry"]]
    assert extractor.calls == 2


def test_a_lasting_outage_ends_in_a_visible_dead_letter(pipeline):
    from thoughtpins.jobs import run_ingestion_job

    extractor = pipeline(_Extractor(503, 503, 503))
    user_id, job_id = _job()

    statuses = []
    for _ in range(3):
        run_ingestion_job(job_id, user_id)
        statuses.append(_state(user_id, job_id)["job"])
    final = _state(user_id, job_id)

    assert statuses == ["retry", "retry", "dead_letter"]
    assert (final["entries"], final["memories"], extractor.calls) == (["queued"], 0, 3)
    run_ingestion_job(job_id, user_id)  # a dead letter is not claimed again on its own
    assert extractor.calls == 3


def test_a_failed_entry_is_processed_on_explicit_retry(pipeline):
    from thoughtpins.db import IngestionJob
    from thoughtpins.jobs import run_ingestion_job
    from thoughtpins.store import get_session

    extractor = pipeline(_Extractor(404))
    user_id, job_id = _job()

    run_ingestion_job(job_id, user_id)
    assert _state(user_id, job_id)["job"] == "failed"
    run_ingestion_job(job_id, user_id)  # not retried until someone asks
    assert extractor.calls == 1

    with get_session() as session:  # what POST /v1/jobs/{id}/retry does before dispatching
        session.get(IngestionJob, job_id).status = "retry"
        session.commit()
    run_ingestion_job(job_id, user_id)

    final = _state(user_id, job_id)
    assert (final["job"], final["entries"], final["memories"], extractor.calls) == ("completed", ["completed"], 1, 2)


def test_redelivery_after_success_and_a_genuine_duplicate_stay_idempotent(pipeline):
    from thoughtpins.db import IngestionJob
    from thoughtpins.jobs import create_ingestion_job, run_ingestion_job
    from thoughtpins.store import get_session

    extractor = pipeline(_Extractor())
    user_id, job_id = _job()
    run_ingestion_job(job_id, user_id)

    with get_session() as session:  # an at-least-once broker delivering a finished job again
        session.get(IngestionJob, job_id).status = "retry"
        session.commit()
    run_ingestion_job(job_id, user_id)
    with get_session() as session:  # the same person saving the same words again
        again = create_ingestion_job(session, user_id=user_id, text="Lent Priya the atlas on Tuesday.", source="api")
        again_id = again.id
    run_ingestion_job(again_id, user_id)

    final = _state(user_id, job_id)
    assert (final["entries"], final["memories"], extractor.calls) == (["completed"], 1, 1)
    assert _state(user_id, again_id)["job"] == "completed"


def test_a_retry_naming_a_vanished_entry_does_not_store_it_again(pipeline):
    from sqlalchemy import text

    from thoughtpins.db import IngestionJob, RawEntry
    from thoughtpins.jobs import run_ingestion_job
    from thoughtpins.store import get_session

    extractor = pipeline(_Extractor(503))
    user_id, job_id = _job()
    run_ingestion_job(job_id, user_id)
    # The race this guards: a worker read the job's entry id just before the
    # entry was deleted. The foreign key forbids that state at rest, so build it
    # with the constraint off for this one statement.
    with get_session() as session:
        if session.get_bind().dialect.name != "sqlite":
            pytest.skip("building the race state needs foreign keys off, which SQLite allows per connection")
        entry_id = session.get(IngestionJob, job_id).entry_id
        session.commit()
        session.execute(text("PRAGMA foreign_keys=OFF"))
        session.query(RawEntry).filter(RawEntry.id == entry_id).delete()
        session.commit()
        session.execute(text("PRAGMA foreign_keys=ON"))

    run_ingestion_job(job_id, user_id)

    final = _state(user_id, job_id)
    assert (final["job"], final["entries"], final["memories"], extractor.calls) == ("completed", [], 0, 1)
