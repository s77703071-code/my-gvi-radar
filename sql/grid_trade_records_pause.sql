begin;
revoke select, insert on public.gvi_grid_trade_records from authenticated;
commit;
