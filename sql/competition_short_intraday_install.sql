begin;

alter table gvi_competition_private.settings
    add column short_intraday_compensation_enabled boolean not null default false;

create function gvi_competition_private.carried_short_symbols(p_account uuid,p_day date)
returns table(symbol text) language sql stable security invoker set search_path=''
as $$
    select f.symbol from gvi_competition_private.short_fills f
    where f.account_id=p_account and f.trading_day<p_day
      and f.executed_at < ((p_day+time '09:00') at time zone 'Asia/Taipei')
    group by f.symbol
    having sum(case when f.side='short' then f.shares else -f.shares end)>0;
$$;

create function gvi_competition_private.require_live_compensation()
returns trigger language plpgsql security invoker set search_path=''
as $$
begin
    perform 1 from gvi_competition_private.settings
        where singleton and short_intraday_compensation_enabled for share;
    if not found then return new; end if;
    if exists(
        select 1
        from gvi_simulation_private.accounts ledger
        join gvi_competition_private.short_policies policy on policy.event_id=ledger.competition_id
        cross join lateral gvi_competition_private.carried_short_symbols(ledger.id,new.trading_day) prior
        where ledger.id=new.account_id and ledger.venue='competition'
          and not exists(
            select 1 from gvi_competition_private.short_dividend_charges charge
            where charge.account_id=ledger.id and charge.symbol=prior.symbol
              and charge.ex_day=new.trading_day and charge.recorded_at<=new.executed_at
          )
    ) then
        raise exception using errcode='22023',message='未完成當日空單除息補償，請等候已核對的資料';
    end if;
    return new;
end;
$$;

create trigger contest_long_requires_live_compensation before insert on gvi_simulation_private.fills
    for each row execute function gvi_competition_private.require_live_compensation();
create trigger contest_short_requires_live_compensation before insert on gvi_competition_private.short_fills
    for each row execute function gvi_competition_private.require_live_compensation();

create function gvi_competition_private.post_live_short_compensation(p_limit integer,p_after_account uuid default null)
returns jsonb language plpgsql security definer set search_path=''
as $$
declare current_day date := (statement_timestamp() at time zone 'Asia/Taipei')::date;
declare target record;
declare short_symbol text;
declare visited integer := 0;
declare posted integer := 0;
declare awaiting integer := 0;
declare last_account uuid;
begin
    if p_limit is null or not p_limit between 1 and 100 then raise invalid_parameter_value; end if;
    perform 1 from gvi_competition_private.settings
        where singleton and short_intraday_compensation_enabled for share;
    if not found then raise insufficient_privilege; end if;

    for target in
        select a.id, event.id as event_id, array_agg(prior.symbol order by prior.symbol) as remaining
        from gvi_simulation_private.accounts a
        join gvi_competition_private.events event on event.id=a.competition_id and event.state='running'
        join gvi_competition_private.short_policies policy on policy.event_id=event.id
        cross join lateral gvi_competition_private.carried_short_symbols(a.id,current_day) prior
        where a.venue='competition' and (p_after_account is null or a.id>p_after_account)
            and statement_timestamp()<event.ends_at
            and statement_timestamp()>=((current_day+time '13:33') at time zone 'Asia/Taipei')
            and ((current_day+time '09:00') at time zone 'Asia/Taipei')>=event.starts_at
            and not exists(
                select 1 from gvi_competition_private.short_dividend_charges charge
                where charge.account_id=a.id and charge.symbol=prior.symbol and charge.ex_day=current_day
            )
        group by a.id,event.id
        order by a.id limit p_limit
    loop
        visited := visited+1;
        last_account := target.id;
        begin
            foreach short_symbol in array target.remaining loop
                if not exists(select 1 from gvi_simulation_private.close_observations close
                              where close.symbol=short_symbol and close.trading_day=current_day and close.source='TWSE'
                                and close.observed_at>=((current_day+time '13:33') at time zone 'Asia/Taipei')
                                and close.observed_at<=statement_timestamp()) then
                    raise invalid_parameter_value;
                end if;
                perform gvi_competition_private.post_short_dividend_compensation(
                    target.event_id,target.id,short_symbol,current_day,statement_timestamp());
            end loop;
            posted := posted+1;
        exception when invalid_parameter_value then
            awaiting := awaiting+1;
        end;
    end loop;
    return jsonb_build_object('accounts_examined',visited,'accounts_posted',posted,'accounts_awaiting_evidence',awaiting,
        'next_after_account',case when visited=p_limit then last_account end);
end;
$$;

revoke all on function gvi_competition_private.carried_short_symbols(uuid,date),
    gvi_competition_private.require_live_compensation(),gvi_competition_private.post_live_short_compensation(integer,uuid)
from public,anon,authenticated,service_role;
commit;
