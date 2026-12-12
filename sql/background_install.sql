begin;
create schema gvi_background_private;
revoke all on schema gvi_background_private from public, anon, authenticated, service_role;

create table gvi_background_private.settings (
    singleton boolean primary key default true check(singleton),
    quote_jobs_enabled boolean not null default false
);
insert into gvi_background_private.settings default values;
alter table gvi_background_private.settings enable row level security;

create table gvi_background_private.jobs (
    id uuid primary key default gen_random_uuid(),
    kind text not null check (kind in ('competition_lifecycle','competition_settlement','competition_rewards','points_expiry','official_close')),
    slot timestamptz not null,
    state text not null default 'queued' check (state in ('queued','running','succeeded','failed','cancelled')),
    priority smallint not null,
    available_at timestamptz not null default clock_timestamp(),
    attempts smallint not null default 0 check (attempts between 0 and 3),
    lease uuid,
    lease_until timestamptz,
    completed_at timestamptz,
    cancelled_by uuid,
    event_id uuid references gvi_competition_private.settlements(event_id),
    approved_by uuid,
    symbol text,
    check ((kind='official_close') = (symbol is not null)),
    check (symbol is null or symbol in ('2330.TW','3293.TWO')),
    check ((event_id is null) = (approved_by is null)),
    check ((kind='competition_rewards') = (event_id is not null)),
    check ((state='running') = (lease is not null and lease_until is not null)),
    check ((state='cancelled') = (cancelled_by is not null))
);
create unique index background_periodic_once on gvi_background_private.jobs(kind,slot)
    where event_id is null and symbol is null;
create unique index background_quote_once on gvi_background_private.jobs(symbol,slot)
    where kind='official_close';
create unique index background_reward_once on gvi_background_private.jobs(event_id)
    where kind='competition_rewards' and state in ('queued','running','succeeded');
create index background_ready on gvi_background_private.jobs(priority desc,available_at,id) where state='queued';
create index background_leases on gvi_background_private.jobs(lease_until,id) where state='running';
create index background_latest on gvi_background_private.jobs(slot desc,id);

create table gvi_background_private.attempts (
    job_id uuid not null references gvi_background_private.jobs(id),
    attempt smallint not null,
    started_at timestamptz not null,
    finished_at timestamptz,
    state text not null check (state in ('running','succeeded','failed','timed_out','cancelled')),
    affected integer,
    failure_code text,
    primary key(job_id,attempt)
);
alter table gvi_background_private.jobs enable row level security;
alter table gvi_background_private.attempts enable row level security;
revoke all on all tables in schema gvi_background_private from public, anon, authenticated, service_role;

create function gvi_background_private.enqueue_quotes(p_at timestamptz)
returns integer language plpgsql security definer set search_path=''
as $$
declare quotes integer;
declare local_now timestamp := p_at at time zone 'Asia/Taipei';
begin
    insert into gvi_background_private.jobs(kind,slot,priority,symbol)
    select 'official_close',date_bin(interval '30 minutes',p_at,timestamptz '2000-01-01 00:00Z'),10,c.symbol
    from gvi_simulation_private.costs c
    where c.symbol in ('2330.TW','3293.TWO')
      and extract(isodow from local_now) <= 5
      and local_now::time >= time '14:00' and local_now::time < time '20:00'
      and exists(select 1 from gvi_background_private.settings where singleton and quote_jobs_enabled)
      and not exists(select 1 from gvi_simulation_private.official_closes q
          where q.symbol=c.symbol and q.trading_day=local_now::date)
    on conflict(symbol,slot) where kind='official_close' do nothing;
    get diagnostics quotes=row_count;
    return quotes;
end;
$$;

create function gvi_background_private.enqueue_due()
returns integer language plpgsql security definer set search_path=''
as $$
declare total integer;
begin
    insert into gvi_background_private.jobs(kind,slot,priority)
    select 'competition_lifecycle',date_bin(interval '5 minutes',now(),timestamptz '2000-01-01 00:00Z'),20
    union all
    select 'competition_settlement',date_bin(interval '15 minutes',now(),timestamptz '2000-01-01 00:00Z'),15
    from gvi_competition_private.settings where singleton and settlement_scheduler_enabled
    union all
    select 'points_expiry',date_bin(interval '15 minutes',now(),timestamptz '2000-01-01 00:00Z'),10
    on conflict(kind,slot) where event_id is null and symbol is null do nothing;
    get diagnostics total=row_count;
    return total+gvi_background_private.enqueue_quotes(statement_timestamp());
end;
$$;

create function gvi_background_private.finish_attempt(
    p_id uuid,p_attempt smallint,p_state text,p_affected integer,p_code text
)
returns void language plpgsql security invoker set search_path=''
as $$
declare checked_at timestamptz := clock_timestamp();
begin
    update gvi_background_private.attempts
       set finished_at=checked_at,state=p_state,affected=p_affected,failure_code=p_code
     where job_id=p_id and attempt=p_attempt;
    update gvi_background_private.jobs
       set state=case when p_state='succeeded' then 'succeeded' when p_attempt=3 then 'failed' else 'queued' end,
           available_at=checked_at+make_interval(secs => (30 * (1 << (p_attempt-1)))::double precision),
           completed_at=case when p_state='succeeded' or p_attempt=3 then checked_at else null end,
           lease=null,lease_until=null
     where id=p_id;
