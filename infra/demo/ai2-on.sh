#!/usr/bin/env bash
# Switch AI-2 on in a LOCAL, DISPOSABLE demo stack (issue #66): the trained mastery model, the recommendation
# ranker and, on a real AI-1 image, topic extraction. It runs docs/backend-handoff.md §4 steps 2, 3 and 7 in order.
#
#   bash infra/demo/ai2-on.sh           # fill in .env, recreate, check, then turn delivery on
#   bash infra/demo/ai2-on.sh --check   # read-only: the checks only; changes no file and no container
#
# Never on the shared dev database or any shared deployment: once delivery is on, learner state is written, and
# the overlay accepts PROPOSED protocols. Run it from a checkout whose stack is already up (§2).
#
# .env (untracked) is changed as follows, and no value is ever printed:
#   - MASTERY_PROVIDER, RECOMMENDATIONS_PROVIDER = real; the pins MASTERY_MODEL_NAME = studygraph-bkt and
#     MASTERY_MODEL_VERSION = 1.0.1-assist09.
#   - MASTERY_STATE_EPOCH, MASTERY_PSEUDONYM_NAMESPACE, MASTERY_PSEUDONYM_KEY are generated only when missing. An
#     existing value is never replaced: a new epoch or key on a stack with learner state is a reconciliation
#     (decision 0005), not a switch.
#   - TOPICS_PROVIDER = real only when .env has AI1_REAL=1 and AI1_RETRIEVER_DATABASE_URL (the extractor reads
#     class chunks through AI-1's retriever login); otherwise topics stay off and the script says so.
#   - DEMO_MASTERY_DELIVERY, DEMO_AI_RECOMMENDATIONS (and DEMO_TOPIC_EXTRACTION) = true, only after the probe
#     reports `compatible`.
#
# Which stack: COMPOSE_FILE from the environment if set, else docker-compose.yml + the example overlay.
# AI_URL overrides the ai-service address (default http://127.0.0.1:8001), DB_NAME the database (studygraph).
# Exit status: 0 AI-2 is on (or every check passed with --check), 1 a check failed, 2 bad usage or no stack.

set -uo pipefail

MODEL_NAME="studygraph-bkt"
MODEL_VERSION="1.0.1-assist09"
UUID_RE='^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'

case "${1:-}" in
  "") CHECK_ONLY=0 ;;
  --check) CHECK_ONLY=1 ;;
  -h | --help) sed -n '2,25p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
  *) echo "usage: bash infra/demo/ai2-on.sh [--check]" >&2; exit 2 ;;
esac

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$HERE/../.." || exit 2
DB_NAME="${DB_NAME:-studygraph}"
ENV_FILE=".env"
if [ -n "${COMPOSE_FILE:-}" ]; then
  DC=(docker compose)
else
  DC=(docker compose -f docker-compose.yml -f infra/demo/compose.demo.example.yml)
  # Compose reads docker-compose.override.yml by itself only when no -f is given: keep the local override
  # (e.g. remapped loopback ports) when the services are recreated below.
  [ -f docker-compose.override.yml ] && DC+=(-f docker-compose.override.yml)
fi

say() { printf '%s\n' "$*"; }
fail() { printf 'FAIL  %s\n' "$*" >&2; exit 1; }

env_get() { # NAME -> the last value in .env, without quotes or a trailing CR; empty if unset
  [ -f "$ENV_FILE" ] || return 0
  local line
  line="$(grep -E "^[[:space:]]*$1=" "$ENV_FILE" | tail -n 1 | tr -d '\r')" || true
  line="${line#*=}"
  line="${line%\"}"; line="${line#\"}"; line="${line%\'}"; line="${line#\'}"
  printf '%s' "$line"
}

env_set() { # NAME VALUE: replace every NAME= line, or append one; never prints VALUE
  local tmp
  if grep -qE "^[[:space:]]*$1=" "$ENV_FILE"; then
    tmp="$(mktemp "${TMPDIR:-/tmp}/ai2-env.XXXXXX")" || exit 2
    awk -v k="$1" -v v="$2" '
      { line = $0; sub(/\r$/, "", line) }
      line ~ "^[[:space:]]*" k "=" { print k "=" v; next }
      { print }
    ' "$ENV_FILE" > "$tmp" && cat "$tmp" > "$ENV_FILE"
    rm -f "$tmp"
  else
    [ -s "$ENV_FILE" ] && [ -n "$(tail -c 1 "$ENV_FILE")" ] && printf '\n' >> "$ENV_FILE"
    printf '%s=%s\n' "$1" "$2" >> "$ENV_FILE"
  fi
}

