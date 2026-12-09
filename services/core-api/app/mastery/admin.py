"""Mastery operator commands: explicit, single-target, never automatic (no HTTP endpoint).

retry_stream() puts a blocked (or paused) stream back to ready with its SAME batch: the
failed events become batched again, the failure and claim counters of the batch restart,
and the stream records who did it and when (operator_retry_count, last_operator_retry_at,
last_operator_actor_id). It does not help a batch built for another state epoch: an epoch
transition needs the reconciliation procedure in docs/ai-mastery-integration.md.

clear_model_block() returns mastery_model_state from 'incompatible' to 'unknown', so the
next capability probe decides again. It does not reset any learner state: after an
ai_state_mismatch or a state epoch mismatch the remote state must be reconciled first (same
document). Given the process's pins it also refuses while CE's stored mastery state (scores,
open batches, the last compatible probe) was built under another state epoch or pseudonym key:
clearing must never let delivery resume over an unreconciled rotation.

Both write a log line with the actor and fixed codes only.

Command line, inside a core-api or worker container (docs/ai-mastery-integration.md, "Operations"):

    python -m app.mastery.admin status --database NAME
    python -m app.mastery.admin probe
    python -m app.mastery.admin clear-model-block --database NAME --actor-email EMAIL \
        --expect-reason REASON --reason CODE
    python -m app.mastery.admin retry-stream --database NAME --actor-email EMAIL \
        --user-id UUID --course-id UUID --reason CODE
    python -m app.mastery.admin replay --database NAME --actor-email EMAIL --epoch UUID \
        --reason CODE --max-events N [--dry-run]

`replay` is the M10 reconciliation's CE step (decision 0005, R2 step 4; app/mastery/replay.py): it rebuilds the
outbox for a NEW state epoch as a new generation, for every learner still enrolled. Run it only with dispatch
stopped (it refuses while a stream is delivering); then pin the same epoch in every CE service (R2 step 5).

The database target passes the same checks as the other operator commands (DATABASE_URL,
migration safety rules, --database must repeat its name, the schema revision this code
requires). The actor must be an active admin (checked in the same transaction as the change).
`status` and `probe` change nothing: `probe` never records its result, because an incompatible
result would block the model. The commands refuse what cannot help: clearing or retrying after
lost AI state (ai_state_mismatch), an AI service that reports another state epoch
(epoch_mismatch, response_state_epoch_mismatch) or a batch of another epoch (epoch_changed).
`clear-model-block` needs the complete pins in the process (as worker-mastery has them) and
refuses while they differ from the epoch or key CE's stored state was built with. Output and logs
carry fixed codes and counts only: no key, token, e-mail, user or course id, or pseudonym.
"""

from __future__ import annotations

import argparse
import logging
import os
import re
import sys
import uuid
from collections.abc import Collection, Mapping

from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from ..config import Settings
from ..database_compatibility import IncompatibleDatabase, check_database_compatibility
from ..ingestion.admin import AdminError, guarded_session_factory
from ..migration_safety import UnsafeMigrationTarget
from .client import AiMasteryClient
from .delivery import current_generation
from .pins import CANONICAL_UUID, Pins, pins_of

log = logging.getLogger(__name__)

REASON = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
# Codes an operator command cannot fix (docs/ai-mastery-integration.md, "Reconciliation").
NOT_RECOVERABLE = {
    "ai_state_mismatch": "the AI service lost learner state; follow the reconciliation procedure "
    "(development/demo: rebuild the disposable stack with a new epoch)",
    "epoch_changed": "the batch was built for another state epoch; follow the reconciliation procedure",
    "epoch_mismatch": "the AI service reports another state epoch than CE's pin: its learner state for the pinned "
    "epoch is not confirmed; follow the reconciliation procedure (development/demo: rebuild the disposable stack "
    "with a new epoch)",
    "response_state_epoch_mismatch": "the AI service answered for another state epoch: follow the reconciliation "
    "procedure (development/demo: rebuild the disposable stack with a new epoch)",
}

