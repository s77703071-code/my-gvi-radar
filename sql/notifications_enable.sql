begin;
grant usage on schema gvi_notification_private to authenticated;
grant execute on function gvi_notification_private.read_inbox(), gvi_notification_private.mark_event_read(text),
    public.gvi_notification_inbox(), public.gvi_notification_mark_read(text) to authenticated;
commit;
