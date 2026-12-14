/* A seekable projection of the referee's ordered public events. */
(() => {
  "use strict";

  function element(tag, className, text) {
    const item = document.createElement(tag);
    if (className) item.className = className;
    if (text !== undefined) item.textContent = text;
    return item;
  }

  const title = value => value.charAt(0).toUpperCase() + value.slice(1);
  const tank = id => title(id.replace("-", " "));
  const cell = ([x, y]) => `(${x}, ${y})`;
  const stops = {
    same_destination: "Multiple tanks claimed that cell.",
    occupied: "The tank ahead did not vacate that cell.",
    swap: "The two tanks attempted to exchange cells."
  };
  const endings = {
    elimination: "Only one squad had a surviving tank.",
    mutual_destruction: "Both squads lost their last tank with the scores tied.",
    mutual_destruction_points: "Both squads lost their last tank. Relay points decided the match.",
    enemy_relay: "The winning squad reached the relay score target.",
    simultaneous_relay_target: "Both squads reached the relay score target.",
    round_limit_points: "The squad with more relay points won at the round limit.",
    round_limit_hull: "Remaining hull decided the match at the round limit.",
    round_limit_tie: "The match ended in a draw at the round limit."
  };

  function describe(event, round, board) {
    const state = round.state;
    const who = event.tank_id ? tank(event.tank_id) : "";
    const where = event.cell ? cell(event.cell) : "";
    if (event.kind === "move") {
      return {kind: "move", label: "Move", text: who + " → " + where,
        detail: `${who} completed step ${event.step} at ${where}.`};
    }
    if (event.kind === "stop") {
      return {kind: "stop", label: "Stop", text: who + " → " + where,
        detail: `${who} could not enter ${where} on step ${event.step}. ${stops[event.reason]} Its route ended at ${cell(state.tanks[event.tank_id].position)}.`};
    }
    if (event.kind === "shot") {
      const from = state.tanks[event.tank_id].position;
      const to = state.tanks[event.target].position;
      const distance = Math.abs(from[0] - to[0]) + Math.abs(from[1] - to[1]);
      const hit = event.reason === "hit";
      const wall = event.reason === "wall";
      const reason = hit ? `The hit dealt ${event.amount} damage.`
        : wall ? `A wall blocked the shot at ${where}.`
        : `The target was outside the weapon's range.`;
      return {kind: hit ? "hit" : "miss", label: hit ? "Hit" : wall ? "Wall" : "Miss",
        text: `${who} → ${tank(event.target)}`,
        detail: `${who} fired from ${cell(from)} at ${tank(event.target)} at ${cell(to)}, ${distance} ${distance === 1 ? "cell" : "cells"} away. ${reason}`};
    }
    if (event.kind === "destroyed") {
      return {kind: "destroyed", label: "Destroyed", text: who + " · " + where,
        detail: `${who} reached zero hull at ${where} after this round’s shots resolved.`};
    }
    if (event.kind === "score" || event.kind === "contested") {
      const owner = event.team === "red" ? "Blue" : "Red";
      const group = title(event.team);
      const scored = event.kind === "score";
      const pad = board[board.enemyRelays[event.team]];
      const occupants = Object.entries(state.tanks)
        .filter(([, unit]) => unit.hull > 0 && pad.some(([x, y]) =>
          x === unit.position[0] && y === unit.position[1]))
        .map(([id, unit]) => `${tank(id)} at ${cell(unit.position)}`);
      return {kind: "relay", label: scored ? "Point" : "Contest",
        text: `${group} at ${owner} home`,
        detail: `${occupants.join(" and ")} occupied ${owner} home after fire. ` + (scored
          ? `${group} earned ${event.amount} relay ${event.amount === 1 ? "point" : "points"}.`
          : `${owner} still had a defender on the pad. ${group} earned no point.`)};
    }
    const winner = state.winner === "draw" ? "Draw" : title(state.winner) + " won";
    return {kind: "result", label: "Finish", text: winner,
      detail: `${winner}. ${endings[event.reason]}`};
  }

  function mount(root, result, onSeek) {
    const rounds = result.rounds.map(round => round.events.map((event, index) => ({
      ...describe(event, round, result.board), index, round: round.number
    })));
    const keyEvents = rounds.flat().filter(event => event.kind !== "move");
    root.classList.add("event-rail");
    const heading = element("div", "event-rail-heading");
    heading.append(element("h2", "", "Match events"));
    const nav = element("div", "event-rail-nav");
    const back = element("button", "", "←");
    const forward = element("button", "", "→");
    for (const [button, label] of [[back, "Previous key event"], [forward, "Next key event"]]) {
      button.type = "button";
      button.setAttribute("aria-label", label);
      button.title = label;
      nav.append(button);
    }
    heading.append(nav);
    const rail = element("div", "event-rail-rounds");
    rail.setAttribute("role", "group");
    rail.setAttribute("aria-label", "Browse events by round");
    [[], ...rounds].forEach((events, number) => {
      const button = element("button", "", number ? "R" + number : "Start");
      button.type = "button";
      button.dataset.round = String(number);
      const keys = events.filter(event => event.kind !== "move");
      const label = number ? `Round ${number} · ${keys.length} key ${keys.length === 1 ? "event" : "events"}` : "Deployment";
      button.setAttribute("aria-label", label);
      button.title = label;
      const marks = element("span", "event-rail-marks");
      marks.setAttribute("aria-hidden", "true");
      for (const event of keys) marks.append(element("i", "event-rail-mark " + event.kind));
      button.append(marks);
      button.addEventListener("click", () => onSeek(number, null));
      rail.append(button);
    });
    const subhead = element("div", "event-rail-subhead");
    const count = element("strong", "event-rail-count");
    const toggle = element("label");
    const movement = element("input", "event-rail-movement");
    movement.type = "checkbox";
    toggle.append(movement, document.createTextNode("Movement steps"));
    subhead.append(count, toggle);
    const list = element("ol", "event-rail-list");
    const detail = element("p", "event-rail-detail");
    detail.setAttribute("role", "status");
    root.replaceChildren(heading, rail, subhead, list, detail);
    let activeRound = -1;
    let activeEvent = null;
    let rows = new Map();

    function visibleEvents() {
      return (rounds[activeRound - 1] || []).filter(event => movement.checked || event.kind !== "move");
    }

    function renderRows() {
      const events = visibleEvents();
      rows = new Map();
      list.replaceChildren();
      count.textContent = activeRound ? "Round " + activeRound : "Deployment";
      toggle.hidden = !activeRound;
      if (!events.length) {
        const all = rounds[activeRound - 1] || [];
        const note = !activeRound ? "Squads are at their starting positions."
          : all.length ? `${all.length} movement ${all.length === 1 ? "step" : "steps"} only.` : "No events recorded this round.";
        list.append(element("li", "event-rail-empty", note));
      }
      for (const event of events) {
        const item = element("li");
        const button = element("button", "event-rail-row");
        button.type = "button";
        button.dataset.round = String(activeRound);
        button.dataset.eventIndex = String(event.index);
        button.setAttribute("aria-pressed", String(event.index === activeEvent));
        button.append(element("span", "event-rail-tag " + event.kind, event.label), element("span", "", event.text));
        button.addEventListener("click", () => onSeek(event.round, event.index));
        rows.set(event.index, button);
        item.append(button);
        list.append(item);
      }
    }

    function adjacent(direction) {
      const boundary = activeEvent ?? -1;
      const matches = event => direction * (event.round - activeRound) > 0 ||
        (event.round === activeRound && direction * (event.index - boundary) > 0);
      return direction > 0 ? keyEvents.find(matches) : keyEvents.findLast(matches);
    }

    function select(number, eventIndex = null) {
      const selected = rounds[number - 1]?.[eventIndex];
      const revealSteps = selected?.kind === "move" && !movement.checked;
      if (revealSteps) movement.checked = true;
      if (activeRound !== number || revealSteps) {
        rail.children[activeRound]?.removeAttribute("aria-current");
        rail.children[number]?.setAttribute("aria-current", "step");
        activeRound = number;
        renderRows();
      }
      rows.get(activeEvent)?.setAttribute("aria-pressed", "false");
      activeEvent = selected?.index ?? null;
      rows.get(activeEvent)?.setAttribute("aria-pressed", "true");
      const description = selected?.detail || "";
      if (detail.textContent !== description) detail.textContent = description;
      detail.hidden = !description;
      back.disabled = !adjacent(-1);
      forward.disabled = !adjacent(1);
    }
    for (const [button, direction] of [[back, -1], [forward, 1]]) {
      button.addEventListener("click", () => {
        const event = adjacent(direction);
        if (event) onSeek(event.round, event.index);
      });
    }
    movement.addEventListener("change", () => {
      renderRows();
      if (!movement.checked && activeEvent !== null && rounds[activeRound - 1][activeEvent].kind === "move") {
        onSeek(activeRound, null);
      }
    });
    select(0);
    return {select};
  }

  window.ReplayEvents = {mount};
})();
