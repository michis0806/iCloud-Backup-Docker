"""Wrapper around pyicloud for iCloud authentication and API access."""

import json
import logging
import re
import shutil
from tempfile import TemporaryDirectory
from pathlib import Path
from typing import Callable, TypeVar

from pyicloud.exceptions import (
    PyiCloudAccountLockedException,
    PyiCloudAPIResponseException,
    PyiCloudConnectionException,
    PyiCloudFailedLoginException,
    PyiCloudServiceUnavailable,
)
from pyicloud.services.photos.client import PhotosCloudKitClient

from app import config_store
from app.config import settings
from app.services.apple_auth import InteractiveICloudService as PyiCloudService
from app.i18n import t

log = logging.getLogger("icloud-backup")

# In-memory cache of active PyiCloudService instances keyed by apple_id
_sessions: dict[str, PyiCloudService] = {}

# Cache of trusted devices / phone numbers retrieved for SMS verification
_trusted_devices: dict[str, list[dict]] = {}

# Cache of detected CloudKit ownerRecordName per apple_id.
# Populated by get_drive_folders() and consumed by backup_service.
_user_records: dict[str, str] = {}

_QueryResult = TypeVar("_QueryResult")


def _read_session_query(
    apple_id: str, query: Callable[[PyiCloudService], _QueryResult],
) -> _QueryResult:
    """Use current worker cookies without letting discovery overwrite them.

    pyicloud persists its cookie jar after *every* request, even a rejected
    one. Reusing the web process's old session can therefore overwrite a
    worker's renewed credentials. Discovery gets a private, disposable copy
    instead; no password/keyring login or shared session-cache mutation occurs.
    A 421 may race a worker renewal: copy the latest credentials and retry once.
    """
    for attempt in range(2):
        if get_pending_2fa_session(apple_id) is not None:
            raise PyiCloudServiceUnavailable(t("icloud.pending_challenge"))
        with TemporaryDirectory(prefix="icloud-discovery-") as cookie_dir:
            shutil.copytree(_cookie_dir_for(apple_id), cookie_dir, dirs_exist_ok=True)
            api = PyiCloudService(
                apple_id=apple_id, cookie_directory=cookie_dir,
                verify=True, authenticate=False,
            )
            try:
                # authenticate=False also prevents pyicloud's keyring lookup.
                # Only redeem the saved token; never fall back to SRP/2FA.
                if not api._refresh_verified_session():
                    api._authenticate_with_token()
                if api.requires_2fa or api.requires_2sa or not api.is_trusted_session:
                    raise PyiCloudServiceUnavailable(t("icloud.no_session"))
                return query(api)
            except PyiCloudAccountLockedException:
                raise
            except (PyiCloudAPIResponseException, PyiCloudFailedLoginException) as exc:
                # Token authentication can wrap the original API exception.
                cause = exc.__cause__ if isinstance(exc, PyiCloudFailedLoginException) else exc
                if attempt or getattr(cause, "code", None) != 421:
                    raise
            finally:
                api.session.close()
    raise AssertionError("unreachable")


def _cookie_dir_for(apple_id: str) -> str:
    """Return a per-account cookie directory path."""
    safe_name = re.sub(r"[^\w]", "_", apple_id)
    path = settings.cookie_directory / safe_name
    path.mkdir(parents=True, exist_ok=True)
    return str(path)

def _format_trusted_phones(phones: list[dict]) -> list[dict]:
    """Convert trusted phone metadata to the simplified API response shape."""
    result = []
    for index, phone in enumerate(phones):
        display = (
            phone.get("numberWithDialCode")
            or phone.get("obfuscatedNumber")
            or phone.get("number")
            or "Unbekannt"
        )
        result.append(
            {
                "index": index,
                "name": f"SMS an {display}",
                "phone": display,
            }
        )
    return result

