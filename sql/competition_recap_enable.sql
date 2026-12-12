begin;
grant usage on schema gvi_competition_private to authenticated;
grant execute on function gvi_competition_private.recap_evidence(uuid),public.gvi_competition_recap_evidence(uuid)
    to authenticated;
commit;
