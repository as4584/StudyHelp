#!/usr/bin/env bash
# Idempotently turns on the GitHub repo protections that can be set through the API:
# Dependabot alerts (which also builds the dependency graph), Dependabot security updates,
# private vulnerability reporting, approval for ALL external contributors' fork PRs, and
# delete-branch-on-merge. Prints before/after for each. Safe to re-run.
#
# Usage: scripts/hardening/apply-github-hardening.sh [--dry-run]
# Overridable env: REPO (default as4584/StudyHelp). Needs `gh` logged in with repo admin rights.
set -euo pipefail
cd "$(dirname "$0")/../.."
# shellcheck source=lib.sh
. scripts/hardening/lib.sh

DRY=0
for a in "$@"; do
  case "$a" in
    --dry-run) DRY=1 ;;
    -h|--help) sed -n '2,9p' "$0"; exit 0 ;;
    *) echo "unknown argument: $a" >&2; exit 3 ;;
  esac
done

need gh
REPO="${REPO:-as4584/StudyHelp}"
[ "$DRY" -eq 1 ] && echo "(dry run: nothing will be changed)"
echo "Repo: $REPO"

changed=0

# Each setting: a reader that prints the current value, and the value we want.
# The readers are called by name through apply(), which shellcheck cannot see.
# shellcheck disable=SC2329
read_alerts() {
  local c; c="$(gh api "repos/$REPO/vulnerability-alerts" -i 2>/dev/null | head -n1 | tr -d '\r' || true)"
  case "$c" in *204*) echo true ;; *) echo false ;; esac
}
# shellcheck disable=SC2329
read_fixes() { gh_get "repos/$REPO/automated-security-fixes" --jq '.enabled // false'; }
# shellcheck disable=SC2329
read_pvr() { gh_get "repos/$REPO/private-vulnerability-reporting" --jq '.enabled // false'; }
# shellcheck disable=SC2329
read_fork() { gh_get "repos/$REPO/actions/permissions/fork-pr-contributor-approval" --jq '.approval_policy'; }
# shellcheck disable=SC2329
read_delete() { gh_get "repos/$REPO" --jq '.delete_branch_on_merge // false'; }

# apply LABEL READER WANT APPLY-COMMAND...
apply() {
  local label="$1" reader="$2" want="$3" before after
  shift 3
  before="$($reader)"
  if [ "$before" = "$want" ]; then
    pass "$label: already $want"
    return 0
  fi
  if [ "$DRY" -eq 1 ]; then
    warn "$label: would change '${before:-unset}' -> '$want'"
    return 0
  fi
  if "$@" >/dev/null 2>&1; then
    after="$($reader)"
    if [ "$after" = "$want" ]; then
      pass "$label: '${before:-unset}' -> '$after'"
      changed=$((changed + 1))
    else
      fail "$label: tried to set '$want' but it reads '${after:-unset}'"
    fi
  else
    fail "$label: the API call failed (admin rights? plan limits?)"
  fi
}

apply "Dependabot alerts + dependency graph" read_alerts true gh api -X PUT "repos/$REPO/vulnerability-alerts"
apply "Dependabot security updates" read_fixes true gh api -X PUT "repos/$REPO/automated-security-fixes"
apply "Private vulnerability reporting" read_pvr true gh api -X PUT "repos/$REPO/private-vulnerability-reporting"
apply "Fork-PR approval policy" read_fork all_external_contributors \
  gh api -X PUT "repos/$REPO/actions/permissions/fork-pr-contributor-approval" -f approval_policy=all_external_contributors
apply "Delete branch on merge" read_delete true gh api -X PATCH "repos/$REPO" -F delete_branch_on_merge=true

echo "Changed: $changed"
if [ "$FAILS" -gt 0 ]; then exit 2; fi
# In a dry run, "would change" lines are warnings: exit 1 means something is not yet applied.
if [ "$WARNS" -gt 0 ]; then exit 1; fi
exit 0
