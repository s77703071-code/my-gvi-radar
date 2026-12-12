begin;

alter function gvi_account_private.erase_owned_competition_history(uuid,uuid)
    rename to erase_owned_competition_history_without_short;

create function gvi_account_private.erase_owned_competition_history(p_owner uuid, p_request uuid)
returns jsonb language plpgsql security invoker set search_path = ''
as $$
declare
    ledgers uuid[];
    target regclass;
    removed bigint;
    short_receipt jsonb := '{}';
    receipt jsonb;
begin
    perform gvi_account_private.lock_verified_erasure(p_owner,p_request);
    lock table gvi_simulation_private.accounts,
        gvi_competition_private.short_fee_payments, gvi_competition_private.short_dividend_payments,
        gvi_competition_private.short_cover_payments,gvi_competition_private.short_cover_deficits,
        gvi_competition_private.short_forced_covers, gvi_competition_private.short_dividend_charges,
        gvi_competition_private.short_fee_charges, gvi_competition_private.short_fills,
        gvi_competition_private.short_positions in share row exclusive mode nowait;
    perform gvi_account_private.lock_verified_erasure(p_owner,p_request);

    select coalesce(array_agg(id),array[]::uuid[]) into ledgers
    from gvi_simulation_private.accounts where user_id=p_owner and venue='competition';

    foreach target in array array[
        'gvi_competition_private.short_fee_payments'::regclass,
        'gvi_competition_private.short_dividend_payments'::regclass,
        'gvi_competition_private.short_cover_payments'::regclass,
        'gvi_competition_private.short_cover_deficits'::regclass,
        'gvi_competition_private.short_forced_covers'::regclass,
        'gvi_competition_private.short_dividend_charges'::regclass,
        'gvi_competition_private.short_fee_charges'::regclass,
        'gvi_competition_private.short_fills'::regclass,
        'gvi_competition_private.short_positions'::regclass
    ] loop
        execute format('DELETE FROM %s WHERE account_id=ANY($1)',target) using ledgers;
        get diagnostics removed = row_count;
        short_receipt := short_receipt || jsonb_build_object(target::text,removed);
    end loop;
    receipt := gvi_account_private.erase_owned_competition_history_without_short(p_owner,p_request);
    return receipt || jsonb_build_object('short',short_receipt);
end;
$$;

revoke all on function gvi_account_private.erase_owned_competition_history(uuid,uuid),
    gvi_account_private.erase_owned_competition_history_without_short(uuid,uuid)
from public, anon, authenticated, service_role;

commit;
