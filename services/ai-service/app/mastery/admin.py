"""Operator commands for the mastery provider's own state (AI side; CE's are in core-api).

    python -m app.mastery.admin status [--path FILE]
    python -m app.mastery.admin backup --out FILE [--path FILE]
    python -m app.mastery.admin purge-epochs --keep EPOCH --yes [--path FILE]

`status` is read-only and prints aggregates only: the configured epoch and model, and per stored
epoch the number of learner streams, topics and events, the newest answer time and how many topics
still carry an older parameter version (re-folded on their next batch). No learner reference,
topic id or answer is printed. `--path` defaults to MASTERY_STATE_PATH, so it can also inspect a
backup file.

`backup` writes a consistent copy with SQLite's online backup (safe while the service runs; WAL
included), checks it with `PRAGMA integrity_check` and refuses to overwrite an existing file.
There is deliberately no restore command: see "Backup and restore" in docs/ai2-mastery-provider.md.

`purge-epochs` (decision 0003, D9) deletes every stored epoch except `--keep`, after an epoch
rotation. `--keep` must equal MASTERY_STATE_EPOCH, so the live epoch cannot be purged by a typo,
and `--yes` is required. It prints counts only, then compacts the file (VACUUM) so the deleted
rows leave it. Backups taken before the purge still hold the old epochs: delete them too.
"""

from __future__ import annotations

import argparse
import os
import re
import sqlite3
import sys
from pathlib import Path

from . import model, store

DEFAULT_PATH = "/data/mastery/state.sqlite3"


def _open_existing(path: Path) -> sqlite3.Connection:
    if not path.is_file():
        raise FileNotFoundError(f"no state file at {path}")
    return sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, timeout=30)


def summary(conn: sqlite3.Connection, key: str) -> list[dict]:
    """Counts per stored epoch; `key` is `store.state_key` of the served parameters."""
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if not {"topic_state", "applied_events"} <= tables:
        return []
    rows = conn.execute(
        "SELECT e.epoch, COUNT(DISTINCT e.learner_ref), COUNT(*), MAX(e.submitted_at), "
        "(SELECT COUNT(*) FROM topic_state t WHERE t.epoch = e.epoch), "
        "(SELECT COUNT(*) FROM topic_state t WHERE t.epoch = e.epoch AND t.model_version <> ?) "
        "FROM applied_events e GROUP BY e.epoch ORDER BY e.epoch",
        (key,),
    ).fetchall()
    return [{"epoch": r[0], "learners": r[1], "events": r[2], "newest_answer": r[3], "topics": r[4],
             "topics_on_other_version": r[5]} for r in rows]


def _print_summary(epochs: list[dict], configured_epoch: str) -> None:
    if not epochs:
        print("stored epochs: none (no event applied yet)")
    for e in epochs:
        mark = "configured" if e["epoch"] == configured_epoch else "NOT the configured epoch"
        print(f"epoch {e['epoch']} ({mark}): {e['learners']} learner streams, {e['topics']} topics, "
              f"{e['events']} events, newest answer {e['newest_answer']}, "
              f"{e['topics_on_other_version']} topics on another parameter version")


def cmd_status(args) -> int:
    params = model.load_params(os.environ.get("MASTERY_PARAMS_PATH") or None)
    configured = os.environ.get("MASTERY_STATE_EPOCH", "")
    print(f"provider: {os.environ.get('MASTERY_PROVIDER', 'fixture')}")
    print(f"model: {params.name} / {params.version}")
    print(f"configured epoch: {configured or 'unset'}")
    print(f"state file: {args.path}")
    conn = _open_existing(Path(args.path))
    try:
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        _print_summary(summary(conn, store.state_key(params)), configured)
    finally:
        conn.close()
    print(f"integrity: {integrity}")
    return 0 if integrity == "ok" else 1


def cmd_backup(args) -> int:
    out = Path(args.out)
    if out.exists():
        print(f"refused: {out} already exists", file=sys.stderr)
        return 2
    out.parent.mkdir(parents=True, exist_ok=True)
    source = _open_existing(Path(args.path))
    target = sqlite3.connect(str(out))
    try:
        source.backup(target)
        target.execute("PRAGMA journal_mode=DELETE")  # one self-contained file, no -wal/-shm beside it
        integrity = target.execute("PRAGMA integrity_check").fetchone()[0]
        epochs = summary(target, store.state_key(model.load_params(os.environ.get("MASTERY_PARAMS_PATH") or None)))
    finally:
        target.close()
        source.close()
    if integrity != "ok":
        out.unlink()
        print(f"backup failed the integrity check ({integrity}); nothing kept", file=sys.stderr)
        return 1
    print(f"backup written: {out}")
    _print_summary(epochs, os.environ.get("MASTERY_STATE_EPOCH", ""))
    return 0


def cmd_purge_epochs(args) -> int:
    configured = os.environ.get("MASTERY_STATE_EPOCH", "")
    if not re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", args.keep):
        print("refused: --keep must be a lower-case canonical UUID", file=sys.stderr)
        return 2
    if args.keep != configured:
        print("refused: --keep must equal MASTERY_STATE_EPOCH (the epoch the service runs)", file=sys.stderr)
        return 2
    if not args.yes:
        print("refused: add --yes to delete every other epoch (this cannot be undone)", file=sys.stderr)
        return 2
    path = Path(args.path)
    if not path.is_file():
        raise FileNotFoundError(f"no state file at {path}")
    conn = store.connect(path)
    try:
        purged = store.purge_epochs(conn, args.keep)
        conn.execute("VACUUM")
    finally:
        conn.close()
    if not purged:
        print("nothing to purge: only the configured epoch is stored")
    for epoch, (topics, events) in purged.items():
        print(f"purged epoch {epoch}: {topics} topics, {events} events")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.mastery.admin", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name, func in (("status", cmd_status), ("backup", cmd_backup), ("purge-epochs", cmd_purge_epochs)):
        cmd = sub.add_parser(name)
        cmd.add_argument("--path", default=os.environ.get("MASTERY_STATE_PATH", DEFAULT_PATH))
        if name == "backup":
            cmd.add_argument("--out", required=True, help="new file; an existing file is never overwritten")
        if name == "purge-epochs":
            cmd.add_argument("--keep", required=True, help="the configured MASTERY_STATE_EPOCH; every other epoch goes")
            cmd.add_argument("--yes", action="store_true", help="confirm the deletion")
        cmd.set_defaults(func=func)
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except FileNotFoundError as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
