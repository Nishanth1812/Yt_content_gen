import ast
from pathlib import Path
from unittest.mock import Mock

import pytest

from backend import youtube_uploader as uploader
from backend.sideplot_youtube_schedule import verify_insert_response, UploadUncertainError


@pytest.mark.parametrize('status', [{}, {'privacyStatus': 'private'}, {'privacyStatus': 'private', 'publishAt': 'bad'}, {'privacyStatus': 'public', 'publishAt': '2026-12-03T12:00:00Z'}])
def test_sideplot_rejects_unverified_status(status):
    with pytest.raises(UploadUncertainError):
        verify_insert_response({'id': 'abc', 'status': status}, '2026-12-03T12:00:00Z')


def test_upload_scheduled_request_and_verification(monkeypatch, tmp_path):
    video = tmp_path / 'v.mp4'
    video.write_bytes(b'x')
    request = Mock()
    request.next_chunk.return_value = (None, {'id': 'abc', 'status': {'privacyStatus': 'private', 'publishAt': '2027-12-03T12:00:00Z'}})
    service = Mock()
    service.videos.return_value.insert.return_value = request
    monkeypatch.setattr(uploader, '_GOOGLE_AVAILABLE', True)
    monkeypatch.setattr(uploader, 'build', lambda *a, **k: service)
    monkeypatch.setattr(uploader, 'MediaFileUpload', lambda *a, **k: None)
    monkeypatch.setattr(uploader, '__file__', str(tmp_path / 'uploader.py'))
    short = {'id': 'x', 'titles': ['title'], 'tags': ['fruit'], 'video_path': str(video), 'scheduled_upload_time': '2027-12-03T14:00:00+02:00'}
    assert uploader.upload_to_youtube(short, creds=object())
    body = service.videos.return_value.insert.call_args.kwargs['body']
    assert body['status']['privacyStatus'] == 'private'
    assert body['status']['publishAt'] == '2027-12-03T12:00:00Z'
    assert body['snippet']['tags'] == ['fruit']
    request.next_chunk.return_value = (None, {'id': 'abc', 'status': {}})
    with pytest.raises(uploader.UploadOutcomeUncertain) as exc:
        uploader.upload_to_youtube(short, creds=object())
    assert exc.value.video_id == 'abc'


def test_template_is_valid_and_schedules_from_metadata():
    tree = ast.parse(Path(uploader.__file__).read_text())
    template = next(n.value.value for n in tree.body if isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant) and isinstance(n.value.value, str) and 'REAL YOUTUBE UPLOAD' in n.value.value)
    code = template.split('REAL YOUTUBE UPLOAD IMPLEMENTATION TEMPLATE:', 1)[1]
    compile(code, '<template>', 'exec')
    assert 'publishAt' in code and "'horror'" not in code and "'public'" not in code
    assert 'UploadOutcomeUncertain' in code


@pytest.mark.parametrize('status', [None, {}, {'privacyStatus': 'public', 'publishAt': '2026-12-03T12:00:00Z'}, {'privacyStatus': 'private', 'publishAt': 'bad'}, {'privacyStatus': 'private', 'publishAt': '2026-12-03T13:00:00Z'}])
def test_uploader_rejects_unverified_response(status):
    with pytest.raises(uploader.UploadOutcomeUncertain) as exc:
        uploader._verify_scheduled_response({'id': 'abc', 'status': status}, '2026-12-03T12:00:00Z')
    assert exc.value.video_id == 'abc'


def test_naive_schedule_rejected():
    with pytest.raises(ValueError):
        uploader.upload_to_youtube({'scheduled_upload_time': '2026-12-03T12:00:00'}, creds=object())


@pytest.fixture
def upload_paths(monkeypatch, tmp_path):
    video = tmp_path / 'v.mp4'
    video.write_bytes(b'x')
    service = Mock()
    req = service.videos.return_value.insert.return_value
    monkeypatch.setattr(uploader, '_GOOGLE_AVAILABLE', True)
    monkeypatch.setattr(uploader, 'build', lambda *a, **k: service)
    monkeypatch.setattr(uploader, 'MediaFileUpload', lambda *a, **k: None)
    monkeypatch.setattr(uploader, '__file__', str(tmp_path / 'uploader.py'))
    tree = ast.parse((Path(__file__).parents[1] / 'src/backend/youtube_uploader.py').read_text())
    template = next(n.value.value for n in tree.body if isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant) and isinstance(n.value.value, str) and 'REAL YOUTUBE UPLOAD' in n.value.value)
    ns = {}
    exec(template.split('REAL YOUTUBE UPLOAD IMPLEMENTATION TEMPLATE:', 1)[1], ns)
    ns['Credentials'] = Mock()
    ns['build'] = lambda *a, **k: service
    ns['MediaFileUpload'] = lambda *a, **k: None
    short = {'id': 'x', 'titles': ['title'], 'tags': ['fruit'], 'description': 'description', 'category_id': '22', 'video_path': str(video), 'scheduled_upload_time': '2099-12-03T14:00:00+02:00'}
    return service, req, short, lambda s: uploader.upload_to_youtube(s, creds=object()), ns['upload_to_youtube_real']


@pytest.mark.parametrize('path_index', [3, 4])
@pytest.mark.parametrize('remote', ['2099-12-03T12:00:00Z', '2099-12-03T12:00:00.000Z', '2099-12-03T14:00:00+02:00'])
def test_both_paths_verify_equivalent_remote_instants(upload_paths, path_index, remote):
    service, req, short, *paths = upload_paths
    response = {'id': 'abc', 'status': {'privacyStatus': 'private', 'publishAt': remote}}
    req.next_chunk.return_value = (None, response)
    req.execute.return_value = response
    assert upload_paths[path_index](short)
    body = service.videos.return_value.insert.call_args.kwargs['body']
    assert body['status']['publishAt'] == '2099-12-03T12:00:00Z'
    assert body['snippet']['tags'] == ['fruit']
    assert body['snippet']['description'] == 'description'
    assert body['snippet']['categoryId'] == '22'


@pytest.mark.parametrize('path_index', [3, 4])
@pytest.mark.parametrize('status', [None, {'privacyStatus': 'unlisted', 'publishAt': '2099-12-03T12:00:00Z'}, {'privacyStatus': 'private', 'publishAt': '2099-12-03T12:00:00.999Z'}])
def test_both_paths_reject_bad_response(upload_paths, path_index, status):
    _, req, short, *_ = upload_paths
    response = {'id': 'abc'}
    if status is not None:
        response['status'] = status
    req.next_chunk.return_value = (None, response)
    req.execute.return_value = response
    with pytest.raises(uploader.UploadOutcomeUncertain):
        upload_paths[path_index](short)


@pytest.mark.parametrize('path_index', [3, 4])
@pytest.mark.parametrize('time', ['2000-01-01T00:00:00Z', '2099-12-03T12:00:00'])
def test_both_paths_reject_invalid_schedule_before_api(upload_paths, path_index, time):
    service, _, short, *_ = upload_paths
    short['scheduled_upload_time'] = time
    with pytest.raises(ValueError):
        upload_paths[path_index](short)
    service.videos.assert_not_called()


@pytest.mark.parametrize('path_index', [3, 4])
def test_both_paths_reject_requested_fraction(upload_paths, path_index):
    service, _, short, *_ = upload_paths
    short['scheduled_upload_time'] = '2099-12-03T12:00:00.999Z'
    with pytest.raises(ValueError):
        upload_paths[path_index](short)
    service.videos.assert_not_called()
