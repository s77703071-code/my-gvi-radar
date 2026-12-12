begin;

create function gvi_research_archive_private.hedge_grid_archive_size_ok(p_archive jsonb)
returns boolean language plpgsql immutable set search_path=''
as $$
declare days integer;
declare histories jsonb;
declare packed_limit integer;
begin
    if jsonb_typeof(p_archive) is distinct from 'object' then return false; end if;
    if p_archive#>>'{input,versions,history_codec}' is distinct from 'binary64-deflate-1' then
        return octet_length(p_archive::text)<=330000;
    end if;
    histories := p_archive#>'{input,histories}';
    if octet_length(p_archive::text)>1350000
      or jsonb_typeof(p_archive#>'{input,dates}') is distinct from 'array'
      or jsonb_typeof(p_archive#>'{input,market_close}') is distinct from 'array'
      or jsonb_typeof(histories) is distinct from 'object' then return false; end if;
    days := jsonb_array_length(p_archive#>'{input,dates}');
    if days not between 81 and 1350
      or days<>jsonb_array_length(p_archive#>'{input,market_close}')
      or (select count(*) from jsonb_object_keys(histories)) not between 2 and 10 then return false; end if;
    packed_limit := 4 * ((64 * days + 130) / 3);
    return not exists(select 1 from jsonb_each(histories) entry
        where jsonb_typeof(entry.value) is distinct from 'string'
           or length(entry.value #>> '{}') not between 4 and packed_limit);
end;
$$;

alter table gvi_research_archive_private.evidence
    drop constraint evidence_record_check,
    add constraint evidence_record_check check(jsonb_typeof(record)='object' and (
        octet_length(record::text)<=330000 or (record->>'kind' is not distinct from 'hedge_grid'
          and gvi_research_archive_private.hedge_grid_archive_size_ok(record))
    ));

create function gvi_research_archive_private.save_hedge_grid(p_run uuid,p_snapshot jsonb,p_evidence jsonb)
returns uuid language plpgsql security definer set search_path=''
as $$
declare
    owner_id uuid := gvi_simulation_private.verified_owner();
    previous_snapshot jsonb;
    existing jsonb;
begin
    if to_regprocedure('gvi_access_private.read_access()') is null then
        raise insufficient_privilege;
    end if;
    if (gvi_access_private.read_access()->'allowed') is distinct from 'true'::jsonb then
        raise insufficient_privilege;
    end if;

    if p_run is null or jsonb_typeof(p_snapshot) is distinct from 'object'
      or not gvi_research_archive_private.hedge_grid_archive_size_ok(p_evidence)
      or octet_length(p_snapshot::text)>24576
      or p_evidence->>'schema' is distinct from '1' or p_evidence->>'kind' is distinct from 'hedge_grid'
      or coalesce(p_evidence->>'input_digest','') !~ '^[0-9a-f]{64}$'
      or p_snapshot->>'strategy_archive' is distinct from p_evidence->>'input_digest'
      or coalesce(p_snapshot->>'symbol','')=''
      or p_snapshot->>'symbol' is distinct from p_evidence#>>'{input,primary}'
      or jsonb_typeof(p_evidence#>'{input,dates}') is distinct from 'array'
      or jsonb_typeof(p_evidence#>'{input,histories}') is distinct from 'object'
      or jsonb_typeof(p_evidence#>'{input,market_close}') is distinct from 'array'
      or jsonb_typeof(p_evidence->'result') is distinct from 'object' then
        raise invalid_parameter_value;
    end if;
    if jsonb_array_length(p_evidence#>'{input,dates}') not between 81 and 1350
       or jsonb_array_length(p_evidence#>'{input,dates}') <> jsonb_array_length(p_evidence#>'{input,market_close}') then
        raise invalid_parameter_value;
    end if;

    insert into public.gvi_research_journal(user_id,run_id,snapshot) values(owner_id,p_run,p_snapshot)
        on conflict (user_id,run_id) do nothing;
    select snapshot into strict previous_snapshot from public.gvi_research_journal
        where user_id=owner_id and run_id=p_run;
    if previous_snapshot is distinct from p_snapshot then raise invalid_parameter_value; end if;

    insert into gvi_research_archive_private.evidence(user_id,run_id,record) values(owner_id,p_run,p_evidence)
        on conflict (user_id,run_id) do nothing;
    select record into strict existing from gvi_research_archive_private.evidence
        where user_id=owner_id and run_id=p_run;
    if existing is distinct from p_evidence then raise invalid_parameter_value; end if;
    return p_run;
end;
$$;

create function public.gvi_research_save_hedge_grid(p_run uuid,p_snapshot jsonb,p_evidence jsonb)
returns uuid language sql security invoker set search_path=''
as $$ select gvi_research_archive_private.save_hedge_grid(p_run,p_snapshot,p_evidence); $$;

revoke all on function public.gvi_research_save_hedge_grid(uuid,jsonb,jsonb),
    gvi_research_archive_private.save_hedge_grid(uuid,jsonb,jsonb),
    gvi_research_archive_private.hedge_grid_archive_size_ok(jsonb) from public,anon,authenticated,service_role;
commit;
