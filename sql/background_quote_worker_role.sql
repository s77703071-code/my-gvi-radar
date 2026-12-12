begin;
do $$
begin
    if not exists(select 1 from pg_roles where rolname='gvi_background_quote_worker') then
        create role gvi_background_quote_worker nologin noinherit;
    end if;
end;
$$;
grant usage on schema gvi_background_private to gvi_background_quote_worker;
grant execute on function gvi_background_private.claim_quote_job(),
    gvi_background_private.complete_quote_job(uuid,uuid,text,date,numeric,timestamptz) to gvi_background_quote_worker;
update gvi_background_private.settings set quote_jobs_enabled=true where singleton;
commit;
