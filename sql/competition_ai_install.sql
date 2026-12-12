begin;

create table gvi_competition_private.ai_jobs (
    id uuid primary key default gen_random_uuid(),
    event_id uuid not null,
    entrant_id uuid not null,
    symbol text not null,
    trading_day date not null,
    quote_observed_at timestamptz not null,
    evidence jsonb not null,
    ai_mode text not null check (ai_mode in ('analysis','approval','autonomous')),
    rule_version text not null,
    model text not null,
    max_order_shares integer not null,
    status text not null default 'queued' check (status in (
        'queued','working','analysis','approval','hold','declined','executed','rejected','failed'
    )),
    lease_token uuid,
    lease_until timestamptz,
    attempts integer not null default 0,
    ready_at timestamptz not null default clock_timestamp(),
    action text check (action in ('buy','sell','hold')),
    shares integer,
    error_code text,
    reviewed_at timestamptz,
    approved boolean,
    fill jsonb,
    created_at timestamptz not null default clock_timestamp(),
    foreign key(event_id, entrant_id) references gvi_competition_private.entrants(event_id, id),
    unique(event_id, entrant_id, symbol, trading_day)
);
create index competition_ai_queue on gvi_competition_private.ai_jobs (status, lease_until, created_at);
create index competition_ai_owner on gvi_competition_private.ai_jobs (event_id, entrant_id, created_at desc);
alter table gvi_competition_private.ai_jobs enable row level security;
revoke all on gvi_competition_private.ai_jobs from public, anon, authenticated, service_role;

create function gvi_competition_private.claim_ai_jobs(p_limit integer)
returns jsonb language plpgsql security definer set search_path = ''
as $$
declare checked_at timestamptz := clock_timestamp();
declare trade_day date := (checked_at at time zone 'Asia/Taipei')::date;
declare output jsonb;
begin
    if p_limit is null or p_limit not between 1 and 25 then
        raise exception using errcode = '22023', message = 'AI 批次上限為 1 至 25 筆';
    end if;
    if not gvi_platform_access_private.allowed('competition',null) then return '[]'; end if;
    perform 1 from gvi_competition_private.settings where singleton and ai_worker_enabled for share;
    if not found then
        return '[]';
    end if;
    update gvi_competition_private.ai_jobs j set status = 'failed', error_code = 'expired',
        lease_token = null, lease_until = null
        where (j.status = 'queued' or (j.status = 'working' and j.lease_until <= checked_at))
            and (j.attempts >= 3 or not exists (
                select 1 from gvi_competition_private.events e
                where e.id = j.event_id and e.state = 'running' and checked_at < e.ends_at
            ) or j.trading_day <> trade_day);
    insert into gvi_competition_private.ai_jobs (
        event_id, entrant_id, symbol, trading_day, quote_observed_at, evidence,
        ai_mode, rule_version, model, max_order_shares, ready_at
    )
    select e.id, r.id, q.symbol, q.trading_day, q.observed_at,
        jsonb_build_object('symbol', q.symbol, 'trading_day', q.trading_day, 'price', q.price::text,
            'source', q.source, 'observed_at', q.observed_at, 'history',
            (select coalesce(jsonb_agg(jsonb_build_object('trading_day', h.trading_day,
                'price', h.price::text, 'source', h.source) order by h.trading_day), '[]')
                from (select past.trading_day, past.price, past.source
                    from gvi_simulation_private.official_closes past
                    where past.symbol = q.symbol and past.trading_day < q.trading_day
                        and past.observed_at <= q.observed_at
                    order by past.trading_day desc limit 20) h)),
        r.ai_mode, e.rule_version, e.ai_model, bounds.max_order_shares, checked_at
    from gvi_competition_private.events e
    join gvi_competition_private.entrants r on r.event_id = e.id and r.qualified
    join gvi_competition_private.locked_trade_rules bounds on bounds.event_id = e.id
    join gvi_simulation_private.official_closes q on q.symbol = bounds.symbol and q.trading_day = trade_day
    where e.kind = 'trading' and e.state = 'running' and e.ai_model is not null
        and e.starts_at <= checked_at and checked_at < e.ends_at
        and q.observed_at between e.starts_at and checked_at
        and ((q.trading_day + time '13:33') at time zone 'Asia/Taipei') >= e.starts_at
        and (r.bot_key is not null or exists (select 1 from auth.users u where u.id = r.user_id))
        and gvi_platform_access_private.allowed('competition',r.user_id)
        and not exists (select 1 from gvi_competition_private.ai_jobs j where
            j.event_id = e.id and j.entrant_id = r.id and j.symbol = q.symbol and j.trading_day = trade_day)
    order by e.id, r.id, q.symbol
    limit p_limit
    on conflict (event_id, entrant_id, symbol, trading_day) do nothing;

    with available as (
        select j.id from gvi_competition_private.ai_jobs j
        join gvi_competition_private.events e on e.id = j.event_id
        join gvi_competition_private.entrants r on r.id = j.entrant_id and r.event_id = j.event_id
        where (j.status = 'queued' or (j.status = 'working' and j.lease_until <= checked_at))
            and j.attempts < 3 and j.trading_day = trade_day
            and j.ready_at <= checked_at
            and e.state = 'running' and checked_at < e.ends_at
            and gvi_platform_access_private.allowed('competition',r.user_id)
        order by j.created_at, j.id limit p_limit for update of j skip locked
    ), claimed as (
        update gvi_competition_private.ai_jobs j set
            status = 'working', lease_token = gen_random_uuid(), lease_until = clock_timestamp()+interval '10 minutes',
            attempts = j.attempts + 1
        from available where j.id = available.id returning j.*
    )
    select coalesce(jsonb_agg(jsonb_build_object(
        'id', id, 'lease_token', lease_token, 'model', model, 'evidence', evidence,
        'max_order_shares', max_order_shares
    )), '[]') into output from claimed;
    return output;
