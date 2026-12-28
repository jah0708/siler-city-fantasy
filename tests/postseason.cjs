// An independent ten-team postseason. All records and scores here are synthetic.
const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const fs=require('node:fs');

const names=['','Harbor Hawks','Carolina Coast','Blue Ridge Bears','Cape Fear Foxes',
  'River City Rush','Lake City Lynx','Carolina Cats','Coastal Kings','Highland Owls','Oakwood Oaks'];
// Keys, adjusted ranks, order of arrival and actual playoff seeds deliberately differ.
const key=seed=>'999.l.12345.t.'+[null,5,7,6,1,10,3,4,2,9,8][seed];
const team=(seed,points)=>({key:key(seed),name:names[seed],seed,points});
function game(a,b,x,y,winner,isConsolation=false,live=false){
  return {teams:[team(a,x),team(b,y)],status:live?'midevent':'postevent',
    winnerKey:winner?key(winner):null,isConsolation,playoffs:'1'};
}
function fixture(){
  const db=JSON.parse(fs.readFileSync('/tmp/scfl-preview/fixture.json','utf8'));
  const {hub}=db;
  const seeds=[4,8,9,2,7,1,10,3,5,6];
  hub.leagueKey='999.l.12345';
  hub.teams=seeds.map((seed,i)=>({...hub.teams[i],key:key(seed),name:names[seed]}));
  for(const [week,rosters] of Object.entries(hub.rosters)){
    hub.rosters[week]=Object.fromEntries(seeds.map((s,i)=>[key(s),rosters['t'+i]]));
  }
  hub.draft.forEach((pick,i)=>pick.teamKey=key(seeds[i]));
  // This fixture has a settled 14-week regular season. The adjusted order
  // differs both from the directory and from Yahoo's postseason seeds.
  db.yahoo.week=14;
  db.currentStandings=[
    [2,12,10,1835.04],[1,10,10,1791.62],[5,8,10,1783.26],[4,9,8,1704.22],
    [3,7,8,1645.08],[7,7,6,1617.84],[6,6,6,1564.38],[8,5,5,1492.32],
    [10,4,4,1486.24],[9,2,3,1380.64]
  ].map(([seed,wins,pointWins,points],i)=>({
    name:names[seed],teamKey:key(seed),rank:i+1,points,wins,losses:14-wins,pointWins,pointLosses:14-pointWins,
    adjustedWins:wins+pointWins,adjustedLosses:28-wins-pointWins,ties:0
  }));
  hub.transactions[0].players[0]={name:'Example Player',type:'add',to:names[2]};
  hub.week=16;
  hub.sections.playoffs={status:'ok',updatedAt:hub.checkedAt};
  const weeks={
    15:[game(3,6,126.08,111.24,3),game(4,5,117.14,121.66,5)],
    // Yahoo also marks fifth place as a playoff game. A live winnerKey is not a result.
    16:[game(9,8,54.46,63.1,null,true,true),game(6,4,57.42,42.9,null,false,true),
      game(3,2,47.56,54.16,2,false,true),game(7,10,70.12,51.18,null,true,true),
      game(1,5,62.06,72.28,null,false,true)]
  };
  hub.playoffs={enabled:true,teamsCount:6,startWeek:15,endWeek:17,weeks,
    seeds:Object.fromEntries(seeds.map(s=>[key(s),s])),
    seedSources:Object.fromEntries(seeds.map(s=>[key(s),'standings'])),
    verification:{status:'live',teams:10,seedsMatched:10,teamFeeds:10,liveGames:5,finalGames:2,
      weeks:{15:{games:2,finalGames:2,explicitByes:6,unpairedTeams:6},16:{games:5,liveGames:5}}}};
  hub.schedule={...weeks};
  return db;
}

