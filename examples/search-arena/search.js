(() => {
  "use strict";
  const el = id => document.getElementById(id);
  const title = s => s.charAt(0).toUpperCase() + s.slice(1);
  const params = new URLSearchParams(location.search);
  const game = el("game"), perspective = el("perspective"), lens = el("lens"), slider = el("round");
  const SEATS = ["red","blue"];
  let manifest, replay, frame = 1, timer = null, generation = 0;
  let human = params.get("match");
  let drawn = null, rulesUrl = null;
  const name = s => s.replaceAll("_", " ");
  const reason = {
    elimination: "elimination", enemy_relay: "enemy relay target reached",
    round_limit_points: "round limit, decided by relay points",
    round_limit_hull: "round limit, decided by remaining hull",
    round_limit_tie: "round limit, tied under match rules"
  };
  function list(id, messages) {
    el(id).replaceChildren(...messages.map(text => {
      const item = document.createElement("li");
      item.textContent = text;
      return item;
    }));
  }
  function archivedViews() {
    return lens.value === "sensor" && !el("lens-label").hidden ? replay.sensorViews : replay.views;
  }
  function transitions(side) {
    const events = [];
    for (const seat of side === "observer" ? SEATS : [side]) {
      const views = archivedViews()[seat];
      for (const [index, obs] of views.entries()) {
        const prev = views[index-1]?.contacts || {};
        for (const [enemy, contact] of Object.entries(obs.contacts)) {
          const prior = prev[enemy]?.status;
          const status = contact.status;
          let kind;
          if (status === "visible" && prior !== "visible") kind = prior === "lastSeen" ? "reacquired" : "first";
          if (status === "lastSeen" && prior === "visible") kind = "lost";
          // Observer can distinguish lost contact with a living rival from an unseen KO.
          if (kind === "lost" && side === "observer" && !replay.result.rounds[index-1].state.tanks[enemy].hull) continue;
          if (kind) events.push({round:obs.round, seat, enemy, kind, seenRound:contact.seenRound});
        }
      }
    }
    return events.sort((a,b) => a.round-b.round || a.seat.localeCompare(b.seat) || a.enemy.localeCompare(b.enemy));
  }
  function contactsPanel(side, count, final) {
    const steps = transitions(side);
    const current = steps.filter(e => e.round <= Math.min(frame,count)).reverse();
    const words = {first:"first sighted", lost:"lost sight of", reacquired:"reacquired"};
    list("contacts-log", current.length ? current.map(e =>
      "R" + e.round + " · " + title(e.seat) + " " + words[e.kind] + " " + e.enemy +
      (e.kind === "lost" ? " (last seen R" + e.seenRound + ")." : ".")) : ["No sightings recorded yet."]);
    for (const [id, kind] of [["first-contact","first"],["lost-contact","lost"],["reacquired-contact","reacquired"]]) {
      const event = steps.find(e => e.kind === kind);
      const button = el(id);
      button.disabled = !event;
      button.title = event ? "Jump to round " + event.round : "No such event in this match";
      button.onclick = () => seek(event.round);
    }
    el("contact-note").textContent = final ? "Planning observations end before the final resolution." :
      "Jump to a recorded change in what " + (side === "observer" ? "either squad" : title(side)) + " could see.";
  }
  function outcomes(side, previous, before, after, final) {
    if (!previous) return ["Opening positions. Both squads have yet to move."];
    const lines = [];
    // Score and allied hull changes are public to that seat. Combat event details are referee-only.
    for (const seat of SEATS) {
      const points = after.scores[seat] - before.scores[seat];
      if (points > 0) lines.push(title(seat) + " +" + points + " for occupying the enemy relay.");
    }
    if (side === "observer") {
      for (const e of previous.events) {
        if (e.kind === "shot") lines.push(e.tank_id + " fired at " + e.target + " · " + name(e.reason) + (e.amount ? ", " + e.amount + " damage." : "."));
        if (e.kind === "destroyed") lines.push(e.tank_id + " was destroyed.");
        if (e.kind === "move" && e.reason !== "completed") lines.push(e.tank_id + " · " + name(e.reason) + ".");
      }
    } else if (!final) {
      for (const [id,tank] of Object.entries(after.tanks)) {
        if (!id.startsWith(side + "-")) continue;
        const delta = before.tanks[id].hull - tank.hull;
        if (delta > 0) lines.push(id + " lost " + delta + " hull" + (tank.hull ? "." : " and was destroyed."));
        const expected = previous.orders[id]?.path.at(-1) || before.tanks[id].position;
        if (expected.join() !== tank.position.join()) lines.push(id + " stopped short at (" + tank.position.join(", ") + ").");
      }
    }
    if (!lines.length) lines.push(final && side !== "observer" ? "Final relay scores recorded." : "No relay point or " + (side === "observer" ? "combat event" : "observed change in allied hull") + ".");
    return lines;
  }
  function linkFrame(final) {
    const url = new URL(location.href);
    if (human) { url.searchParams.set("match",human); url.searchParams.delete("game"); }
    else { url.searchParams.set("game",game.value); url.searchParams.delete("match"); }
    url.searchParams.set("view",perspective.value);
    url.searchParams.set("round",final ? "final" : String(frame));
    if (!el("lens-label").hidden && lens.value === "sensor") url.searchParams.set("lens","sensor");
    else url.searchParams.delete("lens");
    el("share").href = url;
    history.replaceState(null,"",url);
  }
  function render() {
    if (!replay) return;
    const result = replay.result, rounds = result.rounds, count = rounds.length;
    const final = frame > count;
    const before = frame < 3 ? result.initial : rounds[frame-3].state;
    const state = frame === 1 ? result.initial : rounds[frame-2].state;
    const side = perspective.value;
    const board = result.board;
    const previous = rounds[frame-2];
    el("lens-label").hidden = result.sight != null || !replay.sensorViews;
    const diagnostic = !el("lens-label").hidden && lens.value === "sensor";
    const snapshot = archivedViews()[side]?.[Math.min(frame,count)-1];
    drawn = side === "observer" ? {board,seat:side,sight:null,own:state.tanks,contacts:{}} : {...snapshot,board};
    const label = side === "observer" ? "Observer" : title(side) + " squad";
    const cap = board.roundLimit;
    const target = board.scoreTarget;
    const pilot = side === "observer" ? Object.values(result.pilots).join(" vs ") : result.pilots[side];
    const info = result.sight == null ? "full sight" : result.sight + "-cell sight";
    el("state-label").textContent = final ? (result.winner === "draw" ? "Draw" : title(result.winner) + " wins") : "Round " + frame + " of " + cap;
    el("rule-note").textContent = board.size + " × " + board.size + " · " + info + " · first to " + target + " relay points · " + pilot;
    el("score").textContent = "Red " + state.scores.red + " · Blue " + state.scores.blue;
    slider.max = count+1; slider.value = frame;
    el("timeline-label").textContent = final ? "Final result · " + count + " rounds" : label + " · planning round " + frame + " / " + count;
    el("frame-note").textContent = final ? (result.reason === "round_limit_tie" ? "Round limit · tied under match rules" : reason[result.reason] || name(result.reason)) : "Before both squads move";
    el("roster-label").textContent = final && side !== "observer" ? "Last planning view · R" + count :
      (side === "observer" ? "All units" : title(side) + (diagnostic ? " · radius-8 comparison" : " squad knowledge"));
    el("contact-heading").textContent = diagnostic ? "Radius-8 contact log" : "Contact log";
    el("outcome-title").textContent = previous ? "Round " + previous.number + " resolution" : "Deployment";
    list("outcomes", outcomes(side, previous, before, state, final));
    const orders = final ? [] : Object.entries(rounds[frame-1].orders).filter(([id]) => side === "observer" || id.startsWith(side + "-"));
    const orderLines = [];
    drawn.paths = {}; drawn.targets = {};
    for (const [id, order] of orders) {
      drawn.paths[id] = order.path;
      const allowed = !diagnostic || side === "observer" || snapshot.contacts[order.target]?.status === "visible";
      if (order.target && allowed) drawn.targets[id] = order.target;
      const movement = order.path.length ? "to (" + order.path.at(-1).join(", ") + "), " + order.path.length + (order.path.length === 1 ? " step" : " steps") : "stay";
      orderLines.push(id + " · " + movement + " · " + (order.action === "Hold" ? "hold fire" : "fire" + (allowed ? " at " + order.target : "")) + ".");
    }
    el("orders-title").textContent = final ? "Match result" : label + " · locked orders";
    list("orders-list", final ? [el("state-label").textContent + " · " + (reason[result.reason] || name(result.reason)) + ".",
      ...(side === "observer" ? [] : ["Board shows the last pilot observation, before round " + count + " resolved. Select Observer for the final positions."])] : orderLines);
    renderFork();
    contactsPanel(side,count,final);
    window.SearchBoard.render(el("board"),drawn);
    window.SearchBoard.roster(el("roster"),drawn);
    el("prev").disabled = frame === 1; el("next").disabled = final;
    linkFrame(final);
  }
  function renderFork() {
    const fork = replay?.result.rewind;
    el("fork-panel").hidden = !fork;
    if (!fork) return;
    const point = fork.event.payload;
    const tank = point.tank_id;
    el("fork-note").textContent = tank + " changed its round " + point.round +
      " order. Only the revised timeline counts toward the result.";
    const observer = perspective.value === "observer";
    el("fork-watch").hidden = observer;
    el("fork-compare").hidden = !observer;
    if (!observer) return;
    const n = Number(el("fork-round").value);
    const discarded = fork.discarded.find(row => row.number === n);
    for (const [prefix, row] of [["old",discarded],["new",replay.result.rounds[n-1]]]) {
      const canvas = el("fork-" + prefix + "-map");
      canvas.hidden = !row;
      const line = el("fork-" + prefix);
      if (!row) { line.textContent = "This timeline ended earlier."; continue; }
      const state = row.state;
      const unit = state.tanks[point.tank_id], order = row.orders[point.tank_id];
      const action = !order ? "Out of play" : (order.path.length ? "To " + order.path.at(-1).join(",") : "Stay") +
        (order.action === "Hold" ? " · hold fire" : " · fire at " + order.target);
      line.textContent = action + " · " + tank + " hull " + unit.hull + " · Red " +
        state.scores.red + " / Blue " + state.scores.blue +
        (state.winner ? " · " + (state.winner === "draw" ? "Draw" : title(state.winner) + " wins") : "");
      SearchBoard.render(canvas, {board:replay.result.board, own:state.tanks,
        contacts:{}, sight:null, selected:point.tank_id});
    }
  }
  el("fork-watch").onclick = () => { perspective.value = "observer"; render(); };
  el("fork-round").onchange = renderFork;
  window.addEventListener("resize", renderFork);

  function stop() {
    clearInterval(timer); timer=null; el("auto").textContent="Play";
  }
  function seek(value) {
    stop(); frame = Math.min(replay.result.rounds.length+1,Math.max(1,value)); render();
  }
  async function json(path) {
    const response = await fetch(path);
    if (!response.ok) throw new Error("Could not load " + path + " (" + response.status + ").");
    return response.json();
  }
  function showError(error) {
    el("status").hidden = false; el("status").textContent = error.message;
  }
  async function load(id, at) {
    const token = ++generation;
    stop(); replay=null; drawn=null;
    el("status").hidden=false; el("status").textContent="Loading replay…";
    const item = manifest.games.find(entry => entry.id === id);
    const record = await json(human ? "/api/matches/" + encodeURIComponent(human) + "/replay" : item.file);
    if (generation !== token) return;
    replay=record;
    const contract = record.result.ruleset;
    el("replay-rules").hidden = !contract;
    if (rulesUrl) { URL.revokeObjectURL(rulesUrl); rulesUrl=null; }
    if (contract) {
      const text = JSON.stringify(contract,null,2);
      el("rules-id").textContent = contract.id + " · " + record.result.rulesetSha256.slice(0,12);
      el("rules-document").textContent = text;
      rulesUrl = URL.createObjectURL(new Blob([text],{type:"application/json"}));
      el("rules-download").href = rulesUrl;
    }
    el("fork-round").replaceChildren(...(record.result.rewind?.discarded || []).map(
      row => new Option(String(row.number), String(row.number))));
    const handoff = record.result.handoff;
    el("handoff").hidden = !handoff;
    if (handoff) {
      el("handoff-seats").textContent = `${title(handoff.sourceSeat)} in ${handoff.sourceMatch} wrote this for ${title(handoff.recipientSeat)}.`;
      el("handoff-instruction").textContent = handoff.instruction;
    }
    frame = at === "final" ? record.result.rounds.length+1 : Math.min(record.result.rounds.length+1,Math.max(1,Number.parseInt(at,10) || 1));
    el("status").hidden=true; el("replay").hidden=false; render();
  }
  async function start() {
    manifest = human ? {games:[{id:human,label:"Your completed match"}],playUrl:"./play.html"} : await json("search-index.json");
    const id = human || params.get("game") || manifest.featured || manifest.games[0]?.id;
    if (!manifest.games.some(g => g.id === id)) throw new Error("The requested match is absent from this replay library.");
    for (const entry of manifest.games) game.add(new Option(entry.label,entry.id));
    game.value=id; perspective.value = ["red","blue","observer"].includes(params.get("view")) ? params.get("view") : "red";
    lens.value = params.get("lens") === "sensor" ? "sensor" : "pilot";
    if (manifest.playUrl) { el("play-link").href=manifest.playUrl; el("play-link").hidden=false; }
    el("study-link").hidden=!manifest.study; el("kit-download").hidden=!manifest.kit;
    await load(id, params.get("round"));
  }
  game.addEventListener("change", () => { human=null; load(game.value,1).catch(showError); });
  perspective.addEventListener("change",render); lens.addEventListener("change",render);
  slider.addEventListener("input", () => { if (replay) seek(Number(slider.value)); });
  el("prev").onclick = () => { if (replay) seek(frame-1); };
  el("next").onclick = () => { if (replay) seek(frame+1); };
  el("auto").onclick = () => {
    if (!replay) return;
    if (timer) { stop(); return; }
    if (frame > replay.result.rounds.length) seek(1);
    el("auto").textContent="Pause";
    timer = setInterval(() => {
      frame++; render();
      if (frame > replay.result.rounds.length) stop();
    },1200);
  };
  el("zoom").onchange = () => { el("board").style.width=Number(el("zoom").value)*100+"%"; };
  new ResizeObserver(() => { if (drawn) window.SearchBoard.render(el("board"),drawn); }).observe(el("board"));
  start().catch(showError);
})();
