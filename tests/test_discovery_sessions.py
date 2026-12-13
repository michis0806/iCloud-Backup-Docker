"""Discovery must not reuse or persist the web process's stale credentials."""

import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pyicloud.exceptions import (
    PyiCloudAPIResponseException, PyiCloudAccountLockedException,
    PyiCloudFailedLoginException, PyiCloudServiceUnavailable,
)

from app.routers import accounts
from app.services import icloud_service as service
from app.services.apple_auth import InteractiveICloudService


ACCOUNT = "discovery@example.test"


@pytest.fixture
def sessions(monkeypatch):
    canonical = Path(service._cookie_dir_for(ACCOUNT)) / "credentials"
    canonical.write_text("worker-token")
    stale = SimpleNamespace(is_trusted_session=True, requires_2fa=False, requires_2sa=False)
    monkeypatch.setattr(service, "_sessions", {ACCOUNT: stale})
    monkeypatch.setattr(service.config_store, "get_account_password", Mock(
        side_effect=AssertionError("discovery must never use a password"),
    ))
    created = []

    def factory(*, apple_id, cookie_directory, verify, authenticate):
        assert apple_id == ACCOUNT and verify and authenticate is False
        directory = Path(cookie_directory)
        assert directory != canonical.parent
        api = SimpleNamespace(
            directory=directory,
            token=(directory / "credentials").read_text(),
            _refresh_verified_session=Mock(return_value=True),
            _authenticate_with_token=Mock(),
            is_trusted_session=True, requires_2fa=False, requires_2sa=False,
            session=SimpleNamespace(close=Mock()),
        )
        created.append(api)
        return api

    monkeypatch.setattr(service, "PyiCloudService", factory)
    return canonical, stale, created


def test_current_worker_credentials_are_used_without_overwriting_them(sessions):
    canonical, stale, created = sessions

    def query(api):
        # Model pyicloud persisting its jar after a request, even on failure.
        (api.directory / "credentials").write_text("discovery-cookie")
        return api.token

    assert service._read_session_query(ACCOUNT, query) == "worker-token"
    assert canonical.read_text() == "worker-token"
    assert service._sessions[ACCOUNT] is stale
    created[0]._authenticate_with_token.assert_not_called()
    created[0].session.close.assert_called_once()
    assert not created[0].directory.exists()


def test_421_reloads_worker_renewal_before_backup_finishes(sessions):
    canonical, stale, created = sessions

    def query(api):
        if len(created) == 1:
            # A different process renews the canonical credentials while an
            # old web request is in flight. Its failed save must stay private.
            subprocess.run([
                sys.executable, "-c",
                "from pathlib import Path; import sys; Path(sys.argv[1]).write_text('renewed')",
                str(canonical),
            ], check=True)
            (api.directory / "credentials").write_text("rejected-old-cookie")
            raise PyiCloudAPIResponseException("expired", 421)
        return api.token

    assert service._read_session_query(ACCOUNT, query) == "renewed"
    assert canonical.read_text() == "renewed"
    assert service._sessions[ACCOUNT] is stale
    assert len(created) == 2
    assert all(not api.directory.exists() for api in created)


def test_persistent_421_is_retried_only_once_and_cleans_up(sessions):
    _, _, created = sessions
    query = Mock(side_effect=PyiCloudAPIResponseException("expired", 421))
    with pytest.raises(PyiCloudAPIResponseException):
        service._read_session_query(ACCOUNT, query)
    assert query.call_count == len(created) == 2
    assert all(not api.directory.exists() for api in created)
    assert all(api.session.close.call_count == 1 for api in created)


@pytest.mark.parametrize("error", [
    PyiCloudAPIResponseException("server error", 500),
    PyiCloudAPIResponseException("unreachable", None),
    PyiCloudServiceUnavailable("index unavailable"),
    PyiCloudAccountLockedException("locked", None),
])
def test_other_failures_do_not_trigger_login_or_retry(sessions, error):
    _, _, created = sessions
    with pytest.raises(type(error)):
        service._read_session_query(ACCOUNT, Mock(side_effect=error))
    assert len(created) == 1
    assert not created[0].directory.exists()


