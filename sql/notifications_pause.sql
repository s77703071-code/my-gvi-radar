begin;
revoke execute on function gvi_notification_private.read_inbox(), gvi_notification_private.mark_event_read(text),
    public.gvi_notification_inbox(), public.gvi_notification_mark_read(text) from authenticated;
revoke usage on schema gvi_notification_private from authenticated;
commit;
