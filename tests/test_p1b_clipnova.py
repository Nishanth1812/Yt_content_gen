from pathlib import Path
from unittest.mock import Mock

from pipeline.clipnova.qa import validate_clipnova_output


def _package_records(video):
    """QA-style evidence for the three delivered files of one clip."""
    from pipeline.clipnova.qa import package_files
    from pipeline.qa.admission import file_record
    return {name: file_record(path) for name, path in package_files(video).items()}


def _export_setup(tmp_path, monkeypatch):
    monkeypatch.setenv('YT_OUTPUT_ROOT', str(tmp_path / 'exports'))
    video = tmp_path / 'clip.mp4'
    video.write_bytes(b'video')
    (tmp_path / 'clip_thumbnail.jpg').write_bytes(b'\xff\xd8cover')
    (tmp_path / 'clip_metadata.txt').write_text('metadata', encoding='utf-8')
    return video


def test_missing_probe_measurements_block(tmp_path, monkeypatch):
    video = tmp_path / 'clip.mp4'
    video.touch()
    monkeypatch.setattr('pipeline.clipnova.qa.shutil.which', lambda _: '/ffprobe')
    monkeypatch.setattr('pipeline.clipnova.qa.subprocess.run', Mock(side_effect=[
        Mock(returncode=0, stdout=b'N/A\n', stderr=b''),
        Mock(returncode=0, stdout=b'aac\n', stderr=b''),
    ]))
    assert validate_clipnova_output(video)['passed'] is False


def test_second_output_failure_blocks_completion(tmp_path, monkeypatch):
    import json
    import runpy
    from contextlib import ExitStack
    from unittest.mock import patch
    from pipeline.clipnova.highlights import HighlightWindow
    from pipeline.clipnova.runner import run_clipnova_complete

    monkeypatch.setenv('YT_OUTPUT_ROOT', str(tmp_path / 'exports'))
    source = tmp_path / 'incoming.mp4'
    source.write_bytes(b'input')
    listing = tmp_path / 'clips.txt'
    listing.write_text(str(source))
    helpers = runpy.run_path('tests/test_clipnova_runner.py')
    windows = [HighlightWindow(clip_id='incoming', start=i, end=i + 1, energy_score=1) for i in (0, 1)]
    with ExitStack() as stack:
        for mock in helpers['_standard_mocks']():
            stack.enter_context(mock)
        stack.enter_context(patch('pipeline.clipnova.runner.detect_highlights_from_audio', return_value=windows))
        stack.enter_context(patch('pipeline.clipnova.runner.validate_clipnova_output', side_effect=[{'passed': True, 'reason': 'ok'}, {'passed': False, 'reason': 'broken second'}]))
        result = run_clipnova_complete(listing, content_root=tmp_path)
    assert result.status == 'failed'
    assert not result.success
    report = json.loads((result.final_videos_dir / 'qa_report.json').read_text())
    assert len(report['results']) == 2
    assert report['results'][1]['message'] == 'broken second'
    import hashlib
    assert all(item['evidence']['sha256'] == hashlib.sha256(b'rendered').hexdigest() for item in report['results'])
    assert all(item['evidence']['path'].endswith('.mp4') for item in report['results'])
    assert not (tmp_path / 'exports' / 'ClipNova').exists()


import pytest


@pytest.mark.parametrize('probe', [
    b'1080,1920,30/1\nN/A', b'1080,1920,30/1\nnan', b'1080,1920,30/1\n0',
    b'1080,1920,30/1\ninf', b'1080,1920,0/1\n1', b'1080,1920,nan\n1',
    b'1080,1920,1/0\n1', b'1080,1920,30/1/2\n1', b'0,1920,30/1\n1', b'bad,1920,30/1\n1',
])
def test_invalid_probe_values_block(tmp_path, monkeypatch, probe):
    video = tmp_path / 'clip.mp4'
    video.touch()
    monkeypatch.setattr('pipeline.clipnova.qa.shutil.which', lambda _: '/ffprobe')
    monkeypatch.setattr('pipeline.clipnova.qa.subprocess.run', Mock(side_effect=[
        Mock(returncode=0, stdout=probe, stderr=b''),
        Mock(returncode=0, stdout=b'aac\n', stderr=b''),
    ]))
    assert validate_clipnova_output(video)['passed'] is False