end;
$$;

create function gvi_competition_private.apply_ai_job(p_job uuid)
returns text language plpgsql security invoker set search_path = ''
as $$
declare job gvi_competition_private.ai_jobs;
declare entrant gvi_competition_private.entrants;
declare receipt jsonb;
declare actor uuid;
begin
    select * into strict job from gvi_competition_private.ai_jobs where id = p_job for update;
    select * into strict entrant from gvi_competition_private.entrants
        where event_id = job.event_id and id = job.entrant_id and qualified;
    if job.action not in ('buy','sell') or entrant.ai_mode <> job.ai_mode
        or not ((job.ai_mode = 'autonomous' and job.status = 'working')
            or (job.ai_mode = 'approval' and job.status = 'approval' and job.approved is true))
        or (entrant.user_id is not null and not exists (select 1 from auth.users where id = entrant.user_id)) then
        raise exception using errcode = '42501', message = '競賽 AI 未獲此筆委託授權';
    end if;
    actor := coalesce(entrant.user_id, entrant.id);
    begin
        receipt := gvi_competition_private.place_trade_for_owner(actor, job.event_id, job.id, job.symbol,
            job.action, job.shares, job.trading_day, job.quote_observed_at);
    exception
        when sqlstate '22023' or insufficient_privilege then
            update gvi_competition_private.ai_jobs set status = 'rejected', error_code = 'execution_rule'
                where id = job.id;
            return 'rejected';
    end;
    update gvi_competition_private.ai_jobs set status = 'executed', fill = receipt where id = job.id;
    return 'executed';
end;
$$;

create function gvi_competition_private.finish_ai_job(
    p_job uuid, p_lease uuid, p_model text, p_action text, p_shares integer, p_failed boolean
)
returns text language plpgsql security definer set search_path = ''
as $$
declare job gvi_competition_private.ai_jobs;
declare result text;
begin
    perform 1 from gvi_competition_private.settings where singleton and ai_worker_enabled for share;
    if not found then
        raise exception using errcode = '42501', message = '競賽 AI 已停用';
    end if;
    select * into job from gvi_competition_private.ai_jobs where id = p_job for update;
    if not found or job.status <> 'working' or p_lease is null or job.lease_token is distinct from p_lease
        or job.lease_until <= clock_timestamp() or job.model is distinct from p_model then
        raise exception using errcode = '42501', message = 'AI 工作租約或模型不符';
    end if;
    if not exists (select 1 from gvi_competition_private.events e
        where e.id = job.event_id and e.state = 'running' and clock_timestamp() < e.ends_at) then
        update gvi_competition_private.ai_jobs set status = 'failed', error_code = 'event_closed',
            lease_token = null, lease_until = null where id = job.id;
        return 'failed';
    end if;
    if p_failed is true then
        result := case when job.attempts < 3 then 'queued' else 'failed' end;
        update gvi_competition_private.ai_jobs set status = result, error_code = 'provider_failure',
            ready_at = clock_timestamp() + interval '1 minute' * attempts,
            lease_token = null, lease_until = null where id = job.id;
        return result;
    end if;
    if p_failed is null or p_action is null or p_action not in ('buy','sell','hold') or p_shares is null
        or (p_action = 'hold' and p_shares <> 0)
        or (p_action <> 'hold' and (p_shares not between 1 and job.max_order_shares
            or jsonb_array_length(job.evidence->'history') = 0)) then
        raise exception using errcode = '22023', message = '競賽 AI 回傳無效';
    end if;
    result := case when p_action = 'hold' then 'hold'
        when job.ai_mode = 'autonomous' then 'working' else job.ai_mode end;
    update gvi_competition_private.ai_jobs set status = result, action = p_action, shares = p_shares,
        error_code = null, lease_token = null, lease_until = null where id = job.id;
    if result = 'working' then
        return gvi_competition_private.apply_ai_job(job.id);
    end if;
    return result;
