"""Core backup logic for iCloud Drive, iCloud Photos, and iCloud Contacts."""

import gc
import hashlib
import json
import logging
import os
import re
import shutil
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from fnmatch import fnmatch
from pathlib import Path
from shutil import copyfileobj
from urllib.parse import urlsplit

from pyicloud.exceptions import (
    PyiCloud2FARequiredException,
    PyiCloud2SARequiredException,
    PyiCloudAPIResponseException,
    PyiCloudFailedLoginException,
    PyiCloudServiceUnavailable,
)

from app.config import settings
from app.i18n import t
from app.models import SyncPolicy
from app.services import icloud_service

log = logging.getLogger("icloud-backup")


# Format used for the per-run archive sub-directory (local time, filesystem-safe).
ARCHIVE_TIMESTAMP_FORMAT = "%Y-%m-%d_%H-%M"
_ARCHIVE_TIMESTAMP_RE = re.compile(r"^\d{4}-\d{2}-\d{2}_\d{2}-\d{2}$")


def current_archive_timestamp() -> str:
    """Return the timestamp used for the current backup-run archive sub-dir."""
    return datetime.now().strftime(ARCHIVE_TIMESTAMP_FORMAT)


def prune_old_archives(retention_days: int) -> int:
    """Delete archive run-directories older than *retention_days*.

    Top-level directories under ``settings.archive_path`` whose name matches
    the ``YYYY-MM-DD_HH-MM`` pattern and whose parsed timestamp is older
    than the cutoff are removed. ``retention_days <= 0`` disables pruning.

    Returns the number of directories that were removed.
    """
    if retention_days is None or retention_days <= 0:
        return 0

    base = settings.archive_path
    if not base.exists():
        return 0

    cutoff = datetime.now() - timedelta(days=retention_days)
    removed = 0
    for entry in base.iterdir():
        if not entry.is_dir() or not _ARCHIVE_TIMESTAMP_RE.match(entry.name):
            continue
        try:
            entry_dt = datetime.strptime(entry.name, ARCHIVE_TIMESTAMP_FORMAT)
        except ValueError:
            continue
        if entry_dt >= cutoff:
            continue
        try:
            shutil.rmtree(entry)
            removed += 1
            log.info(t("backup.archive_deleted"), retention_days, entry)
        except OSError as exc:
            log.error(t("backup.archive_delete_failed"), entry, exc)
    return removed


# ---------------------------------------------------------------------------
# Live progress tracking
# ---------------------------------------------------------------------------

_progress: dict[str, dict] = {}  # keyed by apple_id
_progress_lock = threading.Lock()
_cancel_events: dict[str, threading.Event] = {}


def get_progress(config_id: str) -> dict | None:
    with _progress_lock:
        return _progress.get(config_id)


def _set_progress(config_id: str, data: dict) -> None:
    with _progress_lock:
        _progress[config_id] = data


def _clear_progress(config_id: str) -> None:
    with _progress_lock:
        _progress.pop(config_id, None)
        _cancel_events.pop(config_id, None)


def request_cancel(config_id: str) -> bool:
    """Request cancellation of a running backup. Returns True if a backup was running."""
    with _progress_lock:
        ev = _cancel_events.get(config_id)
        if ev is None:
            return False
        ev.set()
        return True


def _is_cancelled(config_id: str | None) -> bool:
    """Check whether cancellation has been requested."""
    if config_id is None:
        return False
    with _progress_lock:
        ev = _cancel_events.get(config_id)
        return ev is not None and ev.is_set()


def _register_cancel_event(config_id: str) -> None:
    """Register the cancel event, preserving a request made during preflight."""
    with _progress_lock:
        _cancel_events.setdefault(config_id, threading.Event())


class BackupCancelled(Exception):
    """Raised when a running backup is cancelled by the user."""


def _check_cancel(config_id: str | None) -> None:
    """Raise BackupCancelled if cancellation was requested."""
    if _is_cancelled(config_id):
        raise BackupCancelled()


# ---------------------------------------------------------------------------
# Etag cache
# ---------------------------------------------------------------------------

def _cache_path(destination: str, folder_name: str) -> Path:
    """Return the path to the etag cache file for a given folder."""
    safe = folder_name.replace("/", "_")
    return settings.config_path / f".icloud-backup-state-{destination}-{safe}.json"


def _load_cache(destination: str, folder_name: str) -> dict:
    path = _cache_path(destination, folder_name)
    if path.exists():
        try:
            return json.loads(path.read_text())
        except Exception:
            log.warning(t("backup.cache_corrupt"), path)
    return {}


def _save_cache(destination: str, folder_name: str, cache: dict) -> None:
    path = _cache_path(destination, folder_name)
    try:
        path.write_text(json.dumps(cache, indent=2))
    except Exception as exc:
        log.warning(t("backup.cache_save_failed"), exc)


# ---------------------------------------------------------------------------
# Photo fingerprint cache
# ---------------------------------------------------------------------------

def _photo_cache_path(destination: str, library_name: str) -> Path:
    """Return the path to the photo fingerprint cache for a library."""
    safe = library_name.replace("/", "_").replace(" ", "_")
    return settings.config_path / f".icloud-photo-cache-{destination}-{safe}.json"


def _load_photo_cache(destination: str, library_name: str) -> dict:
    path = _photo_cache_path(destination, library_name)
    if path.exists():
        try:
            return json.loads(path.read_text())
        except Exception:
            log.warning(t("backup.photo_cache_corrupt"), path)
    return {}


def _save_photo_cache(destination: str, library_name: str, cache: dict) -> None:
    path = _photo_cache_path(destination, library_name)
    try:
        path.write_text(json.dumps(cache, indent=2))
    except Exception as exc:
        log.warning(t("backup.photo_cache_save_failed"), exc)


def _photo_fingerprint(photo) -> str | None:
    """Extract the best available fingerprint from a photo for change detection.

    Checks (in order of preference):
    1. resOriginalFingerprint – content hash of the original file
    2. recordChangeTag – changes whenever the record is modified
    Falls back to None when neither is available.
    """
    try:
        master = getattr(photo, "_master_record", None) or {}
        fields = master.get("fields", {})

        fp = fields.get("resOriginalFingerprint", {}).get("value")
        if fp:
            return f"fp:{fp}"

        ct = master.get("recordChangeTag")
        if ct:
            return f"ct:{ct}"
    except Exception:
        pass
    return None


# ---------------------------------------------------------------------------
# Exclusion helpers
# ---------------------------------------------------------------------------

def _is_glob(pattern: str) -> bool:
    return any(c in pattern for c in ("*", "?", "["))


def is_excluded(rel_path: str, excludes: list[str]) -> bool:
    """Check whether *rel_path* matches any exclusion pattern.

    Supported patterns:
      - Glob patterns without slash: ``*.tmp``, ``.git`` – matches any
        individual path component
      - Glob patterns with slash: ``Medien/*`` – matches the full relative
        path (fnmatch treats ``*`` as matching any character including ``/``)
      - Simple names (no slash): matches any path component
      - Path patterns (with slash, no globs): ``Ablage/gescannte Alben``
        matches if *rel_path* starts with or equals the pattern
    """
    if not excludes:
        return False

    parts = rel_path.split("/")
    for pattern in excludes:
        if _is_glob(pattern):
            if "/" in pattern:
                # Path-based glob: match against the full relative path
                if fnmatch(rel_path, pattern):
                    return True
            else:
                # Component-level glob: match against individual parts
                if any(fnmatch(p, pattern) for p in parts):
                    return True
        elif "/" in pattern:
            if rel_path.startswith(pattern) or rel_path == pattern:
                return True
        else:
            if pattern in parts:
                return True
    return False


def _adjust_excludes_for_folder(folder_name: str, excludes: list[str] | None) -> list[str]:
    """Strip *folder_name* prefix from path-based exclusion patterns.

    When syncing folder "Ablage", internal paths are relative to that folder
    (e.g. "gescannte Alben/file.pdf").  If the user set an exclusion like
    "Ablage/gescannte Alben", we need to strip the "Ablage/" prefix so the
    pattern becomes "gescannte Alben" which will match the relative path.

    This also handles glob patterns: "Medien/*" becomes "*" when syncing
    the "Medien" folder.
    """
    if not excludes:
        return []
    prefix = folder_name + "/"
    adjusted = []
    for pattern in excludes:
        if "/" in pattern and pattern.startswith(prefix):
            stripped = pattern[len(prefix):]
            if stripped:
                adjusted.append(stripped)
            # else: pattern == folder_name + "/" → skip entire folder (shouldn't happen)
        else:
            adjusted.append(pattern)
    return adjusted


# ---------------------------------------------------------------------------
# iCloud Drive backup
# ---------------------------------------------------------------------------

# Characters that have special meaning in URLs and may cause issues with
# the iCloud document service when they appear in folder/file names.
_URL_SPECIAL_CHARS = set("#%?&+")


def _has_url_special_chars(path: str) -> bool:
    """Return True if *path* contains characters problematic for the iCloud API.

    Checks for URL-reserved characters (#, %, ?, &, +) as well as non-ASCII
    characters (e.g. ®, ü, é) which can also cause 404 errors.
    """
    if _URL_SPECIAL_CHARS.intersection(path):
        return True
    # Non-ASCII characters can also cause issues with the iCloud document API
    try:
        path.encode("ascii")
    except UnicodeEncodeError:
        return True
    return False


def _retrieve_item_details(connection, drivewsid: str, share_id=None):
    """Fetch fresh item details via retrieveItemDetailsInFolders.

    Unlike ``connection.get_node_data()``, this passes *drivewsid* directly
    without wrapping it in ``FOLDER::com.apple.CloudDocs::``, so it works
    correctly for FILE nodes as well.

    When *share_id* is provided (a dict from the node's ``shareID`` field),
    it is included in the payload — required for files inside shared folders.
    """
    try:
        payload = {"drivewsid": drivewsid, "partialData": False}
        if share_id:
            payload["shareID"] = share_id
        response = connection.session.post(
            connection._service_root + "/retrieveItemDetailsInFolders",
            params=connection.params,
            data=json.dumps([payload]),
        )
        if response.ok:
            items = response.json()
            if items:
                return items[0]
    except Exception:
        pass
    return None


def _is_not_found(exc: Exception) -> bool:
    """Return True if *exc* represents an HTTP 404 / Not Found response."""
    # pyicloud raises PyiCloudAPIResponseException with a .code attribute
    code = getattr(exc, "code", None)
    if code == 404:
        return True
    # Also match by message for robustness
    msg = str(exc).lower()
    return "not found" in msg or "404" in msg


def _candidate_document_ids(*items: dict | None) -> list[str]:
    """Collect plausible document IDs from node metadata.

    For shared-folder files, Apple sometimes accepts IDs other than ``docwsid``
    (e.g. ``item_id``). This helper deduplicates candidates while preserving
    order.
    """
    candidates: list[str] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        for key in ("docwsid", "item_id", "drivewsid", "unifiedToken"):
            value = item.get(key)
            if not isinstance(value, str) or not value:
                continue
            if value not in candidates:
                candidates.append(value)
            if "::" in value:
                raw_value = value.rsplit("::", 1)[-1]
                if raw_value and raw_value not in candidates:
                    candidates.append(raw_value)
    return candidates


def _shared_zone(share_id, default_zone: str = "com.apple.CloudDocs") -> str:
    """Derive the owner-qualified zone for shared folder downloads.

    Apple's download endpoint requires the zone in the URL path to include
    the owner's record name for files that live inside shared folders, e.g.
    ``com.apple.CloudDocs:_5396900b742748a42abcde5a45fcaff8``.
    """
    if not isinstance(share_id, dict):
        return default_zone
    zone_id = share_id.get("zoneID", {})
    owner = zone_id.get("ownerRecordName", "")
    zone_name = zone_id.get("zoneName", default_zone)
    if owner:
        return f"{zone_name}:{owner}"
    return default_zone


def _share_owner_record_name(share_id) -> str | None:
    """Return ``shareID.zoneID.ownerRecordName`` if present."""
    if not isinstance(share_id, dict):
        return None
    zone_id = share_id.get("zoneID")
    if not isinstance(zone_id, dict):
        return None
    owner = zone_id.get("ownerRecordName")
    return owner if isinstance(owner, str) and owner else None