@pytest.mark.parametrize('failure', ['render_exception', 'incomplete', 'qa_exception'])
def test_required_failure_blocks_runner_and_cli(tmp_path, monkeypatch, failure):
    import json
    import runpy
    from contextlib import ExitStack
    from unittest.mock import patch
    from pipeline.clipnova.runner import run_clipnova_complete
    from run_pipeline import run_clipnova

    monkeypatch.setenv('YT_OUTPUT_ROOT', str(tmp_path / 'exports'))
    source = tmp_path / 'incoming.mp4'
    source.write_bytes(b'input')
    listing = tmp_path / 'clips.txt'
    listing.write_text(str(source))
    helpers = runpy.run_path('tests/test_clipnova_runner.py')
    with ExitStack() as stack:
        for mock in helpers['_standard_mocks']():
            stack.enter_context(mock)
        if failure == 'render_exception':
            stack.enter_context(patch('pipeline.clipnova.runner.create_viral_gaming_clip', side_effect=RuntimeError('render exploded')))
        elif failure == 'incomplete':
            stack.enter_context(patch('pipeline.clipnova.runner.create_viral_gaming_clip', side_effect=lambda source, *args, **kwargs: source))
        else:
            stack.enter_context(patch('pipeline.clipnova.runner.validate_clipnova_output', side_effect=RuntimeError('qa exploded')))
        result = run_clipnova_complete(listing, content_root=tmp_path)
    assert result.status == 'failed'
    assert result.success is False
    report = json.loads((result.final_videos_dir / 'qa_report.json').read_text())
    assert any(item['status'] in ('FAIL', 'ERROR') for item in report['results'])
    with patch('pipeline.clipnova.runner.run_clipnova_complete', return_value=result):
        assert run_clipnova(listing, content_root=tmp_path) != 0


def test_optional_commentary_skip_does_not_fail(tmp_path, monkeypatch):
    import runpy
    from contextlib import ExitStack
    from unittest.mock import patch
    from core.config import PipelineConfig
    from pipeline.clipnova.runner import ClipNovaRunner

    monkeypatch.setenv('YT_OUTPUT_ROOT', str(tmp_path / 'exports'))
    source = tmp_path / 'incoming.mp4'
    source.write_bytes(b'input')
    listing = tmp_path / 'clips.txt'
    listing.write_text(str(source))
    class Config(PipelineConfig):
        clipnova_enable_commentary = False
    with ExitStack() as stack:
        for mock in runpy.run_path('tests/test_clipnova_runner.py')['_standard_mocks']():
            stack.enter_context(mock)
        commentary = stack.enter_context(patch('pipeline.clipnova.runner.generate_commentary_script', side_effect=AssertionError('not optional')))
        result = ClipNovaRunner(content_root=tmp_path, config=Config).run(listing)
    assert result.status == 'complete'
    assert result.commentary == 0
    assert commentary.call_count == 0
    folders = list((tmp_path / 'exports' / 'ClipNova').iterdir())
    assert len(folders) == 1
    assert {p.name for p in folders[0].iterdir()} == {'master.mp4', 'cover.jpg', 'metadata.txt'}


def test_export_packages_and_resumes_without_rewriting(tmp_path, monkeypatch):
    import hashlib
    from pipeline.clipnova.runner import _export_output
    monkeypatch.setenv('YT_OUTPUT_ROOT', str(tmp_path / 'exports'))
    video = tmp_path / 'clip.mp4'
    video.write_bytes(b'video')
    (tmp_path / 'clip_thumbnail.jpg').write_bytes(b'cover')
    (tmp_path / 'clip_metadata.txt').write_text('metadata')
    output = _export_output(video, _package_records(video))
    assert {p.name for p in output.iterdir()} == {'master.mp4', 'cover.jpg', 'metadata.txt'}
    assert (output / 'master.mp4').read_bytes() == b'video'
    before = (output / 'master.mp4').stat().st_ino
    assert _export_output(video, _package_records(video)) == output
    assert (output / 'master.mp4').stat().st_ino == before


