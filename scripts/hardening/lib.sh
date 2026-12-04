#!/usr/bin/env bash
# Shared helpers for scripts/hardening/*. Sourced, never executed.
# Rules: never print a secret; secrets come from env vars only, never from argv.

PASSES=0
WARNS=0
FAILS=0

pass() { printf 'PASS  %s\n' "$*"; PASSES=$((PASSES + 1)); }
warn() { printf 'WARN  %s\n' "$*"; WARNS=$((WARNS + 1)); }
fail() { printf 'FAIL  %s\n' "$*"; FAILS=$((FAILS + 1)); }
info() { printf '      %s\n' "$*"; }

need() {
  command -v "$1" >/dev/null 2>&1 || { echo "missing required tool: $1" >&2; exit 3; }
}

# Print the tally and exit 0 (all pass) / 1 (warnings) / 2 (failures).
summary() {
  printf 'SUMMARY: %d fail, %d warn, %d pass\n' "$FAILS" "$WARNS" "$PASSES"
  if [ "$FAILS" -gt 0 ]; then exit 2; fi
  if [ "$WARNS" -gt 0 ]; then exit 1; fi
  exit 0
}

# gh api that never aborts the script; empty output on error.
gh_get() { gh api "$@" 2>/dev/null || true; }

# Sets SB_URL and SB_KEY (both public values). From SUPABASE_URL / SUPABASE_ANON_KEY if set,
# otherwise read from the live web bundle, which ships them to every browser anyway.
discover_supabase() {
  SB_URL="${SUPABASE_URL:-}"
  SB_KEY="${SUPABASE_ANON_KEY:-}"
  if [ -n "$SB_URL" ] && [ -n "$SB_KEY" ]; then return 0; fi
  local site="${WEB_URL:-https://studyhelp-web.vercel.app}" page chunks c body
  page="$(curl -fsS --max-time 20 "$site/login" 2>/dev/null || true)"
  chunks="$(printf '%s' "$page" | grep -o '/_next/static/[^"\\]*\.js' | sort -u || true)"
  for c in $chunks; do
    body="$(curl -fsS --max-time 20 "$site$c" 2>/dev/null || true)"
    if [ -z "$SB_URL" ]; then
      SB_URL="$(printf '%s' "$body" | grep -o 'https://[a-z0-9]\{20\}\.supabase\.co' | head -n1 || true)"
    fi
    if [ -z "$SB_KEY" ]; then
      SB_KEY="$(printf '%s' "$body" | grep -oE 'eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}|sb_publishable_[A-Za-z0-9_-]+' | head -n1 || true)"
    fi
    if [ -n "$SB_URL" ] && [ -n "$SB_KEY" ]; then break; fi
  done
  [ -n "$SB_URL" ] && [ -n "$SB_KEY" ]
}

# One password grant for a made-up user with a bad captcha token. Creates nothing.
# Sets PROBE_STATE (enforced | misconfigured | off | unreachable) and PROBE_DETAIL.
# Call it directly, not inside $(...), so the globals survive.
# shellcheck disable=SC2034  # PROBE_STATE / PROBE_DETAIL are read by the scripts that source this
captcha_probe() {
  local body rnd
  rnd="$(date +%s)${RANDOM}"
  body="$(curl -sS --max-time 20 -X POST "$SB_URL/auth/v1/token?grant_type=password" \
    -H "apikey: $SB_KEY" -H 'Content-Type: application/json' \
    -d "{\"email\":\"hardening-probe-${rnd}@example.invalid\",\"password\":\"probe-not-a-real-password\",\"gotrue_meta_security\":{\"captcha_token\":\"probe-invalid-token\"}}" \
    2>/dev/null || true)"
  PROBE_DETAIL="$(printf '%s' "$body" | grep -oE '"(msg|error_description)":"[^"]{0,140}"' | head -n1 || true)"
  if [ -z "$body" ]; then
    PROBE_STATE=unreachable
  elif grep -qiE 'invalid-input-secret|missing-input-secret|bad-request|internal-error' <<<"$body"; then
    PROBE_STATE=misconfigured
  elif grep -qi 'captcha' <<<"$body"; then
    PROBE_STATE=enforced
  else
    PROBE_STATE=off
  fi
}
