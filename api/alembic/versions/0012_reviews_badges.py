"""Review moderation and editing, plus admin-set tutor verification badges.

reviews: `updated_at` (the student may edit for 24 hours after posting) and `hidden_at` /
`hidden_by` (an admin hid an abusive review). Hidden reviews drop out of every average and
list, and the browser-role select policy stops returning them.

tutor_badges: internal table (RLS forced, no browser grants). Only admins grant badges,
through FastAPI; students see them on tutor cards and offers.

Revision ID: 0012_reviews_badges
Revises: 0011_conversation_reads
Create Date: 2026-11-28
"""

from alembic import op

revision = "0012_reviews_badges"
down_revision = "0011_conversation_reads"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("alter table reviews add column updated_at timestamptz")
    op.execute("alter table reviews add column hidden_at timestamptz")
    op.execute(
        "alter table reviews add column hidden_by uuid references profiles(id) on delete set null"
    )
    op.execute("create index reviews_tutor_recent on reviews (tutor_id, created_at desc)")
    op.execute("drop policy reviews_public on reviews")
    op.execute(
        "create policy reviews_public on reviews for select to authenticated"
        " using (hidden_at is null)"
    )
    op.execute(
        """
create table tutor_badges (
  tutor_id uuid not null references profiles(id) on delete cascade,
  badge text not null check (badge in ('id_checked', 'subject_tested', 'background_checked')),
  granted_by uuid references profiles(id) on delete set null,
  granted_at timestamptz not null default now(),
  primary key (tutor_id, badge)
)"""
    )
    op.execute("alter table tutor_badges enable row level security")
    op.execute("alter table tutor_badges force row level security")
    op.execute("revoke all on tutor_badges from anon, authenticated")


def downgrade() -> None:
    op.execute("drop table tutor_badges")
    op.execute("drop policy reviews_public on reviews")
    op.execute("create policy reviews_public on reviews for select to authenticated using (true)")
    op.execute("drop index reviews_tutor_recent")
    op.execute("alter table reviews drop column hidden_by")
    op.execute("alter table reviews drop column hidden_at")
    op.execute("alter table reviews drop column updated_at")