def _download_with_share_context(connection, docwsid, zone, share_id, **kwargs):
    """Download a file from a shared folder by including shareID context.

    Apple's ``/download/by_id`` endpoint may require shareID information
    for files that live inside shared folders.  We build the same request
    that ``DriveService.get_file()`` would, but additionally flatten the
    *share_id* dict into the query parameters.

    The *zone* embedded in the URL path is automatically upgraded to the
    owner-qualified form (e.g. ``com.apple.CloudDocs:<ownerRecordName>``)
    when *share_id* contains a ``zoneID`` with an ``ownerRecordName``.
    """
    from pyicloud.exceptions import PyiCloudAPIResponseException

    file_params = dict(connection.params)
    file_params["document_id"] = docwsid

    # share_id can contain nested dictionaries (e.g. zoneID). Flatten
    # scalar values into query params so the request can carry the full
    # shared-folder context expected by Apple's API.
    if isinstance(share_id, dict):
        def _flatten_share_id(data: dict, prefix: str = "") -> None:
            for key, value in data.items():
                full_key = f"{prefix}.{key}" if prefix else key
                if isinstance(value, dict):
                    _flatten_share_id(value, full_key)
                    continue
                if isinstance(value, (str, int)):
                    file_params[full_key] = value
                    # Some backends accept nested members without prefix
                    # (e.g. "zoneName" instead of "zoneID.zoneName").
                    file_params.setdefault(key, value)

        _flatten_share_id(share_id)
    elif isinstance(share_id, str):
        file_params["shareID"] = share_id

    # Use the owner-qualified zone for the URL path so the request is
    # routed to the correct CloudKit zone that actually owns the file.
    effective_zone = _shared_zone(share_id, zone)

    response = connection.session.get(
        connection._document_root + f"/ws/{effective_zone}/download/by_id",
        params=file_params,
    )
    if not response.ok:
        raise PyiCloudAPIResponseException(response.reason, response.status_code)

    response_json = response.json()
    data_token = response_json.get("data_token")
    package_token = response_json.get("package_token")
    if data_token and data_token.get("url"):
        return connection.session.get(data_token["url"], params=connection.params, **kwargs)
    if package_token and package_token.get("url"):
        return connection.session.get(package_token["url"], params=connection.params, **kwargs)
    raise KeyError("No data_token or package_token in response")



def _open_drive_node(node, rel_path: str, **kwargs):
    """Open a drive node file with fallback on 404 errors.

    The iCloud document service may return 404 for files in folders whose
    name contains special characters (e.g. ``#scanner``) or for files
    with non-ASCII names (e.g. ``Allianz®.pdf``).  The 404 can also occur
    for files inside **shared folders** (``FILE_IN_SHARED_FOLDER`` prefix
    in ``drivewsid``) because the standard download call is missing the
    ``shareID`` context that Apple's API needs to locate the document.

    pyicloud's ``node.open()`` already addresses shared-folder documents by
    their owner when the node data has an ``owner`` dict (since 2026.10.0).
    On any 404 we attempt these fallbacks:

    0a. For shared-folder files: pyicloud's owner path, with the owner taken
        from ``shareID`` (only if ``node.open()`` did not already use it).
    0b. For shared-folder files: retry with the owner-qualified zone.
    1. Re-fetch the node metadata via ``retrieveItemDetailsInFolders``
       (POST with JSON body — immune to URL-encoding issues, includes
       ``shareID`` for shared folders) and retry with the fresh
       ``docwsid`` and ``zone``.
    2. For shared-folder files: retry the download with the ``shareID``
       fields included as query parameters.
    3. Pass the ``drivewsid`` as ``document_id``.
    4. Extract the raw UUID from ``drivewsid`` and try that.
    """
    try:
        return node.open(**kwargs)
    except Exception as first_exc:
        # Only attempt fallbacks for "Not Found" errors; other failures
        # (auth, network, …) should propagate immediately.
        if not _is_not_found(first_exc):
            raise

        docwsid = node.data.get("docwsid", "?")
        drivewsid = node.data.get("drivewsid", "")
        zone = node.data.get("zone", "com.apple.CloudDocs")
        share_id = node.data.get("shareID")
        is_shared = drivewsid.startswith("FILE_IN_SHARED_FOLDER")

        # For shared-folder files the download zone must include the
        # owner's record name so the request is routed to the correct
        # CloudKit zone (e.g. "com.apple.CloudDocs:<ownerRecordName>").
        download_zone = _shared_zone(share_id, zone) if is_shared and share_id else zone

        log.debug(
            t("backup.drive_open_failed"),
            rel_path, docwsid, drivewsid, zone, download_zone,
            json.dumps(share_id) if share_id else "None",
            first_exc,
        )

        # Dump full node data keys for shared-folder files (diagnostic)
        if is_shared:
            log.debug(
                t("backup.drive_shared_file_detected"),
                sorted(node.data.keys()),
            )

        # Fallback 0a (owner path): pyicloud >= 2026.10.0 addresses shared
        # documents as ``/download/by_id/<ownerRecordName>``, but node.open()
        # only does so when the node carries an ``owner`` dict. If it did not,
        # retry that form with the owner taken from the shareID.
        share_owner = _share_owner_record_name(share_id)
        upstream_owner = node.data.get("owner") if isinstance(node.data.get("owner"), dict) else {}
        if is_shared and share_owner and upstream_owner.get("ownerRecordName") != share_owner:
            try:
                log.debug(
                    t("backup.drive_try_owner_record"),
                    share_owner, rel_path, docwsid,
                )
                return node.connection.get_file(
                    docwsid, zone=zone, owner_record_name=share_owner, **kwargs,
                )
            except Exception:
                log.debug(t("backup.drive_fallback0_failed"), rel_path)

        # Fallback 0b (shared zone): the initial node.open() used the plain
        # zone (e.g. "com.apple.CloudDocs") but shared-folder files live in
        # the owner's zone.  Retry with the owner-qualified zone immediately.
        if is_shared and share_id and download_zone != zone:
            try:
                log.debug(
                    t("backup.drive_try_owner_zone"),
                    download_zone, rel_path, docwsid,
                )
                return node.connection.get_file(docwsid, zone=download_zone, **kwargs)
            except Exception:
                log.debug(t("backup.drive_fallback0_failed"), rel_path)

        # Fallback 1: re-fetch node metadata to obtain fresh IDs.
        # We call the API directly instead of get_node_data() because the
        # latter wraps every ID in "FOLDER::com.apple.CloudDocs::" which
        # produces an invalid key for FILE nodes.
        # For shared-folder files we include the shareID in the POST body.
        fresh_data = None
        if drivewsid:
            try:
                fresh_data = _retrieve_item_details(
                    node.connection, drivewsid, share_id=share_id,
                )
            except Exception:
                log.debug(t("backup.drive_fallback1b_failed"), rel_path)

        candidates = _candidate_document_ids(node.data, fresh_data)
        if fresh_data:
            zone = fresh_data.get("zone", zone)
            # Recompute download_zone in case fresh metadata changed the zone
            download_zone = _shared_zone(share_id, zone) if is_shared and share_id else zone
            log.debug(
                t("backup.drive_fallback_candidates"),
                rel_path,
                zone,
                download_zone,
                candidates,
            )

            # Try normal get_file() for fresh docwsid first (fast path).
            fresh_docwsid = fresh_data.get("docwsid", "")
            if fresh_docwsid:
                try:
                    return node.connection.get_file(fresh_docwsid, zone=download_zone, **kwargs)
                except Exception:
                    log.debug(t("backup.drive_fallback1_failed"), rel_path)

        # Fallback 2: for shared-folder files, retry download with shareID
        # context included in the query parameters. Try multiple candidate IDs.
        if is_shared and share_id:
            for candidate_id in candidates or [docwsid]:
                try:
                    log.debug(
                        t("backup.drive_try_share_id"),
                        rel_path,
                        candidate_id,
                        download_zone,
                    )
                    return _download_with_share_context(
                        node.connection, candidate_id, download_zone, share_id, **kwargs,
                    )
                except Exception:
                    log.debug(
                        t("backup.drive_fallback2_failed"),
                        rel_path,
                        candidate_id,
                    )

        # Fallback 3: try using drivewsid as document_id
        if drivewsid and drivewsid != docwsid:
            try:
                log.debug(t("backup.drive_try_drivewsid"), drivewsid, download_zone)
                return node.connection.get_file(drivewsid, zone=download_zone, **kwargs)
            except Exception:
                log.debug(t("backup.drive_fallback3_failed"), rel_path)

        # Fallback 4: extract the raw UUID from drivewsid
        # (format is typically "FILE::com.apple.CloudDocs::uuid")
        if drivewsid and "::" in drivewsid:
            raw_id = drivewsid.rsplit("::", 1)[-1]
            if raw_id and raw_id != docwsid and raw_id != drivewsid:
                try:
                    log.debug(t("backup.drive_try_raw_id"), raw_id, download_zone)
                    return node.connection.get_file(raw_id, zone=download_zone, **kwargs)
                except Exception:
                    log.debug(t("backup.drive_fallback4_failed"), rel_path)

        raise first_exc

def _walk_remote(node, prefix: str = "", excludes: list[str] | None = None,
                 cache: dict | None = None):
    """Recursively yield ``(relative_path, node)`` for all files under *node*.

    When *cache* is provided, folders whose etag matches the cached value
    are skipped entirely.  Yields an additional sentinel
    ``(folder_rel_path, None, new_etag)`` for folders so the caller can
    update the cache after an error-free run.
    """
    excludes = excludes or []
    # An incomplete listing is not an empty folder. Let failures escape so
    # sync_drive_folder aborts before reconciliation can remove local files.
    children = node.dir()

    for name in children:
        child = node[name]
        rel = f"{prefix}/{name}" if prefix else name

        if is_excluded(rel, excludes):
            log.debug("Excluded: %s", rel)
            continue

        if child.type == "folder":
            # Etag-based skip
            child_etag = getattr(child, "etag", None)
            if cache is not None and child_etag:
                cached_etag = cache.get(rel)
                if cached_etag and cached_etag == child_etag:
                    log.debug(t("backup.cache_hit_etag"), rel)
                    continue

            yield from _walk_remote(child, rel, excludes, cache)

            # Yield folder etag so caller can update cache
            if child_etag:
                yield rel, None, child_etag
        else:
            yield rel, child, None


def _file_needs_update(node, local_path: Path) -> bool:
    """Return True when the local file is missing or outdated."""
    if not local_path.exists():
        log.debug(
            t("backup.update_needed_missing"),
            local_path.name,
        )
        return True
    try:
        remote_size = node.size or 0
        local_size = local_path.stat().st_size
        if remote_size != local_size:
            log.debug(
                t("backup.update_needed_size"),
                local_path.name, remote_size, local_size,
            )
            return True
        remote_mtime = node.date_modified.timestamp() if node.date_modified else 0
        local_mtime = local_path.stat().st_mtime
        if abs(remote_mtime - local_mtime) > 2:
            log.debug(
                t("backup.update_needed_mtime"),
                local_path.name, remote_mtime, local_mtime,
                abs(remote_mtime - local_mtime),
            )
            return True
    except Exception as exc:
        log.debug(
            t("backup.update_needed_check_failed"),
            local_path.name, exc,
        )
        return True
    return False


def _apply_sync_policy(
    local_file: Path,
    rel_path: str,
    policy: str,
    archive_dest: Path,
    stats: dict,
) -> None:
    """Handle an orphaned local file according to the sync policy.

    *policy* is one of ``"keep"``, ``"delete"``, ``"archive"``.
    """
    if policy == SyncPolicy.KEEP:
        return

    if policy == SyncPolicy.ARCHIVE:
        target = archive_dest / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            shutil.move(str(local_file), str(target))
            log.info(t("backup.archived_remote_removed"), rel_path, target)
            stats["archived"] += 1
        except Exception as exc:
            log.error(t("backup.archive_error"), rel_path, exc)
            stats["errors"] += 1
        return

    # policy == "delete"
    try:
        local_file.unlink()
        log.info(t("backup.deleted_remote_removed"), rel_path)
        stats["deleted"] += 1
    except Exception as exc:
        log.error(t("backup.delete_error"), rel_path, exc)
        stats["errors"] += 1


