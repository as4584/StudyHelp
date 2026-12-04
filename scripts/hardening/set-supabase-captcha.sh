#!/usr/bin/env bash
# Turns on Supabase Auth captcha (Cloudflare Turnstile) SAFELY.
#
#   1. Checks the Turnstile secret with Cloudflare first; refuses a bad or test secret.
#   2. Applies the setting through the Supabase Management API.
#   3. Probes the live auth endpoint with a made-up user and a bad token.
#   4. If the probe shows a misconfiguration (e.g. invalid-input-secret) or Supabase can't be
#      reached, switches captcha back OFF automatically and exits non-zero. A bad secret would
#      otherwise lock every user out of signing in.
#
# Usage: scripts/hardening/set-supabase-captcha.sh [--dry-run]
# Env (secrets are read from the environment ONLY, never from arguments):
#   SUPABASE_ACCESS_TOKEN   personal access token for the Management API
#   TURNSTILE_SECRET_KEY    the Secret key of the Turnstile widget whose site key the web app ships
# Optional: SUPABASE_PROJECT_REF (default yofnnebtdkvsdswuueom), SUPABASE_ANON_KEY (public; found
#   from the live web bundle when unset), SUPABASE_API (default https://api.supabase.com/v1).
# Exit codes: 0 enforced and verified | 1 not verified / rolled back | 2 refused before changing anything.
#
# Deploy the web build that sends captchaToken on sign-in BEFORE running this for real.
set -euo pipefail
cd "$(dirname "$0")/../.."
# shellcheck source=lib.sh
. scripts/hardening/lib.sh

DRY=0
for a in "$@"; do
  case "$a" in
    --dry-run) DRY=1 ;;
    -h|--help) sed -n '2,20p' "$0"; exit 0 ;;
    *) echo "unknown argument: $a" >&2; exit 3 ;;
  esac
done

need curl
REF="${SUPABASE_PROJECT_REF:-yofnnebtdkvsdswuueom}"
API="${SUPABASE_API:-https://api.supabase.com/v1}"
SITEVERIFY="https://challenges.cloudflare.com/turnstile/v0/siteverify"
export SUPABASE_URL="${SUPABASE_URL:-https://${REF}.supabase.co}"

TMP="$(mktemp -d)"
chmod 700 "$TMP"
trap 'rm -rf "$TMP"' EXIT

[ "$DRY" -eq 1 ] && echo "(dry run: nothing will be changed)"
echo "Project: $REF"

have_secret=0
if [ -n "${TURNSTILE_SECRET_KEY:-}" ]; then have_secret=1; fi
have_token=0
if [ -n "${SUPABASE_ACCESS_TOKEN:-}" ]; then have_token=1; fi

if [ "$DRY" -eq 0 ]; then
  if [ "$have_secret" -eq 0 ] || [ "$have_token" -eq 0 ]; then
    echo "REFUSED: set SUPABASE_ACCESS_TOKEN and TURNSTILE_SECRET_KEY in the environment (see scripts/hardening/README.md)." >&2
    exit 2
  fi
fi

# ---- 1. Verify the Turnstile secret with Cloudflare, before touching Supabase ----------------
if [ "$have_secret" -eq 1 ]; then
  if ! grep -qE '^[A-Za-z0-9_-]{20,}$' <<<"$TURNSTILE_SECRET_KEY"; then
    echo "REFUSED: TURNSTILE_SECRET_KEY does not look like a Turnstile secret (expected letters, digits, - and _)." >&2
    exit 2
  fi
  if grep -qE '^[123]x0{10,}' <<<"$TURNSTILE_SECRET_KEY"; then
    echo "REFUSED: that is one of Cloudflare's public TEST secrets; it would protect nothing in production." >&2
    exit 2
  fi
  ( umask 077; printf 'secret=%s&response=XXXX.DUMMY.TOKEN.XXXX' "$TURNSTILE_SECRET_KEY" > "$TMP/cf.data" )
  cf="$(curl -sS --max-time 20 -X POST --data @"$TMP/cf.data" "$SITEVERIFY" 2>/dev/null || true)"
  codes="$(printf '%s' "$cf" | grep -o '"error-codes":\[[^]]*\]' || true)"
  if [ -z "$cf" ]; then
    echo "REFUSED: could not reach Cloudflare to verify the secret. Nothing was changed." >&2
    exit 2
  fi
  if grep -qE 'invalid-input-secret|missing-input-secret' <<<"$codes"; then
    echo "REFUSED: Cloudflare rejected the secret (${codes}). It is not the Secret key of a Turnstile widget." >&2
    echo "         Copy the widget's SECRET key (not the site key) and try again. Nothing was changed." >&2
    exit 2
  fi
  echo "Cloudflare accepts the secret (a dummy token is refused, as it should be)."
