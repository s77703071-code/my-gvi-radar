begin;
do $$
begin
    if to_regrole('gvi_financial_worker') is null then
        create role gvi_financial_worker nologin noinherit;
    end if;
    if exists(select 1 from pg_roles where rolname='gvi_financial_worker'
              and (rolcanlogin or rolsuper or rolbypassrls or rolcreaterole or rolcreatedb or rolreplication)) then
        raise insufficient_privilege;
    end if;
end;
$$;
grant usage on schema gvi_financial_private to gvi_financial_worker,authenticated;
grant execute on function gvi_financial_private.claim_issuer(),
    gvi_financial_private.finish_issuer(text,uuid,timestamptz,jsonb) to gvi_financial_worker;
grant execute on function gvi_financial_private.read_edgar_facts(text,timestamptz,boolean),
    public.gvi_edgar_facts(text,timestamptz),public.gvi_edgar_observed_facts(text,timestamptz) to authenticated;
update gvi_financial_private.settings set enabled=true where singleton;
notify pgrst, 'reload schema';
commit;
