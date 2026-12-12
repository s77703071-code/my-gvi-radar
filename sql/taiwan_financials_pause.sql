begin;
do $$
begin
    if to_regclass('gvi_financial_private.taiwan_settings') is not null then
        update gvi_financial_private.taiwan_settings set enabled=false where singleton;
        update gvi_financial_private.taiwan_issuers set lease=null,lease_until=null where lease is not null;
        if to_regrole('gvi_taiwan_financial_worker') is not null then
            revoke all on function gvi_financial_private.claim_taiwan_issuer(),
                gvi_financial_private.finish_taiwan_issuer(text,uuid,jsonb) from gvi_taiwan_financial_worker;
            revoke usage on schema gvi_financial_private from gvi_taiwan_financial_worker;
        end if;
        revoke all on function gvi_financial_private.read_taiwan_statements(text,timestamptz),
            public.gvi_taiwan_financial_statements(text,timestamptz) from public,anon,authenticated,service_role;
    end if;
end;
$$;
notify pgrst, 'reload schema';
commit;
