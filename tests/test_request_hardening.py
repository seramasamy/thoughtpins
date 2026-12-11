"""Request-path hardening: metrics, rate-limit buckets and malformed credentials."""

from __future__ import annotations

from fastapi.testclient import TestClient

PASSPHRASE = "correct horse battery staple"


def _bearer(client: TestClient, email: str) -> dict[str, str]:
    client.post("/v1/auth/register", json={"email": email, "password": PASSPHRASE})
    token = client.post("/v1/auth/login", json={"identifier": email, "password": PASSPHRASE}).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_metrics_are_for_the_operator_and_never_hold_ids_or_names(isolated_db, monkeypatch) -> None:
    from thoughtpins.api import app
    from thoughtpins.config import config

    monkeypatch.setattr(config, "REQUIRE_API_AUTH", True)
    monkeypatch.setattr(config, "API_KEY", "operator-key-for-the-metrics-test")
    client = TestClient(app)
    member = _bearer(client, "member@example.com")
    client.get("/v1/people/Priya%20Raman", headers=member)
    client.get("/v1/entries/0123456789abcdef0123456789abcdef/status", headers=member)

    assert client.get("/v1/metrics", headers=member).status_code == 403
    operator = client.get("/v1/metrics", headers={"X-API-Key": config.API_KEY})
    assert operator.status_code == 200
    assert "Priya" not in operator.text and "0123456789abcdef" not in operator.text
    assert 'path="/v1/people/{name}"' in operator.text or "/v1/people/{" in operator.text


def _rate_limit_keys(monkeypatch, requests: list[tuple[str, str]]) -> list[str]:
    from thoughtpins import api

    keys: list[str] = []

    def record(key: str, *, limit: int):
        keys.append(key.split(":", 2)[2])
        return True, 0

    monkeypatch.setattr(api, "check_rate_limit", record)
    client = TestClient(api.app)
    for method, path in requests:
        client.request(method, path)
    return keys


def test_ids_in_a_path_share_their_routes_rate_limit_bucket(isolated_db, monkeypatch) -> None:
    """A raw-path key let every made-up id start a fresh allowance."""
    first, second, unmatched_a, unmatched_b = _rate_limit_keys(
        monkeypatch,
        [("GET", "/v1/people/a1"), ("GET", "/v1/people/b2"), ("GET", "/v1/nowhere/x1"), ("GET", "/v1/nowhere/x2")],
    )

    assert first == second and "a1" not in first
    assert unmatched_a == unmatched_b and "x1" not in unmatched_a


def test_a_vault_imports_uploads_and_status_reads_have_separate_allowances(isolated_db, monkeypatch) -> None:
    """The web app polls an import's status while its chunks upload; one shared bucket refused it."""
    from thoughtpins.config import config

    chunk, status, other_chunk, preview = _rate_limit_keys(
        monkeypatch,
        [
            ("PUT", "/v1/import/obsidian/uploads/a1/chunks"),
            ("GET", "/v1/import/obsidian/uploads/a1"),
            ("PUT", "/v1/import/obsidian/uploads/b2/chunks"),
            ("POST", "/v1/import/obsidian/uploads/a1/preview"),
        ],
    )

    assert chunk == other_chunk
    assert preview != chunk
    assert chunk.startswith(f"{config.RATE_LIMIT_INGEST_PER_MINUTE}:")
    assert status.startswith(f"{config.RATE_LIMIT_PER_MINUTE}:")


def test_a_credential_with_non_ascii_bytes_is_refused_not_an_error(isolated_db, monkeypatch) -> None:
    from thoughtpins.api import app
    from thoughtpins.config import config

    monkeypatch.setattr(config, "REQUIRE_API_AUTH", True)
    monkeypatch.setattr(config, "API_KEY", "operator-key-for-the-header-test")
    client = TestClient(app)

    for headers in ({"X-API-Key": "ÿ"}, {"Authorization": "Bearer été"}):
        encoded = {k: v.encode("latin-1") for k, v in headers.items()}
        response = client.get("/v1/me", headers=encoded)
        assert response.status_code == 401, (headers, response.status_code)


def test_a_stopped_worker_or_vector_store_does_not_block_an_api_deploy(isolated_db, monkeypatch) -> None:
    """Railway checks /ready/api before a new API build goes live; /ready stays the full verdict."""
    from thoughtpins import runtime_health
    from thoughtpins.api import app

    monkeypatch.setattr(runtime_health, "worker_health", lambda: {"status": "error"})
    monkeypatch.setattr(runtime_health, "vector_health", lambda: {"status": "error"})
    client = TestClient(app)

    assert client.get("/ready").status_code == 503
    api_only = client.get("/ready/api")
    assert api_only.status_code == 200
    assert set(api_only.json()["checks"]) == {"db", "redis"}


