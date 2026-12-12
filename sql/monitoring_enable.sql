begin;
grant usage on schema gvi_background_private to authenticated;
grant execute on function gvi_background_private.operations_summary(),public.gvi_operations_summary() to authenticated;
commit;
