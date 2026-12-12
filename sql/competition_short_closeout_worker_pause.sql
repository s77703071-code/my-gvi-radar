begin;
do $$
begin
    if exists (select 1 from pg_attribute where attrelid=to_regclass('gvi_competition_private.settings')
               and attname='short_closeout_enabled' and not attisdropped) then
        update gvi_competition_private.settings set short_closeout_enabled=false where singleton;
    end if;
    if exists (select 1 from pg_roles where rolname='gvi_competition_closeout_worker') then
        if to_regprocedure('gvi_competition_private.claim_short_closeouts(integer)') is not null then
            revoke all on function gvi_competition_private.claim_short_closeouts(integer) from gvi_competition_closeout_worker;
        end if;
        if to_regprocedure('gvi_competition_private.run_short_closeout_page(uuid,uuid,jsonb,integer,uuid)') is not null then
            revoke all on function gvi_competition_private.run_short_closeout_page(uuid,uuid,jsonb,integer,uuid)
                from gvi_competition_closeout_worker;
        end if;
    end if;
end;
$$;
commit;
