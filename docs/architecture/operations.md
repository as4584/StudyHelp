# Operations: environments, release verification, rollback

## Environments

| Env | Web | API | Data | Adapters |
| --- | --- | --- | --- | --- |
| local | `next dev` :3000 | uvicorn :8000 | local Supabase (Docker, `infra/`) | fake payments/LLM/translation, real storage |
| CI | built artifact :3100 | uvicorn :8100 | local Supabase in the runner | same as local |
| demo | Vercel | Docker image behind Cloudflare tunnel (`api-gsht.lexmakesit.com`) | Supabase cloud project | Stripe **test** keys when provided; fakes otherwise |
| production | — | — | — | not configured; fakes refused by config |

## Commands

| Purpose | Command |
| --- | --- |
| Full gate | `scripts/check` |
| Partial gate | `scripts/check --fast` (prints SKIPPED list) |
| Env validation | `cd api && uv run python scripts/env_check.py` |
| Secret scan | `scripts/security` |
| Diagnostics | `scripts/diagnostics [api_url] [web_url]` |
| Release verification | `scripts/verify-release <api_url> <expected_git_sha>` |
| Seed demo data | `cd api && uv run python scripts/seed.py --reset` (refuses production) |

## Release flow (demo)

1. `scripts/check` green on `main` (CI job `check`) and the `api-image` job green.
2. Build the API image once: `docker build --build-arg GIT_SHA=$(git rev-parse HEAD) -t gsht-api:<sha> api`.
3. `alembic upgrade head` against the demo database (migrations are additive; review any
   downgrade before running it — destructive migrations need human approval).
4. Run the image with the demo env; deploy web to Vercel with `NEXT_PUBLIC_*` vars.
5. `scripts/verify-release https://api-gsht.lexmakesit.com <sha>` — checks `/health` identity,
   `/ready` schema revision, and that unauthenticated `/me` is 401.

Production deploys and DNS changes require explicit human approval (AGENTS.md).

## Rollback

- API: re-run the previous image tag (`gsht-api:<previous-sha>`), then `scripts/verify-release`
  with that sha. Schema is backward compatible within a release; only roll the DB back with
  `alembic downgrade <rev>` after reviewing the downgrade for data loss (approval required).
- Web: Vercel "Promote" the previous deployment.

## Observability

JSON logs to stdout with `request_id` (also returned as `x-request-id`). Event names:
`http.request` (latency), `auth.rejected`, `authz.denied`, `webhook.processed|duplicate|
payment_unmatched`, `stripe.call` (latency, ok), `translation.done|failed`, `llm.ok|failed`,
`tip.transfer_deferred`, `ready.db_unavailable`, `domain.provider_error`, `email.failed`,
`email.delivery_crashed`.

## Email notifications

Events (offer, hired, payment received, chat message, delivery, dispute opened/resolved) write
one row to `notification_outbox` in the event's own transaction (unique `dedupe_key`, so
retries never double-send). A background task sends due rows after the response; the request
never waits on email. Chat emails wait `NOTIFY_MESSAGE_DELAY_S`, are skipped if the chat was
read meanwhile, and go out at most once per conversation per `NOTIFY_MESSAGE_WINDOW_S`.
Failed sends retry with backoff up to 5 attempts.

Delayed and retried rows are sent by `GET /internal/cron/notifications` with
`Authorization: Bearer $CRON_SECRET` (the header Vercel Cron sends). Without `CRON_SECRET`
the endpoint 404s. Schedule it every few minutes from any scheduler; nothing extra is deployed.
SMTP is used only when `SMTP_HOST/PORT/USER/PASSWORD/FROM` are all set; otherwise the fake
provider records mail and nothing leaves the machine. Users manage emails at
`/settings/notifications`; every email has a signed `/unsubscribe?token=` link.

## Session recording

Off unless `RECORDING_ENABLED=true` **and** every `RECORDING_S3_ENDPOINT`, `RECORDING_S3_REGION`,
`RECORDING_S3_ACCESS_KEY`, `RECORDING_S3_SECRET`, `RECORDING_S3_BUCKET` (default
`session-recordings`) is set **and** video is on. Otherwise nothing is started, no notice is
asked for and the call page never shows "Recording".

- **Notice.** Before a join token is issued, each participant acknowledges "This session is
  recorded for safety and dispute resolution" (`POST /tasks/{id}/video/recording-notice`;
  logged in `recording_consents` with user id + time, and audited). No acknowledgement → join
  returns 409 `recording_consent_required`; declining means not joining.
- **Egress.** When the hired tutor joins, the API starts one LiveKit `RoomCompositeEgress`
  (audio+video MP4, speaker layout) over Twirp, written to `<bucket>/<task_id>/<time>-<rand>.mp4`
  through the S3 endpoint (Supabase Storage S3, path-style). Ending the session stops it; the
  call page shows a red "Recording" sign while it runs (`RoomEvent.RecordingStatusChanged`).
- **Completion.** LiveKit's webhook `POST /video/livekit-webhook` (JWT signed with the LiveKit
  API secret over the body's SHA-256; anything else is 401) marks the row complete/failed with
  duration and size. The cron also polls `Egress/ListEgress` for rows with no update for 15 min.
- **Access.** `GET /tasks/{id}/recordings` and `POST /tasks/{id}/recordings/{rid}/link` (5-minute
  signed Storage URL, audited) for the student, the hired tutor, a guardian with an *active*
  link to the student, and admins. Everyone else gets 404. The admin dispute list links them.
- **Retention.** `GET /internal/cron/notifications` also deletes recordings 90 days after they
  end (`RECORDING_RETENTION_DAYS`), except while the task has an open dispute; once it is
  resolved, the next run deletes them. The metadata row stays with `status = 'deleted'`.
