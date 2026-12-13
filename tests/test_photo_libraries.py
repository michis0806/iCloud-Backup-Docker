"""Photo library discovery uses metadata without opening the Photos index."""

import threading
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pyicloud.exceptions import PyiCloudServiceUnavailable

from app.routers import accounts
from app.services import icloud_service


def _zone(name, *, deleted=False):
    return {"zoneID": {"zoneName": name}, "deleted": deleted}


class _ZonesResponse:
    status_code = 200

    def __init__(self, payload):
        self.payload = payload

    def json(self):
        return self.payload


class _ICloudSession:
    def __init__(self, private_payload, shared_payload):
        self._payloads = {"private": private_payload, "shared": shared_payload}
        self.data = {"dsInfo": {"dsid": "example-dsid"}}
        self.params = {"clientId": "example-client"}
        self.session = self
        self.scopes = []
        self.pcs_requests = []

    @property
    def photos(self):
        raise AssertionError("Opening api.photos would query CheckIndexingState")

    def _request_pcs_for_service(self, name):
        self.pcs_requests.append(name)

    def get_webservice_url(self, key):
        assert key == "ckdatabasews"
        return "https://example.test"

    def post(self, url, *, json, **kwargs):
        assert self.pcs_requests == ["photos"]
        endpoint = urlsplit(url)
        assert endpoint.netloc == "example.test"
        assert endpoint.path.startswith("/database/1/com.apple.photos.cloud/production/")
        assert endpoint.path.endswith("/zones/list")
        assert parse_qs(endpoint.query) == {
            "clientId": ["example-client"],
            "dsid": ["example-dsid"],
            "remapEnums": ["True"],
            "getCurrentSyncToken": ["True"],
        }
        assert json == {}
        scope = endpoint.path.split("/")[-3]
        self.scopes.append(scope)
        return _ZonesResponse(self._payloads[scope])


def test_discovers_undeleted_photo_library_zones_in_both_scopes(monkeypatch):
    api = _ICloudSession(
        {"zones": [_zone("PrimarySync"), _zone("SharedSync-owner"), _zone("OtherZone")]},
        {"zones": [
            _zone("SharedSync-owner"), _zone("SharedSync-member"),
            _zone("SharedSync-deleted", deleted=True), _zone("shared"),
        ]},
    )
    monkeypatch.setattr(icloud_service, "_read_session_query", lambda _, query: query(api))

    result = icloud_service.get_photo_libraries("test@example.test")

    assert api.scopes == ["private", "shared"]
    assert api.params == {"clientId": "example-client"}
    assert [(library["id"], library["type"]) for library in result] == [
        ("PrimarySync", "primary"),
        ("SharedSync-member", "shared"),
        ("SharedSync-owner", "shared"),
    ]


def test_no_session_reports_discovery_failure(monkeypatch):
    def unavailable(*args):
        raise PyiCloudServiceUnavailable("No session")
    monkeypatch.setattr(icloud_service, "_read_session_query", unavailable)

    with pytest.raises(PyiCloudServiceUnavailable):
        icloud_service.get_photo_libraries("test@example.test")


def test_empty_zone_lists_report_no_libraries(monkeypatch):
    api = _ICloudSession({"zones": []}, {"zones": []})
    monkeypatch.setattr(icloud_service, "_read_session_query", lambda _, query: query(api))

    assert icloud_service.get_photo_libraries("test@example.test") == []


def test_missing_private_zone_list_reports_discovery_failure(monkeypatch):
    api = _ICloudSession({}, {"zones": []})
    monkeypatch.setattr(icloud_service, "_read_session_query", lambda _, query: query(api))

    with pytest.raises(PyiCloudServiceUnavailable):
        icloud_service.get_photo_libraries("test@example.test")


@pytest.mark.asyncio
async def test_existing_claim_uses_the_bare_zone_id(monkeypatch, tmp_path):
    zone = _zone("SharedSync-family")
    api = _ICloudSession({"zones": []}, {"zones": [zone]})
    monkeypatch.setattr(icloud_service, "_read_session_query", lambda _, query: query(api))
    monkeypatch.setattr(accounts.config_store, "_CONFIG_FILE", tmp_path / "config.yaml")
    owner = "owner@example.test"
    member = "member@example.test"
    accounts.config_store.add_account(owner, status="authenticated")
    accounts.config_store.add_account(member, status="authenticated")
    accounts.config_store.save_backup_config(owner, {
        "backup_photos": True,
        "photos_include_family": True,
        "shared_library_id": "SharedSync-family",
    })

    assert await accounts.get_photo_libraries(member) == [{
        "id": "SharedSync-family",
        "type": "shared",
        "name": accounts.t("icloud.library_shared"),
        "claimed_by": owner,
    }]


@pytest.mark.asyncio
async def test_failed_shared_zone_listing_returns_service_unavailable(monkeypatch):
    api = _ICloudSession({"zones": [_zone("PrimarySync")]}, {"serverErrorCode": "THROTTLED"})
    event_loop_thread = threading.get_ident()

    def read_query(_, query):
        assert threading.get_ident() != event_loop_thread
        return query(api)

    monkeypatch.setattr(icloud_service, "_read_session_query", read_query)
    monkeypatch.setattr(accounts.config_store, "get_account", lambda _: {"status": "authenticated"})
    app = FastAPI()
    app.include_router(accounts.router)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/api/accounts/test@example.test/photo-libraries")

    assert api.scopes == ["private", "shared"]
    assert response.status_code == 503
    assert response.json() == {"detail": accounts.t("api.accounts.photo_libraries_unavailable")}