def authenticate(apple_id: str, password: str | None = None) -> dict:
    """Authenticate with iCloud and return status information.

    Returns a dict with:
        - status: "authenticated" | "requires_2fa" | "error"
        - message: human-readable status message
    """
    if get_pending_2fa_session(apple_id) is not None:
        return {
            "status": "requires_2fa",
            "message": t("icloud.pending_challenge"),
        }
    cookie_dir = _cookie_dir_for(apple_id)

    try:
        api = PyiCloudService(
            apple_id=apple_id,
            password=password,
            cookie_directory=cookie_dir,
            verify=True,
        )
    except PyiCloudAccountLockedException:
        # Subclass of PyiCloudFailedLoginException; must be checked first.
        return {"status": "error", "message": t("icloud.account_locked")}
    except PyiCloudFailedLoginException as exc:
        msg = str(exc)
        if "No password" in msg or "password" in msg.lower():
            return {"status": "error", "message": t("icloud.session_expired_password"), "requires_password": True}
        return {"status": "error", "message": t("icloud.login_failed", exc=exc)}
    except Exception as exc:
        return {"status": "error", "message": t("icloud.connection_error", exc=exc)}

    _sessions[apple_id] = api
    _trusted_devices.pop(apple_id, None)

    if api.requires_2fa:
        return {
            "status": "requires_2fa",
            "message": t("icloud.requires_2fa"),
        }

    if api.requires_2sa:
        return {
            "status": "requires_2fa",
            "message": t("icloud.requires_2sa"),
        }

    if not api.is_trusted_session:
        return {
            "status": "requires_2fa",
            "message": t("icloud.login_unconfirmed"),
        }

    return {
        "status": "authenticated",
        "message": t("icloud.login_success"),
    }


def submit_2fa_code(apple_id: str, code: str) -> dict:
    """Submit a 2FA code for the given account.

    Returns a dict with:
        - status: "authenticated" | "error"
        - message: human-readable status message
    """
    api = _sessions.get(apple_id)
    if api is None:
        return {
            "status": "error",
            "message": t("icloud.no_session_relogin"),
        }

    try:
        if not api.validate_selected_code(code):
            return {
                "status": "error",
                "message": t("icloud.invalid_code"),
            }
    except PyiCloudAccountLockedException:
        return {"status": "error", "message": t("icloud.account_locked")}
    except PyiCloudConnectionException as exc:
        # Apple was not reached; the challenge stays pending for a retry.
        return {"status": "error", "message": t("icloud.connection_error", exc=exc)}
    except Exception as exc:
        return {"status": "error", "message": t("icloud.2fa_error", exc=exc)}

    return {
        "status": "authenticated",
        "message": t("icloud.2fa_success"),
    }


def get_trusted_devices(apple_id: str) -> list[dict]:
    """Return the list of trusted devices/phone numbers available for SMS verification."""
    api = _sessions.get(apple_id)
    if api is None:
        return []

    # 2FA (HSA2): phone numbers come from auth data, not the old listDevices API
    if api.requires_2fa:
        try:
            phones = api.trusted_phones()
            if not phones:
                log.warning(t("icloud.no_trusted_phones"), apple_id)
                return []
            _trusted_devices[apple_id] = phones
            return _format_trusted_phones(phones)
        except Exception as exc:
            log.error(t("icloud.phones_error"), apple_id, exc)
            return []

    # 2SA (legacy): use traditional trusted devices API
    try:
        devices = api.trusted_devices
        _trusted_devices[apple_id] = devices
        return [
            {
                "index": i,
                "name": d.get("deviceName", "Unknown"),
                "phone": d.get("phoneNumber", ""),
            }
            for i, d in enumerate(devices)
        ]
    except Exception as exc:
        log.error(t("icloud.devices_error"), apple_id, exc)
        return []


def _request_device_push(api: PyiCloudService) -> bool:
    """Request only device push, keeping the selected verification route."""
    try:
        return api.request_challenge("push")
    except Exception as exc:
        log.warning(t("icloud.push_failed_log"), exc)
        return False


