begin;

create schema gvi_account_private;
revoke all on schema gvi_account_private from public, anon, authenticated, service_role;

create table gvi_account_private.reauthentication (
    user_id uuid primary key references auth.users(id) on delete cascade,
    required_after timestamptz not null,
    erasure_request uuid
);
alter table gvi_account_private.reauthentication enable row level security;
revoke all on gvi_account_private.reauthentication from public, anon, authenticated, service_role;

create function gvi_account_private.require_reauthentication(p_owner uuid)
returns timestamptz
language plpgsql security invoker
set search_path = ''
as $$
declare cutoff timestamptz := clock_timestamp();
begin
    if not exists (
        select 1 from auth.users
        where id = p_owner and deleted_at is null and banned_until > cutoff
        for update
    ) then
        raise invalid_parameter_value using message = 'Account must be suspended before requesting reauthentication';
    end if;
    insert into gvi_account_private.reauthentication(user_id, required_after)
    values (p_owner, cutoff)
    on conflict (user_id) do update set required_after = greatest(
        gvi_account_private.reauthentication.required_after, excluded.required_after)
    returning required_after into cutoff;
    return cutoff;
end;
$$;
revoke all on function gvi_account_private.require_reauthentication(uuid)
from public, anon, authenticated, service_role;

create function gvi_account_private.require_live_session()
returns void
language plpgsql stable security definer
set search_path = ''
as $$
declare
    claims jsonb := auth.jwt();
    owner_id uuid;
    session_key text;
begin
    if claims->>'role' is distinct from 'authenticated' then
        return;
    end if;

    owner_id := auth.uid();
    session_key := claims->>'session_id';
    if owner_id is null or claims->>'is_anonymous' is distinct from 'false'
        or session_key is null
        or session_key !~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$' then
        raise insufficient_privilege;
    end if;

    if not exists (
        select 1 from auth.users u
        join auth.sessions s on s.user_id = u.id and s.id = session_key::uuid
        left join gvi_account_private.reauthentication r on r.user_id = u.id
        where u.id = owner_id and u.deleted_at is null and not u.is_anonymous
            and (u.banned_until is null or u.banned_until <= statement_timestamp())
            and (s.not_after is null or s.not_after > statement_timestamp())
            and (r.required_after is null or s.created_at > r.required_after)
            and r.erasure_request is null
    ) then
        raise insufficient_privilege;
    end if;
end;
$$;

create function public.gvi_account_session_check()
returns boolean
language plpgsql stable security invoker
set search_path = ''
as $$
begin
    if (auth.jwt()->>'role') is distinct from 'authenticated' then
        raise insufficient_privilege;
    end if;
    perform gvi_account_private.require_live_session();
    return true;
end;
$$;

revoke all on function public.gvi_account_session_check(), gvi_account_private.require_live_session()
from public, anon, authenticated, service_role;

commit;
