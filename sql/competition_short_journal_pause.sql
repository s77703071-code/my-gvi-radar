begin;
do $$
begin
    if exists (select 1 from pg_attribute
        where attrelid='gvi_competition_private.settings'::regclass
          and attname='short_journal_enabled' and not attisdropped) then
        update gvi_competition_private.settings set short_journal_enabled=false where singleton;
    end if;
end;
$$;
commit;
