"""Shared-library keys must resolve without treating unavailable data as empty."""
from types import SimpleNamespace

import pytest
from pyicloud.exceptions import PyiCloudServiceNotActivatedException

from app.services import backup_service as bs


@pytest.mark.parametrize('key', ['shared:SharedSync-family', 'SharedSync-family'])
def test_shared_library_current_and_legacy_keys(monkeypatch, key):
    own, shared = object(), object()
    photos = SimpleNamespace(all=own, libraries={key: SimpleNamespace(all=shared)})
    monkeypatch.setattr(bs.icloud_service, 'get_session', lambda _: SimpleNamespace(photos=photos))
    calls = []

    def backup(api, album, path, *args, **kwargs):
        calls.append((album, path.name))
        return 0, set()

    monkeypatch.setattr(bs, '_backup_photo_library', backup)
    result = bs.run_photos_backup('a@b.c', 'dest', include_family=True,
                                  shared_library_id='SharedSync-family')
    assert calls == [(own, 'Mediathek'), (shared, 'Geteilte Mediathek')]
    assert result['errors'] == 0


@pytest.mark.parametrize('failure', ['missing', 'invalid', 'indexing', 'no_id', 'invalid_id'])
def test_unavailable_shared_library_preserves_existing_backup(monkeypatch, failure):
    own = object()

    class IndexingLibrary:
        @property
        def all(self):
            raise PyiCloudServiceNotActivatedException('iCloud Photo Library not finished indexing')

    libraries = {} if failure == 'missing' else {
        'shared:SharedSync-family': IndexingLibrary() if failure == 'indexing' else object()
    }
    photos = SimpleNamespace(all=own, libraries=libraries)
    monkeypatch.setattr(bs.icloud_service, 'get_session', lambda _: SimpleNamespace(photos=photos))
    target = bs.settings.backup_path / 'dest/photos/Geteilte Mediathek/existing.jpg'
    target.parent.mkdir(parents=True)
    target.write_bytes(b'precious photo')
    calls = []

    def backup(api, album, path, *args, **kwargs):
        calls.append(album)
        assert album is own, 'Shared reconciliation must never receive a fabricated empty list'
        return 0, set()

    monkeypatch.setattr(bs, '_backup_photo_library', backup)
    library_id = {'no_id': None, 'invalid_id': 'not-a-library'}.get(failure, 'SharedSync-family')
    result = bs.run_photos_backup('a@b.c', 'dest', include_family=True,
                                  shared_library_id=library_id, sync_policy='delete')
    assert result['errors'] == 1
    assert calls == [own]
    assert target.read_bytes() == b'precious photo'