set_value() { # NAME VALUE: set and report whether it changed
  local old
  old="$(env_get "$1")"
  if [ "$old" = "$2" ]; then
    say "ok    $1 already $2"
  else
    env_set "$1" "$2"
    say "set   $1=$2${old:+ (was $old)}"
  fi
}

keep_or_generate() { # NAME GENERATOR: a secret or per-deployment value; never replaced, never printed
  if [ -n "$(env_get "$1")" ]; then
    say "ok    $1 present (kept)"
  else
    env_set "$1" "$("$2")"
    say "set   $1 (generated)"
  fi
}

gen_epoch() {
  local h
  h="$(openssl rand -hex 16)" || exit 2
  # RFC 4122 version 4 layout, lower case, as MASTERY_STATE_EPOCH requires
  printf '%s-%s-4%s-%s%s-%s' "${h:0:8}" "${h:8:4}" "${h:13:3}" \
    "$(printf '%x' $(( (0x${h:16:1} & 3) | 8 )))" "${h:17:3}" "${h:20:12}"
}
gen_key() { openssl rand -hex 32; }
gen_namespace() { printf 'studygraph-demo-%s' "$(openssl rand -hex 4)"; }

wait_for_ai() { # prints the /health body once ai-service answers, or fails after ~3 minutes
  local body i
  for i in $(seq 1 90); do
    body="$(curl -fsS --max-time 3 "$AI_URL/health" 2>/dev/null)" && { printf '%s' "$body"; return 0; }
    sleep 2
  done
  return 1
}

profiles_of() { # HEALTH-JSON -> the real_profiles list as "a b c"
  printf '%s' "$1" | tr -d ' \n' | grep -o '"real_profiles":\[[^]]*\]' | sed 's/.*\[//; s/\]//; s/"//g; s/,/ /g'
}

# --- 0. preconditions --------------------------------------------------------------------------------------
command -v docker > /dev/null || { echo "docker is not on PATH" >&2; exit 2; }
command -v curl > /dev/null || { echo "curl is not on PATH" >&2; exit 2; }
[ -f "$ENV_FILE" ] || { echo "no .env in $(pwd): create it first (docs/backend-handoff.md §2)" >&2; exit 2; }
"${DC[@]}" ps --services --status running 2> /dev/null | grep -qx core-api \
  || { echo "the stack is not running (core-api is not up): start it first (§2)" >&2; exit 2; }
if [ -z "${AI_URL:-}" ]; then # the address ai-service is actually published on (an override may remap it)
  AI_PORT="$("${DC[@]}" port ai-service 8000 2> /dev/null | tr -d '\r' | head -n 1)"
  AI_URL="http://${AI_PORT:-127.0.0.1:8001}"
fi

TOPICS=0
if [ "$(env_get AI1_REAL)" = "1" ] && [ -n "$(env_get AI1_RETRIEVER_DATABASE_URL)" ]; then
  TOPICS=1
fi

# --- 1. .env -----------------------------------------------------------------------------------------------
if [ "$CHECK_ONLY" -eq 0 ]; then
  command -v openssl > /dev/null || { echo "openssl is not on PATH (needed to generate the epoch and key)" >&2; exit 2; }
  say "== .env"
  set_value MASTERY_PROVIDER real
  set_value RECOMMENDATIONS_PROVIDER real
  set_value MASTERY_MODEL_NAME "$MODEL_NAME"
  set_value MASTERY_MODEL_VERSION "$MODEL_VERSION"
  keep_or_generate MASTERY_STATE_EPOCH gen_epoch
  keep_or_generate MASTERY_PSEUDONYM_NAMESPACE gen_namespace
  keep_or_generate MASTERY_PSEUDONYM_KEY gen_key
  if [ "$TOPICS" -eq 1 ]; then
    set_value TOPICS_PROVIDER real
  else
    say "skip  TOPICS_PROVIDER: needs AI1_REAL=1 and AI1_RETRIEVER_DATABASE_URL in .env (real AI-1 first, §2)"
  fi
fi

EPOCH="$(env_get MASTERY_STATE_EPOCH)"
printf '%s' "$EPOCH" | grep -Eq "$UUID_RE" \
  || fail "MASTERY_STATE_EPOCH must be one lower-case UUID (it is $([ -n "$EPOCH" ] && echo malformed || echo unset))"
