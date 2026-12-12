begin;
-- Assign this role only to the dedicated quote worker login.
do $$
begin
    if not exists(select 1 from pg_roles where rolname='gvi_simulation_quote_worker') then
        create role gvi_simulation_quote_worker nologin noinherit;
    end if;
end;
$$;
grant usage on schema gvi_simulation_private to gvi_simulation_quote_worker;
grant execute on function gvi_simulation_private.ingest_official_close(text, date, numeric, timestamptz)
    to gvi_simulation_quote_worker;
commit;
