begin;
grant usage on schema gvi_member_private to authenticated;
grant execute on function gvi_member_private.publish_program(uuid,jsonb),
    gvi_member_private.change_program_state(uuid,text),gvi_member_private.redeem_program(uuid,text,uuid),
    gvi_member_private.read_store(),gvi_member_private.read_store_admin(),public.gvi_member_store(),
    public.gvi_member_store_admin(),public.gvi_publish_member_store_item(uuid,jsonb),public.gvi_set_member_store_state(uuid,text),
    public.gvi_redeem_member_store(uuid,text,uuid) to authenticated;
commit;
