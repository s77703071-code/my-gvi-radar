begin;
do $$
begin
    if to_regprocedure('gvi_market_close_private.sync_competition_taiwan_closes(integer)') is not null then
        update gvi_competition_private.settings set taiwan_close_sync_enabled=false where singleton;
        revoke all on function gvi_market_close_private.competition_taiwan_symbols(),public.gvi_competition_taiwan_symbols()
            from public,anon,authenticated,service_role;
        if exists(select 1 from pg_roles where rolname='gvi_market_close_worker') then
            revoke all on function gvi_market_close_private.sync_competition_taiwan_closes(integer) from gvi_market_close_worker;
        end if;
    end if;
end;
$$;
commit;
