begin;
update gvi_competition_private.settings set rewards_background_enabled=true where singleton;
commit;
