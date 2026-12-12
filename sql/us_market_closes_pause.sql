begin;
revoke execute on function gvi_market_close_private.read_us(text),public.gvi_read_us_official_close(text)
    from authenticated;
do $$
begin
    if not has_function_privilege('authenticated','public.gvi_read_taiwan_official_close(text)','EXECUTE') then
        revoke usage on schema gvi_market_close_private from authenticated;
    end if;
    if exists(select 1 from pg_roles where rolname='gvi_us_market_close_worker') then
        revoke execute on function gvi_market_close_private.ingest_us(text,date,text,numeric,bigint,timestamptz,timestamptz)
            from gvi_us_market_close_worker;
        revoke usage on schema gvi_market_close_private from gvi_us_market_close_worker;
    end if;
end;
$$;
commit;
