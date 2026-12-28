import { readSettings,seal,unseal,cookie,setCookie,SESSION,TRANSACTION,decryptTrialSnapshot,decryptTrialEnvelope } from './security.mjs';
import { createYahoo } from './yahoo.mjs';
import { createHash } from 'node:crypto';
import HISTORICAL_PATCH from './historical-playoff-patch.mjs';
const TRIAL_SNAPSHOT='https://raw.githubusercontent.com/jah0708/siler-city-fantasy/login-trial-data/snapshot.enc.json';
// Workbook corrections are encrypted to the same key as the member snapshot.
export function applyHistoricalPlayoffPatch(db,patch){
 if(!db.playoffs||!patch||typeof patch!=='object')return db;
 for(const year of Object.keys(patch).filter(y=>/^20(?:1[8-9]|2[0-5])$/.test(y))){
  const source=patch[year], target=db.playoffs[year];
  if(!source||!target||typeof source!=='object'||typeof target!=='object')continue;
  for(const field of ['seeds','quarterfinals','semifinals','final','placement','consolation','finishes','champion','runnerUp','thirdPlace','regularSeasonWinner','seedBasis','sourceNote','sourceUrl','yahooArchive'])if(Object.hasOwn(source,field))target[field]=source[field];
 }
 return db;
}
// Same-origin preserves the Origin header on the logout form while suppressing
// referrers to Yahoo and other origins. no-referrer makes native form Origin null.
const privateHeaders={'Cache-Control':'private, no-store, max-age=0','Pragma':'no-cache','Referrer-Policy':'same-origin','X-Content-Type-Options':'nosniff'};
export function createHandler({env=process.env,fetcher=fetch,yahooFactory=createYahoo,historicalPatch=HISTORICAL_PATCH}={}){
 let settings,yahoo;
 function response(data,status=200,extra={}){return new Response(JSON.stringify(data),{status,headers:{...privateHeaders,'Content-Type':'application/json',...extra}})}
 function redirect(path,headers={}){return new Response(null,{status:303,headers:{...privateHeaders,Location:path,...headers}})}
 return async request=>{
  let action;
  try{
   settings=readSettings(env);const url=new URL(request.url);action=url.searchParams.get('action')||url.pathname.split('/').at(-1);
   if(action==='config')return response({enabled:settings.enabled});
   if(!settings.enabled)return response({error:'Yahoo sign-in is temporarily unavailable.'},503);
   if(!yahoo)yahoo=yahooFactory(settings,fetcher);
   if(url.origin!==settings.origin)return response({error:'Wrong origin'},400);
   const expected=action==='logout'?'POST':'GET';
   if(request.method!==expected)return response({error:'Method not allowed'},405,{Allow:expected});
   if(action==='login'){
    const {url,transaction}=await yahoo.begin();
    const headers=new Headers({...privateHeaders,Location:url});headers.append('Set-Cookie',setCookie(SESSION,'',0));headers.append('Set-Cookie',setCookie(TRANSACTION,await seal(transaction,settings.key,'oauth',600),600));return new Response(null,{status:303,headers});
   }
   if(action==='callback'){
    const clear={'Set-Cookie':setCookie(TRANSACTION,'',0)}, transaction=await unseal(cookie(request,TRANSACTION),settings.key,'oauth');
    // Reject callbacks not bound to this browser, including error callbacks and duplicate state.
    if(!transaction||url.searchParams.getAll('state').length!==1||url.searchParams.get('state')!==transaction.state)return redirect('/?login_error=invalid_session',clear);
    if(url.searchParams.has('error'))return redirect('/?login_error=cancelled',clear);
    try{
     const current=new URL(settings.redirect);current.search=url.search;
     const member=await yahoo.complete(current,transaction);
     if(!member)return redirect('/?login_error=not_member',clear);
     const headers=new Headers({...privateHeaders,Location:'/'});
     headers.append('Set-Cookie',setCookie(TRANSACTION,'',0));headers.append('Set-Cookie',setCookie(SESSION,await seal(member,settings.key,'member',3600),3600));
     return new Response(null,{status:303,headers});
    }catch{return redirect('/?login_error=verification_failed',clear)}
   }
   if(action==='logout'){
    if(request.headers.get('origin')!==settings.origin)return response({error:'Wrong origin'},403);
    const headers=new Headers({...privateHeaders,Location:'/'});headers.append('Set-Cookie',setCookie(SESSION,'',0));headers.append('Set-Cookie',setCookie(TRANSACTION,'',0));return new Response(null,{status:303,headers});
   }
   const member=await unseal(cookie(request,SESSION),settings.key,'member');
   if(!member?.subject||member.leagueKey!==settings.leagueKey)return response({error:'Sign in with Yahoo to view the league.'},401);
   if(action==='session')return response({authenticated:true,expiresAt:member.exp});
   if(action==='league'){
    const data=await fetcher(TRIAL_SNAPSHOT,{cache:'no-store',redirect:'error',signal:AbortSignal.timeout(10000)});
    if(!data.ok)throw new Error('Snapshot unavailable');
    const text=await data.text();if(text.length>6e6)throw new Error('Snapshot too large');
    const db=decryptTrialSnapshot(JSON.parse(text),settings.dataPrivateKey);
    if(db.hub?.leagueKey!==settings.leagueKey)throw new Error('Wrong season snapshot');
    // A rotated key or unavailable correction must never prevent league access.
    if(db.playoffs&&historicalPatch){try{applyHistoricalPlayoffPatch(db,decryptTrialEnvelope(historicalPatch,settings.dataPrivateKey));}catch{console.warn('Historical playoff details are temporarily unavailable.')}}
    // Recheck after a slow upstream fetch. Neither a full response nor a version
    // match can prolong the member's original one-hour authorization.
    if(member.exp*1000<=Date.now())return response({error:'Sign in with Yahoo to view the league.'},401);
    const version=createHash('sha256').update(text).digest('hex');
    const headers={'X-League-Version':version,'X-Session-Expires':String(member.exp)};
    if(request.headers.get('X-League-Version')===version)return new Response(null,{status:204,headers:{...privateHeaders,...headers}});
    return response(db,200,headers);
   }
   return response({error:'Not found'},404);
  }catch{return response({error:'Sign-in service is temporarily unavailable.'},503)}
 };
}
