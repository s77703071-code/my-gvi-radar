begin;
do $$
begin
    if to_regprocedure('public.gvi_competition_short_recap_evidence(uuid)') is not null then
        revoke all on function gvi_competition_private.recap_evidence_with_short(uuid),
            public.gvi_competition_short_recap_evidence(uuid) from public,anon,authenticated,service_role;
    end if;
end;
$$;
commit;
