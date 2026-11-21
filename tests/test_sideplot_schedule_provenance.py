from pathlib import Path
import json
import hashlib
import pytest
from backend.sideplot_youtube_schedule import ScheduleError, verify_reviewed_master


def test_scheduler_requires_qa_for_exact_master(tmp_path):
    upload = tmp_path / 'upload.mp4'
    upload.write_bytes(b'one')
    work = tmp_path / 'work'
    work.mkdir()
    (work / 'master.mp4').write_bytes(b'two')
    report = work / 'qa_report.json'
    report.write_text(json.dumps({'status': 'READY_FOR_REVIEW', 'summary': {'status': 'PASS'}, 'errors': [], 'master_sha256': hashlib.sha256(b'two').hexdigest(), 'production_qa': {'passed': True, 'failures': []}}))
    with pytest.raises(ScheduleError, match='master'):
        verify_reviewed_master(upload, report)


def test_scheduler_rejects_failed_production_gate(tmp_path):
    master = tmp_path / 'master.mp4'
    master.write_bytes(b'one')
    report = tmp_path / 'qa_report.json'
    report.write_text(json.dumps({'status': 'READY_FOR_REVIEW', 'summary': {'status': 'PASS'}, 'errors': [], 'master_sha256': hashlib.sha256(b'one').hexdigest(), 'production_qa': {'passed': False, 'failures': [{'name': 'audio'}]}}))
    with pytest.raises(ScheduleError, match='production QA'):
        verify_reviewed_master(master, report)


def test_scheduler_rejects_master_replaced_after_review(tmp_path):
    master = tmp_path / 'master.mp4'
    master.write_bytes(b'new')
    report = tmp_path / 'qa_report.json'
    report.write_text(json.dumps({'status': 'READY_FOR_REVIEW', 'summary': {'status': 'PASS'}, 'errors': [], 'master_sha256': hashlib.sha256(b'old').hexdigest(), 'production_qa': {'passed': True, 'failures': []}}))
    with pytest.raises(ScheduleError, match='master'):
        verify_reviewed_master(master, report)