# CE state built under another epoch or pseudonym key than the given pins: delivered scores, an open batch,
# or the identity the last compatible probe recorded. NULLs (no model output yet) never conflict. Scores received
# before the last M10 replay are superseded, not a conflict, when that replay was made for the pinned epoch; a
# replay made for another epoch than the pins is itself a conflict.
_LAST_REPLAY = "(SELECT epoch, created_at FROM mastery_replays ORDER BY generation DESC LIMIT 1)"
_STORED_UNDER_OTHER_PINS = text(
    "SELECT EXISTS (SELECT 1 FROM mastery_model_state WHERE id = 1 AND (state_epoch <> :e OR pseudonym_key_id <> :k)) "
    "OR EXISTS (SELECT 1 FROM mastery_scores m WHERE (m.model_epoch <> :e OR m.pseudonym_key_id <> :k) "
    f"AND NOT EXISTS (SELECT 1 FROM {_LAST_REPLAY} r WHERE r.epoch = :e AND m.received_at <= r.created_at)) "
    "OR EXISTS (SELECT 1 FROM mastery_streams WHERE batch_epoch <> :e) "
    f"OR EXISTS (SELECT 1 FROM {_LAST_REPLAY} r WHERE r.epoch <> :e)"
)


def _actor_is_admin(session: Session, actor_id: uuid.UUID) -> bool:
    return (
        session.execute(
            text("SELECT 1 FROM users WHERE id = :a AND role = 'admin' AND status = 'active' FOR SHARE"), {"a": actor_id}
        ).first()
        is not None
    )


def retry_stream(
    session_factory: sessionmaker[Session], user_id: uuid.UUID, course_id: uuid.UUID, actor_id: uuid.UUID, reason: str,
    *, refuse_error_codes: Collection[str] = (),
) -> str:
    """Returns "retried", "not_blocked", "unknown_stream", "not_allowed" or (for a stream whose
    last_error_code is in `refuse_error_codes`, decided under the stream lock) "not_retryable"."""
    if not REASON.match(reason):
        raise ValueError("reason must be a short lower-case code")
    with session_factory() as session:
        if not _actor_is_admin(session, actor_id):
            session.rollback()
            return "not_allowed"
        row = session.execute(
            text(
                "SELECT state, batch_id, last_error_code FROM mastery_streams "
                "WHERE user_id = :u AND course_id = :c FOR NO KEY UPDATE"
            ),
            {"u": user_id, "c": course_id},
        ).one_or_none()
        if row is None:
            session.rollback()
            return "unknown_stream"
        if row.state not in ("blocked", "paused"):
            session.rollback()
            return "not_blocked"
        if row.last_error_code in refuse_error_codes:
            session.rollback()
            return "not_retryable"
        if row.batch_id is not None:
            session.execute(
                text("UPDATE mastery_outbox SET status = 'batched' WHERE batch_id = :b AND status = 'failed'"),
                {"b": row.batch_id},
            )
        session.execute(
            text(
                "UPDATE mastery_streams SET state = 'ready', failure_count = 0, "
                "batch_claims = 0, last_error_code = NULL, "
                "next_attempt_at = now(), last_dispatched_at = NULL, operator_retry_count = operator_retry_count + 1, "
                "last_operator_retry_at = now(), last_operator_actor_id = :a, updated_at = now() "
                "WHERE user_id = :u AND course_id = :c"
            ),
            {"u": user_id, "c": course_id, "a": actor_id},
        )
        session.commit()
    log.warning("mastery_operator_retry actor_id=%s batch_id=%s reason=%s", actor_id, row.batch_id, reason)
    return "retried"