def request_2fa_push(apple_id: str, password: str | None = None) -> dict:
    """Trigger a 2FA push notification to all trusted Apple devices.

    If there is already an active session that requires 2FA, sends the
    push request directly.  Otherwise re-authenticates first.

    Returns a dict with:
        - success: bool
        - message: human-readable status message
        - status: auth status after the operation
    """
    api = _sessions.get(apple_id)
    if api is not None and api.is_trusted_session and not api.requires_2fa and not api.requires_2sa:
        return {"success": True, "status": "authenticated", "message": t("icloud.session_already_confirmed")}

    # If no session or session doesn't need 2FA, re-authenticate
    if api is None or not api.requires_2fa:
        if not password:
            return {"success": False, "message": t("icloud.password_required")}
        _sessions.pop(apple_id, None)
        result = authenticate(apple_id, password=password)
        if result["status"] != "requires_2fa":
            return {
                "success": result["status"] == "authenticated",
                "message": result["message"],
                "status": result["status"],
            }
        api = _sessions.get(apple_id)

    # Now we have a session that requires 2FA – request the push
    if api and _request_device_push(api):
        return {
            "success": True,
            "message": t("icloud.push_sent"),
            "status": "requires_2fa",
        }

    return {
        "success": False,
        "message": t("icloud.push_failed"),
        "status": "requires_2fa",
    }


def send_sms_code(apple_id: str, device_index: int) -> dict:
    """Send an SMS verification code to the given trusted device/phone number."""
    api = _sessions.get(apple_id)
    if api is None:
        return {"success": False, "message": t("icloud.no_session")}

    devices = _trusted_devices.get(apple_id, [])
    if device_index < 0 or device_index >= len(devices):
        return {"success": False, "message": t("icloud.invalid_device")}

    # 2FA (HSA2): request SMS via Apple auth endpoint
    if api.requires_2fa:
        phone = devices[device_index]
        phone_id = phone.get("id")
        if phone_id is None:
            return {"success": False, "message": t("icloud.phone_id_missing")}
        try:
            api.request_challenge("sms", phone_id)
            return {"success": True, "message": t("icloud.sms_sent")}
        except Exception as exc:
            return {"success": False, "message": t("icloud.error", exc=exc)}

    # 2SA (legacy): use traditional send_verification_code
    try:
        success = api.send_verification_code(devices[device_index])
        if success:
            return {"success": True, "message": t("icloud.sms_sent")}
        return {"success": False, "message": t("icloud.sms_failed")}
    except Exception as exc:
        return {"success": False, "message": t("icloud.error", exc=exc)}


def submit_2sa_code(apple_id: str, device_index: int, code: str) -> dict:
    """Submit a 2SA/2FA SMS verification code.

    Returns a dict with:
        - status: "authenticated" | "error"
        - message: human-readable status message
    """
    api = _sessions.get(apple_id)
    if api is None:
        return {
            "status": "error",
            "message": t("icloud.no_session_relogin"),
        }

    devices = _trusted_devices.get(apple_id, [])
    if device_index < 0 or device_index >= len(devices):
        return {"status": "error", "message": t("icloud.invalid_device")}

    # Keep the channel selected at send-time, even after trust partially succeeds.
    if api.challenge_method is not None:
        if api.challenge_method != "sms" or str(api.challenge_phone["id"]) != str(devices[device_index].get("id")):
            return {"status": "error", "message": t("icloud.code_selected_channel")}
        return submit_2fa_code(apple_id, code)

    # 2SA (legacy): use traditional validation
    try:
        if not api.validate_verification_code(devices[device_index], code):
            return {
                "status": "error",
                "message": t("icloud.invalid_code"),
            }
    except Exception as exc:
        return {"status": "error", "message": t("icloud.2sa_error", exc=exc)}

    return {
        "status": "authenticated",
        "message": t("icloud.2sa_success"),
    }


