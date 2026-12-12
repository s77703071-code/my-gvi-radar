begin;
grant usage on schema gvi_market_close_private to authenticated;
grant execute on function gvi_market_close_private.read_us(text),public.gvi_read_us_official_close(text)
    to authenticated;
commit;
