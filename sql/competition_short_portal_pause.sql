begin;
do $$
begin
    if to_regprocedure('public.gvi_competition_short_portfolio(uuid)') is not null then
        revoke all on function gvi_competition_private.short_portal(uuid),
            public.gvi_competition_short_portfolio(uuid),
            gvi_competition_private.place_short(uuid,uuid,text,text,integer,date,timestamptz),
            public.gvi_place_competition_short(uuid,uuid,text,text,integer,date,timestamptz)
        from public,anon,authenticated,service_role;
    end if;
end;
$$;
commit;
