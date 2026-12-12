begin;

alter table gvi_competition_private.settings add column short_ai_enabled boolean not null default false;
alter table gvi_competition_private.ai_jobs drop constraint ai_jobs_action_check,
    add constraint ai_jobs_action_check check(action in ('buy','sell','hold','short','cover'));
create table gvi_competition_private.short_ai_policies (
    event_id uuid primary key references gvi_competition_private.short_policies,
    recorded_at timestamptz not null default clock_timestamp()
);
alter table gvi_competition_private.short_ai_policies enable row level security;
revoke all on gvi_competition_private.short_ai_policies from public,anon,authenticated,service_role;

create function gvi_competition_private.publish_with_short_ai(p_event uuid,p_config jsonb,p_policy jsonb)
returns jsonb language plpgsql security definer set search_path=''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
declare result jsonb;
begin
    perform gvi_platform_access_private.require_access('competition',owner_id);
    if not gvi_competition_private.is_super_admin(owner_id)
        or not has_function_privilege('authenticated','public.gvi_publish_competition_with_short_policy(uuid,jsonb,jsonb)','EXECUTE')
        or not exists(select 1 from gvi_competition_private.settings where singleton and short_ai_enabled for share) then
        raise insufficient_privilege;
    end if;
    if p_event is null or p_config->>'kind' is distinct from 'trading' or btrim(coalesce(p_config->>'ai_model',''))=''
        or jsonb_typeof(p_config#>'{rule_snapshot,risk}') is distinct from 'string' then
        raise invalid_parameter_value;
    end if;
    perform pg_advisory_xact_lock(hashtextextended(p_event::text,0));
    if exists(select 1 from gvi_competition_private.publications where event_id=p_event)
        and not exists(select 1 from gvi_competition_private.short_ai_policies where event_id=p_event) then
        raise exception using errcode='22023',message='已公布的賽事不可增設 AI 空單權限';
    end if;
    p_config := jsonb_set(p_config,'{rule_snapshot,risk}',to_jsonb(
        (p_config#>>'{rule_snapshot,risk}') ||
        E'\n本場含 AI 模擬借券賣出與買回。僅分析不成交，人工核准逐筆確認，自主交易沿用賽前授權。AI 對手使用獨立虛擬帳本。'));
    result := gvi_competition_private.publish_with_short_policy(p_event,p_config,p_policy);
    insert into gvi_competition_private.short_ai_policies(event_id) values(p_event) on conflict do nothing;
    return result;
end;
$$;

create function gvi_competition_private.short_ai_actions(p_job gvi_competition_private.ai_jobs)
returns text[] language plpgsql stable security invoker set search_path=''
as $$
declare entrant gvi_competition_private.entrants;
declare policy jsonb;
declare borrow gvi_competition_private.short_borrow_observations;
declare cutoff timestamptz := statement_timestamp();
begin
    if p_job.event_id is null or p_job.trading_day<>(cutoff at time zone 'Asia/Taipei')::date
        or p_job.max_order_shares<1000 or p_job.evidence->>'source' is distinct from 'TWSE'
        or not exists(select 1 from gvi_competition_private.settings where singleton and short_ai_enabled and ai_worker_enabled)
        or not exists(select 1 from gvi_competition_private.short_ai_policies where event_id=p_job.event_id) then
        return '{}';
    end if;
    select r.* into entrant from gvi_competition_private.entrants r
        join gvi_competition_private.events e on e.id=r.event_id
        where (r.event_id,r.id)=(p_job.event_id,p_job.entrant_id) and r.qualified and r.ai_mode=p_job.ai_mode
          and e.state='running' and e.starts_at<=cutoff and e.ends_at>cutoff and e.ai_model=p_job.model
          and (r.bot_key is not null or exists(select 1 from auth.users u where u.id=r.user_id
               and u.deleted_at is null and (u.banned_until is null or u.banned_until<=cutoff)));
    if not found or not gvi_platform_access_private.allowed('competition',entrant.user_id) then return '{}'; end if;
    select p.policy into policy from gvi_competition_private.short_policies p where p.event_id=p_job.event_id;
    if not coalesce(policy->'symbols' ? p_job.symbol,false) or not exists (
        select 1 from gvi_simulation_private.close_observations q where
            (q.symbol,q.trading_day,q.observed_at)=(p_job.symbol,p_job.trading_day,p_job.quote_observed_at)
            and q.source='TWSE' and q.observed_at<=cutoff
            and q.observed_at>=((q.trading_day+time '13:33') at time zone 'Asia/Taipei')
    ) then return '{}'; end if;
    borrow := gvi_competition_private.short_borrow_at_close(
        p_job.event_id,p_job.symbol,p_job.trading_day,p_job.quote_observed_at,cutoff);
    if gvi_competition_private.short_order_services_enabled() and borrow.event_id is not null
        and borrow.cash_compensation_supported and least(borrow.borrow_shares,borrow.market_limit)>=1000
        and borrow.annual_rate_pct<=(policy->>'max_annual_borrow_pct')::numeric then
        return array['short','cover'];
    end if;
    return array['cover'];
end;
$$;

create function gvi_competition_private.claim_ai_with_short(p_limit integer)
returns jsonb language plpgsql security definer set search_path=''
as $$
declare claimed jsonb;
begin
    claimed := gvi_competition_private.claim_ai_jobs(p_limit);
    return (select coalesce(jsonb_agg(item||jsonb_build_object('short_actions',gvi_competition_private.short_ai_actions(j))), '[]')
        from jsonb_array_elements(claimed) item join gvi_competition_private.ai_jobs j on j.id=(item->>'id')::uuid);
end;
$$;

create or replace function gvi_competition_private.apply_ai_job(p_job uuid)
returns text language plpgsql security invoker set search_path=''
as $$
declare job gvi_competition_private.ai_jobs;
declare entrant gvi_competition_private.entrants;
declare receipt jsonb;
declare actor uuid;
begin
    select * into strict job from gvi_competition_private.ai_jobs where id=p_job for update;
    select * into strict entrant from gvi_competition_private.entrants
        where event_id=job.event_id and id=job.entrant_id and qualified;
    if job.action not in ('buy','sell','short','cover') or entrant.ai_mode<>job.ai_mode
        or not ((job.ai_mode='autonomous' and job.status='working')
            or (job.ai_mode='approval' and job.status='approval' and job.approved is true))
        or (entrant.user_id is not null and not exists(select 1 from auth.users where id=entrant.user_id)) then
        raise exception using errcode='42501',message='競賽 AI 未獲此筆委託授權';
    end if;
    actor := coalesce(entrant.user_id,entrant.id);
    begin
        if job.action in ('short','cover') then
            if not (job.action=any(gvi_competition_private.short_ai_actions(job))) then
                raise insufficient_privilege;
            end if;
            receipt := gvi_competition_private.place_short_for_owner(actor,job.event_id,job.id,job.symbol,
                job.action,job.shares,job.trading_day,statement_timestamp(),null,job.quote_observed_at);
        else
            receipt := gvi_competition_private.place_trade_for_owner(actor,job.event_id,job.id,job.symbol,
                job.action,job.shares,job.trading_day,job.quote_observed_at);
        end if;
    exception when sqlstate '22023' or insufficient_privilege then
        update gvi_competition_private.ai_jobs set status='rejected',error_code='execution_rule' where id=job.id;
        return 'rejected';
    end;
    update gvi_competition_private.ai_jobs set status='executed',fill=receipt where id=job.id;
    return 'executed';
end;
$$;

create function gvi_competition_private.finish_ai_with_short(
    p_job uuid,p_lease uuid,p_model text,p_action text,p_shares integer,p_failed boolean
)
returns text language plpgsql security definer set search_path=''
as $$
declare job gvi_competition_private.ai_jobs;
declare outcome text;
begin
    if p_failed is true or p_action is null or p_action not in ('short','cover') then
        return gvi_competition_private.finish_ai_job(p_job,p_lease,p_model,p_action,p_shares,p_failed);
    end if;
    perform 1 from gvi_competition_private.settings where singleton and ai_worker_enabled for share;
    if not found then raise insufficient_privilege; end if;
    select * into job from gvi_competition_private.ai_jobs where id=p_job for update;
    if not found or job.status<>'working' or p_lease is null or job.lease_token is distinct from p_lease
        or job.lease_until<=clock_timestamp() or job.model is distinct from p_model then raise insufficient_privilege; end if;
    if p_failed is null or p_shares is null or p_shares not between 1000 and job.max_order_shares or p_shares%1000<>0
        or jsonb_array_length(job.evidence->'history')<1 then raise invalid_parameter_value; end if;
    if not (p_action=any(gvi_competition_private.short_ai_actions(job))) then
        update gvi_competition_private.ai_jobs set status='rejected',error_code='execution_rule',
            action=p_action,shares=p_shares,lease_token=null,lease_until=null where id=job.id;
        return 'rejected';
    end if;
    outcome := case when job.ai_mode='autonomous' then 'working' else job.ai_mode end;
    update gvi_competition_private.ai_jobs set status=outcome,action=p_action,shares=p_shares,
        error_code=null,lease_token=null,lease_until=null where id=job.id;
    return case when outcome='working' then gvi_competition_private.apply_ai_job(job.id) else outcome end;
end;
$$;

create function public.gvi_publish_competition_with_short_ai(p_event uuid,p_config jsonb,p_policy jsonb)
returns jsonb language sql security invoker set search_path=''
as $$ select gvi_competition_private.publish_with_short_ai(p_event,p_config,p_policy); $$;

revoke all on function gvi_competition_private.publish_with_short_ai(uuid,jsonb,jsonb),
    gvi_competition_private.short_ai_actions(gvi_competition_private.ai_jobs),
    gvi_competition_private.claim_ai_with_short(integer),
    gvi_competition_private.finish_ai_with_short(uuid,uuid,text,text,integer,boolean),
    public.gvi_publish_competition_with_short_ai(uuid,jsonb,jsonb) from public,anon,authenticated,service_role;
commit;