def test_export_refuses_existing_different_and_bad_hash(tmp_path, monkeypatch):
    import hashlib
    from pipeline.clipnova.runner import _export_output
    monkeypatch.setenv('YT_OUTPUT_ROOT', str(tmp_path / 'exports'))
    video = tmp_path / 'clip.mp4'
    video.write_bytes(b'video')
    (tmp_path / 'clip_thumbnail.jpg').write_bytes(b'cover')
    (tmp_path / 'clip_metadata.txt').write_text('metadata')
    tampered = _package_records(video)
    tampered['master.mp4'] = {**tampered['master.mp4'], 'sha256': '0' * 64}
    with pytest.raises(ValueError, match='hash'):
        _export_output(video, tampered)
    parent = tmp_path / 'exports' / 'ClipNova'
    assert not list(parent.iterdir())
    destination = _export_output(video, _package_records(video))
    (destination / 'extra').touch()
    with pytest.raises(ValueError, match='destination'):
        _export_output(video, _package_records(video))
    assert (destination / 'extra').exists()


@pytest.mark.parametrize('missing', ['clip_thumbnail.jpg', 'clip_metadata.txt'])
def test_export_missing_package_file_fails(tmp_path, monkeypatch, missing):
    import hashlib
    from pipeline.clipnova.runner import _export_output
    monkeypatch.setenv('YT_OUTPUT_ROOT', str(tmp_path / 'exports'))
    video = tmp_path / 'clip.mp4'
    video.write_bytes(b'video')
    for name in {'clip_thumbnail.jpg', 'clip_metadata.txt'} - {missing}:
        (tmp_path / name).write_bytes(b'data')
    with pytest.raises(ValueError, match=missing):
        _export_output(video, {})


def test_runner_export_failure_is_terminal_and_cli_fails(tmp_path, monkeypatch):
    import json
    import runpy
    from contextlib import ExitStack
    from unittest.mock import patch
    from pipeline.clipnova.runner import run_clipnova_complete
    from run_pipeline import run_clipnova
    monkeypatch.setenv('YT_OUTPUT_ROOT', str(tmp_path / 'exports'))
    source = tmp_path / 'incoming.mp4'
    source.write_bytes(b'input')
    listing = tmp_path / 'clips.txt'
    listing.write_text(str(source))
    with ExitStack() as stack:
        for mock in runpy.run_path('tests/test_clipnova_runner.py')['_standard_mocks']():
            stack.enter_context(mock)
        stack.enter_context(patch('pipeline.clipnova.runner.extract_clip_thumbnail', return_value=False))
        result = run_clipnova_complete(listing, content_root=tmp_path)
    assert result.status == 'failed'
    manifest = json.loads(result.manifest_path.read_text())
    # A missing cover is now refused at QA, before any export is attempted.
    assert 'Missing deliverable: cover.jpg' in manifest['outputs']['qa']['reason']
    assert 'Missing deliverable: cover.jpg' in result.reason
    from pipeline.qa.gates import QaReport
    assert QaReport.load(result.final_videos_dir / 'qa_report.json').blocks_publish
    assert manifest['outputs']['status'] == 'failed'
    with patch('pipeline.clipnova.runner.run_clipnova_complete', return_value=result):
        assert run_clipnova(listing, content_root=tmp_path) == 1
    parent = tmp_path / 'exports' / 'ClipNova'
    assert not parent.exists() or not list(parent.iterdir())


