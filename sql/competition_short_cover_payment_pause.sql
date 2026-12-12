begin;
do $$
begin
    if to_regprocedure('public.gvi_pay_competition_short_cover_deficit(uuid,uuid,uuid)') is not null then
        revoke all on function gvi_competition_private.own_short_cover_deficits(uuid),
            gvi_competition_private.pay_own_short_cover_deficit(uuid,uuid,uuid),
            public.gvi_own_competition_short_cover_deficits(uuid),public.gvi_pay_competition_short_cover_deficit(uuid,uuid,uuid)
        from public,anon,authenticated,service_role;
    end if;
end;
$$;
commit;
