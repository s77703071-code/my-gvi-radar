begin;
do $$
begin
    if exists (select 1 from pg_attribute where attrelid=to_regclass('gvi_competition_private.settings')
               and attname='short_live_expense_worker_enabled' and not attisdropped) then
        update gvi_competition_private.settings set short_live_expense_worker_enabled=false where singleton;
    end if;
    if exists(select 1 from pg_roles where rolname='gvi_competition_live_expense_worker') then
        if to_regprocedure('gvi_competition_private.claim_short_live_expenses(integer)') is not null then
            revoke all on function gvi_competition_private.claim_short_live_expenses(integer)
                from gvi_competition_live_expense_worker;
        end if;
        if to_regprocedure('gvi_competition_private.run_short_live_expense_page(uuid,uuid,jsonb,integer,uuid)') is not null then
            revoke all on function gvi_competition_private.run_short_live_expense_page(uuid,uuid,jsonb,integer,uuid)
                from gvi_competition_live_expense_worker;
        end if;
    end if;
end;
$$;
commit;