def get_pending_2fa_session(apple_id: str) -> PyiCloudService | None:
    """Return the cached session that is waiting for a 2FA code, if any.

    While such a session exists, no new full login must be started for the
    account: every fresh SRP login makes Apple invalidate the previously
    sent verification code, so a competing login would break the code the
    user is about to enter.
    """
    api = _sessions.get(apple_id)
    if api is None:
        return None
    try:
        if api.requires_2fa or api.requires_2sa or not api.is_trusted_session:
            if api.pending_auth_expired:
                _sessions.pop(apple_id, None)
                _trusted_devices.pop(apple_id, None)
                return None
            return api
    except Exception:
        return None
    return None


def _stored_password_login(apple_id: str) -> PyiCloudService | None:
    """Attempt a fresh full login using the stored (opt-in) account password.

    Returns the resulting session – possibly in ``requires_2fa`` state, in
    which case it is also cached so a device push can be triggered on it –
    or None when no password is stored or the login failed.
    """
    pending = get_pending_2fa_session(apple_id)
    if pending is not None:
        return pending

    password = config_store.get_account_password(apple_id)
    if not password:
        return None

    try:
        api = PyiCloudService(
            apple_id=apple_id,
            password=password,
            cookie_directory=_cookie_dir_for(apple_id),
            verify=True,
        )
    except Exception as exc:
        log.warning(
            t("icloud.auto_relogin_failed"),
            apple_id,
            exc,
        )
        return None

    log.info(
        t("icloud.auto_relogin"),
        apple_id,
        api.requires_2fa or api.requires_2sa,
    )
    _sessions[apple_id] = api
    return api


def get_session(apple_id: str) -> PyiCloudService | None:
    """Return an active PyiCloudService session, attempting reconnection if needed."""
    api = _sessions.get(apple_id)
    if api is not None:
        return api if api.is_trusted_session and not api.requires_2fa and not api.requires_2sa else None

    # Try to reconnect using saved session tokens (no password needed)
    cookie_dir = _cookie_dir_for(apple_id)
    try:
        api = PyiCloudService(
            apple_id=apple_id,
            cookie_directory=cookie_dir,
            verify=True,
        )
        if api.is_trusted_session and not api.requires_2fa and not api.requires_2sa:
            _sessions[apple_id] = api
            return api
    except PyiCloudAccountLockedException:
        # A stored-password login would only hit the lock again.
        log.warning(t("icloud.account_locked_log"), apple_id)
        return None
    except Exception:
        pass

    # Token reuse failed – if a password is stored, a fresh login may still
    # succeed without 2FA while the trust cookie is valid.
    api = _stored_password_login(apple_id)
    if api is not None and api.is_trusted_session and not api.requires_2fa and not api.requires_2sa:
        return api

    return None


def _fetch_cloudkit_owner(api) -> str | None:
    """Query the CloudKit Drive container for the current user's ``ownerRecordName``.

    Makes a lightweight ``/changes/database`` call against the
    ``com.apple.clouddocs`` container (the same technique that the Photos
    service uses for ``com.apple.photos.cloud``).  The response contains
    the user's zones, and each zone's ``zoneID`` includes the canonical
    ``ownerRecordName`` (format: ``_<32 hex chars>``).
    """
    try:
        ck_root = api.get_webservice_url("ckdatabasews")
    except Exception:
        log.debug(t("icloud.ckdatabasews_missing"))
        return None

    endpoint = f"{ck_root}/database/1/com.apple.clouddocs/production/private"
    url = f"{endpoint}/changes/database"
    try:
        resp = api.session.post(url, data="{}", headers={
            "Content-Type": "text/plain",
        })
        if not resp.ok:
            log.debug(t("icloud.cloudkit_changes_error"), resp.status_code)
            return None
        zones = resp.json().get("zones", [])
    except Exception as exc:
        log.debug(t("icloud.cloudkit_changes_failed"), exc)
        return None

    # Look for the default zone or any non-deleted zone with an ownerRecordName
    for zone in zones:
        if zone.get("deleted"):
            continue
        owner = zone.get("zoneID", {}).get("ownerRecordName")
        if owner:
            log.info(
                t("icloud.cloudkit_owner_zone"),
                zone["zoneID"].get("zoneName", "?"),
                owner,
            )
            return owner

    log.debug(t("icloud.cloudkit_no_zone"))
    return None


