begin;
do $$
begin
    if exists (select 1 from pg_attribute where attrelid=to_regclass('gvi_competition_private.settings')
               and attname='short_live_risk_worker_enabled' and not attisdropped) then
        update gvi_competition_private.settings set short_live_risk_worker_enabled=false where singleton;
    end if;
    if to_regprocedure('gvi_competition_private.run_live_short_risk(integer,uuid)') is not null
        and exists (select 1 from pg_roles where rolname='gvi_competition_short_risk_worker') then
        revoke all on function gvi_competition_private.run_live_short_risk(integer,uuid)
            from gvi_competition_short_risk_worker;
    end if;
end;
$$;
commit;
