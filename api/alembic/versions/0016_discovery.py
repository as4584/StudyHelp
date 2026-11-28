"""Tutor discovery indexes and "book again" invitations.

- tasks.invited_tutor_id: a request a student sends straight to a tutor they worked with
  before. While it is open only that tutor sees it (feed, API and RLS) and can make an offer.
- Indexes for the tutor directory filters (approved tutors by rate, tutors by language) and
  for the admin dashboard's time-window counts.

Revision ID: 0016_discovery
Revises: 0011_conversation_reads
Create Date: 2026-11-28
"""

from alembic import op

revision = "0016_discovery"
down_revision = "0011_conversation_reads"
branch_labels = None
depends_on = None

_POLICY_OLD = """
create policy tasks_visible on tasks for select to authenticated using (
  student_id = (select auth.uid())
  or hired_tutor_id = (select auth.uid())
  or (status = 'open' and exists (
        select 1 from tutor_profiles tp
        where tp.user_id = (select auth.uid()) and tp.status = 'approved'))
)"""

_POLICY_NEW = """
create policy tasks_visible on tasks for select to authenticated using (
  student_id = (select auth.uid())
  or hired_tutor_id = (select auth.uid())
  or (status = 'open'
      and (invited_tutor_id is null or invited_tutor_id = (select auth.uid()))
      and exists (
        select 1 from tutor_profiles tp
        where tp.user_id = (select auth.uid()) and tp.status = 'approved'))
)"""


def upgrade() -> None:
    op.execute("alter table tasks add column invited_tutor_id uuid references profiles(id)")
    op.execute(
        "create index tasks_invited_tutor_idx on tasks(invited_tutor_id) "
        "where invited_tutor_id is not null"
    )
    op.execute("create index tasks_created_idx on tasks(created_at)")
    op.execute(
        "create index tutor_profiles_approved_rate_idx on tutor_profiles(hourly_rate_cents) "
        "where status = 'approved'"
    )
    op.execute("create index profiles_language_idx on profiles(preferred_language)")
    op.execute("create index profiles_created_idx on profiles(created_at)")
    op.execute("drop policy tasks_visible on tasks")
    op.execute(_POLICY_NEW)


def downgrade() -> None:
    op.execute("drop policy tasks_visible on tasks")
    op.execute(_POLICY_OLD)
    op.execute("drop index profiles_created_idx")
    op.execute("drop index profiles_language_idx")
    op.execute("drop index tutor_profiles_approved_rate_idx")
    op.execute("drop index tasks_created_idx")
    op.execute("alter table tasks drop column invited_tutor_id")