def test_system_status_shows_people_states_and_keeps_internals_for_the_operator(isolated_db, monkeypatch) -> None:
    from thoughtpins import runtime_health
    from thoughtpins.api import app
    from thoughtpins.config import config

    monkeypatch.setattr(config, "REQUIRE_API_AUTH", True)
    monkeypatch.setattr(config, "API_KEY", "operator-key-for-the-status-test")
    monkeypatch.setattr(
        runtime_health,
        "vector_health",
        lambda: {"status": "error", "detail": "vectors.internal:6333 refused", "points": 48213},
    )
    monkeypatch.setattr(
        runtime_health,
        "job_backlog_health",
        lambda session, user_id: {"status": "error", "detail": "db.internal:5432 refused", "pending": 2},
    )
    client = TestClient(app)
    member = _bearer(client, "status@example.com")

    seen = client.get("/v1/health/deep", headers=member).json()["checks"]
    assert seen["vector"] == {"status": "error"}
    assert seen["jobs"] == {"status": "error", "pending": 2}
    assert "vectors.internal" not in str(seen) and "48213" not in str(seen)
    operator = client.get("/v1/health/deep", headers={"X-API-Key": config.API_KEY}).json()["checks"]
    assert operator["vector"]["detail"] == "vectors.internal:6333 refused"


def test_saving_a_url_sits_in_the_ingest_rate_limit_and_reading_the_library_does_not(isolated_db, monkeypatch) -> None:
    """A URL save fetches the page inside the request, so it shares the upload tier."""
    from thoughtpins import api
    from thoughtpins.config import config

    limits: dict[str, int] = {}

    def record(key: str, *, limit: int):
        limits[key.split(":")[-1] + " " + str(limit)] = limit
        return True, 0

    monkeypatch.setattr(api, "check_rate_limit", record)
    client = TestClient(api.app)
    client.post("/v1/library", json={})
    client.get("/v1/library")

    assert sorted(limits.values()) == sorted([config.RATE_LIMIT_INGEST_PER_MINUTE, config.RATE_LIMIT_PER_MINUTE])


def _chunks(body: bytes, size: int = 512):
    for start in range(0, len(body), size):
        yield body[start : start + size]


def test_a_chunked_body_over_the_limit_is_refused_before_the_route_runs(isolated_db, monkeypatch) -> None:
    """Without a Content-Length the old check let any size through to be read and parsed."""
    from thoughtpins.api import app
    from thoughtpins.config import config
    from thoughtpins.db import User
    from thoughtpins.store import get_session

    monkeypatch.setattr(config, "MAX_REQUEST_BODY_BYTES", 2_048)
    monkeypatch.setattr(type(config), "MAX_REQUEST_BODY_BYTES", 2_048)
    body = b'{"email": "chunked@example.com", "password": "' + PASSPHRASE.encode() + b'"' + b" " * 4_096 + b"}"
    client = TestClient(app)

    response = client.post("/v1/auth/register", content=_chunks(body), headers={"Content-Type": "application/json"})
    with_key = client.post(
        "/v1/auth/register",
        content=_chunks(body),
        headers={"Content-Type": "application/json", "Idempotency-Key": "chunked-register-1"},
    )

    assert response.status_code == 413, response.text
    assert response.json()["error"]["code"] == "payload_too_large"
    assert with_key.status_code == 413, with_key.text
    with get_session() as session:
        assert session.query(User).filter(User.email == "chunked@example.com").count() == 0


def test_upload_routes_take_no_more_than_the_largest_allowed_file(isolated_db) -> None:
    """The allowance followed the 100 MB vault limit, so about 133 MB was read before any check."""
    from thoughtpins.api import app

    response = TestClient(app).post(
        "/v1/uploads",
        content=b" " * (36_000_000 + 64 * 1024 + 1),
        headers={"Content-Type": "application/json"},
    )

    assert response.status_code == 413


def test_api_responses_are_not_kept_in_the_browser_cache(isolated_db) -> None:
    from thoughtpins.api import app

    client = TestClient(app)

    assert client.get("/v1/me").headers["Cache-Control"] == "no-store"
    assert client.post("/v1/auth/login", json={}).headers["Cache-Control"] == "no-store"
    assert client.get("/robots.txt").headers["Cache-Control"] == "public, max-age=300"


def test_validation_errors_do_not_echo_what_was_submitted(isolated_db) -> None:
    from thoughtpins.api import app

    response = TestClient(app).post(
        "/v1/auth/register",
        json={"email": "weak@example.com", "password": "hunter2pw"},
    )

    assert response.status_code == 422
    assert "hunter2pw" not in response.text
    assert response.json()["error"]["details"][0]["loc"][-1] == "password"


