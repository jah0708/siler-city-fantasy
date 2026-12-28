// Synthetic 10-team league. No real member data or Yahoo requests.
const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const fs=require('node:fs');
(async()=>{
  const browser=await chromium.launch({headless:true});
  try{
    const page=await browser.newPage({viewport:{width:1440,height:960}});
    const errors=[];
    page.on('pageerror',e=>errors.push(e.message));
    const db=JSON.parse(fs.readFileSync('/tmp/scfl-preview/fixture.json','utf8'));
    const {hub}=db;
    db.currentStandings.find(r=>r.name==='Team 0').teamKey='t0';
    hub.teams[0].name='Renamed club';
    hub.sections.schedule.updatedAt='2020-01-01T00:00:00Z';
    db.yahoo.lastUpdated=hub.sections.schedule.updatedAt;
    hub.rosters['10'].t0[0].points=17.25;
    delete hub.playerStats.p0_0;
    hub.transactions.push(...['pending','unsuccessful',''].map(status=>({
      status,type:'trade',timestamp:1,players:[{name:'Unconfirmed move',type:'trade'}]
    })));
    const team=(id,points,seed)=>({name:'Club '+id,key:'t'+id,points,seed});
    const result=(a,b,winnerKey,isConsolation=false)=>({teams:[a,b],winnerKey,playoffs:'1',status:'postevent',isConsolation});
    hub.playoffs={enabled:true,startWeek:15,endWeek:17,teamsCount:6,weeks:{
      15:[result(team(2,101,3),team(5,97,6),'t2'),result(team(3,106,4),team(4,104,5),'t3'),
          result(team(7,80,8),team(8,0,9),'t7',true)],
      16:[result(team(2,121,3),team(1,112,2),'t2'),
          {teams:[team(3,122,4),team(0,87,1)],status:'midevent',playoffs:'1',winnerKey:'t3'},
          {teams:[team(7,0,8),team(9,0,null)],isConsolation:true,status:'preevent'}]
    }};
    await page.route('**/api/**',r=>r.fulfill({json:db}));
    await page.goto('http://127.0.0.1:8765');
    await page.locator('#allMatchups').waitFor();
    assert.match(await page.locator('.overview-refresh').innerText(),/out of date/);
    assert.match(await page.locator('.overview-activity').innerText(),/Player Example/);
    assert.doesNotMatch(await page.locator('.overview-activity').innerText(),/Unconfirmed move/);
    const more=async view=>{await page.locator('.nav-more summary').click();await page.locator('[data-view='+view+']').click()};
    await more('activity');
    assert.doesNotMatch(await page.locator('#activityContent').innerText(),/Unconfirmed move/);
    await more('teams');
    await page.locator('[data-select-team=t0]').click();
    assert.match(await page.locator('#teamIdentity').innerText(),/Renamed club/);
    assert.match(await page.locator('#teamContent .hub-metrics').innerText(),/1,055.00/);
    await more('players');
    await page.locator('#playerResults [data-player=p0_0]').click();
    assert.match(await page.locator('#playerDialog').innerText(),/unavailable/);
    assert.doesNotMatch(await page.locator('#playerDialog').innerText(),/17\.25|320/);
    await page.locator('#closePlayer').click();
    await page.locator('[data-view=playoffs]').click();
    const live=page.locator('.yahoo-rounds');
    assert.equal(await live.count(),2);
    assert.equal(await live.first().locator('.is-winner').count(),3);
    assert.equal(await live.last().locator('.is-winner').count(),1);
    assert.equal(await live.last().locator('.seed').count(),3);
    assert.equal(await live.first().locator('.seed').first().textContent(),'3');
    assert.equal(await live.last().locator('.bracket-score').nth(1).textContent(),'0.00');
    assert.equal(await live.last().locator('.bracket-score').last().textContent(),'—');
    await live.first().locator('path').first().waitFor({state:'attached'});
    assert.equal(await live.first().locator('path').count(),2);
    for(const width of [1440,390,320]){
      await page.setViewportSize({width,height:900});
      assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
      await page.screenshot({path:'test-results/live-bracket-'+width+'.png'});
    }
    db.playoffs['2025']={yahooPostseason:hub.playoffs};
    await page.reload();await page.locator('#allMatchups').waitFor();
    await page.locator('[data-view=playoffs]').click();
    await page.locator('#playoffYears [data-year="2025"]').click();
    assert.equal(await live.count(),2);
    assert.deepEqual(errors,[]);
    console.log('PASS: fresh vs stale, completed activity, renamed club, missing stats, seeds, final winners and archived brackets.');
  }finally{await browser.close()}
})().catch(error=>{console.error(error);process.exit(1)});
