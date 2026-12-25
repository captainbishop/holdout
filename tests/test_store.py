import os
import threading

import pytest

from holdout.store import Store

POSTGRES = os.environ.get("HOLDOUT_TEST_POSTGRES")


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture(params=["sqlite", "postgres"])
def where(request, tmp_path):
    """An empty database. Set HOLDOUT_TEST_POSTGRES to a scratch database to test Postgres too."""
    if request.param == "sqlite":
        return str(tmp_path / "t.db")
    if not POSTGRES:
        pytest.skip("HOLDOUT_TEST_POSTGRES is not set")
    old = Store(POSTGRES)
    with old.db.transaction() as execute:
        execute("DROP TABLE logs, jobs, runs, workers")
    old.close()
    return POSTGRES


@pytest.fixture
def store(where, clock):
    store = Store(where, lease=10, max_tries=3, clock=clock)
    yield store
    store.close()


@pytest.fixture
def stores(where):
    """Four servers' connections to one queue."""
    stores = [Store(where) for _ in range(4)]
    yield stores
    for store in stores:
        store.close()


def new(store, tasks=("a",), attempts=1):
    return store.create("r", "s", list(tasks), attempts, {"kind": "reference"})


def test_a_dead_workers_job_moves_on_and_its_late_result_is_refused(store, clock):
    run = new(store)
    first = store.claim("w1", "s")
    assert store.claim("w2", "s") is None
    clock.now += 11
    second = store.claim("w2", "s")
    assert second["id"] == first["id"]
    assert not store.renew(first["id"], first["token"], "stale text")
    assert not store.finish(first["id"], first["token"], 1, "passed", 1, [{"a.py": "late"}])
    assert store.finish(second["id"], second["token"], 0, "failed", 1, [{"a.py": "kept"}])
    [job] = store.run(run)["jobs"]
    assert (job["reward"], job["worker"], job["tries"]) == (0, "w2", 2)
    assert store.logs(run) == []
    assert store.answers(run, "a", 0) == [{"a.py": "kept"}]


def test_a_reader_sees_what_the_next_worker_prints(store, clock):
    run = new(store)
    first = store.claim("w1", "s")
    store.renew(first["id"], first["token"], "one")
    store.renew(first["id"], first["token"], "two")
    last = store.logs(run)[-1]["seq"]
    clock.now += 11
    second = store.claim("w2", "s")
    store.renew(second["id"], second["token"], "three")
    assert [line["text"] for line in store.logs(run, last)] == ["three"]


def test_renewing_keeps_the_job(store, clock):
    new(store)
    job = store.claim("w1", "s")
    for _ in range(5):
        clock.now += 8
        assert store.renew(job["id"], job["token"])
    assert store.claim("w2", "s") is None


def test_a_job_that_keeps_killing_workers_becomes_an_error(store, clock):
    run = new(store)
    for last in (False, False, True):
        assert store.claim("w", "s")["last_try"] is last
        clock.now += 11
    assert store.claim("w", "s") is None
    assert store.run(run)["jobs"][0]["state"] == "error"


def test_faults_are_retried_then_reported(store):
    run = new(store)
    for expected in ("queued", "queued", "error"):
        job = store.claim("w", "s")
        assert store.fail(job["id"], job["token"], "docker is down")
        assert store.run(run)["jobs"][0]["state"] == expected


def test_workers_only_get_jobs_for_the_suite_they_hold(store):
    new(store)
    assert store.claim("w", "another version") is None


