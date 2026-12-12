begin;

alter table gvi_competition_private.settings
    add column short_closeout_enabled boolean not null default false;

create table gvi_competition_private.short_closeout_attempts (
    event_id uuid primary key references gvi_competition_private.short_policies(event_id),
    lease uuid not null,
    attempted_at timestamptz not null
);
alter table gvi_competition_private.short_closeout_attempts enable row level security;
revoke all on gvi_competition_private.short_closeout_attempts from public,anon,authenticated,service_role;

create function gvi_competition_private.claim_short_closeouts(p_limit integer)
returns jsonb language plpgsql security definer set search_path=''
as $$
declare jobs jsonb;
begin
    if p_limit is null or not p_limit between 1 and 10 then raise invalid_parameter_value; end if;
    perform 1 from gvi_competition_private.settings where singleton and short_closeout_enabled for share;
    if not found then return '[]'::jsonb; end if;

    perform pg_advisory_xact_lock(hashtextextended('zhengxu competition short closeout worker',0));
    with candidates as (
        select e.id,(e.starts_at at time zone 'Asia/Taipei')::date as first_day,
            (e.ends_at at time zone 'Asia/Taipei')::date as last_day,
            calendar.event_id is not null as calendar_available
        from gvi_competition_private.events e
        join gvi_competition_private.short_policies p on p.event_id=e.id
        left join gvi_competition_private.short_market_sessions calendar on calendar.event_id=e.id
        left join gvi_competition_private.short_closeout_attempts attempts on attempts.event_id=e.id
        where e.state='ended' and e.ends_at < statement_timestamp()
          and (e.ends_at at time zone 'Asia/Taipei')::date < (statement_timestamp() at time zone 'Asia/Taipei')::date
          and not exists(select 1 from gvi_competition_private.settlements s where s.event_id=e.id)
          and (attempts.attempted_at is null or attempts.attempted_at < statement_timestamp()-interval '10 minutes')
        order by attempts.attempted_at nulls first,e.ends_at,e.id
        limit p_limit
    ), claims as (
        insert into gvi_competition_private.short_closeout_attempts(event_id,lease,attempted_at)
        select id,gen_random_uuid(),statement_timestamp() from candidates
        on conflict (event_id) do update set lease=excluded.lease,attempted_at=excluded.attempted_at
        returning event_id,lease
    )
    select coalesce(jsonb_agg(jsonb_build_object(
        'event_id',c.id,'lease',claim.lease,'first_day',c.first_day,'last_day',c.last_day,
        'calendar_available',c.calendar_available
    ) order by c.last_day,c.id),'[]'::jsonb)
    into jobs from candidates c join claims claim on claim.event_id=c.id;
    return jobs;
end;
$$;

create function gvi_competition_private.run_short_closeout_page(
    p_event uuid,p_lease uuid,p_calendar jsonb,p_limit integer,p_after_account uuid
)
returns jsonb language plpgsql security definer set search_path=''
as $$
declare result jsonb;
begin
    perform 1 from gvi_competition_private.settings where singleton and short_closeout_enabled for share;
    if not found then raise insufficient_privilege; end if;
    perform 1 from gvi_competition_private.short_closeout_attempts
        where event_id=p_event and lease=p_lease and attempted_at > statement_timestamp()-interval '10 minutes'
        for update;
    if not found then raise insufficient_privilege; end if;

    if p_calendar is not null then
        perform gvi_competition_private.record_short_market_sessions(p_event,p_calendar);
    end if;
    result := gvi_competition_private.post_closed_short_expenses(p_event,p_limit,p_after_account);
    if result->>'next_after_account' is null then
        result := result || jsonb_build_object('terminal_cases_resolved',
            gvi_competition_private.finalize_expired_short_covers(p_event));
    else
        result := result || jsonb_build_object('terminal_cases_resolved',0);
    end if;
    return result;
end;
$$;

revoke all on function gvi_competition_private.claim_short_closeouts(integer),
    gvi_competition_private.run_short_closeout_page(uuid,uuid,jsonb,integer,uuid)
from public,anon,authenticated,service_role;
commit;