def clear_model_block(
    session_factory: sessionmaker[Session], actor_id: uuid.UUID, reason: str, *, expected_reason: str | None = None,
    pins: Pins | None = None,
) -> str:
    """Returns "cleared", "not_blocked" or "not_allowed"; with `expected_reason` (compare-and-set: the
    block is cleared only if it is still for that reason) also "reason_mismatch"; with `pins` also
    "pin_conflict" (CE's stored state was built under another epoch or key: nothing changed)."""
    if not REASON.match(reason) or (expected_reason is not None and not REASON.match(expected_reason)):
        raise ValueError("reason must be a short lower-case code")
    only_if = "" if expected_reason is None else " AND reason = :expected"
    with session_factory() as session:
        if not _actor_is_admin(session, actor_id):
            session.rollback()
            return "not_allowed"
        # The model row lock keeps delivery from completing (it reads the row FOR SHARE) while this checks.
        session.execute(text("SELECT 1 FROM mastery_model_state WHERE id = 1 FOR UPDATE"))
        if pins is not None and session.execute(
            _STORED_UNDER_OTHER_PINS, {"e": pins.state_epoch, "k": pins.key_id}
        ).scalar_one():
            session.rollback()
            return "pin_conflict"
        changed = session.execute(
            text(
                "UPDATE mastery_model_state SET status = 'unknown', reason = NULL, protocol = NULL, service = NULL, "
                "model_name = NULL, model_version = NULL, state_epoch = NULL, pseudonym_key_id = NULL, "
                "probe_started_at = clock_timestamp(), probed_at = NULL, updated_at = now() "
                f"WHERE id = 1 AND status = 'incompatible'{only_if}"
            ),
            {} if expected_reason is None else {"expected": expected_reason},
        ).rowcount
        status = None
        if not changed:
            status = session.execute(text("SELECT status FROM mastery_model_state WHERE id = 1")).scalar_one()
        session.commit()
    if not changed:
        return "reason_mismatch" if status == "incompatible" else "not_blocked"
    log.warning(
        "mastery_operator_model_unblocked actor_id=%s reason=%s previous=%s", actor_id, reason, expected_reason or "-"
    )
    return "cleared"


# --- command line -------------------------------------------------------------------------------------------


def _code(option: str, value: str) -> str:
    if not REASON.match(value):
        raise AdminError(f"{option} must be a short lower-case code ({REASON.pattern})")
    return value


def _settings() -> Settings:
    try:
        return Settings()
    except ValidationError as exc:  # hide_input_in_errors: no value is shown
        raise AdminError(f"invalid configuration in this process: {exc.error_count()} setting(s) refused") from None


def _guarded(database: str, environ: Mapping[str, str]):
    factory, engine, target = guarded_session_factory(database, environ)
    try:
        with factory() as session:
            check_database_compatibility(session.connection())
            session.rollback()
    except IncompatibleDatabase as exc:
        engine.dispose()
        raise AdminError(f"{target}: {exc}") from None
    except BaseException:
        engine.dispose()
        raise
    return factory, engine, target


def _actor_id(factory: sessionmaker[Session], email: str) -> uuid.UUID | None:
    """The user the e-mail names; whether it may act is decided inside the operation's transaction."""
    with factory() as session:
        actor = session.execute(text("SELECT id FROM users WHERE email = :e"), {"e": email}).scalar_one_or_none()
        session.rollback()
    return actor


def cmd_status(args, environ: Mapping[str, str]) -> int:
    settings = _settings()
    factory, engine, target = _guarded(args.database, environ)
    try:
        with factory() as session:
            session.execute(text("SET TRANSACTION READ ONLY"))
            model = session.execute(
                text(
                    "SELECT status, reason, model_name, model_version, state_epoch, probed_at, "
                    "floor(extract(epoch FROM clock_timestamp() - updated_at))::int AS age_seconds "
                    "FROM mastery_model_state WHERE id = 1"
                )
            ).one()
            streams = session.execute(
                text(
                    "SELECT state, coalesce(last_error_code, '-') AS code, count(*) AS n FROM mastery_streams "
                    "GROUP BY 1, 2 ORDER BY 1, 2"
                )
            ).all()
            generation, replayed_epoch = current_generation(session)
            outbox = session.execute(
                text("SELECT status, count(*) AS n FROM mastery_outbox WHERE generation = :g GROUP BY 1 ORDER BY 1"),
                {"g": generation},
            ).all()
            older = session.execute(
                text("SELECT count(*) FROM mastery_outbox WHERE generation <> :g"), {"g": generation}
            ).scalar_one()
            session.rollback()
    finally:
        engine.dispose()
    line = f"model: {model.status}"
    if model.reason:
        line += f" ({model.reason})"
    if model.model_name:
        line += f", {model.model_name}/{model.model_version}, epoch {model.state_epoch}"
    print(f"{target} mastery status")
    print(f"{line}; last change {model.age_seconds} s ago")
    pins = pins_of(settings)
    if pins is None:
        print("pins in this process: incomplete (nothing is sent or shown)")
    else:
        print(f"pins in this process: {pins.model_name}/{pins.model_version}, epoch {pins.state_epoch}, "
              f"namespace {pins.namespace}, key set")  # fmt: skip
    print(f"delivery in this process: {'enabled' if settings.mastery_delivery_enabled else 'disabled'}")
    print("streams: " + (", ".join(f"{r.state} {r.n}" + ("" if r.code == "-" else f" ({r.code})") for r in streams)
                         or "none"))  # fmt: skip
    if replayed_epoch is None:
        print("outbox generation 0 (no M10 replay)")
    else:
        print(f"outbox generation {generation}: replayed for epoch {replayed_epoch}"
              + ("" if pins is None or pins.state_epoch == replayed_epoch else "; NOT the pinned epoch"))  # fmt: skip
    print("outbox: " + (", ".join(f"{r.status} {r.n}" for r in outbox) or "empty")
          + (f"; earlier generations {older} rows (kept, never delivered again)" if older else ""))  # fmt: skip
    return 0


