begin;
do $$
begin
    if not exists (select 1 from pg_roles where rolname = 'gvi_member_points_scheduler') then
        create role gvi_member_points_scheduler nologin noinherit;
    end if;
end;
$$;
grant usage on schema gvi_member_private to gvi_member_points_scheduler;
grant execute on function gvi_member_private.expire_points(integer) to gvi_member_points_scheduler;
commit;
