begin;
revoke execute on function gvi_competition_private.recap_evidence(uuid),public.gvi_competition_recap_evidence(uuid)
    from authenticated;
commit;
