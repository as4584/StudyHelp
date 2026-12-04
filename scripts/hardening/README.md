# scripts/hardening

Repeatable security checks and fixes. Bash only (works in Git Bash on Windows); needs `gh` (logged in) and `curl`.
`scripts/security` is a different thing: the secret scan CI runs. These scripts live in their own folder because that
path is already a file.

| Script | What it does | Changes anything? |
|---|---|---|
| `audit-live.sh` | PASS/WARN/FAIL report: GitHub settings, live security headers, whether Supabase Auth enforces captcha. Exit 0 / 1 (warnings) / 2 (failures). | No. Read-only. Creates no users. |
| `apply-github-hardening.sh [--dry-run]` | Turns on Dependabot alerts (and the dependency graph), security updates, private vulnerability reporting, approval for all external contributors' fork PRs, delete-branch-on-merge. Prints before/after. | Yes, GitHub repo settings. Safe to re-run. |
| `set-supabase-captcha.sh [--dry-run]` | Turns on Supabase Auth captcha with Turnstile, then proves it works. Rolls back automatically if it does not. | Yes, Supabase Auth config. |

## Run the audit any time

```bash
scripts/hardening/audit-live.sh
```

## Turn on Supabase captcha

1. Deploy a web build that sends `captchaToken` on sign-in first. Otherwise nobody can log in.
2. Load the two secrets into the environment without typing them into a command (see below).
3. Rehearse, then run for real:

```bash
scripts/hardening/set-supabase-captcha.sh --dry-run
scripts/hardening/set-supabase-captcha.sh
```

The script checks the secret with Cloudflare first and refuses a wrong or test secret, applies the setting, then
probes the live endpoint with a made-up user. On a misconfiguration (for example `invalid-input-secret`), or if it
can't confirm the result, it switches captcha back off and exits non-zero. Afterwards, sign in, sign up and reset a
password on the live site by hand.

## Loading the secrets (Doppler)

Secrets live in Doppler. Find the project/config and the secret names with the `doppler-secret-ops` skill; the Doppler
CLI is unreliable on this machine, so that skill's REST route is the fallback. With a working CLI, the pattern is:

```bash
doppler run --project <project> --config <config> -- scripts/hardening/set-supabase-captcha.sh
```

where the config exposes `SUPABASE_ACCESS_TOKEN` and `TURNSTILE_SECRET_KEY`. The scripts read them from the environment
only: never pass them as arguments, never echo them, never commit them. Inside the scripts they reach `curl` through
private temporary files that are deleted on exit, so they do not appear in the process list.

The Turnstile secret must belong to the same widget as the site key the web app ships (`NEXT_PUBLIC_TURNSTILE_SITE_KEY`).

## Not covered by scripts

Items GitHub or Supabase do not expose through an API, or that need a person: Supabase leaked-password protection (paid
plan), SMTP provider for sign-up email, Stripe dashboard settings, Vercel project settings, pinning workflow actions to
commit hashes.
