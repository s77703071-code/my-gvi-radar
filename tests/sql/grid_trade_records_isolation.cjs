const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {PGlite} = require('@electric-sql/pglite');
const a='00000000-0000-0000-0000-000000000011', b='00000000-0000-0000-0000-000000000022';
const id='00000000-0000-0000-0000-000000000099';
const table='public.gvi_grid_trade_records';

async function test() {
    const db = new PGlite();
    const apply = step => db.exec(readFileSync('sql/grid_trade_records_'+step+'.sql','utf8'));
    async function as(role, owner, anonymous, fn) {
        await db.exec('set role '+role);
        await db.query("select set_config('request.jwt.claims',$1,false)",[JSON.stringify({sub:owner,is_anonymous:anonymous})]);
        try { await fn(); } finally { await db.exec('reset role'); }
    }
    const read = async () => (await db.query('select note from '+table)).rows;
    const insert = (owner,note,price='1.0012',day='2026-01-01') =>
        db.query('insert into '+table+
          "(user_id,record_id,trade_day,symbol,mode,side,currency,shares,price,fee_tax,note) values ($1,$2,$3,'2603.TW','simulation','buy','TWD',1,$4,20,$5)",
          [owner,id,day,price,note]);
    try {
        await db.exec(`
            create role anon; create role authenticated; create role service_role bypassrls;
            create schema auth; grant usage on schema auth to authenticated;
            create table auth.users (id uuid primary key);
            insert into auth.users values ('${a}'),('${b}');
            create function auth.jwt() returns jsonb language sql stable as
                $$select current_setting('request.jwt.claims',true)::jsonb$$;
            create function auth.uid() returns uuid language sql stable as
                $$select (auth.jwt()->>'sub')::uuid$$;
        `);
        await apply('install');
        await as('authenticated',a,false,async () => assert.rejects(read,{code:'42501'}));
        await apply('enable');
        await as('authenticated',a,false,async () => {
            await assert.rejects(() => insert(b,'偽造'),{code:'42501'});
            await assert.rejects(() => insert(a,'未來','1','2999-01-01'),{code:'42501'});
            await assert.rejects(() => insert(a,'精度', '1.00123'),{code:'23514'});
            await insert(a,'A');
            await assert.rejects(() => insert(a,'重複'),{code:'23505'});
            await assert.rejects(() => db.query("update "+table+" set note='X'"),{code:'42501'});
            await assert.rejects(() => db.query("delete from "+table),{code:'42501'});
        });
        await as('authenticated',b,false,async () => {
            assert.deepEqual(await read(),[]);
            await insert(b,'B');
            assert.deepEqual(await read(),[{note:'B'}]);
        });
        await as('authenticated',a,true,async () => {
            assert.deepEqual(await read(),[]);
            await assert.rejects(() => insert(a,'匿名'),{code:'42501'});
        });
        for (const role of ['anon','service_role']) await as(role,a,false,async () => assert.rejects(read,{code:'42501'}));
        await apply('pause');
        await as('authenticated',a,false,async () => assert.rejects(read,{code:'42501'}));
        await apply('enable');
        await as('authenticated',a,false,async () => assert.deepEqual(await read(),[{note:'A'}]));
    } finally { await db.close(); }
}
test().then(() => console.log('Grid trade records: owner-only CRUD subset, exact scale, duplicate guard, pause/restore')).catch(e => {
    console.error(e); process.exitCode=1;
});
