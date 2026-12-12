begin;

alter table gvi_competition_private.settings
    add column short_live_risk_worker_enabled boolean not null default false;

create function gvi_competition_private.run_live_short_risk(p_limit integer,p_after_account uuid default null)
returns jsonb language plpgsql security definer set search_path=''
as $$
declare accepted_at timestamptz := statement_timestamp();
declare trading_day date := (accepted_at at time zone 'Asia/Taipei')::date;
declare close_gate timestamptz := (trading_day+time '13:33') at time zone 'Asia/Taipei';
declare target record;
declare request uuid;
declare valuation jsonb;
declare cover_result jsonb;
declare visited integer := 0;
declare reviewed integer := 0;
declare awaiting integer := 0;
declare covered integer := 0;
declare queued integer := 0;
declare account_covered integer;
declare account_queued integer;
declare last_account uuid;
begin
    if p_limit is null or not p_limit between 1 and 100 then raise invalid_parameter_value; end if;
    perform 1 from gvi_competition_private.settings where singleton
        and short_live_risk_worker_enabled and short_live_fee_guard_enabled and short_intraday_compensation_enabled
        for share;
    if not found then raise insufficient_privilege; end if;

    for target in
        select a.id as account_id,e.id as event_id
        from gvi_simulation_private.accounts a
        join gvi_competition_private.events e on e.id=a.competition_id and e.state='running'
        join gvi_competition_private.short_policies p on p.event_id=e.id
        where a.venue='competition' and accepted_at>=greatest(close_gate,e.starts_at) and accepted_at<e.ends_at
          and (p_after_account is null or a.id>p_after_account)
          and (exists(select 1 from gvi_competition_private.short_positions q where q.account_id=a.id)
               or exists(select 1 from gvi_competition_private.short_forced_covers q
                         where q.account_id=a.id and q.status='pending' and q.triggered_on<trading_day))
        order by a.id limit p_limit
    loop
        visited := visited+1;
        last_account := target.account_id;
        account_covered := 0;
        account_queued := 0;
        begin
            perform 1 from gvi_competition_private.events
                where id=target.event_id and state='running' for share;
            if not found then raise invalid_parameter_value; end if;
            perform 1 from gvi_simulation_private.accounts where id=target.account_id for update;
            if (not found or not gvi_competition_private.short_prior_fees_ready(
                    target.account_id,target.event_id,trading_day,accepted_at)
                or exists(
                    select 1 from gvi_competition_private.carried_short_symbols(target.account_id,trading_day) prior
                    where not exists(select 1 from gvi_competition_private.short_dividend_charges charge
                        where charge.account_id=target.account_id and charge.ex_day=trading_day
                          and charge.symbol=prior.symbol and charge.recorded_at<=accepted_at)
                )) then
                raise invalid_parameter_value;
            end if;
            valuation := gvi_competition_private.short_portfolio_mark(target.event_id,target.account_id,trading_day,accepted_at);
            if valuation->>'status' is distinct from 'complete' or exists(
                select 1 from jsonb_array_elements(valuation->'marks') mark
                where (mark->>'observed_at')::timestamptz<close_gate
            ) then
                raise invalid_parameter_value;
            end if;
            for request in
                select id from gvi_competition_private.short_forced_covers
                where account_id=target.account_id and status='pending' and triggered_on<trading_day
                order by triggered_on,symbol,id
            loop
                cover_result := gvi_competition_private.run_short_risk_cover(request,trading_day,accepted_at);
                if cover_result->>'status'='executed' then account_covered := account_covered+1; end if;
            end loop;
            account_queued := gvi_competition_private.queue_short_risk_covers(
                target.event_id,target.account_id,trading_day,accepted_at);
            reviewed := reviewed+1;
            covered := covered+account_covered;
            queued := queued+account_queued;
        exception when invalid_parameter_value or insufficient_privilege then
            awaiting := awaiting+1;
        end;
    end loop;
    return jsonb_build_object('accounts_examined',visited,'accounts_reviewed',reviewed,
        'accounts_awaiting_evidence',awaiting,'covers_executed',covered,'covers_queued',queued,
        'next_after_account',case when visited=p_limit then last_account end);
end;
$$;

revoke all on function gvi_competition_private.run_live_short_risk(integer,uuid)
from public,anon,authenticated,service_role;
commit;
