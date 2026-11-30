"""Email lookup for notifications without opening the auth schema to the API role.

Supabase does not let app roles use the `auth` schema, so `select email from auth.users`
failed in production ("permission denied for schema auth") and took every offer, hire and
dispute down with it. `public.user_email(uuid)` runs as its owner and returns one address.
Browser roles cannot call it; only the API role (when it exists) and the owner can.

Revision ID: 0017_user_email_lookup
Revises: 0014_recaps_guardians
Create Date: 2026-11-30
"""

from alembic import op

revision = "0017_user_email_lookup"
down_revision = "0014_recaps_guardians"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
create or replace function public.user_email(uid uuid) returns text
language sql stable security definer set search_path = '' as $$
  select email::text from auth.users where id = uid
$$"""
    )
    op.execute("revoke all on function public.user_email(uuid) from public, anon, authenticated")
    op.execute(
        """
do $$ begin
  if exists (select 1 from pg_roles where rolname = 'studyhelp_api') then
    grant execute on function public.user_email(uuid) to studyhelp_api;
  end if;
end $$"""
    )


def downgrade() -> None:
    op.execute("drop function if exists public.user_email(uuid)")
