begin;
grant usage on schema gvi_competition_private to authenticated;
grant execute on function gvi_competition_private.own_short_cover_deficits(uuid),
    gvi_competition_private.pay_own_short_cover_deficit(uuid,uuid,uuid),
    public.gvi_own_competition_short_cover_deficits(uuid),public.gvi_pay_competition_short_cover_deficit(uuid,uuid,uuid)
to authenticated;
commit;
