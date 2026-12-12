begin;
grant usage on schema gvi_competition_private to authenticated;
grant execute on function gvi_competition_private.own_short_fee_balance(uuid),
    gvi_competition_private.pay_own_short_fee(uuid,uuid,date),public.gvi_own_competition_short_fees(uuid),
    public.gvi_pay_competition_short_fee(uuid,uuid,date) to authenticated;
commit;
