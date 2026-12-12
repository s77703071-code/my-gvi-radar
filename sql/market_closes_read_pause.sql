begin;
revoke execute on function gvi_market_close_private.read_taiwan(text,timestamptz),
    public.gvi_read_taiwan_official_close(text) from authenticated;
do $$
begin
    if not has_function_privilege('authenticated','public.gvi_read_us_official_close(text)','EXECUTE') then
        revoke usage on schema gvi_market_close_private from authenticated;
    end if;
end;
$$;
commit;
