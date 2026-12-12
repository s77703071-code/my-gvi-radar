begin;
grant usage on schema gvi_community_private to authenticated;
grant execute on function gvi_community_private.read_board(uuid,uuid),
    gvi_community_private.write_post(uuid,uuid,uuid,text,text),gvi_community_private.change_post(uuid,uuid,text,text),
    gvi_community_private.publish_announcement(uuid,uuid,text,text,text,timestamptz,text,timestamptz),
    gvi_community_private.read_announcements(),gvi_community_private.mark_read(uuid),
    public.gvi_community_board(uuid,uuid),public.gvi_community_post(uuid,uuid,uuid,text,text),
    public.gvi_community_change_post(uuid,uuid,text,text),public.gvi_community_publish_notice(uuid,uuid,text,text,text,timestamptz,text,timestamptz),
    public.gvi_community_announcements(),public.gvi_community_mark_read(uuid) to authenticated;
commit;