def get_user_record(apple_id: str) -> str | None:
    """Return the cached CloudKit ownerRecordName for *apple_id*, or None."""
    return _user_records.get(apple_id)



def get_drive_folders(apple_id: str) -> list[dict]:
    """List top-level iCloud Drive folders for simple mode selection.

    Each dict contains:
      - name: folder/file name
      - type: "folder" or "file"
      - size: file size or None
      - shared_not_owned: True if folder is shared *with* this user by
        someone else (cannot be downloaded via the standard API)
    """
    return _read_session_query(apple_id, lambda api: _drive_folders(apple_id, api))


def _drive_folders(apple_id: str, api: PyiCloudService) -> list[dict]:
    # Determine the current user's CloudKit ownerRecordName via the
    # ckdatabasews /changes/database endpoint — the only reliable source.
    user_record = _user_records.get(apple_id) or _fetch_cloudkit_owner(api)
    if user_record:
        _user_records[apple_id] = user_record
        log.info(t("icloud.cloudkit_owner"), apple_id, user_record)
    else:
        log.warning(
            t("icloud.cloudkit_owner_unknown"),
            apple_id,
        )

    folders = []
    root = api.drive
    for child in root.dir():
        node = root[child]
        share_id = node.data.get("shareID")
        shared_not_owned = False
        if isinstance(share_id, dict):
            owner = share_id.get("zoneID", {}).get("ownerRecordName", "")
            if owner:
                if user_record:
                    shared_not_owned = owner != user_record
                else:
                    shared_not_owned = True
                log.info(
                    t("icloud.folder_owner"),
                    child,
                    owner,
                    t("icloud.share_foreign") if shared_not_owned else t("icloud.share_own"),
                )
        folders.append(
            {
                "name": child,
                "type": "folder" if node.type == "folder" else "file",
                "size": getattr(node, "size", None),
                "shared_not_owned": shared_not_owned,
            }
        )

    return sorted(folders, key=lambda f: (f["shared_not_owned"], f["name"].lower()))


def get_photo_libraries(apple_id: str) -> list[dict]:
    """List Photos CloudKit zones independently of their asset index state."""
    return _read_session_query(apple_id, _photo_libraries)


def _photo_libraries(api: PyiCloudService) -> list[dict]:
    # api.photos performs an index query during construction. Prepare the same
    # authenticated CloudKit access and only request the zone listings here.
    api._request_pcs_for_service("photos")
    service_root = api.get_webservice_url("ckdatabasews")
    params = {
        **api.params,
        "dsid": api.data["dsInfo"]["dsid"],
        "remapEnums": True,
        "getCurrentSyncToken": True,
    }
    endpoint = f"{service_root}/database/1/com.apple.photos.cloud/production"
    has_primary = False
    shared_ids = set()
    for scope in ("private", "shared"):
        client = PhotosCloudKitClient(
            base_url=f"{endpoint}/{scope}", session=api.session, base_params=params,
        )
        response = client.zones_list()
        # pyicloud defaults an omitted zones field to an empty list, including
        # when CloudKit responds with a top-level error inside HTTP 200.
        if (
            "zones" not in response.model_fields_set
            or "serverErrorCode" in (response.model_extra or {})
        ):
            raise PyiCloudServiceUnavailable(t("icloud.photo_libs_invalid_response", scope=scope))
        for zone in response.zones:
            if zone.deleted:
                continue
            zone_name = zone.zoneID.zoneName
            if zone_name == "PrimarySync" and scope == "private":
                has_primary = True
            elif zone_name.startswith("SharedSync-"):
                shared_ids.add(zone_name)

    libraries = []
    if has_primary:
        libraries.append({"id": "PrimarySync", "type": "primary", "name": t("icloud.library_own")})
    libraries.extend(
        {"id": zone_name, "type": "shared", "name": t("icloud.library_shared")}
        for zone_name in sorted(shared_ids)
    )
    return libraries