def test_export_cleans_stage_on_copy_failure(tmp_path, monkeypatch):
    import hashlib
    from unittest.mock import patch
    from pipeline.clipnova.runner import _export_output
    monkeypatch.setenv('YT_OUTPUT_ROOT', str(tmp_path / 'exports'))
    video = tmp_path / 'clip.mp4'
    video.write_bytes(b'video')
    (tmp_path / 'clip_thumbnail.jpg').write_bytes(b'cover')
    (tmp_path / 'clip_metadata.txt').write_text('metadata')
    with patch('pipeline.clipnova.runner.shutil.copyfile', side_effect=OSError('copy error')):
        with pytest.raises(OSError, match='copy error'):
            _export_output(video, _package_records(video))
    assert list((tmp_path / 'exports' / 'ClipNova').iterdir()) == []


@pytest.mark.parametrize('target', ['GateContext', 'finalize_qa_report'])
def test_failed_qa_attempt_invalidates_prior_passing_report(tmp_path, monkeypatch, target):
    import runpy
    from contextlib import ExitStack
    from unittest.mock import patch
    from pipeline.clipnova.runner import run_clipnova_complete
    from pipeline.qa.gates import QaReport
    monkeypatch.setenv('YT_OUTPUT_ROOT', str(tmp_path / 'exports'))
    source = tmp_path / 'incoming.mp4'
    source.write_bytes(b'input')
    listing = tmp_path / 'clips.txt'
    listing.write_text(str(source))
    mocks = runpy.run_path('tests/test_clipnova_runner.py')['_standard_mocks']
    with ExitStack() as stack:
        for mock in mocks(): stack.enter_context(mock)
        first = run_clipnova_complete(listing, content_root=tmp_path)
    report_path = first.final_videos_dir / 'qa_report.json'
    assert not QaReport.load(report_path).blocks_publish
    (first.final_videos_dir / 'incoming_01.mp4').write_bytes(b'changed')
    with ExitStack() as stack:
        for mock in mocks(): stack.enter_context(mock)
        stack.enter_context(patch('pipeline.clipnova.runner.' + target, side_effect=RuntimeError('injected failure')))
        result = run_clipnova_complete(listing, content_root=tmp_path, resume_run_id=first.run_id)
    assert result.status == 'failed'
    assert not report_path.exists() or QaReport.load(report_path).blocks_publish


@pytest.mark.parametrize('platform', ['linux', 'darwin'])
def test_export_race_does_not_replace_other_directory(tmp_path, monkeypatch, platform):
    import hashlib
    from unittest.mock import patch
    from pipeline.clipnova.runner import _export_output
    monkeypatch.setenv('YT_OUTPUT_ROOT', str(tmp_path / 'exports'))
    video = tmp_path / 'clip.mp4'
    video.write_bytes(b'video')
    (tmp_path / 'clip_thumbnail.jpg').write_bytes(b'cover')
    (tmp_path / 'clip_metadata.txt').write_text('metadata')
    import pipeline.clipnova.runner as runner
    monkeypatch.setattr(runner.sys, 'platform', platform)
    original = runner._rename_no_replace
    def race(source, destination):
        destination.mkdir()
        return original(source, destination)
    with patch.object(runner, '_rename_no_replace', side_effect=race):
        with pytest.raises(OSError):
            _export_output(video, _package_records(video))
    destination = tmp_path / 'exports' / 'ClipNova' / 'clip'
    assert destination.is_dir()
    assert list(destination.iterdir()) == []


def test_early_exit_invalidates_previous_qa(tmp_path, monkeypatch):
    import runpy
    from contextlib import ExitStack
    from pipeline.clipnova.runner import run_clipnova_complete
    monkeypatch.setenv('YT_OUTPUT_ROOT', str(tmp_path / 'exports'))
    source = tmp_path / 'incoming.mp4'
    source.write_bytes(b'input')
    listing = tmp_path / 'clips.txt'
    listing.write_text(str(source))
    with ExitStack() as stack:
        for mock in runpy.run_path('tests/test_clipnova_runner.py')['_standard_mocks']():
            stack.enter_context(mock)
        first = run_clipnova_complete(listing, content_root=tmp_path)
    qa_path = first.final_videos_dir / 'qa_report.json'
    assert qa_path.exists()
    result = run_clipnova_complete(tmp_path / 'missing.txt', content_root=tmp_path, resume_run_id=first.run_id)
    assert result.status == 'failed'
    assert not qa_path.exists()


