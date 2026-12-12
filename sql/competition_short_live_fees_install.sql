begin;

create table gvi_competition_private.short_live_market_sessions (
    event_id uuid not null references gvi_competition_private.short_policies(event_id),
    through_day date not null,
    sessions date[] not null,
    observation jsonb not null check (jsonb_typeof(observation)='object'),
    recorded_at timestamptz not null default clock_timestamp(),
    primary key(event_id,through_day)
);
alter table gvi_competition_private.short_live_market_sessions enable row level security;
revoke all on gvi_competition_private.short_live_market_sessions from public,anon,authenticated,service_role;

create function gvi_competition_private.record_live_short_sessions(p_event uuid,p_evidence jsonb)
returns boolean language plpgsql security invoker set search_path=''
as $$
declare event gvi_competition_private.events;
declare yesterday date := (statement_timestamp() at time zone 'Asia/Taipei')::date-1;
declare started_day date;
declare confirmed date[];
declare saved gvi_competition_private.short_live_market_sessions;
begin
    select e.* into event from gvi_competition_private.events e
        join gvi_competition_private.short_policies p on p.event_id=e.id
        where e.id=p_event and e.state='running' and statement_timestamp()<e.ends_at for update of e;
    if not found then raise invalid_parameter_value; end if;
    started_day := (event.starts_at at time zone 'Asia/Taipei')::date;
    confirmed := gvi_competition_private.validated_short_sessions(p_evidence,started_day,yesterday,true);

    select * into saved from gvi_competition_private.short_live_market_sessions
        where event_id=p_event order by through_day desc limit 1;
    if found then
        if saved.through_day>yesterday or saved.sessions is distinct from
            array(select day from unnest(confirmed) dates(day) where day<=saved.through_day order by day) then
            raise exception using errcode='22023',message='新交易日證據與先前封存的日期不一致';
        end if;
        if saved.through_day=yesterday then return false; end if;
    end if;
    if exists(
        select 1 from gvi_competition_private.short_fills f
        join gvi_simulation_private.accounts a on a.id=f.account_id and a.competition_id=p_event
        where f.trading_day between started_day and yesterday and not f.trading_day=any(confirmed)
    ) then
        raise exception using errcode='22023',message='市場交易日證據漏列本場既有成交';
    end if;
    insert into gvi_competition_private.short_live_market_sessions(event_id,through_day,sessions,observation)
        values(p_event,yesterday,confirmed,p_evidence);
    return true;
end;
$$;

create function gvi_competition_private.check_terminal_short_sessions()
returns trigger language plpgsql security invoker set search_path=''
as $$
declare saved gvi_competition_private.short_live_market_sessions;
begin
    select * into saved from gvi_competition_private.short_live_market_sessions where event_id=new.event_id
        order by through_day desc limit 1;
    if found and saved.sessions is distinct from
        array(select day from unnest(new.sessions) dates(day) where day<=saved.through_day order by day) then
        raise exception using errcode='22023',message='賽末交易日與賽中封存的日期不一致';
    end if;
    return new;
end;
$$;

create trigger contest_terminal_short_matches_live_calendar before insert on gvi_competition_private.short_market_sessions
    for each row execute function gvi_competition_private.check_terminal_short_sessions();

create function gvi_competition_private.post_running_short_expenses(
    p_event uuid,p_limit integer,p_after_account uuid default null
)
returns jsonb language plpgsql security invoker set search_path=''
as $$
declare event gvi_competition_private.events;
declare market_days date[];
begin
    select e.* into event from gvi_competition_private.events e
        join gvi_competition_private.short_policies p on p.event_id=e.id
        where e.id=p_event and e.state='running' and statement_timestamp()<e.ends_at for update of e;
    select sessions into market_days from gvi_competition_private.short_live_market_sessions
        where event_id=p_event and through_day=(statement_timestamp() at time zone 'Asia/Taipei')::date-1;
    if event.id is null or market_days is null then
        raise exception using errcode='22023',message='需先封存截至昨日的實際交易日';
    end if;
    return gvi_competition_private.post_verified_short_expense_days(event,market_days,p_limit,p_after_account);
end;
$$;

revoke all on function gvi_competition_private.record_live_short_sessions(uuid,jsonb),
    gvi_competition_private.post_running_short_expenses(uuid,integer,uuid),
    gvi_competition_private.check_terminal_short_sessions()
from public,anon,authenticated,service_role;
commit;
