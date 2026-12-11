"""The API and worker wait for slow dependencies instead of exhausting their restarts.

Railway restarts a crashed service at most ten times, quickly. After a platform
restart Postgres or Redis can take longer than that to come back, and a service
that exits on its first failed connection then stays down until someone notices.
"""

from __future__ import annotations

import pytest
from sqlalchemy.exc import OperationalError


class _FlakyEngine:
    def __init__(self, failures: int) -> None:
        self.failures = failures
        self.attempts = 0

    def connect(self):
        self.attempts += 1
        if self.attempts <= self.failures:
            raise OperationalError("SELECT 1", {}, ConnectionRefusedError("database is starting"))
        engine = self

        class _Connection:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def execute(self, statement):
                del statement
                return engine

        return _Connection()


def _fake_clock():
    now = [0.0]

    def sleep(seconds: float) -> None:
        now[0] += seconds

    return sleep, lambda: now[0]


def test_the_api_waits_for_a_database_that_is_still_starting(monkeypatch) -> None:
    from thoughtpins import server

    engine = _FlakyEngine(failures=3)
    monkeypatch.setattr(server, "get_engine", lambda: engine)
    sleep, clock = _fake_clock()

    server.wait_for_database(sleep=sleep, clock=clock)

    assert engine.attempts == 4
    assert clock() == 1 + 2 + 4


def test_the_api_gives_up_once_the_wait_is_over(monkeypatch) -> None:
    from thoughtpins import server

    engine = _FlakyEngine(failures=10_000)
    monkeypatch.setattr(server, "get_engine", lambda: engine)
    sleep, clock = _fake_clock()

    with pytest.raises(OperationalError):
        server.wait_for_database(timeout=120, sleep=sleep, clock=clock)
    assert clock() <= 120


def test_the_worker_starts_while_redis_is_still_down(monkeypatch) -> None:
    pytest.importorskip("celery")
    from thoughtpins import worker

    def redis_down() -> None:
        raise ConnectionError("Redis is starting")

    started: list[list[str]] = []
    monkeypatch.setattr(worker, "record_worker_heartbeat", redis_down)
    monkeypatch.setattr(worker, "setup_logging", lambda: None)
    monkeypatch.setattr(worker.celery_app, "worker_main", lambda args: started.append(args))

    worker.main(["worker"])

    assert started == [["worker"]]
