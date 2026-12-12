begin;
grant usage on schema gvi_member_private to authenticated;
grant execute on function gvi_member_private.my_benefits(), public.gvi_my_member_benefits() to authenticated;
commit;
