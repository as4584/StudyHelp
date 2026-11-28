"""Scheduling: tutor weekly availability, blocked dates, and one booked session per task.

Internal tables: FastAPI reads and writes them; browser roles get no grants (RLS forced).
Availability is stored as wall-clock minutes in the tutor's own time zone (profiles.time_zone),
so a 9:00 rule stays 9:00 across DST. Booked sessions are stored in UTC. A tutor can never hold
two overlapping live sessions: an exclusion constraint enforces it, whatever the app does.

Revision ID: 0013_scheduling
Revises: 0011_conversation_reads
Create Date: 2026-11-28
"""

from alembic import op

revision = "0013_scheduling"
down_revision = "0011_conversation_reads"
branch_labels = None
depends_on = None

TABLES = ("tutor_availability", "tutor_blocked_dates", "task_sessions")


def upgrade() -> None:
    op.execute("create extension if not exists btree_gist")
    op.execute("alter table profiles add column time_zone text")
    op.execute(
        """
create table tutor_availability (
  id uuid primary key default gen_random_uuid(),
  tutor_id uuid not null references profiles(id) on delete cascade,
  weekday smallint not null check (weekday between 0 and 6),
  start_minute smallint not null check (start_minute between 0 and 1439),
  end_minute smallint not null check (end_minute between 1 and 1440),
  check (start_minute < end_minute)
)"""
    )
    op.execute("create index tutor_availability_tutor on tutor_availability(tutor_id)")
    op.execute(
        """
create table tutor_blocked_dates (
  tutor_id uuid not null references profiles(id) on delete cascade,
  day date not null,
  primary key (tutor_id, day)
)"""
    )
    op.execute(
        """
create table task_sessions (
  task_id uuid primary key references tasks(id) on delete cascade,
  tutor_id uuid not null references profiles(id),
  student_id uuid not null references profiles(id),
  starts_at timestamptz not null,
  ends_at timestamptz not null,
  status text not null check (status in ('pending', 'confirmed', 'cancelled')),
  proposed_by uuid not null references profiles(id),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  check (starts_at < ends_at),
  constraint task_sessions_no_double_booking exclude using gist (
    tutor_id with =, tstzrange(starts_at, ends_at) with &&
  ) where (status <> 'cancelled')
)"""
    )
    for t in TABLES:
        op.execute(f"alter table {t} enable row level security")
        op.execute(f"alter table {t} force row level security")
        op.execute(f"revoke all on {t} from anon, authenticated")


def downgrade() -> None:
    for t in reversed(TABLES):
        op.execute(f"drop table {t}")
    op.execute("alter table profiles drop column time_zone")
