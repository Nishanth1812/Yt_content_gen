from backend.scheduler import Scheduler


class FakeQueue:
    def __init__(self):
        self.items = [dict(id=str(i), status='approved', scheduled_upload_time='2000-01-01T00:00:00') for i in range(2)]

    def get_scheduled_shorts(self):
        return list(self.items)


def test_paused_then_resumed(tmp_path):
    scheduler = Scheduler(FakeQueue(), str(tmp_path / 'config.json'))
    calls = []
    scheduler._upload_short = lambda short: calls.append(short['id'])
    scheduler.pause_uploads()
    assert scheduler.process_pending_uploads() == 'paused'
    assert calls == []
    scheduler.resume_uploads()
    scheduler.process_pending_uploads()
    assert calls == ['0', '1']


def test_pause_during_upload_stops_next(tmp_path):
    scheduler = Scheduler(FakeQueue(), str(tmp_path / 'config.json'))
    calls = []
    def upload(short):
        calls.append(short['id'])
        scheduler.pause_uploads()
    scheduler._upload_short = upload
    assert scheduler.process_pending_uploads() == 'paused'
    assert calls == ['0']


def test_pause_before_claim_and_resume(tmp_path):
    from threading import Event, Thread
    entered, release = Event(), Event()
    queue = FakeQueue()
    def get_items():
        entered.set()
        assert release.wait(5)
        return list(queue.items)
    queue.get_scheduled_shorts = get_items
    scheduler = Scheduler(queue, str(tmp_path / 'config.json'))
    calls = []
    scheduler._upload_short = lambda short: calls.append(short['id'])
    worker = Thread(target=scheduler.process_pending_uploads)
    worker.start()
    assert entered.wait(5)
    assert scheduler.pause_uploads() is False
    release.set()
    worker.join(5)
    assert not worker.is_alive()
    assert calls == []
    scheduler.resume_uploads()
    scheduler.process_pending_uploads()
    assert calls == ['0', '1']


def test_pause_after_claim_before_upload_and_resume(tmp_path):
    from threading import Event, Thread
    entered, release = Event(), Event()
    queue = FakeQueue()
    scheduler = Scheduler(queue, str(tmp_path / 'config.json'))
    calls = []
    def upload(short):
        entered.set()
        assert release.wait(5)
        calls.append(short['id'])
        queue.items.remove(short)
    scheduler._upload_short = upload
    worker = Thread(target=scheduler.process_pending_uploads)
    worker.start()
    assert entered.wait(5)
    assert scheduler.pause_uploads() is True
    assert calls == []
    release.set()
    worker.join(5)
    assert not worker.is_alive()
    assert calls == ['0']
    scheduler.resume_uploads()
    scheduler.process_pending_uploads()
    assert calls == ['0', '1']
    assert scheduler._in_flight is None


def test_concurrent_processors_do_not_claim_twice(tmp_path):
    from threading import Event, Thread
    entered, release = Event(), Event()
    scheduler = Scheduler(FakeQueue(), str(tmp_path / 'config.json'))
    calls = []
    def upload(short):
        calls.append(short['id'])
        entered.set()
        assert release.wait(5)
    scheduler._upload_short = upload
    worker = Thread(target=scheduler.process_pending_uploads)
    worker.start()
    assert entered.wait(5)
    assert scheduler.process_pending_uploads() == 'busy'
    assert scheduler.pause_uploads() is True
    release.set()
    worker.join(5)
    assert not worker.is_alive()
    assert calls == ['0']
    assert scheduler.pause_uploads() is False


def test_pause_check_and_claim_hold_same_lock(tmp_path):
    from threading import Event, Thread
    checked, release, attempted, completed = Event(), Event(), Event(), Event()
    scheduler = Scheduler(FakeQueue(), str(tmp_path / 'config.json'))
    original = scheduler.is_paused
    count = 0
    def check():
        nonlocal count
        result = original()
        count += 1
        if count == 2:
            checked.set()
            assert release.wait(5)
        return result
    scheduler.is_paused = check
    calls = []
    scheduler._upload_short = lambda short: calls.append(short['id'])
    worker = Thread(target=scheduler.process_pending_uploads)
    worker.start()
    assert checked.wait(5)
    # The other thread cannot take the lock at the check/claim boundary.
    acquired = scheduler._pause_lock.acquire(blocking=False)
    if acquired:
        scheduler._pause_lock.release()
    def pause():
        attempted.set()
        scheduler.pause_uploads()
        completed.set()
    pauser = Thread(target=pause)
    pauser.start()
    assert attempted.wait(5)
    assert not completed.is_set()
    release.set()
    worker.join(5)
    pauser.join(5)
    assert not worker.is_alive() and not pauser.is_alive()
    assert completed.is_set()
    assert not acquired