def cmd_probe(args, environ: Mapping[str, str]) -> int:
    settings = _settings()
    pins = pins_of(settings)
    if pins is None:
        raise AdminError("the MASTERY_* pins are incomplete in this process; nothing to probe")
    client = AiMasteryClient(settings)
    if not client.configured:
        raise AdminError("AI_SERVICE_TOKEN is not set (>= 32 characters) in this process")
    result = client.probe_sync(pins)
    print(
        f"probe: {result.status}" + (f" ({result.reason})" if result.reason else "")
        + f"; pinned {pins.model_name}/{pins.model_version}, epoch {pins.state_epoch}; nothing recorded"
    )  # fmt: skip
    return 0 if result.status == "compatible" else 2


def cmd_clear_model_block(args, environ: Mapping[str, str]) -> int:
    expected, reason = _code("--expect-reason", args.expect_reason), _code("--reason", args.reason)
    if expected in NOT_RECOVERABLE:
        raise AdminError(f"refused: {expected}: {NOT_RECOVERABLE[expected]}; nothing was changed")
    pins = pins_of(_settings())
    if pins is None:
        raise AdminError("the mastery pins in this process are incomplete: set all five MASTERY_* pins as "
                         "worker-mastery has them; nothing was changed")  # fmt: skip
    factory, engine, target = _guarded(args.database, environ)
    try:
        actor = _actor_id(factory, args.actor_email)
        outcome = "not_allowed" if actor is None else clear_model_block(
            factory, actor, reason, expected_reason=expected, pins=pins
        )  # fmt: skip
    finally:
        engine.dispose()
    messages = {
        "cleared": "cleared: the next capability probe decides again. Worker probe results are cached for "
        "MASTERY_CAPABILITIES_CACHE_SECONDS; if the old reason returns, wait that long (or recreate worker-mastery) "
        "and clear again",
        "not_blocked": "not blocked: nothing to clear",
        "reason_mismatch": f"refused: the model is not blocked for {expected} (run status); nothing was changed",
        "not_allowed": "refused: --actor-email must name an active admin; nothing was changed",
        "pin_conflict": "refused: CE's stored mastery state was built under another state epoch or pseudonym key "
        "than this process's pins (an unreconciled rotation); follow the reconciliation procedure; nothing was "
        "changed",
    }
    print(f"{target}: {messages[outcome]}", file=sys.stdout if outcome in ("cleared", "not_blocked") else sys.stderr)
    return 0 if outcome in ("cleared", "not_blocked") else 1


def cmd_retry_stream(args, environ: Mapping[str, str]) -> int:
    reason = _code("--reason", args.reason)
    factory, engine, target = _guarded(args.database, environ)
    try:
        actor = _actor_id(factory, args.actor_email)
        outcome = "not_allowed" if actor is None else retry_stream(
            factory, args.user_id, args.course_id, actor, reason, refuse_error_codes=NOT_RECOVERABLE
        )  # fmt: skip
    finally:
        engine.dispose()
    messages = {
        "retried": "retried: the stream is ready again with its same batch",
        "not_blocked": "not blocked or paused: nothing to retry",
        "not_retryable": "refused: the stream's last error cannot be fixed by a retry; follow the reconciliation "
        "procedure (run status); nothing was changed",
        "unknown_stream": "refused: no mastery stream for that student and course; nothing was changed",
        "not_allowed": "refused: --actor-email must name an active admin; nothing was changed",
    }
    print(f"{target}: {messages[outcome]}", file=sys.stdout if outcome in ("retried", "not_blocked") else sys.stderr)
    return 0 if outcome in ("retried", "not_blocked") else 1