def _sync_drive_file(
    node,
    rel_path: str,
    local_path: Path,
    stats: dict,
    pkg_sizes: dict[str, int],
    dry_run: bool = False,
) -> bool:
    """Download one Drive file node to *local_path* when it is new or outdated.

    Updates *stats* and *pkg_sizes* in place. Returns True when a download
    was attempted (successfully or not), False when the file was skipped.
    """
    # Package size cache: iCloud delivers bundles (e.g. .sparsebundle)
    # as compressed archives via package_token.  The metadata size
    # (node.size) differs from the actual download size, so a normal
    # size comparison would trigger an unnecessary re-download every
    # run.  When a previous download recorded the real on-disk size we
    # accept it if the mtime also still matches.
    if local_path.exists() and rel_path in pkg_sizes:
        try:
            _st = local_path.stat()
            if _st.st_size == pkg_sizes[rel_path]:
                remote_mtime = node.date_modified.timestamp() if node.date_modified else 0
                if abs(remote_mtime - _st.st_mtime) <= 2:
                    log.debug(t("backup.package_cache_hit"), rel_path, pkg_sizes[rel_path])
                    stats["skipped"] += 1
                    return False
        except OSError:
            pass

    if not _file_needs_update(node, local_path):
        stats["skipped"] += 1
        return False

    # Log remote node metadata to help diagnose repeated downloads
    _node_type = getattr(node, "type", "unknown")
    _node_size = node.size if node.size else 0
    _node_mtime = node.date_modified if node.date_modified else None
    _node_drivewsid = node.data.get("drivewsid", "") if hasattr(node, "data") else ""
    log.debug(
        t("backup.download_starting"),
        rel_path, _node_type, _node_size, _node_mtime, _node_drivewsid,
    )

    if dry_run:
        log.info(t("backup.dry_run_would_download"), rel_path)
        stats["downloaded"] += 1
        return False

    local_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = local_path.with_suffix(local_path.suffix + ".tmp")

    try:
        with open(tmp_path, "wb") as fh:
            response = _open_drive_node(node, rel_path, stream=True)
            copyfileobj(response.raw, fh)
        tmp_path.rename(local_path)

        if node.date_modified:
            mtime = node.date_modified.timestamp()
            os.utime(local_path, (mtime, mtime))

        # Log post-download comparison to detect persistent mismatches
        _local_stat = local_path.stat()
        _local_size = _local_stat.st_size
        _local_mtime = _local_stat.st_mtime
        if _node_size and _local_size != _node_size:
            log.info(
                t("backup.package_download"),
                rel_path, _node_size, _local_size,
            )
            pkg_sizes[rel_path] = _local_size
        if _node_mtime:
            _remote_ts = _node_mtime.timestamp()
            if abs(_remote_ts - _local_mtime) > 2:
                log.warning(
                    t("backup.mtime_mismatch"),
                    rel_path, _remote_ts, _local_mtime,
                    abs(_remote_ts - _local_mtime),
                )

        log.info(t("backup.downloaded"), rel_path)
        stats["downloaded"] += 1
    except Exception as exc:
        log.error(t("backup.download_error"), rel_path, exc)
        _drivewsid = node.data.get("drivewsid", "")
        if _drivewsid.startswith("FILE_IN_SHARED_FOLDER"):
            log.warning(
                t("backup.hint_shared_folder"),
                rel_path,
            )
        elif _has_url_special_chars(rel_path):
            log.warning(
                t("backup.hint_special_chars"),
                rel_path,
            )
        if tmp_path.exists():
            tmp_path.unlink()
        stats["errors"] += 1
    return True


def sync_drive_folder(
    apple_id: str,
    folder_name: str,
    destination_path: Path,
    destination_key: str,
    excludes: list[str] | None = None,
    dry_run: bool = False,
    config_id: str | None = None,
    sync_policy: str = SyncPolicy.DELETE,
    archive_base: Path | None = None,
) -> dict:
    """Synchronise a single iCloud Drive folder to *destination_path*.

    Returns stats dict: ``{downloaded, deleted, archived, skipped, errors}``.
    """
    stats = {"downloaded": 0, "deleted": 0, "archived": 0, "skipped": 0, "errors": 0}

    api = icloud_service.get_session(apple_id)
    if api is None:
        log.error(t("backup.no_session"), apple_id)
        return {**stats, "errors": 1}

    try:
        folder_node = api.drive[folder_name]
    except (KeyError, Exception) as exc:
        log.error(t("backup.folder_not_found"), folder_name, exc)
        return {**stats, "errors": 1}

    # Skip folders shared *with* this user by another Apple-ID.
    share_id = folder_node.data.get("shareID")
    if isinstance(share_id, dict):
        owner = share_id.get("zoneID", {}).get("ownerRecordName", "")
        if owner:
            user_record = icloud_service.get_user_record(apple_id)
            if not user_record or owner != user_record:
                log.warning(
                    t("backup.folder_foreign_share"),
                    folder_name,
                )
                return stats

    dest = destination_path / folder_name
    dest.mkdir(parents=True, exist_ok=True)

    # Adjust exclusion patterns: strip folder_name prefix from path patterns
    # so "Ablage/gescannte Alben" becomes "gescannte Alben" inside the Ablage walk
    adjusted_excludes = _adjust_excludes_for_folder(folder_name, excludes)

    # Load etag cache
    cache = _load_cache(destination_key, folder_name)
    new_etags: dict[str, str] = {}
    pkg_sizes: dict[str, int] = cache.get("_package_sizes", {})

    remote_files: set[str] = set()

    for rel_path, node, etag in _walk_remote(folder_node, excludes=adjusted_excludes, cache=cache):
        _check_cancel(config_id)

        # Folder etag sentinel
        if node is None and etag:
            new_etags[rel_path] = etag
            continue

        remote_files.add(rel_path)
        if not _sync_drive_file(
            node, rel_path, dest / rel_path, stats, pkg_sizes, dry_run,
        ):
            continue

        # Update progress
        if config_id is not None:
            _set_progress(config_id, {
                "phase": "drive",
                "folder": folder_name,
                "current_file": rel_path,
                **stats,
            })

    # Handle local files that no longer exist remotely
    if not dry_run and sync_policy != SyncPolicy.KEEP:
        archive_root = archive_base or (settings.archive_path / destination_key)
        archive_dest = archive_root / "drive" / folder_name
        for local_file in dest.rglob("*"):
            if local_file.is_file() and not local_file.name.endswith(".tmp"):
                rel = str(local_file.relative_to(dest))
                if rel not in remote_files:
                    _apply_sync_policy(local_file, rel, sync_policy, archive_dest, stats)

        # Clean up empty directories
        for dirpath in sorted(dest.rglob("*"), reverse=True):
            if dirpath.is_dir() and not any(dirpath.iterdir()):
                dirpath.rmdir()

    # Save etag cache only when no errors occurred
    if stats["errors"] == 0:
        cache.update(new_etags)
        # Prune package sizes for files that no longer exist remotely
        if pkg_sizes:
            cache["_package_sizes"] = {
                k: v for k, v in pkg_sizes.items() if k in remote_files
            }
        _save_cache(destination_key, folder_name, cache)

    return stats


def _resolve_drive_folders(apple_id: str, folders: list[str]) -> list[str]:
    """Resolve the ``__ALL__`` marker to every top-level Drive folder.

    Folders shared *with* this user by another Apple-ID
    (``shared_not_owned``) are excluded because Apple's download API
    cannot access files in another user's zone.
    """
    if "__ALL__" not in folders:
        return folders
    all_folders = icloud_service.get_drive_folders(apple_id)
    return [
        f["name"]
        for f in all_folders
        if f["type"] == "folder" and not f.get("shared_not_owned")
    ]


def _is_folder_fully_excluded(folder_name: str, excludes: list[str] | None) -> bool:
    """Check if a top-level folder is entirely excluded (e.g. ``Medien/*``)."""
    if not excludes:
        return False
    for pattern in excludes:
        # "Medien/*" excludes everything inside Medien
        if pattern == f"{folder_name}/*":
            return True
        # Exact folder name as a path-based pattern (e.g. "Medien/")
        if not _is_glob(pattern) and "/" in pattern and pattern.rstrip("/") == folder_name:
            return True
    return False


ROOT_FILES_CACHE_KEY = "_root-files"


def _is_foreign_share(apple_id: str, node) -> bool:
    """True when *node* is shared *with* this user by another Apple ID."""
    share_id = node.data.get("shareID") if hasattr(node, "data") else None
    if not isinstance(share_id, dict):
        return False
    owner = share_id.get("zoneID", {}).get("ownerRecordName", "")
    if not owner:
        return False
    user_record = icloud_service.get_user_record(apple_id)
    return not user_record or owner != user_record


def sync_drive_root_files(
    apple_id: str,
    selection: list[str],
    destination_path: Path,
    destination_key: str,
    excludes: list[str] | None = None,
    dry_run: bool = False,
    config_id: str | None = None,
    sync_policy: str = SyncPolicy.DELETE,
    archive_base: Path | None = None,
) -> tuple[dict, set[str]]:
    """Synchronise files stored directly in the iCloud Drive root.

    Files are selected when *selection* contains ``__ALL__`` or names them
    explicitly. They are written to *destination_path* itself (next to the
    synced folders). Returns ``(stats, root_file_names)`` where
    *root_file_names* holds every file name found in the remote root, so the
    caller can avoid treating those entries as folders.
    """
    stats = {"downloaded": 0, "deleted": 0, "archived": 0, "skipped": 0, "errors": 0}

    api = icloud_service.get_session(apple_id)
    if api is None:
        log.error(t("backup.no_session"), apple_id)
        return {**stats, "errors": 1}, set()

    root = api.drive
    # Let listing failures escape (like sync_drive_folder) so no local file
    # is reconciled as deleted on the basis of an incomplete listing.
    root_files = {}
    for name in root.dir():
        node = root[name]
        if getattr(node, "type", None) != "folder":
            root_files[name] = node

    backup_all = "__ALL__" in selection
    wanted = [
        name for name in sorted(root_files)
        if (backup_all or name in selection)
        and not is_excluded(name, excludes or [])
        and not _is_foreign_share(apple_id, root_files[name])
    ]

    destination_path.mkdir(parents=True, exist_ok=True)
    if wanted:
        log.info(t("backup.drive_sync_root_files"), len(wanted), destination_path)

    cache = _load_cache(destination_key, ROOT_FILES_CACHE_KEY)
    pkg_sizes: dict[str, int] = cache.get("_package_sizes", {})

    for name in wanted:
        _check_cancel(config_id)
        local_path = destination_path / name
        # Older versions treated root files as folders and left an empty
        # directory with the file's name behind; it would block the download.
        if not dry_run and local_path.is_dir() and not any(local_path.iterdir()):
            local_path.rmdir()
            log.info(t("backup.root_file_stale_dir_removed"), name)
        if not _sync_drive_file(
            root_files[name], name, local_path, stats, pkg_sizes, dry_run,
        ):
            continue
        if config_id is not None:
            _set_progress(config_id, {
                "phase": "drive",
                "folder": "/",
                "current_file": name,
                **stats,
            })

    # Root-level local files whose remote counterpart no longer exists.
    if not dry_run and sync_policy != SyncPolicy.KEEP:
        archive_root = archive_base or (settings.archive_path / destination_key)
        archive_dest = archive_root / "drive"
        for local_file in destination_path.iterdir():
            if (
                local_file.is_file()
                and not local_file.name.endswith(".tmp")
                and local_file.name not in root_files
            ):
                _apply_sync_policy(
                    local_file, local_file.name, sync_policy, archive_dest, stats,
                )

    if stats["errors"] == 0 and not dry_run:
        cache["_package_sizes"] = {
            k: v for k, v in pkg_sizes.items() if k in root_files
        }
        _save_cache(destination_key, ROOT_FILES_CACHE_KEY, cache)

    return stats, set(root_files)


