begin;
do $$
begin
    if to_regrole('gvi_portfolio_risk_worker') is null then
        create role gvi_portfolio_risk_worker nologin noinherit;
    end if;
    if exists(select 1 from pg_roles where rolname='gvi_portfolio_risk_worker'
              and (rolcanlogin or rolsuper or rolbypassrls or rolcreaterole or rolcreatedb or rolreplication)) then
        raise insufficient_privilege;
    end if;
end;
$$;
grant usage on schema gvi_portfolio_risk_private to gvi_portfolio_risk_worker;
grant execute on function gvi_portfolio_risk_private.evaluate_batch(integer) to gvi_portfolio_risk_worker;
grant usage on schema gvi_portfolio_risk_private to authenticated;
grant execute on function gvi_portfolio_risk_private.watch_status(),
    gvi_portfolio_risk_private.set_watch(boolean),public.gvi_portfolio_risk_watch(),
    public.gvi_set_portfolio_risk_watch(boolean) to authenticated;
update gvi_portfolio_risk_private.settings set enabled=true where singleton;
notify pgrst, 'reload schema';
commit;
