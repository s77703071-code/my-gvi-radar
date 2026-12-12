begin;

alter table gvi_competition_private.settings
    add column short_live_expense_worker_enabled boolean not null default false,
    add column short_live_fee_guard_enabled boolean not null default false;

create function gvi_competition_private.short_prior_fees_ready(
    p_account uuid,p_event uuid,p_day date,p_cutoff timestamptz
)
returns boolean language plpgsql stable security invoker set search_path=''
as $$
declare market_days date[];
begin
    if not exists(
        select 1 from gvi_competition_private.short_fills f
        where f.account_id=p_account and f.trading_day<p_day
    ) then
        return true;
    end if;
    select archive.sessions into market_days from gvi_competition_private.short_live_market_sessions archive
        where archive.event_id=p_event and archive.through_day=p_day-1;
    return market_days is not null and not exists(
        select 1 from unnest(market_days) session(day)
        cross join lateral (
            select symbol from gvi_competition_private.short_fills f
            where f.account_id=p_account and f.trading_day<=session.day
              and f.executed_at<((session.day+1)::timestamp at time zone 'Asia/Taipei')
            group by f.symbol
            having sum(case when f.side='short' then f.shares else -f.shares end)>0
        ) exposure
        where not exists(
            select 1 from gvi_competition_private.short_fee_charges charge
            where charge.account_id=p_account and charge.trading_day=session.day
              and charge.recorded_at<=p_cutoff
        )
    );
end;
$$;

create function gvi_competition_private.require_prior_short_fees()
returns trigger language plpgsql security invoker set search_path=''
as $$
declare selected_event uuid;
begin
    if new.side not in ('buy','short') then return new; end if;
    perform 1 from gvi_competition_private.settings where singleton and short_live_fee_guard_enabled for share;
    if not found then return new; end if;
    select a.competition_id into selected_event from gvi_simulation_private.accounts a
        join gvi_competition_private.short_policies policy on policy.event_id=a.competition_id
        where a.id=new.account_id and a.venue='competition';
    if selected_event is not null and not gvi_competition_private.short_prior_fees_ready(
        new.account_id,selected_event,new.trading_day,new.executed_at
    ) then
        raise exception using errcode='22023',message='先前交易日的借券費仍待查核';
    end if;
    return new;
end;
$$;

create trigger contest_long_requires_prior_fees before insert on gvi_simulation_private.fills
    for each row execute function gvi_competition_private.require_prior_short_fees();
create trigger contest_short_requires_prior_fees before insert on gvi_competition_private.short_fills
    for each row execute function gvi_competition_private.require_prior_short_fees();

create function gvi_competition_private.claim_short_live_expenses(p_limit integer)
returns jsonb language plpgsql security definer set search_path=''
as $$
declare jobs jsonb;
declare yesterday date := (statement_timestamp() at time zone 'Asia/Taipei')::date-1;
begin
    if p_limit is null or not p_limit between 1 and 10 then raise invalid_parameter_value; end if;
    perform 1 from gvi_competition_private.settings where singleton and short_live_expense_worker_enabled for share;
    if not found then return '[]'::jsonb; end if;

    perform pg_advisory_xact_lock(hashtextextended('zhengxu competition short closeout worker',0));
    with candidates as (
        select e.id,(e.starts_at at time zone 'Asia/Taipei')::date as first_day,
            calendar.event_id is not null as calendar_available
        from gvi_competition_private.events e
        join gvi_competition_private.short_policies p on p.event_id=e.id
        left join gvi_competition_private.short_live_market_sessions calendar
            on calendar.event_id=e.id and calendar.through_day=yesterday
        left join gvi_competition_private.short_closeout_attempts attempts on attempts.event_id=e.id
        where e.state='running' and statement_timestamp()<e.ends_at
          and (e.starts_at at time zone 'Asia/Taipei')::date<=yesterday
          and exists(
              select 1 from gvi_simulation_private.accounts a
              join gvi_competition_private.short_fills f on f.account_id=a.id
              where a.venue='competition' and a.competition_id=e.id and f.trading_day<=yesterday
          )
          and (attempts.attempted_at is null or attempts.attempted_at < statement_timestamp()-interval '10 minutes')
        order by attempts.attempted_at nulls first,e.starts_at,e.id
        limit p_limit
    ), claims as (
        insert into gvi_competition_private.short_closeout_attempts(event_id,lease,attempted_at)
        select id,gen_random_uuid(),statement_timestamp() from candidates
        on conflict (event_id) do update set lease=excluded.lease,attempted_at=excluded.attempted_at
        returning event_id,lease
    )
    select coalesce(jsonb_agg(jsonb_build_object(
        'event_id',c.id,'lease',claim.lease,'first_day',c.first_day,'last_day',yesterday,
        'calendar_available',c.calendar_available
    ) order by c.first_day,c.id),'[]'::jsonb)
    into jobs from candidates c join claims claim on claim.event_id=c.id;
    return jobs;
end;
$$;

create function gvi_competition_private.run_short_live_expense_page(
    p_event uuid,p_lease uuid,p_calendar jsonb,p_limit integer,p_after_account uuid
)
returns jsonb language plpgsql security definer set search_path=''
as $$
begin
    perform 1 from gvi_competition_private.settings where singleton and short_live_expense_worker_enabled for share;
    if not found then raise insufficient_privilege; end if;
    perform 1 from gvi_competition_private.short_closeout_attempts
        where event_id=p_event and lease=p_lease and attempted_at > statement_timestamp()-interval '10 minutes'
        for update;
    if not found then raise insufficient_privilege; end if;

    if p_calendar is not null then
        perform gvi_competition_private.record_live_short_sessions(p_event,p_calendar);
    end if;
    return gvi_competition_private.post_running_short_expenses(p_event,p_limit,p_after_account)
        || jsonb_build_object('terminal_cases_resolved',0);
end;
$$;

revoke all on function gvi_competition_private.claim_short_live_expenses(integer),
    gvi_competition_private.run_short_live_expense_page(uuid,uuid,jsonb,integer,uuid),
    gvi_competition_private.short_prior_fees_ready(uuid,uuid,date,timestamptz),
    gvi_competition_private.require_prior_short_fees()
from public,anon,authenticated,service_role;
commit;
