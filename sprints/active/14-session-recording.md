# Sprint 14 — Session recording

Status: UNVERIFIED (local gate + CI results recorded below; production not configured)
Governing spec: policies promise recording (web/src/content/policies.ts 5.6 / 6.3, privacy.ts)

## Goal
Record tutoring video calls for safety and dispute resolution, exactly as the policies now say:
notice + acknowledgement before joining, visible indicator, restricted 5-minute playback links,
90-day retention held by open disputes.

## Scope (in / out)
In: LiveKit RoomCompositeEgress (Twirp, no SDK, like DeleteRoom), S3 output to a private
`session-recordings` bucket, notice gate, indicator, access API, admin dispute link, webhook +
polling, retention in the existing cron route, policy/privacy text (still `final: false`).
Out: production configuration (env vars, S3 keys, LiveKit webhook URL), deploys, migrations.

## Invariants
- RECORDING_ENABLED off or any RECORDING_S3_* missing: no notice, no egress, no "Recording" UI.
- No join token for a recorded call without that user's acknowledgement of the current notice.
- Recordings: student, hired tutor, actively linked guardian, admin; everyone else 404.
- Webhook events need a valid LiveKit signature over the exact body.

## Test plan
api/tests/integration/test_recordings.py, api/tests/unit/test_recording_egress.py (mocked
Twirp transport), 21 mutants in api/tests/mutants.toml, web/e2e/recording.spec.ts.

## Known risks
- Policy versions bumped to draft-2026-11-30: every user re-accepts the updated text.
- Egress needs LiveKit egress service capacity (self-hosted egress worker or Cloud plan limits).

---
## Outcome
- What changed: see PR "Session recording".
- Commands run → results: scripts/check (local, ports 8130/3130) and CI — see PR.