def check_connection(apple_id: str) -> dict:
    """Check whether the iCloud session for *apple_id* is still valid.

    Attempts to reconnect using saved session tokens and performs a
    lightweight API call (listing Drive root) to verify the session
    actually works.

    Returns a dict with:
        - valid: bool – whether the session is usable
        - message: human-readable status
        - requires_2fa: bool – whether re-authentication with 2FA is needed
    """
    # A pending 2FA session must not be replaced by a fresh login – that
    # would invalidate the verification code the user is about to enter.
    pending = get_pending_2fa_session(apple_id)
    if pending is not None:
        # Probe existing cookies without replacing the pending challenge or
        # sending another code. Apple may already have completed the session.
        if pending._refresh_verified_session():
            try:
                pending.drive.dir()
            except Exception:
                return {
                    "valid": False,
                    "message": t("icloud.confirmed_drive_failed"),
                    "requires_2fa": False,
                }
            return {
                "valid": True,
                "message": t("icloud.connection_active"),
                "requires_2fa": False,
            }
        return {
            "valid": False,
            "message": t("icloud.2fa_pending"),
            "requires_2fa": True,
        }

    # Drop cached session to force a fresh reconnect from saved tokens
    _sessions.pop(apple_id, None)

    cookie_dir = _cookie_dir_for(apple_id)
    try:
        api = PyiCloudService(
            apple_id=apple_id,
            cookie_directory=cookie_dir,
            verify=True,
        )
    except PyiCloudAccountLockedException:
        # Never retry with the stored password against a locked account.
        # After unlocking, Apple requires a fresh sign-in.
        log.warning(t("icloud.account_locked_log"), apple_id)
        return {
            "valid": False,
            "message": t("icloud.account_locked"),
            "requires_2fa": False,
            "requires_password": True,
        }
    except PyiCloudFailedLoginException as exc:
        # Saved token is dead – with a stored password, a fresh full login
        # can renew the session without asking the user for anything.
        api = _stored_password_login(apple_id)
        if api is None:
            msg = str(exc)
            if "No password" in msg or "password" in msg.lower():
                msg = t("icloud.session_expired_relogin")
            else:
                msg = t("icloud.login_failed", exc=exc)
            return {
                "valid": False,
                "message": msg,
                "requires_2fa": False,
                "requires_password": True,
            }
    except Exception as exc:
        return {
            "valid": False,
            "message": t("icloud.connection_error", exc=exc),
            "requires_2fa": False,
        }

    if api.requires_2fa or api.requires_2sa or not api.is_trusted_session:
        _sessions[apple_id] = api
        return {
            "valid": False,
            "message": t("icloud.token_expired"),
            "requires_2fa": True,
        }

    # Verify the session with a lightweight API call
    try:
        api.drive.dir()
    except Exception as exc:
        log.warning(t("icloud.check_drive_failed"), apple_id, exc)
        return {
            "valid": False,
            "message": t("icloud.session_invalid_drive", exc=exc),
            "requires_2fa": False,
        }

    _sessions[apple_id] = api
    return {
        "valid": True,
        "message": t("icloud.connection_active"),
        "requires_2fa": False,
    }


