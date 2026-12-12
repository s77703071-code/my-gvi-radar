begin;
update gvi_competition_private.settings set short_journal_enabled=true where singleton;
commit;
