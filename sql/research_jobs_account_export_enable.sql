begin;
grant usage on schema gvi_research_export_private to authenticated;
grant execute on function gvi_research_export_private.export_own_jobs(text,timestamptz,timestamptz,integer),
    public.gvi_export_own_research_jobs(text,timestamptz,timestamptz,integer) to authenticated;
notify pgrst, 'reload schema';
commit;
