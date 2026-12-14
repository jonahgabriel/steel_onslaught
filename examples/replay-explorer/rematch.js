"use strict";

(() => {
  const byId = id => document.getElementById(id);
  const seats = ["red", "blue"];
  const colors = ["#7fdfd0", "#f4ad82"];
  const other = seat => seat === "red" ? "blue" : "red";
  const pretty = value => String(value).replaceAll("_", " ");
  const element = (tag, text, cls) => {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (cls) node.className = cls;
    return node;
  };
  const option = (value, label) => new Option(label, value);
  const selected = { pair: "", team: "", left: "", right: "", round: 1 };
  const games = new Map(), pairs = new Map(), caseIds = new Map();
  function identity(game) {
    return JSON.stringify(seats.map(s => game.teams[s].id).sort());
  }
  function seatOf(game) {
    return game.teams.red.id === selected.team ? "red" : "blue";
  }
  function view(game) { return game.teams[seatOf(game)]; }
  function flip(cell, board, rotate) {
    return rotate ? cell.map(value => board.size - 1 - value) : cell;
  }
  function roundOf(team, n) { return team.rounds[n - 1]; }
  function orderAt(record, slot) { return record?.orders.find(o => o.slot === slot); }
  function compareRounds(left, right, n) {
    const a = roundOf(view(left), n), b = roundOf(view(right), n);
    const changes = [], absent = [];
    if (a && b) {
      for (const slot of [1, 2]) {
        const x = orderAt(a, slot), y = orderAt(b, slot);
        if (x && y && x.signature !== y.signature) changes.push(slot);
        if (Boolean(x) !== Boolean(y)) absent.push(slot);
      }
    }
    return { a, b, changes, absent };
  }
  function firstChange(left, right) {
    for (let n = 1; n <= Math.min(left.roundCount, right.roundCount); n++) {
      if (compareRounds(left, right, n).changes.length) return n;
    }
    return null;
  }
  function labelGame(game, group) {
    const seat = seatOf(game);
    const same = group.filter(g => g.season === game.season && seatOf(g) === seat);
    const count = same.length > 1 ? " · " + (same.indexOf(game) + 1) + " of " + same.length : "";
    return game.season + " · " + seat + " seat" + count;
  }
  function linkTo(game, round, node) {
    const query = new URLSearchParams({ game: game.id });
    if (round) query.set("round", String(round));
    if (node) query.set("node", node);
    return "replay.html?" + query;
  }
  function outcome(game) {
    const winner = game.teams[game.winner];
    return (winner ? winner.id + " wins" : "Draw") + " · " + game.roundCount + " rounds · " + pretty(game.reason);
  }
  function setPair(key, team, leftId, rightId) {
    const group = pairs.get(key);
    selected.pair = key;
    const initial = group[0];
    const ids = seats.map(s => initial.teams[s].id);
    selected.team = ids.includes(team) ? team : ids[0];
    const left = group.find(g => g.id === leftId) || initial;
    const right = group.find(g => g.id === rightId && g !== left)
      || group.find(g => g !== left && g.season !== left.season && seatOf(g) === seatOf(left))
      || group.find(g => g !== left);
    selected.left = left.id;
    selected.right = right.id;
    byId("pair").value = key;
    byId("team").replaceChildren(...ids.map(id => option(id, id)));
    byId("team").value = selected.team;
    for (const key of ["left", "right"]) {
      const select = byId(key);
      select.replaceChildren(...group.map(g => option(g.id, labelGame(g, group))));
      select.value = selected[key];
    }
  }
  function defaultRound() {
    return firstChange(games.get(selected.left), games.get(selected.right)) || 1;
  }
  function orderAction(order) {
    return order.action === "Attack" ? "Attack enemy slot " + order.targetSlot : "Hold fire";
  }
  function route(order, team, board) {
    return order.path.map(cell => flip(cell, board, team.rotated).join(",")).join(";");
  }
  function changeText(left, right, comparison) {
    const { a, b, changes, absent } = comparison;
    if (!a || !b) return "Only one match reached this round.";
    const statements = changes.map(slot => {
      const x = orderAt(a, slot), y = orderAt(b, slot);
      const changedRoute = route(x, view(left), left.board) !== route(y, view(right), right.board);
      const fireChanged = x.action !== y.action || x.targetSlot !== y.targetSlot;
      const reasons = [];
      if (changedRoute) reasons.push("route changed");
      if (fireChanged) reasons.push(orderAction(x) + " → " + orderAction(y));
      return "Slot " + slot + " · " + (reasons.join(" · ") || "order changed");
    });
    if (!changes.length) statements.push("All slots present in both matches gave the same normalized orders.");
    if (absent.length) statements.push("Only one match has an order for " + absent.map(s => "slot " + s).join(", ") + ".");
    return statements.join("   /   ");
  }
  function ordersTable(game, team, record) {
    const list = element("div", undefined, "orders");
    for (const slot of [1, 2]) {
      const row = element("div", undefined, "order");
      const order = orderAt(record, slot);
      row.append(element("span", "Slot " + slot, "slot " + (slot === 1 ? "one" : "two")));
      if (!order) row.append(element("span", "No locked order", "inactive"));
      else {
        const link = element("a", orderAction(order));
        link.href = linkTo(game, record.number, order.node);
        link.dataset.slot = String(slot);
        link.setAttribute("aria-label", team.id + " slot " + slot + " · " + orderAction(order) + " · open locked order in " + game.season);
        const steps = order.path.length;
        const end = order.path.at(-1) || order.start;
        const coordinates = "(" + order.start.join(", ") + ") → (" + end.join(", ") + ")";
        row.append(link, element("small", steps + (steps === 1 ? " step" : " steps") + " · replay cells " + coordinates));
      }
      list.append(row);
    }
    return list;
  }
  function card(game, name) {
    const team = view(game), round = roundOf(team, selected.round);
    const article = element("article", undefined, "encounter");
    article.dataset.game = game.id;
    const head = element("div", undefined, "enc-head");
    head.append(element("p", name + " · " + seatOf(game) + " seat", "role"),
      element("h3", game.season), element("p", outcome(game), "conclusion"));
    article.append(head);
    if (!round) {
      article.append(element("p", "Match ended in round " + game.roundCount + ".", "missing"));
      return article;
    }
    const board = element("canvas", undefined, "board");
    board.setAttribute("role", "img");
    board.setAttribute("aria-label", team.id + " opening positions and ordered routes for round " + selected.round + ". The orders and endpoints are listed below.");
    board.dataset.game = game.id;
    article.append(board, ordersTable(game, team, round));
    return article;
  }
  function paint(canvas) {
    const game = games.get(canvas.dataset.game), team = view(game);
    const round = roundOf(team, selected.round);
    if (!round) return;
    const board = game.board, size = board.size;
    const w = canvas.clientWidth, h = canvas.clientHeight;
    if (!w || !h) return;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.round(w * dpr); canvas.height = Math.round(h * dpr);
    const g = canvas.getContext("2d");
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    const extent = Math.min(h - 12, w - 12);
    const cell = extent / size, left = (w - extent) / 2, top = (h - extent) / 2;
    function coords(p, offset = .5) {
      const [x, y] = flip(p, board, team.rotated);
      return [left + (x + offset) * cell, top + (y + offset) * cell];
    }
    function square(p, color) {
      g.fillStyle = color;
      g.fillRect(...coords(p, 0), cell, cell);
    }
    g.fillStyle = "#1c2c31"; g.fillRect(left, top, extent, extent);
    g.strokeStyle = "#32464b"; g.lineWidth = .6; g.beginPath();
    for (let i = 0; i <= size; i++) {
      const at = i * cell;
      g.moveTo(left + at, top); g.lineTo(left + at, top + extent);
      g.moveTo(left, top + at); g.lineTo(left + extent, top + at);
    }
    g.stroke();
    for (const p of board.walls) square(p, "#647779");
    for (const key of ["east", "west"]) {
      const enemyRelay = board.enemyRelays[seatOf(game)] === key;
      for (const p of board[key]) {
        square(p, enemyRelay ? "#695d37" : "#324950");
        g.strokeStyle = enemyRelay ? "#cfba73" : "#70918f";
        g.strokeRect(...coords(p, 0), cell, cell);
      }
    }
    const foeRound = roundOf(game.teams[other(seatOf(game))], selected.round);
    for (const order of foeRound.orders) {
      const [x, y] = coords(order.start), r = Math.max(1.4, cell * .32);
      g.strokeStyle = "#c1cccc"; g.lineWidth = 1.8;
      g.strokeRect(x - r, y - r, 2 * r, 2 * r);
    }
    for (const order of round.orders) {
      const ink = colors[order.slot - 1], [x, y] = coords(order.start);
      g.strokeStyle = ink; g.fillStyle = ink; g.lineWidth = Math.max(2, Math.min(4, cell * .35));
      g.lineCap = "round"; g.lineJoin = "round"; g.beginPath(); g.moveTo(x, y);
      for (const p of order.path) g.lineTo(...coords(p));
      g.stroke();
      const [endX, endY] = coords(order.path.at(-1) || order.start);
      g.beginPath(); g.arc(endX, endY, Math.max(2, cell * .27), 0, 2*Math.PI); g.fill();
      g.fillStyle = "#17252a"; g.beginPath(); g.arc(x, y, Math.max(2, cell * .43), 0, 2*Math.PI); g.fill();
      g.strokeStyle = ink; g.lineWidth = Math.max(1.4, cell * .16); g.stroke();
      if (order.action === "Attack") {
        const target = orderAt(foeRound, order.targetSlot);
        if (target) {
          g.strokeStyle = ink; g.lineWidth = 1.2; g.setLineDash([3, 3]);
          g.beginPath(); g.moveTo(endX, endY); g.lineTo(...coords(target.start)); g.stroke(); g.setLineDash([]);
        }
      }
    }
  }
  function teamBuild(team) {
    const guild = team.guild;
    const roster = team.loadouts.map((loadout, i) => (i + 1) + " " + loadout).join(" · ");
    return roster + (guild ? " · " + guild.guild + " " + (guild.tier > 0 ? "+" : "") + guild.tier : " · No guild");
  }
  function archiveDescription(game, team) {
    const block = element("div");
    const scouting = team.scouting;
    if (!scouting) { block.textContent = "No scouting receipt in the archive."; return block; }
    block.append(element("p", scouting.summary));
    const known = [];
    if (typeof scouting.configuration === "boolean") known.push(scouting.configuration ? "Equipment disclosed" : "Equipment hidden");
    if (typeof scouting.history === "boolean") known.push(scouting.history ? "Prior match data supplied" : "No prior match data supplied");
    if (known.length) block.append(element("small", known.join(" · ")));
    if (scouting.sourceIds?.length) {
      const detail = element("details");
      detail.append(element("summary", "Recorded sources (" + scouting.sourceIds.length + ")"));
      for (const id of scouting.sourceIds) {
        const source = games.get(id) || caseIds.get(id);
        if (source) {
          const link = element("a", source.season + " · " + source.teams.red.id + " vs " + source.teams.blue.id);
          link.href = linkTo(source);
          const paragraph = element("p"); paragraph.append(link); detail.append(paragraph);
        } else detail.append(element("p", id));
      }
      block.append(detail);
    }
    const receipts = [];
    if (scouting.choiceNode) receipts.push(["Archive selection", linkTo(game, 0, scouting.choiceNode)]);
    if (scouting.deliveryNode) receipts.push(["Planning delivery", linkTo(game, 0, scouting.deliveryNode)]);
    if (scouting.choiceFile) {
      const expected = "archive-evidence/" + game.caseId + "/" + team.seat + "-choice.json";
      if (scouting.choiceFile === expected) receipts.push(["Exact choice prompt", expected]);
    }
    if (receipts.length) {
      const links = element("p", undefined, "receipt-links");
      for (const [label, url] of receipts) {
        const a = element("a", label); a.href = url; links.append(a);
      }
      block.append(links);
    }
    return block;
  }
  function conditions(left, right, comparison) {
    const l = view(left), r = view(right), { a, b } = comparison;
    const terrainEqual = l.terrainKey === r.terrainKey;
    const rulesEqual = JSON.stringify(left.rules) === JSON.stringify(right.rules);
    const absolute = Boolean(left.rules.rulesSha256 && right.rules.rulesSha256);
    const observable = absolute ? "referee rules" : "recorded rule settings";
    let world;
    if (!a || !b) world = "Only one match has an opening state for this round.";
    else if (a.stateKey === b.stateKey && terrainEqual && rulesEqual) {
      world = "The squads faced the same starting board and resources after aligning seats. The " + observable + " also match.";
    } else {
      const differences = [];
      if (a.stateKey !== b.stateKey) differences.push("the squad positions, resources, loadouts or score");
      if (!terrainEqual) differences.push("the terrain or relays");
      if (!rulesEqual) differences.push("the " + observable);
      world = "The starting conditions already differed in " + differences.join(" and ") + ".";
    }
    byId("world").textContent = world;
    function ruleText(g) {
      const rule = g.rules;
      return [rule.version, rule.roundLimit && rule.roundLimit + " rounds", rule.scoreTarget && rule.scoreTarget + " relay points",
        rule.rulesSha256 && "Referee " + rule.rulesSha256.slice(0, 10)].filter(Boolean).join(" · ") || "Not recorded";
    }
    const fields = [
      ["Pilot", g => view(g).model],
      ["Squad build", g => teamBuild(view(g))],
      ["Opposing build", g => teamBuild(g.teams[other(seatOf(g))])],
      ["Map", g => g.board.name + " · " + g.board.size + " × " + g.board.size],
      ["Rules", ruleText],
      ["Scouting", g => archiveDescription(g, view(g))]
    ];
    const table = byId("context-rows");
    table.replaceChildren();
    for (const [name, get] of fields) {
      const row = element("tr");
      const th = element("th", name);
      th.scope = "row";
      row.append(th);
      const cells = [left, right].map(g => {
        const cell = element("td"), value = get(g);
        cell.append(value ?? "Not recorded");
        return cell;
      });
      if (cells[0].textContent !== cells[1].textContent) row.className = "different";
      row.append(...cells); table.append(row);
    }
  }
  let observer;
  function render() {
    const left = games.get(selected.left), right = games.get(selected.right);
    const max = Math.max(left.roundCount, right.roundCount);
    const first = firstChange(left, right);
    selected.round = Math.min(max, Math.max(1, selected.round));
    const current = compareRounds(left, right, selected.round);
    byId("first-change").disabled = first === null;
    byId("divergence").textContent = first === null ? "Orders match for every slot active in both encounters."
      : selected.team + " first changed a locked order in round " + first + ".";
    const selector = byId("round"), rail = byId("round-rail");
    selector.replaceChildren(); rail.replaceChildren();
    for (let n = 1; n <= max; n++) {
      selector.add(option(String(n), String(n)));
      const state = compareRounds(left, right, n);
      const btn = element("button", String(n));
      btn.type = "button"; btn.dataset.round = String(n);
      btn.setAttribute("aria-pressed", String(selected.round === n));
      const comparison = state.changes.length ? "changed orders"
        : !state.a || !state.b ? "one match continued" : state.absent.length ? "different slots available" : "matching orders";
      btn.title = "Round " + n + " · " + comparison; btn.setAttribute("aria-label", btn.title);
      if (state.changes.length) btn.className = "changed";
      btn.onclick = () => {
        selected.round = n; render();
        rail.querySelector('[aria-pressed="true"]').focus({ preventScroll: true });
      };
      rail.append(btn);
    }
    selector.value = String(selected.round);
    byId("difference").textContent = changeText(left, right, current);
    if (observer) observer.disconnect();
    byId("comparison").replaceChildren(card(left, "Match A"), card(right, "Match B"));
    for (const canvas of document.querySelectorAll(".board")) { paint(canvas); observer?.observe(canvas); }
    conditions(left, right, current);
    const url = new URL(location.href);
    for (const name of ["left","right","team","round"]) url.searchParams.set(name, String(selected[name]));
    history.replaceState(null, "", url);
  }
  async function init() {
    const response = await fetch("rematches.json");
    if (!response.ok) throw new Error("This site has no rematch index.");
    const archive = await response.json();
    if (archive.version !== 1 || !Array.isArray(archive.games)) throw new Error("Unsupported rematch index.");
    for (const game of archive.games) {
      const key = identity(game);
      if (!pairs.has(key)) pairs.set(key, []);
      pairs.get(key).push(game); games.set(game.id, game); caseIds.set(game.caseId, game);
    }
    for (const [key, group] of pairs) if (group.length < 2) pairs.delete(key);
    if (!pairs.size) throw new Error("No two encounters for the same pair appear in this collection.");
    for (const [key, group] of pairs) {
      const g = group[0];
      byId("pair").add(option(key, g.teams.red.id + " vs " + g.teams.blue.id));
    }
    const p = new URLSearchParams(location.search);
    const left = games.get(p.get("left")), right = games.get(p.get("right"));
    if ((p.has("left") && !left) || (p.has("right") && !right)) throw new Error("This link names an encounter outside the collection.");
    if (left && right && (left.id === right.id || identity(left) !== identity(right))) throw new Error("Select two different encounters from the same head-to-head.");
    const key = left ? identity(left) : right ? identity(right) : pairs.keys().next().value;
    if (!pairs.has(key)) throw new Error("There is only one recorded encounter between these squads.");
    if (p.has("team") && !JSON.parse(key).includes(p.get("team"))) throw new Error("This squad is outside the selected head-to-head.");
    const one = !left && right ? pairs.get(key).find(g => g !== right) : left;
    setPair(key, p.get("team"), one?.id, right?.id);
    selected.round = /^\d+$/.test(p.get("round") || "") ? Number(p.get("round")) : defaultRound();
    byId("pair").onchange = e => { setPair(e.target.value, null); selected.round = defaultRound(); render(); };
    byId("team").onchange = e => {
      setPair(selected.pair, e.target.value, selected.left, selected.right);
      selected.round = defaultRound(); render();
    };
    for (const field of ["left","right"]) byId(field).onchange = e => {
      const opposite = field === "left" ? "right" : "left";
      if (e.target.value === selected[opposite]) selected[opposite] = selected[field];
      selected[field] = e.target.value;
      setPair(selected.pair, selected.team, selected.left, selected.right);
      selected.round = defaultRound(); render();
    };
    byId("first-change").onclick = () => { selected.round = defaultRound(); render(); };
    byId("round").onchange = e => { selected.round = Number(e.target.value); render(); };
    if (window.ResizeObserver) observer = new ResizeObserver(entries => entries.forEach(e => paint(e.target)));
    byId("viewer").hidden = false; byId("status").hidden = true;
    render();
  }
  init().catch(error => {
    byId("viewer").hidden = true;
    byId("status").hidden = false;
    byId("status").textContent = error.message;
  });
})();
