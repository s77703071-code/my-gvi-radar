begin;

create schema gvi_member_private;
revoke all on schema gvi_member_private from public, anon, authenticated, service_role;

create table gvi_member_private.member_accounts (
    user_id uuid primary key,
    membership_until timestamptz
);

create table gvi_member_private.benefit_grants (
    id uuid primary key default gen_random_uuid(),
    user_id uuid not null references gvi_member_private.member_accounts(user_id),
    kind text not null check (kind in (
        'points','membership_days','ai_credits','research_credits','paper_capital','event_access'
    )),
    amount numeric(18,2) not null check (amount > 0 and amount < 'Infinity'::numeric),
    target_event uuid,
    expiry_days integer,
    source_kind text not null,
    source_id uuid not null,
    rule_version text not null,
    provenance jsonb not null,
    granted_at timestamptz not null default clock_timestamp(),
    unique nulls not distinct (user_id, source_kind, source_id, kind, target_event),
    check ((kind = 'event_access') = (target_event is not null)),
    check (kind <> 'event_access' or amount = 1),
    check (kind = 'paper_capital' or amount = trunc(amount)),
    check (expiry_days is null or (kind = 'points' and expiry_days > 0))
);
create index member_benefit_history on gvi_member_private.benefit_grants(user_id, granted_at desc, id desc);
create index member_event_access on gvi_member_private.benefit_grants(user_id, target_event) where kind = 'event_access';

create table gvi_member_private.points_ledger (
    id uuid primary key default gen_random_uuid(),
    user_id uuid not null references gvi_member_private.member_accounts(user_id),
    grant_id uuid references gvi_member_private.benefit_grants(id),
    operation_id uuid not null,
    category text not null check (category in ('earned','redeemed','deducted','expired','adjusted','revoked')),
    delta bigint not null check (delta <> 0),
    expires_at timestamptz,
    recorded_at timestamptz not null default clock_timestamp(),
    unique (user_id, operation_id),
    check (expires_at is null or (delta > 0 and grant_id is not null))
);
create index member_points_balance on gvi_member_private.points_ledger(user_id, expires_at);

create table gvi_member_private.point_allocations (
    spend_id uuid not null references gvi_member_private.points_ledger(id),
    lot_id uuid not null references gvi_member_private.points_ledger(id),
    units bigint not null check (units > 0),
    primary key (spend_id, lot_id),
    check (spend_id <> lot_id)
);
create index member_points_allocated_to_lot on gvi_member_private.point_allocations(lot_id);

create table gvi_member_private.credit_ledger (
    grant_id uuid primary key references gvi_member_private.benefit_grants(id),
    user_id uuid not null references gvi_member_private.member_accounts(user_id),
    kind text not null check (kind in ('ai_credits','research_credits')),
    amount bigint not null check (amount > 0)
);
create index member_credit_balance on gvi_member_private.credit_ledger(user_id, kind);

alter table gvi_member_private.member_accounts enable row level security;
alter table gvi_member_private.benefit_grants enable row level security;
alter table gvi_member_private.points_ledger enable row level security;
alter table gvi_member_private.point_allocations enable row level security;
alter table gvi_member_private.credit_ledger enable row level security;
revoke all on all tables in schema gvi_member_private from public, anon, authenticated, service_role;

