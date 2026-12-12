begin;
do $$
begin
    if to_regclass('gvi_portfolio_risk_private.settings') is not null then
        update gvi_portfolio_risk_private.settings set enabled=false where singleton;
        if to_regrole('gvi_portfolio_risk_worker') is not null then
            revoke all on function gvi_portfolio_risk_private.evaluate_batch(integer) from gvi_portfolio_risk_worker;
            revoke usage on schema gvi_portfolio_risk_private from gvi_portfolio_risk_worker;
        end if;
        revoke all on function gvi_portfolio_risk_private.watch_status(),
            gvi_portfolio_risk_private.set_watch(boolean),public.gvi_portfolio_risk_watch(),
            public.gvi_set_portfolio_risk_watch(boolean) from public,anon,authenticated,service_role;
    end if;
end;
$$;
notify pgrst, 'reload schema';
commit;
