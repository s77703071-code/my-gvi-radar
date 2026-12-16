const assert=require('node:assert/strict');
const {chromium}=require('playwright-core');
const bundle=require('@sparticuz/chromium');
const pause = ms => new Promise(ok => setTimeout(ok,ms));
const state = async locator => locator.evaluate(g=>({x:g._fullLayout.xaxis.range.slice(),y:g._fullLayout.yaxis.range.slice(),volume:g._fullLayout.yaxis2.range.slice()}));
const pageScroll = page => page.evaluate(()=>document.querySelector('[data-testid="stMain"]').scrollTop);
async function reveal(page, locator) {
  const r=await locator.boundingBox();
  await page.evaluate(d=>{document.querySelector('[data-testid="stMain"]').scrollTop+=d;}, r.y-160);
  await pause(150);
  const pos=await locator.boundingBox();
  assert(pos.y>=0 && pos.y<350, `test touches must be inside chart: ${JSON.stringify(pos)}`);
}
async function swipe(input, x, y, dy) {
  await input.send('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:[{x,y}]});
  for(let i=1;i<=14;i++){
    await input.send('Input.dispatchTouchEvent',{type:'touchMove',touchPoints:[{x,y:y+i*dy/14}]});
    await pause(18);
  }
  await input.send('Input.dispatchTouchEvent',{type:'touchEnd',touchPoints:[]});
  await pause(500);
}
(async()=>{
  const browser=await chromium.launch({executablePath:await bundle.executablePath(),headless:true,args:bundle.args});
  try {
    const page=await browser.newPage({viewport:{width:402,height:844},isMobile:true,hasTouch:true});
    const cdp=await page.context().newCDPSession(page);
    await page.goto('http://127.0.0.1:8790');
    const iframe=page.frameLocator('iframe');
    const chart=iframe.locator('#chart');
    await chart.locator('.ytick text').first().waitFor({timeout:15000});
    const width=await page.locator('.chart-ma-legend').evaluate(el=>{
      const a=el.getBoundingClientRect(), labels=[...el.querySelectorAll('span')].map(x=>x.getBoundingClientRect());
      return {within:labels.every(r=>r.left>=a.left && r.right<=a.right),rows:new Set(labels.map(r=>r.y)).size};
    });
    assert(width.within && width.rows>1,'ALL legend numbers should wrap in the view');
    await reveal(page,chart);
    const start=await state(chart);
    const scroll0=await pageScroll(page);
    const rect=await chart.boundingBox();
    await swipe(cdp,180,Math.min(690,rect.y+320),-145);
    const scroll1=await pageScroll(page);
    assert.deepEqual(await state(chart),start,'scrolling must not change an axis');
    assert(scroll1>scroll0+30, `vertical swipe should scroll the page: ${scroll0}, ${scroll1}`);
    const shifted=await chart.boundingBox();
    await swipe(cdp,180,Math.max(295,shifted.y+260),120);
    assert.deepEqual(await state(chart),start);
    assert(await pageScroll(page)<scroll1-25,'reverse swipe should scroll back');

    await iframe.getByRole('button',{name:'平移',exact:true}).click();
    assert.equal(await chart.evaluate(el=>el.layout.dragmode),'pan');
    assert.equal(await iframe.locator('#page-scroll-layer').isVisible(),false);
    const a=await chart.locator('.nsewdrag').first().boundingBox();
    await swipe(cdp,a.x+a.width/2,Math.max(a.y+110,300),60);
    assert.notDeepEqual(await state(chart),start,'intentional panning still works');
    await iframe.getByRole('button',{name:'滑頁',exact:true}).click();
    assert.equal(await chart.evaluate(el=>el.layout.dragmode),false);
    const panned=await state(chart), r2=await chart.boundingBox();
    await swipe(cdp,180,Math.min(650,r2.y+275),-115);
    assert.deepEqual(await state(chart),panned);

    await page.getByText('原有圖表與舊標記',{exact:true}).click();
    let legacy=page.locator('[data-testid="stPlotlyChart"] .js-plotly-plot');
    await legacy.locator('.ytick text').first().waitFor({timeout:12000});
    await reveal(page,legacy);
    const legacyStart=await state(legacy);
    const lr=await legacy.boundingBox(); const ls=await pageScroll(page);
    await swipe(cdp,180,Math.min(700,lr.y+280),-130);
    assert.deepEqual(await state(legacy),legacyStart);
    assert(await pageScroll(page)>ls+20);
    await page.getByText('允許原有圖表的手機手勢',{exact:true}).click();
    const enabled=page.locator('.st-key-legacy_chart_touch_enabled_view [data-testid="stPlotlyChart"] .js-plotly-plot');
    await enabled.locator('.nsewdrag').first().waitFor({timeout:12000});
    assert.notEqual(await enabled.locator('.nsewdrag').first().evaluate(el=>getComputedStyle(el).pointerEvents),'none');
    console.log('402px checks: swipes move page without axis changes (both charts), explicit pan still works, wrapped MA labels fully visible.');

    const desktop=await browser.newPage({viewport:{width:1100,height:900}});
    await desktop.goto('http://127.0.0.1:8790');
    const dg=desktop.frameLocator('iframe').locator('#chart');
    await dg.locator('.ytick text').first().waitFor({timeout:12000});
    assert.equal(await dg.evaluate(el=>el.layout.dragmode),'pan');
    console.log('Desktop default panning unchanged.');
  }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
