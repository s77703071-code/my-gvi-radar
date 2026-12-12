begin;
do $$
begin
    if to_regclass('gvi_radar_watch_private.settings') is not null then
        update gvi_radar_watch_private.settings set enabled=false where singleton;
        update gvi_radar_watch_private.symbols set lease=null,lease_until=null where lease is not null;
        if to_regrole('gvi_radar_watch_worker') is not null then
            revoke all on function gvi_radar_watch_private.claim_symbol(),
                gvi_radar_watch_private.finish_symbol(text,uuid,date,timestamptz,timestamptz,jsonb,jsonb)
            from gvi_radar_watch_worker;
            revoke usage on schema gvi_radar_watch_private from gvi_radar_watch_worker;
        end if;
        revoke all on function gvi_radar_watch_private.member_watches(),gvi_radar_watch_private.set_watch(text,text[]),
            gvi_radar_watch_private.member_alert(uuid),public.gvi_radar_watches(),public.gvi_set_radar_watch(text,text[]),
            public.gvi_radar_watch_alert(uuid),gvi_radar_watch_private.member_strategy_watches(),
            gvi_radar_watch_private.set_strategy_watch(text,integer,integer,text,boolean),
            gvi_radar_watch_private.member_strategy_alert(uuid),public.gvi_strategy_watches(),
            public.gvi_set_strategy_watch(text,integer,integer,text,boolean),public.gvi_strategy_watch_alert(uuid)
        from public,anon,authenticated,service_role;
    end if;
end;
$$;
notify pgrst, 'reload schema';
commit;
