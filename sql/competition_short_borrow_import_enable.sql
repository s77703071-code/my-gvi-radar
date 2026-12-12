begin;
grant usage on schema gvi_competition_private to authenticated;
grant execute on function gvi_competition_private.open_short_borrow_imports(),
    gvi_competition_private.save_short_borrow_import(uuid,uuid,text,jsonb,boolean),
    public.gvi_open_short_borrow_imports(),public.gvi_save_short_borrow_import(uuid,uuid,text,jsonb,boolean)
to authenticated;
commit;
