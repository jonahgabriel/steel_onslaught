// Ratings and playback preferences never leave this viewer. Replays need no server.
function SteelLab(show,randomSeed){
 'use strict';
 const el=id=>document.getElementById('steel-'+id);
 const storeKey='steel.theme.trial.v1';
 const isSeed=n=>Number.isInteger(n)&&n>=0&&n<2**32;
 let pool=[], ratings={}, round=1, current=null, seed=null, last=null;
 let audio=null, enabled=false, lastStep=null, localOnly=false;
 const open=()=>!el('lab').hidden;

 function restore(){
  if(localOnly)return;
  try{
   const saved=JSON.parse(localStorage.getItem(storeKey));
   if(!saved||!Array.isArray(saved.pool)||saved.pool.length!==100||
      !saved.pool.every(isSeed)||new Set(saved.pool).size!==100||
      !Number.isSafeInteger(saved.round)||saved.round<1||!isSeed(saved.last))return;
   const ids=Object.keys(saved.ratings).map(Number);
   ratings=Object.fromEntries(SteelRatings.rank(ids,saved.ratings).map(n=>[n,saved.ratings[n]]));
   pool=saved.pool;round=saved.round;last=saved.last;
  }catch{} // Storage may be blocked in a standalone file.
 }
 function save(){
  try{localStorage.setItem(storeKey,JSON.stringify({round,pool,ratings,last}))}
  catch{localOnly=true;el('notice').textContent='Ratings are available in this tab until you reload.'}
 }
 function standings(){
  const ranked=SteelRatings.rank(Object.keys(ratings).map(Number),ratings);
  const rated=SteelRatings.rank(pool,ratings);
  el('round').textContent='Round '+round+' · '+rated.length+' of 100 rated';
  el('evolve').disabled=rated.length<2;
  el('hint').textContent=rated.length<2?
   'Rate at least two themes in this round to mix a new set. Your votes stay in this browser.':
   'The next 100 inherit two traits from your highest-rated themes this round. Previous ratings stay here.';
  const list=el('leaders');
  list.replaceChildren();
  for(const n of ranked){
   const li=document.createElement('li'), b=document.createElement('button');
   b.type='button';b.textContent=ratings[n]+' ★  '+SteelForge.generate(n).name+' · '+n;
   b.setAttribute('aria-pressed',String(n===seed));b.onclick=()=>show(n,true);
   li.append(b);list.append(li);
  }
 }
 function ballot(){
  const value=ratings[seed]||0;
  for(const b of el('stars').children){
   b.setAttribute('aria-pressed',String(+b.value===value));
   b.classList.toggle('filled',+b.value<=value);
  }
  el('table').textContent='Rankings · '+Object.keys(ratings).length;
  if(!el('scores').hidden)standings();
 }
 for(let i=1;i<=5;i++){
  const b=document.createElement('button');
  b.type='button';b.value=i;b.textContent='★';b.setAttribute('aria-label','Rate '+i+' out of 5');
  b.onclick=()=>{
   restore();
   ratings[seed]=i;last=seed;
   // A manually loaded seed joins the trial when rated, without losing earlier votes.
   if(!pool.includes(seed)){
    const free=pool.findLastIndex(n=>!ratings[n]);
    pool[free<0?pool.length-1:free]=seed;
    position();
   }
   ballot();save();
  };
  el('stars').append(b);
 }
 function position(){
  const i=pool.indexOf(seed);
  el('position').textContent=i<0?'Custom':(i+1)+' / '+pool.length;
 }
 function step(delta){
  const i=pool.indexOf(seed);
  const next=i<0?(delta>0?0:pool.length-1):(i+delta+pool.length)%pool.length;
  show(pool[next],true);
 }
 el('back').onclick=()=>step(-1);
 el('forward').onclick=()=>step(1);
 el('open').onclick=()=>show(current?seed:(last??randomSeed()),!open());
 el('table').onclick=()=>{
  const hide=!el('scores').hidden;
  el('scores').hidden=hide;
  el('table').setAttribute('aria-expanded',String(!hide));
  if(!hide)standings();
 };
 el('load').onsubmit=e=>{
  e.preventDefault();
  const n=Number(el('seed').value);
  if(!isSeed(n)){el('notice').textContent='Enter a visual seed from 0 to 4294967295.';return}
  show(n,true);
 };
 el('evolve').onclick=()=>{
  const before=round;
  restore();
  if(before!==round||SteelRatings.rank(pool,ratings).length<2){position();ballot();return}
  pool=SteelRatings.evolve(pool,ratings);round++;
  last=pool[0];save();
  show(pool[0],true);
  el('table').click();
  el('forward').focus({preventScroll:true});
 };
 function update(design,n,review){
  current=design;seed=n;
  el('lab').hidden=!review;
  el('open').setAttribute('aria-expanded',String(review));
  el('open').textContent=review?'Close lab':'Rate themes';
  if(!review){
   el('open').title=design?'Rate this seed with its original forged markers':'Open your generated theme trial';
   mute();return
  }
  el('open').title='Close the theme controls';
  if(!pool.length){
   restore();
   if(!pool.length){pool=SteelRatings.start(n);last=n;save()}
  }
  last=n;
  el('seed').value=n;
  el('name').textContent=design.name;
  el('features').textContent=[design.material,design.density,design.motion,design.sound].join(' · ');
  el('notice').textContent=localOnly?'Ratings are available in this tab until you reload.':'';
  position();ballot();
 }

 // Only a local click enables sound. Never infer events from hidden board state.
 function mute(){enabled=false;el('audio').textContent='Sound off';el('audio').setAttribute('aria-pressed','false')}
 function chime(scored){
  const timbre=current.sound, start=audio.currentTime;
  const gain=audio.createGain(),osc=audio.createOscillator();
  const duration=timbre==='bell'?.37:.16;
  osc.type=timbre==='reed'?'triangle':'sine';
  osc.frequency.value=(scored?1.5:1)*({reed:294,pluck:440,bell:660})[timbre];
  gain.gain.setValueAtTime(.0001,start);
  gain.gain.exponentialRampToValueAtTime(.045,start+.012);
  gain.gain.exponentialRampToValueAtTime(.0001,start+duration);
  osc.connect(gain).connect(audio.destination);osc.start(start);osc.stop(start+duration);
 }
 el('audio').onclick=async()=>{
  if(enabled){mute();return}
  try{
   audio??=new AudioContext();
   await audio.resume();
   if(!open())return;
   enabled=true;el('audio').textContent='Sound on';el('audio').setAttribute('aria-pressed','true');
   chime(false);
  }catch{mute();el('notice').textContent='This browser could not play sound.'}
 };
 function cue(key,scored){
  if(enabled&&current&&lastStep!==null&&key!==lastStep&&!document.hidden)chime(scored);
  lastStep=key;
 }
 window.addEventListener('storage',e=>{
  if(e.key!==storeKey||localOnly)return;
  restore();
  if(open()){position();ballot()}
 });
 restore();
 return {open,update,cue};
}
