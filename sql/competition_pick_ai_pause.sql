begin;
update gvi_competition_private.settings set pick_ai_enabled=false where singleton;
revoke execute on function gvi_competition_private.my_pick_ai(uuid),
    gvi_competition_private.review_pick_ai(uuid,uuid,boolean),public.gvi_my_competition_pick_ai(uuid),
    public.gvi_review_competition_pick_ai(uuid,uuid,boolean) from authenticated;
do $$
begin
    if exists(select 1 from pg_roles where rolname='gvi_competition_ai_worker') then
        revoke execute on function gvi_competition_private.claim_pick_ai(),
            gvi_competition_private.finish_pick_ai(uuid,uuid,text,text[],boolean) from gvi_competition_ai_worker;
    end if;
end;
$$;
commit;