(async()=>{
  const browser=await chromium.launch({headless:true});
  try{
    const page=await browser.newPage({viewport:{width:1440,height:960}});
    page.setDefaultTimeout(6000);
    const errors=[];
    page.on('pageerror',e=>errors.push(e.message));
    const db=fixture();
    const {hub}=db;
    const {weeks,verification}=hub.playoffs;
    await page.route('**/api/**',route=>{
      const path=new URL(route.request().url()).pathname;
      if(path==='/api/league')return route.fulfill({json:db});
      if(path==='/api/auth/session')return route.fulfill({json:{authenticated:true,expiresAt:Math.floor(Date.now()/1000)+3600}});
      return route.fulfill({status:404});
    });
    const board=id=>page.locator('#'+id);
    const round=(id,w)=>board(id).locator('.round[data-week="'+w+'"]');
    const opener=id=>page.locator('#hubHome button[data-open-playoffs="'+id+'"]');
    async function openBoard(id){
      await opener(id).click();
      await board(id).locator('.yahoo-rounds').waitFor();
      assert(await page.locator('#playoffs').isVisible(),id+' opened Playoffs');
      assert.equal(await page.evaluate(()=>document.activeElement.id),id,'shortcut focuses the requested bracket');
    }
    const home=()=>page.locator('.nav-btn[data-view="clubhouse"]').click();
    const title='championship',lower='consolation';
    async function checkGame(id,w,a,b,winner,placement=null){
      const pair=(x,y)=>'.bracket-game[data-team1="'+key(x)+'"][data-team2="'+key(y)+'"]';
      const row=board(id).locator(pair(a,b)+','+pair(b,a));
      const label='Week '+w+' seeds '+a+' vs '+b;
      assert.equal(await row.count(),1,label+' appears once on '+id);
      assert.equal(await row.getAttribute('data-winner'),winner?key(winner):'',label+' uses confirmed results only');
      assert.equal(await row.locator('.is-winner').count(),winner?1:0,label+' winner marker');
      if(winner)assert((await row.locator('.is-winner').textContent()).includes(names[winner]),label+' winner');
      const placementGame=await row.evaluate(el=>!!el.closest('.placement-game'));
      assert.equal(placementGame,!!placement,label+' value of placement marker');
      if(placement){
        assert.equal(await row.getAttribute('data-week'),String(w),label+' placement week');
        assert.match(await row.evaluate(el=>el.closest('.placement-game').textContent),placement);
      }else{
        assert.equal(await row.evaluate(el=>el.closest('.round')?.dataset.week),String(w),label+' belongs to its own round');
      }
      const source=weeks[w].find(g=>g.teams.some(t=>t.seed===a));
      for(const t of source.teams){
        const teamRow=row.locator('.bracket-team').filter({hasText:t.name});
        assert.equal(await teamRow.locator('.seed').textContent(),String(t.seed),label+' keeps Yahoo seed');
        assert.equal(await teamRow.locator('.bracket-score').textContent(),t.points.toFixed(2),label+' score');
      }
    }
    async function widths(prefix){
      for(const width of [320,390,1440]){
        await page.setViewportSize({width,height:960});
        await page.evaluate(()=>{window.scrollTo(0,0);document.querySelectorAll('.bracket-viewport').forEach(el=>el.scrollLeft=0)});
        await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
        assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),prefix+' overflow at '+width);
        await page.screenshot({path:'test-results/'+prefix+'-'+width+'.png',fullPage:true});
      }
    }
    await page.goto('http://127.0.0.1:8765');
    await opener(title).waitFor();
    assert(await opener(lower).isVisible());
    assert.match(await page.locator('.playoff-feature').innerText(),/week 16[\s\S]*in progress[\s\S]*semifinals/i);
    await widths('postseason-home');
    await openBoard(lower);
    await home();
    await openBoard(title);
    await widths('postseason');
    assert.equal(await page.locator('#playoffBracket .yahoo-rounds').count(),2);
    for(const [id,expected] of [[title,[1,2]],[lower,[7,8,9,10]]]){
      const byes=round(id,15).locator('.bye-team');
      assert.equal(await byes.count(),expected.length,id+' Week 15 byes');
      for(const seed of expected){
        const bye=byes.filter({hasText:names[seed]});
        assert.equal(await bye.count(),1,'Week 15 bye for '+names[seed]);
        assert.match(await bye.textContent(),/bye/i);
      }
      assert.equal(await round(id,16).locator('.is-winner').count(),0,'live results do not advance');
      assert(await round(id,17).locator('.future-game').count()>0,id+' has future games');
      assert.equal(await round(id,17).locator('.is-winner').count(),0);
      assert.equal(await round(id,17).locator('.team-name').count(),0,'no finalist from live scores');
    }
    await checkGame(title,15,4,5,5);
    await checkGame(title,15,3,6,3);
    await checkGame(title,16,1,5,null);
    await checkGame(title,16,3,2,null);
    await checkGame(title,16,6,4,null,/5th|fifth/i);
    await checkGame(lower,16,7,10,null);
    await checkGame(lower,16,9,8,null);
    assert.match(await round(title,15).locator('h4').innerText(),/quarterfinals/i);
    assert.match(await round(title,16).locator('h4').innerText(),/semifinals/i);
    assert.match(await round(title,17).locator('h4').innerText(),/championship/i);
    assert.match(await round(lower,17).innerText(),/7th place/i);
    // Pre-verification archives have game-level seeds only. Reusing a current
    // season's seed map or adjusted rank would give the wrong byes here.
    const archive=structuredClone(hub.playoffs);
    delete archive.seeds;
    delete archive.seedSources;
    delete archive.verification;
    db.playoffs['2025']={yahooPostseason:archive};
    await page.reload();
    await openBoard(title);
    await page.locator('#playoffYears [data-year="2025"]').click();
    for(const [id,expected] of [[title,[1,2]],[lower,[7,8,9,10]]]){
      const byes=round(id,15).locator('.bye-team');
      assert.equal(await byes.count(),expected.length,'archive uses observed bye teams');
      for(const n of expected){
        assert.equal(await byes.filter({hasText:names[n]}).locator('.seed').textContent(),String(n));
      }
    }
    await checkGame(title,15,4,5,5);
    await checkGame(title,16,6,4,null,/5th|fifth/i);
    await checkGame(lower,16,7,10,null);

    // The live leaders in both semifinals can change before Yahoo settles the week.
    weeks[16]=[game(6,4,105.16,113.34,4),game(1,5,121.54,116.22,1),
      game(9,8,143.06,120.4,9,true),game(7,10,110.52,132.12,10,true),game(3,2,132.82,122.22,3)];
    hub.schedule[16]=weeks[16];
    Object.assign(verification,{status:'verified',liveGames:0,finalGames:7});
    verification.weeks[16]={games:5,finalGames:5};
    await page.reload();
    await openBoard(title);
    await checkGame(title,16,1,5,1);
    await checkGame(title,16,3,2,3);
    await checkGame(lower,16,7,10,10);
    await checkGame(lower,16,9,8,9);
    for(const [id,expected] of [[title,[1,3]],[lower,[9,10]]]){
      const final=round(id,17).locator('.future-game').first();
      assert.equal(await final.locator('.is-winner').count(),0,'no invented final result');
      for(const seed of expected){
        assert((await final.textContent()).includes(names[seed]),'confirmed seed '+seed+' advances into the final');
      }
    }
    for(const [id,expected] of [[title,[2,5]],[lower,[7,8]]]){
      const placement=board(id).locator('.future-game.placement-game[data-week="17"]');
      for(const seed of expected){
        assert((await placement.textContent()).includes(names[seed]),'losing seed '+seed+' advances into placement');
      }
    }
    // Yahoo supplies placement games before either final. Never use array index as the round.
    weeks[17]=[game(7,8,96.08,100.24,8,true),game(2,5,128.34,130.48,5),
      game(9,10,130.52,113.44,9,true),game(3,1,104.18,121.5,1)];
    hub.week=17;hub.schedule[17]=weeks[17];
    verification.weeks[17]={games:4,finalGames:4,unpairedTeams:2,explicitByes:2};
    verification.finalGames=11;
    await page.reload();
    await openBoard(title);
    await checkGame(title,17,1,3,1);
    await checkGame(title,17,2,5,5,/3rd|third/i);
    await checkGame(title,16,4,6,4,/5th|fifth/i);
    await checkGame(lower,17,9,10,9);
    await checkGame(lower,17,7,8,8,/9th|ninth/i);
    assert.equal(await page.locator('#playoffBracket .future-game').count(),0,'all outcomes recorded');
    // Reconcile desktop routing independently against actual card positions and team keys.
    for(const id of [title,lower]){
      const plot=board(id).locator('.yahoo-rounds');
      await plot.locator('.bracket-links path').first().waitFor({state:'attached'});
      const links=await plot.evaluate(el=>{
        const box=el.getBoundingClientRect();
        const cards=[...el.querySelectorAll('.bracket-game,.bye-team')];
        const at=(x,y,edge)=>cards.find(card=>{
          const r=card.getBoundingClientRect();
          return Math.abs(r[edge]-box.left-x)<1&&Math.abs(r.top+r.height/2-box.top-y)<1;
        });
        return [...el.querySelectorAll('.bracket-links path')].map(path=>{
          const start=path.getPointAtLength(0),end=path.getPointAtLength(path.getTotalLength());
          const source=at(start.x,start.y,'right'),dest=at(end.x,end.y,'left');
          return !!source&&!!dest&&[dest.dataset.team1,dest.dataset.team2].includes(source.dataset.winner);
        });
      });
      assert.equal(links.length,6,id+' has four opening connections and two semifinal connections');
      assert(links.every(Boolean),id+' connects each bye or confirmed winner to the right next opponent');
    }
    const finishes=await page.locator('.seed-list tbody tr').evaluateAll(rows=>rows.map(row=>row.cells[3].innerText));
    assert.deepEqual(finishes,['1st','4th','2nd','5th','3rd','6th','10th','9th','7th','8th']);
    await page.goto('http://127.0.0.1:8765/#playoffs');
    await page.reload();
    await page.locator('#playoffs.active .seed-list').waitFor();
    assert.deepEqual(errors,[]);
    console.log('PASS: both postseason shortcuts, six byes, seeded rounds, shuffled live games, finals and placements at 320, 390 and 1440px.');
  }finally{await browser.close()}
})().catch(error=>{console.error(error);process.exit(1)});
