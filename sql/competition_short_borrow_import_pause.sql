begin;
do $$
begin
    if to_regprocedure('public.gvi_open_short_borrow_imports()') is not null then
        revoke all on function gvi_competition_private.open_short_borrow_imports(),
            gvi_competition_private.save_short_borrow_import(uuid,uuid,text,jsonb,boolean),
            public.gvi_open_short_borrow_imports(),public.gvi_save_short_borrow_import(uuid,uuid,text,jsonb,boolean)
        from public,anon,authenticated,service_role;
    end if;
end;
$$;
commit;
