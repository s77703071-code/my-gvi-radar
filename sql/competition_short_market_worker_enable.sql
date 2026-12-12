begin;
do $$
begin
    if not exists (select 1 from pg_roles where rolname='gvi_competition_short_market_worker') then
        create role gvi_competition_short_market_worker nologin noinherit;
    elsif exists (select 1 from pg_roles where rolname='gvi_competition_short_market_worker'
                  and (rolcanlogin or rolinherit or rolsuper or rolcreaterole or rolcreatedb or rolreplication or rolbypassrls)) then
        raise exception 'Unexpected competition short market role attributes';
    end if;
end;
$$;
grant usage on schema gvi_competition_private to gvi_competition_short_market_worker;
grant execute on function gvi_competition_private.pending_short_distributions(integer),
    gvi_competition_private.submit_short_distributions(date,text,jsonb) to gvi_competition_short_market_worker;
update gvi_competition_private.settings set short_market_worker_enabled=true where singleton;
commit;
