begin;
do $$
begin
    if to_regclass('gvi_financial_private.settings') is not null then
        update gvi_financial_private.settings set enabled=false where singleton;
        update gvi_financial_private.issuers set lease=null,lease_until=null where lease is not null;
        if to_regrole('gvi_financial_worker') is not null then
            revoke all on function gvi_financial_private.claim_issuer(),
                gvi_financial_private.finish_issuer(text,uuid,timestamptz,jsonb) from gvi_financial_worker;
            revoke usage on schema gvi_financial_private from gvi_financial_worker;
        end if;
        revoke all on function gvi_financial_private.read_edgar_facts(text,timestamptz,boolean),
            public.gvi_edgar_facts(text,timestamptz),public.gvi_edgar_observed_facts(text,timestamptz)
            from public,anon,authenticated,service_role;
    end if;
end;
$$;
notify pgrst, 'reload schema';
commit;
