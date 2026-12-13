"""Shared-library keys must resolve without treating unavailable data as empty."""
from types import SimpleNamespace

import pytest
from pyicloud.exceptions import PyiCloudServiceNotActivatedException

from app.services import backup_service as bs


@pytest.mark.parametrize('scope', ['private', 'shared'])
def test_selected_shared_zone_opens_without_primary_or_unrelated_indexes(monkeypatch, scope):
    """Use pyicloud's real typed zone/index parsing, including owner scope."""
    from requests import Session
    from pyicloud.services.photos.service import PhotosService

    session = Session()
    queries = []

    def post(url, *, json, **kwargs):
        if '/zones/list' in url:
            zones = [
                {'zoneID': {'zoneName': 'PrimarySync'}},
                {'zoneID': {'zoneName': 'SharedSync-other'}},
                {'zoneID': {'zoneName': 'SharedSync-deleted'}, 'deleted': True},
            ]
            if f'/{scope}/zones/list' in url:
                zones.append({'zoneID': {'zoneName': 'SharedSync-family', 'ownerRecordName': 'owner'}})
            payload = {'zones': zones}
        else:
            assert f'/{scope}/records/query' in url
            assert json['query']['recordType'] == 'CheckIndexingState'
            assert json['zoneID'] == {'zoneName': 'SharedSync-family', 'ownerRecordName': 'owner'}
            queries.append(json['zoneID']['zoneName'])
            payload = {'records': [{
                'recordName': 'index', 'recordType': 'CheckIndexingState',
                'fields': {'state': {'value': 'FINISHED', 'type': 'STRING'}},
            }]}
        return SimpleNamespace(status_code=200, json=lambda: payload)

    monkeypatch.setattr(session, 'post', post)
    photos = PhotosService(
        service_root='https://photos.example.test', session=session, params={'dsid': 'test'},
        upload_url=None, shared_streams_url=None,
    )
    monkeypatch.setattr(photos, '_get_root_library', lambda: pytest.fail('Primary index must not be opened'))
    library = bs._open_shared_photo_library(photos, 'SharedSync-family', 'a@b.c')
    assert library.indexing_state == 'FINISHED'
    assert queries == ['SharedSync-family']


@pytest.mark.parametrize('blocked', ['primary', 'shared'])
@pytest.mark.parametrize('recovers', [False, True])
def test_one_index_does_not_block_other_library_and_retry_preserves_results(monkeypatch, blocked, recovers):
    from collections import Counter

    monkeypatch.setattr(bs, '_DEFERRED_RETRY_MIN_DELAY', 0)
    monkeypatch.setattr(bs.icloud_service, 'check_connection', lambda _: {'valid': True})
    opens = Counter()
    calls = []

    class Library:
        def __init__(self, key):
            self.key = key

        @property
        def all(self):
            opens[self.key] += 1
            if self.key == blocked and (opens[self.key] == 1 or not recovers):
                raise PyiCloudServiceNotActivatedException('Index RUNNING')
            return self.key

    monkeypatch.setattr(bs.icloud_service, 'get_session', lambda _: SimpleNamespace(photos=Library('primary')))
    monkeypatch.setattr(bs, '_open_shared_photo_library', lambda *args: Library('shared'))

    def backup(api, album, path, label, excludes, stats, *args, **kwargs):
        calls.append(album)
        count = 3 if album == 'primary' else 5
        stats.update(downloaded=count, skipped=2, archived=1)
        return count + 2, set()

    def contacts(*args, **kwargs):
        calls.append('contacts')
        return {'downloaded': 1, 'skipped': 0, 'errors': 0}

    monkeypatch.setattr(bs, '_backup_photo_library', backup)
    monkeypatch.setattr(bs, 'run_contacts_backup', contacts)
    directory = 'Mediathek' if blocked == 'primary' else 'Geteilte Mediathek'
    existing = bs.settings.backup_path / f'dest/photos/{directory}/existing.jpg'
    existing.parent.mkdir(parents=True)
    existing.write_bytes(b'preserve')
    result = bs.run_backup(
        'a@b.c', backup_photos=True, photos_include_family=True,
        shared_library_id='SharedSync-family', backup_contacts=True,
        destination='dest', photos_sync_policy='delete',
    )
    other = 'shared' if blocked == 'primary' else 'primary'
    assert calls == [other, 'contacts'] + ([blocked] if recovers else [])
    assert opens == {blocked: 2, other: 1}
    stats = result['photos_stats']
    assert stats['downloaded'] == (8 if recovers else (5 if other == 'shared' else 3))
    assert stats['processed'] == (12 if recovers else (7 if other == 'shared' else 5))
    assert stats['archived'] == (2 if recovers else 1)
    assert stats['errors'] == (0 if recovers else 1)
    assert result['success'] is recovers
    assert 'unavailable' not in stats  # The entire Photos service is not unavailable.
    if not recovers:
        assert stats['libraries'][blocked]['unavailable']
        assert bs._photo_library_label(blocked) in result['message']
        assert 'Index RUNNING' in result['message']
    assert existing.read_bytes() == b'preserve'


def test_completed_library_survives_service_failure_on_retry(monkeypatch):
    from pyicloud.exceptions import PyiCloudServiceUnavailable

    monkeypatch.setattr(bs.icloud_service, 'get_session', lambda _: (_ for _ in ()).throw(
        PyiCloudServiceUnavailable('Photos unavailable'),
    ))
    completed = {'downloaded': 12, 'skipped': 8, 'processed': 20, 'errors': 0}
    result = bs.run_photos_backup(
        'a@b.c', 'dest', include_family=True, shared_library_id='SharedSync-family',
        library_results={'shared': completed},
    )
    assert result['downloaded'] == 12 and result['processed'] == 20
    assert result['libraries']['shared'] == completed
    assert result['libraries']['primary']['unavailable']
    assert 'unavailable' not in result


def test_shared_library_uses_configured_zone(monkeypatch):
    own, shared = object(), object()
    photos = SimpleNamespace(all=own)
    monkeypatch.setattr(bs.icloud_service, 'get_session', lambda _: SimpleNamespace(photos=photos))
    def resolve(service, library_id, account):
        assert service is photos and library_id == 'SharedSync-family'
        return SimpleNamespace(all=shared)
    monkeypatch.setattr(bs, '_open_shared_photo_library', resolve)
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

    photos = SimpleNamespace(all=own)
    def resolve(*args):
        if failure in ('missing', 'no_id', 'invalid_id'):
            raise PyiCloudServiceNotActivatedException('Shared library missing')
        return IndexingLibrary() if failure == 'indexing' else object()
    monkeypatch.setattr(bs, '_open_shared_photo_library', resolve)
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
