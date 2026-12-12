begin;
do $$
begin
    if to_regrole('gvi_backtest_worker') is null then
        create role gvi_backtest_worker nologin noinherit;
    end if;
    if exists(select from pg_roles where rolname='gvi_backtest_worker'
              and (rolcanlogin or rolsuper or rolbypassrls or rolcreaterole or rolcreatedb or rolreplication)) then
        raise insufficient_privilege;
    end if;
end;
$$;
grant usage on schema gvi_backtest_private to authenticated,gvi_backtest_worker;
grant execute on function gvi_backtest_private.claim(),
    gvi_backtest_private.finish(uuid,uuid,text) to gvi_backtest_worker;
grant execute on function gvi_backtest_private.enqueue(uuid,smallint,boolean),
    gvi_backtest_private.read_job(uuid),gvi_backtest_private.cancel(uuid),
    public.gvi_enqueue_backtest_job(uuid,smallint,boolean),public.gvi_read_backtest_job(uuid),
    public.gvi_cancel_backtest_job(uuid) to authenticated;
update gvi_backtest_private.settings set enabled=true where singleton;
notify pgrst, 'reload schema';
commit;
