begin;

create table gvi_account_private.deletion_requests (
    user_id uuid not null references auth.users(id) on delete cascade,
    request_id uuid not null,
    state text not null default 'pending' check (state in ('pending','withdrawn')),
    requested_at timestamptz not null default clock_timestamp(),
    withdrawn_at timestamptz,
    primary key(user_id, request_id),
    check ((state = 'withdrawn') = (withdrawn_at is not null)),
    check (withdrawn_at is null or withdrawn_at >= requested_at)
);
create unique index one_pending_account_deletion
    on gvi_account_private.deletion_requests(user_id) where state='pending';
create index recent_account_deletion_requests
    on gvi_account_private.deletion_requests(user_id, requested_at desc, request_id desc);
alter table gvi_account_private.deletion_requests enable row level security;
revoke all on gvi_account_private.deletion_requests from public, anon, authenticated, service_role;

create function gvi_account_private.account_deletion_status()
returns jsonb
language plpgsql stable security definer
set search_path = ''
as $$
declare
    owner_id uuid := gvi_simulation_private.verified_owner();
    result jsonb;
begin
    perform gvi_account_private.require_live_session();
    select jsonb_build_object(
        'id', r.request_id, 'state', r.state, 'requested_at', r.requested_at, 'withdrawn_at', r.withdrawn_at
    ) into result
    from gvi_account_private.deletion_requests r where r.user_id = owner_id
    order by (r.state = 'pending') desc, r.requested_at desc, r.request_id desc limit 1;
    return jsonb_build_object('account_id', owner_id, 'request', result);
end;
$$;

create function gvi_account_private.request_account_deletion(p_request uuid, p_confirmed boolean)
returns jsonb
language plpgsql security definer
set search_path = ''
as $$
declare
    owner_id uuid := gvi_simulation_private.verified_owner();
    row_result gvi_account_private.deletion_requests;
begin
    perform gvi_account_private.require_live_session();
    if p_request is null or p_confirmed is distinct from true then
        raise invalid_parameter_value;
    end if;
    if not exists (select 1 from auth.sessions s
        where s.user_id = owner_id and s.id = (auth.jwt()->>'session_id')::uuid
          and s.created_at >= statement_timestamp() - interval '5 minutes') then
        raise insufficient_privilege;
    end if;
    perform pg_advisory_xact_lock(hashtextextended('gvi own deletion:' || owner_id::text,0));
    select r.* into row_result from gvi_account_private.deletion_requests r
    where r.user_id = owner_id and (r.request_id = p_request or r.state = 'pending')
    order by (r.request_id = p_request) desc limit 1;
    if not found then
        insert into gvi_account_private.deletion_requests(user_id, request_id)
        values (owner_id, p_request) returning * into row_result;
    end if;
    return jsonb_build_object('account_id', owner_id, 'request', jsonb_build_object(
        'id', row_result.request_id, 'state', row_result.state,
        'requested_at', row_result.requested_at, 'withdrawn_at', row_result.withdrawn_at));
end;
$$;

create function gvi_account_private.withdraw_account_deletion(p_request uuid)
returns jsonb
language plpgsql security definer
set search_path = ''
as $$
declare
    owner_id uuid := gvi_simulation_private.verified_owner();
    row_result gvi_account_private.deletion_requests;
begin
    perform gvi_account_private.require_live_session();
    if p_request is null then
        raise invalid_parameter_value;
    end if;
    perform pg_advisory_xact_lock(hashtextextended('gvi own deletion:' || owner_id::text,0));
    update gvi_account_private.deletion_requests
    set state = 'withdrawn', withdrawn_at = clock_timestamp()
    where user_id = owner_id and request_id = p_request and state = 'pending'
    returning * into row_result;
    if not found then
        select r.* into row_result from gvi_account_private.deletion_requests r
        where r.user_id = owner_id and r.request_id = p_request and r.state = 'withdrawn';
        if not found then
            raise insufficient_privilege;
        end if;
    end if;
    return jsonb_build_object('account_id', owner_id, 'request', jsonb_build_object(
        'id', row_result.request_id, 'state', row_result.state,
        'requested_at', row_result.requested_at, 'withdrawn_at', row_result.withdrawn_at));
end;
$$;

create function public.gvi_account_deletion_status()
returns jsonb language sql stable security invoker set search_path = ''
as $$ select gvi_account_private.account_deletion_status(); $$;

create function public.gvi_request_account_deletion(p_request uuid, p_confirmed boolean)
returns jsonb language sql security invoker set search_path = ''
as $$ select gvi_account_private.request_account_deletion(p_request,p_confirmed); $$;

create function public.gvi_withdraw_account_deletion(p_request uuid)
returns jsonb language sql security invoker set search_path = ''
as $$ select gvi_account_private.withdraw_account_deletion(p_request); $$;

revoke all on function public.gvi_account_deletion_status(),
    public.gvi_request_account_deletion(uuid,boolean), public.gvi_withdraw_account_deletion(uuid),
    gvi_account_private.account_deletion_status(), gvi_account_private.request_account_deletion(uuid,boolean),
    gvi_account_private.withdraw_account_deletion(uuid)
from public, anon, authenticated, service_role;

commit;
