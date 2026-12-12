begin;
update gvi_background_private.settings set quote_jobs_enabled=false where singleton;
commit;
