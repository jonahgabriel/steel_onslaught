(() => {
  "use strict";
  const el = id => document.getElementById(id);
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
    round_limit_tie:"The match ended in a draw at the round limit."
  };
  const stops = {occupied:"the cell was occupied", swap:"the tanks tried to swap cells", same_destination:"several tanks claimed the cell"};
  const canvas = el("squad-board"), ctx = canvas.getContext("2d");
  const base = document.createElement("canvas");
  const reduced = window.matchMedia("(prefers-reduced-motion: reduce)");
  let battle = null, fixture = null, index = 0, progress = 1, playing = false;
  let lastTime = null, frameId = 0, phaseKey = "", floorKey = "";
  let layout = null;
  let eventIndex = null, selectedNode = null, explorerView = "trace";
  let tree = null, rail = null, charts = null, focusKey = "";
  let nodes = new Map();
  let flow = null, flowKey = "", ordersOnly = false;

  function record() { return index ? battle.rounds[index - 1] : null; }
  function before() { return index < 2 ? battle.initial : battle.rounds[index - 2].state; }
  function focusedEvent() { return eventIndex === null ? null : record()?.events[eventIndex]; }
  function planningFocus() {
    return ordersOnly || ["observation","plan","order","lock"].includes(selectedNode?.kind);
  }
  function movementStep() {
    if (Number.isInteger(focusedEvent()?.step)) return focusedEvent().step;
    if (explorerView!=="flow" || !record()) return null;
    // A blocked step can follow the last completed move. Give each attempt a
    // full beat, even without interpolation or any shots later in the turn.
    const count=Math.max(0,...record().events.map(event=>event.step || 0));
    return Math.min(count,Math.floor(progress/.60*(count+1)));
  }
  function phase() {
    if (!index) return ["briefing","context"].includes(selectedNode?.kind) ? "Briefing" : "Deployment";
    if (planningFocus()) return selectedNode?.kind === "lock" ? "Order locked" : "Planning";
    const kind = focusedEvent()?.kind;
    if (kind === "move" || kind === "stop") return "Movement";
    if (kind === "shot" || kind === "destroyed") return "Fire";
    if (explorerView==="flow" && progress<.82 &&
        (progress<.60 || !record().events.some(event=>event.kind==="shot"))) {
      return movementStep() ? "Movement" : "Planning";
    }
    return progress < .60 ? "Movement" : progress < .82 ? "Fire" : "Outcome";
  }
  function sharePath() {
    const query = new URLSearchParams();
    query.set("game",fixture.id);
    query.set("round",String(index));
    if (eventIndex !== null) query.set("event",String(eventIndex));
    if (selectedNode && selectedNode.kind !== "event") query.set("node",selectedNode.id);
    if (explorerView !== "trace") query.set("view",explorerView);
    if (ordersOnly) query.set("phase","orders");
    else if (explorerView==="flow" && index && !selectedNode && eventIndex===null && phase()==="Outcome") {
      // A bare round link opens on the orders. Retain resolved timeline selections.
      query.set("phase","score");
    }
    return "?"+query.toString();
  }
  function updateLink() {
    const path = sharePath();
    const link = el("round-link");
    link.href = path;
    if (fixture.trace) {
      const back = el("back-to-matches");
      const node = selectedNode?.id ?? (index ? "r"+index+":state" : "setup");
      back.href = "./?"+new URLSearchParams({game:fixture.id,node});
      back.textContent = "← Back to match replay";
    }
    link.textContent = eventIndex !== null || selectedNode ? "Link to selection ↗" : "Link to turn ↗";
    if (location.search !== path) history.replaceState(null,"",path+location.hash);
  }
  function setView(id, update=true) {
    if (explorerView==="flow" && id!=="flow") flow?.stop();
    explorerView = views.includes(id) ? id : "trace";
    for (const name of views) {
      const active = name === explorerView, tab = el("tab-"+name);
      tab.tabIndex = active ? 0 : -1;
      tab.setAttribute("aria-selected", String(active));
      el("view-"+name).hidden = !active;
    }
    if (update && battle) {
      phaseKey="";
      showHud();
      updateLink();
      draw();
    }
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
        const owner = board.enemyRelays.red === zone ? "blue" : "red";
        g.fillStyle = owner === "blue" ? "#325c70" : "#7c4839"; g.fillRect(cx-u/2+.5,cy-u/2+.5,u-1,u-1);
        g.strokeStyle = colors[owner]; g.lineWidth = Math.max(1,u*.065);
        g.strokeRect(cx-u*.42,cy-u*.42,u*.84,u*.84);
        if (u > 12) {
          g.fillStyle="#e9f0e3"; g.font="bold "+Math.round(u*.48)+"px ui-monospace,monospace";
          g.textAlign="center"; g.fillText(owner[0].toUpperCase(),cx,cy+u*.16);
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
    const maxPath=Math.max(1,...Object.values(round?.paths ?? {}).map(p=>p.length));
    const event=focusedEvent(), stage=phase();
    const steps=planningFocus() ? 0 : movementStep() ?? Math.min(1,progress/.60)*maxPath;
    const points={};
    const allOrders=explorerView==="flow" && stage==="Planning" && (!selectedNode || selectedNode.kind==="observation");
    for(const id of tankIds) {
      const path=[start.tanks[id].position,...(round?.paths[id] || [])];
      points[id]=positionAlong(path,steps);
      const traced=[...path.slice(0,Math.min(path.length,Math.floor(steps)+1)),points[id]];
      if (allOrders || (["order","lock"].includes(selectedNode?.kind) && selectedNode.tank === id)) {
        const intent=round.orders[id]?.path ?? [];
        line(ctx,[start.tanks[id].position,...intent].map(center),colors[team(id)],Math.max(1.5,u*.12),[4,3]);
      } else if (!planningFocus() && path.length>1) {
        const preview=explorerView==="flow" && stage==="Movement" ? [path[0],...round.orders[id].path] : path;
        line(ctx,preview.map(center),colors[team(id)]+"66",Math.max(1,u*.10),[3,4]);
        line(ctx,traced.map(center),colors[team(id)],Math.max(1.4,u*.13));
      }
    }
    if(round && (stage==="Fire" || stage==="Outcome")) {
      for (const event of round.events) {
        if(event.kind!=="shot" || !event.cell || event.reason==="out_of_range") continue;
        const a=center(end.tanks[event.tank_id].position), b=center(event.cell);
        const bright=progress<.82;
        line(ctx,[a,b],bright?"#ffe29b":"#d1b573b0",bright?Math.max(2,u*.12):1.2,[4,3]);
        if(event.reason==="wall") {
          const k=Math.max(3,u*.25);
          line(ctx,[[b[0]-k,b[1]-k],[b[0]+k,b[1]+k]],"#ffdc8e",2);
          line(ctx,[[b[0]-k,b[1]+k],[b[0]+k,b[1]-k]],"#ffdc8e",2);
        }
      }
    }
    const resolved=stage==="Outcome" || stage==="Fire";
    for (const id of tankIds) drawTank(id,points[id],(resolved ? end : start).tanks[id].hull);
    // The trace has one node per event. The board shows all simultaneous changes.
    if (event || selectedNode) {
      const highlight=e=>window.ReplayFocus.draw(ctx,{event:e,node:selectedNode,start,round,points,center,unit:u,board:battle.board});
      highlight(event);
      if (explorerView==="flow" && event) {
        for (const other of round.events) {
          if (event===other) continue;
          if ((stage==="Movement" && other.step===event.step) ||
              (stage==="Outcome" && ["score","contested"].includes(other.kind))) highlight(other);
        }
      }
    }
  }
  function eventText(event) {
    const who = event.tank_id ? actor(event.tank_id) : "";
    if(event.kind === "move") return who+" reached "+cell(event.cell)+" on step "+event.step+".";
    if(event.kind === "stop") return who+" stopped before "+cell(event.cell)+" because "+(stops[event.reason] || event.reason.replaceAll("_"," "))+".";
    if(event.kind === "shot") {
      const target = actor(event.target);
      const tanks = record().state.tanks, shooter = tanks[event.tank_id], victim = tanks[event.target];
      const distance = Math.abs(shooter.position[0]-victim.position[0])+Math.abs(shooter.position[1]-victim.position[1]);
      const band = shooter.loadout === "brawler" ? "1–3" : "4–8";
      if(event.reason==="hit") return who+" hit "+target+" for "+event.amount+" hull at "+distance+" cells.";
      if(event.reason==="wall") return "Cover at "+cell(event.cell)+" blocked "+who+"’s shot at "+target+".";
      return who+" missed "+target+" at "+distance+" cells. "+title(shooter.loadout)+" range is "+band+".";
    }
    if(event.kind === "destroyed") return who+" was destroyed at "+cell(event.cell)+".";
    if(event.kind === "score") return title(event.team)+" controlled the enemy relay and gained "+event.amount+(event.amount===1?" point.":" points.");
    if(event.kind === "contested") return title(event.team)+" gained no point. A defender shared the relay.";
    if(event.kind === "result") return reasons[event.reason] || event.reason.replaceAll("_"," ")+".";
    return null;
  }
  function showFeed(round, start, stage) {
    const feed=el("feed");
    if(!round) {
      el("feed-title").textContent="Deployment";
      feed.textContent="Use Play to watch the simultaneous routes, or Next round to inspect a resolved turn.";
      return;
    }
    if (planningFocus() || stage==="Planning") {
      el("feed-title").textContent="Round "+round.number+" · "+stage;
      feed.textContent=(selectedNode?.label || "Orders")+" · Positions and resources at the start of this round.";
      return;
    }
    el("feed-title").textContent="Round "+round.number+" · "+stage;
    const list=make("ul"), details=make("details"), routes=make("ul");
    for(const [id,order] of Object.entries(round.orders)) {
      const from=start.tanks[id].position, path=round.paths[id] || [];
      const visiblePath=stage==="Movement" ? order.path : path;
      const route=[from,...visiblePath].map(cell).join(" → ");
      const action=order.action==="Attack" ? "attack "+actor(order.target) : "hold fire";
      const pressure = start.tanks[id].pressure+" pressure at lock";
      routes.append(make("li",actor(id)+" · "+route+" · "+action+" · "+pressure));
    }
    details.append(make("summary",stage==="Movement"?"Ordered routes":"Resolved routes"),routes);
    for(const event of round.events) {
      if(event.kind==="move" || event.kind==="result") continue;
      if(stage==="Movement" || (stage==="Fire" && !["shot","stop","destroyed"].includes(event.kind))) continue;
      const text=eventText(event);
      if(text) list.append(make("li",text));
    }
    if(!list.children.length) {
      const steps=Object.values(round.paths).reduce((n,path)=>n+path.length,0);
      list.append(make("li",stage==="Movement" ? "Both squads are resolving their orders." :
        stage==="Fire" ? "No tank fired this round." : steps+" completed steps across the squads. No hits or relay points."));
    }
    feed.replaceChildren(list,details);
  }
  function showHud() {
    if(!battle) return;
    mirrorFlow();
    const stage=phase(), start=before(), round=record();
    const state=round && stage==="Outcome" ? round.state : start;
    el("round-label").textContent=index ? "Round "+round.number : "Deployment";
    el("timeline").value=String(index);
    el("prev").disabled=index===0; el("next").disabled=index===battle.rounds.length;
    el("play").textContent=playing ? "Pause" : index===battle.rounds.length && progress===1 ? "Replay" : "Play";
    const focus=[index,eventIndex,selectedNode?.id,ordersOnly,explorerView==="flow" && stage==="Outcome"].join("/");
    if (focus !== focusKey) {
      focusKey=focus;
      tree?.select(index,eventIndex,selectedNode?.id);
      rail?.select(index,eventIndex);
      charts?.select(index);
      el("trial").dataset.selectedEvent=eventIndex === null ? "" : String(eventIndex);
      el("trial").dataset.selectedNode=selectedNode?.id ?? "";
      const note=el("selection-note");
      note.textContent=focusedEvent() ? eventText(focusedEvent()) || selectedNode?.label : selectedNode?.label || "";
      note.hidden=!note.textContent;
      updateLink();
    }
    const step=movementStep();
    const key=focus+"/"+stage+"/"+step;
    if(key===phaseKey) return;
    phaseKey=key;
    const label=title(stage);
    canvas.setAttribute("aria-label",battle.board.size+" by "+battle.board.size+" cell Freight Exchange map. "+el("round-label").textContent+". "+label+". "+el("selection-note").textContent+" Positions and routes are listed below.");
    let displayed=state;
    if (round && (stage==="Fire" || (stage==="Movement" && Number.isInteger(step)))) {
      displayed={...state,tanks:Object.fromEntries(Object.entries(state.tanks).map(([id,tank])=>{
        const path=[tank.position,...(round.paths[id] || [])];
        const position=stage==="Fire" ? round.state.tanks[id].position : path[Math.min(step,path.length-1)];
        const current=stage==="Fire" ? round.state.tanks[id] : tank;
        return [id,{...current,position}];
      }))};
    }
    el("score").textContent="Red "+state.scores.red+"  /  Blue "+state.scores.blue;
    const rows=["red-1","red-2","blue-1","blue-2"].map(id=>{
      const tank=displayed.tanks[id], row=make("div");
      const pos=tank.position;
      row.className="squad-tank"; row.dataset.id=id; row.dataset.team=team(id);
      row.append(make("h3",actor(id)+" · "+title(tank.loadout)),make("p",cell(pos)+" · "+(tank.hull ? tank.hull+" hull · "+tank.pressure+" pressure" : "Destroyed")));
      const stats=battle.effectiveStats?.[id];
      if(stats) {
        const caps=make("p"); caps.className="squad-caps";
        caps.append(make("span",stats.max_steps+" steps"),make("span",stats.attack_cost+" pressure/shot"),make("span",stats.max_hull+" max hull"));
        row.append(caps);
      }
      return row;
    });
    el("roster").replaceChildren(...rows);
    showFeed(round,start,stage);
    showRelays(displayed, stage);
    const final=index===battle.rounds.length && stage==="Outcome";
    const outcome=el("outcome"); outcome.hidden=!final;
    if(final) {
      outcome.dataset.winner=battle.winner; outcome.dataset.reason=battle.reason;
      const winner=fixture.trace ? title(battle.winner) : fixture[battle.winner]?.toUpperCase();
      outcome.querySelector("h2").textContent=battle.winner==="draw" ? "Draw" : winner+" wins";
      outcome.querySelector("p").textContent=reasons[battle.reason] || battle.reason.replaceAll("_"," ")+".";
    } else {
      delete outcome.dataset.winner; delete outcome.dataset.reason;
      outcome.querySelector("h2").textContent=""; outcome.querySelector("p").textContent="";
    }
  }
  function stop() { playing=false; lastTime=null; cancelAnimationFrame(frameId); }
  function mirrorFlow() {
    if (!flow || explorerView!=="flow") return;
    const stage=phase();
    let beat="orders", step=0;
    if (stage==="Outcome") beat="score";
    else if (stage==="Fire") beat="fire";
    else if (stage==="Movement") {
      step=movementStep();
      beat="move";
    }
    const key=[index,beat,step].join("/");
    if (flowKey===key) return;
    flowKey=key;
    flow.show(index,beat,step);
  }
  function flowStep(round,beat,step) {
    // A guided step already moved the flow's own cursor. Only seek the host.
    flowKey=[round,beat,step].join("/");
    if (!round) return seek(0,null,null,true);
    const turn=battle.rounds[round-1];
    if (!turn) return;
    if (beat==="orders") return seek(round,null,"r"+round+":observation",true);
    const events=turn.events;
    const slot=beat==="move" ? events.findIndex(e=>e.step===step && ["move","stop"].includes(e.kind))
      : beat==="fire" ? events.findIndex(e=>e.kind==="shot")
      : events.findLastIndex(e=>["score","contested","result"].includes(e.kind));
    if (slot>=0) seek(round,slot,null,true);
    else if (beat==="score") seek(round,null,"r"+round+":state",true);
  }
  function seek(value, selectedEvent=null, nodeId=null, fromFlow=false) {
    if (!fromFlow) flow?.stop();
    stop();
    const node=nodes.get(nodeId);
    index=Math.max(0,Math.min(node?.round ?? (Number.isInteger(value) ? value : 0),battle.rounds.length));
    const turn=record();
    const slot=node?.kind==="event" ? node.eventIndex : selectedEvent;
    // Recorded orders remain usable when the optional workflow trace is missing.
    ordersOnly=!!turn && !node && slot===null && nodeId==="r"+index+":observation";
    eventIndex=(!node || node.kind==="event") && Number.isInteger(slot) && slot>=0 && slot<(turn?.events.length ?? 0) ? slot : null;
    selectedNode=node ?? (eventIndex===null ? null : nodes.get("r"+index+":e"+eventIndex) ?? null);
    const event=focusedEvent();
    progress=1;
    if (planningFocus()) progress=0;
    else if (event?.kind==="shot" || event?.kind==="destroyed") progress=.7;
    else if (Number.isInteger(event?.step)) {
      const steps=Math.max(1,...Object.values(turn.paths).map(path=>path.length));
      progress=Math.min(.599,.6*event.step/steps);
    }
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
    ordersOnly=false;
    if(playing) { stop(); showHud(); return; }
    eventIndex=null;
    selectedNode=null;
    if(progress===1) { index=index===battle.rounds.length ? 1 : index+1; progress=0; }
    playing=true; lastTime=null; showHud(); draw();
    frameId=requestAnimationFrame(tick);
  }
  function showRelays(state, stage) {
    const board = battle.board;
    el("relay-goals").replaceChildren(...teams.map(owner => {
      const rival = owner === "red" ? "blue" : "red";
      const zone = board.enemyRelays[rival];
      const cells = new Set(board[zone].map(p => p.join(",")));
      const occupants = Object.entries(state.tanks).filter(([,t]) => t.hull && cells.has(t.position.join(","))).map(([id]) => id);
      const attackers = occupants.filter(id => team(id) === rival);
      const defenders = occupants.filter(id => team(id) === owner);
      const event = stage === "Outcome" && record()?.events.find(e => e.team === rival && ["score","contested"].includes(e.kind));
      const row = make("div"); row.className = "pad"; row.dataset.side = owner;
      row.append(make("strong", title(owner)+" home · "+title(zone)));
      if (event?.kind === "score") row.append(make("p", attackers.map(actor).join(" and ")+" on the pad. +"+event.amount+" "+title(rival)+"."));
      else if (event?.kind === "contested") row.append(make("p", defenders.map(actor).join(" and ")+" denied "+attackers.map(actor).join(" and ")+" a point."));
      else row.append(make("p", occupants.length ? occupants.map(actor).join(" and ")+" on the pad." : "Pad empty."));
      return row;
    }));
  }

  async function getJson(file) {
    const response = await fetch(file);
    if (!response.ok) throw Error("The linked recording could not be loaded.");
    return response.json();
  }
  async function openGame() {
    const params = new URLSearchParams(location.search);
    const id = params.get("game");
    if (!id) throw Error("Choose a match from the replay list.");
    const season = await getJson("season.json");
    fixture = season.games.find(g => g.id === id);
    if (!fixture) throw Error("This match is outside the replay list.");
    const name=encodeURIComponent(fixture.id)+".json";
    const source = "records/"+name;
    const [wrapper,trace]=await Promise.all([getJson(source), getJson("traces/"+name).catch(()=>null)]);
    if (wrapper.experiment_id !== (fixture.experimentId ?? id) ||
        (fixture.caseId && wrapper.case_id !== fixture.caseId) || !wrapper.result?.rounds?.length)
      throw Error("This record does not match the selected fixture.");
    battle = wrapper.result;
    document.title = fixture.red.toUpperCase()+" vs "+fixture.blue.toUpperCase()+" · Match replay";
    el("red-name").textContent = fixture.trace ? "Red" : fixture.red.toUpperCase();
    el("blue-name").textContent = fixture.trace ? "Blue" : fixture.blue.toUpperCase();
    const collection=season.title || "Squad replays";
    const pilots=teams.map(side=>battle.pilots?.[side] || fixture[side]).join(" vs ");
    el("subhead").textContent = collection+" · "+battle.board.size+" × "+battle.board.size+" Freight Exchange · "+pilots;
    el("geometry").textContent = battle.board.size+" × "+battle.board.size+" cells";
    el("record-file").href = source;
    el("active-guilds").replaceChildren(...teams.map(side => {
      const guild = battle.initial.guilds?.[side];
      const roster = [1,2].map(slot=>title(battle.initial.tanks[side+"-"+slot].loadout));
      const row = make("p");
      row.dataset.side = side;
      row.append(make("strong",title(side)+" · "+fixture[side].toUpperCase()),make("span",roster.join(" / ")+" · "+(guild ? title(guild.guild)+" "+signedTier(guild.tier) : "Neutral")));
      return row;
    }));
    el("timeline").max = String(battle.rounds.length);
    const graphMatches=trace?.version===1 && trace.fixtureId===id && trace.caseId===wrapper.case_id &&
      trace.resultSha256===wrapper.result_sha256 && trace.roundCount===battle.rounds.length;
    if (graphMatches) {
      tree=window.ReplayTrace.mount(el("trace-tree"),trace,seek);
      nodes=new Map(trace.nodes.map(node=>[node.id,node]));
    } else {
      el("trace-tree").textContent="The workflow trace is unavailable for this recording. Its referee events are in the Events tab.";
    }
    rail=window.ReplayEvents.mount(el("event-rail"),battle,(r,e)=>seek(r,e));
    charts=window.ReplayCharts.mount(el("round-charts"),battle,r=>seek(r));
    flow=window.SquadFlow.mount(el("squad-flow"),battle,flowStep);
    setView(params.get("view"),false);
    el("status").hidden = true;
    el("trial").hidden = false;
    resize();
    const n = Number(params.get("round") || 0);
    if (battle.rounds[n-1] && !params.has("node") && !params.has("event") &&
        (params.get("phase")==="orders" || (explorerView==="flow" && !params.has("phase")))) {
      seek(n,null,"r"+n+":observation");
    } else {
      seek(n,params.has("event") && /^\d+$/.test(params.get("event")) ? Number(params.get("event")) : null,params.get("node"));
    }
  }
  const views=["trace","events","charts","flow"];
  for (const [i,id] of views.entries()) {
    const tab=el("tab-"+id);
    tab.onclick=()=>setView(id);
    tab.onkeydown=e=>{
      const target=({ArrowRight:(i+1)%views.length,ArrowLeft:(i+views.length-1)%views.length,Home:0,End:views.length-1})[e.key];
      if (target===undefined) return;
      e.preventDefault(); setView(views[target]); el("tab-"+views[target]).focus();
    };
  }
  el("prev").onclick=()=>seek(index-1);
  el("next").onclick=()=>seek(index+1);
  el("timeline").oninput=e=>seek(Number(e.target.value));
  el("timeline").onkeydown=e=>{
    if (e.key === "End" || e.key === "Home") {
      e.preventDefault();
      seek(e.key === "Home" ? 0 : battle.rounds.length);
    }
  };
  el("play").onclick=togglePlay;
  el("zoom").onchange=()=>{resize();el("map-scroll").scrollTo(0,0)};
  new ResizeObserver(resize).observe(el("map-scroll").parentElement);
  window.addEventListener("resize",resize);
  openGame().catch(error=>{
    el("status").hidden=false;
    el("status").textContent=error.message;
    el("trial").hidden=true;
  });
})();
