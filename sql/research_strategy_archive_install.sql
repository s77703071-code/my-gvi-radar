begin;

create schema gvi_research_archive_private;
revoke all on schema gvi_research_archive_private from public,anon,authenticated,service_role;
create table gvi_research_archive_private.evidence (
    user_id uuid not null,
    run_id uuid not null,
    sealed_at timestamptz not null default clock_timestamp(),
    record jsonb not null,
    primary key (user_id,run_id),
    foreign key (user_id,run_id) references public.gvi_research_journal(user_id,run_id) on delete cascade,
    check (jsonb_typeof(record)='object' and octet_length(record::text)<=330000)
);
alter table gvi_research_archive_private.evidence enable row level security;
revoke all on gvi_research_archive_private.evidence from public,anon,authenticated,service_role;

create function gvi_research_archive_private.save_study(p_run uuid,p_snapshot jsonb,p_evidence jsonb)
returns uuid language plpgsql security definer set search_path=''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
declare previous_snapshot jsonb;
declare existing jsonb;
begin
    if p_run is null or jsonb_typeof(p_snapshot) is distinct from 'object'
      or jsonb_typeof(p_evidence) is distinct from 'object'
      or octet_length(p_snapshot::text)>24576 or octet_length(p_evidence::text)>330000
      or p_evidence->>'schema' is distinct from '1'
      or coalesce(p_evidence->>'input_digest','') !~ '^[0-9a-f]{64}$'
      or p_snapshot->>'strategy_archive' is distinct from p_evidence->>'input_digest'
      or coalesce(p_snapshot->>'symbol','')=''
      or p_snapshot->>'symbol' is distinct from p_evidence#>>'{input,symbol}'
      or p_snapshot->>'strategy_market' is distinct from p_evidence#>>'{input,market}'
      or jsonb_typeof(p_evidence#>'{input,bars}') is distinct from 'array'
      or jsonb_typeof(p_evidence->'result') is distinct from 'object' then
        raise invalid_parameter_value;
    end if;
    if jsonb_array_length(p_evidence#>'{input,bars}') not between 504 and 2000 then
        raise invalid_parameter_value;
    end if;

    insert into public.gvi_research_journal(user_id,run_id,snapshot) values(owner_id,p_run,p_snapshot)
        on conflict (user_id,run_id) do nothing;
    select j.snapshot into strict previous_snapshot from public.gvi_research_journal j
        where j.user_id=owner_id and j.run_id=p_run;
    if previous_snapshot is distinct from p_snapshot then raise invalid_parameter_value; end if;
    insert into gvi_research_archive_private.evidence(user_id,run_id,record) values(owner_id,p_run,p_evidence)
        on conflict (user_id,run_id) do nothing;
    select e.record into strict existing from gvi_research_archive_private.evidence e
        where e.user_id=owner_id and e.run_id=p_run;
    if existing is distinct from p_evidence then raise invalid_parameter_value; end if;
    return p_run;
end;
$$;

create function gvi_research_archive_private.read_study(p_run uuid)
returns jsonb language plpgsql stable security definer set search_path=''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
begin
    return (select jsonb_build_object('run_id',run_id,'record',record,'sealed_at',sealed_at)
        from gvi_research_archive_private.evidence where user_id=owner_id and run_id=p_run);
end;
$$;

create function public.gvi_research_save_strategy_archive(p_run uuid,p_snapshot jsonb,p_evidence jsonb)
returns uuid language sql security invoker set search_path=''
as $$ select gvi_research_archive_private.save_study(p_run,p_snapshot,p_evidence); $$;

create function public.gvi_research_read_strategy_archive(p_run uuid)
returns jsonb language sql stable security invoker set search_path=''
as $$ select gvi_research_archive_private.read_study(p_run); $$;

revoke all on all functions in schema gvi_research_archive_private from public,anon,authenticated,service_role;
revoke all on function public.gvi_research_save_strategy_archive(uuid,jsonb,jsonb),
    public.gvi_research_read_strategy_archive(uuid) from public,anon,authenticated,service_role;
commit;
