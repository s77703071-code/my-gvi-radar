begin;

-- Independently enabled. Account deletion cascades without exposing API keys or ledgers.
create table if not exists public.gvi_account_watchlists (
    user_id uuid primary key default auth.uid() references auth.users(id) on delete cascade,
    codes text[] not null check (
        array_ndims(codes) = 1 and array_lower(codes, 1) = 1
        and cardinality(codes) = 12 and array_position(codes, null) is null
        and array_to_string(codes, ',') ~ '^([A-Z0-9][A-Z0-9.=^-]{0,23}|\^[A-Z0-9][A-Z0-9.=^-]{0,22}|)(,([A-Z0-9][A-Z0-9.=^-]{0,23}|\^[A-Z0-9][A-Z0-9.=^-]{0,22}|)){11}$'
    ),
    revision bigint not null check (revision >= 1)
);
alter table public.gvi_account_watchlists enable row level security;
revoke all on public.gvi_account_watchlists from public, anon, authenticated, service_role;
revoke insert (codes, revision), update (codes, revision)
on public.gvi_account_watchlists from public, anon, authenticated, service_role;

drop policy if exists gvi_watchlist_read_self on public.gvi_account_watchlists;
create policy gvi_watchlist_read_self on public.gvi_account_watchlists for select to authenticated
using ((select auth.uid()) = user_id);
drop policy if exists gvi_watchlist_insert_self on public.gvi_account_watchlists;
create policy gvi_watchlist_insert_self on public.gvi_account_watchlists for insert to authenticated
with check ((select auth.uid()) = user_id);
drop policy if exists gvi_watchlist_update_self on public.gvi_account_watchlists;
create policy gvi_watchlist_update_self on public.gvi_account_watchlists for update to authenticated
using ((select auth.uid()) = user_id) with check ((select auth.uid()) = user_id);

create or replace function public.gvi_read_account_watchlist()
returns jsonb language sql stable security invoker set search_path = '' as $$
    select coalesce((
        select jsonb_build_object('codes', codes, 'revision', revision)
        from public.gvi_account_watchlists
        where user_id = (select auth.uid())
    ), '{"codes":null,"revision":0}'::jsonb)
$$;

create or replace function public.gvi_save_account_watchlist(p_codes text[], p_revision bigint)
returns jsonb language plpgsql security invoker set search_path = '' as $$
declare
    v_user uuid := auth.uid();
    v_revision bigint;
begin
    if v_user is null or p_revision is null or p_revision < 0
        or p_revision >= 9007199254740991 then
        raise exception 'Invalid watchlist request' using errcode = '22023';
    end if;
    if p_revision = 0 then
        insert into public.gvi_account_watchlists(codes, revision)
        values (p_codes, 1) on conflict do nothing returning revision into v_revision;
    else
        update public.gvi_account_watchlists set codes = p_codes, revision = p_revision + 1
        where user_id = v_user and revision = p_revision returning revision into v_revision;
    end if;
    if v_revision is null then
        return jsonb_build_object('status', 'conflict');
    end if;
    return jsonb_build_object('status', 'saved', 'revision', v_revision);
end
$$;
revoke all on function public.gvi_read_account_watchlist(),
    public.gvi_save_account_watchlist(text[], bigint) from public, anon, authenticated, service_role;
-- Use the pre-existing Data API schema; do not expose public or grant schema privileges.
-- Installation deliberately fails atomically if that prerequisite is missing.
create or replace function gvi_portfolio_api.gvi_read_account_watchlist()
returns jsonb language sql stable security invoker set search_path = '' as $$
    select public.gvi_read_account_watchlist()
$$;
create or replace function gvi_portfolio_api.gvi_save_account_watchlist(p_codes text[], p_revision bigint)
returns jsonb language sql security invoker set search_path = '' as $$
    select public.gvi_save_account_watchlist(p_codes, p_revision)
$$;
revoke all on function gvi_portfolio_api.gvi_read_account_watchlist(),
    gvi_portfolio_api.gvi_save_account_watchlist(text[], bigint)
    from public, anon, authenticated, service_role;
notify pgrst, 'reload schema';
commit;
