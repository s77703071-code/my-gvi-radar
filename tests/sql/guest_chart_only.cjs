// PGlite is always a new ephemeral instance. No network database target is accepted.
const assert = require('node:assert/strict');
const {readFileSync}=require('node:fs');
const {PGlite}=require('@electric-sql/pglite');
const A='00000000-0000-0000-0000-000000000011';
const B='00000000-0000-0000-0000-000000000022';
const S='00000000-0000-0000-0000-000000000033';
const SB='00000000-0000-0000-0000-000000000044';
const read="public.gvi_guest_chart_modes()";
const op=(id,code,val)=>`public.gvi_set_guest_chart_mode('00000000-0000-0000-0000-0000000000${id}','${code}',${val},'QA policy')`;
async function run(){
  const db=new PGlite();
  const exec=s=>db.exec(s);
  const value=async s=>(await db.query('select '+s+' as value')).rows[0].value;
  async function actor(role,uuid,sid,aal,run){
    await exec(`set role ${role}; select set_config('fixture.uid','${uuid}',false),
       set_config('fixture.sid','${sid}',false),set_config('fixture.aal','${aal}',false)`);
    try{await run();}finally{await exec('reset role');}
  }
  try{
    await exec(`
      create role anon; create role authenticated; create role service_role;
      create schema auth; create schema gvi_simulation_private; create schema gvi_competition_private;
      create table auth.users(id uuid primary key);
      create table auth.sessions(id uuid, user_id uuid, factor_id uuid, aal text, not_after timestamptz);
      create table auth.mfa_factors(id uuid, user_id uuid, status text, factor_type text);
      insert into auth.users values ('${A}'),('${B}');
      insert into auth.sessions values ('${S}','${A}','${S}','aal2',null),('${SB}','${B}','${SB}','aal2',null);
      insert into auth.mfa_factors values ('${S}','${A}','verified','totp'),('${SB}','${B}','verified','totp');
      create function auth.jwt() returns jsonb language sql as $$
        select jsonb_build_object('aal',current_setting('fixture.aal',true),'session_id',current_setting('fixture.sid',true))
      $$;
      create function gvi_simulation_private.verified_owner() returns uuid language sql as $$
        select nullif(current_setting('fixture.uid',true),'')::uuid
      $$;
      create function gvi_competition_private.is_super_admin(who uuid) returns boolean language sql as $$
        select who='${A}'::uuid
      $$;
    `);
    for(const name of ['platform_access_install','platform_access_enable','guest_chart_only_install']){
      await exec(readFileSync(`sql/${name}.sql`,'utf8'));
    }
    await exec(`insert into gvi_platform_access_private.delegations values ('paper','${B}','${A}')`);
    const initial={market:false};
    await actor('anon','',S,'aal1',async()=>{
      assert.deepEqual(await value(read),initial);
      await assert.rejects(()=>value(op('01','market',true)),{code:'42501'});
      await assert.rejects(()=>exec('select * from gvi_guest_chart_private.guest_chart_modes'),{code:'42501'});
      await assert.rejects(()=>exec('select * from gvi_platform_access_private.audit'),{code:'42501'});
    });
    await actor('authenticated',A,S,'aal1',async()=>assert.rejects(()=>value(op('02','market',true)),{code:'42501'}));
    await actor('authenticated',B,SB,'aal2',async()=>assert.rejects(()=>value(op('03','market',true)),{code:'42501'}));
    await actor('authenticated',A,SB,'aal2',async()=>assert.rejects(()=>value(op('04','market',true)),{code:'42501'}));
    await actor('authenticated',A,S,'aal2',async()=>{
      for (const code of ['paper','screen','backtest','watchlist','portfolio'])
        await assert.rejects(()=>value(op('05',code,true)),{code:'22023'});
      assert.equal((await value(op('06','market',true))).accepted,true);
      assert.equal((await value(op('06','market',true))).accepted,true); // idempotent
      await assert.rejects(()=>value(op('06','market',false)),{code:'22023'});
    });
    await actor('anon','',S,'aal1',async()=>assert.deepEqual(await value(read),{market:true}));
    await actor('authenticated',A,S,'aal2',async()=>assert.equal((await value(op('07','market',false))).accepted,true));
    await actor('anon','',S,'aal1',async()=>assert.deepEqual(await value(read),initial));
    assert.equal(await value("(select count(*)::int from gvi_platform_access_private.audit where action='guest')"),2);
    console.log('PASS: super admin and verified MFA only; bounded guest manifest, per-module toggle, audit, closed by default.');
  } finally {await db.close();}
}
run().catch(e=>{console.error(e);process.exitCode=1;});
