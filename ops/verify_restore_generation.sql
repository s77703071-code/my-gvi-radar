\set ON_ERROR_STOP on
begin read only;
select gvi_account_private.restore_generation_matches(:'expected_generation'::uuid) as verified \gset
\if :verified
\echo Restore generation confirmed.
\else
do $$ begin raise exception 'Restored database is held for offline review'; end $$;
\endif
rollback;
