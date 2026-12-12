begin;
update gvi_competition_private.settings set scheduler_enabled=false where singleton;
do $$
begin
    if exists(select 1 from pg_roles where rolname='gvi_competition_scheduler') then
        revoke execute on function gvi_competition_private.advance_due(integer) from gvi_competition_scheduler;
        revoke usage on schema gvi_competition_private from gvi_competition_scheduler;
    end if;
    if exists(select 1 from pg_roles where rolname='gvi_member_points_scheduler') then
        revoke execute on function gvi_member_private.expire_points(integer) from gvi_member_points_scheduler;
        revoke usage on schema gvi_member_private from gvi_member_points_scheduler;
    end if;
end;
$$;
commit;
