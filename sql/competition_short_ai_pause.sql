begin;
do $$
begin
    if to_regprocedure('public.gvi_publish_competition_with_short_ai(uuid,jsonb,jsonb)') is not null then
        update gvi_competition_private.settings set short_ai_enabled=false where singleton;
        revoke all on function gvi_competition_private.publish_with_short_ai(uuid,jsonb,jsonb),
            public.gvi_publish_competition_with_short_ai(uuid,jsonb,jsonb) from public,anon,authenticated,service_role;
    end if;
    if to_regprocedure('gvi_competition_private.claim_ai_with_short(integer)') is not null
        and exists(select 1 from pg_roles where rolname='gvi_competition_ai_worker') then
        revoke all on function gvi_competition_private.claim_ai_with_short(integer),
            gvi_competition_private.finish_ai_with_short(uuid,uuid,text,text,integer,boolean) from gvi_competition_ai_worker;
    end if;
end;
$$;
commit;
