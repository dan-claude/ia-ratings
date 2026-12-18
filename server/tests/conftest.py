import importlib
import pytest

@pytest.fixture()
def app(tmp_path, monkeypatch):
    db_path = tmp_path / "test.db"
    monkeypatch.setenv("DB_PATH", str(db_path))
    monkeypatch.setenv("SESSION_SECRET", "test-secret")

    import server.app as app_module
    importlib.reload(app_module)

    app = app_module.create_app()
    app.config.update(TESTING=True)
    return app

@pytest.fixture()
def client(app):
    return app.test_client()


@pytest.fixture(autouse=True)
def _no_real_email_settings(monkeypatch):
    """A developer's own Resend settings must never reach a test (or send real mail)."""
    for name in ("RESEND_API_KEY", "EMAIL_FROM", "PUBLIC_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("EMAIL_MIN_INTERVAL", "0")         # no pause between automatic emails in tests
    monkeypatch.setenv("BACKGROUND_WORKERS", "0")         # no timer threads in tests (they call run_due() themselves)
    from server.services import backup_file
    monkeypatch.setattr(backup_file, "ITERATIONS", 2000)  # a cheap key derivation (production uses 600,000)


@pytest.fixture(autouse=True)
def _no_real_archive_lookups(monkeypatch):
    """No test may reach archive.org: a film's running time is unknown unless the test says otherwise."""
    from server.services import ia_service
    monkeypatch.setattr(ia_service.InternetArchiveService, "fetch_length", lambda self, identifier: None)