end;
$$;

create function gvi_background_private.claim_lane(p_quote boolean)
returns jsonb language plpgsql security definer set search_path=''
as $$
declare job gvi_background_private.jobs;
declare checked_at timestamptz := clock_timestamp();
begin
    for job in select * from gvi_background_private.jobs
        where state='running' and lease_until <= checked_at and (kind='official_close')=p_quote
        order by lease_until,id limit 100 for update skip locked
    loop
        perform gvi_background_private.finish_attempt(job.id,job.attempts,'timed_out',null,'lease_expired');
    end loop;

    select * into job from gvi_background_private.jobs
    where state='queued' and available_at <= checked_at
      and (kind='official_close')=p_quote
      and (not p_quote or exists(select 1 from gvi_background_private.settings where singleton and quote_jobs_enabled))
      and (kind <> 'competition_rewards' or exists(
          select 1 from gvi_competition_private.settings where singleton and rewards_background_enabled))
    order by priority desc,available_at,id
    limit 1 for update skip locked;
    if not found then
        return null;
    end if;
    update gvi_background_private.jobs
       set state='running',attempts=attempts+1,lease=gen_random_uuid(),lease_until=checked_at+interval '90 seconds'
     where id=job.id returning * into job;
    insert into gvi_background_private.attempts(job_id,attempt,started_at,state)
        values(job.id,job.attempts,checked_at,'running');
    return jsonb_build_object('id',job.id,'lease',job.lease,'kind',job.kind,'symbol',job.symbol,'slot',job.slot);
end;
$$;

create function gvi_background_private.claim_job()
returns jsonb language sql security definer set search_path=''
as $$ select gvi_background_private.claim_lane(false); $$;

create function gvi_background_private.claim_quote_job()
returns jsonb language sql security definer set search_path=''
as $$ select gvi_background_private.claim_lane(true); $$;

create function gvi_background_private.run_job(p_id uuid,p_lease uuid)
returns text language plpgsql security definer set search_path=''
as $$
declare job gvi_background_private.jobs;
declare affected integer;
begin
    select * into job from gvi_background_private.jobs where id=p_id for update;
    if not found or job.kind='official_close' or job.state <> 'running' or job.lease is distinct from p_lease
        or job.lease_until <= clock_timestamp() then
        return 'stale';
    end if;

    begin
        if not pg_try_advisory_xact_lock(hashtextextended('gvi-background:' || job.kind,0)) then
            raise lock_not_available;
        end if;
        case job.kind
            when 'competition_lifecycle' then
                affected := gvi_competition_private.advance_due(25);
            when 'competition_settlement' then
                affected := gvi_competition_private.settle_due(10);
            when 'competition_rewards' then
                perform 1 from gvi_competition_private.settings where singleton and rewards_background_enabled for share;
                if not found then
                    raise object_not_in_prerequisite_state;
                end if;
                affected := (gvi_competition_private.deliver_competition_rewards(job.event_id,job.approved_by)
                    ->>'issued_count')::integer;
            when 'points_expiry' then
                affected := gvi_member_private.expire_points(100);
        end case;
    exception when query_canceled then
        perform gvi_background_private.finish_attempt(job.id,job.attempts,'timed_out',null,sqlstate);
        return 'timed_out';
    when others then
        perform gvi_background_private.finish_attempt(job.id,job.attempts,'failed',null,sqlstate);
        return 'failed';
    end;
    perform gvi_background_private.finish_attempt(job.id,job.attempts,'succeeded',affected,null);
    return 'succeeded';
end;
$$;

create function gvi_background_private.complete_quote_job(
    p_id uuid,p_lease uuid,p_outcome text,p_day date,p_price numeric,p_observed timestamptz
)
returns text language plpgsql security definer set search_path=''
as $$
declare job gvi_background_private.jobs;
declare changed boolean;
begin
    select * into job from gvi_background_private.jobs where id=p_id for update;
    if not found or job.kind <> 'official_close' or job.state <> 'running'
        or job.lease is distinct from p_lease or job.lease_until <= clock_timestamp() then
        return 'stale';
    end if;
    perform 1 from gvi_background_private.settings where singleton and quote_jobs_enabled for share;
    if not found then
        perform gvi_background_private.finish_attempt(job.id,job.attempts,'failed',null,'quote_schedule_paused');
        return 'failed';
    end if;
    if p_outcome='missing' and p_day is null and p_price is null and p_observed is null then
        perform gvi_background_private.finish_attempt(job.id,job.attempts,'succeeded',0,'no_official_close');
        return 'succeeded';
    end if;
    if p_outcome='unavailable' and p_day is null and p_price is null and p_observed is null then
        perform gvi_background_private.finish_attempt(job.id,job.attempts,'failed',null,'quote_source_unavailable');
        return 'failed';
    end if;
    begin
        if p_outcome is distinct from 'observed'
           or p_day is distinct from (job.slot at time zone 'Asia/Taipei')::date then
            raise invalid_parameter_value;
        end if;
        changed := gvi_simulation_private.ingest_official_close(job.symbol,p_day,p_price,p_observed);
    exception when others then
        perform gvi_background_private.finish_attempt(job.id,job.attempts,'failed',null,sqlstate);
        return 'failed';
    end;
    perform gvi_background_private.finish_attempt(job.id,job.attempts,'succeeded',changed::integer,null);
    return 'succeeded';
