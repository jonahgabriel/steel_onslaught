(() => {
  "use strict";

  function draw(ctx, { event, node, start, round, center, unit, board }) {
    const marks = [];
    let ray;
    if (event?.kind === "score" || event?.kind === "contested") {
      const zone = board.enemyRelays[event.team];
      marks.push(...(board[zone] || []));
    } else if (event?.kind === "shot" && event.cell) {
      const origin = round?.state.tanks[event.tank_id]?.position;
      if (origin) {
        ray = [origin, event.cell];
        marks.push(origin, event.cell);
      }
    } else if (event?.cell) {
      marks.push(event.cell);
    } else if (!event && (node?.kind === "order" || node?.kind === "lock")) {
      const tank = start.tanks[node.tank];
      if (tank) marks.push(tank.position);
    } else if (!event && node?.kind === "plan") {
      for (const [id, tank] of Object.entries(start.tanks)) {
        if (tank.hull > 0 && id.startsWith(node.team + "-")) marks.push(tank.position);
      }
    }
    if (!marks.length) return;

    ctx.save();
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    // A dark keyline keeps the focus mark visible over walls, paths, and either squad.
    const thickness = Math.max(1.5, Math.min(3, unit * .10));
    function highlight(path) {
      ctx.lineWidth = thickness + 2;
      ctx.strokeStyle = "#112125";
      ctx.stroke(path);
      ctx.lineWidth = thickness;
      ctx.strokeStyle = "#e1f48b";
      ctx.stroke(path);
    }
    if (ray) {
      const [[ax, ay], [bx, by]] = ray.map(center);
      const length = Math.hypot(bx - ax, by - ay);
      if (length > 0) {
        const trim = Math.min(unit * .43, length * .30) / length;
        const path = new Path2D();
        path.moveTo(ax + (bx - ax) * trim, ay + (by - ay) * trim);
        path.lineTo(bx - (bx - ax) * trim, by - (by - ay) * trim);
        ctx.setLineDash(event.reason === "out_of_range" ? [2, 5] : [6, 4]);
        highlight(path);
      }
    }
    ctx.setLineDash([]);
    const outline = new Path2D();
    const radius = unit * .48, tip = unit * .22;
    for (const point of marks) {
      const [cx, cy] = center(point);
      for (const sx of [-1, 1]) for (const sy of [-1, 1]) {
        const x = cx + sx * radius, y = cy + sy * radius;
        outline.moveTo(x - sx * tip, y);
        outline.lineTo(x, y);
        outline.lineTo(x, y - sy * tip);
      }
    }
    highlight(outline);
    ctx.restore();
  }

  window.ReplayFocus = { draw };
})();
