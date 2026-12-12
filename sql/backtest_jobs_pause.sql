begin;
do $$
begin
    if to_regclass('gvi_backtest_private.settings') is not null then
        update gvi_backtest_private.settings set enabled=false where singleton;
        update gvi_backtest_private.jobs set status='queued',attempts=attempts-1,lease=null,expires_at=null
            where status='running';
        if to_regrole('gvi_backtest_worker') is not null then
            revoke all on all functions in schema gvi_backtest_private from gvi_backtest_worker;
            revoke usage on schema gvi_backtest_private from gvi_backtest_worker;
        end if;
        revoke all on all functions in schema gvi_backtest_private from authenticated;
        revoke usage on schema gvi_backtest_private from authenticated;
        revoke all on function public.gvi_enqueue_backtest_job(uuid,smallint,boolean),
            public.gvi_read_backtest_job(uuid),public.gvi_cancel_backtest_job(uuid) from authenticated;
    end if;
end;
$$;
notify pgrst, 'reload schema';
commit;
