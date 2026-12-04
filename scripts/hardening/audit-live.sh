#!/usr/bin/env bash
# READ-ONLY security posture report for StudyHelp: GitHub settings, live response headers,
# and whether Supabase Auth enforces captcha. Changes nothing, creates no users.
# Exit 0 = all pass, 1 = warnings, 2 = failures (3 = a required tool is missing).
#
# Overridable env: REPO, WEB_URL, API_URL, SUPABASE_URL, SUPABASE_ANON_KEY (the last two are
# public values and are read from the live web bundle when unset).
set -euo pipefail
cd "$(dirname "$0")/../.."
# shellcheck source=lib.sh
. scripts/hardening/lib.sh

need gh
need curl
REPO="${REPO:-as4584/StudyHelp}"
WEB_URL="${WEB_URL:-https://studyhelp-web.vercel.app}"
API_URL="${API_URL:-https://studyhelp-api.vercel.app/ready}"

echo "== GitHub: $REPO =="

code="$(gh api "repos/$REPO/vulnerability-alerts" -i 2>/dev/null | head -n1 | tr -d '\r' || true)"
case "$code" in
  *204*) pass "Dependabot alerts enabled" ;;
  *) fail "Dependabot alerts are OFF (run scripts/hardening/apply-github-hardening.sh)" ;;
esac

v="$(gh_get "repos/$REPO/automated-security-fixes" --jq '.enabled')"
if [ "$v" = "true" ]; then pass "Dependabot security updates enabled"; else fail "Dependabot security updates are OFF"; fi

v="$(gh_get "repos/$REPO/private-vulnerability-reporting" --jq '.enabled')"
if [ "$v" = "true" ]; then pass "Private vulnerability reporting enabled"; else warn "Private vulnerability reporting is OFF"; fi

v="$(gh_get "repos/$REPO" --jq '.security_and_analysis.secret_scanning.status')"
if [ "$v" = "enabled" ]; then pass "Secret scanning enabled"; else fail "Secret scanning is not enabled (status: ${v:-unknown})"; fi
v="$(gh_get "repos/$REPO" --jq '.security_and_analysis.secret_scanning_push_protection.status')"
if [ "$v" = "enabled" ]; then pass "Secret-scanning push protection enabled"; else fail "Push protection is not enabled (status: ${v:-unknown})"; fi

v="$(gh_get "repos/$REPO/actions/permissions/fork-pr-contributor-approval" --jq '.approval_policy')"
if [ "$v" = "all_external_contributors" ]; then
  pass "Fork PRs from any external contributor need approval before CI runs"
else
  warn "Fork-PR approval policy is '${v:-unknown}' (want all_external_contributors)"
fi

rid="$(gh_get "repos/$REPO/rulesets" --jq '.[] | select(.name=="Protect main") | .id')"
if [ -z "$rid" ]; then
  fail "No 'Protect main' ruleset found"
else
  checks="$(gh_get "repos/$REPO/rulesets/$rid" --jq '[.rules[] | select(.type=="required_status_checks")] | length')"
  bypass="$(gh_get "repos/$REPO/rulesets/$rid" --jq '.bypass_actors | length')"
  enforce="$(gh_get "repos/$REPO/rulesets/$rid" --jq '.enforcement')"
  if [ "${checks:-0}" -ge 1 ]; then pass "'Protect main' requires status checks"; else fail "'Protect main' has no required status checks"; fi
  if [ "${bypass:-1}" -eq 0 ]; then pass "'Protect main' has no bypass actors"; else warn "'Protect main' has ${bypass:-?} bypass actor(s)"; fi
  if [ "$enforce" = "active" ]; then pass "'Protect main' is actively enforced"; else fail "'Protect main' enforcement is '${enforce:-unknown}'"; fi
fi

n="$(gh_get "repos/$REPO/code-scanning/analyses?per_page=1" --jq 'length')"
if [ "${n:-0}" -ge 1 ]; then pass "Code scanning (CodeQL) has produced analyses"; else warn "Code scanning has no analyses yet"; fi

