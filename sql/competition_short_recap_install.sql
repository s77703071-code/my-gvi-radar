begin;
create function gvi_competition_private.recap_evidence_with_short(p_event uuid)
returns jsonb language plpgsql stable security definer set search_path=''
as $$
declare principal uuid := gvi_simulation_private.verified_owner();
declare base jsonb;
declare ledger uuid;
declare settlement_time timestamptz;
declare valuation_end date;
declare charges jsonb;
begin
    if not has_function_privilege('authenticated','public.gvi_competition_recap_evidence(uuid)','EXECUTE') then
        raise insufficient_privilege;
    end if;
    base := gvi_competition_private.recap_evidence(p_event);
    if base->>'status' is distinct from 'ready'
        or not exists(select 1 from gvi_competition_private.short_policies where event_id=p_event) then
        return base;
    end if;
    select a.id,s.recorded_at,(s.policy#>>'{valuation_days,-1}')::date into ledger,settlement_time,valuation_end
    from gvi_simulation_private.accounts a join gvi_competition_private.settlements s on s.event_id=a.competition_id
    where a.user_id=principal and a.venue='competition' and a.competition_id=p_event;
    if not found or valuation_end is null then return base; end if;
    select jsonb_build_object(
        'shorts',count(*) filter(where f.side='short'),'covers',count(*) filter(where f.side='cover'),
        'forced_covers',count(*) filter(where f.side='cover' and exists(
            select 1 from gvi_competition_private.short_forced_covers c where (c.account_id,c.id)=(ledger,f.operation_id))),
        'turnover_cost',coalesce(sum(f.commission+f.tax),0)::text,
        'first_at',min(f.executed_at),'last_at',max(f.executed_at),
        'symbols',coalesce(jsonb_agg(distinct f.symbol order by f.symbol),'[]'),
        'borrow_fees',(select coalesce(sum(amount),0)::text from gvi_competition_private.short_fee_charges
                        where account_id=ledger and recorded_at<=settlement_time and trading_day<=valuation_end),
        'cash_compensation',(select coalesce(sum(amount),0)::text from gvi_competition_private.short_dividend_charges
                              where account_id=ledger and recorded_at<=settlement_time and ex_day<=valuation_end)
    ) into charges from gvi_competition_private.short_fills f
      where f.account_id=ledger and f.executed_at<=settlement_time and f.trading_day<=valuation_end;
    return base||jsonb_build_object('short_trades',charges);
end;
$$;

create function public.gvi_competition_short_recap_evidence(p_event uuid)
returns jsonb language sql stable security invoker set search_path=''
as $$ select gvi_competition_private.recap_evidence_with_short(p_event); $$;
revoke all on function gvi_competition_private.recap_evidence_with_short(uuid),
    public.gvi_competition_short_recap_evidence(uuid) from public,anon,authenticated,service_role;
commit;