def test_unlink_failure_replaces_prior_report_with_blocking_report(tmp_path, monkeypatch):
    import runpy
    from contextlib import ExitStack
    from pipeline.clipnova.runner import run_clipnova_complete
    from pipeline.qa.gates import require_publishable, PublishBlocked
    monkeypatch.setenv('YT_OUTPUT_ROOT', str(tmp_path / 'exports'))
    source = tmp_path / 'incoming.mp4'
    source.write_bytes(b'input')
    listing = tmp_path / 'clips.txt'
    listing.write_text(str(source))
    with ExitStack() as stack:
        for mock in runpy.run_path('tests/test_clipnova_runner.py')['_standard_mocks'](): stack.enter_context(mock)
        first = run_clipnova_complete(listing, content_root=tmp_path)
    assert first.status == 'complete'
    original = Path.unlink
    def deny(self, *args, **kwargs):
        if self.name == 'qa_report.json': raise PermissionError('cannot unlink')
        return original(self, *args, **kwargs)
    monkeypatch.setattr(Path, 'unlink', deny)
    result = run_clipnova_complete(listing, content_root=tmp_path, resume_run_id=first.run_id)
    assert result.status == 'failed'
    with pytest.raises(PublishBlocked): require_publishable(first.final_videos_dir)


def test_export_never_exposes_partial_directory(tmp_path, monkeypatch):
    import hashlib
    import pipeline.clipnova.runner as runner
    monkeypatch.setenv('YT_OUTPUT_ROOT', str(tmp_path / 'exports'))
    video = tmp_path / 'clip.mp4'
    video.write_bytes(b'video')
    (tmp_path / 'clip_thumbnail.jpg').write_bytes(b'cover')
    (tmp_path / 'clip_metadata.txt').write_text('metadata')
    final = tmp_path / 'exports' / 'ClipNova' / 'clip'
    original = runner.shutil.copyfile
    calls = []
    def copy(src, dst):
        assert not final.exists()
        calls.append(dst)
        return original(src, dst)
    monkeypatch.setattr(runner.shutil, 'copyfile', copy)
    assert runner._export_output(video, _package_records(video)) == final
    assert len(calls) == 3


def test_unavailable_atomic_rename_fails_closed(tmp_path, monkeypatch):
    import hashlib
    import pipeline.clipnova.runner as runner
    monkeypatch.setenv('YT_OUTPUT_ROOT', str(tmp_path / 'exports'))
    monkeypatch.setattr(runner.sys, 'platform', 'linux')
    video = tmp_path / 'clip.mp4'
    video.write_bytes(b'video')
    (tmp_path / 'clip_thumbnail.jpg').write_bytes(b'cover')
    (tmp_path / 'clip_metadata.txt').write_text('metadata')
    class Missing: pass
    monkeypatch.setattr(runner.ctypes, 'CDLL', lambda *a, **k: Missing())
    with pytest.raises(runner.ExportError, match='[Aa]tomic'):
        runner._export_output(video, _package_records(video))
    assert list((tmp_path / 'exports' / 'ClipNova').iterdir()) == []


