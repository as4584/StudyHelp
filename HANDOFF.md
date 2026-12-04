# HANDOFF — read this first if you are picking up this project

Rewritten 2026-12-03 (the previous version was written 2026-11-03, before PRs #10–#89). It covers the
current state, how to run and deploy, what's open, and the traps already found. The rules for coding
agents are in [AGENTS.md](AGENTS.md). Architecture is in [docs/architecture/system.md](docs/architecture/system.md).
The latest audit is [docs/architecture/current-state-audit.md](docs/architecture/current-state-audit.md).

Anything marked **(unverified)** was not re-checked when this was written. Check it before relying on it.

---

## 1. What this is

A tutoring marketplace:
- Students post a request, tutors bid, and the student hires one.
- The payment is **held** until the student confirms delivery, then released minus a **25%** fee.
- Tips go 100% to the tutor.
- Chat is auto-translated.
- There is an AI study assistant: 5 free questions a day, or Premium at **$9.99/month**.
- Admins approve tutors (a minors-safety gate), handle disputes and see revenue.
- Since November: scheduling, ratings and verification badges, session recaps with a read-only parent
  (guardian) view, a shared whiteboard, session recording, email notifications, a Help page, real
  Settings (data export, account deletion) and admin user management.

The target launch was **Nov 30, 2026**. The client owns the production domain and its DNS/mail.
**This repo is PUBLIC:** client contact details, commercial terms and client communication notes live
in a private file outside git (ask Alex for `gsht-private-notes.md`). Never commit them.

## 2. Live environments

| What | Where | Notes |
|---|---|---|
| Web | https://studyhelp-web.vercel.app (also served on the client's domain, **(unverified)** which hostnames are attached) | Vercel team `studyhelp`, project `studyhelp-web` |
| API | https://studyhelp-api.vercel.app (`/health`, `/ready`) | project `studyhelp-api`, Python serverless |
| Database/Auth | Supabase (managed Postgres, Auth, Storage) | Project details are in the maintainer's private notes |
| Video (LiveKit) | `wss://rtc.lexmakesit.com`, TURN `turn.lexmakesit.com` | **Self-hosted on Alex's home PC.** See §5 |
| Scheduled jobs | GitHub Actions: `notifications-cron` (every 5 min), `keep-alive` (every 2 days) | Both call the API; the cron needs the `CRON_SECRET` repo secret |

**Payments:** `GET /health` reports `providers.payments_mode` (`demo` / `test` / `live`); check it before
assuming anything. Treat every change as one that can touch real money. See
[docs/go-live-stripe.md](docs/go-live-stripe.md).

**Deploys:**
- Both Vercel projects are deployed **from the CLI, not from git**:
  `cd api && npx vercel deploy --prod --yes --scope studyhelp` (same for `web`).
- Deploy from a clean checkout of `main`. The `.vercel/` folder links each sub-folder to its project.
- **Never deploy from the repo root.** It once created a stray project and uploaded `.env` files. That
  project was deleted and the keys rotated, and `.vercelignore` files now block it.
- Production deploys need Alex's explicit OK (§7).

**Demo logins** (password `demo-password-123`, demo data only; **(unverified)** whether the hosted
database was reseeded since the demos, so the accounts' state may differ):
- `student@demo.gsht` (Maya), `tutor@demo.gsht` (Diego, Spanish), `tutor2@demo.gsht` (Aisha),
  `applicant@demo.gsht` (Ravi, should be **pending**), `admin@demo.gsht`

## 3. Branches and PRs (state on 2026-12-03)

`main` is protected by a **GitHub ruleset** ("Protect main"): no deletion, no force-push, and a pull
request is required with these status checks passing and the branch up to date with `main`:
`scripts/check (full gate)` and `API image (build once + smoke)`. No bypass actors and no required
human review (approval count 0). **Never push to `main` directly.** Work on a branch, open a PR, merge
when CI is green. There is no merge queue, so a PR that falls behind `main` has to be updated and re-run.

Recent merged work (all of #1–#83 are merged; see `gh pr list --state merged`):
- #10 client feedback round 2 + DB fixes + the old HANDOFF; #12–#16 round 3, tutor applications, sign-up
  policies, dispute and payout fixes; #17–#23 stale bid/offer races, AI input guards, language
  preferences; #26–#28 hardening and rate limits; #29–#30 self-hosted translation and SymPy-checked math;
  #31–#33 bug-hunt rounds; #34–#40 tutor directory, Turnstile sign-up check, live-Stripe switch,
  security headers; #41–#48 resilience, accessibility, device matrix, whiteboard, call chat;
  #49–#52 scheduling, reviews and badges, email notifications, recaps and guardian view;
  #54–#66 holiday theme, notification cron, guardian consent, security hardening, recording,
  chargeback protection, Settings, admin user management and Help, 7-day payout hold; #67–#71 password
  flow fixes, parallel CI slices, assistant history; #78–#81 local sandbox, whiteboard focus;
  #83 provider HTTP clients stop inheriting host proxy settings (`trust_env=False`).

Open PRs when this was written (check `gh pr list`; some may have merged since):

| PR | What | Notes |
|---|---|---|
| #82 | Assistant recovery e2e: wait for the fill and the submit request on WebKit | Test-only flake fix |
| #85 | LiveKit client ignores host proxy env (issue #84) | Same defect class as #72 |
| #86 | Lint: unused eslint-disable in `ui.tsx` (issue #77) | |
| #87 | Per-route page titles and the client's support paragraph on `/help` (issues #76, #74) | |
| #88 | Security: `dependabot.yml`, CodeQL workflow, `npm audit fix` for the critical `cross-spawn` advisory | |
| #89 | Auth: send the bot-check token on sign-in and account-delete re-auth | |

Open issues: #73 (hosted sign-up hits Supabase's built-in email limit), #74/#76/#77/#84 (fixed by the PRs
above once merged), #75 (this rewrite).

## 4. What changed since the Nov 3 handoff

The Nov 3 list of client-feedback items and open fixes is **done and merged** (price range $15–$25,
AI quota display, tutor approval gate, demo labels, `DATABASE_POOL=none` for serverless, real video).
Things that still matter from it:

- **Never run the Playwright suite against the hosted site.** It creates duplicate demo data. Use local
  (`scripts/check`) or the sandbox (`scripts/sandbox up`, see [docs/sandbox.md](docs/sandbox.md)).
- **Reseeding the hosted DB** (`api/scripts/seed.py --reset`) is destructive and needs Alex's OK.
  There is also a test-data purge script (#36).
- **Sign-up email limit (issue #73) is still open.** Details are in the maintainer's private notes. Don't touch
  the client's mail records (§7); use a sender he approves.

## 5. Video server (self-hosted) — how it works

Everything is in `infra/edge/`. Docs: [docs/ops/video.md](docs/ops/video.md); every router, DNS or
firewall change, with undo steps: [docs/ops/edge-changes.md](docs/ops/edge-changes.md).

- **Runs on:** Alex's Windows 11 PC (Docker Desktop), wired to a TP-Link ER605 router. The PC has a
  DHCP reservation. Public IP and LAN address are in `docs/ops/video.md` **(unverified: may have changed)**.
- **Router forwards:** TCP 80, TCP 443, TCP 7881, UDP 7882, UDP 3478 → the PC. Nothing else.
- **Containers:**
  - `haproxy` splits 443 by SNI: `turn.*` goes to LiveKit TURN/TLS, everything else to Caddy.
  - `caddy` handles TLS certificates (TLS-ALPN-01 only, **because the ISP blocks inbound port 80**).
  - `livekit` uses UDP mux 7882, TCP 7881 and TURN 3478/5349.
- **Start:** `docker compose -f infra/edge/docker-compose.yml up -d`. The config is rendered by
  `infra/edge/render.py` from `.env`, which is gitignored.
- **Keys:** `LIVEKIT_KEYS` in `infra/edge/.env`. The live API holds the same pair as Vercel env
  `LIVEKIT_API_KEY`/`LIVEKIT_API_SECRET`.
- **Recording** (#62) uses LiveKit egress with a notice gate and 90-day retention. Details in
  `docs/architecture/operations.md` and `sprints/active/14-session-recording.md`.
- **Known gotchas:**
  - If LiveKit starts with no network, run `docker compose up -d --force-recreate livekit`.
  - Restart LiveKit after Caddy renews the TURN certificate (about every 60 days).
  - Docker Desktop hides client IPs: everyone appears as `172.25.0.1`. Per-IP rate limits and bans are
    therefore impossible at the edge. Fix idea: move the edge into WSL Docker with mirrored networking.
  - Capacity is about **4 simultaneous 1:1 calls** (~32 Mbps home upload).
  - Video availability depends on its host machine (see the private notes).
- **Proof test:** `PROOF_EDGE=1 scripts/video-proof` (local API + web against the public edge).

## 6. Secrets and security

- **Doppler** is the secrets manager. Its CLI is broken on Alex's PC, so use the REST API
  `https://api.doppler.com/v3/configs/config/secrets`. Report key names only.
- **No paid API keys for AI** (Alex's rule). The free LLM is self-hosted Ollama via `LLM_PROVIDER=ollama`.
- **This repo is public.** Security findings, hardening plans, project and account identifiers and
  client details live in the maintainer's private notes, never here, in issues, or in PRs.

## 7. Hard rules (from Alex and the delivery directive)

- **Never push to `main`.** Branch, open a PR, wait for green CI, merge. Tag versions.
- **Needs Alex's explicit OK:**
  - production deploys
  - live DB migrations or reseeds
  - deleting anything
  - credential rotation
  - fee or price policy changes
  - changing GitHub, Vercel or Supabase security settings
  - anything involving real money
- **Never touch the client's domain, DNS or mail records.** He adds DNS records himself.
- Never commit secrets (`scripts/security` runs gitleaks). Never use live Stripe keys outside the
  documented production switch.
- Don't weaken auth, RLS or payment tests to get green.
- Positioning: tutoring and explanations, not doing students' work (honour-code pledge on every request).
- **Provider HTTP clients must pass `trust_env=False`.** This has been missed three times (#25, #72, #84).
  Hosts whose `NO_PROXY` has bracketed IPv6 entries crash client construction.

## 8. How to run and verify locally

See [AGENTS.md](AGENTS.md) for the full setup. Short version: Supabase CLI local stack + `uv` for
the API + `npm` for the web.

```bash
scripts/check            # full gate: ruff, mypy, pytest, alembic round-trip, contract, prettier, eslint, tsc, build, Playwright, gitleaks
scripts/check --fast     # quicker; lists what it skipped
scripts/sandbox up       # isolated local copy of the whole product with fake payments/email/AI/video
```

CI (`.github/workflows/ci.yml`) runs a static gate, browser tests in parallel slices per device,
mutation tests when relevant files change, an API image build + smoke test, and one aggregate required
check. Prettier is part of the gate: format edited web files before pushing.

**Windows notes:**
- App Control blocks `.exe` shims, so use `python -m alembic`, `python -m pytest` and so on.
- PowerShell 5.1 has no `&&`. Never pipe values into `vercel env add` from PowerShell (a BOM breaks them);
  use Bash `printf`.
- In bash, use forward slashes in paths.

## 9. Next steps (priority order)

1. Merge open PRs in green-CI order (#82 when green).
2. Keep security and operations items in the private notes; ask Alex for them.
3. Confirm production payment mode (`GET /health`) and run one real end-to-end payment check with Alex present.
4. Re-test the whole loop by hand on two devices: post → bid → hire → pay → chat → deliver → release →
   review → tip, plus a video call, recording, and a guardian view.

## 10. Prompt to give the next AI (copy-paste)

> You are continuing work on the Global Study Help Tutor repo (github.com/as4584/StudyHelp),
> cloned at `C:\Users\AlexS\Projects\global-study-help-tutor`. First read `HANDOFF.md`, then
> `AGENTS.md`, then `docs/architecture/system.md`. Follow every rule in HANDOFF.md §7. In
> particular:
> - never push to main
> - never commit secrets (the repo is public)
> - never touch the client's domain or DNS
> - ask me before any production deploy, live database change, deletion, security-setting change or
>   real-money action
>
> Work through HANDOFF.md §9 in order. For each change:
> - work on a branch
> - run `scripts/check`
> - open a PR
> - tell me in plain language what changed and what you need from me
>
> Private client notes are in `C:\Users\AlexS\Projects\gsht-private-notes.md`. Read them, but
> never copy them into the repo.

## 11. Sanity checks after any deploy

```bash
curl -s https://studyhelp-api.vercel.app/ready     # expect status ready, the latest schema revision (0021_session_recordings or newer), video livekit
curl -s https://studyhelp-api.vercel.app/health    # check providers.payments_mode is what you expect
curl -s -o /dev/null -w "%{http_code}\n" https://rtc.lexmakesit.com/   # expect 200 (video server up)
```

Then do one manual loop on two devices, with the student on one and the tutor on the other.
