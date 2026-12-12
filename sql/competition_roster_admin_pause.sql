begin;
revoke execute on function gvi_competition_private.bot_admin_roster(),
    gvi_competition_private.manage_bot(uuid,uuid,text,uuid,text,uuid,text),
    public.gvi_competition_bot_roster(),public.gvi_manage_competition_bot(uuid,uuid,text,uuid,text,uuid,text)
    from authenticated;
commit;
