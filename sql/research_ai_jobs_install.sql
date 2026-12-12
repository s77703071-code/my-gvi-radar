begin;

create schema gvi_research_ai_private;
revoke all on schema gvi_research_ai_private from public,anon,authenticated,service_role;

create table gvi_research_ai_private.settings (
    singleton boolean primary key default true check(singleton),
    enabled boolean not null default false
);
insert into gvi_research_ai_private.settings default values;

create table gvi_research_ai_private.jobs (
    id uuid primary key default gen_random_uuid(),
    user_id uuid not null,
    run_id uuid not null,
    quote jsonb not null,
    state text not null default 'queued' check(state in ('queued','running','completed','failed','cancelled')),
    requested_at timestamptz not null default clock_timestamp(),
    next_attempt timestamptz not null default clock_timestamp(),
    attempts smallint not null default 0 check(attempts between 0 and 3),
    lease uuid,
    lease_until timestamptz,
    completed_at timestamptz,
    result jsonb,
    unique(user_id,run_id),
    foreign key(user_id,run_id) references public.gvi_research_journal(user_id,run_id) on delete cascade,
    check ((state='running')=(lease is not null and lease_until is not null)),
    check ((lease is null)=(lease_until is null)),
    check ((state in ('completed','failed','cancelled'))=(completed_at is not null)),
    check ((state='completed')=(result is not null))
);
create index research_ai_jobs_due on gvi_research_ai_private.jobs(next_attempt,id)
where state in ('queued','running');
create index research_ai_recent on gvi_research_ai_private.jobs(user_id,requested_at desc);
alter table gvi_research_ai_private.jobs enable row level security;
alter table gvi_research_ai_private.settings enable row level security;
revoke all on all tables in schema gvi_research_ai_private from public,anon,authenticated,service_role;

create function gvi_research_ai_private.submit(p_run uuid)
returns uuid language plpgsql security definer set search_path=''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
declare current_id uuid;
declare ticker text;
declare session_day text;
declare trading_date date;
declare trusted_quote jsonb;
begin
    perform gvi_platform_access_private.require_access('notifications',owner_id);
    if not exists(select 1 from gvi_research_ai_private.settings where singleton and enabled for share) then
        raise insufficient_privilege;
    end if;
    perform pg_advisory_xact_lock(hashtextextended('gvi background research:' || owner_id::text,0));
    select j.id into current_id from gvi_research_ai_private.jobs j where j.user_id=owner_id and j.run_id=p_run;
    if found then
        return current_id;
    end if;
    select j.snapshot->>'symbol',j.snapshot#>>'{quote,as_of}' into ticker,session_day
    from public.gvi_research_journal j where j.user_id=owner_id and j.run_id=p_run for key share;
    if not found or session_day is null or session_day !~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'
        or not pg_input_is_valid(session_day,'date') then
        raise invalid_parameter_value using message='目前沒有可核對日期的研究行情';
    end if;
    trading_date := session_day::date;
    if trading_date>(statement_timestamp() at time zone 'Asia/Taipei')::date then
        raise invalid_parameter_value;
    end if;

    if gvi_market_close_private.valid_taiwan_symbol(ticker) then
        select jsonb_build_object('symbol',q.symbol,'day',q.trading_day,'price',q.price::text,'currency','TWD',
                    'source',case when right(q.symbol,4)='.TWO' then '櫃買中心正式收盤' else '臺灣證券交易所正式收盤' end,
                    'status','available') into trusted_quote
        from gvi_market_close_private.closes q
        where q.symbol=ticker and q.trading_day=trading_date and q.observed_at<=statement_timestamp()
            and q.price>0 and q.price::text not in ('NaN','Infinity','-Infinity')
        order by q.observed_at desc limit 1;
    else
        select jsonb_build_object('symbol',q.symbol,'day',q.trading_day,'price',q.price::text,'currency','USD',
                    'source',case q.market when 'XNAS' then 'Nasdaq 正式收盤' else 'NYSE 正式收盤' end,
                    'status','available') into trusted_quote
        from gvi_market_close_private.us_closes q
        where q.symbol=replace(ticker,'-','.') and q.trading_day=trading_date and q.observed_at<=statement_timestamp()
        order by q.observed_at desc limit 1;
    end if;
    if trusted_quote is null then
        raise invalid_parameter_value using message='尚無同一交易日的共用正式收盤資料';
    end if;
    if (select count(*) from gvi_research_ai_private.jobs j where j.user_id=owner_id
        and j.requested_at>=statement_timestamp()-interval '24 hours')>=3 then
        raise invalid_parameter_value using message='近期的背景解讀已達啟用上限';
    end if;
    insert into gvi_research_ai_private.jobs(user_id,run_id,quote)
    values(owner_id,p_run,trusted_quote) returning id into current_id;
    return current_id;
end;
$$;

create function gvi_research_ai_private.member_jobs(p_job uuid default null)
returns jsonb language plpgsql stable security definer set search_path=''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
begin
    perform gvi_platform_access_private.require_access('notifications',owner_id);
    return (select coalesce(jsonb_agg(to_jsonb(j)-array['user_id','lease','lease_until','next_attempt']
                                      order by j.requested_at desc,j.id),'[]')
            from (select * from gvi_research_ai_private.jobs where user_id=owner_id and (p_job is null or id=p_job)
                  order by requested_at desc,id limit 30) j);
end;
$$;

