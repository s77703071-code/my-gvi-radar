begin;
update gvi_competition_private.settings set settlement_scheduler_enabled=false where singleton;
commit;
