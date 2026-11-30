"""Session recordings (LiveKit Egress -> private `session-recordings` bucket) and the
per-participant recording notice acknowledgements that gate joining a recorded call.

Internal tables: only FastAPI reads and writes them; browser roles get no grants (RLS forced).
The bucket is created private where the Supabase storage schema exists (no-op elsewhere).

Revision ID: 0021_session_recordings
Revises: 0018_verified_guardian_consent
Create Date: 2026-11-30
"""

from alembic import op

revision = "0021_session_recordings"
down_revision = "0018_verified_guardian_consent"
branch_labels = None
depends_on = None

BUCKET = """
do $$
begin
  if exists (select 1 from information_schema.tables
             where table_schema = 'storage' and table_name = 'buckets') then
    insert into storage.buckets (id, name, public, allowed_mime_types)
    values ('session-recordings', 'session-recordings', false, array['video/mp4'])
    on conflict (id) do update set public = false;
  end if;
end $$;
"""


def upgrade() -> None:
    op.execute(
        """
create table session_recordings (
  id uuid primary key default gen_random_uuid(),
  task_id uuid not null references tasks(id) on delete cascade,
  room_name text not null,
  egress_id text unique,
  status text not null default 'starting'
    check (status in ('starting', 'active', 'stopping', 'complete', 'failed', 'deleted')),
  storage_path text not null,
  duration_s integer,
  size_bytes bigint,
  error text,
  started_at timestamptz not null default now(),
  ended_at timestamptz,
  deleted_at timestamptz,
  updated_at timestamptz not null default now()
)"""
    )
    op.execute("create index session_recordings_task on session_recordings (task_id)")
    op.execute(
        "create index session_recordings_open on session_recordings (room_name)"
        " where status in ('starting', 'active', 'stopping')"
    )
    op.execute(
        """
create table recording_consents (
  task_id uuid not null references tasks(id) on delete cascade,
  user_id uuid not null references profiles(id) on delete cascade,
  notice_version text not null,
  acknowledged_at timestamptz not null default now(),
  primary key (task_id, user_id, notice_version)
)"""
    )
    for t in ("session_recordings", "recording_consents"):
        op.execute(f"alter table {t} enable row level security")
        op.execute(f"alter table {t} force row level security")
        op.execute(f"revoke all on {t} from anon, authenticated")
    op.execute(BUCKET)


def downgrade() -> None:
    # The bucket is intentionally retained: deleting it could destroy recordings.
    op.execute("drop table recording_consents")
    op.execute("drop table session_recordings")
