begin;
grant usage on schema gvi_market_close_private to authenticated;
grant execute on function gvi_market_close_private.read_taiwan(text,timestamptz),
    public.gvi_read_taiwan_official_close(text) to authenticated;
commit;
