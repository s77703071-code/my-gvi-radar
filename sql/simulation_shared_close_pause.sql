begin;
do $$
begin
    if to_regrole('gvi_background_quote_worker') is not null
        and to_regprocedure('gvi_market_close_private.read_simulation_taiwan_close(text,timestamptz)') is not null then
        revoke execute on function gvi_market_close_private.read_simulation_taiwan_close(text,timestamptz)
        from gvi_background_quote_worker;
        if not exists (
            select 1 from pg_proc p where p.pronamespace = 'gvi_market_close_private'::regnamespace
              and has_function_privilege('gvi_background_quote_worker', p.oid, 'EXECUTE')
        ) then
            revoke usage on schema gvi_market_close_private from gvi_background_quote_worker;
        end if;
    end if;
end;
$$;
commit;
