begin;
do $$
begin
    if not exists (select 1 from pg_roles where rolname='gvi_competition_short_compensation_worker') then
        create role gvi_competition_short_compensation_worker nologin noinherit;
    elsif exists (select 1 from pg_roles where rolname='gvi_competition_short_compensation_worker'
                  and (rolcanlogin or rolinherit or rolsuper or rolcreaterole or rolcreatedb or rolreplication or rolbypassrls)) then
        raise exception 'Unexpected short compensation role attributes';
    end if;
end;
$$;
grant usage on schema gvi_competition_private to gvi_competition_short_compensation_worker;
grant execute on function gvi_competition_private.post_live_short_compensation(integer,uuid)
    to gvi_competition_short_compensation_worker;
update gvi_competition_private.settings set short_intraday_compensation_enabled=true where singleton;
commit;
