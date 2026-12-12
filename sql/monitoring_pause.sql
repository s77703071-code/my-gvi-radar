begin;
revoke execute on function gvi_background_private.operations_summary(),public.gvi_operations_summary() from authenticated;
commit;
