begin;

alter table gvi_community_private.posts alter column user_id drop not null;
alter table gvi_community_private.announcements alter column published_by drop not null;
alter table gvi_member_private.store_programs alter column published_by drop not null;
alter table gvi_member_private.store_redemptions
    alter column user_id drop not null,
    alter column operation_id drop not null,
    alter column redeemed_at drop not null,
    add constraint store_identity_or_consumed_slot check (
        (user_id is not null and operation_id is not null and redeemed_at is not null)
        or (user_id is null and operation_id is null and redeemed_at is null
            and not one_per_member and receipt='{}'::jsonb)
    );

create or replace function gvi_community_private.read_board(p_event uuid,p_parent uuid)
returns jsonb language plpgsql stable security definer set search_path = ''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
declare moderator boolean := gvi_competition_private.can_publish();
declare archived boolean := false;
begin
    perform gvi_platform_access_private.require_access('community',owner_id);
    if p_event is not null then
        select discussion_archive_at <= statement_timestamp() into archived
            from gvi_competition_private.events where id=p_event;
        if not found or (not moderator and not gvi_community_private.own_event(owner_id,p_event)) then
            raise exception using errcode='42501',message='此討論區僅供本場參賽者';
        end if;
        if archived and not moderator then
            return jsonb_build_object('archived',true,'posts','[]'::jsonb);
        end if;
    end if;
    if p_parent is not null and not exists(
        select 1 from gvi_community_private.posts where id=p_parent and parent_id is null
            and event_id is not distinct from p_event and (state='visible' or moderator)
    ) then
        raise exception using errcode='42501',message='查無可將回覆列出的討論串';
    end if;
    return jsonb_build_object('archived',coalesce(archived,false),'can_moderate',moderator,
        'posts',(select coalesce(jsonb_agg(jsonb_build_object(
            'id',p.id,'title',p.title,'body',p.body,'author',coalesce(a.display_name,'已刪除帳號'),
            'mine',coalesce(p.user_id=owner_id,false),'posted_at',p.posted_at,'state',p.state
        ) order by p.posted_at desc,p.id),'[]')
        from (select * from gvi_community_private.posts
            where event_id is not distinct from p_event and parent_id is not distinct from p_parent
                and (state='visible' or moderator) order by posted_at desc,id limit 50) p
        left join gvi_community_private.aliases a on a.user_id=p.user_id));
end;
$$;

create function gvi_account_private.erase_owned_community_and_redemptions(p_owner uuid, p_request uuid)
returns jsonb language plpgsql security invoker set search_path = ''
as $$
declare
    removed bigint;
    receipt jsonb := '{}'::jsonb;
begin
    perform gvi_account_private.lock_verified_erasure(p_owner,p_request);
    lock table
        gvi_community_private.aliases,gvi_community_private.posts,gvi_community_private.post_audit,
        gvi_community_private.announcements,gvi_community_private.read_marks,
        gvi_member_private.store_programs,gvi_member_private.store_redemptions,
        gvi_member_private.store_audit,gvi_member_private.education_reward_rules
    in share row exclusive mode nowait;

    if exists (
        select 1 from gvi_community_private.announcements
        where published_by=p_owner and (expires_at is null or expires_at > statement_timestamp())
    ) or exists (
        select 1 from gvi_member_private.store_programs
        where published_by=p_owner and state <> 'revoked'
        and (expires_at is null or expires_at > statement_timestamp())
    ) then
        raise invalid_parameter_value using message = 'Published announcements or programs require operator handover';
    end if;

    delete from gvi_community_private.post_audit a
    where a.operator_id=p_owner or exists (
        select 1 from gvi_community_private.posts p where p.id=a.post_id and p.user_id=p_owner
    );
    delete from gvi_community_private.posts where user_id=p_owner and parent_id is not null;
    get diagnostics removed = row_count;
    receipt := receipt || jsonb_build_object('replies',removed);
    delete from gvi_community_private.posts p where p.user_id=p_owner and not exists (
        select 1 from gvi_community_private.posts child where child.parent_id=p.id
    );
    get diagnostics removed = row_count;
    receipt := receipt || jsonb_build_object('threads',removed);

    update gvi_community_private.posts
    set user_id=null, operation_id=gen_random_uuid(), title='原貼文已移除', body='原貼文已移除'
    where user_id=p_owner;
    get diagnostics removed = row_count;
    receipt := receipt || jsonb_build_object('threads_retaining_replies',removed);

    delete from gvi_community_private.aliases where user_id=p_owner;
    delete from gvi_community_private.read_marks where user_id=p_owner;
    update gvi_community_private.announcements
    set published_by=null, title='原公告已移除', body='原公告已移除', rule_version='redacted'
    where published_by=p_owner;
    get diagnostics removed = row_count;
    receipt := receipt || jsonb_build_object('announcements',removed);

    update gvi_member_private.store_redemptions
    set id=gen_random_uuid(),user_id=null,operation_id=null,one_per_member=false,receipt='{}',redeemed_at=null
    where user_id=p_owner;
    get diagnostics removed = row_count;
    receipt := receipt || jsonb_build_object('consumed_slots',removed);

    update gvi_member_private.store_programs
    set designated_user=null, config=config-'designated_user', state='revoked',
        code_hash=sha256(uuid_send(gen_random_uuid()))
    where designated_user=p_owner;

    update gvi_member_private.store_programs
    set published_by=null, title='原兌換項目已移除', rule_version='redacted', state='revoked',
        code_hash=case when kind='voucher' then sha256(uuid_send(gen_random_uuid())) end,
        config='{}'::jsonb
    where published_by=p_owner;
    delete from gvi_member_private.store_audit where actor_id=p_owner;
    update gvi_member_private.education_reward_rules set set_by=null where set_by=p_owner;
    return receipt;
end;
$$;

revoke all on function gvi_account_private.erase_owned_community_and_redemptions(uuid,uuid)
from public, anon, authenticated, service_role;

commit;
