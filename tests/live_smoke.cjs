// Production-shape verification. No private values or screenshots are logged or uploaded.
const {chromium}=require('playwright');
const assert=require('node:assert/strict');
async function checkPostseason(page,p){
  if(!p?.weeks)return;
  const source=Object.entries(p.weeks).flatMap(([week,games])=>games.map(g=>({...g,week})));
  if(!source.length)return;
  const cards=await page.locator('#playoffBracket .tournament .bracket-game[data-team1]').evaluateAll(nodes=>nodes.map(el=>({
    ...el.dataset,teams:[...el.querySelectorAll('.bracket-team')].map(row=>({
      seed:Number(row.querySelector('.seed')?.textContent)||null,score:row.querySelector('.bracket-score').textContent
    }))
  })));
  assert.equal(cards.length,source.length);
  for(const g of source){
    const [a,b]=g.teams;
    const card=cards.find(c=>c.week===g.week&&[a.key,b.key].includes(c.team1)&&[a.key,b.key].includes(c.team2)&&c.team1!==c.team2);
    assert(card);
    assert.equal(card.winner,g.status==='postevent'&&g.teams.every(t=>t.points!=null)?g.winnerKey||'':'');
    for(const t of g.teams){
      const row=card.teams[t.key===card.team1?0:1];
      assert.equal(row.seed,p.seeds?.[t.key]??t.seed??null);
      const missing=t.points==null||(g.status==='preevent'&&Number(t.points)===0);
      assert.equal(row.score,missing?'—':Number(t.points).toLocaleString('en-US',{minimumFractionDigits:2,maximumFractionDigits:2}));
    }
  }
  assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  console.log(`Postseason rendering matched ${cards.length} games, ${cards.length*2} score slots, ${await page.locator('.bye-team').count()} byes and ${await page.locator('.tournament .placement-game[data-team1]').count()} recorded placement games.`);
}
(async()=>{
 const browser=await chromium.launch({headless:true});
 try {
  const page=await browser.newPage({viewport:{width:390,height:844}}), errors=[];
  page.on('pageerror',e=>errors.push(e.message));
  // Decrypt only in runner memory. Browser API fixture checks rendering; Yahoo
  // identity, session cryptography and denial are covered by the server tests.
  const db=JSON.parse(require('node:child_process').execFileSync('python',['-c',"import os,json,sys;sys.path.insert(0,'scripts');from secure_site import load_records;from export_login_snapshot import member_records;print(json.dumps(member_records(load_records(os.environ['YAHOO_CLIENT_SECRET']))))"],{encoding:'utf8',maxBuffer:8_000_000}));
  await page.route('**/api/league',route=>route.fulfill({json:db}));
  await page.goto('http://127.0.0.1:8766');
  await page.locator('#hubHome #allMatchups').waitFor();
  assert.equal(await page.locator('#teamDirectory [data-select-team]').count(),10);
  const openView=async view=>{if(['teams','players','activity','draft','history'].includes(view))await page.locator('.nav-more > summary').click();await page.locator(`[data-view="${view}"]`).click()};
 for(const view of ['teams','players','activity','standings','matchups','playoffs','draft','history']){
   await openView(view);
   assert(await page.locator(`#${view}`).isVisible(),view+' view did not open');
   if(view==='playoffs')await checkPostseason(page,db.hub?.playoffs);
  }
  await openView('players');
  assert((await page.locator('#playerResults tbody tr').count())>=200,'Player import unexpectedly small');
  const stats=await page.locator('#playerResults td.num').allTextContents();
  assert(stats.some(s=>s!=='—'),'Season fantasy points missing');
  await page.locator('#playerResults [data-player]').first().click();await page.locator('#playerDialog[open]').waitFor();
  assert((await page.locator('#playerDialog dt').count())>1,'Player statistics missing');
  await page.locator('#closePlayer').click();
  await openView('teams');
  assert((await page.locator('#teamContent tbody tr').count())>=10,'Current roster missing');
  assert((await page.locator('#teamContent td.num').allTextContents()).some(s=>s!=='—'),'Roster points missing');
  await openView('draft');assert((await page.locator('#draftPicks tbody tr').count())>=100,'Draft results missing');
  await page.locator('[data-view="clubhouse"]').click();
  assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),'Mobile page overflow');
  assert.deepEqual(errors,[]);
  console.log('PASS: server archive decrypted in runner memory; all ten views render; roster, season stats and draft populated; mobile width valid.');
 } finally {await browser.close()}
})().catch(()=>{console.error('Live clubhouse verification failed. See the named assertion in local reproduction; private page content is not logged.');process.exit(1)});
