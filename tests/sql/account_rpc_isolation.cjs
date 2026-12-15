// From the repository root:
// npm ci --prefix tests/sql/deps --ignore-scripts
// NODE_PATH="$(pwd)/tests/sql/deps/node_modules" node tests/sql/account_rpc_isolation.cjs
// This always opens a fresh in-memory database and cannot connect to a remote DB.
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { PGlite } = require('@electric-sql/pglite');

const A = '00000000-0000-0000-0000-000000000011';
const B = '00000000-0000-0000-0000-000000000022';
const watchlist = (code) => "ARRAY['" + code + "'," + Array(11).fill("''").join(',') + ']::text[]';

async function run() {
  const db = new PGlite();
  const exec = (sql) => db.exec(sql);
  const file = (name) => readFileSync('sql/' + name + '.sql', 'utf8');
  const apply = (name) => exec(file(name));
  const runAs = async (role, id, fn) => {
    await exec("set role " + role + "; select set_config('request.jwt.claim.sub','" + id + "',false);");
    try { return await fn(); }
    finally { await exec('reset role'); }
  };
  const value = async (sql) => (await db.query('select ' + sql + ' as v')).rows[0].v;
  const wread = 'gvi_portfolio_api.gvi_read_account_watchlist()';
  const nread = "gvi_portfolio_api.gvi_read_account_research_note('watch','2603.TW')";
  const nsave = (v) => "gvi_portfolio_api.gvi_save_account_research_note('watch','2603.TW','" + v + "',100,80,120)";
  try {
    await exec(`
       create role anon; create role authenticated; create role service_role;
       create schema auth; create schema gvi_portfolio_api;
       grant usage on schema auth to authenticated;
       grant usage on schema gvi_portfolio_api to anon, authenticated, service_role;
       create table auth.users (id uuid primary key);
       insert into auth.users values ('${A}'), ('${B}');
       create function auth.uid() returns uuid language sql stable as $$
           select nullif(current_setting('request.jwt.claim.sub',true),'')::uuid
       $$;
    `);
    await apply('account_watchlist_install');
    await apply('account_research_notes_install');
    await runAs('authenticated', A, async () => {
      await assert.rejects(() => value(wread), {code:'42501'});
      await assert.rejects(() => value(nread), {code:'42501'});
    });
    await apply('account_watchlist_enable');
    await apply('account_research_notes_enable');

    for (const role of ['anon', 'service_role']) {
      await runAs(role, '', async () => {
        for (const call of [wread, nread, nsave('forbidden'),
          'gvi_portfolio_api.gvi_save_account_watchlist(' + watchlist('2603.TW') + ',0)']) {
          await assert.rejects(() => value(call), {code:'42501'});
        }
      });
    }
    await runAs('authenticated', A, async () => {
      assert.deepEqual(await value(wread), {codes:null, revision:0});
      assert.deepEqual(await value('gvi_portfolio_api.gvi_save_account_watchlist(' + watchlist('2603.TW') + ',0)'),
        {status:'saved',revision:1});
      assert.deepEqual(await value('gvi_portfolio_api.gvi_save_account_watchlist(' + watchlist('2299.TW') + ',0)'),
        {status:'conflict'});
      assert.deepEqual(await value(nsave('A only')), {saved:true});
    });
    await runAs('authenticated', B, async () => {
      assert.deepEqual(await value(wread), {codes:null, revision:0});
      assert.equal(await value(nread), null);
      assert.deepEqual(await value('gvi_portfolio_api.gvi_save_account_watchlist(' + watchlist('3293.TWO') + ',0)'),
        {status:'saved',revision:1});
      assert.deepEqual(await value(nsave('B only')), {saved:true});
    });
    const snapshot = async () => (await db.query(`
      select (select jsonb_agg(to_jsonb(w) order by user_id) from public.gvi_account_watchlists w) as watchlists,
             (select jsonb_agg(to_jsonb(n) order by user_id,kind,item) from public.gvi_account_research_notes n) as notes
    `)).rows[0];
    const before = await snapshot();
    assert.equal(before.watchlists.length, 2);
    assert.equal(before.notes.length, 2);
    await apply('account_watchlist_pause');
    assert.deepEqual(await snapshot(),before);
    await runAs('authenticated', A, async () => {
      await assert.rejects(() => value(wread), {code:'42501'});
      await assert.rejects(() => value('gvi_portfolio_api.gvi_save_account_watchlist(' + watchlist('2207.TW') + ',1)'), {code:'42501'});
      assert.equal((await value(nread)).note,'A only');
    });
    await apply('account_watchlist_enable');
    await apply('account_research_notes_pause');
    assert.deepEqual(await snapshot(),before);
    await runAs('authenticated', B, async () => {
      await assert.rejects(() => value(nread), {code:'42501'});
      await assert.rejects(() => value(nsave('blocked')), {code:'42501'});
      assert.equal((await value(wread)).codes[0],'3293.TWO');
    });
    await apply('account_research_notes_enable');
    for (const [id, code, note] of [[A, '2603.TW', 'A only'], [B, '3293.TWO', 'B only']]) {
      await runAs('authenticated', id, async () => {
        assert.equal((await value(wread)).codes[0],code);
        assert.equal((await value(nread)).note,note);
        assert.equal((await value(nread)).target,100);
      });
    }
    assert.deepEqual(await snapshot(),before);
    console.log('PASS: full records unchanged; paused writes blocked; four scoped RPCs; deny anonymous/service roles; A/B isolation; stale revision; independent pauses preserve data.');
  } finally {
    await db.close();
  }
}
run().catch((err) => {console.error(err);process.exitCode=1;});
