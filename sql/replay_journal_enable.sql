begin;
grant usage on schema gvi_replay_private to authenticated;
grant execute on function gvi_replay_private.save_journal(jsonb),gvi_replay_private.list_journals(integer),
    gvi_replay_private.read_journal(uuid),public.gvi_replay_save_journal(jsonb),
    public.gvi_replay_list_journals(integer),public.gvi_replay_read_journal(uuid) to authenticated;
commit;
