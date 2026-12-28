// Synthetic frontend checks; actual OAuth crypto and server authorization are tested separately.
const {chromium}=require('../../../node_modules/playwright');const assert=require('node:assert/strict');const fs=require('node:fs');
(async()=>{const browser=await chromium.launch({headless:true});try{const context=await browser.newContext({viewport:{width:390,height:844}}),page=await context.newPage(),errors=[];page.on('pageerror',e=>errors.push(e.message));let signedIn=false,enabled=false,logoutOrigin;const db=JSON.parse(fs.readFileSync('/tmp/scfl-trial-fixture.json','utf8'));
 const policy=JSON.parse(fs.readFileSync('prototypes/yahoo-login/vercel.json','utf8')).headers[0].headers.find(h=>h.key==='Referrer-Policy').value;
 await page.route('**/*',async route=>{const response=await route.fetch();await route.fulfill({response,headers:{...response.headers(),'referrer-policy':policy}})});
 let offline=false,invalid=false,version='a',ttl=3600;
 const apiRoute=async route=>{
   const path=new URL(route.request().url()).pathname;
   if(path==='/api/config')return route.fulfill({json:{enabled}});
   const expiresAt=Math.floor(Date.now()/1000)+ttl;
   if(path==='/api/auth/session')return route.fulfill({status:signedIn?200:401,json:{authenticated:signedIn,expiresAt}});
   if(path==='/api/league'){
     if(offline)return route.abort();
     if(!signedIn)return route.fulfill({status:401,json:{error:'Sign in'}});
     if(invalid)return route.fulfill({status:200,body:'not json'});
     const headers={'X-Session-Expires':String(expiresAt),'X-League-Version':version};
     if(route.request().headers()['x-league-version']===version)return route.fulfill({status:204,headers});
     return route.fulfill({headers,json:db});
   }
   if(path==='/api/auth/logout'){
     logoutOrigin=(await route.request().allHeaders()).origin;
     assert.equal(route.request().method(),'POST');signedIn=false;
     return route.fulfill({status:303,headers:{location:'/'}});
   }
   return route.fulfill({status:404,json:{error:'Not found'}});
 };
 await page.route('**/api/**',apiRoute);
 await page.goto('http://127.0.0.1:8767');await page.getByText('Yahoo sign-in is temporarily unavailable. Please try again.').waitFor();assert.equal(await page.locator('#yahooLogin').isVisible(),false);assert.equal(await page.locator('main').isVisible(),false);
 enabled=true;await page.goto('http://127.0.0.1:8767/?login_error=not_member');await page.getByText('This Yahoo account is not a member of Siler City. Try the account you use for the league.').waitFor();assert(await page.locator('#yahooLogin').isVisible());assert(!page.url().includes('login_error'));
 await page.screenshot({path:'test-results/yahoo-signin-mobile.png',fullPage:true});
 signedIn=true;await page.reload();await page.locator('#allMatchups').waitFor();assert(await page.locator('main').isVisible());assert.equal(await page.locator('#unlockPassword').count(),0);await page.locator('#allStandings').click();assert.equal(await page.locator('#standingsBody tr').count(),10);assert(await page.locator('#standingsBreakdown').isVisible());assert.equal(await page.evaluate(()=>document.activeElement.id),'standingsBreakdown');await page.reload();await page.locator('#allMatchups').waitFor();assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
 offline=true;await page.reload();await page.locator('#retryLeague').waitFor();
 assert.match(await page.locator('#loginStatus').textContent(),/retry/i);
 offline=false;invalid=true;signedIn=true;
 await page.locator('#retryLeague').click();await page.locator('#retryLeague').waitFor();
 assert.equal(await page.locator('main').isVisible(),false);
 invalid=false;delete db.draftOrder;
 await page.locator('#retryLeague').click();await page.locator('#allMatchups').waitFor();
 assert.match(await page.locator('#draftList').textContent(),/unavailable/);
 await page.locator('#refreshLeague').click();await page.getByText('No new updates.').waitFor();
 version='b';db.currentStandings[0].name='Changed team';
 await page.locator('#refreshLeague').click();await page.getByText('League updated.').waitFor();
 assert((await page.locator('#hubHome').textContent()).includes('Changed team'));
 signedIn=false;await page.evaluate(()=>window.dispatchEvent(new Event('focus')));
 await page.locator('#unlockPanel').waitFor();assert.equal(await page.locator('#standingsBody tr').count(),0);
 signedIn=true;ttl=2;await page.reload();await page.locator('#allMatchups').waitFor();
 await page.locator('#unlockPanel').waitFor({timeout:5000});assert.equal(await page.locator('#standingsBody tr').count(),0);
 ttl=3600;await page.reload();await page.locator('#allMatchups').waitFor();
 const sibling=await page.context().newPage();await sibling.route('**/api/**',apiRoute);
 await sibling.clock.install();
 await sibling.goto('http://127.0.0.1:8767');await sibling.locator('#allMatchups').waitFor();
 await sibling.locator('#allStandings').click();
 await sibling.locator('#standingYears [data-year="2025"]').click();
 version='c';db.currentStandings[0].name='Automatic update';
 await sibling.clock.fastForward(15*60*1000+1000);
 await sibling.waitForFunction(()=>document.getElementById('hubHome').textContent.includes('Automatic update'),null,{timeout:5000});
 assert(await sibling.locator('#standings').isVisible());
 assert.equal(await sibling.locator('#standingYears .active').textContent(),'2025');
 await page.bringToFront();
 await page.locator('.nav-more > summary').click();await page.getByRole('button',{name:'Sign out',exact:true}).click();await page.getByRole('link',{name:'Sign in with Yahoo',exact:true}).waitFor();assert.equal(logoutOrigin,'http://127.0.0.1:8767');assert.equal(await page.locator('main').isVisible(),false);assert.deepEqual(errors,[]);
 await sibling.locator('#unlockPanel').waitFor();assert.equal(await sibling.locator('#standingsBody tr').count(),0);
 await sibling.close();
 console.log('PASS: member gate, retry, optional draft, conditional refresh, focus check, expiry, cross-tab logout and mobile.');
 }finally{await browser.close()}})().catch(e=>{console.error(e);process.exit(1)});
