begin;
alter table gvi_competition_private.settings add column pick_ai_enabled boolean not null default false;

create table gvi_competition_private.pick_ai_jobs (
    id uuid primary key default gen_random_uuid(),
    event_id uuid not null,
    entrant_id uuid not null,
    mode text not null check (mode in ('analysis','approval','autonomous')),
    model text not null,
    rule_version text not null,
    selection_count integer not null,
    evidence jsonb not null,
    cutoff timestamptz not null,
    status text not null default 'queued' check (status in
        ('queued','working','analysis','approval','submitted','declined','rejected','failed')),
    attempts integer not null default 0,
    ready_at timestamptz not null default clock_timestamp(),
    lease uuid,
    lease_until timestamptz,
    symbols text[],
    error_code text,
    reviewed_at timestamptz,
    approved boolean,
    unique(event_id,entrant_id),
    foreign key(event_id,entrant_id) references gvi_competition_private.entrants(event_id,id)
);
alter table gvi_competition_private.pick_ai_jobs enable row level security;
revoke all on gvi_competition_private.pick_ai_jobs from public,anon,authenticated,service_role;
create index pick_ai_queue on gvi_competition_private.pick_ai_jobs(status,ready_at,lease_until);

create function gvi_competition_private.claim_pick_ai()
returns jsonb language plpgsql security definer set search_path=''
as $$
declare checked_at timestamptz := clock_timestamp();
declare job gvi_competition_private.pick_ai_jobs;
begin
    if not gvi_platform_access_private.allowed('competition',null) then return null; end if;
    perform 1 from gvi_competition_private.settings where singleton and pick_ai_enabled for share;
    if not found then
        return null;
    end if;
    update gvi_competition_private.pick_ai_jobs j set status='failed',lease=null,lease_until=null,error_code='expired'
        where j.status in ('queued','working') and exists (
            select 1 from gvi_competition_private.events e where e.id=j.event_id and
            (e.state<>'locked' or e.pick_deadline<=checked_at
             or (j.attempts>=3 and j.lease_until<=checked_at)));
    insert into gvi_competition_private.pick_ai_jobs(
        event_id,entrant_id,mode,model,rule_version,selection_count,evidence,cutoff,ready_at)
    select e.id,r.id,r.ai_mode,e.ai_model,e.rule_version,e.pick_count,s.evidence,checked_at,checked_at
    from gvi_competition_private.events e
    join gvi_competition_private.entrants r on r.event_id=e.id and r.qualified
    cross join lateral (
        select count(*) filter(where jsonb_array_length(history.closes)>=2) as complete,
            coalesce(jsonb_agg(jsonb_build_object('symbol',u.symbol,'closes',history.closes) order by u.symbol),'[]') as evidence
        from gvi_competition_private.pick_universe u
        cross join lateral (
            select coalesce(jsonb_agg(to_jsonb(q) order by q.trading_day desc),'[]') as closes
            from (
                select distinct on (o.trading_day) o.trading_day,o.price::text as price,o.source
                from gvi_simulation_private.close_observations o
                where o.symbol=u.symbol and o.observed_at<=checked_at
                  and o.trading_day<=(checked_at at time zone 'Asia/Taipei')::date
                order by o.trading_day desc,o.observed_at desc limit 5
            ) q
        ) history where u.event_id=e.id
    ) s
    where e.kind='stock_pick' and e.state='locked' and e.pick_deadline>checked_at and e.ai_model is not null
      and gvi_platform_access_private.allowed('competition',r.user_id)
      and s.complete>=e.pick_count and jsonb_array_length(s.evidence)<=40
      and not exists(select 1 from gvi_competition_private.pick_ai_jobs j where j.event_id=e.id and j.entrant_id=r.id)
      and not exists(select 1 from gvi_competition_private.pick_entries p where p.event_id=e.id and p.entrant_id=r.id)
    order by e.pick_deadline,e.id,r.id limit 25
    on conflict(event_id,entrant_id) do nothing;
    select j.* into job from gvi_competition_private.pick_ai_jobs j
    join gvi_competition_private.events e on e.id=j.event_id
    join gvi_competition_private.entrants r on r.id=j.entrant_id and r.event_id=j.event_id
    where e.state='locked' and e.pick_deadline>checked_at and j.attempts<3 and j.ready_at<=checked_at
      and (j.status='queued' or (j.status='working' and j.lease_until<=checked_at))
      and gvi_platform_access_private.allowed('competition',r.user_id)
    order by e.pick_deadline,j.ready_at,j.id limit 1 for update of j skip locked;
    if not found then
        return null;
    end if;
    update gvi_competition_private.pick_ai_jobs set status='working',attempts=attempts+1,
        lease=gen_random_uuid(),lease_until=checked_at+interval '60 seconds'
        where id=job.id returning * into job;
    return jsonb_build_object('id',job.id,'lease',job.lease,'model',job.model,
        'selection_count',job.selection_count,'evidence',job.evidence);
end;
$$;

