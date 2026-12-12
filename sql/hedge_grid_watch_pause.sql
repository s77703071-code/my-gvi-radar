begin;
do $$
begin
    if to_regclass('gvi_hedge_grid_watch_private.settings') is not null then
        update gvi_hedge_grid_watch_private.settings set enabled=false where singleton;
        update gvi_hedge_grid_watch_private.watches set lease=null,expires_at=null where lease is not null;
    end if;
    if to_regprocedure('public.gvi_hedge_grid_watch_alert_evidence(uuid)') is not null then
        revoke all on function gvi_hedge_grid_watch_private.alert_evidence(uuid),
            public.gvi_hedge_grid_watch_alert_evidence(uuid) from public,anon,authenticated,service_role;
    end if;
    if to_regprocedure('public.gvi_set_hedge_grid_watch(uuid,boolean)') is not null then
        revoke all on function gvi_hedge_grid_watch_private.set_watch(uuid,boolean),
            gvi_hedge_grid_watch_private.read_watch(uuid),gvi_hedge_grid_watch_private.read_alert(uuid),
            public.gvi_set_hedge_grid_watch(uuid,boolean),public.gvi_read_hedge_grid_watch(uuid),
            public.gvi_hedge_grid_watch_alert(uuid) from public,anon,authenticated,service_role;
    end if;
    if to_regprocedure('gvi_hedge_grid_watch_private.finish_alerts(uuid,uuid,text,jsonb,jsonb)') is not null
        and exists(select 1 from pg_roles where rolname='gvi_hedge_grid_watch_worker') then
        revoke all on function gvi_hedge_grid_watch_private.finish_alerts(uuid,uuid,text,jsonb,jsonb)
            from gvi_hedge_grid_watch_worker;
    end if;
    if to_regprocedure('gvi_hedge_grid_watch_private.claim()') is not null
        and exists(select 1 from pg_roles where rolname='gvi_hedge_grid_watch_worker') then
        revoke all on function gvi_hedge_grid_watch_private.claim(),
            gvi_hedge_grid_watch_private.finish(uuid,uuid,text,jsonb,date) from gvi_hedge_grid_watch_worker;
    end if;
    if to_regnamespace('gvi_hedge_grid_watch_private') is not null then
        revoke all on schema gvi_hedge_grid_watch_private from public,anon,authenticated,service_role;
        if exists(select 1 from pg_roles where rolname='gvi_hedge_grid_watch_worker') then
            revoke all on schema gvi_hedge_grid_watch_private from gvi_hedge_grid_watch_worker;
        end if;
    end if;
end;
$$;
commit;
