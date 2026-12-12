begin;
grant usage on schema gvi_competition_private to authenticated;
grant execute on function gvi_competition_private.own_short_dividend_balance(uuid),
    gvi_competition_private.pay_own_short_dividend(uuid,uuid,date,text),
    public.gvi_own_competition_short_dividends(uuid),public.gvi_pay_competition_short_dividend(uuid,uuid,date,text)
to authenticated;
commit;