def run_drive_backup(
    apple_id: str,
    folders: list[str],
    destination: str,
    excludes: list[str] | None = None,
    dry_run: bool = False,
    config_id: str | None = None,
    sync_policy: str = SyncPolicy.DELETE,
    archive_base: Path | None = None,
) -> dict:
    """Run a full iCloud Drive backup for the given folders.

    Files stored directly in the Drive root are synced as well when
    ``__ALL__`` is selected or when they are selected by name.
    """
    selection = list(folders)
    folders = _resolve_drive_folders(apple_id, selection)

    dest_path = settings.backup_path / destination / "drive"
    dest_path.mkdir(parents=True, exist_ok=True)

    total = {"downloaded": 0, "deleted": 0, "archived": 0, "skipped": 0, "errors": 0}

    root_stats, root_file_names = sync_drive_root_files(
        apple_id, selection, dest_path, destination, excludes, dry_run, config_id,
        sync_policy=sync_policy,
        archive_base=archive_base,
    )
    for k in total:
        total[k] += root_stats.get(k, 0)

    for folder in folders:
        _check_cancel(config_id)

        # Root-level files are handled by sync_drive_root_files above.
        if folder in root_file_names:
            continue

        # Skip folders that are entirely excluded
        if _is_folder_fully_excluded(folder, excludes):
            log.info(t("backup.folder_fully_excluded"), folder)
            continue

        log.info(t("backup.drive_sync_folder"), folder, dest_path)
        if config_id is not None:
            _set_progress(config_id, {
                "phase": "drive",
                "folder": folder,
                "current_file": "",
                **total,
            })
        stats = sync_drive_folder(
            apple_id, folder, dest_path, destination, excludes, dry_run, config_id,
            sync_policy=sync_policy,
            archive_base=archive_base,
        )
        for k in total:
            total[k] += stats.get(k, 0)

    return total


# ---------------------------------------------------------------------------
# iCloud Photos backup
# ---------------------------------------------------------------------------

def _photo_date(photo) -> datetime | None:
    """Extract the best available date from a photo asset."""
    for attr in ("asset_date", "created", "added_date"):
        dt = getattr(photo, attr, None)
        if dt is not None:
            return dt
    return None


def _unique_path(path: Path) -> Path:
    """Return *path* if it does not exist, else append a counter to avoid collisions."""
    if not path.exists():
        return path
    stem = path.stem
    suffix = path.suffix
    parent = path.parent
    counter = 1
    while True:
        candidate = parent / f"{stem}_{counter}{suffix}"
        if not candidate.exists():
            return candidate
        counter += 1


def _download_photo(photo, local_path: Path, stats: dict) -> None:
    """Download a single photo asset to *local_path* with true streaming.

    Bypasses photo.download() which reads the entire file into RAM.
    Instead, we get the download URL and stream directly to disk in chunks.
    """
    fname = getattr(photo, "filename", "?")

    # Get download URL from photo versions (avoids photo.download() which
    # calls response.raw.read() and loads everything into memory).
    try:
        versions = photo.versions
        version_info = versions.get("original")
        if not version_info or not version_info.get("url"):
            log.warning(t("backup.no_download_url"), fname)
            stats["errors"] += 1
            return
        url = version_info["url"]
    except Exception as exc:
        log.error(t("backup.version_fetch_error"), fname, exc)
        stats["errors"] += 1
        return

    # Stream download via the iCloud session (handles auth cookies)
    response = None
    try:
        response = photo._service.session.get(url, stream=True)
        response.raise_for_status()
    except Exception as exc:
        log.error(t("backup.download_error_for"), fname, exc)
        stats["errors"] += 1
        if response is not None:
            response.close()
        return

    tmp_path = local_path.with_suffix(local_path.suffix + ".tmp")
    try:
        with open(tmp_path, "wb") as fh:
            for chunk in response.iter_content(chunk_size=256 * 1024):
                if chunk:
                    fh.write(chunk)
        tmp_path.rename(local_path)
    except Exception as exc:
        log.error(t("backup.write_error_for"), local_path.name, exc)
        if tmp_path.exists():
            tmp_path.unlink()
        stats["errors"] += 1
        return
    finally:
        response.close()

    # Preserve photo timestamp
    dt = _photo_date(photo)
    if dt:
        try:
            mtime = dt.timestamp()
            os.utime(local_path, (mtime, mtime))
        except Exception:
            pass

    log.info(t("backup.photo_downloaded"), local_path.name)
    stats["downloaded"] += 1


def _process_photo(photo, dest_path: Path, excludes: list[str] | None,
                   stats: dict, dry_run: bool,
                   photo_cache: dict | None = None) -> tuple[str | None, bool]:
    """Process a single photo: check exclusions, skip/download.

    When *photo_cache* is provided, fingerprints (resOriginalFingerprint or
    recordChangeTag) are used for change detection in addition to file size.
    Returns ``(filename, was_skipped)`` – *was_skipped* is True when the
    photo already existed locally and was not re-downloaded.
    """
    filename = getattr(photo, "filename", None)
    if not filename:
        return None, False

    if excludes and is_excluded(filename, excludes):
        return filename, False

    # Organise into date-based subfolders: YYYY/MM/DD
    dt = _photo_date(photo)
    if dt:
        sub = dest_path / f"{dt:%Y}" / f"{dt:%m}" / f"{dt:%d}"
    else:
        sub = dest_path / "unknown_date"
    sub.mkdir(parents=True, exist_ok=True)

    local_path = sub / filename

    # --- Change detection ---
    if local_path.exists():
        photo_id = getattr(photo, "id", None)
        remote_fp = _photo_fingerprint(photo)

        # 1) Fingerprint/ChangeTag cache check (most reliable)
        if photo_cache is not None and photo_id and remote_fp:
            cached_fp = photo_cache.get(str(photo_id))
            if cached_fp and cached_fp == remote_fp:
                log.debug(t("backup.photo_cache_hit"), filename)
                stats["skipped"] += 1
                return filename, True

        # 2) Fallback: size comparison
        remote_size = getattr(photo, "size", None)
        if remote_size is not None:
            if local_path.stat().st_size == remote_size:
                # Size matches – update cache entry and skip
                if photo_cache is not None and photo_id and remote_fp:
                    photo_cache[str(photo_id)] = remote_fp
                stats["skipped"] += 1
                return filename, True
            # Size mismatch → re-download (handled below)
        else:
            # No remote size and no fingerprint match → trust file existence
            if not remote_fp:
                log.debug(t("backup.photo_no_size_fingerprint"), filename)
                stats["skipped"] += 1
                return filename, True

    if dry_run:
        log.info(t("backup.dry_run_would_download"), filename)
        stats["downloaded"] += 1
        return filename, False

    # Handle filename collisions (different photo, same name)
    if local_path.exists():
        local_path = _unique_path(local_path)

    _download_photo(photo, local_path, stats)

    # Update cache after successful download
    if photo_cache is not None:
        photo_id = getattr(photo, "id", None)
        remote_fp = _photo_fingerprint(photo)
        if photo_id and remote_fp:
            photo_cache[str(photo_id)] = remote_fp

    return filename, False


def _reconcile_photos(
    local_dir: Path,
    remote_files: set[str],
    sync_policy: str,
    archive_dest: Path,
    stats: dict,
    dry_run: bool,
) -> None:
    """Remove / archive local photos that no longer exist in iCloud."""
    if dry_run or sync_policy == SyncPolicy.KEEP:
        return
    if not local_dir.exists():
        return

    try:
        for local_file in local_dir.rglob("*"):
            if not local_file.is_file() or local_file.name.endswith(".tmp"):
                continue
            rel = str(local_file.relative_to(local_dir))
            if rel not in remote_files:
                _apply_sync_policy(local_file, rel, sync_policy, archive_dest, stats)

        # Clean up empty directories. Entries can vanish while we walk the
        # tree (e.g. an external process touching the backup volume), so a
        # missing path is skipped instead of aborting the whole backup.
        for dirpath in sorted(local_dir.rglob("*"), reverse=True):
            try:
                if dirpath.is_dir() and not any(dirpath.iterdir()):
                    dirpath.rmdir()
            except OSError:
                continue
    except OSError as exc:
        log.error(t("backup.photo_reconcile_error"), local_dir, exc)
        stats["errors"] += 1


def _backup_photo_library(
    api,
    library_photos,
    dest_dir: Path,
    label: str,
    excludes: list[str] | None,
    stats: dict,
    dry_run: bool,
    config_id: str | None,
    sync_policy: str,
    archive_base: Path,
    destination: str = "",
) -> tuple[int, set[str]]:
    """Download all photos from a library/album iterator to *dest_dir*.

    Uses a fingerprint cache (recordChangeTag / resOriginalFingerprint) to
    avoid re-downloading photos that have not changed since the last run.

    Returns ``(processed_count, remote_files_set)``.
    """
    current_file = ""
    processed = 0
    remote_files: set[str] = set()
    had_errors = False

    # Load photo fingerprint cache
    photo_cache = _load_photo_cache(destination, label) if destination else {}
    cache_size_before = len(photo_cache)

    try:
        for photo in library_photos:
            _check_cancel(config_id)
            fname, was_skipped = _process_photo(
                photo, dest_dir, excludes, stats, dry_run,
                photo_cache=photo_cache,
            )
            processed += 1
            current_file = fname or current_file
            if fname:
                dt = _photo_date(photo)
                if dt:
                    rel = f"{dt:%Y}/{dt:%m}/{dt:%d}/{fname}"
                else:
                    rel = f"unknown_date/{fname}"
                remote_files.add(rel)
            if processed % 50 == 0:
                gc.collect()
            if config_id is not None:
                _set_progress(config_id, {
                    "phase": "photos",
                    "folder": label,
                    "current_file": current_file,
                    "processed": processed,
                    **stats,
                })
    except BackupCancelled:
        raise
    except Exception as exc:
        log.error(t("backup.iterate_error"), label, exc)
        stats["errors"] += 1
        had_errors = True

    log.info(
        t("backup.library_done"),
        label, processed, stats["downloaded"], stats["skipped"], stats["errors"],
    )

    # Save photo cache (only when no errors occurred)
    if destination and not had_errors and photo_cache:
        _save_photo_cache(destination, label, photo_cache)
        new_entries = len(photo_cache) - cache_size_before
        if new_entries > 0:
            log.info(t("backup.photo_cache_updated"),
                     label, len(photo_cache), new_entries)

    # Never reconcile after a broken iteration: remote_files would be
    # incomplete and photos that still exist in iCloud would be
    # deleted/archived locally.
    if processed > 0 and not had_errors and sync_policy != SyncPolicy.KEEP:
        _reconcile_photos(dest_dir, remote_files, sync_policy, archive_base, stats, dry_run)
    elif had_errors and sync_policy != SyncPolicy.KEEP:
        log.warning(
            t("backup.reconcile_skipped"), label,
        )

    return processed, remote_files


def _iter_cause_chain(exc: BaseException):
    seen: set[int] = set()
    cur: BaseException | None = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        yield cur
        cur = cur.__cause__


def _describe_icloud_error(exc: BaseException, max_body: int = 1000) -> str:
    """Describe *exc* including its ``__cause__`` chain.

    For pyicloud API response errors the reason, code and (if available) HTTP
    status, URL path (without query string, which carries dsid/client ids)
    and the truncated response body are reported.
    """
    parts = []
    for cur in _iter_cause_chain(exc):
        if isinstance(cur, PyiCloudAPIResponseException):
            text = f"{type(cur).__name__}: reason={cur.reason!r}, code={cur.code!r}"
            resp = getattr(cur, "response", None)
            if resp is not None:
                try:
                    path = urlsplit(str(getattr(resp, "url", "") or "")).path
                except ValueError:
                    path = ""
                body = str(getattr(resp, "text", "") or "")
                if len(body) > max_body:
                    body = body[:max_body] + "..."
                text += f", http_status={getattr(resp, 'status_code', None)}, path={path}, body={body!r}"
        else:
            text = f"{type(cur).__name__}: {cur}"
        parts.append(text)
    return " <- ".join(parts)


