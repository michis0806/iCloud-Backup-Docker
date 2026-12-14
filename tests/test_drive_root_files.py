"""Files stored directly in the iCloud Drive root must be backed up too."""

import io
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.services import backup_service


class Folder:
    type = "folder"
    data = {}
    etag = None

    def __init__(self, children=None):
        self.children = children or {}

    def dir(self):
        return list(self.children)

    def __getitem__(self, name):
        return self.children[name]


class File:
    type = "file"
    date_modified = datetime(2026, 10, 8, 18, 51, 29, tzinfo=timezone.utc)

    def __init__(self, content=b"png-bytes", data=None):
        self.content = content
        self.size = len(content)
        self.data = data or {"drivewsid": "FILE::com.apple.CloudDocs::abc"}


ROOT_FILE = "Captura de pantalla 2026-10-08 a las 18.51.29.png"


@pytest.fixture
def drive(tmp_path, monkeypatch):
    root = Folder({
        ROOT_FILE: File(b"screenshot"),
        "notes.txt": File(b"hello"),
        "pruebas1": Folder({"doc.pdf": File(b"pdf")}),
    })
    api = SimpleNamespace(drive=root)
    monkeypatch.setattr(backup_service.icloud_service, "get_session", lambda _id: api)
    monkeypatch.setattr(backup_service.icloud_service, "get_user_record", lambda _id: "me")
    monkeypatch.setattr(
        backup_service.icloud_service, "get_drive_folders",
        lambda _id: [
            {"name": n, "type": root[n].type, "shared_not_owned": False}
            for n in root.dir()
        ],
    )
    monkeypatch.setattr(backup_service.settings, "backup_path", tmp_path / "backups")
    monkeypatch.setattr(backup_service.settings, "archive_path", tmp_path / "archive")
    monkeypatch.setattr(backup_service.settings, "config_path", tmp_path / "config")
    (tmp_path / "config").mkdir()
    monkeypatch.setattr(
        backup_service, "_open_drive_node",
        lambda node, rel_path, **kw: SimpleNamespace(raw=io.BytesIO(node.content)),
    )
    return root, tmp_path / "backups" / "dest" / "drive"


def test_backup_all_includes_root_files(drive, monkeypatch):
    _root, dest = drive
    sync_folder = Mock(return_value={"downloaded": 1, "skipped": 0, "errors": 0})
    monkeypatch.setattr(backup_service, "sync_drive_folder", sync_folder)

    stats = backup_service.run_drive_backup(
        "me@example.com", ["__ALL__"], "dest",
        sync_policy=backup_service.SyncPolicy.KEEP,
    )

    assert (dest / ROOT_FILE).read_bytes() == b"screenshot"
    assert (dest / "notes.txt").read_bytes() == b"hello"
    assert [c.args[1] for c in sync_folder.call_args_list] == ["pruebas1"]
    assert stats["downloaded"] == 3
    assert stats["errors"] == 0


def test_explicitly_selected_root_file_is_downloaded_not_walked(drive, monkeypatch):
    _root, dest = drive
    sync_folder = Mock(return_value={"downloaded": 0, "skipped": 0, "errors": 0})
    monkeypatch.setattr(backup_service, "sync_drive_folder", sync_folder)

    stats = backup_service.run_drive_backup(
        "me@example.com", [ROOT_FILE], "dest",
        sync_policy=backup_service.SyncPolicy.KEEP,
    )

    assert (dest / ROOT_FILE).read_bytes() == b"screenshot"
    assert not (dest / "notes.txt").exists()
    sync_folder.assert_not_called()
    assert stats == {"downloaded": 1, "deleted": 0, "archived": 0, "skipped": 0, "errors": 0}


def test_root_files_are_skipped_when_unchanged(drive):
    _root, dest = drive
    first, _ = backup_service.sync_drive_root_files(
        "me@example.com", ["__ALL__"], dest, "dest",
        sync_policy=backup_service.SyncPolicy.KEEP,
    )
    second, _ = backup_service.sync_drive_root_files(
        "me@example.com", ["__ALL__"], dest, "dest",
        sync_policy=backup_service.SyncPolicy.KEEP,
    )
    assert first["downloaded"] == 2
    assert second["downloaded"] == 0
    assert second["skipped"] == 2


def test_excluded_root_file_is_not_downloaded(drive):
    _root, dest = drive
    stats, _ = backup_service.sync_drive_root_files(
        "me@example.com", ["__ALL__"], dest, "dest", excludes=["*.png"],
        sync_policy=backup_service.SyncPolicy.KEEP,
    )
    assert not (dest / ROOT_FILE).exists()
    assert stats["downloaded"] == 1


@pytest.mark.parametrize("policy, kept", [
    (backup_service.SyncPolicy.KEEP, True),
    (backup_service.SyncPolicy.DELETE, False),
])
def test_root_file_removed_remotely_follows_sync_policy(drive, policy, kept):
    _root, dest = drive
    dest.mkdir(parents=True)
    gone = dest / "removed-in-icloud.txt"
    gone.write_bytes(b"old")
    (dest / "pruebas1").mkdir()
    (dest / "pruebas1" / "local.pdf").write_bytes(b"inside folder")

    backup_service.sync_drive_root_files(
        "me@example.com", ["__ALL__"], dest, "dest", sync_policy=policy,
    )

    assert gone.exists() is kept
    # Files inside folders are never touched by the root-file reconciliation.
    assert (dest / "pruebas1" / "local.pdf").read_bytes() == b"inside folder"


def test_root_file_shared_by_someone_else_is_skipped(drive):
    root, dest = drive
    root.children["foreign.key"] = File(
        b"x", data={"shareID": {"zoneID": {"ownerRecordName": "someone-else"}}},
    )
    backup_service.sync_drive_root_files(
        "me@example.com", ["__ALL__"], dest, "dest",
        sync_policy=backup_service.SyncPolicy.KEEP,
    )
    assert not (dest / "foreign.key").exists()


def test_empty_directory_left_by_old_version_is_replaced_by_file(drive):
    _root, dest = drive
    (dest / ROOT_FILE).mkdir(parents=True)

    stats, _ = backup_service.sync_drive_root_files(
        "me@example.com", [ROOT_FILE], dest, "dest",
        sync_policy=backup_service.SyncPolicy.KEEP,
    )

    assert (dest / ROOT_FILE).read_bytes() == b"screenshot"
    assert stats["errors"] == 0


def test_non_empty_directory_with_file_name_is_left_alone(drive):
    _root, dest = drive
    (dest / ROOT_FILE).mkdir(parents=True)
    (dest / ROOT_FILE / "user-data.txt").write_bytes(b"keep")

    stats, _ = backup_service.sync_drive_root_files(
        "me@example.com", [ROOT_FILE], dest, "dest",
        sync_policy=backup_service.SyncPolicy.KEEP,
    )

    assert (dest / ROOT_FILE / "user-data.txt").read_bytes() == b"keep"
    assert stats["errors"] == 1
