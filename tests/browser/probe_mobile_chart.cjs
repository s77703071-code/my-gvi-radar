const assert=require('node:assert/strict');
const {chromium}=require('playwright-core');
const bundle=require('@sparticuz/chromium');
(async()=>{
  const browser=await chromium.launch({executablePath:await bundle.executablePath(),headless:true,args:bundle.args});
  try {
    const page=await browser.newPage({viewport:{width:390,height:844},isMobile:true,hasTouch:true,deviceScaleFactor:2});
    page.on('pageerror',e=>console.log('page error',e.message));
    await page.goto(process.env.MOBILE_PROBE_URL || 'http://127.0.0.1:8769');
    const textbox=page.getByRole('textbox',{name:'搜尋股票',exact:true});
    const submit=page.getByRole('button',{name:'搜尋',exact:true});
    await textbox.waitFor({timeout:15000});
    const sw=await page.getByTestId('stSidebar').boundingBox();
    console.log('sidebar width', Math.round(sw.width));
    assert(sw.width<=267);
    const close=page.getByTestId('stSidebarCollapseButton');
    if(await close.count()) await close.click();
    const inputBox=await textbox.boundingBox(), buttonBox=await submit.boundingBox();
    console.log('search',inputBox,buttonBox);
    assert(inputBox.width>=220 && buttonBox.width>=220 && buttonBox.height>=40);
    let frames=page.frames();
    let chart=frames.find(x=>x!==page.mainFrame());
    await chart.locator('#chart .ytick text').first().waitFor({timeout:12000});
    const visual=async() => chart.locator('#chart').evaluate(el => {
      const root=el.getBoundingClientRect();
      const boxes=Array.from(el.querySelectorAll('.ytick text, .y2tick text')).map(x=>{
        const r=x.getBoundingClientRect();return [x.textContent,Math.round(r.left-root.left),Math.round(r.right-root.left)];
      });
      return {width:Math.round(root.width),boxes,wheel:el._context.scrollZoom,priceMin:el.layout.yaxis.minallowed,volumeMin:el.layout.yaxis2.minallowed};
    });
    const info=await visual();
    console.log(JSON.stringify(info));
    assert(info.boxes.some(([label])=>label==='280')&&info.boxes.some(([label])=>Number(label)>100&&Number(label)<200));
    assert(info.boxes.every(([,l,r])=>l>=0 && r<=info.width-2));
    assert(info.wheel===false&&info.priceMin===0&&info.volumeMin===0);
    await textbox.fill('1815');
    await submit.click();
    await page.getByText(/1815.TWO 個股行情｜Yahoo Finance 日線/).waitFor({timeout:10000});
    const card=page.locator('.st-key-stock_quote_1815_TWO');
    assert((await card.innerText()).includes('97.00'));
    assert((await card.innerText()).includes('2026-12-16'));
    console.log('390px: search, right-axis labels, scroll and adjacent quote provenance passed');
  } finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