def test_pending_challenge_is_preserved(sessions):
    _, pending, created = sessions
    pending.requires_2fa = True
    pending.pending_auth_expired = False
    with pytest.raises(PyiCloudServiceUnavailable):
        service._read_session_query(ACCOUNT, Mock())
    assert not created
    assert service._sessions[ACCOUNT] is pending


def test_token_refresh_421_retries_new_snapshot(sessions, monkeypatch):
    canonical, _, created = sessions
    original = service.PyiCloudService

    def factory(**kwargs):
        api = original(**kwargs)
        api._refresh_verified_session.return_value = False
        if len(created) == 1:
            def expired():
                canonical.write_text("renewed")
                try:
                    raise PyiCloudAPIResponseException("expired", 421)
                except PyiCloudAPIResponseException as exc:
                    raise PyiCloudFailedLoginException("Invalid token") from exc
            api._authenticate_with_token.side_effect = expired
        return api

    monkeypatch.setattr(service, "PyiCloudService", factory)
    assert service._read_session_query(ACCOUNT, lambda api: api.token) == "renewed"
    assert len(created) == 2
    for api in created:
        api._authenticate_with_token.assert_called_once()
        api.session.close.assert_called_once()


def test_untrusted_copied_session_never_queries_or_replaces_web_cache(sessions, monkeypatch):
    _, stale, created = sessions
    original = service.PyiCloudService

    def factory(**kwargs):
        api = original(**kwargs)
        api.requires_2fa = True
        return api

    monkeypatch.setattr(service, "PyiCloudService", factory)
    query = Mock()
    with pytest.raises(PyiCloudServiceUnavailable):
        service._read_session_query(ACCOUNT, query)
    query.assert_not_called()
    assert service._sessions[ACCOUNT] is stale
    assert not created[0].directory.exists()


def test_challenge_started_during_request_prevents_retry(sessions):
    _, pending, created = sessions

    def query(api):
        pending.requires_2fa = True
        pending.pending_auth_expired = False
        raise PyiCloudAPIResponseException("expired", 421)

    with pytest.raises(PyiCloudServiceUnavailable):
        service._read_session_query(ACCOUNT, query)
    assert len(created) == 1
    assert service._sessions[ACCOUNT] is pending


def test_actual_adapter_does_not_read_keyring_or_attempt_password_login(monkeypatch):
    import pyicloud.base

    monkeypatch.setattr(service, "_sessions", {})
    monkeypatch.setattr(pyicloud.base, "get_password_from_keyring", Mock(
        side_effect=AssertionError("keyring must not be read"),
    ))
    monkeypatch.setattr(InteractiveICloudService, "_authenticate", Mock(
        side_effect=AssertionError("password login must not start"),
    ))
    monkeypatch.setattr(InteractiveICloudService, "_refresh_verified_session", lambda self: False)
    redeem = Mock(side_effect=PyiCloudFailedLoginException("No session token available"))
    monkeypatch.setattr(InteractiveICloudService, "_authenticate_with_token", redeem)
    with pytest.raises(PyiCloudFailedLoginException):
        service._read_session_query(ACCOUNT, Mock())
    redeem.assert_called_once()
    assert ACCOUNT not in service._sessions


@pytest.mark.asyncio
async def test_drive_discovery_error_is_not_an_empty_success_and_runs_off_loop(monkeypatch):
    loop_thread = threading.get_ident()

    def fail(_):
        assert threading.get_ident() != loop_thread
        raise PyiCloudAPIResponseException("expired", 421)

    monkeypatch.setattr(service, "get_drive_folders", fail)
    monkeypatch.setattr(accounts.config_store, "get_account", lambda _: {"status": "authenticated"})
    app = FastAPI()
    app.include_router(accounts.router)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get(f"/api/accounts/{ACCOUNT}/drive-folders")
    assert response.status_code == 503
    assert response.json()["detail"] == accounts.t("api.accounts.drive_folders_unavailable")
