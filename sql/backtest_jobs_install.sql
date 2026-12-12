begin;

create schema gvi_backtest_private;
revoke all on schema gvi_backtest_private from public,anon,authenticated,service_role;
create table gvi_backtest_private.settings (
    singleton boolean primary key default true check (singleton),
    enabled boolean not null default false
);
insert into gvi_backtest_private.settings default values;
create table gvi_backtest_private.jobs (
    id uuid primary key default gen_random_uuid(),
    user_id uuid not null,
    run_id uuid not null,
    priority smallint not null check (priority in (0,1)),
    queued_at timestamptz not null default clock_timestamp(),
    due_at timestamptz not null default clock_timestamp(),
    status text not null default 'queued' check (status in ('queued','running','completed','failed','cancelled')),
    attempts smallint not null default 0 check (attempts between 0 and 3),
    lease uuid,
    expires_at timestamptz,
    finished_at timestamptz,
    outcome text check (outcome in ('matched','different','invalid_evidence','worker_error','timeout')),
    unique (user_id,run_id),
    foreign key (user_id,run_id) references gvi_research_archive_private.evidence on delete cascade,
    check ((status='running')=(lease is not null)),
    check ((lease is null)=(expires_at is null)),
    check ((status in ('completed','failed','cancelled'))=(finished_at is not null)),
    check ((status='completed') = coalesce(outcome in ('matched','different'),false))
);
create index backtest_jobs_due on gvi_backtest_private.jobs(due_at,id) where status='queued';
create index backtest_jobs_running on gvi_backtest_private.jobs(expires_at) where status='running';
create table gvi_backtest_private.failures (
    event_id bigint generated always as identity primary key,
    job_id uuid not null references gvi_backtest_private.jobs on delete cascade,
    recorded_at timestamptz not null,
    attempt smallint not null check (attempt between 1 and 3),
    reason text not null check (reason in ('invalid_evidence','worker_error','timeout'))
);
create index backtest_failures_job on gvi_backtest_private.failures(job_id,event_id desc);
alter table gvi_backtest_private.settings enable row level security;
alter table gvi_backtest_private.jobs enable row level security;
alter table gvi_backtest_private.failures enable row level security;
revoke all on all tables in schema gvi_backtest_private from public,anon,authenticated,service_role;

create function gvi_backtest_private.require_enabled()
returns void language plpgsql security definer set search_path=''
as $$
begin
    if not exists (select 1 from gvi_backtest_private.settings where singleton and enabled for share) then
        raise insufficient_privilege;
    end if;
end;
$$;

create function gvi_backtest_private.enqueue(p_run uuid,p_priority smallint,p_retry boolean)
returns uuid language plpgsql security definer set search_path=''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
declare job gvi_backtest_private.jobs%rowtype;
begin
    perform gvi_backtest_private.require_enabled();
    if p_priority is null or p_priority not in (0,1) or p_retry is null then
        raise invalid_parameter_value;
    end if;
    perform pg_advisory_xact_lock(hashtextextended('gvi backtest:' || owner_id::text,0));
    perform 1 from gvi_research_archive_private.evidence
        where user_id=owner_id and run_id=p_run for key share;
    if not found then raise invalid_parameter_value using message='找不到本帳號的策略存檔'; end if;
    select * into job from gvi_backtest_private.jobs where user_id=owner_id and run_id=p_run for update;
    if found and (not p_retry or job.status not in ('failed','cancelled')) then return job.id; end if;
    if (select count(*) from gvi_backtest_private.jobs
        where user_id=owner_id and status in ('queued','running'))>=3 then
        raise invalid_parameter_value using message='每個帳號最多可有三項進行中的背景回測';
    end if;
    if job.id is null then
        insert into gvi_backtest_private.jobs(user_id,run_id,priority) values(owner_id,p_run,p_priority)
            returning id into job.id;
    else
        update gvi_backtest_private.jobs set
            priority=p_priority,status='queued',queued_at=clock_timestamp(),due_at=clock_timestamp(),
            attempts=0,finished_at=null,outcome=null where id=job.id;
    end if;
    return job.id;
end;
$$;

create function gvi_backtest_private.read_job(p_run uuid)
returns jsonb language sql stable security definer set search_path=''
as $$ select (to_jsonb(j)-array['user_id','lease','expires_at']) ||
        jsonb_build_object('failures',(
            select coalesce(jsonb_agg(to_jsonb(f)-'event_id' order by f.event_id desc),'[]')
            from (select event_id,recorded_at,attempt,reason from gvi_backtest_private.failures
                 where job_id=j.id order by event_id desc limit 10) f))
    from gvi_backtest_private.jobs j
    where j.user_id=gvi_simulation_private.verified_owner() and j.run_id=p_run; $$;

