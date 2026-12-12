begin;
do $$
begin
    if to_regprocedure('public.gvi_pay_competition_short_dividend(uuid,uuid,date,text)') is not null then
        revoke all on function gvi_competition_private.own_short_dividend_balance(uuid),
            gvi_competition_private.pay_own_short_dividend(uuid,uuid,date,text),
            public.gvi_own_competition_short_dividends(uuid),public.gvi_pay_competition_short_dividend(uuid,uuid,date,text)
        from public,anon,authenticated,service_role;
    end if;
end;
$$;
commit;