end;
$$;

create function gvi_background_private.queue_competition_rewards(p_event uuid)
returns jsonb language plpgsql security definer set search_path=''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
declare job_id uuid;
declare policy jsonb;
begin
    if not gvi_competition_private.is_super_admin(owner_id) then
        raise exception using errcode='42501',message='只有 Super Admin 可以確認背景獎勵發放';
    end if;
    perform 1 from gvi_competition_private.settings where singleton and rewards_background_enabled for share;
    if not found then
        raise exception using errcode='22023',message='背景獎勵發放目前停用';
    end if;
    perform 1 from gvi_competition_private.settlements where event_id=p_event for update;
    if not found then
        raise exception using errcode='22023',message='須先完成競賽結算';
    end if;
    if exists(select 1 from gvi_competition_private.reward_batches where event_id=p_event) then
        return jsonb_build_object('status','issued');
    end if;
    select config->'reward_policy' into policy from gvi_competition_private.publications where event_id=p_event;
    if not gvi_competition_private.valid_reward_policy(policy) then
        raise exception using errcode='22023',message='此場未鎖定可執行的競賽獎勵規則';
    end if;
    select id into job_id from gvi_background_private.jobs
        where event_id=p_event and state in ('queued','running','succeeded');
    if not found then
        insert into gvi_background_private.jobs(kind,slot,priority,event_id,approved_by)
            values('competition_rewards',clock_timestamp(),30,p_event,owner_id) returning id into job_id;
    end if;
    return jsonb_build_object('status','queued','job_id',job_id);
end;
$$;

create function gvi_background_private.job_status()
returns jsonb language plpgsql stable security definer set search_path=''
as $$
begin
    if not gvi_competition_private.can_publish() then
        raise exception using errcode='42501',message='無權查看背景工作';
    end if;
    return (select coalesce(jsonb_agg(jsonb_build_object(
        'id',q.id,'kind',q.kind,'state',q.state,'slot',q.slot,'completed_at',q.completed_at,
        'event_id',q.event_id,'symbol',q.symbol,
        'attempts',(select coalesce(jsonb_agg(
            jsonb_build_object('attempt',a.attempt,'state',a.state,'started_at',a.started_at,
              'finished_at',a.finished_at,'affected',a.affected,'failure_code',a.failure_code)
            order by a.attempt),'[]') from gvi_background_private.attempts a where a.job_id=q.id)
    ) order by q.slot desc,q.id),'[]')
    from (select * from gvi_background_private.jobs order by slot desc,id limit 50) q);
end;
$$;

create function gvi_background_private.cancel_job(p_id uuid)
returns boolean language plpgsql security definer set search_path=''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
declare job gvi_background_private.jobs;
declare checked_at timestamptz := clock_timestamp();
begin
    if not gvi_competition_private.can_publish() then
        raise exception using errcode='42501',message='無權取消背景工作';
    end if;
    select * into job from gvi_background_private.jobs where id=p_id for update nowait;
    if job.state='cancelled' then
        return true;
    end if;
    if not found or job.state not in ('queued','running') then
        return false;
    end if;
    if job.state='running' then
        update gvi_background_private.attempts set state='cancelled',finished_at=checked_at
            where job_id=job.id and attempt=job.attempts;
    end if;
    update gvi_background_private.jobs
       set state='cancelled',lease=null,lease_until=null,completed_at=checked_at,cancelled_by=owner_id
     where id=job.id;
    return true;
exception when lock_not_available then
    return false;
end;
$$;

create function public.gvi_background_job_status()
returns jsonb language sql stable security invoker set search_path=''
as $$ select gvi_background_private.job_status(); $$;

create function public.gvi_background_cancel_job(p_id uuid)
returns boolean language sql security invoker set search_path=''
as $$ select gvi_background_private.cancel_job(p_id); $$;

create function public.gvi_background_queue_competition_rewards(p_event uuid)
returns jsonb language sql security invoker set search_path=''
as $$ select gvi_background_private.queue_competition_rewards(p_event); $$;

revoke all on all functions in schema gvi_background_private from public, anon, authenticated, service_role;
revoke all on function public.gvi_background_job_status(),public.gvi_background_cancel_job(uuid),
    public.gvi_background_queue_competition_rewards(uuid)
    from public, anon, authenticated, service_role;
commit;
