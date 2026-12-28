/* Keep membership checks server-side. Only view choices survive a snapshot change. */
window.startLeagueSession = function(render,requestLeague){
  'use strict';
  const $=id=>document.getElementById(id);
  const blankMain=document.querySelector('main').cloneNode(true);
  const interval=15*60*1000;
  const options=()=>({credentials:'same-origin',cache:'no-store',signal:AbortSignal.timeout(18000)});
  const loginErrors={
    not_member:'This Yahoo account is not a member of Siler City. Try the account you use for the league.',
    cancelled:'Sign-in was cancelled. You can try again.',
    invalid_session:'Your sign-in expired. Please try again.',
    verification_failed:'We could not verify your league membership. Please try again.'
  };
  const loginError=new URLSearchParams(location.search).get('login_error');
  if(loginError)history.replaceState(null,'',location.pathname);
  let version='',expires=0,expiryTimer,refreshTimer,checked=0,view,loading=false,checking=false,generation=0;
  const timeoutMessage='Your session expired. Sign in with Yahoo to continue.';
  const retryMessage='We could not load the league. Check your connection and retry.';
  const notice=message=>{if($('refreshStatus'))$('refreshStatus').textContent=message};

  function clearView(){
    view?.abort();
    view=null;
    $('playerDialog').close();
    $('playerDialogBody').replaceChildren();
    document.querySelector('main').replaceWith(blankMain.cloneNode(true));
    document.querySelectorAll('.nav-btn').forEach(button=>button.onclick=null);
    delete window.openStandingsBreakdown;
  }
  function lock(message,allowLogin=true,retry=false){
    generation++;
    clearTimeout(expiryTimer);
    clearTimeout(refreshTimer);
    version='';expires=0;
    document.body.classList.add('locked');
    clearView();
    $('unlockPanel').hidden=false;
    $('loginStatus').textContent=message;
    $('yahooLogin').hidden=!allowLogin;
    $('retryLeague').hidden=!retry;
    $('logoutOnError').hidden=!retry||allowLogin;
  }
  function setExpiry(seconds){
    clearTimeout(expiryTimer);
    expires=Number(seconds)*1000;
    // Earlier server builds may omit the timestamp. Do not extend it on a refresh.
    if(!expires)expires=legacyExpiry;
    if(expires<=Date.now()){lock(timeoutMessage);return false}
    expiryTimer=setTimeout(()=>lock(timeoutMessage),expires-Date.now());
    return true;
  }
  function signOut(){
    lock('Signing out…',false);
    try{localStorage.setItem('scfl-logout',String(Date.now()))}catch{}
    const form=document.createElement('form');
    form.method='POST';form.action='/api/auth/logout';
    document.body.appendChild(form);form.submit();
  }
  window.addEventListener('storage',event=>{
    if(event.key==='scfl-logout')lock('Signed out in another tab.');
  });
  window.addEventListener('pagehide',event=>{if(event.persisted)lock('Checking league access…',false)});
  window.addEventListener('pageshow',event=>{if(event.persisted)location.reload()});
  $('lockLeague').onclick=signOut;
  $('logoutOnError').onclick=signOut;
  $('retryLeague').onclick=()=>refresh(true);
  document.addEventListener('click',event=>{if(event.target.closest('#refreshLeague'))refresh(true)});

  function rememberView(){
    const active=document.querySelector('.nav-btn.active');
    const filters=[...document.querySelectorAll('main select,main input[type=search]')].map(el=>[el.id,el.value]);
    const choices=[...document.querySelectorAll('main button[aria-pressed=true]')].map(el=>[el.parentElement.id,el.dataset.year,el.dataset.week]).filter(([id,year,week])=>id&&(year||week));
    const team=document.querySelector('#teamDirectory [aria-pressed=true]')?.dataset.selectTeam;
    const top=scrollY,focus=document.activeElement?.id;
    return ()=>{
      for(const [id,value] of filters){
        const el=$(id);
        if(!el||el.value===value||(el.options&&![...el.options].some(opt=>opt.value===value)))continue;
        el.value=value;
        el.dispatchEvent(new Event(el.options?'change':'input'));
      }
      for(const [id,year,week] of choices){
        [...$(id).querySelectorAll('button')].find(b=>b.dataset.year===year&&b.dataset.week===week)?.click();
      }
      if(team)[...document.querySelectorAll('[data-select-team]')].find(b=>b.dataset.selectTeam===team)?.click();
      active?.click();
      if(focus)$(focus)?.focus({preventScroll:true});
      window.scrollTo({top,behavior:'instant'});
    };
  }
  const legacyExpiry=Date.now()+3600000;
  function poll(){
    if(view&&!document.hidden&&!$('playerDialog').open)refresh();
  }
  $('playerDialog').addEventListener('close',()=>{
    if(Date.now()-checked>=interval)poll();
  });
  async function refresh(manual=false){
    if(loading)return;
    loading=true;
    const attempt=generation;
    if(!view){$('loginStatus').textContent='Checking league access…';$('retryLeague').hidden=true}
    if($('refreshLeague'))$('refreshLeague').disabled=true;
    if(manual)notice('Checking for updates…');
    try{
      const result=await requestLeague({...options(),headers:version?{'X-League-Version':version}:{}});
      if(attempt!==generation)return;
      if(!result.ok){
        if(result.status===401&&view){lock(timeoutMessage);return}
        if(view)throw Error('Update unavailable');
        const config=await fetch('/api/config',options()).then(r=>r.ok?r.json():{enabled:false});
        if(attempt!==generation)return;
        if(!config.enabled)return lock('Yahoo sign-in is temporarily unavailable. Please try again.',false,true);
        if(result.status===401)return lock(Object.hasOwn(loginErrors,loginError)?loginErrors[loginError]:'');
        return lock('The league data is temporarily unavailable. Please try again.',false,true);
      }
      if(!setExpiry(result.headers.get('X-Session-Expires')))return;
      checked=Date.now();
      const next=result.headers.get('X-League-Version')||'';
      if(view&&version&&next===version){
        notice(manual?'No new updates.':'');
        return;
      }
      const db=await result.json();
      if(attempt!==generation)return;
      if(!db?.seasons||!Array.isArray(db.currentStandings))throw Error('Incomplete response');
      const restore=view?rememberView():null;
      if(view)clearView();
      const current=new AbortController();
      try{
        render(db,current.signal);
        view=current;
        version=next;
        $('unlockPanel').hidden=true;
        document.body.classList.remove('locked');
        restore?.();
        if(manual)notice('League updated.');
      }catch{
        current.abort();
        lock(retryMessage,false,true);
      }
    }catch{
      if(attempt!==generation)return;
      if(view)notice('Update failed. Showing saved results. Retry with Refresh.');
      else lock(retryMessage,false,true);
    }finally{
      loading=false;
      clearTimeout(refreshTimer);
      if(view)refreshTimer=setTimeout(poll,interval);
      if($('refreshLeague'))$('refreshLeague').disabled=false;
    }
  }
  async function resume(){
    if(document.hidden||!view||checking)return;
    if(Date.now()>=expires)return lock(timeoutMessage);
    const attempt=generation;
    checking=true;
    try{
      const response=await fetch('/api/auth/session',options());
      const session=response.ok?await response.json():null;
      if(attempt!==generation)return;
      if(response.status===401)return lock(timeoutMessage);
      if(!session?.authenticated||!session.expiresAt)throw Error('Session unavailable');
      if(setExpiry(session.expiresAt)&&Date.now()-checked>=interval)poll();
    }catch{
      if(attempt===generation)lock('We could not confirm your sign-in. Please retry.',false,true);
    }finally{checking=false}
  }
  window.addEventListener('focus',resume);
  document.addEventListener('visibilitychange',resume);
  refresh();
};