def test_invalidation_double_failure_reports_reason(tmp_path, monkeypatch):
    import runpy
    from contextlib import ExitStack
    from unittest.mock import patch
    from pipeline.clipnova.runner import run_clipnova_complete
    monkeypatch.setenv('YT_OUTPUT_ROOT', str(tmp_path / 'exports'))
    source = tmp_path / 'incoming.mp4'
    source.write_bytes(b'input')
    listing = tmp_path / 'clips.txt'
    listing.write_text(str(source))
    with ExitStack() as stack:
        for mock in runpy.run_path('tests/test_clipnova_runner.py')['_standard_mocks'](): stack.enter_context(mock)
        first = run_clipnova_complete(listing, content_root=tmp_path)
    original = Path.unlink
    def deny(self, *args, **kwargs):
        if self.name == 'qa_report.json': raise PermissionError('unlink denied')
        return original(self, *args, **kwargs)
    monkeypatch.setattr(Path, 'unlink', deny)
    with patch('pipeline.clipnova.runner.QaReport.write', side_effect=PermissionError('write denied')):
        result = run_clipnova_complete(listing, content_root=tmp_path, resume_run_id=first.run_id)
    assert result.status == 'failed'
    assert 'cannot write blocking invalidation report' in result.reason


@pytest.mark.parametrize('name', ['master.mp4', 'cover.jpg', 'metadata.txt'])
def test_export_refuses_any_deliverable_changed_after_qa(tmp_path, monkeypatch, name):
    from pipeline.clipnova.runner import _export_output
    video = _export_setup(tmp_path, monkeypatch)
    records = _package_records(video)
    source = {'master.mp4': video, 'cover.jpg': tmp_path / 'clip_thumbnail.jpg',
              'metadata.txt': tmp_path / 'clip_metadata.txt'}[name]
    source.write_bytes(b'tampered after QA')
    with pytest.raises(ValueError, match=f'QA hash mismatch for {name}'):
        _export_output(video, records)
    parent = tmp_path / 'exports' / 'ClipNova'
    assert not parent.exists() or list(parent.iterdir()) == []


def test_export_refuses_missing_cover_evidence(tmp_path, monkeypatch):
    from pipeline.clipnova.runner import _export_output
    video = _export_setup(tmp_path, monkeypatch)
    records = _package_records(video)
    del records['cover.jpg']
    with pytest.raises(ValueError, match='Missing QA evidence for cover.jpg'):
        _export_output(video, records)
    parent = tmp_path / 'exports' / 'ClipNova'
    assert not parent.exists() or list(parent.iterdir()) == []


def test_export_refuses_staged_copy_that_differs_from_evidence(tmp_path, monkeypatch):
    import shutil
    from unittest.mock import patch
    from pipeline.clipnova.runner import _export_output
    video = _export_setup(tmp_path, monkeypatch)
    records = _package_records(video)
    real_copy = shutil.copyfile

    def corrupting_copy(src, dst):
        real_copy(src, dst)
        if Path(dst).name == 'cover.jpg':
            Path(dst).write_bytes(b'\xff\xd8corrupted in staging')

    with patch('pipeline.clipnova.runner.shutil.copyfile', side_effect=corrupting_copy):
        with pytest.raises(ValueError, match='Export hash mismatch for cover.jpg'):
            _export_output(video, records)
    parent = tmp_path / 'exports' / 'ClipNova'
    assert list(parent.iterdir()) == [], 'staging must be removed and nothing published'


def test_identical_resume_rechecks_all_three_files(tmp_path, monkeypatch):
    from pipeline.clipnova.runner import _export_output
    video = _export_setup(tmp_path, monkeypatch)
    records = _package_records(video)
    output = _export_output(video, records)
    assert _export_output(video, records) == output
    (output / 'metadata.txt').write_text('edited in the export', encoding='utf-8')
    with pytest.raises(ValueError, match='destination'):
        _export_output(video, records)


