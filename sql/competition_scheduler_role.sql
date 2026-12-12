begin;
do $$
begin
    if not exists (select 1 from pg_roles where rolname = 'gvi_competition_scheduler') then
        create role gvi_competition_scheduler nologin noinherit;
    end if;
end;
$$;
grant usage on schema gvi_competition_private to gvi_competition_scheduler;
grant execute on function gvi_competition_private.advance_due(integer) to gvi_competition_scheduler;
update gvi_competition_private.settings set scheduler_enabled = true where singleton;
commit;