else
  echo "TURNSTILE_SECRET_KEY not set: skipping the Cloudflare check (dry run only)."
fi

# ---- helpers for the Management API (token goes through a private file, never argv) ----------
if [ "$have_token" -eq 1 ]; then
  ( umask 077; printf 'header = "Authorization: Bearer %s"\nheader = "Content-Type: application/json"\n' "$SUPABASE_ACCESS_TOKEN" > "$TMP/sb.cfg" )
fi

# sb_patch  (body file path)  -> prints the HTTP status
sb_patch() {
  curl -sS --max-time 30 -K "$TMP/sb.cfg" -X PATCH --data @"$1" -o "$TMP/out" -w '%{http_code}' \
    "$API/projects/$REF/config/auth" 2>/dev/null || echo 000
}

captcha_state() {
  curl -sS --max-time 30 -K "$TMP/sb.cfg" "$API/projects/$REF/config/auth" 2>/dev/null \
    | grep -o '"security_captcha_enabled":[a-z]*' | head -n1 | cut -d: -f2 || true
}

rollback() {
  echo "ROLLING BACK: switching captcha OFF so nobody is locked out." >&2
  printf '{"security_captcha_enabled":false}' > "$TMP/off.json"
  local code; code="$(sb_patch "$TMP/off.json")"
  case "$code" in
    2??) echo "Rollback applied (HTTP $code)." >&2 ;;
    *) echo "ROLLBACK FAILED (HTTP $code). Switch it off by hand NOW: Supabase > Authentication > Attack Protection." >&2 ;;
  esac
}

# ---- dry run ends here -------------------------------------------------------------------------
if [ "$DRY" -eq 1 ]; then
  echo "Would: PATCH $API/projects/$REF/config/auth with captcha enabled, provider turnstile, secret from env"
  echo "Would: probe $SUPABASE_URL/auth/v1/token with a made-up user and a bad token"
  echo "Would: roll captcha back OFF if the probe shows a misconfiguration"
  if [ "$have_token" -eq 1 ]; then echo "Current captcha_enabled: $(captcha_state)"; fi
  exit 0
fi

# ---- 2. Apply -------------------------------------------------------------------------------------
before="$(captcha_state)"
echo "Captcha currently enabled: ${before:-unknown}"
( umask 077; printf '{"security_captcha_enabled":true,"security_captcha_provider":"turnstile","security_captcha_secret":"%s"}' "$TURNSTILE_SECRET_KEY" > "$TMP/on.json" )
code="$(sb_patch "$TMP/on.json")"
case "$code" in
  2??) echo "Applied (HTTP $code)." ;;
  *) echo "FAILED to apply (HTTP $code). Nothing is known to have changed; check the access token." >&2; exit 1 ;;
esac

# ---- 3. Prove it works, or undo it ----------------------------------------------------------------
if ! discover_supabase; then
  echo "Could not find the public Supabase key to probe with." >&2
  rollback
  exit 1
fi

tries=0
while [ "$tries" -lt 4 ]; do
  tries=$((tries + 1))
  sleep 5
  captcha_probe
  echo "Probe $tries: $PROBE_STATE ${PROBE_DETAIL:+[$PROBE_DETAIL]}"
  case "$PROBE_STATE" in
    enforced)
      echo "OK: captcha is enforced and the secret is accepted."
      echo "Now sign in, sign up and reset a password on the live site to confirm the real flows."
      exit 0
      ;;
    misconfigured)
      echo "FAILED: Supabase reports a captcha misconfiguration, so sign-in would be refused for everyone." >&2
      rollback
      exit 1
      ;;
    *) ;; # off (not propagated yet) or unreachable: retry
  esac
done

echo "NOT VERIFIED: after $tries probes the endpoint was '$PROBE_STATE', so I cannot prove it works." >&2
rollback
exit 1