def cmd_replay(args, environ: Mapping[str, str]) -> int:
    from .replay import replay

    reason = _code("--reason", args.reason)
    if not CANONICAL_UUID.match(args.epoch):
        raise AdminError("--epoch must be a lower-case canonical UUID, as MASTERY_STATE_EPOCH will be")
    if args.max_events < 1:
        raise AdminError("--max-events must be at least 1")
    factory, engine, target = _guarded(args.database, environ)
    try:
        actor = _actor_id(factory, args.actor_email)
        result = replay(factory, uuid.UUID(args.epoch), actor, reason, max_events=args.max_events,
                        dry_run=args.dry_run) if actor is not None else None  # fmt: skip
    finally:
        engine.dispose()
    outcome = "not_allowed" if result is None else result.outcome
    counts = "" if result is None else (
        f"generation {result.generation}: {result.events} events for {result.streams} enrolled learner streams, "
        f"{result.skipped_streams} streams skipped (learner left the course)"
    )  # fmt: skip
    messages = {
        "replayed": f"replayed, {counts}. Next (decision 0005, R2 step 5): pin MASTERY_STATE_EPOCH to this epoch in "
        "every CE service, recreate them, probe, then enable dispatch",
        "dry_run": f"dry run, nothing changed: would replay {counts}",
        "not_allowed": "refused: --actor-email must name an active admin; nothing was changed",
        "epoch_used": "refused: this epoch was used before (a replay, a prediction, a batch or a probe); generate a "
        "new one; nothing was changed",
        "delivering": "refused: a stream is delivering; stop dispatch first (MASTERY_DELIVERY_ENABLED=false on "
        "worker-maintenance and worker-mastery) and wait; nothing was changed",
        "too_many_events": f"refused: more events than --max-events ({counts}); nothing was changed",
    }
    ok = outcome in ("replayed", "dry_run")
    print(f"{target}: {messages[outcome]}", file=sys.stdout if ok else sys.stderr)
    return 0 if ok else 1


def main(argv: list[str] | None = None, environ: Mapping[str, str] = os.environ) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.mastery.admin")
    sub = parser.add_subparsers(dest="command", required=True)

    def command(name: str, help_text: str, *, database: bool = True, actor: bool = False):
        p = sub.add_parser(name, help=help_text)
        if database:
            p.add_argument("--database", required=True, help="the database name DATABASE_URL must point to")
        if actor:
            p.add_argument("--actor-email", required=True, help="e-mail of the active admin taking responsibility")
        return p

    command("status", "model state, configured pins (never the key) and stream/outbox counts; read-only")
    command("probe", "probe the AI service with this process's pins; prints the result, records nothing", database=False)
    clear = command("clear-model-block", "return an incompatible model to unknown (compare-and-set)", actor=True)
    clear.add_argument("--expect-reason", required=True, help="the block's current reason, as status shows it")
    clear.add_argument("--reason", required=True, help="short lower-case code for this action, e.g. pins_fixed")
    retry = command("retry-stream", "put ONE blocked or paused stream back to ready with its batch", actor=True)
    retry.add_argument("--user-id", required=True, type=uuid.UUID)
    retry.add_argument("--course-id", required=True, type=uuid.UUID)
    retry.add_argument("--reason", required=True, help="short lower-case code for this action, e.g. upstream_fixed")
    rebuild = command("replay", "M10: rebuild the outbox for a NEW state epoch (dispatch must be stopped)", actor=True)
    rebuild.add_argument("--epoch", required=True, help="the new MASTERY_STATE_EPOCH (lower-case UUID)")
    rebuild.add_argument("--reason", required=True, help="short lower-case code for this action, e.g. ai_state_lost")
    rebuild.add_argument("--max-events", required=True, type=int, help="refuse if more events would be replayed")
    rebuild.add_argument("--dry-run", action="store_true", help="check and count only; change nothing")
    args = parser.parse_args(argv)
    handlers = {"status": cmd_status, "probe": cmd_probe, "clear-model-block": cmd_clear_model_block,
                "retry-stream": cmd_retry_stream, "replay": cmd_replay}  # fmt: skip
    try:
        return handlers[args.command](args, environ)
    except (AdminError, UnsafeMigrationTarget) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
