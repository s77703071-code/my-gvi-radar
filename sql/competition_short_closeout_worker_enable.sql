begin;
do $$
begin
    if not exists (select 1 from pg_roles where rolname='gvi_competition_closeout_worker') then
        create role gvi_competition_closeout_worker nologin noinherit;
    elsif exists (select 1 from pg_roles where rolname='gvi_competition_closeout_worker'
                  and (rolcanlogin or rolinherit or rolsuper or rolcreaterole or rolcreatedb or rolreplication or rolbypassrls)) then
        raise exception 'Unexpected competition closeout role attributes';
    end if;
end;
$$;
grant usage on schema gvi_competition_private to gvi_competition_closeout_worker;
grant execute on function gvi_competition_private.claim_short_closeouts(integer),
    gvi_competition_private.run_short_closeout_page(uuid,uuid,jsonb,integer,uuid) to gvi_competition_closeout_worker;
update gvi_competition_private.settings set short_closeout_enabled=true where singleton;
commit;
