(() => {
  "use strict";

  const types = {
    setup: "Match setup", observation: "Observation", plan: "Planning receipt",
    order: "Order", lock: "Order lock", resolve: "Referee", event: "Game event", state: "State",
    briefing: "Briefing", context: "Prior history"
  };
  const sides = ["red", "blue"];
  const relations = {cause:"Workflow cause", input:"Input", output:"Output", contains:"Round member", rule:"Rule link"};
  const sideName = side => side === "red" ? "Red" : "Blue";
  const el = (tag, className, text) => {
    const item = document.createElement(tag);
    if (className) item.className = className;
    if (text !== undefined) item.textContent = text;
    return item;
  };
  const toggle = (label, className) => {
    const item = el("details", className);
    item.append(el("summary", "", label));
    return item;
  };

  function mount(root, graph, onSelect) {
    if (!Array.isArray(graph.nodes) || !Array.isArray(graph.edges)) {
      throw Error("The workflow trace is missing its nodes or connections.");
    }
    const nodes = new Map(graph.nodes.map(node => [node.id, node]));
    const upstream = new Map(), downstream = new Map(), groups = new Map();
    for (const node of nodes.values()) {
      upstream.set(node.id, []);
      downstream.set(node.id, []);
      if (!groups.has(node.round)) groups.set(node.round, []);
      groups.get(node.round).push(node);
    }
    for (const edge of graph.edges) {
      if (!nodes.has(edge.from) || !nodes.has(edge.to)) throw Error("Missing linked trace node.");
      upstream.get(edge.to).push(edge);
      downstream.get(edge.from).push(edge);
    }
    root.classList.add("rt-root");
    const head = el("div", "rt-head");
    head.append(el("h2", "", "Workflow trace"));
    const roundLabel = el("label", "rt-round", "Round ");
    const picker = el("select", "rt-picker");
    picker.setAttribute("aria-label", "Workflow round");
    for (let i = 0; i <= graph.roundCount; i++) {
      picker.add(new Option(i ? String(i) : "Deployment", String(i)));
    }
    roundLabel.append(picker);
    head.append(roundLabel);
    const body = el("div", "rt-body");
    const flow = el("div", "rt-flow"), inspector = el("div", "rt-inspector");
    flow.setAttribute("role", "group");
    flow.setAttribute("aria-label", "Round workflow");
    inspector.setAttribute("role", "region");
    inspector.setAttribute("aria-label", "Selected trace node");
    body.append(flow, inspector);
    root.replaceChildren(head, body);

    let active = "", shownRound = -1;
    const buttons = new Map();
    const openGroups = new Set();

    function go(id) {
      const node = nodes.get(id);
      if (!node) return;
      select(node.round, Number.isInteger(node.eventIndex) ? node.eventIndex : null, id);
      onSelect(node.round, Number.isInteger(node.eventIndex) ? node.eventIndex : null, id);
    }
    picker.onchange = () => go(Number(picker.value) ? "r" + picker.value + ":observation" : "setup");

    function card(node, caption) {
      const button = el("button", "rt-card");
      button.type = "button";
      button.dataset.traceNode = node.id;
      button.dataset.kind = node.kind;
      const side = node.team || (node.tank || "").split("-")[0];
      if (sides.includes(side)) button.dataset.team = side;
      if (caption) button.append(el("span", "rt-caption", caption));
      button.append(el("span", "rt-label", node.label));
      button.onclick = () => go(node.id);
      buttons.set(node.id, button);
      return button;
    }

    function grouped(label, key, className) {
      const detail = toggle(label, className);
      detail.open = openGroups.has(key);
      detail.addEventListener("toggle", () => {
        if (detail.open) openGroups.add(key);
        else openGroups.delete(key);
      });
      return detail;
    }

    function roundDiagram(round) {
      shownRound = round;
      buttons.clear();
      const visibleRound = Math.max(1, round);
      const prefix = "r" + visibleRound + ":";
      const current = groups.get(visibleRound) || [];
      const block = document.createDocumentFragment();
      const prior = visibleRound > 1 ? nodes.get("r" + (visibleRound - 1) + ":state") : nodes.get("setup");
      const priorCard = card(prior, visibleRound > 1 ? "Previous output" : "Match");
      priorCard.classList.add("rt-setup");
      block.append(priorCard);
      const observation = nodes.get(prefix + "observation");
      if (!observation) {
        flow.replaceChildren(block);
        return;
      }
      const entry = el("div", "rt-step rt-entry");
      entry.append(card(observation, "Round " + visibleRound + " input"));
      block.append(entry);
      const lanes = el("div", "rt-lanes");
      for (const side of sides) {
        const planning = nodes.get(prefix + "plan:" + side);
        if (!planning) continue;
        const lane = el("div", "rt-lane");
        lane.dataset.team = side;
        const context = upstream.get(planning.id).find(edge => nodes.get(edge.from).kind === "context");
        if (context && visibleRound === 1) {
          const briefing = el("div", "rt-briefing");
          briefing.append(el("span", "rt-caption", "Additional pilot input"));
          const inputs = (groups.get(0) || []).filter(node => node.kind !== "setup" && (!node.team || node.team === side));
          for (const input of inputs) briefing.append(card(input));
          lane.append(briefing);
        }
        lane.append(card(planning, sideName(side) + " pilot"));
        const orders = downstream.get(planning.id).map(edge => nodes.get(edge.to))
          .filter(node => node.kind === "order");
        const branch = grouped(orders.length + (orders.length === 1 ? " order" : " orders") + " and locks",
          prefix + side, "rt-orders");
        for (const order of orders) {
          const pair = el("div", "rt-command");
          pair.append(card(order));
          const locks = downstream.get(order.id).map(edge => nodes.get(edge.to))
            .filter(node => node.kind === "lock");
          for (const lock of locks) pair.append(card(lock));
          branch.append(pair);
        }
        lane.append(branch);
        lanes.append(lane);
      }
      block.append(lanes);
      const resolved = nodes.get(prefix + "resolve");
      const join = el("div", "rt-step rt-join");
      const lockCount = upstream.get(resolved.id).filter(edge => nodes.get(edge.from).kind === "lock").length;
      join.append(card(resolved, lockCount + " accepted locks converge"));
      block.append(join);
      const events = current.filter(node => node.kind === "event").sort((a,b) => a.eventIndex - b.eventIndex);
      const rounds = grouped(events.length + " recorded events", prefix + "events", "rt-effects");
      const eventList = el("ol", "rt-effect-list");
      for (const node of events) {
        const row = el("li");
        row.append(card(node));
        eventList.append(row);
      }
      rounds.append(eventList);
      const outputs = el("div", "rt-outputs");
      const after = nodes.get(prefix + "state");
      outputs.append(rounds, card(after, "Round " + visibleRound + " output"));
      block.append(outputs);
      flow.replaceChildren(block);
    }

    function relationships(node, direction) {
      const incoming = direction === "from";
      const adjacent = incoming ? upstream : downstream;
      const links = adjacent.get(node.id);
      if (!links.length) return null;
      const name = incoming ? "Upstream" : "Downstream";
      const group = toggle(name + " · " + links.length, "rt-links");
      group.open = true;
      const expanded = new Map();
      function branch(parent) {
        const list = el("ul");
        for (const edge of adjacent.get(parent.id)) {
          const other = nodes.get(edge[direction]);
          const row = el("li");
          const button = el("button", "rt-relation");
          button.type = "button";
          button.dataset.traceLink = other.id;
          button.dataset.relation = edge.kind;
          button.append(el("span", "rt-rel-label", (relations[edge.kind] || edge.kind) + " · " + edge.label),
            el("span", "rt-rel-node", other.label + (parent.round !== other.round ? " · R" + other.round : "")));
          button.onclick = () => {
            go(other.id);
            buttons.get(other.id)?.focus({preventScroll:true});
          };
          row.append(button);
          if (adjacent.get(other.id).length && other.id !== node.id) {
            const expand = el("button", "rt-expand", "+");
            expand.type = "button";
            expand.dataset.traceExpand = other.id;
            const setExpanded = open => {
              expand.setAttribute("aria-expanded", String(open));
              const label = (open ? "Collapse " : "Expand ") + name.toLowerCase() + " links for " + other.label;
              expand.setAttribute("aria-label", label);
              expand.title = label;
              expand.textContent = open ? "−" : "+";
            };
            setExpanded(false);
            expand.onclick = () => {
              const opened = expanded.get(other.id);
              if (opened === expand) {
                row.querySelector(":scope > ul").remove();
                expanded.delete(other.id);
                setExpanded(false);
              } else if (opened?.isConnected) {
                opened.focus();
              } else {
                expanded.set(other.id, expand);
                row.append(branch(other));
                setExpanded(true);
              }
            };
            row.append(expand);
          }
          list.append(row);
        }
        return list;
      }
      group.append(branch(node));
      return group;
    }

    function inspect(node) {
      const contents = document.createDocumentFragment();
      const heading = el("div", "rt-info-heading");
      heading.append(el("span", "rt-caption", types[node.kind] || node.kind), el("h3", "", node.label));
      contents.append(heading, el("p", "rt-provenance", node.source));
      const d = node.detail;
      const summary = el("dl", "rt-fields");
      const fact = (name, value) => {
        if (value !== null && value !== undefined) summary.append(el("dt", "", name), el("dd", "", value));
      };
      if (node.kind === "plan") {
        fact("Provider", d.provider);
        fact("Tanks", d.tanks?.join(", "));
        if (Number.isInteger(d.contextBytes)) fact("Prior history", d.contextBytes.toLocaleString() + " bytes");
      } else if (node.kind === "order") {
        if (d.order?.path?.length) fact("Route", d.order.path.map(cell => "(" + cell.join(", ") + ")").join(" → "));
        fact("Target", d.order?.target);
        fact("Route cost", d.plannedPressureCost);
      } else if (node.kind === "briefing" && d.questions) {
        for (const [key, question] of Object.entries(d.questions)) fact(key, question);
      } else if (node.kind === "event") {
        fact("Event", node.eventIndex + 1);
        fact("Step", d.step);
        fact("Result", d.reason);
      }
      const archiveEvidence = graph.archiveEvidenceVersion === "head-to-head-receipts.v1";
      if (archiveEvidence) {
        if (Number.isInteger(d.rematchArchiveBytes)) {
          fact("Rematch archive", d.rematchArchiveBytes.toLocaleString() + " bytes");
          fact("Opened meetings", d.openedHeadToHeadGames?.join(", ") || "None");
        }
        if (node.kind === "briefing" && Array.isArray(d.selected)) {
          fact("Opened meetings", d.selected.join(", ") || "None");
        }
      }
      if (summary.childElementCount) contents.append(summary);
      if (archiveEvidence && typeof d.request === "string" &&
          d.request.startsWith("archive-evidence/" + graph.caseId + "/") &&
          /^archive-evidence\/[a-f0-9]{64}\/(?:red-choice|blue-choice|r\d+-(?:red|blue))\.json$/.test(d.request)) {
        const raw = el("a", "", "Read submitted request and answer");
        raw.href = d.request;
        contents.append(raw);
      }
      const facts = toggle("Node data", "rt-data");
      facts.append(el("pre", "", JSON.stringify(node.detail, null, 2)));
      for (const direction of ["from","to"]) {
        const section = relationships(node, direction);
        if (section) contents.append(section);
      }
      contents.append(facts);
      inspector.replaceChildren(contents);
    }

    function select(round, eventIndex, nodeId) {
      const n = Number.isInteger(round) && round >= 0 && round <= graph.roundCount ? round : 0;
      const fallback = n === 0 ? "setup" : Number.isInteger(eventIndex) ? "r" + n + ":e" + eventIndex : "r" + n + ":state";
      const node = nodes.get(nodeId) || nodes.get(fallback) || nodes.get(n ? "r" + n + ":state" : "setup");
      if (!node || node.id === active) return;
      const previous = buttons.get(active);
      if (previous) previous.removeAttribute("aria-current");
      const changingRound = shownRound !== node.round;
      if (changingRound) roundDiagram(node.round);
      active = node.id;
      picker.value = String(node.round);
      root.dataset.traceSelected = node.id;
      const selected = buttons.get(node.id);
      if (selected) {
        const branch = selected.closest("details");
        if (branch) branch.open = true;
        selected.setAttribute("aria-current", "true");
        const list = selected.closest(".rt-effect-list");
        if (list) {
          const cardBox = selected.getBoundingClientRect(), listBox = list.getBoundingClientRect();
          if (cardBox.top < listBox.top) list.scrollTop += cardBox.top - listBox.top;
          else if (cardBox.bottom > listBox.bottom) list.scrollTop += cardBox.bottom - listBox.bottom;
        }
      }
      inspect(node);
    }
    select(0, null, "setup");
    return {select};
  }

  window.ReplayTrace = {mount};
})();
