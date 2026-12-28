/* Tournament layout for authenticated league snapshots. */
'use strict';
window.postseasonView = function postseasonView({db,esc,teamLine,hasScore}){
  const trophy=`<svg class="cup" aria-hidden="true" viewBox="0 0 32 32" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M8 4H24V10C24 17 20 21 16 21S8 17 8 10ZM8 7H3C3 13 5 16 10 16M24 7H29C29 13 27 16 22 16M16 21V26M11 28H21M13 26H19"/><path fill="currentColor" stroke="none" d="M16 7l1.4 3 3.2.4-2.4 2.2.7 3.3-2.9-1.6-2.9 1.6.7-3.3-2.4-2.2 3.2-.4Z"/></svg>`;
  const isFinal=g=>g?.status==='postevent'&&g.teams.every(t=>hasScore(t.points));
  const winner=g=>isFinal(g)?g.teams.find(t=>t.key&&t.key===g.winnerKey):null;
  const loser=g=>winner(g)?g.teams.find(t=>t.key!==g.winnerKey):null;
  const pair=(g,teams)=>teams.every(t=>t?.key&&g.teams.some(p=>p.key===t.key));
  const seedOf=(p,t)=>Number(p.seeds?.[t.key]??t.seed)||null;

  // Use this tree only for the confirmed six-team format. Trace actual
  // participants across rounds, including reseeding and placement games.
  function tournament(p,weeks){
    const start=Number(p.startWeek),end=Number(p.endWeek);
    if(Number(p.teamsCount)!==6||end!==start+2||p.verification?.status==='mismatch')return;
    const seeds=new Map(), members=new Map();
    const clubs=(db.hub?.teams||[]).filter(t=>p.seeds?.[t.key]);
    for(const [week,games] of [...weeks].reverse()){
      if(Number(week)<start||Number(week)>end||games.some(g=>g.teams?.length!==2))return;
      clubs.push(...games.flatMap(g=>g.teams));
    }
    for(const t of clubs){
      const n=seedOf(p,t);
      if(!t.key||!t.name||!Number.isInteger(n)||n<1||n>10)return;
      if(seeds.has(n)&&seeds.get(n).key!==t.key||members.has(t.key)&&members.get(t.key)!==n)return;
      seeds.set(n,{...t,seed:n});members.set(t.key,n);
    }
    if(seeds.size!==10)return;
    const team=n=>seeds.get(n), q=p.weeks[start]||[], s=p.weeks[start+1]||[], f=p.weeks[end]||[];
    // A missing game alone cannot establish a bye. Require the full next
    // round or the provider's explicit count, as well as both opening pairs.
    if(s.length!==5&&p.verification?.weeks?.[start]?.explicitByes!==6)return;
    if(q.length!==2||!q.every(g=>String(g.playoffs)==='1'&&g.isConsolation!==true))return;
    const quarters=[[4,5],[3,6]].map(ids=>q.find(g=>pair(g,ids.map(team))));
    if(quarters.some(g=>!g))return;
    const gamesFor=ids=>ids.map(n=>s.find(g=>g.teams.some(t=>t.key===team(n).key)));
    const semis=gamesFor([1,2]),cons=gamesFor([7,8]);
    const fifth=s.find(g=>pair(g,quarters.map(loser)));
    const complete=(data,slots)=>new Set(slots.filter(Boolean)).size===data.length&&slots.filter(Boolean).length===data.length;
    if(!complete(s,[...semis,fifth,...cons]))return;
    if(semis.some((g,i)=>g&&(g.isConsolation===true||!quarters.some(qf=>pair(g,[team(i+1),winner(qf)])))))return;
    if(cons.some(g=>g&&(g.isConsolation!==true||g.teams.some(t=>members.get(t.key)<7))))return;
    if(semis.some((g,i)=>g&&pair(g,[team(i+1),winner(quarters[1-i])])))quarters.reverse();
    const match=(games,side)=>f.find(g=>pair(g,games.map(side)));
    const final=match(semis,winner),third=match(semis,loser),seventh=match(cons,winner),ninth=match(cons,loser);
    if(!complete(f,[final,third,seventh,ninth]))return;
    return {start,end,team,quarters,semis,cons,fifth,third,final,seventh,ninth};
  }
  function gameCard(p,week,g,title,classes='',order){
    const teams=order||g.teams, win=winner(g);
    const state=isFinal(g)?'Final':g.status==='midevent'?'In progress':g.status==='preevent'?'Scheduled':'Awaiting scores';
    const line=t=>teamLine({name:t.name||'To be determined',rank:seedOf(p,t)},g.status==='preevent'&&Number(t.points)===0?null:t.points,{},!win?'':win.key===t.key?'is-winner':'is-loser');
    return `<article class="bracket-game ${classes}" data-week="${esc(week)}" data-team1="${esc(teams[0].key||'')}" data-team2="${esc(teams[1].key||'')}" data-winner="${esc(win?.key||'')}">
      <div class="bracket-game-head"><span>${esc(title)}</span><span class="game-status ${g.status==='midevent'?'in-play':''}">${state}</span></div>${teams.map(line).join('')}</article>`;
  }
  function round(week,title,body,classes=''){
    return `<div class="round ${classes}" data-week="${esc(week)}"><h4>${esc(title)} <span>Week ${esc(week)}</span></h4><div class="round-games">${body}</div></div>`;
  }
  function section(id,name,note,content,extra='',rich=false){
    return `<section id="${id}" class="bracket-section tournament ${rich?'full-tree':''}" tabindex="-1" aria-labelledby="${id}Heading">
      <div class="bracket-section-head"><h3 id="${id}Heading">${id==='championship'?trophy:''}${name}</h3><p>${note}</p></div>
      <div class="bracket-viewport"><div class="bracket yahoo-rounds"><svg class="bracket-links" aria-hidden="true" focusable="false"></svg>${content}</div></div>${extra}</section>`;
  }
  function fullTree(p,tree,isCons){
    const {start,end,quarters,team}=tree, semis=isCons?tree.cons:tree.semis;
    const id=isCons?'consolation':'championship', final=isCons?tree.seventh:tree.final, title=isCons?'7th place':'League title';
    const bye=t=>`<div class="bye-team" data-team1="${esc(t.key)}" data-winner="${esc(t.key)}"><span class="seed" aria-label="Seed ${t.seed}">${t.seed}</span><span>${esc(t.name)}</span><b>Bye</b></div>`;
    const sorted=(g,first)=>g.teams.slice().sort((a,b)=>first?Number(b.key===first.key)-Number(a.key===first.key):seedOf(p,a)-seedOf(p,b));
    const opening=isCons?[0,1].map(i=>{
      const clubs=semis[i]?sorted(semis[i],team(i?9:7)):(i?[team(9),team(8)]:[team(7),team(10)]);
      return `<div class="feed-pair">${clubs.map(bye).join('')}</div>`;
    }):quarters.map((g,i)=>{
      const card=gameCard(p,start,g,`Quarterfinal ${i+1}`,'',sorted(g));
      return `<div class="feed-pair">${i?card+bye(team(2)):bye(team(1))+card}</div>`;
    });
    const upcoming=(label,players,prompt,classes='',week=end)=>{
      const body=players.map((t,i)=>t?teamLine({name:t.name,rank:seedOf(p,t)}):`<div class="pending-team">${esc(prompt[i])}</div>`).join('');
      return `<article class="bracket-game future-game ${classes}" data-week="${week}"><div class="bracket-game-head"><span>${esc(label)}</span><span class="game-status">Pending</span></div>${body}</article>`;
    };
    const mids=semis.map((g,i)=>{
      const name=`Semifinal ${i+1}`;
      if(g)return gameCard(p,start+1,g,name,'',sorted(g,isCons?team(i?9:7):i?winner(quarters[i]):team(1)));
      return upcoming(name,[null,null],['Awaiting Yahoo pairing','Opponent to be confirmed'],'',start+1);
    });
    const finals=final?gameCard(p,end,final,title,'',sorted(final,winner(semis[0]))):
      upcoming(title,semis.map(winner),['Winner of semifinal 1','Winner of semifinal 2']);
    function placement(g,week,label,sources,origin){
      const name=`${label} place · Week ${week}`;
      return g?gameCard(p,week,g,name,'placement-game',sorted(g)):
        upcoming(name,sources.map(loser),sources.map((_,i)=>`Loser of ${origin} ${i+1}`),'placement-game',week);
    }
    const places=isCons?placement(tree.ninth,end,'9th',semis,'semifinal'):
      placement(tree.fifth,start+1,'5th',quarters,'quarterfinal')+placement(tree.third,end,'3rd',semis,'semifinal');
    const content=round(start,isCons?'First-round byes':'Quarterfinals',opening.join(''),'opening')+
      round(start+1,'Semifinals',mids.join(''),'semis')+round(end,isCons?'Consolation final':'Championship',finals,'round-final');
    return section(id,isCons?'Consolation bracket':'Championship bracket',isCons?'Seeds 7–10 · Playing for 7th':'Seeds 1–6 · Top two earn a bye',content,
      `<div class="places"><h4>Placement games</h4>${places}</div>`,true);
  }

  // Partial feeds, archives and other league formats retain every reported game.
  function reported(p,weeks){
    const groups=[['championship','Championship bracket'],['consolation','Consolation bracket'],['additional','Other postseason matchups']];
    return groups.map(([id,title],i)=>{
      const body=[...weeks].reverse().map(([week,games])=>{
        const rows=games.filter(g=>g.teams?.length===2&&(g.isConsolation===true?1:String(g.playoffs)==='1'?0:2)===i);
        return rows.length?round(week,'Matchups',rows.map((g,n)=>gameCard(p,week,g,`Game ${n+1}`)).join('')):'';
      }).join('');
      return body?section(id,title,'Yahoo matchups',body):'';
    }).join('');
  }
  function render(p,weeks,archived){
    const tree=tournament(p,weeks);
    const body=tree?fullTree(p,tree,false)+fullTree(p,tree,true):reported(p,weeks);
    const current=weeks.find(([,gs])=>gs.some(g=>g.status==='midevent'))||weeks[0];
    const live=current[1].some(g=>g.status==='midevent');
    const section=db.hub?.sections?.playoffs;
    const updated=Date.parse(section?.updatedAt||'');
    const stale=!archived&&(section?.status==='stale'||Number.isFinite(updated)&&Date.now()-updated>3*3600000);
    const stamp=!archived&&Number.isFinite(updated)?' · '+new Date(updated).toLocaleString('en-US',{month:'short',day:'numeric',hour:'numeric',minute:'2-digit',timeZone:'America/New_York'})+' ET':'';
    const note=stale?'Saved Yahoo snapshot · Scores may be delayed':p.verification?.status==='mismatch'?'Yahoo feeds disagree · Check results on Yahoo':
      live?`Week ${esc(current[0])} in progress · Scores can change`:'Yahoo postseason scores';
    const links=['championship','consolation'].filter(id=>body.includes(`id="${id}"`)).map(id=>`<button type="button" data-jump="${id}">${id==='championship'?'Championship':'Consolation'} ↓</button>`).join('');
    return `<div class="playoff-tools"><h3 class="sr-only" id="playoffGamesTitle">Yahoo postseason-week matchups</h3><div>${links}</div><span class="${stale?'delayed':live?'in-play':''}">${note}${esc(stamp)}</span></div>${body}`;
  }
  function seedList(p,weeks){
    const tree=tournament(p,weeks);
    if(!tree)return '';
    const finishes=new Map();
    [tree.final,tree.third,tree.fifth,tree.seventh,tree.ninth].forEach((game,i)=>{
      if(!winner(game)||!loser(game))return;
      finishes.set(winner(game).key,2*i+1);
      finishes.set(loser(game).key,2*i+2);
    });
    const rows=Array.from({length:10},(_,i)=>tree.team(i+1)).map(t=>{
      const place=finishes.get(t.key);
      const result=place?`${place}${['st','nd','rd'][place-1]||'th'}`:'—';
      return `<tr><td>${t.seed}</td><th scope="row">${esc(t.name)}</th><td>${t.seed<=6?'Championship':'Consolation'}</td><td>${result}</td></tr>`;
    });
    return `<section class="playoff-race seed-list"><h3>Playoff seeds &amp; finishes</h3><p class="hub-sub">Yahoo’s playoff order. Finishes appear when each placement is decided.</p><table><thead><tr><th>Seed</th><th>Team</th><th>Bracket</th><th>Finish</th></tr></thead><tbody>${rows.join('')}</tbody></table></section>`;
  }
  function wire(){
    const root=document.getElementById('playoffBracket');
    function jump(id){
      const target=root.querySelector('#'+id);
      if(target){target.focus({preventScroll:true});target.scrollIntoView({block:'start'})}
    }
    root.addEventListener('click',event=>{
      const btn=event.target.closest('[data-jump]');
      if(btn)jump(btn.dataset.jump);
    });
    const p=db.hub?.playoffs, weeks=Object.entries(p?.weeks||{}).filter(([,gs])=>Array.isArray(gs)&&gs.length).sort((a,b)=>b[0]-a[0]);
    if(!weeks.length)return;
    const tree=tournament(p,weeks);
    const [week,games]=weeks.find(([,gs])=>gs.some(g=>g.status==='midevent'))||weeks[0];
    const stage=tree?['Quarterfinals','Semifinals','Finals'][week-tree.start]:'Playoffs';
    const state=games.some(g=>g.status==='midevent')?'in progress':games.every(isFinal)?'complete':'scheduled';
    const options=[['championship','Championship'],['consolation','Consolation']].filter(([id])=>root.querySelector('#'+id));
    if(!options.length)return;
    const home=document.getElementById('hubHome');
    home.querySelector('.overview-grid').insertAdjacentHTML('beforebegin',`<section class="playoff-feature">
      ${trophy}<div><span>Playoffs · Week ${esc(week)} ${db.hub?.sections?.playoffs?.status==='stale'?'· Saved snapshot':state}</span>
      <h3>${esc(stage)}</h3></div><div class="feature-links">${options.map(([id,title])=>`<button type="button" data-open-playoffs="${id}">${title} <span aria-hidden="true">→</span></button>`).join('')}</div></section>`);
    home.querySelectorAll('[data-open-playoffs]').forEach(btn=>btn.onclick=()=>{
      document.querySelector('.nav-btn[data-view=playoffs]').click();
      document.querySelector('#playoffYears button').click();
      jump(btn.dataset.openPlayoffs);
    });
  }
  return {render,wire,seedList};
};
