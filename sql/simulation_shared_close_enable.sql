begin;
grant usage on schema gvi_market_close_private to gvi_background_quote_worker;
grant execute on function gvi_market_close_private.read_simulation_taiwan_close(text,timestamptz)
to gvi_background_quote_worker;
commit;
