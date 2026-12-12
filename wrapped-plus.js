// Draw each player's heraldic device twice, as a seal and a watermark.
const devices={
 gules:'M8 55 53 10m-15 0h15v15M10 18Q52 12 46 54L10 18Zm3 28-5-1 2 9 9 2-1-5',
 vert:'M13 53 48 18m-9-1 15-8-6 17M8 37 34 11M26 55l27-27M15 41l8 8m-14-2 8 8',
 azure:'M11 48h42M20 48V31m24 17V31M12 28h40L32 13 12 28Zm19 3v16M8 54h48M32 8v5',
 or:'M38 8 15 36h15l-4 20 23-30H34l4-18ZM9 20h11M6 26h8m31 17h10m-14 6h9'
};
const crest=(p,cls)=>`<svg class="${cls}" viewBox="0 0 64 64" aria-hidden="true"><path stroke="currentColor" stroke-width="3.6" fill="none" stroke-linejoin="round" stroke-linecap="round" d="${devices[C[p.name].colors]||devices.azure}"/></svg>`;
const fullDate=t=>new Date(t+'T12:00').toLocaleDateString('en-US',{month:'long',day:'numeric'});
const record=rows=>[rows.length,rows.filter(g=>g.win).length];
const modeButtons=modes=>modes.map(k=>`<button type="button" data-mode="${k}">${k}</button>`).join('');
function lobby(){
 const [games,wins]=D.squad.games;
 return S(`<div class="mast"><strong>Age of Empires IV · Ranked teams</strong><span>${fullDate(D.matches[0].date)} – ${fullDate(D.through)}</span></div>
 <h1>Squad Wrapped <em>${Y}</em></h1>
 <p>${games} games. ${wins} wins. ${N(D.squad.hours)} hours together.</p>
 <div class="pick">${P.map(p=>`<a class="${C[p.name].colors}" href="#${encodeURIComponent(p.name)}/1">
 <div>${crest(p,'mark')}${crest(p,'crest')}<b>${esc(p.name)}</b><small>${esc(C[p.name].title)}</small></div>
 <span class="record">${p.games[1]}W · ${p.games[0]-p.games[1]}L · ${pc(p.games)} <i aria-hidden="true">→</i></span></a>`).join('')}</div>
 <div class="season">
 <section><h2>The year in games</h2><div class="filters" id="modes" role="group" aria-label="Team size">${modeButtons(['All','2v2','3v3','4v4'])}</div>
 <p class="src"><span style="color:var(--a)">■ Wins</span> &nbsp; ■ Losses &nbsp; · &nbsp; Pick a month</p><div id="months" class="months" role="group" aria-label="Games by month"></div><div id="monthText" aria-live="polite"></div></section>
 <section><h2 id="lineTitle">Lineups</h2><div class="lineups" id="lineups"></div></section></div>
 ${D.film?filmReview():''}
 <footer><span class="src">Each game counts once, even when several teammates played. Player stories include saved replay stats.</span><a href="#chat">Open the chat archive →</a></footer>`);
}
function season(mode='All',month=null){
 const rows=D.matches.filter(g=>mode==='All'||g.mode===mode);
 const months=Array.from({length:12},(_,i)=>rows.filter(g=>+g.date.slice(5,7)===i+1));
 const counts=months.map(a=>a.length),peak=Math.max(...counts);
 if(month===null)month=counts.indexOf(peak);
 for(const b of $('#modes').children){
   b.setAttribute('aria-pressed',String(b.dataset.mode===mode));
   b.onclick=()=>season(b.dataset.mode);
 }
 const label=i=>new Date(+Y,i,1).toLocaleDateString('en-US',{month:'long'});
 $('#months').innerHTML=months.map((a,i)=>{
   const [g,w]=record(a);
   return `<button data-month="${i}" aria-pressed="${month===i}" ${!g?'disabled':''} aria-label="${label(i)}, ${w} wins and ${g-w} losses"><b>${g}</b><i style="height:${g?Math.max(4,Math.round(g/peak*86)):1}px"><span style="height:${g?100*w/g:0}%"></span></i>${label(i).slice(0,3)}</button>`;
 }).join('');
 for(const b of $('#months').children)b.onclick=()=>{season(mode,+b.dataset.month);$('#months').children[+b.dataset.month].focus({preventScroll:true})};
 if(!rows.length){$('#monthText').textContent='No games in this mode.';$('#lineups').replaceChildren();return}
 const a=months[month],[g,w]=record(a),longest=a.slice().sort((a,b)=>b.dur-a.dur)[0];
 $('#monthText').innerHTML=`<p><strong>${label(month)} · ${w}W / ${g-w}L</strong> · ${(a.reduce((n,g)=>n+g.dur,0)/3600).toFixed(1)} hours</p>
 <p class="src">Longest game that month · ${esc(longest.map)}, ${fullDate(longest.date)}. ${longest.win?'Won':'Lost'} in ${clk(longest.dur)}.</p>`;
 const groups=new Map;
 for(const g of rows){const k=g.names.join(' + ');if(!groups.has(k))groups.set(k,[]);groups.get(k).push(g)}
 const lines=Array.from(groups,([names,a])=>[names,...record(a)]).sort((a,b)=>b[1]-a[1]);
 $('#lineTitle').textContent=mode==='All'?'Most played lineups':mode+' lineups';
 $('#lineups').innerHTML=bars(lines.slice(0,5).map(([name,n,w],i)=>[name,`${w}W · ${n-w}L`,n,i>0]))+`<p class="src">Full season · ${rows.length} games. Bars show games played. Only regulars are named.</p>`;
}
function practice(p){
 const [key,title,drill]=C[p.name].practice||['vlost','Watch the villagers','Check which resource line gets hit first and plan a safe fallback.'];
 const [,win,loss]=p.detail.med[key], [nw,nl]=p.samples[key];
 if(win==null||loss==null)return '';
 const measure={vlost:'villagers lost per game',m10:'military score at 10:00',v15:'villagers at 15:00'}[key];
 return S(`<div class="kicker">Next season · ${esc(p.name)}</div><h2>${esc(title)}</h2><p>${esc(drill)}</p>`,
 `<p style="margin:0 0 20px">Median ${measure}</p>`+bars([[`${nw} wins`,N(win),win],[`${nl} losses`,N(loss),loss,true]])+src('Only games with this stat are included. Game length and opponents can affect the difference.'));
}
function rating(p){
 const modes=['2v2','3v3','4v4'].filter(k=>p.mmr[k].length>1);
 const active=modes.slice().sort((a,b)=>p.mmr[b].length-p.mmr[a].length)[0];
 return `<div class="filters" role="group" aria-label="Rating by team size" id="ratingModes">${modeButtons(modes)}</div><div id="rating" aria-live="polite" data-mode="${active}">${chart(p,active)}</div>`;
}
function enableRating(p){
 const target=$('#rating');
 const select=k=>{
   for(const b of $('#ratingModes').children){
     b.setAttribute('aria-pressed',String(k===b.dataset.mode));
     b.onclick=()=>select(b.dataset.mode);
   }
   target.dataset.mode=k;
   target.innerHTML=chart(p,k);
 };
 select(target.dataset.mode);
}
function searchChat(){
 const archive=$('.all'),toolbar=document.createElement('div');
 toolbar.innerHTML=`<div class="search"><input aria-label="Search chat by message or map" type="search" placeholder="Search messages or maps"><select aria-label="Player"><option value="">Everyone</option>${P.map(p=>`<option>${esc(p.name)}</option>`).join('')}</select></div><p role="status" class="src"></p>`;
 archive.before(toolbar);
 const term=toolbar.querySelector('input'),who=toolbar.querySelector('select');
 function filter(){
   const q=term.value.trim().toLowerCase();
   let lines=0,games=0;
   for(const section of archive.children){
     const match=section.querySelector('h3').textContent.toLowerCase().includes(q);
     let count=0;
     for(const line of section.querySelectorAll('p')){
       line.hidden=!!((who.value&&line.querySelector('b').textContent!==who.value)||(!match&&!line.textContent.toLowerCase().includes(q)));
       if(!line.hidden)count++;
     }
     section.hidden=!count;
     if(count)games++;
     lines+=count;
   }
   toolbar.querySelector('p').textContent=q||who.value?`${lines} matching messages in ${games} games`:'';
 }
 term.oninput=who.onchange=filter;
}

function filmReview(){
 const [first,second]=D.film;
 const result=g=>`${esc(g.map)} · ${g.win?'Win':'Loss'}`;
 return `<aside class="film"><div><div class="kicker">${fullDate(first.date)} · ${esc(join(first.names))} · Same opponents</div>
 <h2>${result(first)} <span aria-hidden="true">→</span> ${result(second)}</h2></div>
 <a class="b p" href="../aoe4-film/review/index.html">Watch the film review ↗</a></aside>`;
}
