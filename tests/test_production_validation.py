from __future__ import annotations

import importlib.util
from pathlib import Path

from thoughtpins.config import graph_backend_problems

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "thoughtpins_validate_production",
    ROOT / "scripts" / "validate_production.py",
)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)
oauth_web_build_problems = MODULE.oauth_web_build_problems


def test_oauth_web_build_allows_disabled_providers() -> None:
    assert oauth_web_build_problems([], [], {}) == []


def test_oauth_web_build_requires_enabled_provider_ids() -> None:
    problems = oauth_web_build_problems(["google-web"], ["apple-web"], {})
    assert problems == [
        "VITE_GOOGLE_CLIENT_ID is required when Google OAuth is enabled for the web app.",
    ]


def test_oauth_web_build_rejects_ids_outside_backend_allowlists() -> None:
    problems = oauth_web_build_problems(
        ["google-web"],
        ["apple-web"],
        {
            "VITE_GOOGLE_CLIENT_ID": "wrong-google",
            "VITE_APPLE_CLIENT_ID": "wrong-apple",
        },
    )
    assert problems == [
        "VITE_GOOGLE_CLIENT_ID must be included in GOOGLE_OAUTH_CLIENT_IDS.",
        "Apple web client ID must be included in APPLE_OAUTH_CLIENT_IDS.",
    ]


def test_oauth_web_build_accepts_matching_ids() -> None:
    assert (
        oauth_web_build_problems(
            ["google-ios", "google-web"],
            ["apple-ios", "apple-web"],
            {
                "VITE_GOOGLE_CLIENT_ID": "google-web",
                "VITE_APPLE_CLIENT_ID": "apple-web",
            },
        )
        == []
    )


def test_production_graph_backend_requires_verified_local_lifecycle() -> None:
    assert graph_backend_problems("internal_sql", False) == []
    assert graph_backend_problems("graphiti", False)
    assert graph_backend_problems("internal_sql", True)


def test_runtime_startup_rejects_external_graph_in_production(monkeypatch) -> None:
    from thoughtpins.config import Config

    monkeypatch.setattr(Config, "ENVIRONMENT", "production")
    monkeypatch.setattr(Config, "GRAPH_PROVIDER", "graphiti")
    monkeypatch.setattr(Config, "GRAPH_SHADOW_ENABLED", False)

    problems = Config.validate_startup()

    assert any("External graph backends are evaluation-only" in problem for problem in problems)


def test_runtime_startup_requires_remote_authenticated_vector_store(monkeypatch) -> None:
    from thoughtpins.config import Config

    monkeypatch.setattr(Config, "ENVIRONMENT", "production")
    monkeypatch.setattr(Config, "VECTOR_MODE", "qdrant_local")
    monkeypatch.setattr(Config, "QDRANT_URL", "")
    monkeypatch.setattr(Config, "QDRANT_API_KEY", "")
    monkeypatch.setattr(Config, "VECTOR_HEALTHCHECK_LIVE", False)

    problems = Config.validate_startup()

    assert "VECTOR_MODE must be qdrant_remote outside local development." in problems
    assert "QDRANT_URL must be set when VECTOR_MODE=qdrant_remote." in problems
    assert "QDRANT_API_KEY must be set when VECTOR_MODE=qdrant_remote." in problems
    assert "VECTOR_HEALTHCHECK_LIVE must be true outside local development." in problems


def test_runtime_startup_requires_bounded_worker_recovery_interval(monkeypatch) -> None:
    from thoughtpins.config import Config

    monkeypatch.setattr(Config, "ENVIRONMENT", "production")
    monkeypatch.setattr(Config, "WORKER_RECOVERY_INTERVAL_SECONDS", 3_601)

    problems = Config.validate_startup()

    assert "WORKER_RECOVERY_INTERVAL_SECONDS must be between 10 and 3600." in problems


def test_apple_native_only_and_runtime_services_id_are_supported():
    assert oauth_web_build_problems([], ["com.thoughtpins.app"], {}) == []
    assert (
        oauth_web_build_problems(
            [],
            ["com.thoughtpins.app", "com.thoughtpins.web"],
            {
                "APPLE_OAUTH_WEB_CLIENT_ID": "com.thoughtpins.web",
            },
        )
        == []
    )
    assert oauth_web_build_problems(
        [],
        ["com.thoughtpins.app"],
        {
            "APPLE_OAUTH_WEB_CLIENT_ID": "unlisted-web-client",
        },
    ) == ["Apple web client ID must be included in APPLE_OAUTH_CLIENT_IDS."]


def test_production_refuses_the_example_files_placeholder_secrets(monkeypatch) -> None:
    """The example values are public and long enough to pass the length check."""
    from thoughtpins.config import Config

    monkeypatch.setattr(Config, "ENVIRONMENT", "production")
    monkeypatch.setattr(Config, "API_KEY", "replace-with-long-random-bootstrap-key-32chars-minimum")
    monkeypatch.setattr(Config, "JWT_SECRET", "change-me-for-local-compose-jwt-secret-32chars")

    problems = Config.validate_startup()

    assert "API_KEY is still the placeholder from the example file." in problems
    assert "JWT_SECRET is still the placeholder from the example file." in problems
    monkeypatch.setattr(Config, "API_KEY", "k" * 40)
    monkeypatch.setattr(Config, "JWT_SECRET", "s" * 40)
    assert not any("placeholder" in problem for problem in Config.validate_startup())
