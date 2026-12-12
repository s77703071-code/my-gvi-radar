begin;
do $$
begin
    if not exists (select 1 from pg_roles where rolname='gvi_competition_short_risk_worker') then
        create role gvi_competition_short_risk_worker nologin noinherit;
    elsif exists (select 1 from pg_roles where rolname='gvi_competition_short_risk_worker'
                  and (rolcanlogin or rolinherit or rolsuper or rolcreaterole or rolcreatedb or rolreplication or rolbypassrls)) then
        raise exception 'Unexpected competition short risk role attributes';
    end if;
end;
$$;
grant usage on schema gvi_competition_private to gvi_competition_short_risk_worker;
grant execute on function gvi_competition_private.run_live_short_risk(integer,uuid) to gvi_competition_short_risk_worker;
update gvi_competition_private.settings set short_live_risk_worker_enabled=true where singleton;
commit;