def get_storage_usage(apple_id: str) -> dict | None:
    """Fetch iCloud storage quota and per-media usage for *apple_id*.

    Returns a dict like::

        {
            "used_bytes": 123456789,
            "total_bytes": 5368709120,
            "available_bytes": 5245252331,
            "used_percent": 2.3,
            "quota_over": False,
            "media": [
                {"key": "photos", "label": "Fotos", "color": "#...", "usage_bytes": 100000},
                ...
            ]
        }

    Returns None when no session is available or the API call fails.
    """
    api = get_session(apple_id)
    if api is None:
        return None

    try:
        storage = api.account.storage
        usage = storage.usage

        _fallback_colors = [
            "#5EB0EF", "#F9C74F", "#F77F72", "#90BE6D",
            "#B497D6", "#F9844A", "#4ECDC4", "#AAB7B8",
        ]
        _hex_chars = set("0123456789abcdefABCDEF")

        def _css_color(raw) -> str | None:
            """Return a valid CSS hex colour or ``None``."""
            if not raw or not isinstance(raw, str):
                return None
            c = raw.strip().lstrip("#")
            if len(c) not in (3, 6, 8) or not _hex_chars.issuperset(c):
                return None
            return "#" + c

        media = []
        for idx, (_key, m) in enumerate((storage.usages_by_media or {}).items()):
            try:
                raw_color = m.color
            except (KeyError, AttributeError):
                raw_color = None
            media.append({
                "key": m.key,
                "label": m.label,
                "color": _css_color(raw_color) or _fallback_colors[idx % len(_fallback_colors)],
                "usage_bytes": m.usage_in_bytes,
            })

        # Sort by usage descending so the bar renders large segments first
        media.sort(key=lambda m: m["usage_bytes"], reverse=True)

        return {
            "used_bytes": usage.used_storage_in_bytes,
            "total_bytes": usage.total_storage_in_bytes,
            "available_bytes": usage.available_storage_in_bytes,
            "used_percent": usage.used_storage_in_percent,
            "quota_over": usage.quota_over,
            "media": media,
        }
    except Exception as exc:
        log.warning(t("icloud.storage_unavailable"), apple_id, exc)
        return None


def get_contacts(apple_id: str) -> list[dict] | None:
    """Fetch all contacts for the given account.

    Returns a list of contact dicts or None when no session is available.
    """
    api = get_session(apple_id)
    if api is None:
        return None

    try:
        return api.contacts.all
    except Exception as exc:
        log.error(t("icloud.contacts_error"), apple_id, exc)
        return None


def get_calendars(apple_id: str) -> list[dict] | None:
    """Fetch all calendars for the given account.

    Returns a list of calendar dicts or None when no session is available.
    """
    api = get_session(apple_id)
    if api is None:
        return None

    try:
        return api.calendar.get_calendars()
    except Exception as exc:
        log.error(t("icloud.calendars_error"), apple_id, exc)
        return None


def get_calendar_events(
    apple_id: str,
    from_dt: "datetime | None" = None,
    to_dt: "datetime | None" = None,
) -> list[dict] | None:
    """Fetch calendar events for the given account and date range.

    Returns a list of event dicts or None when no session is available.
    """
    from datetime import datetime

    api = get_session(apple_id)
    if api is None:
        return None

    try:
        return api.calendar.get_events(from_dt=from_dt, to_dt=to_dt)
    except Exception as exc:
        log.error(t("icloud.events_error"), apple_id, exc)
        return None


def _model_to_dict(obj):
    """Best-effort conversion of a pyicloud pydantic model / object to a dict."""
    for attr in ("model_dump", "dict"):
        fn = getattr(obj, attr, None)
        if callable(fn):
            try:
                return fn()
            except Exception:
                pass
    if isinstance(obj, dict):
        return obj
    return {k: v for k, v in vars(obj).items() if not k.startswith("_")}


# pyicloud >= 2026.10.1 keeps write-side bookkeeping on Reminder models: the
# server copies of title/notes (duplicates of ``title``/``desc``) and an Apple
# account id from early-reminder payloads. They are not reminder content.
_REMINDER_INTERNAL_FIELDS = ("server_title", "server_desc", "early_reminder_account_id")


def _reminder_to_dict(rem) -> dict:
    data = _model_to_dict(rem)
    for key in _REMINDER_INTERNAL_FIELDS:
        data.pop(key, None)
    return data


def _is_missing_zone_error(exc: Exception) -> bool:
    """Return True when the error means the account has no Notes/Reminders zone.

    Accounts that never used Notes or Reminders have no CloudKit zone, so Apple
    answers with ``ZONE_NOT_FOUND``. pyicloud surfaces this either directly in
    the message (Notes: ``Not Found (404): … ZONE_NOT_FOUND``) or wrapped as a
    response-validation error whose ``payload`` still carries the raw marker
    (Reminders: ``Changes response validation failed``). This is a benign
    "empty" condition, not a real backup failure.
    """
    markers = ("ZONE_NOT_FOUND", "Zone does not exist")
    haystack = str(exc)
    payload = getattr(exc, "payload", None)
    if payload is not None:
        try:
            haystack += json.dumps(payload, default=str)
        except Exception:
            haystack += repr(payload)
    return any(marker in haystack for marker in markers)