n="$(gh_get "repos/$REPO/dependabot/alerts?state=open&per_page=100" --jq 'length')"
hi="$(gh_get "repos/$REPO/dependabot/alerts?state=open&per_page=100" --jq '[.[] | select(.security_advisory.severity=="critical" or .security_advisory.severity=="high")] | length')"
if [ "${hi:-0}" -gt 0 ]; then fail "Dependabot: ${hi} open critical/high alert(s) (${n:-0} open in total)";
elif [ "${n:-0}" -gt 0 ]; then warn "Dependabot: ${n} open alert(s), none critical/high";
else pass "Dependabot: no open alerts"; fi

n="$(gh_get "repos/$REPO/code-scanning/alerts?state=open&per_page=100" --jq 'length')"
hi="$(gh_get "repos/$REPO/code-scanning/alerts?state=open&per_page=100" --jq '[.[] | select(.rule.security_severity_level=="critical" or .rule.security_severity_level=="high")] | length')"
if [ "${hi:-0}" -gt 0 ]; then warn "Code scanning: ${hi} open high/critical alert(s) (${n:-0} open in total)";
elif [ "${n:-0}" -gt 0 ]; then warn "Code scanning: ${n} open alert(s)";
else pass "Code scanning: no open alerts"; fi

# check_headers NAME URL KIND   (KIND: web | api)
check_headers() {
  local name="$1" url="$2" kind="$3" h max
  h="$(curl -sSI --max-time 20 "$url" 2>/dev/null | tr -d '\r' | tr '[:upper:]' '[:lower:]' || true)"
  if [ -z "$h" ]; then fail "$name: unreachable ($url)"; return 0; fi
  if grep -q '^strict-transport-security:' <<<"$h"; then
    max="$(grep '^strict-transport-security:' <<<"$h" | grep -o 'max-age=[0-9]*' | head -n1 | cut -d= -f2 || true)"
    if [ "${max:-0}" -ge 15552000 ]; then pass "$name: HSTS (max-age ${max})"; else warn "$name: HSTS max-age is short (${max:-0})"; fi
  else
    fail "$name: no Strict-Transport-Security header"
  fi
  if grep -q '^x-content-type-options: *nosniff' <<<"$h"; then pass "$name: X-Content-Type-Options nosniff"; else fail "$name: missing X-Content-Type-Options: nosniff"; fi
  if grep -qE '^x-frame-options:|^content-security-policy:.*frame-ancestors' <<<"$h"; then
    pass "$name: clickjacking protection (frame-ancestors / X-Frame-Options)"
  else
    fail "$name: no frame protection"
  fi
  if [ "$kind" = web ] && ! grep -q '^content-security-policy:.*script-src' <<<"$h"; then
    warn "$name: CSP has no script-src, so injected scripts are not restricted"
  fi
}

echo "== Live headers =="
check_headers "web" "$WEB_URL/login" web
check_headers "api" "$API_URL" api

echo "== Supabase Auth captcha =="
if discover_supabase; then
  captcha_probe
  case "$PROBE_STATE" in
    enforced) pass "Supabase Auth enforces captcha (bad token refused) ${PROBE_DETAIL:+[$PROBE_DETAIL]}" ;;
    misconfigured) fail "Supabase captcha is ON but MISCONFIGURED, so sign-in is refused for everyone ${PROBE_DETAIL:+[$PROBE_DETAIL]}" ;;
    off) fail "Supabase Auth does NOT enforce captcha: direct calls skip the bot check ${PROBE_DETAIL:+[$PROBE_DETAIL]}" ;;
    *) warn "Supabase Auth unreachable, captcha state unknown" ;;
  esac
else
  warn "Could not find the public Supabase URL/key (set SUPABASE_URL and SUPABASE_ANON_KEY)"
fi

summary