create function gvi_research_ai_private.cancel(p_job uuid)
returns boolean language plpgsql security definer set search_path=''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
begin
    perform gvi_platform_access_private.require_access('notifications',owner_id);
    update gvi_research_ai_private.jobs set state='cancelled',completed_at=clock_timestamp(),
        lease=null,lease_until=null where id=p_job and user_id=owner_id and state in ('queued','running');
    return found;
end;
$$;

create function gvi_research_ai_private.claim()
returns jsonb language plpgsql security definer set search_path=''
as $$
declare checked_at timestamptz := clock_timestamp();
declare job gvi_research_ai_private.jobs;
begin
    if not exists(select 1 from gvi_research_ai_private.settings where singleton and enabled for share) then
        return null;
    end if;
    update gvi_research_ai_private.jobs set state='failed',completed_at=checked_at,lease=null,lease_until=null
    where state='running' and lease_until<=checked_at and attempts>=3;
    select j.* into job from gvi_research_ai_private.jobs j join auth.users u on u.id=j.user_id
    where ((j.state='queued' and j.next_attempt<=checked_at) or (j.state='running' and j.lease_until<=checked_at))
        and j.attempts<3 and u.deleted_at is null and (u.banned_until is null or u.banned_until<=checked_at)
        and gvi_platform_access_private.allowed('notifications',j.user_id)
    order by j.next_attempt,j.id limit 1 for update of j skip locked;
    if not found then
        return null;
    end if;
    update gvi_research_ai_private.jobs set state='running',attempts=attempts+1,
        lease=gen_random_uuid(),lease_until=checked_at+interval '2 minutes'
    where id=job.id returning * into job;
    return jsonb_build_object('job_id',job.id,'lease',job.lease,'quote',job.quote);
end;
$$;

create function gvi_research_ai_private.finish(p_job uuid,p_lease uuid,p_outcome text,p_result jsonb)
returns text language plpgsql security definer set search_path=''
as $$
declare checked_at timestamptz := clock_timestamp();
declare job gvi_research_ai_private.jobs;
declare allowlist constant text[] := array['price_history','session','company_disclosures','market_context','liquidity','costs'];
begin
    if not exists(select 1 from gvi_research_ai_private.settings where singleton and enabled for share) then
        return 'paused';
    end if;
    select j.* into job from gvi_research_ai_private.jobs j where j.id=p_job and j.lease=p_lease
        and j.state='running' and j.lease_until>checked_at for update;
    if not found then
        return 'stale';
    end if;
    if p_outcome='completed' then
        if p_result is null or jsonb_typeof(p_result) is distinct from 'object'
            or p_result->>'model' is null or p_result->>'model' !~ '^gemini-[A-Za-z0-9._-]{1,65}$'
            or jsonb_typeof(p_result->'checks') is distinct from 'array' then
            raise invalid_parameter_value;
        end if;
        if (select count(*) from jsonb_object_keys(p_result))<>2
            or jsonb_array_length(p_result->'checks') not between 2 and 3
            or (select count(distinct item) from jsonb_array_elements(p_result->'checks') c(item))<>jsonb_array_length(p_result->'checks')
            or exists(select 1 from jsonb_array_elements(p_result->'checks') c(item)
                      where jsonb_typeof(item)<>'string' or not (item#>>'{}')=any(allowlist)) then
            raise invalid_parameter_value;
        end if;
    elsif p_outcome is null or p_outcome not in ('retry','failed') or p_result is not null then
        raise invalid_parameter_value;
    end if;
    update gvi_research_ai_private.jobs j
    set state=case when p_outcome='retry' then case when job.attempts<3 then 'queued' else 'failed' end else p_outcome end,
        lease=null,lease_until=null,next_attempt=checked_at+interval '10 minutes',
        completed_at=case when p_outcome='retry' and job.attempts<3 then null else checked_at end,
        result=p_result where j.id=job.id returning j.* into job;
    return job.state;
end;
$$;

alter function gvi_notification_private.inbox_events(uuid) rename to inbox_events_before_research_ai;
create function gvi_notification_private.inbox_events(p_owner uuid)
returns table(event_key text,kind text,title text,detail text,occurred_at timestamptz,destination text)
language sql stable security invoker set search_path=''
as $$
    select * from gvi_notification_private.inbox_events_before_research_ai(p_owner)
    union all
    select 'research-ai-job:' || j.id,'ai','Gemini 背景解讀完成',
           (j.quote->>'symbol') || ' · 公開收盤查核項目已保存，待人工覆核。',
           j.completed_at,'research_ai_job'
    from gvi_research_ai_private.jobs j where j.user_id=p_owner and j.state='completed'
      and exists(select 1 from gvi_research_ai_private.settings where singleton and enabled);
$$;

create function public.gvi_submit_research_ai_job(p_run uuid) returns uuid
language sql security invoker set search_path='' as $$ select gvi_research_ai_private.submit(p_run); $$;
create function public.gvi_research_ai_jobs(p_job uuid default null) returns jsonb
language sql stable security invoker set search_path='' as $$ select gvi_research_ai_private.member_jobs(p_job); $$;
create function public.gvi_cancel_research_ai_job(p_job uuid) returns boolean
language sql security invoker set search_path='' as $$ select gvi_research_ai_private.cancel(p_job); $$;

revoke all on all functions in schema gvi_research_ai_private from public,anon,authenticated,service_role;
revoke all on function gvi_notification_private.inbox_events(uuid),public.gvi_submit_research_ai_job(uuid),
    public.gvi_research_ai_jobs(uuid),public.gvi_cancel_research_ai_job(uuid)
from public,anon,authenticated,service_role;

commit;