def test_no_job_is_handed_out_twice(stores):
    new(stores[0], tasks=[f"t{i}" for i in range(50)], attempts=4)
    got, lock = [], threading.Lock()

    def drain(s):
        while job := s.claim("w", "s"):
            with lock:
                got.append(job["id"])

    threads = [threading.Thread(target=drain, args=(s,)) for s in stores for _ in range(2)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(got) == len(set(got)) == 200


def test_a_reader_never_misses_a_log_line(stores):
    """Servers save output at the same time while a reader asks for what came after the last line it saw."""
    run = new(stores[0], tasks=[f"t{i}" for i in range(8)])
    jobs = [stores[0].claim("w", "s") for _ in range(8)]

    def write(job, s):
        for n in range(40):
            s.renew(job["id"], job["token"], f"{job['id']}-{n}")

    threads = [threading.Thread(target=write, args=(job, stores[i % 4])) for i, job in enumerate(jobs)]
    [t.start() for t in threads]
    seen, after, batch, writing = [], 0, [], True
    while writing or batch:
        writing = any(t.is_alive() for t in threads)
        batch = stores[1].logs(run, after)
        seen += [line["text"] for line in batch]
        after = batch[-1]["seq"] if batch else after
    assert len(seen) == len(set(seen)) == 320


def test_a_database_from_before_tokens_were_counted_still_works(where):
    old = Store(where)
    run = new(old)
    with old.db.transaction() as execute:
        execute("ALTER TABLE jobs DROP COLUMN tokens_in")
        execute("ALTER TABLE jobs DROP COLUMN tokens_out")
    old.close()
    store = Store(where)
    job = store.claim("w", "s")
    assert store.finish(job["id"], job["token"], 1, "passed", 1, [], [120, 45])
    [job] = store.run(run)["jobs"]
    store.close()
    assert (job["tokens_in"], job["tokens_out"]) == (120, 45)


def test_a_server_can_start_while_the_others_are_busy(where, stores):
    new(stores[0], tasks=[f"t{i}" for i in range(8)])
    jobs, stop, kept = [stores[0].claim("w", "s") for _ in range(8)], threading.Event(), []

    def hold(job, s):
        while not stop.is_set():
            assert s.renew(job["id"], job["token"], "still here")
        kept.append(job["id"])

    threads = [threading.Thread(target=hold, args=(job, stores[i % 4])) for i, job in enumerate(jobs)]
    [t.start() for t in threads]
    try:
        for _ in range(10):
            Store(where).close()
    finally:
        stop.set()
        [t.join() for t in threads]
    assert len(kept) == 8


def test_asking_twice_for_the_same_run_queues_it_once(store):
    for _ in range(2):
        store.create("r", "s", ["a", "b"], 2, {"kind": "reference"}, run="same")
    assert len(store.run("same")["jobs"]) == 4
    assert [run["id"] for run in store.runs()] == ["same"]


def test_cancelling_a_run_drops_what_has_not_finished(store):
    run = new(store, tasks=("a", "b", "c"))
    done, held = store.claim("w", "s"), store.claim("w", "s")
    store.finish(done["id"], done["token"], 1, "passed", 1, [])
    assert store.cancel(run)
    assert not store.renew(held["id"], held["token"])
    assert store.claim("w", "s") is None
    assert [job["reason"] for job in store.run(run)["jobs"]] == ["passed", "cancelled", "cancelled"]
    assert not store.cancel(run)


def test_a_large_run_is_queued_in_one_go(store):
    run = store.create("r", "s", [f"t{n}" for n in range(30)], 50, {"kind": "reference"})
    assert len(store.run(run)["jobs"]) == 1500
    assert store.claim("w", "s")["task"] == "t0"


def test_given_answers_are_dealt_out_by_attempt(store):
    store.create("r", "s", ["a"], 3, {"kind": "given"}, {"a": [[{"x": "1"}], [{"x": "2"}]]})
    assert [store.claim("w", "s")["answers"] for _ in range(3)] == [[{"x": "1"}], [{"x": "2"}], [{"x": "1"}]]


def test_a_worker_is_known_by_its_token_until_it_is_removed(store):
    token = store.add_worker("lagos-1")
    assert store.knows(token) and not store.knows("guess")
    assert token not in str(store.workers())
    with pytest.raises(ValueError, match="already a worker called lagos-1"):
        store.add_worker("lagos-1")
    assert store.remove_worker("lagos-1") and not store.knows(token)


def test_output_with_a_zero_byte_is_kept(store):
    run = new(store)
    job = store.claim("w", "s")
    assert store.renew(job["id"], job["token"], "a\0b")
    assert [line["text"] for line in store.logs(run)] == ["a\ufffdb"]
