begin;
do $$
begin
    if not exists(select 1 from pg_roles where rolname='gvi_us_market_close_worker') then
        create role gvi_us_market_close_worker nologin noinherit;
    end if;
end;
$$;
grant usage on schema gvi_market_close_private to gvi_us_market_close_worker;
grant execute on function gvi_market_close_private.ingest_us(text,date,text,numeric,bigint,timestamptz,timestamptz)
    to gvi_us_market_close_worker;
commit;
