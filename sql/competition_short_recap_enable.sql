begin;
grant usage on schema gvi_competition_private to authenticated;
grant execute on function gvi_competition_private.recap_evidence_with_short(uuid),
    public.gvi_competition_short_recap_evidence(uuid) to authenticated;
commit;