create function gvi_member_private.deliver_benefit(
    p_owner uuid, p_kind text, p_amount numeric, p_event uuid, p_expiry_days integer,
    p_source_kind text, p_source_id uuid, p_rule_version text, p_provenance jsonb
)
returns uuid language plpgsql security invoker set search_path = ''
as $$
declare award gvi_member_private.benefit_grants;
declare paper_id uuid;
begin
    if not exists (select 1 from auth.users where id = p_owner)
        or nullif(btrim(p_rule_version),'') is null or jsonb_typeof(p_provenance) is distinct from 'object'
        or p_amount is null or p_amount <= 0 or p_amount >= 10000000000000000
        or p_amount <> round(p_amount, 2) then
        raise exception using errcode = '22023', message = '會員權益發放參數無效';
    end if;
    insert into gvi_member_private.member_accounts(user_id) values (p_owner) on conflict do nothing;
    perform 1 from gvi_member_private.member_accounts where user_id = p_owner for update;
    select * into award from gvi_member_private.benefit_grants
        where user_id = p_owner and kind = p_kind and target_event is not distinct from p_event
            and source_kind = p_source_kind and source_id = p_source_id;
    if found then
        if (award.amount, award.expiry_days, award.rule_version, award.provenance)
            is distinct from (p_amount, p_expiry_days, p_rule_version, p_provenance) then
            raise exception using errcode = '22023', message = '同一來源已發放不同的權益';
        end if;
        return award.id;
    end if;
    insert into gvi_member_private.benefit_grants(
        user_id, kind, amount, target_event, expiry_days, source_kind, source_id, rule_version, provenance
    ) values (p_owner, p_kind, p_amount, p_event, p_expiry_days, p_source_kind,
        p_source_id, p_rule_version, p_provenance) returning * into award;
    case p_kind
    when 'points' then
        insert into gvi_member_private.points_ledger(user_id, grant_id, operation_id, category, delta, expires_at)
            values (p_owner, award.id, award.id, 'earned', p_amount::bigint,
                award.granted_at + p_expiry_days * interval '24 hours');
    when 'membership_days' then
        update gvi_member_private.member_accounts set membership_until =
            greatest(award.granted_at, membership_until) + p_amount * interval '24 hours'
            where user_id = p_owner;
    when 'ai_credits', 'research_credits' then
        insert into gvi_member_private.credit_ledger values (award.id, p_owner, p_kind, p_amount::bigint);
    when 'paper_capital' then
        insert into gvi_simulation_private.accounts(user_id, venue, initial_capital, cash)
            values (p_owner, 'paper', 1000000, 1000000) on conflict (user_id, venue, competition_id) do nothing;
        select id into strict paper_id from gvi_simulation_private.accounts
            where venue = 'paper' and user_id = p_owner;
        perform gvi_simulation_private.credit_paper_reward(paper_id, award.id, p_amount);
    when 'event_access' then
        null; -- This grant itself records the event entitlement.
    end case;
    return award.id;
end;
$$;

create function gvi_member_private.my_benefits()
returns jsonb language plpgsql stable security definer set search_path = ''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
begin
    return jsonb_build_object(
        'points', (select coalesce(sum(l.delta - coalesce(a.used, 0)),0)::text
            from gvi_member_private.points_ledger l
            left join lateral (select sum(units) used from gvi_member_private.point_allocations where lot_id = l.id) a on true
            where l.user_id = owner_id and l.delta > 0 and
                (l.expires_at is null or l.expires_at > statement_timestamp())),
        'membership_until', (select membership_until from gvi_member_private.member_accounts where user_id = owner_id),
        'ai_credits', (select coalesce(sum(amount),0)::text from gvi_member_private.credit_ledger
            where user_id = owner_id and kind = 'ai_credits'),
        'research_credits', (select coalesce(sum(amount),0)::text from gvi_member_private.credit_ledger
            where user_id = owner_id and kind = 'research_credits'),
        'paper_capital_awards', (select coalesce(sum(c.amount),0)::text from gvi_simulation_private.credits c
            join gvi_simulation_private.accounts a on a.id = c.account_id
            where a.user_id = owner_id and a.venue = 'paper'),
        'point_history', (select coalesce(jsonb_agg(jsonb_build_object(
            'operation_id', operation_id, 'category', category, 'delta', delta::text,
            'expires_at', expires_at, 'recorded_at', recorded_at) order by recorded_at desc, id desc), '[]')
            from (select * from gvi_member_private.points_ledger where user_id = owner_id
                order by recorded_at desc, id desc limit 50) point_entries),
        'recent_grants', (select coalesce(jsonb_agg(
            jsonb_build_object('kind', kind,'amount',amount::text,'target_event',target_event,
                'source_kind',source_kind,'source_id',source_id,'rule_version',rule_version,
                'granted_at',granted_at,'expiry_days',expiry_days) order by granted_at desc, id desc), '[]')
            from (select * from gvi_member_private.benefit_grants where user_id = owner_id
                order by granted_at desc, id desc limit 50) recent)
    );
end;
$$;

