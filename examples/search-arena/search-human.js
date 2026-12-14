(() => {
  "use strict";

  const el = id => document.getElementById(id);
  const board = el("board");
  const orders = el("orders");
  const status = el("play-status");
  const start = el("new-match");
  const submit = el("submit-orders");
  const replay = el("completed-replay");
  const download = el("download-replay");
  const map = el("map-scroll");
  const zoom = el("map-zoom");
  const picker = el("tank-picker");
  const storageKey = "steel-search-current-match";
  let match = null;
  let rulesUrl = null;
  let activeTank = null;
  let busy = false;
  let zoomed = false;
  const drafts = new Map();

  function storage(action, value) {
    try {
      if (action === "get") return sessionStorage.getItem(storageKey);
      if (action === "put") sessionStorage.setItem(storageKey, value);
      else sessionStorage.removeItem(storageKey);
    } catch { /* The match can still be played with storage disabled. */ }
    return null;
  }

  async function api(path, payload) {
    const response = await fetch(path, payload === undefined
      ? {cache: "no-store"}
      : {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(payload)});
    if (!response.headers.get("content-type")?.includes("application/json")) {
      throw new Error("Open the search arena on the local game server to play.");
    }
    const data = await response.json();
    if (!response.ok) {
      const error = new Error(data.error || `Request failed (${response.status}).`);
      error.status = response.status;
      throw error;
    }
    return data;
  }

  function viewPath() {
    return "/api/matches/" + encodeURIComponent(match.id);
  }

  function routeKey(point) {
    return point.join(",");
  }

  function makeOption(value, text) {
    const option = document.createElement("option");
    option.value = value;
    option.textContent = text;
    return option;
  }

  function draw() {
    const obs = match?.observation;
    if (!obs) return;
    const paths = {};
    const targets = {};
    for (const [id, draft] of drafts) {
      const chosen = obs.routes[id]?.find(route => routeKey(route.end) === draft.end);
      if (chosen) paths[id] = chosen.path;
      if (draft.action.startsWith("Attack ")) targets[id] = draft.action.slice(7);
    }
    const reachable = match.finished ? [] : (obs.routes[activeTank] || []).map(route => route.end);
    window.SearchBoard.render(board, {...obs, paths, targets, reachable, selected: activeTank});
    for (const button of picker.children) button.setAttribute("aria-pressed", String(button.value === activeTank));
    for (const group of orders.children) group.classList.toggle("active", group.dataset.tank === activeTank);
  }

  function centerActiveTank() {
    if (!zoomed || !match?.observation || !activeTank) return;
    const [x, y] = window.SearchBoard.centerOf(board, match.observation.own[activeTank].position);
    map.scrollTo(x - map.clientWidth / 2, y - map.clientHeight / 2);
  }

  function chooseTank(id) {
    const changed = activeTank !== id;
    activeTank = id;
    draw();
    if (changed) centerActiveTank();
  }

  function updateButtons() {
    start.disabled = busy;
    el("use-undo").disabled = busy;
    submit.disabled = busy || !match || match.finished;
    orders.querySelectorAll("fieldset").forEach(group => { group.disabled = busy; });
    for (const button of picker.children) button.disabled = busy;
  }

  function actionChoices(tank, end) {
    const prefix = end + " ";
    return (match.options[tank] || []).filter(label => label.startsWith(prefix));
  }

  function updateTank(tank, group) {
    const obs = match.observation;
    const draft = drafts.get(tank);
    const route = obs.routes[tank].find(r => routeKey(r.end) === draft.end);
    const action = group.querySelector(".order-action");
    const allowed = actionChoices(tank, draft.end);
    const suffix = draft.action || "Hold";
    const chosen = allowed.find(value => value === draft.end + " " + suffix) || allowed[0];
    action.replaceChildren();
    for (const label of allowed) {
      const effect = label.slice(draft.end.length + 1);
      action.append(makeOption(effect, effect === "Hold" ? "Hold fire" : effect.replace("Attack ", "Fire at ")));
    }
    draft.action = chosen.slice(draft.end.length + 1);
    action.value = draft.action;
    group.querySelector(".order-destination").value = draft.end;
    const target = draft.action.startsWith("Attack ") ? draft.action.slice(7) : null;
    const advice = group.querySelector(".order-hint");
    const targets = route.shotIfEnemyStays || [];
    if (target) {
      advice.textContent = targets.includes(target)
        ? "Target is in weapon range from this destination if it stays in place."
        : "Shot needs the target to move into clear weapon range.";
    } else if (targets.length && allowed.length > 1) {
      advice.textContent = "Clear shot at " + targets.join(", ") + " if the target stays here.";
    } else {
      advice.textContent = route.path.length
        ? `Route costs ${route.path.length * match.ruleset.tuning.step_cost} pressure. Fire resolves after movement.`
        : "This order stays in the current cell.";
    }
    draw();
  }

  function labelledSelect(group, name, className, tank) {
    const label = document.createElement("label");
    label.textContent = name;
    const select = document.createElement("select");
    select.className = className;
    select.id = tank + "-" + className;
    label.htmlFor = select.id;
    label.append(select);
    group.append(label);
    return select;
  }

  function buildOrders() {
    const obs = match.observation;
    orders.replaceChildren();
    picker.replaceChildren();
    drafts.clear();
    if (match.finished) return;
    const living = Object.keys(match.options);
    if (!living.includes(activeTank)) activeTank = living[0];
    for (const tank of living) {
      const switcher = document.createElement("button");
      switcher.type = "button";
      switcher.value = tank;
      switcher.textContent = "Red " + tank.split("-")[1];
      switcher.setAttribute("aria-label", "Select " + tank);
      switcher.addEventListener("click", () => chooseTank(tank));
      picker.append(switcher);
      const group = document.createElement("fieldset");
      group.dataset.tank = tank;
      const legend = document.createElement("legend");
      legend.textContent = tank + " · " + obs.own[tank].loadout;
      group.append(legend);
      const condition = document.createElement("small");
      const unit = obs.own[tank];
      condition.textContent = `Hull ${unit.hull}/${unit.max_hull} · Pressure ${unit.pressure} · Firing costs ${unit.attack_cost}`;
      group.append(condition);
      const destination = labelledSelect(group, "Destination", "order-destination", tank);
      const current = routeKey(obs.own[tank].position);
      for (const route of obs.routes[tank]) {
        const key = routeKey(route.end);
        const unit = route.path.length === 1 ? "step" : "steps";
        const text = key === current ? `Stay at ${key}` : `(${key}) · ${route.path.length} ${unit}`;
        destination.append(makeOption(key, text));
      }
      const draft = {end: current, action: "Hold"};
      drafts.set(tank, draft);
      const action = labelledSelect(group, "After moving", "order-action", tank);
      const hint = document.createElement("p");
      hint.className = "order-hint";
      group.append(hint);
      group.addEventListener("focusin", () => chooseTank(tank));
      destination.addEventListener("change", () => {
        activeTank = tank;
        draft.end = destination.value;
        updateTank(tank, group);
      });
      action.addEventListener("change", () => {
        activeTank = tank;
        draft.action = action.value;
        updateTank(tank, group);
      });
      orders.append(group);
      updateTank(tank, group);
    }
  }

  function lastRound(previous, next) {
    const log = el("last-round-events");
    log.replaceChildren();
    el("last-round").hidden = true;
    if (!previous?.observation || previous.id !== next.id) return;
    const old = previous.observation;
    const now = next.observation;
    const observations = [];
    if (now && old.round + 1 === now.round) {
      for (const [id, unit] of Object.entries(now.own)) {
        const before = old.own[id];
        if (!before.hull) continue;
        const parts = [];
        const moved = routeKey(before.position) !== routeKey(unit.position);
        parts.push(moved ? "moved to (" + unit.position.join(", ") + ")" : "stayed at (" + unit.position.join(", ") + ")");
        if (before.hull > unit.hull) parts.push(unit.hull === 0 ? "destroyed" : "lost " + (before.hull - unit.hull) + " hull");
        observations.push(id + " " + parts.join(" · ") + ".");
      }
      for (const [id, contact] of Object.entries(now.contacts)) {
        const earlier = old.contacts[id];
        if (contact.status === "visible" && earlier?.status !== "visible") observations.push(id + " spotted at (" + contact.position.join(", ") + ").");
        if (contact.status === "lastSeen" && earlier?.status === "visible") observations.push("Contact lost with " + id + ". Last seen in round " + contact.seenRound + ".");
      }
    }
    for (const team of ["red", "blue"]) {
      const delta = (now?.scores || next.scores)[team] - old.scores[team];
      if (delta > 0) observations.push((team === "red" ? "Red" : "Blue") + " scored on the enemy relay (+" + delta + ").");
    }
    for (const line of observations) {
      const item = document.createElement("li");
      item.textContent = line;
      log.append(item);
    }
    el("last-round").hidden = !observations.length;
  }

  function renderUndoChoice() {
    const undo = match?.undo;
    if (!undo || !el("undo-editor").open) return;
    const target = undo.available.find(item => item.round === Number(el("undo-round").value));
    if (!target) return;
    const [end,action,enemy] = el("undo-choice").value.split(" ");
    const route = target.routes.find(r => routeKey(r.end) === end);
    window.SearchBoard.render(el("undo-board"), {
      board:undo.board, own:target.own, contacts:target.contacts, sight:undo.sight,
      selected:undo.tank, paths:{[undo.tank]:route?.path || []},
      targets:action === "Attack" ? {[undo.tank]:enemy} : {}
    });
  }

  function loadUndoRound() {
    const target = match.undo.available.find(item => item.round === Number(el("undo-round").value));
    if (!target) return;
    el("undo-original").textContent = "Recorded order · " + target.original;
    el("undo-choice").replaceChildren(...target.options.map(label => makeOption(label, label)));
    renderUndoChoice();
  }

  function showUndo() {
    const undo = match.undo;
    el("undo-panel").hidden = !undo;
    if (!undo) return;
    const name = undo.tank;
    const editor = el("undo-editor");
    editor.open = false;
    editor.hidden = !undo.available.length;
    el("undo-state").textContent = undo.spent ? name + " used its charge." :
      name + " · 1 charge · last " + undo.window + (undo.window === 1 ? " round." : " rounds.") +
      (undo.available.length ? "" : " No eligible order yet.");
    el("undo-round").replaceChildren(...undo.available.slice().reverse().map(
      item => makeOption(String(item.round), "Round " + item.round)));
    if (undo.available.length) loadUndoRound();
  }

  el("undo-round").onchange = loadUndoRound;
  el("undo-choice").onchange = renderUndoChoice;
  el("undo-editor").ontoggle = renderUndoChoice;
  new ResizeObserver(renderUndoChoice).observe(el("undo-board").parentElement);
  el("use-undo").onclick = () => void run(async () => {
    const path = viewPath(), round = Number(el("undo-round").value);
    try {
      show(await api(path + "/rewind", {round, choice: el("undo-choice").value, head: match.undo.head}));
      el("last-round").hidden = true;
      status.textContent = "Replayed round " + round + ". " +
        (match.finished ? "Match complete." : "Planning round " + match.round + ".");
    } catch (error) {
      if (error.status !== 409) throw error;
      show(await api(path));
      status.textContent = "The timeline changed. The current board is loaded.";
    }
  });

  function show(next) {
    if (!match) {
      const {size, sight, round_limit, rewind_window_rounds} = next.ruleset;
      for (const [id, value, label] of [
        ["arena-size", size, size + " × " + size],
        ["sight", sight, sight === null ? "Open" : sight + " cells"],
        ["round-limit", round_limit, round_limit + " rounds"],
        ["rewind-window", rewind_window_rounds, rewind_window_rounds + " rounds"]
      ]) {
        const select = el(id);
        if (![...select.options].some(option => option.value === String(value))) {
          select.add(makeOption(String(value), label));
        }
        select.value = String(value);
      }
    }
    lastRound(match, next);
    match = next;
    if (rulesUrl) URL.revokeObjectURL(rulesUrl);
    rulesUrl = URL.createObjectURL(new Blob([JSON.stringify(match.ruleset,null,2)],{type:"application/json"}));
    el("save-rules").href = rulesUrl;
    const tuning = match.ruleset.tuning;
    el("play-help").textContent = "An occupied enemy relay earns " + tuning.relay_points +
      " per round. " + (tuning.contested_blocks_scoring ? "A defender stops scoring. " : "A defender can share the relay. ") +
      "First to " + tuning.score_target + " points wins. Both squads move before firing.";
    storage("put", match.id);
    el("state-label").textContent = match.finished ? "Match complete" : "Round " + match.round + " of " + match.observation.board.roundLimit;
    const scores = match.observation?.scores || match.scores;
    el("score").textContent = `Red ${scores.red} · Blue ${scores.blue}`;
    if (match.finished) {
      const outcome = match.winner === "draw" ? "Draw" : (match.winner === "red" ? "Red wins" : "Blue wins");
      status.textContent = outcome + " · " + String(match.reason || "match complete").replaceAll("_", " ") + ".";
      replay.href = "search.html?" + new URLSearchParams({match: match.id});
      download.href = viewPath() + "/replay";
      download.download = "steel-search-" + match.id + ".json";
      el("roster").replaceChildren();
      el("arena-detail").textContent = "Open the replay to inspect the final board and both squads’ orders.";
    } else {
      const obs = match.observation;
      el("arena-detail").textContent = obs.board.size + " × " + obs.board.size + " · Sight " + (obs.sight ?? "open") + " · Blue scripted pilot";
      status.textContent = "Select a red tank, then tap a marked cell or choose a destination below.";
      board.style.setProperty("--detail-width", (obs.board.size * 28 + 48) + "px");
      window.SearchBoard.roster(el("roster"), obs);
      replay.removeAttribute("href");
      download.removeAttribute("href");
    }
    replay.hidden = !match.finished;
    download.hidden = !match.finished;
    map.hidden = match.finished;
    el("map-controls").hidden = match.finished;
    el("map-legend").hidden = match.finished;
    el("play-help").hidden = match.finished;
    el("knowledge-panel").hidden = match.finished;
    submit.hidden = match.finished;
    buildOrders();
    showUndo();
    draw();
    centerActiveTank();
    updateButtons();
  }

  async function run(operation) {
    if (busy) return;
    busy = true;
    updateButtons();
    try {
      await operation();
    } catch (error) {
      status.textContent = error.message;
    } finally {
      busy = false;
      updateButtons();
    }
  }

  async function createMatch() {
    const size = Number(el("arena-size")?.value || 48);
    const sight = el("sight").value === "null" ? null : Number(el("sight").value);
    const roundLimit = Number(el("round-limit").value);
    status.textContent = "Starting match…";
    const rewindWindowRounds = Number(el("rewind-window").value);
    const text = el("rules-overlay").value.trim();
    let ruleset;
    try { ruleset = text ? JSON.parse(text) : {}; }
    catch { throw new Error("The rules overlay must be valid JSON."); }
    const next = await api("/api/matches", {size, ...(sight === null ? {} : {sight}), roundLimit,
      ruleset: sight === null && ruleset && typeof ruleset === "object" && !Array.isArray(ruleset)
        ? {sight: null, ...ruleset} : ruleset,
      ...(rewindWindowRounds ? {rewindWindowRounds} : {})});
    activeTank = null;
    setZoom(false);
    show(next);
  }

  board.addEventListener("click", event => {
    if (!match || busy || match.finished) return;
    const cell = window.SearchBoard.cellAt(board, event);
    if (!cell) return;
    const key = routeKey(cell);
    const obs = match.observation;
    const clickedTank = Object.keys(match.options).find(tank => routeKey(obs.own[tank].position) === key);
    if (clickedTank && clickedTank !== activeTank) {
      chooseTank(clickedTank);
      status.textContent = "Choose a destination for " + activeTank + ".";
      return;
    }
    const draft = drafts.get(activeTank);
    if (!draft || !obs.routes[activeTank].some(route => routeKey(route.end) === key)) {
      status.textContent = "That cell is outside the available routes for " + activeTank + ".";
      return;
    }
    draft.end = key;
    updateTank(activeTank, orders.querySelector(`[data-tank="${activeTank}"]`));
    status.textContent = `${activeTank} destination (${key}). Orders are ready to edit or lock.`;
  });

  function setZoom(enabled) {
    zoomed = enabled;
    map.classList.toggle("zoomed", enabled);
    zoom.textContent = enabled ? "Show full map" : "Zoom to tank";
    zoom.setAttribute("aria-pressed", String(enabled));
    draw();
    centerActiveTank();
    if (!enabled) map.scrollTo(0, 0);
  }

  zoom.addEventListener("click", () => setZoom(!zoomed));

  start.addEventListener("click", () => { void run(createMatch); });
  submit.addEventListener("click", () => {
    void run(async () => {
      const choices = {};
      for (const [tank, draft] of drafts) choices[tank] = draft.end + " " + draft.action;
      const path = viewPath();
      status.textContent = "Resolving simultaneous orders…";
      try {
        show(await api(path + "/orders", {round: match.round, choices, ...(match.branch ? {branch:match.branch} : {})}));
      } catch (error) {
        if (error.status !== 409) throw error;
        show(await api(path));
        status.textContent = "This round already advanced. The current board is loaded.";
      }
    });
  });

  new ResizeObserver(draw).observe(board.parentElement);
  void run(async () => {
    const preset = new URLSearchParams(location.search).get("rewind");
    if (["0","1","2","3","4"].includes(preset)) el("rewind-window").value = preset;
    const saved = storage("get");
    if (saved) {
      try { show(await api("/api/matches/" + encodeURIComponent(saved))); return; }
      catch (error) {
        if (error.status !== 403 && error.status !== 404) throw error;
        storage("clear");
      }
    }
    await createMatch();
  });
})();
