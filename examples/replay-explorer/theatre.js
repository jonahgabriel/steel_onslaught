// The clock advances through groups of simultaneous events. Selecting one record
// changes the inspector and the board highlight, never the order of resolution.
(() => {
  "use strict";
  const $ = id => document.getElementById(id);
  const text = (id, value) => { $(id).textContent = value; };
  const make = (tag, value) => {
    const el = document.createElement(tag);
    el.textContent = value;
    return el;
  };
  const flow = window.SquadFlow;
  const stages = [...document.querySelectorAll("#stages button")];
  const titles = {deployment:"Deployment", orders:"Orders", move:"Move", fire:"Fire", score:"Score"};
  const intros = {
    luna: ["Two pilots, one rail yard", "Both squads are piloted by Luna. Watch the first encounter in round 5, then follow the orders that decided the match."],
    opening: ["The relay race", "Red heads east. Blue heads west. Watch Blue 1 reach the four scoring cells in round 4, then compare the rematch."],
    rematch: ["One cell short", "Blue 1 has a different loadout this time. Can Blue reach West in round 4? Look for the gap between the two units and the relay."]
  };
  const badge = id => id[0].toUpperCase() + id.slice(-1);
  const params = new URLSearchParams(location.search);
  const game = Object.hasOwn(intros,params.get("game")) ? params.get("game") : "luna";
  let battle, fixture, graph, board, nodes, frames;
  let cursor = 0, timer = null, copied = null;
  const frameOf = new Map();
  const last = () => frames.length - 1;

  function sequence() {
    frames = [{number:0, phase:"deployment", step:0, ids:["setup"]}];
    for (const round of battle.rounds) {
      const number = round.number;
      const prefix = "r"+number+":";
      for (const [phase,step] of flow.beats(round)) {
        const {events} = flow.project(battle,number,phase,step);
        const ids = phase === "orders" ?
          Object.keys(battle.initial.tanks).filter(id=>round.orders[id]).map(id => prefix+"order:"+id) :
          events.map(e => prefix+"e"+round.events.indexOf(e));
        frames.push({number,phase,step,ids});
        for (const id of ids) frameOf.set(id, last());
      }
    }
    // The workflow also contains inputs, order locks and the joint resolution.
    for (const node of graph.nodes) {
      if (frameOf.has(node.id)) continue;
      const phase = ["resolve","state"].includes(node.kind) ? "score" : "orders";
      const point = node.round ? frames.findIndex(f=>f.number===node.round && f.phase===phase) : 0;
      frameOf.set(node.id,point);
    }
    $("timeline").max = last();
    $("round").add(new Option("Deployment",0));
    frames.forEach((frame,i)=>{
      if (frame.phase==="orders") $("round").add(new Option("Round "+frame.number,i));
    });
  }

  function entry(label, marker, action, team) {
    const button = make("button","");
    const icon = make("span",marker);
    icon.className = "badge";
    if (team) button.dataset.team = team;
    button.append(icon,make("span",label));
    button.onclick = action;
    $("events").append(button);
    return button;
  }

  function highlights() {
    text("events-title","Jump to a turning point");
    const has = (kind) => f => f.ids.some(id=>nodes.get(id).detail.kind===kind);
    const jumps = game==="luna" ? [
      [frames.findIndex(has("shot")),"First exchange"],
      [frames.findIndex(has("destroyed")),"First unit lost"]
    ] : [
      [frames.findIndex(f=>f.number===4 && f.phase==="move"),"The approach to West"],
      [frames.findIndex(has("score")),"First relay awards"]
    ];
    jumps.push([last(),"Final result"]);
    for (const [i,label] of jumps) {
      if (i>0) entry(label,"R"+frames[i].number,()=>seek(i));
    }
  }

  function entries(frame, snap, selected) {
    $("events").replaceChildren();
    if (!frame.number) return highlights();
    const orders = frame.phase==="orders";
    text("events-title",!frame.ids.length ? "Round complete" :
      orders ? "Select an order to follow it" : "Select an event to trace it");
    if (!frame.ids.length) {
      entry("Inspect the closing board","R"+frame.number,()=>follow("r"+frame.number+":state"));
    }
    for (const id of frame.ids) {
      const node = nodes.get(id);
      const event = snap.round.events[node.eventIndex];
      const tank = node.tank;
      let label;
      if (orders) {
        const order = snap.round.orders[tank];
        const target = order.target ? "Target "+badge(order.target) : "Hold fire";
        label = (order.path.length ? "Move to ("+order.path.at(-1).join(", ")+")" : "Stay in place")+" · "+target;
      } else {
        label = flow.describe(event);
        if (event.kind==="result") label = node.label;
      }
      const mark = tank ? badge(tank) : node.team ? node.team==="red" ? "Red" : "Blue" : "End";
      const row = entry(label,mark,()=>follow(selected?.id===id ? null : id),node.team);
      row.dataset.node = id;
      if (event) row.dataset.event = node.eventIndex;
      row.setAttribute("aria-pressed",String(selected?.id===id));
    }
  }

  function evidence(node) {
    $("evidence").hidden = !node;
    $("connections").replaceChildren();
    if (!node) return;
    text("node-name", node.label);
    text("source",node.source);
    text("record",JSON.stringify(node.detail,null,2));
    for (const [title,end,other] of [["What led here","to","from"],["What followed","from","to"]]) {
      const edges = graph.edges.filter(edge=>edge[end]===node.id);
      if (!edges.length) continue;
      const branch = make("div","");
      branch.append(make("span",title));
      for (const edge of edges) {
        const linked = nodes.get(edge[other]);
        const button = make("button",linked.label+" · "+edge.label);
        button.onclick = ()=>follow(linked.id);
        branch.append(button);
      }
      $("connections").append(branch);
    }
  }

  function links(frame, selected) {
    const path = new URLSearchParams({game,step:cursor});
    if (selected?.kind==="event") path.set("event",selected.eventIndex);
    else if (selected) path.set("node",selected.id);
    history.replaceState(null,"","?"+path);
    const anchor = selected?.id || (frame.phase==="orders" ? "r"+frame.number+":observation" :
      frame.ids[0] || "r"+frame.number+":state");
    const query = new URLSearchParams({game,round:frame.number,node:anchor});
    $("workflow").href = "replay.html?"+query;
    $("graphs").href = "replay.html?"+query+"&view=charts";
    clearTimeout(copied);
    $("copy").querySelector("span").textContent = "Copy link";
  }

  function render(position, selected=null) {
    cursor = Math.max(0,Math.min(last(),position));
    const frame = frames[cursor];
    const {number,phase,step} = frame;
    const snap = flow.project(battle,number,phase,step);
    const [headline,summary] = number ?
      flow.story(phase,step,snap.round,snap.events,snap.pads) : intros[game];
    text("headline",headline);
    const inTransit = phase==="move" && snap.pads.every(p=>!p.attackers.length) &&
      snap.events.every(e=>e.kind==="move");
    // Each hit has an individual amount, but damage is applied once per target.
    const hit = new Set(snap.events.filter(e=>e.kind==="shot" && e.amount).map(e=>e.target));
    const hull = [...hit].map(id=>badge(id)+" hull "+snap.before.tanks[id].hull+" → "+snap.round.state.tanks[id].hull);
    const after = hull.length ? " After fire, "+hull.join(", ")+"." : "";
    text("summary",inTransit ? "Each unit moves one square at a time. Solid lines show the ground covered this round." : summary+after);
    text("red-score",snap.scores.red);
    text("blue-score",snap.scores.blue);
    text("moment",number ? "Round "+number+" · "+titles[phase]+(step ? " "+step : "") : "Deployment");
    text("progress","Step "+cursor+" of "+last());
    $("timeline").value = cursor;
    $("timeline").setAttribute("aria-valuetext",$("moment").textContent);
    $("round").selectedIndex = number;
    for (const [i,button] of stages.entries()) {
      const target = frames.findIndex(f=>f.number===(number||1) && f.phase===button.dataset.phase);
      button.disabled = target<0;
      button.classList.toggle("past",target>=0 && i<stages.findIndex(b=>b.dataset.phase===phase));
      button.setAttribute("aria-pressed",String(phase===button.dataset.phase));
      button.onclick = ()=>seek(target);
    }
    $("previous").disabled = !cursor;
    $("restart").disabled = !cursor;
    $("next").disabled = cursor===last();
    entries(frame,snap,selected);
    evidence(selected);
    links(frame,selected);
    board.show(number,phase,step,selected?.tank);
    Object.assign($("scene").dataset,{round:number,phase,step});
    playLabel();
  }

  function playLabel() {
    $("play").classList.toggle("playing",timer!==null);
    text("play",timer!==null ? "Pause" : !cursor ? "Play match" : cursor===last() ? "Replay" : "Resume");
  }
  function pause() {
    clearTimeout(timer);
    timer = null;
    playLabel();
  }
  function seek(i, node) {
    pause();
    render(i,node);
  }
  function follow(id) {
    const oldFocus = document.activeElement;
    const rowId = oldFocus.dataset.node;
    seek(id ? frameOf.get(id) : cursor,nodes.get(id));
    if (rowId) {
      [...$("events").children].find(b=>b.dataset.node===rowId)?.focus({preventScroll:true});
    } else if (oldFocus.tagName==="BUTTON") {
      $("moment").tabIndex = -1;
      $("moment").focus({preventScroll:true});
    }
  }
  function schedule() {
    if (cursor===last()) return pause();
    const ms = {orders:2050, move:1000, fire:2700, score:2100};
    timer = setTimeout(()=>{
      render(cursor+1);
      schedule();
    },ms[frames[cursor].phase]/Number($("speed").value));
    playLabel();
  }
  function toggle() {
    if (timer!==null) return pause();
    render(!cursor || cursor===last() ? 1 : cursor);
    schedule();
  }

  async function json(file) {
    const response = await fetch(file);
    if (!response.ok) throw Error(file);
    return response.json();
  }
  async function init() {
    $("game").value = game;
    const season = await json("season.json");
    fixture = season.games.find(item=>item.id===game);
    const [wrapper,trace] = await Promise.all([json(fixture.record),json(fixture.trace)]);
    if (trace.fixtureId!==game || trace.caseId!==wrapper.case_id ||
        trace.resultSha256!==wrapper.result_sha256 || fixture.resultSha256!==trace.resultSha256) {
      throw Error("Recording and chain disagree");
    }
    battle = wrapper.result;
    graph = trace;
    nodes = new Map(graph.nodes.map(node=>[node.id,node]));
    sequence();
    text("board-info",fixture.size+" × "+fixture.size+" · "+fixture.rounds+" rounds");
    text("archive",(game==="luna" ? "Recorded AI" : "Scripted")+" · "+fixture.orders+" orders · "+fixture.events+" referee events");
    $("status").hidden = true;
    $("scene").hidden = false;
    board = window.TheatreBoard.mount($("board"),battle);
    const pos = Number(params.get("step"));
    const i = Number.isInteger(pos) && frames[pos] ? pos : 0;
    const id = params.has("event") ? "r"+frames[i].number+":e"+params.get("event") : params.get("node");
    const node = nodes.get(id);
    if (node && !params.has("event")) render(frameOf.get(id),node);
    else render(i,frameOf.get(id)===i ? node : null);
    $("game").disabled = $("copy").disabled = false;
    $("game").onchange = ()=>location.assign("?game="+$("game").value);
    $("restart").onclick = ()=>seek(0);
    $("previous").onclick = ()=>seek(cursor-1);
    $("next").onclick = ()=>seek(cursor+1);
    $("timeline").oninput = ()=>seek(Number($("timeline").value));
    $("round").onchange = ()=>seek(Number($("round").value));
    $("play").onclick = toggle;
    $("speed").onchange = ()=>{
      if (timer!==null) { pause(); schedule(); }
    };
    $("copy").onclick = async()=>{
      pause();
      const url = location.href;
      try {
        await navigator.clipboard.writeText(url);
        if (location.href!==url) return;
        const label = $("copy").querySelector("span");
        label.textContent = "Copied";
        copied = setTimeout(()=>{label.textContent="Copy link";},1800);
      } catch { window.prompt("Copy this link to the selected step",url); }
    };
    document.addEventListener("visibilitychange",()=>{ if (document.hidden) pause(); });
    window.addEventListener("pageshow",()=>{ $("game").value=game; });
    document.addEventListener("keydown",e=>{
      if ($("guide").open || e.altKey || e.ctrlKey || e.metaKey || e.target.matches("select,input,summary")) return;
      if (e.key==="ArrowRight" || e.key==="ArrowLeft") {
        e.preventDefault();
        seek(cursor+(e.key==="ArrowRight"?1:-1));
      } else if (e.key===" " && !e.target.closest("button,a")) {
        e.preventDefault();
        toggle();
      }
    });
  }
  $("help").onclick = ()=>{
    if (frames) pause();
    $("guide").showModal();
  };
  init().catch(error=>{
    console.error(error);
    $("status").hidden = false;
    $("scene").hidden = true;
    text("status","The recording could not be opened. Reload the page to try again.");
  });
})();