def _short_icloud_error(exc: BaseException, max_len: int = 120) -> str:
    """One-line short cause (e.g. ``HTTP 503 Service Unavailable``)."""
    short = ""
    for cur in _iter_cause_chain(exc):
        if isinstance(cur, PyiCloudAPIResponseException):
            resp = getattr(cur, "response", None)
            status = getattr(resp, "status_code", None) if resp is not None else None
            if status is None and isinstance(cur.code, int):
                status = cur.code
            reason = str(cur.reason or "").strip()
            if status is not None:
                reason_phrase = str(getattr(resp, "reason", "") or "").strip() if resp is not None else ""
                short = f"HTTP {status} {reason_phrase or reason}".strip()
            else:
                short = reason or type(cur).__name__
            break
    if not short:
        short = str(exc).strip() or type(exc).__name__
    short = " ".join(short.split())
    return short if len(short) <= max_len else short[: max_len - 3] + "..."


def _get_photos_service(api, apple_id: str, info: dict | None = None):
    """Return ``api.photos`` or None if the service is unavailable.

    Single attempt; the job orchestration retries unavailable libraries once
    at the end of the run, retaining results from completed libraries.
    """
    try:
        return api.photos
    except (PyiCloudServiceUnavailable, PyiCloudAPIResponseException) as exc:
        # Logged by the job orchestration (backup.step_aborted), not here.
        detail = _describe_icloud_error(exc)
        if info is not None:
            info["cause"] = _short_icloud_error(exc)
            info["detail"] = detail
        return None


def _open_shared_photo_library(photos, library_id: str | None, apple_id: str):
    """Resolve only the configured zone, without opening the primary library.

    SharedSync zones can live in the private scope (owner) or shared scope
    (participant). photos.libraries may initialize unrelated indexes first,
    or skip private shared zones when the primary index is still running.
    """
    from pyicloud.services.photos.client import PhotosCloudKitClient
    from pyicloud.services.photos.service import PhotoLibrary

    if library_id and library_id.startswith("SharedSync-"):
        for scope in ("private", "shared"):
            client = PhotosCloudKitClient(
                base_url=f"{photos.service_root}/database/1/com.apple.photos.cloud/production/{scope}",
                session=photos.session, base_params=photos.params,
            )
            response = client.zones_list()
            if (
                "zones" not in response.model_fields_set
                or "serverErrorCode" in (response.model_extra or {})
            ):
                raise PyiCloudServiceUnavailable(t("icloud.photo_libs_invalid_response", scope=scope))
            for zone in response.zones:
                if not zone.deleted and zone.zoneID.zoneName == library_id:
                    return PhotoLibrary(
                        photos, zone_id=zone.zoneID.model_dump(exclude_none=True),
                        client=client, scope="shared-library",
                    )
    raise PyiCloudServiceUnavailable(
        t("backup.photos_shared_not_found") % (library_id, apple_id)
    )


def _photo_library_label(key: str) -> str:
    return t("icloud.library_own" if key == "primary" else "icloud.library_shared")


def _combine_photo_results(libraries: dict[str, dict]) -> dict:
    totals = {
        key: sum(stats.get(key, 0) for stats in libraries.values())
        for key in ("downloaded", "skipped", "deleted", "archived", "errors", "processed")
    }
    totals["libraries"] = libraries
    unavailable = {key: stats for key, stats in libraries.items() if stats.get("unavailable")}
    if unavailable:
        def describe(field):
            if len(libraries) == 1:
                return next(iter(unavailable.values())).get(field, "")
            return "; ".join(
                f"{_photo_library_label(key)}: {stats.get(field, '')}"
                for key, stats in unavailable.items()
            )
        totals["cause"] = describe("cause")
        totals["detail"] = describe("detail")
        if len(unavailable) == len(libraries):
            totals["unavailable"] = True
    return totals


def run_photos_backup(
    apple_id: str,
    destination: str,
    include_family: bool = False,
    shared_library_id: str | None = None,
    excludes: list[str] | None = None,
    dry_run: bool = False,
    config_id: str | None = None,
    sync_policy: str = SyncPolicy.KEEP,
    archive_base: Path | None = None,
    library_results: dict[str, dict] | None = None,
) -> dict:
    """Back up each library independently, retaining completed results on retry."""
    requested = [("primary", "Mediathek")]
    if include_family:
        requested.append(("shared", "Geteilte Mediathek"))
    # This checkpoint belongs to this run only, never to a future backup.
    results = {
        key: dict(stats) for key, stats in (library_results or {}).items()
        if key in dict(requested) and not stats.get("unavailable")
    }
    info: dict = {}
    try:
        api = icloud_service.get_session(apple_id)
        photos = _get_photos_service(api, apple_id, info) if api is not None else None
        if api is None:
            info = {"cause": t("icloud.no_session"), "detail": t("icloud.no_session")}
    except (BackupCancelled, *_AUTH_EXCEPTIONS):
        raise
    except Exception as exc:
        photos = None
        info = {"cause": _short_icloud_error(exc), "detail": _describe_icloud_error(exc)}

    dest_path = settings.backup_path / destination / "photos"
    archive_root = archive_base or (settings.archive_path / destination)
    for key, directory in requested:
        if key in results:
            continue
        _check_cancel(config_id)
        stats = {"downloaded": 0, "skipped": 0, "deleted": 0, "archived": 0, "errors": 0}
        if photos is None:
            results[key] = {**stats, "errors": 1, "unavailable": True, **info}
            continue
        if key == "primary":
            log.info(t("backup.photos_backup_start"), apple_id)
        else:
            log.info(t("backup.photos_shared_backup_start"), shared_library_id, apple_id)
        try:
            album = photos.all if key == "primary" else _open_shared_photo_library(
                photos, shared_library_id, apple_id,
            ).all
            processed, _ = _backup_photo_library(
                api, album, dest_path / directory, directory,
                excludes, stats, dry_run, config_id, sync_policy,
                archive_root / "photos" / directory, destination=destination,
            )
            stats["processed"] = processed
            results[key] = stats
        except (BackupCancelled, *_AUTH_EXCEPTIONS):
            raise
        except Exception as exc:
            detail = _describe_icloud_error(exc)
            log.warning(t("backup.step_aborted"), _photo_library_label(key), apple_id, detail)
            results[key] = {
                **stats, "errors": stats["errors"] + 1, "unavailable": True,
                "cause": _short_icloud_error(exc), "detail": detail,
            }
    return _combine_photo_results(results)


def get_backup_storage_stats(destination: str) -> dict:
    """Scan local backup directories and return file counts and sizes.

    Returns::

        {
            "photos": {"count": 1234, "size_bytes": 567890},
            "drive":  {"count": 56,   "size_bytes": 123456},
        }
    """
    base = settings.backup_path / destination
    result = {}
    for subdir in ("photos", "drive", "contacts", "calendar", "reminders", "notes"):
        path = base / subdir
        if not path.exists():
            result[subdir] = {"count": 0, "size_bytes": 0}
            continue
        count = 0
        total_size = 0
        for f in path.rglob("*"):
            if f.is_file():
                count += 1
                try:
                    total_size += f.stat().st_size
                except OSError:
                    pass
        result[subdir] = {"count": count, "size_bytes": total_size}
    return result


# ---------------------------------------------------------------------------
# iCloud Contacts backup
# ---------------------------------------------------------------------------

def _escape_vcard(value: str) -> str:
    """Escape special characters for vCard 3.0 text values."""
    value = value.replace("\\", "\\\\")
    value = value.replace(";", "\\;")
    value = value.replace(",", "\\,")
    value = value.replace("\n", "\\n")
    return value


def _contact_to_vcard(contact: dict) -> str:
    """Convert a pyicloud contact dict to a vCard 3.0 string."""
    lines = ["BEGIN:VCARD", "VERSION:3.0"]

    first = contact.get("firstName", "")
    last = contact.get("lastName", "")
    middle = contact.get("middleName", "")
    prefix = contact.get("prefix", "")
    suffix = contact.get("suffix", "")
    nickname = contact.get("nickName", "")
    company = contact.get("companyName", "")
    department = contact.get("department", "")
    job_title = contact.get("jobTitle", "")
    notes = contact.get("notes", "")
    birthday = contact.get("birthday", "")

    # N and FN are required
    n_parts = [
        _escape_vcard(last),
        _escape_vcard(first),
        _escape_vcard(middle),
        _escape_vcard(prefix),
        _escape_vcard(suffix),
    ]
    lines.append(f"N:{';'.join(n_parts)}")

    fn = " ".join(p for p in [prefix, first, middle, last, suffix] if p).strip()
    if not fn:
        fn = company or "Unbekannt"
    lines.append(f"FN:{_escape_vcard(fn)}")

    if nickname:
        lines.append(f"NICKNAME:{_escape_vcard(nickname)}")

    if company or department:
        org_parts = [_escape_vcard(company)]
        if department:
            org_parts.append(_escape_vcard(department))
        lines.append(f"ORG:{';'.join(org_parts)}")

    if job_title:
        lines.append(f"TITLE:{_escape_vcard(job_title)}")

    # Phone numbers
    _PHONE_TYPE_MAP = {
        "MOBILE": "CELL", "IPHONE": "CELL",
        "HOME": "HOME", "WORK": "WORK", "MAIN": "VOICE",
        "HOME FAX": "HOME,FAX", "WORK FAX": "WORK,FAX",
        "PAGER": "PAGER", "OTHER": "VOICE",
    }
    for phone in contact.get("phones", []):
        number = phone.get("field", "")
        if not number:
            continue
        label = phone.get("label", "").upper()
        vtype = _PHONE_TYPE_MAP.get(label, "VOICE")
        lines.append(f"TEL;TYPE={vtype}:{number}")

    # Email addresses
    for email in contact.get("emailAddresses", []):
        addr = email.get("field", "")
        if not addr:
            continue
        label = email.get("label", "").upper()
        etype = "HOME" if "HOME" in label else ("WORK" if "WORK" in label else "INTERNET")
        lines.append(f"EMAIL;TYPE={etype}:{addr}")

    # Street addresses
    for addr in contact.get("streetAddresses", []):
        street = addr.get("field", {})
        if isinstance(street, dict):
            parts = [
                "",  # PO box
                "",  # extended address
                _escape_vcard(street.get("street", "")),
                _escape_vcard(street.get("city", "")),
                _escape_vcard(street.get("state", "")),
                _escape_vcard(street.get("postalCode", "")),
                _escape_vcard(street.get("country", "")),
            ]
            label = addr.get("label", "").upper()
            atype = "HOME" if "HOME" in label else ("WORK" if "WORK" in label else "HOME")
            lines.append(f"ADR;TYPE={atype}:{';'.join(parts)}")

    # URLs
    for url in contact.get("urls", []):
        link = url.get("field", "")
        if link:
            lines.append(f"URL:{link}")

    # Birthday
    if birthday:
        # pyicloud may return "YYYY-MM-DD" or a date array
        if isinstance(birthday, str) and re.match(r"\d{4}-\d{2}-\d{2}", birthday):
            lines.append(f"BDAY:{birthday}")

    # Notes
    if notes:
        lines.append(f"NOTE:{_escape_vcard(notes)}")

    # UID – use contactId for stable identity
    contact_id = contact.get("contactId", "")
    if contact_id:
        lines.append(f"UID:{contact_id}")

    lines.append("END:VCARD")
    return "\r\n".join(lines)


def _safe_filename(name: str) -> str:
    """Create a filesystem-safe filename from a contact name."""
    name = re.sub(r'[<>:"/\\|?*]', "_", name)
    name = name.strip(". ")
    return name or "unnamed"


