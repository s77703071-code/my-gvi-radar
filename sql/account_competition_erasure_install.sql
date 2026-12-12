begin;

alter table gvi_competition_private.reward_batches alter column issued_by drop not null;

create function gvi_account_private.erase_owned_competition_history(p_owner uuid, p_request uuid)
returns jsonb language plpgsql security invoker set search_path = ''
as $$
declare
    contest_ledgers uuid[];
    target regclass;
    affected record;
    removed bigint;
    receipt jsonb := '{}'::jsonb;
begin
    perform gvi_account_private.lock_verified_erasure(p_owner,p_request);
    lock table gvi_competition_private.entrants, gvi_competition_private.teams,
        gvi_competition_private.roster_events, gvi_competition_private.notifications,
        gvi_competition_private.settlements, gvi_competition_private.settlement_attempts,
        gvi_competition_private.ai_jobs, gvi_competition_private.pick_ai_jobs,
        gvi_competition_private.pick_entries, gvi_competition_private.reward_batches,
        gvi_simulation_private.accounts, gvi_simulation_private.fills, gvi_simulation_private.positions,
        gvi_simulation_private.credits, gvi_trade_journal_private.notes
        in share row exclusive mode nowait;
    -- Recheck the final audit after obtaining locks on remaining writes.
    perform gvi_account_private.lock_verified_erasure(p_owner,p_request);

    select coalesce(array_agg(id),array[]::uuid[]) into contest_ledgers
    from gvi_simulation_private.accounts where user_id=p_owner and venue='competition';
    if exists (
        select 1 from gvi_trade_journal_private.notes n
        where n.ledger_id=any(contest_ledgers) and n.user_id <> p_owner
    ) then
        raise exception using errcode='23514', message='An unrelated note refers to a competition ledger being removed';
    end if;

    for affected in
        with owned as (
            select e.event_id,e.id,e.team_id from gvi_competition_private.entrants e where e.user_id=p_owner
            union
            select e.event_id,e.entrant_id,e.team_id from gvi_competition_private.roster_events e where e.user_id=p_owner
        )
        select event_id,array_agg(distinct id) as entrant_ids,array_agg(distinct team_id) as team_ids
        from owned group by event_id order by event_id
    loop
        update gvi_competition_private.settlements s
        set entrant_evidence = (
            select coalesce(jsonb_agg(item order by seq),'[]'::jsonb)
            from jsonb_array_elements(s.entrant_evidence) with ordinality e(item,seq)
            where not coalesce((item->>'entrant_id')::uuid=any(affected.entrant_ids),false)
        ), ranks = (
            select coalesce(jsonb_agg(
                case when (item->>'team_id')::uuid=any(affected.team_ids)
                    then jsonb_build_object('team_id',item->'team_id','rank',item->'rank',
                                            'team','已去識別隊伍','score',null)
                    else item end order by seq
            ),'[]'::jsonb)
            from jsonb_array_elements(s.ranks) with ordinality rank(item,seq)
            where not coalesce((item->>'team_id')::uuid=any(affected.team_ids),false)
               or exists (select 1 from gvi_competition_private.entrants e
                          where e.event_id=s.event_id and e.team_id=(item->>'team_id')::uuid
                            and e.user_id is distinct from p_owner)
        )
        where s.event_id=affected.event_id;

        update gvi_competition_private.settlement_attempts a
        set detail = (
            select coalesce(jsonb_agg(item order by seq),'[]'::jsonb)
            from jsonb_array_elements(a.detail) with ordinality e(item,seq)
            where not coalesce((item->>'entrant_id')::uuid=any(affected.entrant_ids),false)
        )
        where a.event_id=affected.event_id;
        update gvi_competition_private.teams set name='已去識別隊伍'
        where event_id=affected.event_id and id=any(affected.team_ids);
    end loop;

    foreach target in array array[
        'gvi_competition_private.ai_jobs'::regclass,
        'gvi_competition_private.pick_ai_jobs'::regclass,
        'gvi_competition_private.pick_entries'::regclass
    ] loop
        execute format('DELETE FROM %s j USING gvi_competition_private.entrants e
            WHERE j.event_id=e.event_id AND j.entrant_id=e.id AND e.user_id=$1',target) using p_owner;
        get diagnostics removed = row_count;
        receipt := receipt || jsonb_build_object(target::text,removed);
    end loop;
    delete from gvi_competition_private.entrants where user_id=p_owner;
    get diagnostics removed = row_count;
    receipt := receipt || jsonb_build_object('entrants',removed);
    delete from gvi_competition_private.roster_events where user_id=p_owner;
    delete from gvi_competition_private.notifications where user_id=p_owner;
    update gvi_competition_private.reward_batches set issued_by=null where issued_by=p_owner;
    delete from gvi_trade_journal_private.notes where ledger_id=any(contest_ledgers) and user_id=p_owner;

    foreach target in array array[
        'gvi_simulation_private.fills'::regclass,
        'gvi_simulation_private.positions'::regclass,
        'gvi_simulation_private.credits'::regclass
    ] loop
        execute format('DELETE FROM %s WHERE account_id=ANY($1)',target) using contest_ledgers;
        get diagnostics removed = row_count;
        receipt := receipt || jsonb_build_object(target::text,removed);
    end loop;
    delete from gvi_simulation_private.accounts
    where id=any(contest_ledgers) and user_id=p_owner and venue='competition';
    get diagnostics removed = row_count;
    return receipt || jsonb_build_object('competition_accounts',removed);
end;
$$;

revoke all on function gvi_account_private.erase_owned_competition_history(uuid,uuid)
from public, anon, authenticated, service_role;

commit;
