"""Security hardening: confirmed-email lookup, under-13 memory, narrower task-file images.

- `public.user_confirmed_email(uuid)`: like `public.user_email` (0017) but returns the address
  only once Supabase has confirmed it (auth.users.email_confirmed_at). Guardian consent and
  invite acceptance compare against this, never against an unconfirmed token claim.
- `profiles.age_check_failed_at`: set when a student's date of birth shows they are under 13,
  so resubmitting an older date is refused.
- task-files bucket: `image/*` (which admits SVG, i.e. script) narrowed to raster formats.

Revision ID: 0019_security_hardening
Revises: 0018_verified_guardian_consent
Create Date: 2026-11-30
"""

from alembic import op

revision = "0019_security_hardening"
down_revision = "0018_verified_guardian_consent"
branch_labels = None
depends_on = None

BUCKET_UP = """
do $$
begin
  if exists (select 1 from information_schema.tables
             where table_schema = 'storage' and table_name = 'buckets') then
    update storage.buckets
       set allowed_mime_types = array['image/jpeg', 'image/png', 'image/webp', 'image/gif',
                                      'application/pdf', 'video/*']
     where id = 'task-files';
  end if;
end $$"""

BUCKET_DOWN = """
do $$
begin
  if exists (select 1 from information_schema.tables
             where table_schema = 'storage' and table_name = 'buckets') then
    update storage.buckets
       set allowed_mime_types = array['image/*', 'application/pdf', 'video/*']
     where id = 'task-files';
  end if;
end $$"""


def upgrade() -> None:
    op.execute(
        """
create or replace function public.user_confirmed_email(uid uuid) returns text
language sql stable security definer set search_path = '' as $$
  select email::text from auth.users where id = uid and email_confirmed_at is not null
$$"""
    )
    op.execute(
        "revoke all on function public.user_confirmed_email(uuid) from public, anon, authenticated"
    )
    op.execute(
        """
do $$ begin
  if exists (select 1 from pg_roles where rolname = 'studyhelp_api') then
    grant execute on function public.user_confirmed_email(uuid) to studyhelp_api;
  end if;
end $$"""
    )
    op.execute("alter table profiles add column age_check_failed_at timestamptz")
    op.execute(BUCKET_UP)


def downgrade() -> None:
    op.execute(BUCKET_DOWN)
    op.execute("alter table profiles drop column age_check_failed_at")
    op.execute("drop function if exists public.user_confirmed_email(uuid)")
