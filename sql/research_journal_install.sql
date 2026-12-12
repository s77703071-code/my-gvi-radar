begin;

create table public.gvi_research_journal (
    user_id uuid not null default auth.uid() references auth.users(id) on delete cascade,
    run_id uuid not null,
    saved_at timestamptz not null default clock_timestamp(),
    snapshot jsonb not null,
    primary key (user_id, run_id),
    check (jsonb_typeof(snapshot) = 'object' and octet_length(snapshot::text) <= 24576)
);

create index gvi_research_journal_recent
    on public.gvi_research_journal (user_id, saved_at desc, run_id desc);

alter table public.gvi_research_journal enable row level security;
revoke all on public.gvi_research_journal from public, anon, authenticated, service_role;

create policy research_journal_read_own on public.gvi_research_journal
    for select to authenticated
    using (user_id = (select auth.uid()) and (select auth.jwt()->>'is_anonymous') = 'false');

create policy research_journal_add_own on public.gvi_research_journal
    for insert to authenticated
    with check (user_id = (select auth.uid()) and (select auth.jwt()->>'is_anonymous') = 'false');

commit;
