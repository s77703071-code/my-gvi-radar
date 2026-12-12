begin;

create index background_recent_failures on gvi_background_private.attempts(finished_at desc,job_id)
    where state in ('failed','timed_out');
create index background_last_success on gvi_background_private.jobs(completed_at desc)
    where state='succeeded';

create function gvi_background_private.operations_summary()
returns jsonb language plpgsql stable security definer set search_path=''
as $$
declare checked_at timestamptz := statement_timestamp();
declare queue jsonb;
declare market jsonb;
declare model_jobs jsonb;
declare storage jsonb;
declare ledger jsonb;
declare unexpected_grants integer;
begin
    if not gvi_competition_private.can_publish() then
        raise exception using errcode='42501',message='無權查看系統監控';
    end if;

    select jsonb_build_object(
        'ready',(select count(*) from gvi_background_private.jobs where state='queued' and available_at <= checked_at),
        'expired_leases',(select count(*) from gvi_background_private.jobs where state='running' and lease_until <= checked_at),
        'last_success',(select max(completed_at) from gvi_background_private.jobs where state='succeeded'),
        'recent_failures',coalesce(jsonb_agg(to_jsonb(errors) order by errors.latest_at desc,errors.kind,errors.code),'[]')
    ) into queue from (
        select j.kind,a.failure_code as code,count(*) as occurrences,max(a.finished_at) as latest_at
        from gvi_background_private.attempts a join gvi_background_private.jobs j on j.id=a.job_id
        where a.finished_at >= checked_at - interval '24 hours' and a.state in ('failed','timed_out')
        group by j.kind,a.failure_code
    ) errors;

    select jsonb_build_object(
        'enabled',s.quote_jobs_enabled,
        'symbols',(select coalesce(jsonb_agg(jsonb_build_object(
            'symbol',c.symbol,'trading_day',q.trading_day,'source',q.source,'observed_at',q.observed_at,
            'last_attempt_at',a.finished_at,'last_attempt_code',a.failure_code
        ) order by c.symbol),'[]')
        from gvi_simulation_private.costs c
        left join lateral (
            select q.trading_day,q.source,q.observed_at from gvi_simulation_private.official_closes q
            where q.symbol=c.symbol order by q.trading_day desc limit 1
        ) q on true
        left join lateral (
            select a.finished_at,a.failure_code
            from gvi_background_private.jobs j join gvi_background_private.attempts a on a.job_id=j.id
            where j.kind='official_close' and j.symbol=c.symbol and a.finished_at is not null
            order by j.slot desc,a.attempt desc limit 1
        ) a on true
        where c.symbol in ('2330.TW','3293.TWO'))
    ) into market from gvi_background_private.settings s where singleton;

    if to_regclass('gvi_competition_private.ai_jobs') is not null then
        select jsonb_build_object(
            'created',count(*),'provider_errors',count(*) filter(where error_code='provider_failure'),
            'failed',count(*) filter(where status='failed')
        ) into model_jobs from gvi_competition_private.ai_jobs
        where created_at >= checked_at - interval '24 hours';
    end if;

    select jsonb_build_object('database_bytes',pg_database_size(current_database()),
        'deadlocks',deadlocks,'statistics_since',stats_reset)
    into storage from pg_stat_database where datname=current_database();

    with sample as (
        select id,cash,initial_capital from gvi_simulation_private.accounts order by id limit 500
    )
    select jsonb_build_object('accounts_checked',count(*),
        'cash_mismatches',count(*) filter(where sample.cash <> sample.initial_capital + c.added + f.net))
    into ledger from sample
    cross join lateral (
        select coalesce(sum(amount),0) as added from gvi_simulation_private.credits
        where account_id=sample.id
    ) c
    cross join lateral (
        select coalesce(sum((case when side='buy' then -1 else 1 end) * execution_price * shares - commission - tax),0)
            as net from gvi_simulation_private.fills where account_id=sample.id
    ) f;

    select count(*) into unexpected_grants from (values
        ('anon','public.gvi_operations_summary()'),
        ('anon','public.gvi_background_job_status()'),
        ('anon','public.gvi_background_cancel_job(uuid)'),
        ('anon','public.gvi_background_queue_competition_rewards(uuid)'),
        ('authenticated','gvi_background_private.run_job(uuid,uuid)'),
        ('authenticated','gvi_background_private.complete_quote_job(uuid,uuid,text,date,numeric,timestamptz)')
    ) prohibited(role_name,procedure_name)
    where has_function_privilege(role_name,procedure_name,'EXECUTE');

    return jsonb_build_object('checked_at',checked_at,'queue',queue,'market',market,'competition_ai',model_jobs,
        'storage',storage,'simulation_ledger',ledger,'unexpected_grants',unexpected_grants);
end;
$$;

create function public.gvi_operations_summary()
returns jsonb language sql stable security invoker set search_path=''
as $$ select gvi_background_private.operations_summary(); $$;

revoke all on function gvi_background_private.operations_summary(), public.gvi_operations_summary()
    from public, anon, authenticated, service_role;
commit;
