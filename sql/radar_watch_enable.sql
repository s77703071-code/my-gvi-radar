begin;
do $$
begin
    if to_regrole('gvi_radar_watch_worker') is null then
        create role gvi_radar_watch_worker nologin noinherit;
    end if;
    if exists(select 1 from pg_roles where rolname='gvi_radar_watch_worker'
              and (rolcanlogin or rolsuper or rolbypassrls or rolcreaterole or rolcreatedb or rolreplication)) then
        raise insufficient_privilege;
    end if;
end;
$$;
grant usage on schema gvi_radar_watch_private to gvi_radar_watch_worker,authenticated;
grant execute on function gvi_radar_watch_private.claim_symbol(),
    gvi_radar_watch_private.finish_symbol(text,uuid,date,timestamptz,timestamptz,jsonb,jsonb)
to gvi_radar_watch_worker;
grant execute on function gvi_radar_watch_private.member_watches(),gvi_radar_watch_private.set_watch(text,text[]),
    gvi_radar_watch_private.member_alert(uuid),public.gvi_radar_watches(),public.gvi_set_radar_watch(text,text[]),
    public.gvi_radar_watch_alert(uuid),gvi_radar_watch_private.member_strategy_watches(),
    gvi_radar_watch_private.set_strategy_watch(text,integer,integer,text,boolean),
    gvi_radar_watch_private.member_strategy_alert(uuid),public.gvi_strategy_watches(),
    public.gvi_set_strategy_watch(text,integer,integer,text,boolean),public.gvi_strategy_watch_alert(uuid)
to authenticated;
update gvi_radar_watch_private.settings set enabled=true where singleton;
notify pgrst, 'reload schema';
commit;
