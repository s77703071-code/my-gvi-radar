begin;
do $$
begin
    if to_regprocedure('gvi_competition_private.post_live_short_compensation(integer,uuid)') is not null
      and exists (select 1 from pg_roles where rolname='gvi_competition_short_compensation_worker') then
        revoke all on function gvi_competition_private.post_live_short_compensation(integer,uuid)
            from gvi_competition_short_compensation_worker;
    end if;
end;
$$;
commit;
