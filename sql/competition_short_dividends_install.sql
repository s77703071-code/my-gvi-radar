begin;

create function gvi_competition_private.record_short_distribution(p_input gvi_competition_private.short_cash_distributions)
returns boolean language plpgsql security invoker set search_path=''
as $$
declare existing gvi_competition_private.short_cash_distributions;
begin
    if p_input.observed_at>clock_timestamp() or not isfinite(p_input.observed_at)
        or (p_input.kind='none' and p_input.observed_at < ((p_input.ex_day+time '13:33') at time zone 'Asia/Taipei')) then
        raise exception using errcode='22023',message='除權息資料的觀察時點無法核對';
    end if;
    insert into gvi_competition_private.short_cash_distributions
        (symbol,ex_day,observed_at,kind,per_share,evidence_sha256)
        values (p_input.symbol,p_input.ex_day,p_input.observed_at,p_input.kind,p_input.per_share,p_input.evidence_sha256)
        on conflict (symbol,ex_day,observed_at) do nothing returning * into existing;
    if found then return true; end if;
    select * into existing from gvi_competition_private.short_cash_distributions
        where (symbol,ex_day,observed_at)=(p_input.symbol,p_input.ex_day,p_input.observed_at);
    if (to_jsonb(existing)-'received_at') is distinct from (to_jsonb(p_input)-'received_at') then
        raise exception using errcode='22023',message='同一時間的除權息證據不一致';
    end if;
    return false;
end;
$$;

create function gvi_competition_private.post_short_dividend_compensation(
    p_event uuid,p_account uuid,p_symbol text,p_day date,p_cutoff timestamptz
)
returns jsonb language plpgsql security invoker set search_path=''
as $$
declare event gvi_competition_private.events;
declare ledger gvi_simulation_private.accounts;
declare existing gvi_competition_private.short_dividend_charges;
declare distribution gvi_competition_private.short_cash_distributions;
declare eligible bigint;
declare before_open timestamptz;
declare payable numeric;
declare paid numeric;
begin
    select e.* into event from gvi_competition_private.events e
      join gvi_competition_private.short_policies p on p.event_id=e.id
      where e.id=p_event and e.state in ('running','ended') and p.policy->'symbols' ? p_symbol
      for share of e;
    select * into ledger from gvi_simulation_private.accounts
      where id=p_account and competition_id=p_event and venue='competition' for update;
    if ledger.id is null or event.id is null or p_day is null or p_cutoff is null
        or p_cutoff>statement_timestamp() or (p_cutoff at time zone 'Asia/Taipei')::date<>p_day
        or p_cutoff>=event.ends_at then
        raise exception using errcode='22023',message='除息補償日期或本場帳本無法核對';
    end if;
    before_open := (p_day+time '09:00') at time zone 'Asia/Taipei';
    if before_open<event.starts_at or p_cutoff<before_open then
        raise exception using errcode='22023',message='除息日不在可計算的賽期';
    end if;
    select * into existing from gvi_competition_private.short_dividend_charges
        where (account_id,symbol,ex_day)=(p_account,p_symbol,p_day);
    if found then return to_jsonb(existing)-'account_id'; end if;
    select coalesce(sum(case when side='short' then shares else -shares end),0) into eligible
        from gvi_competition_private.short_fills
        where account_id=p_account and symbol=p_symbol and trading_day<p_day
          and executed_at<before_open and executed_at>=event.starts_at;
    if eligible<=0 then return jsonb_build_object('status','no_prior_short','eligible_shares',0); end if;
    select * into distribution from gvi_competition_private.short_cash_distributions
        where symbol=p_symbol and ex_day=p_day and observed_at<=p_cutoff and received_at<=p_cutoff
        order by observed_at desc limit 1;
    if not found or distribution.kind='other' then
        raise exception using errcode='22023',message='空單除權息補償缺少可核對的現金資料';
    end if;
    payable := distribution.per_share*eligible;
    paid := least(payable,ledger.cash);
    insert into gvi_competition_private.short_dividend_charges
        (account_id,symbol,ex_day,observed_at,eligible_shares,amount,amount_paid)
        values (p_account,p_symbol,p_day,distribution.observed_at,eligible,payable,paid)
        returning * into existing;
    update gvi_simulation_private.accounts set cash=cash-paid where id=p_account;
    return to_jsonb(existing)-'account_id';
end;
$$;

revoke all on function gvi_competition_private.record_short_distribution(gvi_competition_private.short_cash_distributions),
    gvi_competition_private.post_short_dividend_compensation(uuid,uuid,text,date,timestamptz)
    from public, anon, authenticated, service_role;
commit;
