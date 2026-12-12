begin;
grant usage on schema gvi_market_close_private to gvi_market_close_worker;
grant execute on function gvi_market_close_private.sync_competition_taiwan_closes(integer) to gvi_market_close_worker;
grant execute on function public.gvi_competition_taiwan_symbols() to authenticated;
update gvi_competition_private.settings set taiwan_close_sync_enabled=true where singleton;
commit;
