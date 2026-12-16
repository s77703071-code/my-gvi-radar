-- Install disabled. Review and run enable only in the intended environment.
begin;
create table public.gvi_research_drafts (
    user_id uuid not null default auth.uid() references auth.users(id) on delete cascade,
    draft_id uuid not null,
    title text not null check (char_length(title) between 1 and 80 and btrim(title) <> ''),
    symbol text not null check (symbol ~ '^[A-Z0-9^][A-Z0-9.^=-]{0,23}$'),
    note text not null check (char_length(note) <= 2000),
    revision integer not null default 1 check (revision > 0),
    primary key (user_id, draft_id)
);
create function public.gvi_bump_research_draft_revision()
returns trigger language plpgsql security invoker set search_path = ''
as $$
begin
    new.revision := old.revision + 1;
    return new;
end
$$;
revoke execute on function public.gvi_bump_research_draft_revision() from public, anon, authenticated, service_role;
create trigger gvi_research_draft_revision before update on public.gvi_research_drafts
for each row execute function public.gvi_bump_research_draft_revision();
alter table public.gvi_research_drafts enable row level security;
revoke all on public.gvi_research_drafts from public, anon, authenticated, service_role;
create policy research_drafts_own on public.gvi_research_drafts
for all to authenticated
using (user_id = (select auth.uid()) and (select auth.jwt()->>'is_anonymous') = 'false')
with check (user_id = (select auth.uid()) and (select auth.jwt()->>'is_anonymous') = 'false');
commit;
