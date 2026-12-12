begin;
grant usage on schema gvi_competition_private to authenticated,gvi_competition_ai_worker;
grant execute on function gvi_competition_private.publish_with_short_ai(uuid,jsonb,jsonb),
    public.gvi_publish_competition_with_short_ai(uuid,jsonb,jsonb) to authenticated;
grant execute on function gvi_competition_private.claim_ai_with_short(integer),
    gvi_competition_private.finish_ai_with_short(uuid,uuid,text,text,integer,boolean) to gvi_competition_ai_worker;
update gvi_competition_private.settings set short_ai_enabled=true where singleton;
commit;