create function gvi_competition_private.finish_pick_ai(
    p_job uuid,p_lease uuid,p_model text,p_symbols text[],p_failed boolean
)
returns text language plpgsql security definer set search_path=''
as $$
declare job gvi_competition_private.pick_ai_jobs;
declare event gvi_competition_private.events;
declare outcome text;
declare code text;
begin
    perform 1 from gvi_competition_private.settings where singleton and pick_ai_enabled for share;
    if not found then return 'stale'; end if;
    select * into job from gvi_competition_private.pick_ai_jobs where id=p_job for update;
    if not found or job.status<>'working' or job.lease is distinct from p_lease
        or job.model is distinct from p_model or job.lease_until<=clock_timestamp() then return 'stale'; end if;
    select * into event from gvi_competition_private.events where id=job.event_id for update;
    if event.state<>'locked' or event.pick_deadline<=clock_timestamp() then
        outcome := 'failed'; code := 'closed';
    elsif p_failed is true then
        outcome := case when job.attempts<3 then 'queued' else 'failed' end;
        code := 'provider_failure';
    elsif p_symbols is null or cardinality(p_symbols)<>job.selection_count
        or (select count(distinct candidate) from unnest(p_symbols) candidate)<>job.selection_count
        or exists(select unnest(p_symbols) except
           select item->>'symbol' from jsonb_array_elements(job.evidence) item
           where jsonb_array_length(item->'closes')>=2) then
        outcome := 'rejected'; code := 'ineligible_symbols';
    elsif job.mode='autonomous' then
        begin
            if exists(select 1 from gvi_competition_private.pick_entries
                      where event_id=job.event_id and entrant_id=job.entrant_id) then
                raise invalid_parameter_value;
            end if;
            perform gvi_competition_private.submit_picks_for_entrant(job.event_id,job.entrant_id,p_symbols);
            outcome := 'submitted';
        exception when invalid_parameter_value or insufficient_privilege then
            outcome := 'rejected'; code := 'submission_rules';
        end;
    else
        outcome := job.mode;
    end if;
    update gvi_competition_private.pick_ai_jobs set status=outcome,error_code=code,lease=null,lease_until=null,
        symbols=case when outcome in ('analysis','approval','submitted') then p_symbols end,
        ready_at=clock_timestamp()+interval '30 seconds' where id=p_job;
    return outcome;
end;
$$;

create function gvi_competition_private.review_pick_ai(p_event uuid,p_job uuid,p_approve boolean)
returns text language plpgsql security definer set search_path=''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
declare job gvi_competition_private.pick_ai_jobs;
declare outcome text;
begin
    perform gvi_platform_access_private.require_access('competition',owner_id);
    perform 1 from gvi_competition_private.settings where singleton and pick_ai_enabled for share;
    if not found or p_approve is null then raise insufficient_privilege; end if;
    select j.* into job from gvi_competition_private.pick_ai_jobs j join gvi_competition_private.entrants e
      on e.event_id=j.event_id and e.id=j.entrant_id and e.qualified
    where j.id=p_job and j.event_id=p_event and e.user_id=owner_id and j.mode='approval' for update of j;
    if not found then raise insufficient_privilege; end if;
    if job.reviewed_at is not null then
        if job.approved is distinct from p_approve then raise invalid_parameter_value; end if;
        return job.status;
    end if;
    if job.status<>'approval' then raise invalid_parameter_value; end if;
    if p_approve then
        perform 1 from gvi_competition_private.events
            where id=p_event and state='locked' and pick_deadline>clock_timestamp() for update;
        if not found or exists(select 1 from gvi_competition_private.pick_entries
                              where event_id=p_event and entrant_id=job.entrant_id) then
            raise invalid_parameter_value;
        end if;
        perform gvi_competition_private.submit_picks_for_entrant(job.event_id,job.entrant_id,job.symbols);
        outcome := 'submitted';
    else
        outcome := 'declined';
    end if;
    update gvi_competition_private.pick_ai_jobs set status=outcome,reviewed_at=clock_timestamp(),approved=p_approve
    where id=job.id;
    return outcome;
end;
$$;

create function gvi_competition_private.my_pick_ai(p_event uuid)
returns jsonb language plpgsql stable security definer set search_path=''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
begin
    perform gvi_platform_access_private.require_access('competition',owner_id);
    return (select to_jsonb(j)-array['entrant_id','lease','lease_until','ready_at']
      from gvi_competition_private.pick_ai_jobs j join gvi_competition_private.entrants e
      on e.event_id=j.event_id and e.id=j.entrant_id
      where j.event_id=p_event and e.user_id=owner_id);
end;
$$;

create function public.gvi_my_competition_pick_ai(p_event uuid)
returns jsonb language sql stable security invoker set search_path=''
as $$ select gvi_competition_private.my_pick_ai(p_event); $$;

create function public.gvi_review_competition_pick_ai(p_event uuid,p_job uuid,p_approve boolean)
returns text language sql security invoker set search_path=''
as $$ select gvi_competition_private.review_pick_ai(p_event,p_job,p_approve); $$;

revoke all on function gvi_competition_private.claim_pick_ai(),
    gvi_competition_private.finish_pick_ai(uuid,uuid,text,text[],boolean),
    gvi_competition_private.my_pick_ai(uuid),gvi_competition_private.review_pick_ai(uuid,uuid,boolean),
    public.gvi_my_competition_pick_ai(uuid),public.gvi_review_competition_pick_ai(uuid,uuid,boolean)
from public,anon,authenticated,service_role;
commit;
