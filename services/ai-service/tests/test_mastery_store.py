"""WP-J: the state file's first start. Many connections may open a brand-new file at once."""

import sqlite3
import threading

from app.mastery import store

TABLES = {"topic_state", "applied_events"}


def open_and_describe(path):
    conn = store.connect(path)
    try:
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        return mode, tables
    finally:
        conn.close()


def test_concurrent_first_opens_all_succeed(tmp_path):
    # Without the guard about a quarter of these failed with "database is locked".
    threads_per_file, outcomes, lock = 16, [], threading.Lock()
    for n in range(5):
        path = tmp_path / f"state-{n}.sqlite3"
        barrier = threading.Barrier(threads_per_file)

        def run():
            barrier.wait()
            try:
                result = open_and_describe(path)
            except Exception as exc:  # noqa: BLE001 - the test reports every failure
                result = repr(exc)
            with lock:
                outcomes.append(result)

        workers = [threading.Thread(target=run) for _ in range(threads_per_file)]
        for w in workers:
            w.start()
        for w in workers:
            w.join()
    assert outcomes == [("wal", TABLES)] * (5 * threads_per_file)


def test_a_file_in_another_journal_mode_is_switched_once_its_reader_leaves(tmp_path):
    # A restored backup is a single file in rollback-journal mode; a reader may still hold it.
    path = tmp_path / "restored.sqlite3"
    reader = sqlite3.connect(str(path), isolation_level=None, check_same_thread=False)
    reader.executescript(store.SCHEMA)
    reader.execute("BEGIN")
    reader.execute("SELECT COUNT(*) FROM topic_state").fetchone()
    release = threading.Timer(0.3, lambda: reader.execute("COMMIT"))
    release.start()
    try:
        assert open_and_describe(path) == ("wal", TABLES)
    finally:
        release.join()
        reader.close()


def test_state_key_names_the_model_and_its_version():
    from app.mastery import model

    params = model.load_params(None)
    assert store.state_key(params) == f"{params.name}/{params.version}"
