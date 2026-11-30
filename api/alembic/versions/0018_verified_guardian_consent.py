"""Verified parent/guardian consent for students under 18.

Until now the student typed their guardian's name and email and ticked consent themselves, so a
minor could invent a parent. Consent now counts only once the guardian approves it from their
own signed-in account whose (confirmed) email matches the guardian email on record.

Additive only: four nullable columns on profiles. Existing rows keep their old
policy_acceptances 'guardian' rows but have no verification here, so they are treated as
legacy-unverified: those students must have their guardian approve before booking again.
Browser roles cannot write profiles (select-only grant), so only FastAPI sets these.

Revision ID: 0018_verified_guardian_consent
Revises: 0017_user_email_lookup
Create Date: 2026-11-30
"""

from alembic import op

revision = "0018_verified_guardian_consent"
down_revision = "0017_user_email_lookup"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "alter table profiles"
        " add column guardian_consent_status text"
        " check (guardian_consent_status in ('pending', 'verified', 'declined')),"
        " add column guardian_consent_version text,"
        " add column guardian_consent_decided_at timestamptz,"
        " add column guardian_consent_decided_by uuid references profiles(id) on delete set null"
    )


def downgrade() -> None:
    op.execute(
        "alter table profiles drop column guardian_consent_status,"
        " drop column guardian_consent_version, drop column guardian_consent_decided_at,"
        " drop column guardian_consent_decided_by"
    )
