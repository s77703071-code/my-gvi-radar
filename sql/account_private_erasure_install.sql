begin;

create function gvi_account_private.erase_owned_private_history(p_owner uuid, p_request uuid)
returns jsonb language plpgsql security invoker set search_path = ''
as $$
declare
    target regclass;
    paper_accounts uuid[];
    removed bigint;
    receipt jsonb := '{}'::jsonb;
begin
    perform gvi_account_private.lock_verified_erasure(p_owner,p_request);
    lock table
        public.gvi_research_journal, gvi_research_archive_private.evidence,
        gvi_replay_private.journals, gvi_trade_journal_private.notes, gvi_notification_private.receipts,
        gvi_member_private.education_attempts, gvi_member_private.education_progress,
        gvi_member_private.education_reward_claims, gvi_member_private.point_allocations,
        gvi_member_private.credit_ledger, gvi_member_private.points_ledger,
        gvi_member_private.benefit_grants, gvi_member_private.member_accounts,
        gvi_simulation_private.fills, gvi_simulation_private.positions, gvi_simulation_private.credits,
        gvi_simulation_private.accounts, gvi_simulation_private.pilot_users
        in share row exclusive mode nowait;

    if exists (
        select 1 from gvi_member_private.point_allocations a
        join gvi_member_private.points_ledger spend on spend.id=a.spend_id
        join gvi_member_private.points_ledger lot on lot.id=a.lot_id
        where spend.user_id <> lot.user_id and p_owner in (spend.user_id,lot.user_id)
    ) or exists (
        select 1 from gvi_member_private.points_ledger p
        join gvi_member_private.benefit_grants g on g.id=p.grant_id
        where p.user_id <> g.user_id and p_owner in (p.user_id,g.user_id)
    ) or exists (
        select 1 from gvi_member_private.credit_ledger c
        join gvi_member_private.benefit_grants g on g.id=c.grant_id
        where c.user_id <> g.user_id and p_owner in (c.user_id,g.user_id)
    ) or exists (
        select 1 from gvi_member_private.education_reward_claims c
        join gvi_member_private.benefit_grants g on g.id=c.grant_id
        where c.user_id <> g.user_id and p_owner in (c.user_id,g.user_id)
    ) or exists (
        select 1 from gvi_simulation_private.credits c
        join gvi_simulation_private.accounts a on a.id=c.account_id
        join gvi_member_private.benefit_grants g on g.id=c.reward_id
        where a.user_id <> g.user_id and p_owner in (a.user_id,g.user_id)
    ) then
        raise exception using errcode='23514', message='An existing cross-account ledger reference requires review';
    end if;

    select coalesce(array_agg(id),array[]::uuid[]) into paper_accounts
    from gvi_simulation_private.accounts where user_id=p_owner and venue='paper';
    foreach target in array array[
        'gvi_simulation_private.fills'::regclass, 'gvi_simulation_private.positions'::regclass,
        'gvi_simulation_private.credits'::regclass
    ] loop
        execute format('DELETE FROM %s WHERE account_id=ANY($1)',target) using paper_accounts;
        get diagnostics removed = row_count;
        receipt := receipt || jsonb_build_object(target::text,removed);
    end loop;
    delete from gvi_simulation_private.accounts where id=any(paper_accounts) and user_id=p_owner and venue='paper';
    get diagnostics removed = row_count;
    receipt := receipt || jsonb_build_object('paper_accounts',removed);

    delete from gvi_member_private.point_allocations a
    using gvi_member_private.points_ledger p
    where p.user_id=p_owner and (a.spend_id=p.id or a.lot_id=p.id);
    get diagnostics removed = row_count;
    receipt := receipt || jsonb_build_object('gvi_member_private.point_allocations',removed);

    foreach target in array array[
        'gvi_research_archive_private.evidence'::regclass, 'public.gvi_research_journal'::regclass,
        'gvi_replay_private.journals'::regclass, 'gvi_trade_journal_private.notes'::regclass,
        'gvi_notification_private.receipts'::regclass,
        'gvi_member_private.education_attempts'::regclass, 'gvi_member_private.education_progress'::regclass,
        'gvi_member_private.education_reward_claims'::regclass, 'gvi_member_private.credit_ledger'::regclass,
        'gvi_member_private.points_ledger'::regclass, 'gvi_member_private.benefit_grants'::regclass,
        'gvi_member_private.member_accounts'::regclass, 'gvi_simulation_private.pilot_users'::regclass
    ] loop
        execute format('DELETE FROM %s WHERE user_id=$1',target) using p_owner;
        get diagnostics removed = row_count;
        receipt := receipt || jsonb_build_object(target::text,removed);
    end loop;
    return receipt;
end;
$$;

revoke all on function gvi_account_private.erase_owned_private_history(uuid,uuid)
from public, anon, authenticated, service_role;

commit;