def get_reminders(apple_id: str) -> dict | None:
    """Fetch all reminder lists and reminders for the given account.

    Returns ``{"lists": [...], "reminders": [...]}`` (each a plain dict) or
    None when no session is available / the service is unreachable. An account
    without a Reminders zone yields empty lists rather than an error.
    """
    api = get_session(apple_id)
    if api is None:
        return None

    try:
        lists = [_model_to_dict(lst) for lst in api.reminders.lists()]
        reminders = [_reminder_to_dict(rem) for rem in api.reminders.reminders()]
        return {"lists": lists, "reminders": reminders}
    except Exception as exc:
        if _is_missing_zone_error(exc):
            log.info(t("icloud.no_reminders"), apple_id)
            return {"lists": [], "reminders": []}
        log.error(t("icloud.reminders_error"), apple_id, exc)
        return None


def get_notes(apple_id: str) -> dict | None:
    """Fetch all Notes folders and notes (with text/html) for the account.

    Returns ``{"folders": [...], "notes": [...]}`` or None when no session is
    available. Locked notes are included as metadata but without content,
    since they cannot be decrypted server-side.
    """
    api = get_session(apple_id)
    if api is None:
        return None

    # pyicloud cached Anhang-Metadaten samt signierter Download-URLs im
    # Speicher. Die Signaturen laufen nach wenigen Stunden ab, daher liefert
    # eine wiederverwendete Session beim nächsten Lauf nur noch 410 Gone.
    # Cache vor jedem Abruf leeren, damit frische URLs geholt werden.
    att_cache = getattr(getattr(api, "notes", None), "_attachment_meta_cache", None)
    if isinstance(att_cache, dict):
        att_cache.clear()

    try:
        folders = [_model_to_dict(f) for f in api.notes.folders()]
        notes: list[dict] = []
        for summary in api.notes.iter_all():
            meta = _model_to_dict(summary)
            note_id = meta.get("id")
            if meta.get("is_deleted"):
                continue
            if not meta.get("is_locked") and note_id:
                try:
                    full = api.notes.get(note_id, with_attachments=True)
                    meta = _model_to_dict(full)
                except Exception as exc:
                    log.warning(t("icloud.note_load_failed"), note_id, exc)
            notes.append(meta)
        return {"folders": folders, "notes": notes}
    except Exception as exc:
        if _is_missing_zone_error(exc):
            log.info(t("icloud.no_notes"), apple_id)
            return {"folders": [], "notes": []}
        log.error(t("icloud.notes_error"), apple_id, exc)
        return None


def download_note_asset(apple_id: str, url: str, dest_path) -> bool:
    """Download a single Notes attachment URL to *dest_path*.

    Uses pyicloud's raw CloudKit asset downloader when available (it knows
    how to follow the signed asset URLs), falling back to a plain session
    GET. Returns True on success.
    """
    api = get_session(apple_id)
    if api is None or not url:
        return False

    raw = getattr(getattr(api, "notes", None), "_raw", None)
    try:
        if raw is not None and hasattr(raw, "download_asset_stream"):
            with open(dest_path, "wb") as fh:
                for chunk in raw.download_asset_stream(url):
                    fh.write(chunk)
            return True
        resp = api.session.get(url)
        if resp.ok:
            with open(dest_path, "wb") as fh:
                fh.write(resp.content)
            return True
        log.warning(t("icloud.attachment_http"), resp.status_code, url)
    except Exception as exc:
        log.warning(t("icloud.attachment_failed"), url, exc)
    return False


def disconnect(apple_id: str) -> None:
    """Remove a session from the in-memory cache."""
    _sessions.pop(apple_id, None)
