(() => {
  "use strict";
  const teamColor = {red: "#ffa282", blue: "#85d9ff"};
  const teamOf = id => id.split("-")[0];
  const geometry = new WeakMap();

  // A ray touching a wall corner is blocked, matching closed-square visibility.
  function clearRay([x, y], [tx, ty], walls) {
    const dx = Math.abs(tx - x), dy = Math.abs(ty - y);
    const sx = Math.sign(tx - x), sy = Math.sign(ty - y);
    let ix = 0, iy = 0;
    while (ix < dx || iy < dy) {
      const cross = (1 + 2 * ix) * dy - (1 + 2 * iy) * dx;
      if (cross === 0 && (walls.has([x + sx, y].join()) || walls.has([x, y + sy].join()))) return false;
      if (cross <= 0) { x += sx; ix++; }
      if (cross >= 0) { y += sy; iy++; }
      if (walls.has([x, y].join())) return false;
    }
    return true;
  }

  function visibleCells(board, own, sight) {
    const walls = new Set(board.walls.map(p => p.join()));
    const cells = new Set();
    for (const tank of Object.values(own)) {
      if (!tank.hull) continue;
      const [cx, cy] = tank.position;
      for (let x = Math.max(0, cx - sight); x <= Math.min(board.size - 1, cx + sight); x++) {
        const height = sight - Math.abs(x - cx);
        for (let y = Math.max(0, cy - height); y <= Math.min(board.size - 1, cy + height); y++) {
          if (board.tuning?.walls_block_sight === false || clearRay(tank.position, [x, y], walls)) cells.add([x, y].join());
        }
      }
    }
    return cells;
  }

  function render(canvas, view) {
    const {board, own, contacts, sight} = view;
    const width = canvas.getBoundingClientRect().width;
    if (!width) return;
    const ratio = Math.min(window.devicePixelRatio || 1, 3);
    const pixels = Math.round(width * ratio);
    if (canvas.width !== pixels || canvas.height !== pixels) {
      canvas.width = pixels;
      canvas.height = pixels;
    }
    const ctx = canvas.getContext("2d");
    ctx.setTransform(pixels / width, 0, 0, pixels / width, 0, 0);
    const pad = width < 450 ? 18 : 24;
    const cell = (width - 2 * pad) / board.size;
    const offset = index => pad + index * cell;
    const center = ([x,y]) => [offset(x + .5), offset(y + .5)];
    const fill = (p, color) => {
      ctx.fillStyle = color;
      ctx.fillRect(offset(p[0]), offset(p[1]), cell + .3, cell + .3);
    };
    geometry.set(canvas, {pad, cell, size: board.size});
    ctx.fillStyle = "#17272b";
    ctx.fillRect(0, 0, width, width);
    ctx.fillStyle = sight == null ? "#3e544b" : "#263638";
    ctx.fillRect(pad, pad, width - 2 * pad, width - 2 * pad);
    if (sight != null) {
      for (const point of visibleCells(board, own, sight)) fill(point.split(",").map(Number), "#506b58");
    }

    for (const [owner, color] of Object.entries(teamColor)) {
      const relay = board.enemyRelays[owner === "red" ? "blue" : "red"];
      const cells = board[relay];
      for (const p of cells) fill(p, owner === "red" ? "#946948" : "#3c7885");
      const minX = Math.min(...cells.map(p => p[0]));
      const minY = Math.min(...cells.map(p => p[1]));
      const maxX = Math.max(...cells.map(p => p[0])) + 1;
      const maxY = Math.max(...cells.map(p => p[1])) + 1;
      ctx.strokeStyle = color;
      ctx.lineWidth = 1.5;
      ctx.strokeRect(offset(minX), offset(minY), (maxX-minX)*cell, (maxY-minY)*cell);
      ctx.fillStyle = "#f7eee1";
      ctx.font = "bold " + Math.max(9, Math.min(13, cell)) + "px system-ui";
      ctx.textAlign = "center";
      ctx.fillText("◆", offset((minX+maxX)/2), offset((minY+maxY)/2) + 3);
    }
    for (const wall of board.walls) {
      fill(wall, "#89978d");
      ctx.fillStyle = "#bac2af";
      ctx.fillRect(offset(wall[0]), offset(wall[1]), cell, Math.max(1, cell*.12));
    }
    const stride = board.size >= 40 ? 8 : 4;
    for (let i = 0; i <= board.size; i++) {
      ctx.strokeStyle = i % stride ? "#101a1d32" : "#b3c0ac3b";
      ctx.lineWidth = i % stride ? .6 : 1;
      ctx.beginPath();
      ctx.moveTo(offset(i), pad); ctx.lineTo(offset(i), width - pad);
      ctx.moveTo(pad, offset(i)); ctx.lineTo(width - pad, offset(i));
      ctx.stroke();
      if (i !== board.size && i % stride === 0) {
        ctx.fillStyle = "#c8d1c2";
        ctx.textAlign = "center";
        ctx.font = "10px ui-monospace,monospace";
        ctx.fillText(i, offset(i + .5), pad - 5);
        ctx.fillText(i, pad / 2, offset(i + .5) + 3);
      }
    }

    for (const p of view.reachable || []) {
      const [x,y] = center(p);
      ctx.fillStyle = "#e4ef9670";
      ctx.fillRect(offset(p[0])+1, offset(p[1])+1, cell-2, cell-2);
      ctx.fillStyle = "#f2f7b2";
      ctx.beginPath(); ctx.arc(x, y, Math.max(1, cell*.12), 0, 2*Math.PI); ctx.fill();
    }
    for (const [id, path] of Object.entries(view.paths || {})) {
      const tank = own[id];
      if (!tank || !path.length) continue;
      ctx.strokeStyle = teamColor[teamOf(id)];
      ctx.lineWidth = Math.max(2, cell*.19); ctx.lineJoin = "round"; ctx.lineCap = "round";
      ctx.beginPath(); ctx.moveTo(...center(tank.position));
      for (const point of path) ctx.lineTo(...center(point));
      ctx.stroke();
      const [x, y] = center(path.at(-1));
      ctx.strokeRect(x-cell*.21, y-cell*.21, cell*.42, cell*.42);
    }
    for (const [id, target] of Object.entries(view.targets || {})) {
      const contact = own[target] || contacts[target];
      if (!own[id] || !contact || (contact.status && contact.status !== "visible")) continue;
      const origin = view.paths?.[id]?.at(-1) || own[id].position;
      ctx.strokeStyle = "#ffe987"; ctx.lineWidth = 1.75; ctx.setLineDash([4,3]);
      ctx.beginPath(); ctx.moveTo(...center(origin)); ctx.lineTo(...center(contact.position)); ctx.stroke();
      ctx.setLineDash([]);
    }
    function token(id, tank) {
      const [x,y] = center(tank.position);
      const r = Math.max(3.5, cell*.48);
      const stale = tank.status === "lastSeen";
      const color = teamColor[teamOf(id)];
      ctx.save(); ctx.translate(x,y);
      ctx.strokeStyle = stale ? "#fcecc8" : "#132025"; ctx.lineWidth = stale ? 1.5 : 1;
      if (id === view.selected) {
        ctx.beginPath(); ctx.arc(0, 0, r + 2.4, 0, 2*Math.PI);
        ctx.strokeStyle = "#f2f6aa"; ctx.lineWidth = 2; ctx.stroke();
        ctx.strokeStyle = "#132025"; ctx.lineWidth = 1;
      }
      if (stale) ctx.setLineDash([2.5,2]);
      ctx.fillStyle = stale ? "#384445" : color;
      ctx.beginPath();
      if (teamOf(id) === "blue") {
        ctx.moveTo(0,-r*1.15); ctx.lineTo(r*1.15,0); ctx.lineTo(0,r*1.15); ctx.lineTo(-r*1.15,0); ctx.closePath();
      } else { ctx.arc(0,0,r,0,2*Math.PI); }
      ctx.fill(); ctx.stroke();
      ctx.setLineDash([]);
      ctx.fillStyle = stale ? "#ffefd3" : "#142125";
      ctx.font = "bold " + Math.max(7, Math.min(18, cell*.69)) + "px ui-monospace,monospace";
      ctx.textAlign = "center"; ctx.textBaseline = "middle";
      ctx.fillText(tank.hull === 0 ? "×" : id.split("-")[1], 0, 0.5);
      if (stale) {
        const label = "R" + tank.seenRound;
        ctx.font = "bold 10px ui-monospace,monospace";
        const labelWidth = ctx.measureText(label).width;
        ctx.fillStyle = "#2c3331"; ctx.fillRect(-labelWidth/2-2,r+1,labelWidth+4,12);
        ctx.fillStyle = "#ffefd3"; ctx.fillText(label,0,r+7);
      }
      ctx.restore();
    }
    // Later observations can occupy a last-known cell. Draw current units on top.
    for (const [id,c] of Object.entries(contacts)) if (c.status === "lastSeen") token(id,c);
    for (const [id,c] of Object.entries(contacts)) if (c.status !== "lastSeen") token(id,c);
    for (const [id,t] of Object.entries(own)) token(id,t);
    canvas.setAttribute("aria-label", board.size + " by " + board.size + " arena, " + view.seat + " perspective. Unit positions are listed under squad knowledge.");
  }

  function cellAt(canvas, event) {
    const g = geometry.get(canvas);
    if (!g) return null;
    const rect = canvas.getBoundingClientRect();
    const p = [event.clientX - rect.left, event.clientY - rect.top].map(v => Math.floor((v-g.pad)/g.cell));
    return p.every(n => n >= 0 && n < g.size) ? p : null;
  }

  function roster(container, view) {
    const nodes = [];
    for (const team of ["red","blue"]) {
      const group = document.createElement("section");
      group.className = "roster-group";
      const title = document.createElement("h3");
      title.textContent = team + (view.seat === "observer" || view.seat === team ? " squad" : " contacts");
      group.append(title);
      for (const id of [team+"-1", team+"-2"]) {
        const tank = view.own[id] || view.contacts[id];
        const row = document.createElement("div"), name = document.createElement("b"), detail = document.createElement("small");
        row.className = "roster-row"; row.dataset.team = team; row.dataset.tank = id;
        row.dataset.stale = String(tank?.status === "lastSeen");
        name.textContent = id + (tank ? " · " + tank.loadout : "");
        if (!tank) detail.textContent = "Never seen";
        else {
          const condition = tank.status === "lastSeen" ? "Last seen R" + tank.seenRound :
            tank.hull === 0 ? "Destroyed" : tank.status === "visible" ? "Visible" : "Own";
          const status = view.seat === "observer" && condition === "Own" ? "Active" : condition;
          detail.textContent = status + " · (" + tank.position.join(", ") + ") · hull " + tank.hull;
        }
        row.append(name, detail); group.append(row);
      }
      nodes.push(group);
    }
    container.replaceChildren(...nodes);
  }
  function centerOf(canvas, point) {
    const g = geometry.get(canvas);
    return g ? point.map(n => g.pad + (n + .5)*g.cell) : null;
  }
  window.SearchBoard = {render, roster, cellAt, centerOf};
})();
