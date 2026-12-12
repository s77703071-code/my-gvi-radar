begin;
revoke execute on function gvi_trade_journal_private.list_trades(text),gvi_trade_journal_private.trade_notes(text,uuid,uuid),
    gvi_trade_journal_private.save_note(text,uuid,uuid,uuid,text,text,text,text,text,uuid),
    public.gvi_trade_journal_list(text),public.gvi_trade_journal_notes(text,uuid,uuid),
    public.gvi_trade_journal_add_note(text,uuid,uuid,uuid,text,text,text,text,text,uuid) from authenticated;
revoke usage on schema gvi_trade_journal_private from authenticated;
commit;
