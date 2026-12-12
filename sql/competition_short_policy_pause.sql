begin;
do $$
begin
    if to_regprocedure('public.gvi_publish_competition_with_short_policy(uuid,jsonb,jsonb)') is not null then
        revoke all on function gvi_competition_private.publish_with_short_policy(uuid,jsonb,jsonb),
            public.gvi_publish_competition_with_short_policy(uuid,jsonb,jsonb)
        from public,anon,authenticated,service_role;
    end if;
end;
$$;
commit;
