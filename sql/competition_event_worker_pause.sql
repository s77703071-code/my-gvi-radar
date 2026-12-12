begin;
do $$
begin
    if exists(select 1 from pg_roles where rolname='gvi_competition_scheduler') then
        revoke execute on function gvi_competition_private.advance_due(integer) from gvi_competition_scheduler;
        revoke usage on schema gvi_competition_private from gvi_competition_scheduler;
    end if;
end;
$$;
commit;
