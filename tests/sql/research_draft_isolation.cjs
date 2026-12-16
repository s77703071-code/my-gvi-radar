// NODE_PATH="$(pwd)/tests/sql/deps/node_modules" node tests/sql/research_draft_isolation.cjs
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { PGlite } = require('@electric-sql/pglite');
const a = '00000000-0000-0000-0000-000000000011';
const b = '00000000-0000-0000-0000-000000000022';
const item = '00000000-0000-0000-0000-000000000099';
const table = 'public.gvi_research_drafts';

async function run() {
  const db = new PGlite();
  const apply = (step) => db.exec(readFileSync('sql/research_drafts_' + step + '.sql','utf8'));
  const as = async (role, id, anonymous, body) => {
    await db.exec('set role ' + role);
    await db.query("select set_config('request.jwt.claims', $1, false)",
                   [JSON.stringify({sub:id,is_anonymous:anonymous})]);
    try { await body(); } finally { await db.exec('reset role'); }
  };
  const insert = (owner, title) => db.query(
    'insert into '+table+'(user_id,draft_id,title,symbol,note) values ($1,$2,$3,$4,$5) returning revision',
    [owner,item,title,'2603.TW','草稿']);
  const reads = async () => (await db.query('select title,revision from '+table)).rows;
  try {
    await db.exec(`
      create role authenticated; create role anon; create role service_role;
      create schema auth; grant usage on schema auth to authenticated;
      create table auth.users (id uuid primary key);
      insert into auth.users values ('${a}'), ('${b}');
      create function auth.jwt() returns jsonb language sql stable as
        $$ select current_setting('request.jwt.claims',true)::jsonb $$;
      create function auth.uid() returns uuid language sql stable as
        $$ select (auth.jwt()->>'sub')::uuid $$;
    `);
    await apply('install');
    await as('authenticated',a,false,async () => {
      await assert.rejects(reads,{code:'42501'});
      await assert.rejects(() => insert(a,'Disabled'),{code:'42501'});
    });
    await apply('enable');
    await as('authenticated',a,false,async () => {
      await assert.rejects(() => insert(b,'Wrong owner'),{code:'42501'});
      await assert.rejects(() => insert(a,'多'.repeat(81)),{code:'23514'});
      assert.deepEqual((await insert(a,'第一筆')).rows,[{revision:1}]);
    });
    await as('authenticated',b,false,async () => {
      assert.deepEqual(await reads(),[]);
      assert.equal((await db.query('update '+table+" set title='foreign'")).affectedRows,0);
      assert.equal((await db.query('delete from '+table)).affectedRows,0);
      await insert(b,'另一位');
      await assert.rejects(() => db.query('update '+table+' set user_id=$1',[a]),{code:'42501'});
    });
    await as('authenticated',a,true,async () => {
      assert.deepEqual(await reads(),[]);
      await assert.rejects(() => insert(a,'Anonymous'),{code:'42501'});
    });
    await as('anon',a,false,async () => { await assert.rejects(reads,{code:'42501'}); });
    await as('authenticated',a,false,async () => {
      assert.deepEqual(await reads(),[{title:'第一筆',revision:1}]);
      await assert.rejects(() => db.query('update '+table+' set revision=99'), {code:'42501'});
      assert.equal((await db.query('update '+table+" set title='已改' where revision=1")).affectedRows,1);
      assert.deepEqual(await reads(),[{title:'已改',revision:2}]);
      assert.equal((await db.query('delete from '+table+' where revision=1')).affectedRows,0);
      assert.equal((await db.query('delete from '+table+' where revision=2')).affectedRows,1);
    });
    await apply('pause');
    await as('authenticated',b,false,async () => {
      await assert.rejects(reads,{code:'42501'});
      await assert.rejects(() => insert(b,'Paused'),{code:'42501'});
      await assert.rejects(() => db.query('delete from '+table),{code:'42501'});
      await assert.rejects(() => db.query('update '+table+" set title='paused'"),{code:'42501'});
    });
    await apply('enable');
    await as('authenticated',b,false,async () => {
      assert.deepEqual(await reads(),[{title:'另一位',revision:1}]);
    });
  } finally { await db.close(); }
}
run().then(() => console.log('Research draft role, row and pause checks passed')).catch((error) => {
  console.error(error); process.exitCode = 1;
});