create function gvi_member_private.expire_points(p_limit integer)
returns integer language plpgsql security definer set search_path = ''
as $$
declare owner_id uuid;
declare lot record;
declare debit_id uuid;
declare processed integer := 0;
begin
    if p_limit is null or p_limit not between 1 and 500 then
        raise exception using errcode = '22023', message = '每批到期點數上限為 1 至 500 筆';
    end if;
    for owner_id in select m.user_id from gvi_member_private.member_accounts m
        where exists (
            select 1 from gvi_member_private.points_ledger l
            where l.user_id = m.user_id and l.delta > 0 and l.expires_at <= statement_timestamp()
                and l.delta > (select coalesce(sum(units),0) from gvi_member_private.point_allocations where lot_id = l.id)
        )
        order by m.user_id limit p_limit for update of m skip locked
    loop
        for lot in select l.id, l.grant_id, (l.delta - coalesce(a.used,0))::bigint as available
            from gvi_member_private.points_ledger l
            left join lateral (select sum(units) used from gvi_member_private.point_allocations where lot_id = l.id) a on true
            where l.user_id = owner_id and l.delta > coalesce(a.used,0) and l.expires_at <= statement_timestamp()
            order by l.expires_at, l.id limit (p_limit - processed)
        loop
            insert into gvi_member_private.points_ledger(user_id,grant_id,operation_id,category,delta)
                values (owner_id,lot.grant_id,lot.id,'expired',-lot.available) returning id into debit_id;
            insert into gvi_member_private.point_allocations values (debit_id, lot.id, lot.available);
            processed := processed + 1;
        end loop;
        exit when processed = p_limit;
    end loop;
    return processed;
end;
$$;

create function gvi_member_private.spend_points(p_owner uuid, p_operation uuid, p_units bigint, p_category text)
returns uuid language plpgsql security invoker set search_path = ''
as $$
declare debit gvi_member_private.points_ledger;
declare lot record;
declare remaining bigint := p_units;
declare take bigint;
begin
    if p_operation is null or p_units is null or p_units <= 0
        or p_category is null or p_category not in ('redeemed','deducted','revoked') then
        raise exception using errcode = '22023', message = '點數扣除交易無效';
    end if;
    perform 1 from gvi_member_private.member_accounts where user_id = p_owner for update;
    if not found then
        raise exception using errcode = '22023', message = '可用點數不足';
    end if;
    select * into debit from gvi_member_private.points_ledger
        where user_id = p_owner and operation_id = p_operation;
    if found then
        if (debit.category, debit.delta) is distinct from (p_category, -p_units) then
            raise exception using errcode = '22023', message = '此交易識別已使用';
        end if;
        return debit.id;
    end if;
    insert into gvi_member_private.points_ledger(user_id, operation_id, category, delta)
        values (p_owner, p_operation, p_category, -p_units) returning * into debit;
    for lot in select l.id, l.delta - coalesce(a.used,0) as available
        from gvi_member_private.points_ledger l
        left join lateral (select sum(units) used from gvi_member_private.point_allocations where lot_id = l.id) a on true
        where l.user_id = p_owner and l.delta > 0
          and (l.expires_at is null or l.expires_at > statement_timestamp())
        order by l.expires_at nulls last, l.recorded_at, l.id
    loop
        take := least(remaining, lot.available);
        if take > 0 then
            insert into gvi_member_private.point_allocations values (debit.id, lot.id, take);
            remaining := remaining - take;
        end if;
        exit when remaining = 0;
    end loop;
    if remaining <> 0 then
        raise exception using errcode = '22023', message = '可用點數不足';
    end if;
    return debit.id;
end;
$$;

create function public.gvi_my_member_benefits()
returns jsonb language sql stable security invoker set search_path = ''
as $$ select gvi_member_private.my_benefits(); $$;

create function gvi_member_private.has_event_access(p_owner uuid,p_event uuid)
returns boolean language sql stable security invoker set search_path = ''
as $$
    select exists (select 1 from gvi_member_private.benefit_grants
        where user_id = p_owner and kind = 'event_access' and target_event = p_event);
$$;

revoke execute on all functions in schema gvi_member_private from public, anon, authenticated, service_role;
revoke execute on function public.gvi_my_member_benefits() from public, anon, authenticated, service_role;

commit;
