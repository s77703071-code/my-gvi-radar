begin;
do $$
begin
    if not exists(select 1 from pg_roles where rolname='gvi_hedge_grid_watch_worker') then
        create role gvi_hedge_grid_watch_worker nologin noinherit;
    elsif exists(select 1 from pg_roles where rolname='gvi_hedge_grid_watch_worker'
                    and (rolcanlogin or rolinherit or rolsuper or rolcreaterole or rolcreatedb or rolreplication or rolbypassrls)) then
        raise exception 'Unexpected hedge grid watch role attributes';
    end if;
end;
$$;
grant usage on schema gvi_hedge_grid_watch_private to authenticated,gvi_hedge_grid_watch_worker;
grant execute on function gvi_hedge_grid_watch_private.set_watch(uuid,boolean),
    gvi_hedge_grid_watch_private.read_watch(uuid),gvi_hedge_grid_watch_private.read_alert(uuid),
    public.gvi_set_hedge_grid_watch(uuid,boolean),public.gvi_read_hedge_grid_watch(uuid),
    public.gvi_hedge_grid_watch_alert(uuid),gvi_hedge_grid_watch_private.alert_evidence(uuid),
    public.gvi_hedge_grid_watch_alert_evidence(uuid) to authenticated;
grant execute on function gvi_hedge_grid_watch_private.claim(),
    gvi_hedge_grid_watch_private.finish(uuid,uuid,text,jsonb,date),
    gvi_hedge_grid_watch_private.finish_alerts(uuid,uuid,text,jsonb,jsonb) to gvi_hedge_grid_watch_worker;
update gvi_hedge_grid_watch_private.settings set enabled=true where singleton;
commit;
