// Project a completed Freight Exchange recording. Only the hosts control the board.
(() => {
  "use strict";

  const teams = ["red", "blue"];
  const title = s => s[0].toUpperCase() + s.slice(1);
  const unit = id => title(id.replace("-", " "));
  const badge = id => id[0].toUpperCase() + id.slice(-1);
  const coord = p => "(" + p.join(", ") + ")";
  const same = (a, b) => a[0] === b[0] && a[1] === b[1];
  const stages = ["orders", "move", "fire", "score"];
  const emblems = [
    '<path d="M5 5h14v15H5zM9 3h6v4H9zM8 11h8M8 15h5"/>',
    '<path d="m5 5 7 7-7 7M12 5l7 7-7 7"/>',
    '<path d="m12 2 2 6 6-4-3 6 5 2-6 2 4 6-6-4-2 6-2-6-6 4 4-6-6-2 6-2-4-6 6 4z"/>',
    '<path d="m12 3 9 9-9 9-9-9zM12 8l4 4-4 4-4-4z"/>'
  ];

  // A simultaneous step is one beat, even when four separate events describe it.
  function beats(round) {
    const steps = new Set(round.events.filter(e => e.kind === "move" || e.kind === "stop").map(e => e.step));
    const list = [["orders", 0], ...Array.from(steps, step => ["move", step])];
    if (round.events.some(e => e.kind === "shot")) list.push(["fire", 0]);
    return [...list, ["score", 0]];
  }

  function snapshot(before, round, phase, step) {
    const resolved = phase === "fire" || phase === "score";
    const units = [];
    for (const [id, tank] of Object.entries(before.tanks)) {
      if (!(resolved ? round.state : before).tanks[id].hull) continue;
      const path = round.paths[id] || [];
      const position = resolved ? round.state.tanks[id].position :
        path[Math.min(step, path.length) - 1] || tank.position;
      units.push({id, team: id.split("-")[0], position});
    }
    return units;
  }

  function relay(board, team, units) {
    const name = board.enemyRelays[team], cells = board[name];
    const inside = units.filter(u => cells.some(p => same(p, u.position)));
    const gaps = units.filter(u => u.team === team).flatMap(({position:[x,y]}) =>
      cells.map(([a,b]) => Math.abs(a-x) + Math.abs(b-y)));
    const attackers = inside.filter(u => u.team === team);
    return {name, cells, team, attackers, gap: Math.min(...gaps)};
  }

  function describe(e) {
    const who = e.tank_id && unit(e.tank_id);
    switch (e.kind) {
      case "move": return who + " reached " + coord(e.cell);
      case "stop": return who + " stopped before " + coord(e.cell) + " (" + e.reason.replaceAll("_"," ") + ")";
      case "shot":
        if (e.reason === "wall") return "Cover at " + coord(e.cell) + " blocked " + who + "’s shot";
        if (e.reason === "hit") return who + " hit " + unit(e.target) + " for " + e.amount + " hull";
        return unit(e.target) + " was out of range for " + who;
      case "destroyed": return who + " lost its last hull point";
      case "contested": return "A defender blocked " + title(e.team) + "’s point";
      case "score": return title(e.team) + " gained " + e.amount;
      case "result": return "Match ended (" + e.reason.replaceAll("_"," ") + ")";
    }
  }

  function story(phase, step, round, events, pads) {
    const lines = events.map(describe);
    if (phase === "orders") {
      const orders = Object.values(round.orders);
      const moving = orders.filter(o => o.path.length).length;
      return [orders.length + " orders locked", moving ?
        moving + " of " + orders.length + " units plan to move. Each step resolves for both squads together." :
        "Both squads stay in place. A unit can keep scoring without moving."];
    }
    if (phase === "move") {
      const stops = events.filter(e => e.kind === "stop");
      const arrivals = pads.flatMap(p => p.attackers.filter(u =>
        events.some(e => e.tank_id === u.id && e.kind === "move")
      ).map(u => unit(u.id) + " reached " + title(p.name)));
      return ["Movement · step " + step, stops.length ? stops.map(describe).join(". ") + "." :
        arrivals.length ? arrivals.join(". ") + ". Points wait until the round ends." :
        lines.join(". ") + "."];
    }
    if (phase === "fire") {
      const hits = events.filter(e => e.kind === "shot" && e.amount).length;
      return [hits ? (hits === 1 ? "One hit" : hits + " hits") : "No hits", lines.join(". ") + "."];
    }
    const {winner, reason} = round.state;
    const paid = events.filter(e => e.kind === "score");
    const contested = events.filter(e => e.kind === "contested");
    let heading = paid.length === 2 ? "Both squads score" :
      paid.length ? title(paid[0].team) + " scores" : "No relay points";
    if (winner) heading = winner === "draw" ? "Match drawn" : title(winner) + " wins";
    const reasons = {
      simultaneous_relay_target: "Both squads reached the target in the same round.",
      elimination: "Only one squad still has a unit on the board.",
      enemy_relay: "The relay target was reached.",
      mutual_destruction: "Neither squad survived. The points were level.",
      mutual_destruction_points: "Neither squad survived. Points decided the game.",
      round_limit_points: "Points decided the game at the round limit.",
      round_limit_hull: "Remaining hull decided the game at the round limit.",
      round_limit_tie: "The match ended in a draw at the round limit."
    };
    const summary = [...contested.map(describe), ...paid.map(e => {
      const p = pads.find(p => p.team === e.team);
      return p.attackers.map(u => badge(u.id)).join(" + ") + " on " + title(p.name) +
        " earned " + e.amount + (e.amount === 1 ? " point" : " points");
    })];
    if (!winner && paid.length === 1) {
      const other = pads.find(p => p.team !== paid[0].team);
      if (other.gap === 1) summary.push(title(other.team) + " finished one cell short");
    }
    if (!summary.length && !winner) summary.push("Neither squad earned a point on the opposing relay");
    return [heading, [summary.length ? summary.join(". ") + "." : "", reasons[reason] || ""].join(" ").trim()];
  }

  // Both the single-round guide and full-match player use the same event boundaries.
  function project(battle, number, phase, step) {
    const round = battle.rounds[Math.max(1, number)-1];
    const before = number <= 1 ? battle.initial : battle.rounds[number-2].state;
    const scores = phase === "score" ? round.state.scores : before.scores;
    const units = snapshot(before, round, phase, step);
    const events = round.events.filter(e =>
      phase === "move" ? e.step === step && ["move","stop"].includes(e.kind) :
      phase === "fire" ? ["shot","destroyed"].includes(e.kind) :
      phase === "score" && ["score","contested","result"].includes(e.kind)
    );
    const pads = teams.map(team => relay(battle.board, team, units));
    return {round, before, scores, units, events, pads};
  }

  function mount(root, battle, onStep) {
    let number = 0, phase = "", step = 0, list = [], cursor = 0, timer = null;
    root.classList.add("squad-flow");
    // All recording-dependent strings go through textContent, never into markup.
    root.innerHTML = `
      <div class="flow-head"><strong class="flow-round"></strong><span class="flow-score"></span></div>
      <div class="flow-track" role="group" aria-label="Round stages">
        <svg aria-hidden="true" viewBox="0 0 400 44" preserveAspectRatio="none">
          <path d="M0 10H18C31 10 30 22 50 22H350C370 22 369 10 382 10H400"/>
          <path d="M0 34H18C31 34 30 22 50 22H350C370 22 369 34 382 34H400"/>
          <path class="flow-wire" d="M50 22H350" pathLength="3"/>
          <circle class="flow-signal" cx="50" cy="22" r="5"/>
        </svg>
        ${stages.map((stage,i) =>
          `<button data-stage="${stage}"><i aria-hidden="true"><svg viewBox="0 0 24 24">${emblems[i]}</svg></i>${title(stage)}</button>`
        ).join("")}
      </div>
      <div class="flow-story" role="status"><strong></strong><p></p></div>
      <div class="flow-pads"></div>
      <div class="flow-controls">
        <button class="flow-prev" aria-label="Previous event step">←</button>
        <button class="flow-play">Play flow</button>
        <button class="flow-next" aria-label="Next event step">→</button>
        <span class="flow-count"></span>
      </div>
      <details class="flow-log"><summary>Event details</summary><ul></ul></details>`;
    const find = sel => root.querySelector(sel);
    const play = find(".flow-play"), prev = find(".flow-prev"), next = find(".flow-next");
    const buttons = Array.from(root.querySelectorAll("[data-stage]"));
    const tracks = teams.map(team => {
      const lane = document.createElement("div");
      lane.className = "flow-pad flow-" + team;
      lane.innerHTML = '<strong></strong><div aria-hidden="true"></div><span></span>';
      find(".flow-pads").append(lane);
      return lane;
    });

    // Center each relay in a six-cell inset, keeping the original grid coordinates.
    function inset(lane, pad, units, events) {
      const {name, cells, team, attackers, gap} = pad;
      const origin = axis => {
        const values = cells.map(p => p[axis]);
        return Math.floor((Math.min(...values) + Math.max(...values) - 5) / 2);
      };
      const x = origin(0), y = origin(1);
      const grid = lane.querySelector("div");
      const tiles = [];
      const previous = new Map(Array.from(grid.querySelectorAll("b"), el => [el.textContent,el.parentNode.dataset.at]));
      for (let j = y; j < y+6; j++) for (let i = x; i < x+6; i++) {
        const token = document.createElement("i");
        const at = pos => same(pos, [i,j]);
        if (cells.some(at)) token.className = "flow-zone";
        else if (battle.board.walls.some(at)) token.className = "flow-wall";
        const occupant = units.find(u => at(u.position));
        if (occupant) {
          const marker = document.createElement("b");
          marker.className = "flow-" + occupant.team;
          marker.textContent = badge(occupant.id);
          token.dataset.at = [i,j].join(",");
          const last = previous.get(marker.textContent);
          if (last && !matchMedia("(prefers-reduced-motion: reduce)").matches) {
            const [px,py] = last.split(",").map(Number);
            // Only animate a single recorded step. A seek never fabricates a route.
            if (Math.abs(px-i)+Math.abs(py-j) === 1 && grid.dataset.round === String(number)) {
              marker.animate([{transform:"translate("+(px-i)*110+"%,"+(py-j)*110+"%)"}, {transform:"none"}],
                {duration:310, easing:"ease-in-out"});
            }
          }
          token.append(marker);
        }
        tiles.push(token);
      }
      grid.dataset.round = number;
      grid.replaceChildren(...tiles);
      lane.querySelector("strong").textContent = title(team) + " → " + title(name);
      const e = events.find(e => e.team === team && ["score","contested"].includes(e.kind));
      lane.querySelector("span").textContent = e?.kind === "score" ?
        "+" + e.amount + (e.amount === 1 ? " point" : " points") :
        e ? "Contested" : attackers.length ? attackers.map(u => badge(u.id)).join(" + ") + " on relay" :
        Number.isFinite(gap) ? gap + (gap === 1 ? " cell away" : " cells away") : "Squad out";
    }

    function show(roundNumber, stage, moveStep = 0) {
      const round = battle.rounds[Math.max(1, roundNumber)-1];
      if (!round) return;
      const sequence = beats(round);
      let pos = sequence.findIndex(([s,n]) => s === stage && (s !== "move" || n === moveStep));
      if (roundNumber === 0 || stage === "orders") pos = 0;
      if (pos < 0) pos = sequence.findLastIndex(([s]) => stages.indexOf(s) < stages.indexOf(stage));
      pos = Math.max(0, pos);
      if (number === roundNumber && phase && cursor === pos) return;
      number = roundNumber;
      list = sequence;
      cursor = pos;
      [phase, step] = list[cursor];
      const {before, scores, units, events, pads} = project(battle, number, phase, step);
      root.dataset.round = number;
      root.dataset.phase = number ? phase : "deployment";
      root.dataset.step = step;
      find(".flow-round").textContent = number ? "Round " + number : "Deployment";
      find(".flow-score").textContent = "Red " + scores.red + " · Blue " + scores.blue;
      const here = stages.indexOf(phase);
      for (const [i,b] of buttons.entries()) {
        b.disabled = !list.some(([s]) => s === stages[i]);
        b.setAttribute("aria-pressed", String(number > 0 && i === here));
        b.classList.toggle("past", i < here);
      }
      find(".flow-wire").style.strokeDasharray = here + " 4";
      find(".flow-signal").style.transform = "translateX(" + (100*here) + "px)";
      const [heading, text] = number ? story(phase,step,round,events,pads) :
        ["Follow a round", "Watch both squads lock orders, move and check the opposing relay. Gold squares mark the scoring cells."];
      find(".flow-story strong").textContent = heading;
      find(".flow-story p").textContent = text;
      pads.forEach((p,i) => inset(tracks[i],p,units,events));
      const rows = phase === "orders" ?
        Object.entries(round.orders).map(([id,o]) => unit(id) + " · " +
          [before.tanks[id].position,...o.path].map(coord).join(" → ") +
          (o.target ? " · aim at " + unit(o.target) : " · hold fire")) :
        events.map(e => e.kind + " · " + describe(e));
      if (!number) rows.splice(0, rows.length, "The relay views show six cells per side. Distance counts horizontal and vertical cells, ignoring obstacles.");
      if (!rows.length) rows.push("The referee recorded no point or contest this round.");
      find(".flow-log ul").replaceChildren(...rows.map(text => {
        const item = document.createElement("li");
        item.textContent = text;
        return item;
      }));
      prev.disabled = !number || cursor === 0;
      next.disabled = cursor === list.length-1;
      find(".flow-count").textContent = number ? (cursor+1) + " / " + list.length : "";
      play.textContent = timer !== null ? "Pause" : next.disabled ? "Replay flow" : "Play flow";
    }

    function stop() {
      clearTimeout(timer);
      timer = null;
      play.textContent = next.disabled ? "Replay flow" : "Play flow";
    }
    function jump(index) {
      const [stage,n] = list[index];
      show(number || 1, stage, n);
      onStep(number, phase, step);
    }
    function advance() {
      jump(!number || next.disabled ? 0 : cursor+1);
      if (next.disabled) stop();
      else schedule();
    }
    function schedule() {
      timer = setTimeout(advance, phase === "move" ? 1500 : 2350);
      play.textContent = "Pause";
    }
    buttons.forEach(b => b.onclick = () => {
      stop();
      jump(list.findIndex(([s]) => s === b.dataset.stage));
    });
    prev.onclick = () => { stop(); jump(cursor-1); };
    next.onclick = () => { stop(); jump(number ? cursor+1 : 0); };
    play.onclick = () => {
      if (timer !== null) return stop();
      jump(!number || next.disabled ? 0 : cursor);
      schedule();
    };
    function visibility() { if (document.hidden) stop(); }
    document.addEventListener("visibilitychange", visibility);
    show(0, "orders");
    return {show, stop, destroy() {
      stop();
      document.removeEventListener("visibilitychange", visibility);
      root.replaceChildren();
    }};
  }

  window.SquadFlow = {mount, beats, project, story, describe};
})();
