(() => {
  "use strict";
  const el = id => document.getElementById(id);
  const recorded = location.pathname === "/squad-replay";
  const make = (tag, text) => {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    return node;
  };
  const title = value => value.charAt(0).toUpperCase() + value.slice(1);
  const actor = id => title(id.replace("-", " "));
  const cell = point => "(" + point.join(", ") + ")";
  const team = id => id.split("-")[0];
  const teams = ["red","blue"];
  const signedTier = tier => tier < 0 ? "−"+Math.abs(tier) : "+"+tier;
  const colors = {red:"#ff8a69", blue:"#84d4ef"};
  const reasons = {
    elimination:"Only one squad had a surviving tank.",
    enemy_relay:"The winning squad reached the enemy-relay score target.",
    simultaneous_relay_target:"Both squads reached the relay score target in the same round.",
    mutual_destruction:"All tanks were destroyed with the scores level.",
    mutual_destruction_points:"All tanks were destroyed. Relay points decided the battle.",
    round_limit_points:"Relay points decided the battle at the round limit.",
    round_limit_hull:"Remaining hull decided the battle at the round limit.",
    round_limit_tie:"Points and hull were tied at the round limit."
  };
  const stops = {occupied:"the cell was occupied", swap:"the tanks tried to swap cells", same_destination:"several tanks claimed the cell"};
  const canvas = el("squad-board"), ctx = canvas.getContext("2d");
  const base = document.createElement("canvas");
  const reduced = window.matchMedia("(prefers-reduced-motion: reduce)");
  let battle = null, index = 0, progress = 1, running = false, playing = false;
  let pending = null;
  let lastTime = null, frameId = 0, phaseKey = "", floorKey = "";
  let layout = null;
  const flowRoot=el("round-flow"), flowButton=el("flow-toggle");
  const stages={orders:"Orders",move:"Movement",fire:"Fire",score:"Outcome"};
  let flow=null, pinned=null;

  function record() { return index ? battle.rounds[index - 1] : null; }
  function before() { return index < 2 ? battle.initial : battle.rounds[index - 2].state; }
  // A rejected move can have a step even if nobody travelled that far.
  function lastStep(round) {
    return Math.max(0,...round.events.map(event=>event.step || 0));
  }
  function travelledSteps(round) {
    return Math.max(1,...Object.values(round.paths).map(path=>path.length));
  }
  function cursor() {
    const round=record();
    if(!round) return {phase:"orders",step:0,distance:0};
    if(pinned) return pinned;
    if(flowRoot.hidden) {
      // Keep the ordinary replay's continuous movement and phase timing.
      return {phase:progress<.60?"move":progress<.82?"fire":"score",
        step:0,distance:Math.min(1,progress/.60)*travelledSteps(round)};
    }
    const n=lastStep(round);
    if(progress>=.82) return {phase:"score",step:0,distance:n};
    if(progress>=.60 && round.events.some(e=>e.kind==="shot")) return {phase:"fire",step:0,distance:n};
    // Give the last movement its own beat before shots, including in reduced motion.
    const step=Math.min(n,Math.floor(progress/.60*(n+1)));
    return {phase:step?"move":"orders",step,distance:step};
  }
  function followFlow(round,phase,step) {
    if(!battle || flowRoot.hidden) return;
    stop();
    index=round;
    const n=index ? lastStep(record()) : 0;
    pinned={phase,step,distance:phase==="orders"?0:phase==="move"?step:n};
    progress=!index || phase==="score" ? 1 : phase==="fire" ? .60 : step/(n+1)*.60;
    showHud(false);
    draw();
  }
  function setFlow(open) {
    flowButton.setAttribute("aria-expanded",String(open));
    flowRoot.hidden=!open;
    el("map-key").classList.toggle("with-flow",open);
    if(open) flow ??= window.SquadFlow.mount(flowRoot,battle,followFlow);
    else flow?.stop();
    phaseKey="";
  }
  function resetFlow() {
    flow?.destroy();
    flow=null; pinned=null;
    setFlow(false);
  }
  function center([x,y]) { return [layout.pad + (x + .5) * layout.unit, layout.pad + (y + .5) * layout.unit]; }
  function line(layer, points, ink, width, dash = []) {
    if (points.length < 2) return;
    layer.save();
    layer.beginPath(); layer.strokeStyle = ink; layer.lineWidth = width;
    layer.lineJoin = "round"; layer.lineCap = "round"; layer.setLineDash(dash);
    points.forEach(([x,y],i) => i ? layer.lineTo(x,y) : layer.moveTo(x,y));
    layer.stroke(); layer.restore();
  }
  function resize() {
    if (!battle || !ctx) return;
    const viewport = el("map-scroll");
    const fit = Math.min(viewport.clientWidth, Math.round(innerHeight * .65));
    if (!fit) return;
    const side = Math.round(fit * Number(el("zoom").value));
    viewport.style.height = fit + "px"; canvas.style.width = side + "px"; canvas.style.height = side + "px";
    const dpr = Math.min(window.devicePixelRatio || 1,2);
    const pixels = Math.round(side * dpr);
    if (canvas.width !== pixels || canvas.height !== pixels) { canvas.width = pixels; canvas.height = pixels; }
    const pad = side < 500 ? 19 : 24;
    layout = {side,dpr,pad,unit:(side - 2*pad)/battle.board.size};
    draw();
  }
  function drawFloor() {
    const {side,dpr,pad,unit:u} = layout, board = battle.board;
    const key = [side,dpr,board.size].join("/");
    if (key === floorKey) return;
    floorKey = key;
    base.width = canvas.width; base.height = canvas.height;
    const g = base.getContext("2d");
    g.setTransform(dpr,0,0,dpr,0,0);
    g.fillStyle = "#18262a"; g.fillRect(0,0,side,side);
    g.fillStyle = "#26363a"; g.fillRect(pad,pad,side-2*pad,side-2*pad);
    const n = board.size, major = n > 42 ? 10 : 5;
    for (let i = 0; i <= n; i++) {
      const p = pad+i*u, ink = i % major === 0 ? "#536267" : "#38484c";
      line(g,[[p,pad],[p,side-pad]],ink,.65);
      line(g,[[pad,p],[side-pad,p]],ink,.65);
    }
    g.font = "10px ui-monospace, monospace"; g.fillStyle = "#c3cfcc";
    for (let i = 0; i < n; i++) {
      if (i % major !== 0 && i !== n - 1) continue;
      if (i !== n - 1 && i > 0 && (n-1-i)*u < 17) continue;
      const p = pad+(i+.5)*u;
      g.textAlign = "center"; g.fillText(String(i),p,pad-5);
      g.textAlign = "right"; g.fillText(String(i),pad-3,p+3);
    }
    for (const point of board.walls) {
      const [cx,cy] = center(point), x=cx-u/2, y=cy-u/2, gap=Math.min(1,u*.07);
      g.fillStyle = "#77858a"; g.fillRect(x+gap,y+gap,u-2*gap,u-2*gap);
      line(g,[[x+2*gap,y+u-2*gap],[x+2*gap,y+2*gap],[x+u-2*gap,y+2*gap]],"#aeb6b4",gap);
    }
    for (const zone of ["west","east"]) {
      for (const point of board[zone]) {
        const [cx,cy] = center(point);
        g.fillStyle = "#a8853b"; g.fillRect(cx-u/2+.5,cy-u/2+.5,u-1,u-1);
        g.strokeStyle = "#f7d46e"; g.lineWidth = Math.max(1,u*.065);
        g.strokeRect(cx-u*.42,cy-u*.42,u*.84,u*.84);
        if (u > 12) {
          g.fillStyle="#ffebad"; g.font="bold "+Math.round(u*.48)+"px ui-monospace,monospace";
          g.textAlign="center"; g.fillText(zone[0].toUpperCase(),cx,cy+u*.16);
        }
      }
    }
  }
  function positionAlong(path, steps) {
    const t = Math.min(path.length-1,steps), i = Math.floor(t);
    const next = path[Math.min(i+1,path.length-1)];
    const frac = reduced.matches ? 0 : t-i;
    return path[i].map((coord,axis) => coord + (next[axis]-coord)*frac);
  }
  function drawTank(id, point, hull) {
    const [x,y] = center(point), u=layout.unit, radius=Math.max(2,u*.38), ink=colors[team(id)];
    if (!hull) {
      line(ctx,[[x-radius,y-radius],[x+radius,y+radius]],ink,1.5);
      line(ctx,[[x-radius,y+radius],[x+radius,y-radius]],ink,1.5); return;
    }
    ctx.fillStyle = ink; ctx.strokeStyle = "#142022"; ctx.lineWidth = Math.max(1,u*.08);
    ctx.beginPath();
    if (id.endsWith("-1")) ctx.rect(x-radius,y-radius,radius*2,radius*2);
    else { ctx.moveTo(x,y-radius*1.24); ctx.lineTo(x+radius*1.24,y); ctx.lineTo(x,y+radius*1.24); ctx.lineTo(x-radius*1.24,y); ctx.closePath(); }
    ctx.fill(); ctx.stroke();
    const label = id[0].toUpperCase()+id.slice(-1);
    if (u > 22) {
      ctx.fillStyle="#182428"; ctx.font="bold "+Math.round(u*.38)+"px ui-monospace,monospace";
      ctx.textAlign="center"; ctx.fillText(label,x,y+u*.13);
    } else {
      const sign = team(id) === "red" ? -1 : 1;
      const labelX = Math.max(15,Math.min(layout.side-15,x+sign*13));
      const labelY = Math.max(13,Math.min(layout.side-6,y+(id.endsWith("-1")?-11:12)));
      ctx.font="bold 10px ui-monospace,monospace"; ctx.textAlign="center";
      ctx.strokeStyle="#142124"; ctx.lineWidth=3; ctx.strokeText(label,labelX,labelY);
      ctx.fillStyle=ink; ctx.fillText(label,labelX,labelY);
    }
  }
  function draw() {
    if (!layout || !battle || !ctx) return;
    drawFloor();
    const {side,dpr,unit:u} = layout;
    ctx.setTransform(dpr,0,0,dpr,0,0);
    ctx.drawImage(base,0,0,side,side);
    const start=before(), round=record(), tankIds=Object.keys(start.tanks);
    const end=round?.state ?? start;
    const {phase,distance:steps}=cursor(), points={};
    const planned=phase==="orders" || (phase==="move" && (!flowRoot.hidden || pinned));
    for(const id of tankIds) {
      const path=[start.tanks[id].position,...(round?.paths[id] || [])];
      points[id]=positionAlong(path,steps);
      const traced=[...path.slice(0,Math.min(path.length,Math.floor(steps)+1)),points[id]];
      const preview=planned ? [path[0],...(round?.orders[id]?.path || [])] : path;
      if (preview.length>1) {
        line(ctx,preview.map(center),colors[team(id)]+(planned?"aa":"66"),Math.max(1,u*.10),[3,4]);
        line(ctx,traced.map(center),colors[team(id)],Math.max(1.4,u*.13));
      }
    }
    if(round && (phase==="fire" || phase==="score")) {
      for (const event of round.events) {
        if(event.kind!=="shot" || !event.cell || event.reason==="out_of_range") continue;
        const a=center(end.tanks[event.tank_id].position), b=center(event.cell);
        const bright=phase==="fire";
        line(ctx,[a,b],bright?"#ffe29b":"#d1b573b0",bright?Math.max(2,u*.12):1.2,[4,3]);
        if(event.reason==="wall") {
          const k=Math.max(3,u*.25);
          line(ctx,[[b[0]-k,b[1]-k],[b[0]+k,b[1]+k]],"#ffdc8e",2);
          line(ctx,[[b[0]-k,b[1]+k],[b[0]+k,b[1]-k]],"#ffdc8e",2);
        }
      }
    }
    const damaged=phase==="score" || (phase==="fire" && (!flowRoot.hidden || pinned));
    for (const id of tankIds) drawTank(id,points[id],(damaged ? end : start).tanks[id].hull);
  }
  function eventText(event) {
    const who = event.tank_id ? actor(event.tank_id) : "";
    if(event.kind === "stop") return who+" stopped because "+(stops[event.reason] || event.reason.replaceAll("_"," "))+".";
    if(event.kind === "shot") {
      const target = actor(event.target);
      if(event.reason==="hit") return who+" hit "+target+" for "+event.amount+" hull.";
      if(event.reason==="wall") return "Cover at "+cell(event.cell)+" blocked "+who+"’s shot at "+target+".";
      return target+" was outside "+who+"’s weapon range.";
    }
    if(event.kind === "destroyed") return who+" was destroyed at "+cell(event.cell)+".";
    if(event.kind === "score") return title(event.team)+" controlled the enemy relay and gained "+event.amount+" point.";
    if(event.kind === "contested") return title(event.team)+" contested the enemy relay with a defender still inside.";
    return null;
  }
  function showFeed(round, start, stage, step) {
    const feed=el("feed");
    if(!round) {
      el("feed-title").textContent="Deployment";
      feed.textContent="Use Play to watch the simultaneous routes, or Next round to inspect a resolved turn.";
      return;
    }
    el("feed-title").textContent="Round "+round.number+" · "+stage+(step?" · Step "+step:"");
    const ordered=stage==="Orders" || stage==="Movement";
    const list=make("ul"), details=make("details"), routes=make("ul");
    for(const [id,order] of Object.entries(round.orders)) {
      const from=start.tanks[id].position, path=round.paths[id] || [];
      const visiblePath=ordered ? order.path : path;
      const route=[from,...visiblePath].map(cell).join(" → ");
      const action=order.action==="Attack" ? "attack "+actor(order.target) : "hold fire";
      routes.append(make("li",actor(id)+" · "+route+" · "+action));
    }
    details.append(make("summary",ordered?"Ordered routes":"Resolved routes"),routes);
    for(const event of round.events) {
      if(stage==="Orders" || (stage==="Movement" && (event.kind!=="stop" || event.step>step))) continue;
      if(stage==="Fire" && !["shot","stop"].includes(event.kind)) continue;
      const text=eventText(event);
      if(text) list.append(make("li",text));
    }
    if(!list.children.length) {
      const steps=Object.values(round.paths).reduce((n,path)=>n+path.length,0);
      list.append(make("li",stage==="Orders" ? "Both squads locked their routes. Dashed lines show intended moves." :
        stage==="Movement" ? "Both squads are resolving their orders." :
        stage==="Fire" ? "No tank fired this round." : steps+" completed steps across the squads. No hits or relay points."));
    }
    feed.replaceChildren(list,details);
  }
  function showHud(syncFlow=true) {
    if(!battle) return;
    const {phase,step}=cursor(), start=before(), round=record();
    const stage=round ? stages[phase] : "Deployment";
    const state=round && stage==="Outcome" ? round.state : start;
    el("round-label").textContent=index ? "Round "+round.number : "Deployment";
    el("timeline").value=String(index);
    el("prev").disabled=index===0; el("next").disabled=index===battle.rounds.length;
    el("play").textContent=playing ? "Pause" : index===battle.rounds.length && progress===1 ? "Replay" : "Play";
    const key=index+"/"+stage+"/"+step;
    if(key===phaseKey) return;
    phaseKey=key;
    if(syncFlow && !flowRoot.hidden) flow.show(index,phase,step);
    const label=title(stage)+(step?" step "+step:"");
    canvas.setAttribute("aria-label",battle.board.size+" by "+battle.board.size+" cell Freight Exchange map. "+el("round-label").textContent+". "+label+". Positions and routes are listed below.");
    el("score").textContent="Red "+state.scores.red+" · Blue "+state.scores.blue;
    const rows=["red-1","red-2","blue-1","blue-2"].map(id=>{
      const fire=stage==="Fire", row=make("div");
      const tank=fire && (!flowRoot.hidden || pinned) ? round.state.tanks[id] : state.tanks[id];
      const path=round?.paths[id] || [];
      const pos=fire ? round.state.tanks[id].position : path[Math.min(step,path.length)-1] ?? tank.position;
      row.className="squad-tank"; row.dataset.id=id; row.dataset.team=team(id);
      row.append(make("h3",actor(id)+" · "+title(tank.loadout)),make("p",cell(pos)+" · "+(tank.hull ? tank.hull+" hull" : "Destroyed")));
      const stats=battle.effectiveStats?.[id];
      if(stats) {
        const caps=make("p"); caps.className="squad-caps";
        caps.append(make("span",stats.max_steps+" steps"),make("span",stats.attack_cost+" pressure/shot"),make("span",stats.max_hull+" max hull"));
        row.append(caps);
      }
      return row;
    });
    el("roster").replaceChildren(...rows);
    showFeed(round,start,stage,step);
    const final=index===battle.rounds.length && stage==="Outcome";
    const outcome=el("outcome"); outcome.hidden=!final;
    if(final) {
      outcome.dataset.winner=battle.winner; outcome.dataset.reason=battle.reason;
      outcome.querySelector("h2").textContent=battle.winner==="draw" ? "Draw" : title(battle.winner)+" wins";
      outcome.querySelector("p").textContent=reasons[battle.reason] || battle.reason.replaceAll("_"," ")+".";
    } else {
      delete outcome.dataset.winner; delete outcome.dataset.reason;
      outcome.querySelector("h2").textContent=""; outcome.querySelector("p").textContent="";
    }
  }
  function stop() { playing=false; lastTime=null; cancelAnimationFrame(frameId); }
  function seek(value) {
    flow?.stop(); pinned=null;
    stop(); index=Math.max(0,Math.min(value,battle.rounds.length)); progress=1;
    showHud(); draw();
  }
  function tick(time) {
    if(!playing) return;
    const elapsed=lastTime===null ? 0 : Math.min(time-lastTime,250);
    lastTime=time;
    progress=Math.min(1,progress + elapsed*Number(el("speed").value)/2300);
    showHud(); draw();
    if(progress===1) {
      if(index===battle.rounds.length) { stop(); showHud(); return; }
      index++; progress=0;
    }
    frameId=requestAnimationFrame(tick);
  }
  function togglePlay() {
    flow?.stop();
    if(playing) { stop(); showHud(); return; }
    // The continuous clock reserves no beat for orders and applies damage at .82.
    // Resuming a closed guide must not backtrack along a route or undo damage.
    if(flowRoot.hidden && pinned?.phase==="move") {
      progress=.60*Math.min(1,pinned.step/travelledSteps(record()));
    }
    if(flowRoot.hidden && pinned?.phase==="fire") progress=.82;
    pinned=null;
    if(progress===1) { index=index===battle.rounds.length ? 1 : index+1; progress=0; }
    playing=true; lastTime=null; showHud(); draw();
    frameId=requestAnimationFrame(tick);
  }
  function showBattle(data,fromLink) {
    const query=new URLSearchParams(location.search);
    const open=fromLink ? query.get("flow")==="1" : !flowRoot.hidden;
    resetFlow();
    battle=data; index=0; progress=1; layout=null; floorKey=""; phaseKey="";
    if(!recorded) showDraftMovement();
    const board=data.board;
    el("brief").hidden=true; el("trial").hidden=false;
    el("geometry").textContent=board.size+" × "+board.size+" cells";
    const guilds=el("active-guilds");
    guilds.hidden=!data.guilds;
    if(data.guilds) {
      guilds.textContent=teams.map(side=>{
        const pick=data.guilds[side];
        const tank=pick?.guild==="courier" ? "Brawler" : "Sniper";
        return title(side)+" · "+(pick ? title(pick.guild)+" "+signedTier(pick.tier)+" "+tank : "Neutral");
      }).join("  /  ");
    }
    el("timeline").max=String(data.rounds.length); el("zoom").value="1";
    let movement;
    if(data.effectiveStats) {
      const limits=Object.values(data.effectiveStats).map(stats=>stats.max_steps);
      const low=Math.min(...limits), high=Math.max(...limits);
      movement=low===high ? "Every tank can move up to "+high+" cells per round."
        : "Movement limits range from "+low+" to "+high+" cells per round. See Squads for each tank.";
    } else {
      movement="A route can cover up to "+board.maxSteps+" cells per round.";
    }
    el("relay-goals").replaceChildren(...["red","blue"].map(s=>{
      const zone=board.enemyRelays[s], p=make("p");
      p.append(make("b",title(s)+" targets "+title(zone)),make("small",board[zone].map(cell).join(" · ")));
      return p;
    }),make("small","Coordinates are (x, y), starting at (0, 0) in the upper-left corner. "+movement));
    el("status").textContent="";
    el("map-scroll").scrollTo(0,0);
    setFlow(open);
    const requested=Number(query.get("round"));
    if(open && fromLink && Number.isInteger(requested) && requested>0 && requested<=data.rounds.length) {
      index=requested; progress=0;
    }
    showHud(); resize();
  }
  function trialParams(size) {
    const params=new URLSearchParams({size:String(size)});
    for(const side of teams) {
      const value=el(side+"-guild").value;
      if(value!=="neutral") params.set(side+"Guild",value);
    }
    return params;
  }
  function showDraftMovement() {
    const configured=battle?.effectiveStats || teams.some(side=>el(side+"-guild").value!=="neutral");
    el("movement-note").textContent=configured ? "Neutral tanks move up to 4 cells" : "Move up to 4 cells";
  }
  function addGuildOptions(side) {
    const select=el(side+"-guild");
    select.addEventListener("change",showDraftMovement);
    select.add(new Option("Neutral","neutral"));
    for(const guild of ["courier","foundry"]) {
      const group=make("optgroup");
      group.label=guild==="courier" ? "Courier · Brawler" : "Foundry · Sniper";
      for(const tier of [-2,-1,1,2]) {
        const stat=guild==="courier" ? (4+tier)+" steps" : (3-tier)+" pressure/shot";
        const label=title(guild)+" "+signedTier(tier)+" · "+stat+" · "+(6-tier)+" hull";
        group.append(new Option(label,guild+"-"+(tier<0?"m":"p")+Math.abs(tier)));
      }
      select.append(group);
    }
  }
  async function loadBattle(size, saveLocation) {
    pending?.abort();
    const request = new AbortController();
    pending = request;
    running=true; stop(); flow?.stop(); el("trial").inert=true;
    if(battle) showHud();
    el("run").disabled=true;
    el("retry-replay").hidden=true;
    el("status").textContent=recorded ? "Loading the recorded Luna match…" : "Running one "+size+" × "+size+" scripted trial…";
    try {
      const params=recorded ? null : trialParams(size);
      const source=recorded ? "/api/squad-replay" : "/api/squad-grid?"+params;
      const response=await fetch(source,{cache:"no-store",signal:request.signal});
      const data=await response.json();
      if(request!==pending) return;
      if(!response.ok) throw Error(data.error || "The battle is unavailable.");
      if(!data.rounds.length || (!recorded && data.board.size!==size)) throw Error("The battle record is incomplete.");
      showBattle(data,!saveLocation);
      if(saveLocation && params) {
        const url=new URL(location.href);
        url.searchParams.delete("round");
        if(flowRoot.hidden) url.searchParams.delete("flow");
        else url.searchParams.set("flow","1");
        for(const key of ["size","redGuild","blueGuild"]) {
          if(params.has(key)) url.searchParams.set(key,params.get(key));
          else url.searchParams.delete(key);
        }
        if(url.href!==location.href) history.pushState(null,"",url);
      }
    } catch(error) {
      if(request===pending) {
        el("status").textContent=(recorded ? "Could not load the recording. " : "Could not load the trial. ")+error.message;
        resetFlow(); battle=null; layout=null; el("trial").hidden=true;
        el("retry-replay").hidden=!recorded;
      }
    } finally {
      if(request===pending) { pending=null; running=false; el("trial").inert=false; el("run").disabled=false; }
    }
  }
  function openLocation() {
    if(recorded) { loadBattle(null,false); return; }
    const query=new URLSearchParams(location.search);
    const values = query.getAll("size");
    const size = Number(values[0]);
    let guildError="";
    for(const side of teams) {
      const picks=query.getAll(side+"Guild"), select=el(side+"-guild");
      select.value=picks[0] ?? "neutral";
      if(picks.length>1 || !select.value) {
        select.value="neutral"; guildError="Choose one listed guild for each team.";
      }
    }
    showDraftMovement();
    el("guild-setup").open=teams.some(s=>el(s+"-guild").value!=="neutral") || Boolean(guildError);
    const validSize=values.length===1 && /^\d+$/.test(values[0]) && size>=20 && size<=64;
    if(validSize && !guildError) {
      el("size").value=String(size); loadBattle(size,false); return;
    }
    pending?.abort(); pending=null; running=false; el("run").disabled=false;
    stop(); resetFlow(); battle=null; layout=null; el("size").value=validSize ? String(size) : "20";
    showDraftMovement();
    el("brief").hidden=false; el("trial").hidden=true;
    el("status").textContent=guildError || (values.length || teams.some(s=>query.has(s+"Guild")) ? "Choose one whole-number grid size from 20 through 64." : "");
  }
  el("setup").addEventListener("submit",e=>{
    e.preventDefault();
    if(!recorded && !running && el("setup").reportValidity()) loadBattle(el("size").valueAsNumber,true);
  });
  el("prev").onclick=()=>seek(index-1); el("next").onclick=()=>seek(index+1);
  el("timeline").oninput=e=>seek(Number(e.target.value));
  el("play").onclick=togglePlay;
  flowButton.onclick=()=>{ setFlow(flowRoot.hidden); showHud(); draw(); };
  el("zoom").onchange=()=>{ resize(); el("map-scroll").scrollTo(0,0); };
  new ResizeObserver(resize).observe(el("map-scroll").parentElement);
  window.addEventListener("resize",resize);
  window.addEventListener("popstate",openLocation);
  el("setup").hidden=recorded;
  if(!recorded) teams.forEach(addGuildOptions);
  el("kicker").textContent=recorded ? "2v2 · Recorded Luna match" : "2v2 · Scripted grid trial";
  el("match-intro").textContent=recorded
    ? "Red and Blue were both piloted by gpt-6-luna in this recorded 40 × 40 match. Each squad fielded a Brawler and a Sniper. Press Play to watch."
    : "Red and Blue each field a Brawler and a Sniper. Both squads use the same deterministic pilot.";
  const modeLink=el("squad-mode-link");
  modeLink.href=recorded ? "/squad-grid" : "/squad-replay";
  modeLink.textContent=recorded ? "2v2 grid trial" : "Watch 2v2 Luna replay";
  modeLink.hidden=false;
  el("trial").setAttribute("aria-label",recorded ? "Recorded Luna battle playback" : "Scripted battle playback");
  if(recorded) document.title="Recorded 2v2 Luna match · Freight Exchange";
  el("retry-replay").onclick=()=>loadBattle(null,false);
  openLocation();
})();