def test_the_unescaped_graph_page_is_no_longer_served() -> None:
    """It wrote entity labels into same-origin HTML unescaped, and production never had its renderer."""
    from thoughtpins.api import app

    paths = app.openapi()["paths"]

    assert "/v1/graph/html" not in paths and "/graph/html" not in paths
    assert "/v1/graph" in paths


def test_public_assets_are_served_only_from_the_assets_folder() -> None:
    from thoughtpins.api import app

    client = TestClient(app)

    assert client.get("/assets/favicon.ico").status_code == 200
    assert client.get("/assets/%2e%2e/README.md").status_code == 404
    assert client.get("/assets/..%2fprivacy.html").status_code == 404


def test_a_page_number_past_what_the_database_holds_is_refused_not_an_error(isolated_db) -> None:
    from thoughtpins.api import app

    client = TestClient(app)
    for path in ("/v1/entries?page=99999999999", "/v1/jobs?page=99999999999", "/v1/library?offset=99999999999"):
        assert client.get(path).status_code == 422, path


def test_readiness_counts_against_a_public_allowance(isolated_db, monkeypatch) -> None:
    """Readiness checks the database, Redis and the vector store for anyone; unlimited, it could hold every thread."""
    from thoughtpins import api
    from thoughtpins.config import config

    keys: list[tuple[str, int]] = []

    def record(key: str, *, limit: int):
        keys.append((key, limit))
        return True, 0

    monkeypatch.setattr(api, "check_rate_limit", record)
    client = TestClient(api.app)
    client.get("/ready/api", headers={"X-Forwarded-For": "203.0.113.9"})
    client.get("/register", headers={"X-Forwarded-For": "203.0.113.9"})

    assert keys[0] == ("public:203.0.113.9:/ready/api", config.RATE_LIMIT_PER_MINUTE)
    # The legacy spelling shares the allowance of the route it aliases.
    assert keys[1] == ("public:203.0.113.9:/v1/auth/register", config.RATE_LIMIT_AUTH_PER_MINUTE)


def test_an_ipv6_client_is_counted_by_its_network_not_each_address(isolated_db, monkeypatch) -> None:
    from thoughtpins import api

    keys: list[str] = []

    def record(key: str, *, limit: int):
        keys.append(key)
        return True, 0

    monkeypatch.setattr(api, "check_rate_limit", record)
    client = TestClient(api.app)
    for address in ("2001:db8:1:2::1", "2001:db8:1:2:ffff::9"):
        client.post(
            "/v1/auth/login",
            json={"identifier": "x@example.com", "password": "x"},
            headers={"X-Forwarded-For": address},
        )

    assert keys[0] == keys[1] == "public:2001:db8:1:2::/64:/v1/auth/login"


def test_a_nul_byte_is_a_bad_request_not_an_error_report(isolated_db) -> None:
    """PostgreSQL refuses NUL in text; left alone it was a 500 and an error report per request."""
    import asyncio

    from starlette.requests import Request

    from thoughtpins.api import app, unhandled_exception_handler

    client = TestClient(app)
    assert client.get("/v1/people/%00").status_code == 400
    assert client.get("/v1/library?q=%00").status_code == 400

    scope = {
        "type": "http",
        "method": "POST",
        "path": "/v1/auth/login",
        "headers": [],
        "query_string": b"",
        "state": {},
    }
    response = asyncio.run(
        unhandled_exception_handler(
            Request(scope), ValueError("A string literal cannot contain NUL (0x00) characters.")
        )
    )
    assert response.status_code == 400


def test_reading_the_journal_is_not_counted_as_an_upload(isolated_db, monkeypatch) -> None:
    from thoughtpins import api
    from thoughtpins.config import config

    limits: dict[str, int] = {}

    def record(key: str, *, limit: int):
        limits[key] = limit
        return True, 0

    monkeypatch.setattr(api, "check_rate_limit", record)
    client = TestClient(api.app)
    client.get("/v1/entries")
    client.post("/v1/entries", json={"text": ""})
    client.get("/v1/health/deep")

    assert sorted(limits.values()) == sorted(
        [config.RATE_LIMIT_PER_MINUTE, config.RATE_LIMIT_INGEST_PER_MINUTE, config.RATE_LIMIT_ACCOUNT_PER_MINUTE]
    )


def test_a_shared_deployment_writes_no_report_files(isolated_db, monkeypatch, tmp_path) -> None:
    """Every distinct query left a file on the service's disk, without limit."""
    from thoughtpins.api import app
    from thoughtpins.config import config

    monkeypatch.setattr(config, "ENVIRONMENT", "production")
    monkeypatch.setattr(type(config), "ENVIRONMENT", "production")
    monkeypatch.setattr(config, "reports_path", lambda: tmp_path / "reports")
    client = TestClient(app)

    response = client.get("/v1/reports?type=daily&query=anything")

    assert response.status_code == 200
    assert not (tmp_path / "reports").exists()
