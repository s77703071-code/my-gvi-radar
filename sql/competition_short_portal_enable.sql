begin;
do $$
begin
    if not gvi_competition_private.short_order_services_enabled() then
        raise exception using errcode='55000',message='啟用空單委託前須開放券源查核及賽中與賽後風控作業';
    end if;
end;
$$;
grant usage on schema gvi_competition_private to authenticated;
grant execute on function gvi_competition_private.short_portal(uuid),
    public.gvi_competition_short_portfolio(uuid),
    gvi_competition_private.place_short(uuid,uuid,text,text,integer,date,timestamptz),
    public.gvi_place_competition_short(uuid,uuid,text,text,integer,date,timestamptz) to authenticated;
commit;
