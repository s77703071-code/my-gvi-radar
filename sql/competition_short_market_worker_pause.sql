begin;
do $$
begin
    if exists (select 1 from pg_attribute where attrelid=to_regclass('gvi_competition_private.settings')
               and attname='short_market_worker_enabled' and not attisdropped) then
        update gvi_competition_private.settings set short_market_worker_enabled=false where singleton;
    end if;
    if exists (select 1 from pg_roles where rolname='gvi_competition_short_market_worker') then
        if to_regprocedure('gvi_competition_private.pending_short_distributions(integer)') is not null then
            revoke all on function gvi_competition_private.pending_short_distributions(integer)
                from gvi_competition_short_market_worker;
        end if;
        if to_regprocedure('gvi_competition_private.submit_short_distributions(date,text,jsonb)') is not null then
            revoke all on function gvi_competition_private.submit_short_distributions(date,text,jsonb)
                from gvi_competition_short_market_worker;
        end if;
    end if;
end;
$$;
commit;