[ "${#EPOCH}" -eq 36 ] || fail "MASTERY_STATE_EPOCH must be one lower-case UUID"
KEY="$(env_get MASTERY_PSEUDONYM_KEY)"
[ "${#KEY}" -ge 32 ] || fail "MASTERY_PSEUDONYM_KEY must be at least 32 characters"
unset KEY

# --- 2. ai-service -----------------------------------------------------------------------------------------
say "== ai-service"
[ "$CHECK_ONLY" -eq 1 ] || "${DC[@]}" up -d ai-service || fail "could not recreate ai-service"
HEALTH="$(wait_for_ai)" || fail "ai-service did not answer $AI_URL/health (docker compose logs ai-service)"
PROFILES=" $(profiles_of "$HEALTH") "
say "real profiles:$PROFILES"
for p in mastery recommendations; do
  case "$PROFILES" in *" $p "*) ;; *) fail "ai-service does not serve the real $p profile" ;; esac
done
if [ "$TOPICS" -eq 1 ]; then
  case "$PROFILES" in *" topics "*) ;; *) fail "ai-service does not serve the real topics profile" ;; esac
fi
STATUS="$("${DC[@]}" exec -T ai-service python -m app.mastery.admin status 2>&1)"
printf '%s\n' "$STATUS" | sed 's/^/  /'
printf '%s' "$STATUS" | grep -q "model: $MODEL_NAME / $MODEL_VERSION" || fail "ai-service is not on $MODEL_NAME / $MODEL_VERSION"
printf '%s' "$STATUS" | grep -q "configured epoch: $EPOCH" || fail "ai-service runs another epoch than .env (recreate it)"
printf '%s' "$STATUS" | grep -q "integrity: ok" || fail "the AI state file failed its integrity check"

# --- 3. core-api pins and probe (delivery still off) -----------------------------------------------------
say "== core-api probe"
[ "$CHECK_ONLY" -eq 1 ] || "${DC[@]}" up -d core-api worker-mastery worker-maintenance || fail "could not recreate core-api and workers"
PROBE="$("${DC[@]}" exec -T core-api python -m app.mastery.admin probe 2>&1)"
PROBE_RC=$?
printf '%s\n' "$PROBE" | sed 's/^/  /'
[ "$PROBE_RC" -eq 0 ] || fail "the probe is not compatible: delivery stays off (docs/ai-mastery-integration.md)"

# --- 4. the late switches ----------------------------------------------------------------------------------
if [ "$CHECK_ONLY" -eq 1 ]; then
  for f in DEMO_MASTERY_DELIVERY DEMO_AI_RECOMMENDATIONS DEMO_TOPIC_EXTRACTION; do
    say "      $f=$(env_get "$f")"
  done
  say "PASS  checks passed; nothing was changed (--check)"
  exit 0
fi
say "== switches"
set_value DEMO_MASTERY_DELIVERY true
set_value DEMO_AI_RECOMMENDATIONS true
RECREATE=(core-api worker-maintenance worker-mastery)
if [ "$TOPICS" -eq 1 ]; then
  set_value DEMO_TOPIC_EXTRACTION true
  RECREATE+=(worker-index)
fi
"${DC[@]}" up -d "${RECREATE[@]}" || fail "could not recreate ${RECREATE[*]}"

# Status from worker-maintenance, which runs delivery: in core-api it would always say "delivery ... disabled".
STATUS="$("${DC[@]}" exec -T worker-maintenance python -m app.mastery.admin status --database "$DB_NAME" 2>&1)"
printf '%s\n' "$STATUS" | sed 's/^/  /'
if printf '%s' "$STATUS" | grep -q "incompatible"; then
  say "NOTE  an earlier probe blocked the model. Clear it once, as an admin (reason as status shows it):"
  say "      docker compose exec core-api python -m app.mastery.admin clear-model-block --database $DB_NAME \\"
  say "        --actor-email ADMIN_EMAIL --expect-reason REASON --reason pins_fixed"
fi
say "PASS  AI-2 is on: mastery ($MODEL_NAME/$MODEL_VERSION), recommendations$([ "$TOPICS" -eq 1 ] && echo ', topic extraction')"
say "      Predictions appear after a student's next quiz answers; topic maps after the next indexed lecture."