def run_contacts_backup(
    apple_id: str,
    destination: str,
    config_id: str | None = None,
    sync_policy: str = SyncPolicy.ARCHIVE,
    archive_base: Path | None = None,
) -> dict:
    """Backup all iCloud contacts as VCF files.

    Creates:
      - {destination}/contacts/all_contacts.vcf (combined)
      - {destination}/contacts/{name}.vcf (individual)
      - {destination}/contacts/contacts.json (raw JSON)

    Deleted contacts are handled according to *sync_policy*:
      - ``"keep"``: local VCF files are kept even if the contact was deleted
      - ``"delete"``: local VCF files are removed
      - ``"archive"``: local VCF files are moved to /archive/

    Returns stats dict with downloaded, skipped, deleted, archived, errors counts.
    """
    stats = {"downloaded": 0, "skipped": 0, "deleted": 0, "archived": 0, "errors": 0}

    if config_id is not None:
        _set_progress(config_id, {
            "phase": "contacts",
            "folder": "",
            "current_file": t("backup.contacts_fetching"),
            "downloaded": 0, "skipped": 0, "errors": 0,
        })

    contacts = icloud_service.get_contacts(apple_id)
    if contacts is None:
        log.error(t("backup.contacts_fetch_failed"), apple_id)
        stats["errors"] += 1
        return stats

    dest_path = settings.backup_path / destination / "contacts"
    dest_path.mkdir(parents=True, exist_ok=True)

    # Load previous hash cache
    cache_file = settings.config_path / f".icloud-contacts-cache-{destination}.json"
    old_hashes: dict[str, str] = {}
    if cache_file.exists():
        try:
            old_hashes = json.loads(cache_file.read_text())
        except Exception:
            pass

    new_hashes: dict[str, str] = {}
    vcards_combined = []
    written_filenames: set[str] = set()

    log.info(
        t("backup.contacts_found"),
        apple_id, len(contacts),
    )

    for i, contact in enumerate(contacts):
        if _is_cancelled(config_id):
            raise BackupCancelled()

        contact_id = contact.get("contactId", f"unknown_{i}")
        first = contact.get("firstName", "")
        last = contact.get("lastName", "")
        display = f"{first} {last}".strip() or contact.get("companyName", "") or contact_id

        if config_id is not None:
            _set_progress(config_id, {
                "phase": "contacts",
                "folder": "",
                "current_file": display,
                "downloaded": stats["downloaded"],
                "skipped": stats["skipped"],
                "errors": stats["errors"],
            })

        try:
            # Compute hash of contact data for change detection
            contact_json = json.dumps(contact, sort_keys=True, ensure_ascii=False)
            contact_hash = hashlib.sha256(contact_json.encode()).hexdigest()[:16]
            new_hashes[contact_id] = contact_hash

            vcard = _contact_to_vcard(contact)
            vcards_combined.append(vcard)

            # Determine individual filename (handle collisions)
            base_name = _safe_filename(display)
            filename = base_name
            counter = 1
            while filename.lower() in written_filenames:
                filename = f"{base_name}_{counter}"
                counter += 1
            written_filenames.add(filename.lower())

            vcf_path = dest_path / f"{filename}.vcf"

            # Skip if unchanged
            if old_hashes.get(contact_id) == contact_hash and vcf_path.exists():
                stats["skipped"] += 1
                continue

            vcf_path.write_text(vcard, encoding="utf-8")
            stats["downloaded"] += 1

        except Exception as exc:
            log.error(t("backup.contact_error"), display, exc)
            stats["errors"] += 1

    # Write combined VCF
    try:
        combined_path = dest_path / "all_contacts.vcf"
        combined_path.write_text("\r\n".join(vcards_combined), encoding="utf-8")
    except Exception as exc:
        log.error(t("backup.write_all_contacts_error"), exc)
        stats["errors"] += 1

    # Write raw JSON backup
    try:
        json_path = dest_path / "contacts.json"
        json_path.write_text(
            json.dumps(contacts, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except Exception as exc:
        log.error(t("backup.write_contacts_json_error"), exc)
        stats["errors"] += 1

    # Handle individual VCF files for contacts that no longer exist
    if sync_policy != SyncPolicy.KEEP:
        current_files = {f"{fn}.vcf" for fn in written_filenames}
        current_files.add("all_contacts.vcf")
        current_files.add("contacts.json")
        archive_root = archive_base or (settings.archive_path / destination)
        archive_dest = archive_root / "contacts"
        for existing in dest_path.iterdir():
            if existing.is_file() and existing.name.lower() not in current_files:
                _apply_sync_policy(
                    existing, existing.name, sync_policy, archive_dest, stats,
                )

    # Save hash cache
    try:
        cache_file.write_text(json.dumps(new_hashes, ensure_ascii=False))
    except Exception:
        pass

    log.info(
        t("backup.contacts_done"),
        apple_id, stats["downloaded"], stats["skipped"],
        stats["archived"], stats["deleted"], stats["errors"],
    )
    return stats


# ---------------------------------------------------------------------------
# iCloud Calendar backup
# ---------------------------------------------------------------------------

def _apple_date_to_datetime(date_list: list, tz_name: str = "") -> datetime | None:
    """Convert Apple's 7-element date array to a Python datetime.

    Format: [YYYYMMDD_str, year, month, day, hour, minute, minutes_from_midnight]
    """
    try:
        if not date_list or len(date_list) < 6:
            return None
        year = int(date_list[1])
        month = int(date_list[2])
        day = int(date_list[3])
        hour = int(date_list[4])
        minute = int(date_list[5])
        return datetime(year, month, day, hour, minute)
    except (ValueError, TypeError, IndexError):
        return None


def _event_to_ical(event: dict, cal_name: str = "") -> "icalendar.Event | None":
    """Convert a pyicloud calendar event dict to an icalendar Event component."""
    from icalendar import Event as ICalEvent, vText

    try:
        ical_event = ICalEvent()

        title = event.get("title", "Ohne Titel")
        ical_event.add("summary", title)

        guid = event.get("guid", "")
        if guid:
            ical_event.add("uid", guid)

        tz_name = event.get("tz", "")

        # Parse dates
        start_date = event.get("startDate") or event.get("localStartDate")
        end_date = event.get("endDate") or event.get("localEndDate")

        start_dt = _apple_date_to_datetime(start_date, tz_name)
        end_dt = _apple_date_to_datetime(end_date, tz_name)

        if start_dt is None:
            return None

        all_day = event.get("allDay", False)

        if all_day:
            ical_event.add("dtstart", start_dt.date())
            if end_dt:
                ical_event.add("dtend", end_dt.date())
        else:
            if tz_name:
                try:
                    import zoneinfo
                    tz = zoneinfo.ZoneInfo(tz_name)
                    start_dt = start_dt.replace(tzinfo=tz)
                    if end_dt:
                        end_dt = end_dt.replace(tzinfo=tz)
                except (KeyError, Exception):
                    pass
            ical_event.add("dtstart", start_dt)
            if end_dt:
                ical_event.add("dtend", end_dt)

        # Duration
        duration = event.get("duration")
        if duration and not end_dt:
            from datetime import timedelta
            ical_event.add("duration", timedelta(minutes=int(duration)))

        # Location
        location = event.get("location", "")
        if location:
            ical_event.add("location", location)

        # Description
        description = event.get("description", "")
        if description:
            ical_event.add("description", description)

        # URL
        url = event.get("url", "")
        if url:
            ical_event.add("url", url)

        # Alarms / reminders
        for alarm_data in event.get("alarms", []):
            if isinstance(alarm_data, dict):
                from icalendar import Alarm
                from datetime import timedelta as td
                alarm = Alarm()
                alarm.add("action", "DISPLAY")
                alarm.add("description", title)
                measurement = alarm_data.get("measurement", {})
                if isinstance(measurement, dict):
                    total_minutes = (
                        measurement.get("weeks", 0) * 7 * 24 * 60
                        + measurement.get("days", 0) * 24 * 60
                        + measurement.get("hours", 0) * 60
                        + measurement.get("minutes", 0)
                    )
                    before = measurement.get("before", True)
                    if before:
                        alarm.add("trigger", td(minutes=-total_minutes))
                    else:
                        alarm.add("trigger", td(minutes=0))
                    ical_event.add_component(alarm)

        # Invitees
        for invitee in event.get("invitees", []):
            if isinstance(invitee, dict):
                email = invitee.get("email", "")
                if email:
                    ical_event.add("attendee", f"mailto:{email}")
            elif isinstance(invitee, str) and ":" in invitee:
                email = invitee.split(":")[-1]
                if "@" in email:
                    ical_event.add("attendee", f"mailto:{email}")

        # Etag as sequence
        etag = event.get("etag", "")
        if etag:
            ical_event.add("x-apple-etag", etag)

        return ical_event

    except Exception as exc:
        log.debug(t("backup.event_convert_error"), event.get("title", "?"), exc)
        return None


def run_calendar_backup(
    apple_id: str,
    destination: str,
    config_id: str | None = None,
) -> dict:
    """Backup all iCloud calendars as ICS files.

    Creates:
      - {destination}/calendar/{calendar_name}.ics (per calendar)
      - {destination}/calendar/calendars.json (raw JSON)

    Fetches events spanning 5 years back and 2 years forward.

    Returns stats dict with downloaded, skipped, errors counts.
    """
    from icalendar import Calendar as ICalCalendar
    from datetime import timedelta

    stats = {"downloaded": 0, "skipped": 0, "errors": 0}

    if config_id is not None:
        _set_progress(config_id, {
            "phase": "calendar",
            "folder": "",
            "current_file": t("backup.calendars_fetching"),
            "downloaded": 0, "skipped": 0, "errors": 0,
        })

    # Fetch calendars
    calendars = icloud_service.get_calendars(apple_id)
    if calendars is None:
        log.error(t("backup.calendars_fetch_failed"), apple_id)
        stats["errors"] += 1
        return stats

    # Fetch events with a wide date range for a complete backup
    now = datetime.now()
    from_dt = datetime(now.year - 5, 1, 1)
    to_dt = datetime(now.year + 2, 12, 31)

    # pyicloud fetches events month by month internally; we call it once
    # with the full range and let the API handle pagination
    all_events = icloud_service.get_calendar_events(apple_id, from_dt=from_dt, to_dt=to_dt)
    if all_events is None:
        log.error(t("backup.calendar_events_fetch_failed"), apple_id)
        stats["errors"] += 1
        return stats

    dest_path = settings.backup_path / destination / "calendar"
    dest_path.mkdir(parents=True, exist_ok=True)

    # Load previous hash cache for change detection
    cache_file = settings.config_path / f".icloud-calendar-cache-{destination}.json"
    old_hashes: dict[str, str] = {}
    if cache_file.exists():
        try:
            old_hashes = json.loads(cache_file.read_text())
        except Exception:
            pass

    # Group events by calendar (pGuid)
    cal_map: dict[str, dict] = {}
    for cal in calendars:
        guid = cal.get("guid", "")
        if guid:
            cal_map[guid] = cal

    events_by_cal: dict[str, list[dict]] = {}
    for ev in all_events:
        pguid = ev.get("pGuid", "")
        events_by_cal.setdefault(pguid, []).append(ev)

    new_hashes: dict[str, str] = {}
    written_files: set[str] = set()

    log.info(
        t("backup.calendars_found"),
        apple_id, len(calendars), len(all_events),
    )

    for cal_guid, cal_info in cal_map.items():
        if _is_cancelled(config_id):
            raise BackupCancelled()

        cal_title = cal_info.get("title", "Unbenannt")
        cal_events = events_by_cal.get(cal_guid, [])

        if config_id is not None:
            _set_progress(config_id, {
                "phase": "calendar",
                "folder": cal_title,
                "current_file": t("backup.calendar_event_count", count=len(cal_events)),
                "downloaded": stats["downloaded"],
                "skipped": stats["skipped"],
                "errors": stats["errors"],
            })

        try:
            # Build iCalendar
            ical = ICalCalendar()
            ical.add("prodid", "-//iCloud Backup Docker//DE")
            ical.add("version", "2.0")
            ical.add("x-wr-calname", cal_title)
            color = cal_info.get("color", "")
            if color:
                ical.add("x-apple-calendar-color", color)

            for ev in cal_events:
                ical_event = _event_to_ical(ev, cal_title)
                if ical_event:
                    ical.add_component(ical_event)

            ics_content = ical.to_ical().decode("utf-8")

            # Compute hash for change detection
            content_hash = hashlib.sha256(ics_content.encode()).hexdigest()[:16]
            new_hashes[cal_guid] = content_hash

            safe_name = _safe_filename(cal_title)
            ics_filename = f"{safe_name}.ics"
            ics_path = dest_path / ics_filename
            written_files.add(ics_filename)

            # Skip if unchanged
            if old_hashes.get(cal_guid) == content_hash and ics_path.exists():
                stats["skipped"] += 1
                continue

            ics_path.write_text(ics_content, encoding="utf-8")
            stats["downloaded"] += 1
            log.info(t("backup.calendar_written"), cal_title, len(cal_events))

        except Exception as exc:
            log.error(t("backup.calendar_error"), cal_title, exc)
            stats["errors"] += 1

    # Write raw JSON backup
    try:
        json_path = dest_path / "calendars.json"
        written_files.add("calendars.json")
        raw_data = {
            "calendars": calendars,
            "events": all_events,
        }
        json_path.write_text(
            json.dumps(raw_data, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )
    except Exception as exc:
        log.error(t("backup.write_calendars_json_error"), exc)
        stats["errors"] += 1

    # Remove stale .ics files for deleted calendars
    for existing in dest_path.iterdir():
        if existing.is_file() and existing.name not in written_files:
            try:
                existing.unlink()
                log.debug(t("backup.calendar_removed"), existing.name)
            except OSError:
                pass

    # Save hash cache
    try:
        cache_file.write_text(json.dumps(new_hashes, ensure_ascii=False))
    except Exception:
        pass

    log.info(
        t("backup.calendars_done"),
        apple_id, stats["downloaded"], stats["skipped"], stats["errors"],
    )
    return stats


# ---------------------------------------------------------------------------
# iCloud Reminders backup
# ---------------------------------------------------------------------------

def run_reminders_backup(
    apple_id: str,
    destination: str,
    config_id: str | None = None,
) -> dict:
    """Backup all iCloud reminders as JSON.

    Creates:
      - {destination}/reminders/reminders.json (combined lists + reminders)
      - {destination}/reminders/{list_title}.json (per list)

    Returns stats dict with downloaded, skipped, errors counts.
    """
    stats = {"downloaded": 0, "skipped": 0, "errors": 0}

    if config_id is not None:
        _set_progress(config_id, {
            "phase": "reminders",
            "folder": "",
            "current_file": t("backup.reminders_fetching"),
            "downloaded": 0, "skipped": 0, "errors": 0,
        })

    data = icloud_service.get_reminders(apple_id)
    if data is None:
        log.error(t("backup.reminders_fetch_failed"), apple_id)
        stats["errors"] += 1
        return stats

    lists = data.get("lists", [])
    reminders = data.get("reminders", [])

    dest_path = settings.backup_path / destination / "reminders"
    dest_path.mkdir(parents=True, exist_ok=True)

    cache_file = settings.config_path / f".icloud-reminders-cache-{destination}.json"
    old_hashes: dict[str, str] = {}
    if cache_file.exists():
        try:
            old_hashes = json.loads(cache_file.read_text())
        except Exception:
            pass

    new_hashes: dict[str, str] = {}
    written_files: set[str] = set()

    log.info(
        t("backup.reminders_found"),
        apple_id, len(lists), len(reminders),
    )

    # Group reminders by list_id
    by_list: dict[str, list[dict]] = {}
    for rem in reminders:
        by_list.setdefault(rem.get("list_id", ""), []).append(rem)

    # Per-list JSON files
    for lst in lists:
        if _is_cancelled(config_id):
            raise BackupCancelled()
        list_id = lst.get("id", "")
        title = lst.get("title") or "Unbenannt"
        list_reminders = by_list.get(list_id, [])
        payload = {"list": lst, "reminders": list_reminders}
        try:
            content = json.dumps(payload, ensure_ascii=False, indent=2, default=str)
        except Exception as exc:
            log.error(t("backup.reminder_list_error"), title, exc)
            stats["errors"] += 1
            continue

        filename = f"{_safe_filename(title)}.json"
        written_files.add(filename)
        file_path = dest_path / filename
        content_hash = hashlib.sha256(content.encode()).hexdigest()[:16]
        new_hashes[list_id] = content_hash
        if old_hashes.get(list_id) == content_hash and file_path.exists():
            stats["skipped"] += 1
            continue
        try:
            file_path.write_text(content, encoding="utf-8")
            stats["downloaded"] += 1
        except Exception as exc:
            log.error(t("backup.write_error"), filename, exc)
            stats["errors"] += 1

    # Combined dump
    try:
        combined_path = dest_path / "reminders.json"
        written_files.add("reminders.json")
        combined_path.write_text(
            json.dumps(data, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )
    except Exception as exc:
        log.error(t("backup.write_reminders_json_error"), exc)
        stats["errors"] += 1

    # Remove stale files for deleted lists
    for existing in dest_path.iterdir():
        if existing.is_file() and existing.name not in written_files:
            try:
                existing.unlink()
                log.debug(t("backup.reminder_list_removed"), existing.name)
            except OSError:
                pass

    try:
        cache_file.write_text(json.dumps(new_hashes, ensure_ascii=False))
    except Exception:
        pass

    log.info(
        t("backup.reminders_done"),
        apple_id, stats["downloaded"], stats["skipped"], stats["errors"],
    )
    return stats


# ---------------------------------------------------------------------------
# iCloud Notes backup
# ---------------------------------------------------------------------------

def _note_attachments(note: dict) -> list[dict]:
    """Return the attachment dicts of a note, tolerating shape variations."""
    atts = note.get("attachments")
    if isinstance(atts, list):
        return [a for a in atts if isinstance(a, dict)]
    return []


def run_notes_backup(
    apple_id: str,
    destination: str,
    config_id: str | None = None,
) -> dict:
    """Backup all iCloud notes, one folder per note, plus a JSON dump.

    Creates::

        {destination}/notes/{folder}/{title}/note.html
        {destination}/notes/{folder}/{title}/note.txt
        {destination}/notes/{folder}/{title}/attachments/{filename}
        {destination}/notes/notes.json   (full metadata + text)

    Locked notes are recorded in notes.json but skipped for file export
    since their content cannot be decrypted server-side.

    Returns stats dict with downloaded, skipped, errors counts.
    """
    stats = {"downloaded": 0, "skipped": 0, "errors": 0}

    if config_id is not None:
        _set_progress(config_id, {
            "phase": "notes",
            "folder": "",
            "current_file": t("backup.notes_fetching"),
            "downloaded": 0, "skipped": 0, "errors": 0,
        })

    data = icloud_service.get_notes(apple_id)
    if data is None:
        log.error(t("backup.notes_fetch_failed"), apple_id)
        stats["errors"] += 1
        return stats

    notes = data.get("notes", [])
    folders = data.get("folders", [])

    dest_path = settings.backup_path / destination / "notes"
    dest_path.mkdir(parents=True, exist_ok=True)

    cache_file = settings.config_path / f".icloud-notes-cache-{destination}.json"
    old_hashes: dict[str, str] = {}
    if cache_file.exists():
        try:
            old_hashes = json.loads(cache_file.read_text())
        except Exception:
            pass

    new_hashes: dict[str, str] = {}
    # Note directories (relative to dest_path) we expect to exist after this run.
    expected_dirs: set[str] = set()

    log.info(
        t("backup.notes_found"),
        apple_id, len(folders), len(notes),
    )

    for note in notes:
        if _is_cancelled(config_id):
            raise BackupCancelled()

        note_id = note.get("id", "")
        title = note.get("title") or "Ohne Titel"
        folder_name = _safe_filename(note.get("folder_name") or "Notizen")
        safe_title = _safe_filename(title)
        note_rel = f"{folder_name}/{safe_title}"
        note_dir = dest_path / folder_name / safe_title

        if config_id is not None:
            _set_progress(config_id, {
                "phase": "notes",
                "folder": folder_name,
                "current_file": title,
                "downloaded": stats["downloaded"],
                "skipped": stats["skipped"],
                "errors": stats["errors"],
            })

        if note.get("is_locked"):
            # Cannot decrypt – counts as skipped but still kept in JSON.
            stats["skipped"] += 1
            continue

        expected_dirs.add(note_rel)

        html = note.get("html") or ""
        text = note.get("text") or ""
        attachments = _note_attachments(note)

        # Hash content + attachment identity so new/changed attachments
        # also trigger a re-download.
        att_sig = "|".join(
            f"{a.get('id', '')}:{a.get('size', '')}" for a in attachments
        )
        content_hash = hashlib.sha256(
            (html + "\0" + text + "\0" + att_sig).encode()
        ).hexdigest()[:16]
        new_hashes[note_id] = content_hash

        html_path = note_dir / "note.html"
        if old_hashes.get(note_id) == content_hash and html_path.exists():
            stats["skipped"] += 1
            continue

        try:
            note_dir.mkdir(parents=True, exist_ok=True)
            if html:
                html_path.write_text(html, encoding="utf-8")
            if text:
                (note_dir / "note.txt").write_text(text, encoding="utf-8")

            # Download attachments into a per-note subfolder.
            if attachments:
                att_dir = note_dir / "attachments"
                att_dir.mkdir(parents=True, exist_ok=True)
                used_names: set[str] = set()
                att_failed = False
                for att in attachments:
                    url = att.get("download_url") or att.get("preview_url") or att.get("thumbnail_url")
                    if not url:
                        continue
                    raw_name = att.get("filename") or att.get("id") or "anhang"
                    fname = _safe_filename(raw_name)
                    # Avoid clobbering when two attachments share a name.
                    if fname in used_names:
                        stem, dot, ext = fname.partition(".")
                        fname = f"{stem}_{att.get('id', '')[:6]}{dot}{ext}"
                    used_names.add(fname)
                    if not icloud_service.download_note_asset(apple_id, url, att_dir / fname):
                        stats["errors"] += 1
                        att_failed = True
                if att_failed:
                    # Hash verwerfen, damit die Anhänge beim nächsten Lauf
                    # erneut versucht werden statt übersprungen zu werden.
                    new_hashes.pop(note_id, None)

            stats["downloaded"] += 1
        except Exception as exc:
            log.error(t("backup.write_note_error"), title, exc)
            stats["errors"] += 1

    # Combined JSON dump
    try:
        json_path = dest_path / "notes.json"
        json_path.write_text(
            json.dumps(data, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )
    except Exception as exc:
        log.error(t("backup.write_notes_json_error"), exc)
        stats["errors"] += 1

    # Remove note directories for notes that were renamed or deleted.
    for folder_dir in dest_path.iterdir():
        if not folder_dir.is_dir():
            continue
        for note_dir in folder_dir.iterdir():
            if not note_dir.is_dir():
                continue
            rel = f"{folder_dir.name}/{note_dir.name}"
            if rel not in expected_dirs:
                try:
                    shutil.rmtree(note_dir)
                    log.debug(t("backup.note_orphan_removed"), rel)
                except OSError:
                    pass
        # Drop now-empty folder dirs.
        try:
            if not any(folder_dir.iterdir()):
                folder_dir.rmdir()
        except OSError:
            pass

    try:
        cache_file.write_text(json.dumps(new_hashes, ensure_ascii=False))
    except Exception:
        pass

    log.info(
        t("backup.notes_done"),
        apple_id, stats["downloaded"], stats["skipped"], stats["errors"],
    )
    return stats


# ---------------------------------------------------------------------------
# Combined backup runner
# ---------------------------------------------------------------------------

_ACTIVE_BACKUPS_LOCK = threading.Lock()
_ACTIVE_BACKUPS: set[str] = set()


def run_backup(apple_id: str, **kwargs) -> dict:
    """Run a complete backup for one account, guarding against concurrent runs.

    Two backups writing the same directory tree race each other – the photo
    reconciliation removes empty date folders while the other run is still
    scanning them – so a second start for the same account is rejected.
    """
    with _ACTIVE_BACKUPS_LOCK:
        if apple_id in _ACTIVE_BACKUPS:
            log.warning(t("backup.already_running_log"), apple_id)
            return {
                "drive_stats": None, "photos_stats": None, "contacts_stats": None,
                "calendar_stats": None, "notes_stats": None, "reminders_stats": None,
                "success": False, "message": t("backup.already_running"),
                "skipped_already_running": True,
            }
        _ACTIVE_BACKUPS.add(apple_id)
    try:
        return _run_backup_impl(apple_id, **kwargs)
    finally:
        with _ACTIVE_BACKUPS_LOCK:
            _ACTIVE_BACKUPS.discard(apple_id)


_DEFERRED_RETRY_MIN_DELAY = 60  # seconds between first abort and first retry

# Auth problems are handled by the caller and must never be retried here.
_AUTH_EXCEPTIONS = (
    PyiCloudFailedLoginException,
    PyiCloud2FARequiredException,
    PyiCloud2SARequiredException,
)


@dataclass
class _BackupStep:
    key: str
    result_key: str
    func: object
    args: tuple
    kwargs: dict
    start_key: str


def _execute_step(
    step: _BackupStep, apple_id: str,
) -> tuple[dict | None, str | None, str | None]:
    """Run *step* once.

    Returns ``(stats, None, None)`` or ``(partial_stats, cause, detail)`` if aborted.

    ``BackupCancelled`` and auth exceptions propagate.
    """
    try:
        stats = step.func(*step.args, **step.kwargs)
    except (BackupCancelled, *_AUTH_EXCEPTIONS):
        raise
    except Exception as exc:
        detail = _describe_icloud_error(exc)
        log.warning(t("backup.step_aborted"), t("backup.service_" + step.key), apple_id, detail)
        return None, _short_icloud_error(exc), detail
    pending_libraries = step.key == "photos" and any(
        value.get("unavailable") for value in stats.get("libraries", {}).values()
    )
    if pending_libraries:
        # Preserve successful work and retry only the unavailable libraries.
        step.kwargs["library_results"] = {
            key: value for key, value in stats["libraries"].items()
            if not value.get("unavailable")
        }
    if stats.get("unavailable") or pending_libraries:
        cause = stats.get("cause") or t("backup.service_" + step.key)
        detail = stats.get("detail") or cause
        log.warning(t("backup.step_aborted"), t("backup.service_" + step.key), apple_id, detail)
        return stats, cause, detail
    return stats, None, None


def _run_backup_impl(
    apple_id: str,
    backup_drive: bool = False,
    backup_photos: bool = False,
    backup_contacts: bool = False,
    backup_calendar: bool = False,
    backup_notes: bool = False,
    backup_reminders: bool = False,
    drive_folders: list[str] | None = None,
    photos_include_family: bool = False,
    shared_library_id: str | None = None,
    destination: str = "",
    exclusions: list[str] | None = None,
    dry_run: bool = False,
    config_id: str | None = None,
    contacts_sync_policy: str = SyncPolicy.ARCHIVE,
    drive_sync_policy: str = SyncPolicy.DELETE,
    photos_sync_policy: str = SyncPolicy.KEEP,
) -> dict:
    """Run a complete backup for one account based on its configuration."""
    result = {
        "drive_stats": None, "photos_stats": None, "contacts_stats": None,
        "calendar_stats": None, "notes_stats": None, "reminders_stats": None,
        "success": True, "message": "",
    }

    if not destination:
        destination = apple_id.replace("@", "_at_").replace(".", "_")

    # Each backup run gets its own timestamped archive sub-directory so
    # archived files are grouped per run and can later be pruned by age.
    archive_base = settings.archive_path / current_archive_timestamp() / destination

    # Validate the session against Apple before starting – a cached session
    # may look fine locally while the token has long expired server-side.
    # check_connection() reconnects from the saved cookies and verifies the
    # session with a real API call.
    check = icloud_service.check_connection(apple_id)
    if not check["valid"]:
        if check.get("requires_2fa") or check.get("requires_password"):
            log.error(t("backup.session_invalid"), apple_id)
            result["message"] = t("backup.token_expired")
            result["auth_expired"] = True
        else:
            log.error(t("backup.connection_check_failed"), apple_id, check["message"])
            result["message"] = check["message"]
        result["success"] = False
        return result

    if config_id is not None:
        _register_cancel_event(config_id)
        _set_progress(config_id, {
            "phase": "starting",
            "folder": "",
            "current_file": "",
            "downloaded": 0, "skipped": 0, "errors": 0,
        })

    cancelled = False
    try:
        steps = []
        if backup_drive and drive_folders:
            steps.append(_BackupStep("drive", "drive_stats", run_drive_backup, (
                apple_id, drive_folders, destination, exclusions, dry_run, config_id,
            ), dict(sync_policy=drive_sync_policy, archive_base=archive_base),
                "backup.start_drive"))
        if backup_photos:
            steps.append(_BackupStep("photos", "photos_stats", run_photos_backup, (
                apple_id, destination, photos_include_family,
            ), dict(
                shared_library_id=shared_library_id,
                excludes=exclusions, dry_run=dry_run, config_id=config_id,
                sync_policy=photos_sync_policy,
                archive_base=archive_base,
            ), "backup.start_photos"))
        if backup_contacts:
            steps.append(_BackupStep("contacts", "contacts_stats", run_contacts_backup, (
                apple_id, destination,
            ), dict(
                config_id=config_id, sync_policy=contacts_sync_policy,
                archive_base=archive_base,
            ), "backup.start_contacts"))
        if backup_calendar:
            steps.append(_BackupStep("calendar", "calendar_stats", run_calendar_backup, (
                apple_id, destination,
            ), dict(config_id=config_id), "backup.start_calendar"))
        if backup_reminders:
            steps.append(_BackupStep("reminders", "reminders_stats", run_reminders_backup, (
                apple_id, destination,
            ), dict(config_id=config_id), "backup.start_reminders"))
        if backup_notes:
            steps.append(_BackupStep("notes", "notes_stats", run_notes_backup, (
                apple_id, destination,
            ), dict(config_id=config_id), "backup.start_notes"))

        # First pass: an aborted step must not stop the remaining steps.
        aborted: list[_BackupStep] = []
        first_abort: float | None = None
        for step in steps:
            log.info(t(step.start_key), apple_id)
            stats, cause, _detail = _execute_step(step, apple_id)
            if cause is None:
                result[step.result_key] = stats
                if stats["errors"] > 0:
                    result["success"] = False
                continue
            if first_abort is None:
                first_abort = time.monotonic()
            result[step.result_key] = stats
            aborted.append(step)

        # Second pass: retry each aborted step once, after a minimum pause.
        if aborted:
            remaining = _DEFERRED_RETRY_MIN_DELAY - (time.monotonic() - first_abort)
            while remaining > 0:
                _check_cancel(config_id)
                time.sleep(min(1.0, remaining))
                remaining = _DEFERRED_RETRY_MIN_DELAY - (time.monotonic() - first_abort)
            _check_cancel(config_id)
        for step in aborted:
            log.info(t("backup.step_retry"), t("backup.service_" + step.key), apple_id)
            stats, cause, detail = _execute_step(step, apple_id)
            if cause is None:
                log.info(t("backup.step_retry_ok"), t("backup.service_" + step.key), apple_id)
                result[step.result_key] = stats
                if stats["errors"] > 0:
                    result["success"] = False
            else:
                log.error(t("backup.step_retry_failed"), t("backup.service_" + step.key), apple_id, detail)
                result[step.result_key] = stats if stats is not None else {
                    "downloaded": 0, "skipped": 0, "errors": 1,
                    "unavailable": True, "cause": cause,
                }
                result["success"] = False
    except BackupCancelled:
        cancelled = True
        log.info(t("backup.cancelled_log"), apple_id)
        result["success"] = False
    finally:
        if config_id is not None:
            _clear_progress(config_id)
        # Drop the per-run archive directory if it ended up empty so we
        # don't litter the archive root with empty timestamp folders.
        try:
            if archive_base.is_dir() and not any(archive_base.iterdir()):
                archive_base.rmdir()
                parent = archive_base.parent
                if parent.is_dir() and parent != settings.archive_path and not any(parent.iterdir()):
                    parent.rmdir()
        except OSError:
            pass
        # Apply retention policy after every run (best-effort).
        try:
            from app import config_store
            retention = int(config_store.get_archive_settings().get("retention_days") or 0)
            if retention > 0:
                prune_old_archives(retention)
        except Exception:
            log.debug(t("backup.retention_failed"), exc_info=True)

    parts = []
    if cancelled:
        parts.append(t("backup.cancelled_summary"))
    if result["drive_stats"] and result["drive_stats"].get("unavailable"):
        parts.append(t(
            "backup.summary_step_unavailable",
            service=t("backup.service_drive"), cause=result["drive_stats"].get("cause", ""),
        ))
    elif result["drive_stats"]:
        d = result["drive_stats"]
        summary = t("backup.summary_drive", count=d['downloaded'])
        if d.get('deleted'):
            summary += t("backup.summary_deleted", count=d['deleted'])
        if d.get('archived'):
            summary += t("backup.summary_archived", count=d['archived'])
        summary += t("backup.summary_tail", skipped=d['skipped'], errors=d['errors'])
        parts.append(summary)
    if result["photos_stats"] and result["photos_stats"].get("unavailable"):
        parts.append(t(
            "backup.summary_step_unavailable",
            service=t("backup.service_photos"), cause=result["photos_stats"].get("cause", ""),
        ))
    elif result["photos_stats"]:
        p = result["photos_stats"]
        summary = t("backup.summary_photos", count=p['downloaded'])
        if p.get('deleted'):
            summary += t("backup.summary_deleted", count=p['deleted'])
        if p.get('archived'):
            summary += t("backup.summary_archived", count=p['archived'])
        summary += t("backup.summary_tail", skipped=p['skipped'], errors=p['errors'])
        parts.append(summary)
        for key, library in p.get("libraries", {}).items():
            if library.get("unavailable"):
                parts.append(t(
                    "backup.summary_step_unavailable",
                    service=_photo_library_label(key), cause=library.get("cause", ""),
                ))
    if result["contacts_stats"] and result["contacts_stats"].get("unavailable"):
        parts.append(t(
            "backup.summary_step_unavailable",
            service=t("backup.service_contacts"), cause=result["contacts_stats"].get("cause", ""),
        ))
    elif result["contacts_stats"]:
        c = result["contacts_stats"]
        summary = t("backup.summary_contacts", count=c['downloaded'])
        if c.get('deleted'):
            summary += t("backup.summary_deleted", count=c['deleted'])
        if c.get('archived'):
            summary += t("backup.summary_archived", count=c['archived'])
        summary += t("backup.summary_tail", skipped=c['skipped'], errors=c['errors'])
        parts.append(summary)
    if result["calendar_stats"] and result["calendar_stats"].get("unavailable"):
        parts.append(t(
            "backup.summary_step_unavailable",
            service=t("backup.service_calendar"), cause=result["calendar_stats"].get("cause", ""),
        ))
    elif result["calendar_stats"]:
        k = result["calendar_stats"]
        summary = t("backup.summary_calendar", written=k['downloaded'], skipped=k['skipped'], errors=k['errors'])
        parts.append(summary)
    if result["reminders_stats"] and result["reminders_stats"].get("unavailable"):
        parts.append(t(
            "backup.summary_step_unavailable",
            service=t("backup.service_reminders"), cause=result["reminders_stats"].get("cause", ""),
        ))
    elif result["reminders_stats"]:
        r = result["reminders_stats"]
        summary = t("backup.summary_reminders", written=r['downloaded'], skipped=r['skipped'], errors=r['errors'])
        parts.append(summary)
    if result["notes_stats"] and result["notes_stats"].get("unavailable"):
        parts.append(t(
            "backup.summary_step_unavailable",
            service=t("backup.service_notes"), cause=result["notes_stats"].get("cause", ""),
        ))
    elif result["notes_stats"]:
        n = result["notes_stats"]
        summary = t("backup.summary_notes", written=n['downloaded'], skipped=n['skipped'], errors=n['errors'])
        parts.append(summary)

    result["message"] = " | ".join(parts) if parts else t("backup.nothing_to_backup")
    return result