end;
$$;

create function gvi_competition_private.review_ai_job(p_event uuid, p_job uuid, p_approve boolean)
returns text language plpgsql security definer set search_path = ''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
declare job gvi_competition_private.ai_jobs;
begin
    perform gvi_platform_access_private.require_access('competition',owner_id);
    perform 1 from gvi_competition_private.settings where singleton and ai_worker_enabled for share;
    if not found then
        raise exception using errcode = '42501', message = '競賽 AI 已停用';
    end if;
    select j.* into job from gvi_competition_private.ai_jobs j
    join gvi_competition_private.entrants r on r.event_id = j.event_id and r.id = j.entrant_id
    where j.id = p_job and j.event_id = p_event and r.user_id = owner_id and r.qualified
        and r.ai_mode = 'approval' and j.ai_mode = 'approval' for update of j;
    if not found or p_approve is null then
        raise exception using errcode = '42501', message = '查無可核准的競賽 AI 委託';
    end if;
    if job.reviewed_at is not null then
        if job.approved is distinct from p_approve then
            raise exception using errcode = '22023', message = '本筆委託已完成審核，不可變更';
        end if;
        return job.status;
    end if;
    if job.status <> 'approval' then
        raise exception using errcode = '42501', message = '本筆委託未進入人工核准';
    end if;
    update gvi_competition_private.ai_jobs set approved = p_approve, reviewed_at = clock_timestamp()
        where id = job.id;
    if p_approve then
        return gvi_competition_private.apply_ai_job(job.id);
    end if;
    update gvi_competition_private.ai_jobs set status = 'declined' where id = job.id;
    return 'declined';
end;
$$;

create function gvi_competition_private.my_ai_jobs(p_event uuid)
returns jsonb language plpgsql stable security definer set search_path = ''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
begin
    perform gvi_platform_access_private.require_access('competition',owner_id);
    return (select coalesce(jsonb_agg(to_jsonb(j) - array['lease_token','lease_until','entrant_id']
        order by j.created_at desc, j.id), '[]')
        from (select candidate.* from gvi_competition_private.ai_jobs candidate
        join gvi_competition_private.entrants r on r.event_id = candidate.event_id and r.id = candidate.entrant_id
        where candidate.event_id = p_event and r.user_id = owner_id order by candidate.created_at desc, candidate.id
        limit 50) j);
end;
$$;

create function public.gvi_my_competition_ai_jobs(p_event uuid)
returns jsonb language sql stable security invoker set search_path = ''
as $$ select gvi_competition_private.my_ai_jobs(p_event); $$;

create function public.gvi_review_competition_ai_job(p_event uuid, p_job uuid, p_approve boolean)
returns text language sql security invoker set search_path = ''
as $$ select gvi_competition_private.review_ai_job(p_event, p_job, p_approve); $$;

revoke execute on function gvi_competition_private.claim_ai_jobs(integer),
    gvi_competition_private.finish_ai_job(uuid, uuid, text, text, integer, boolean),
    gvi_competition_private.apply_ai_job(uuid),
    gvi_competition_private.review_ai_job(uuid, uuid, boolean),
    gvi_competition_private.my_ai_jobs(uuid),
    public.gvi_review_competition_ai_job(uuid, uuid, boolean),
    public.gvi_my_competition_ai_jobs(uuid)
    from public, anon, authenticated, service_role;

commit;
