begin;
update gvi_background_private.settings set quote_jobs_enabled=false where singleton;
create or replace function gvi_background_private.claim_quote_job()
returns jsonb language sql security definer set search_path=''
as $$ select gvi_background_private.claim_lane(true); $$;
commit;