create function gvi_backtest_private.cancel(p_job uuid)
returns boolean language plpgsql security definer set search_path=''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
begin
    perform gvi_backtest_private.require_enabled();
    update gvi_backtest_private.jobs set status='cancelled',lease=null,expires_at=null,finished_at=clock_timestamp()
    where user_id=owner_id and id=p_job and status in ('queued','running');
    return found;
end;
$$;

create function gvi_backtest_private.claim()
returns jsonb language plpgsql security definer set search_path=''
as $$
declare checked_at timestamptz := clock_timestamp();
declare job gvi_backtest_private.jobs%rowtype;
declare evidence jsonb;
begin
    perform gvi_backtest_private.require_enabled();
    with expired as (
        select id from gvi_backtest_private.jobs where status='running' and expires_at<=checked_at
        order by expires_at,id limit 25 for update skip locked
    ), updated as (
        update gvi_backtest_private.jobs j set
            status=case when attempts=3 then 'failed' else 'queued' end,
            finished_at=case when attempts=3 then checked_at end,
            outcome='timeout',due_at=checked_at,lease=null,expires_at=null
        from expired where j.id=expired.id returning j.id,j.attempts
    )
    insert into gvi_backtest_private.failures(job_id,recorded_at,attempt,reason)
        select id,checked_at,attempts,'timeout' from updated;
    select * into job from gvi_backtest_private.jobs where status='queued' and due_at<=checked_at
    order by (queued_at<=checked_at-interval '15 minutes') desc,
        case when queued_at<=checked_at-interval '15 minutes' then queued_at end,
        priority desc,queued_at,id
    limit 1 for update skip locked;
    if not found then return null; end if;
    update gvi_backtest_private.jobs set status='running',attempts=attempts+1,lease=gen_random_uuid(),
        expires_at=checked_at+interval '2 minutes' where id=job.id returning * into job;
    select record into strict evidence from gvi_research_archive_private.evidence
        where user_id=job.user_id and run_id=job.run_id;
    return jsonb_build_object('job',job.id,'lease',job.lease,'evidence',evidence);
end;
$$;

create function gvi_backtest_private.finish(p_job uuid,p_lease uuid,p_outcome text)
returns boolean language plpgsql security definer set search_path=''
as $$
declare checked_at timestamptz := clock_timestamp();
declare current_attempt smallint;
begin
    perform gvi_backtest_private.require_enabled();
    if p_outcome is null or p_outcome not in ('matched','different','invalid_evidence','worker_error','timeout') then
        raise invalid_parameter_value;
    end if;
    update gvi_backtest_private.jobs set status=case
            when p_outcome in ('matched','different') then 'completed'
            when p_outcome='invalid_evidence' or attempts=3 then 'failed'
            else 'queued' end,
        finished_at=case when p_outcome in ('matched','different','invalid_evidence') or attempts=3 then checked_at end,
        outcome=p_outcome,due_at=checked_at+attempts*interval '1 minute',lease=null,expires_at=null
    where id=p_job and lease=p_lease and status='running' and expires_at>checked_at
    returning attempts into current_attempt;
    if not found then return false; end if;
    if p_outcome in ('invalid_evidence','worker_error','timeout') then
        insert into gvi_backtest_private.failures(job_id,recorded_at,attempt,reason)
            values(p_job,checked_at,current_attempt,p_outcome);
    end if;
    return true;
end;
$$;

create function public.gvi_enqueue_backtest_job(p_run uuid,p_priority smallint default 0,p_retry boolean default false)
returns uuid language sql security invoker set search_path=''
as $$ select gvi_backtest_private.enqueue(p_run,p_priority,p_retry); $$;
create function public.gvi_read_backtest_job(p_run uuid)
returns jsonb language sql stable security invoker set search_path=''
as $$ select gvi_backtest_private.read_job(p_run); $$;
create function public.gvi_cancel_backtest_job(p_job uuid)
returns boolean language sql security invoker set search_path=''
as $$ select gvi_backtest_private.cancel(p_job); $$;

revoke all on all functions in schema gvi_backtest_private from public,anon,authenticated,service_role;
revoke all on function public.gvi_enqueue_backtest_job(uuid,smallint,boolean),public.gvi_read_backtest_job(uuid),
    public.gvi_cancel_backtest_job(uuid) from public,anon,authenticated,service_role;
commit;
