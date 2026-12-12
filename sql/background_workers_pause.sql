begin;
do $$
begin
    if exists(select 1 from pg_roles where rolname='gvi_background_quote_worker') then
        revoke execute on function gvi_background_private.claim_quote_job(),
            gvi_background_private.complete_quote_job(uuid,uuid,text,date,numeric,timestamptz)
            from gvi_background_quote_worker;
        revoke usage on schema gvi_background_private from gvi_background_quote_worker;
    end if;
    if exists(select 1 from pg_roles where rolname='gvi_simulation_quote_worker') then
        revoke execute on function gvi_simulation_private.ingest_official_close(text,date,numeric,timestamptz)
            from gvi_simulation_quote_worker;
        revoke usage on schema gvi_simulation_private from gvi_simulation_quote_worker;
    end if;
end;
$$;
commit;