@pytest.mark.parametrize('name', ['cover.jpg', 'metadata.txt'])
def test_runner_refuses_cover_or_metadata_changed_after_qa(tmp_path, monkeypatch, name):
    import runpy
    from contextlib import ExitStack
    from unittest.mock import patch
    from pipeline.clipnova import runner as clipnova_runner
    from pipeline.clipnova.highlights import HighlightWindow
    from pipeline.clipnova.runner import run_clipnova_complete
    from pipeline.clipnova.qa import package_files

    monkeypatch.setenv('YT_OUTPUT_ROOT', str(tmp_path / 'exports'))
    source = tmp_path / 'incoming.mp4'
    source.write_bytes(b'input')
    listing = tmp_path / 'clips.txt'
    listing.write_text(str(source))
    windows = [HighlightWindow(clip_id='incoming', start=0, end=1, energy_score=1)]
    real_finalize = clipnova_runner.finalize_qa_report

    def finalize_then_tamper(report, run_dir):
        path = real_finalize(report, run_dir)
        target = package_files(Path(report.results[0].evidence['path']))[name]
        target.write_bytes(b'changed after QA')
        return path

    with ExitStack() as stack:
        for mock in runpy.run_path('tests/test_clipnova_runner.py')['_standard_mocks']():
            stack.enter_context(mock)
        stack.enter_context(patch('pipeline.clipnova.runner.detect_highlights_from_audio', return_value=windows))
        stack.enter_context(patch.object(clipnova_runner, 'finalize_qa_report', finalize_then_tamper))
        result = run_clipnova_complete(listing, content_root=tmp_path)
    assert result.status == 'failed' and not result.success
    assert f'QA hash mismatch for {name}' in result.reason
    parent = clipnova_runner.channel_export_dir('ClipNova')
    assert not parent.exists() or list(parent.iterdir()) == []


def test_cover_must_be_a_nonempty_jpeg(tmp_path):
    from pipeline.clipnova.qa import validate_cover
    good = tmp_path / 'good.jpg'
    good.write_bytes(b'\xff\xd8\xff\xe0rest')
    validate_cover(good)
    for payload in (b'', b'PNG\x89', b'\x89\x50'):
        bad = tmp_path / 'bad.jpg'
        bad.write_bytes(payload)
        with pytest.raises(ValueError, match='cover'):
            validate_cover(bad)


def test_metadata_must_be_nonempty_utf8_text(tmp_path):
    from pipeline.clipnova.qa import validate_metadata_text
    good = tmp_path / 'good.txt'
    good.write_text('title: ok', encoding='utf-8')
    validate_metadata_text(good)
    for payload in (b'', b'   \n', b'\xff\xfe\x00bad'):
        bad = tmp_path / 'bad.txt'
        bad.write_bytes(payload)
        with pytest.raises(ValueError, match='metadata'):
            validate_metadata_text(bad)


def test_clipnova_qa_rejects_a_cover_that_is_not_a_jpeg(tmp_path, monkeypatch):
    import runpy
    from contextlib import ExitStack
    from unittest.mock import patch
    from pipeline.clipnova.highlights import HighlightWindow
    from pipeline.clipnova.runner import run_clipnova_complete
    from pipeline.qa.gates import QaReport

    monkeypatch.setenv('YT_OUTPUT_ROOT', str(tmp_path / 'exports'))
    source = tmp_path / 'incoming.mp4'
    source.write_bytes(b'input')
    listing = tmp_path / 'clips.txt'
    listing.write_text(str(source))

    def not_a_jpeg(video_path, output_path, **kwargs):
        Path(output_path).write_bytes(b'not an image')
        return True

    windows = [HighlightWindow(clip_id='incoming', start=0, end=1, energy_score=1)]
    with ExitStack() as stack:
        for mock in runpy.run_path('tests/test_clipnova_runner.py')['_standard_mocks']():
            stack.enter_context(mock)
        stack.enter_context(patch('pipeline.clipnova.runner.detect_highlights_from_audio', return_value=windows))
        stack.enter_context(patch('pipeline.clipnova.runner.extract_clip_thumbnail', side_effect=not_a_jpeg))
        result = run_clipnova_complete(listing, content_root=tmp_path)
    assert result.status == 'failed' and not result.success
    report = QaReport.load(result.final_videos_dir / 'qa_report.json')
    assert report.blocks_publish
    assert 'JPEG' in report.results[0].message
