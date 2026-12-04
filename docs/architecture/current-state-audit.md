# Current-state audit

## Audit 1 — 2026-10-25 (repository discovery)

**Evidence:** `https://github.com/as4584/StudyHelp` was empty (GitHub API: "Git Repository
is empty", no commits); `C:\Users\AlexS\Projects\global-study-help-tutor` did not exist.
There was no existing code, tests, Docker, docs or env examples to preserve or reconcile.
Inputs were the client's two PDFs (Developer Brief/RFP, Master Strategy) and the
Autonomous Delivery Directive.

**Environment findings**

| Finding | Impact | Resolution |
| --- | --- | --- |
| Docker Desktop + Supabase CLI (npx) available | Real Postgres/Auth/Realtime/Storage locally and in CI | `infra/` local stack |
| `supabase gen signing-key` fails if the configured key file is absent | Can't enable ES256 locally via CLI | `scripts/gen_signing_key.py` writes the JWK |
| Windows Application Control blocks SQLAlchemy's unsigned Cython DLL | API can't import on the dev box | pure-Python fallback on win32 only (`app/__init__.py`) |
| asyncpg rejects multi-statement prepared SQL | Migrations with DDL scripts failed | migrations run scripts via the raw driver connection |
| No Stripe, Anthropic/OpenAI or DeepL keys | Third-party calls can't run for real | explicit fake adapters (labelled), real adapters implemented and unit-covered |
| gitleaks `dir` mode flags gitignored local env/build cache | False alarms, nearly masked real results | scan = full history + working-tree diff |

**Conflicting assumptions resolved**

- RFP suggests "Node.js/Firebase backend"; Alex's design doc fixes **FastAPI + Supabase**.
  Resolution: FastAPI + Supabase (newer, owner-authoritative).
- RFP says "escrow"; directive forbids calling it legal escrow and forbids manual-capture
  holds. Resolution: separate charges and transfers with a platform ledger (payments.md).
- RFP names an "OpenAI widget"; design default is Claude. Resolution: provider abstraction,
  both implemented, model ids from env.

## Audit 2 — after Milestones 1–7 (see `sprints/completed/`)

Built and verified; open items, prioritized:

1. **[external] Provider keys** — Stripe test keys (+ Connect enabled, premium Price id,
   webhook secret), Anthropic or OpenAI key + model id, DeepL key. Until then the demo runs
   labelled fake adapters.
2. **[external] Demo hosting** — Supabase cloud project, Vercel project, API container behind
   the Cloudflare tunnel. Requires approval (paid resources / DNS).
3. **[product] Video sessions** (Twilio/Agora + whiteboard) — not built; Phase 1b.
4. **[payments] Deferred tip transfers** have no retry job if a tutor onboards later.
5. **[payments] Real Stripe end-to-end** (Checkout redirect + `stripe listen`) not yet
   exercised; the signature/idempotency paths are tested with Stripe's own verifier.
6. **[ops] Rate limiting** on auth-adjacent and AI endpoints is not implemented.
7. **[business] Payment-provider category acceptance and payout-country coverage** — client
   verification items, not engineering decisions.

## Audit 3 — 2026-12-03 (post-launch-window technical and security audit)

Scope: `main` after PR #83. Ran the API tests, ruff, mypy `--strict`, eslint and `npm audit`; read the CI
workflows and the GitHub, Vercel and Supabase settings. **Not run:** the Playwright e2e suite, the mutation
tests, `scripts/security`, anything against live Stripe, and a deep review of row-level-security policies
beyond the Supabase advisor output.

**Health:** 504 API tests pass; ruff and mypy are clean; eslint had 0 errors and 3 warnings. Two of the
warnings are fixed by PR #86; the third (a hook dependency in `whiteboard.tsx`) is still open.
`npm audit --omit=dev` reported 1 critical (`cross-spawn`, fixed by PR #88). Python dependencies lag
(for example `anthropic` 2.3.0 against 2.17.0).

Findings, prioritized (most Audit 2 items above are superseded: video, scheduling, rate limits, tip
handling and real-Stripe wiring have shipped; re-confirm any you still care about):

1. **[security] Supabase Auth captcha is off.** Direct calls to Supabase's sign-up endpoint skip the API's
   Turnstile check, which probably explains issue #73 (email limit). Fix: PR #89 first, then enable the
   setting (roll-out order in `HANDOFF.md` §6a).
2. **[reliability] Provider HTTP clients and proxy settings.** The same defect (httpx `trust_env`) was
   fixed in #25, missed again in #72 (fixed by #83) and #84 (PR #85). It needs a shared client factory
   and a guard test, not more one-off fixes.
3. **[security] No dependency or code scanning.** Dependabot alerts were off and no CodeQL existed.
   Alerts, security updates and private vulnerability reporting were switched on 2026-12-03; version
   updates and CodeQL are in PR #88.
4. **[security] Actions pinned to tags, not SHAs.** `actions/checkout@v5` and similar. Open.
5. **[ops] Stripe likely in live mode in production (unverified).** The production env shows
   `STRIPE_LIVE_MODE` added and Stripe values updated 2026-12-01/02. Confirm `/health` `payments_mode`.
6. **[docs] `HANDOFF.md` and this file were ~60 PRs stale** (issue #75). Rewritten in this change.
7. **[security] Smaller Supabase advisor items:** leaked-password protection disabled (likely plan-gated),
   `public.current_user_active()` is `SECURITY DEFINER` and callable by signed-in users, `btree_gist` in
   `public`. Free plan: no point-in-time backups.
8. **[quality] eslint warnings are tolerated by CI.** Consider `--max-warnings 0` once clean.

**Verified good:** `main` is protected by a ruleset (required checks, no force-push or deletion, no bypass
actors); all 35 public tables have RLS on (27 intentionally without policies, backend-only access);
anonymous sign-ins are off; email confirmation is required; the redirect allow-list is limited to the
app's domains; workflows avoid `pull_request_target` and use minimal permissions; the repo has a single
Actions secret; Vercel deployment protection and protected sourcemaps are on for the API project.
