begin;
create table if not exists public.gvi_account_research_notes (
    user_id uuid not null default auth.uid() references auth.users(id) on delete cascade,
    kind text not null check (kind in ('watch', 'holding')),
    item text not null check (length(item) between 1 and 64),
    note text not null check (length(note) <= 2000),
    target numeric check (target > 0 and target <= 1000000000),
    grid_low numeric check (grid_low > 0 and grid_low <= 1000000000),
    grid_high numeric check (grid_high > 0 and grid_high <= 1000000000),
    primary key (user_id, kind, item),
    check ((kind = 'watch' and item ~ '^[A-Z0-9^][A-Z0-9^.=/-]{0,23}$') or
           (kind = 'holding' and item ~ '^[1-9][0-9]{0,18}:[A-Z0-9^.][A-Z0-9^.=/-]{0,23}$')),
    check ((grid_low is null and grid_high is null) or
           (grid_low is not null and grid_high is not null and grid_low < grid_high)),
    check (kind = 'watch' or (target is null and grid_low is null and grid_high is null))
);
alter table public.gvi_account_research_notes enable row level security;
revoke all on public.gvi_account_research_notes from public, anon, authenticated, service_role;
revoke insert (kind, item, note, target, grid_low, grid_high), update (note, target, grid_low, grid_high)
on public.gvi_account_research_notes from public, anon, authenticated, service_role;
drop policy if exists research_note_read_self on public.gvi_account_research_notes;
create policy research_note_read_self on public.gvi_account_research_notes for select to authenticated
using ((select auth.uid()) = user_id);
drop policy if exists research_note_insert_self on public.gvi_account_research_notes;
create policy research_note_insert_self on public.gvi_account_research_notes for insert to authenticated
with check ((select auth.uid()) = user_id);
drop policy if exists research_note_update_self on public.gvi_account_research_notes;
create policy research_note_update_self on public.gvi_account_research_notes for update to authenticated
using ((select auth.uid()) = user_id) with check ((select auth.uid()) = user_id);
drop policy if exists research_note_delete_self on public.gvi_account_research_notes;
create policy research_note_delete_self on public.gvi_account_research_notes for delete to authenticated
using ((select auth.uid()) = user_id);
create or replace function public.gvi_read_account_research_note(p_kind text, p_item text)
returns jsonb language sql stable security invoker set search_path = '' as $$
    select jsonb_build_object('note', note, 'target', target, 'grid_low', grid_low, 'grid_high', grid_high)
    from public.gvi_account_research_notes where user_id = (select auth.uid())
    and kind = p_kind and item = p_item
$$;
create or replace function public.gvi_save_account_research_note(
    p_kind text, p_item text, p_note text, p_target numeric, p_grid_low numeric, p_grid_high numeric)
returns jsonb language plpgsql security invoker set search_path = '' as $$
begin
    if p_note = '' and p_target is null and p_grid_low is null and p_grid_high is null then
        delete from public.gvi_account_research_notes where user_id = (select auth.uid())
        and kind = p_kind and item = p_item;
    else
        insert into public.gvi_account_research_notes (kind, item, note, target, grid_low, grid_high)
        values (p_kind, p_item, p_note, p_target, p_grid_low, p_grid_high)
        on conflict (user_id, kind, item) do update set
        note = excluded.note, target = excluded.target, grid_low = excluded.grid_low, grid_high = excluded.grid_high;
    end if;
    return '{"saved":true}'::jsonb;
end
$$;
revoke all on function public.gvi_read_account_research_note(text,text),
public.gvi_save_account_research_note(text,text,text,numeric,numeric,numeric) from public, anon, authenticated, service_role;
-- Use the pre-existing Data API schema; do not expose public or grant schema privileges.
-- Installation deliberately fails atomically if that prerequisite is missing.
create or replace function gvi_portfolio_api.gvi_read_account_research_note(p_kind text, p_item text)
returns jsonb language sql stable security invoker set search_path = '' as $$
    select public.gvi_read_account_research_note(p_kind, p_item)
$$;
create or replace function gvi_portfolio_api.gvi_save_account_research_note(p_kind text, p_item text, p_note text, p_target numeric, p_grid_low numeric, p_grid_high numeric)
returns jsonb language sql security invoker set search_path = '' as $$
    select public.gvi_save_account_research_note(p_kind, p_item, p_note, p_target, p_grid_low, p_grid_high)
$$;
revoke all on function gvi_portfolio_api.gvi_read_account_research_note(text, text),
    gvi_portfolio_api.gvi_save_account_research_note(text, text, text, numeric, numeric, numeric)
    from public, anon, authenticated, service_role;
notify pgrst, 'reload schema';
commit;
