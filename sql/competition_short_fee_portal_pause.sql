begin;
do $$
begin
    if to_regprocedure('public.gvi_pay_competition_short_fee(uuid,uuid,date)') is not null then
        revoke all on function gvi_competition_private.own_short_fee_balance(uuid),
            gvi_competition_private.pay_own_short_fee(uuid,uuid,date),public.gvi_own_competition_short_fees(uuid),
            public.gvi_pay_competition_short_fee(uuid,uuid,date) from public,anon,authenticated,service_role;
    end if;
end;
$$;
commit;
