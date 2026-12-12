begin;
do $$
begin
    if to_regrole('gvi_taiwan_financial_worker') is null then
        create role gvi_taiwan_financial_worker nologin noinherit;
    end if;
    if exists(select 1 from pg_roles where rolname='gvi_taiwan_financial_worker'
              and (rolcanlogin or rolsuper or rolbypassrls or rolcreaterole or rolcreatedb or rolreplication)) then
        raise insufficient_privilege;
    end if;
end;
$$;
grant usage on schema gvi_financial_private to gvi_taiwan_financial_worker,authenticated;
grant execute on function gvi_financial_private.claim_taiwan_issuer(),
    gvi_financial_private.finish_taiwan_issuer(text,uuid,jsonb) to gvi_taiwan_financial_worker;
grant execute on function gvi_financial_private.read_taiwan_statements(text,timestamptz),
    public.gvi_taiwan_financial_statements(text,timestamptz) to authenticated;
update gvi_financial_private.taiwan_settings set enabled=true where singleton;
notify pgrst, 'reload schema';
commit;
