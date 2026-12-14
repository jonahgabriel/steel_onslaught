// The grid belongs to the recording. Decorative rails never affect occupancy.
(() => {
  "use strict";
  const enamel = {red: "#ff8969", blue: "#6ee1ff"};
  const ink = "#061819", brass = "#ffd78a";
  const badge = id => id[0].toUpperCase() + id.slice(-1);
  const sideOf = id => id.split("-")[0];
  const around = ([x,y], w, h=w) => ({x:x-w/2, y:y-h/2, w, h});
  const overlaps = (a,b) => a.x < b.x+b.w && b.x < a.x+a.w && a.y < b.y+b.h && b.y < a.y+a.h;
  const between = (a,b,t) => a.map((v,i) => v+(b[i]-v)*t);

  function line(g, points, stroke, width=1, dash=[]) {
    g.beginPath();
    for (const [x,y] of points) g.lineTo(x,y);
    g.strokeStyle=stroke;
    g.lineWidth=width;
    g.setLineDash(dash);
    g.stroke();
    g.setLineDash([]);
  }
  function disk(g,x,y,r,fill) {
    g.fillStyle=fill;
    g.beginPath();
    g.arc(x,y,r,0,2*Math.PI);
    g.fill();
  }
  function label(g,text,x,y,size,color) {
    g.fillStyle=color;
    g.textAlign="center";
    g.textBaseline="middle";
    g.font="bold "+size+"px ui-monospace, monospace";
    g.fillText(text,x,y);
  }

  // A pair of faded sidings, engraved below the playable grid.
  function siding(g,w) {
    g.save();
    g.scale(w/1000,w/1000);
    const branch = [[0,141],[254,141],[436,71],[1000,71]];
    const main = [[0,141],[1000,141]];
    g.lineJoin="round";
    for (const path of [branch,main]) {
      line(g,path,"#06222255",34);
      line(g,path,"#71968640",36,[4,13]);
      for (const dy of [-9,9]) {
        const rail=path.map(([x,y])=>[x,y+dy]);
        line(g,rail,"#00181880",6);
        line(g,rail,"#87b0984a",2);
      }
    }
    g.restore();
  }

  function mount(canvas,battle) {
    const {board,rounds,initial}=battle;
    const g=canvas.getContext("2d"), floor=document.createElement("canvas");
    const reduced=matchMedia("(prefers-reduced-motion: reduce)");
    const ids=Object.keys(initial.tanks);
    const zones=["west","east"];
    let side, pad, u, radius, scene, frame;
    const at=([i,j])=>[pad+(i+.5)*u,pad+(j+.5)*u];

    function etch() {
      const c=floor.getContext("2d"), extent=side-pad*2;
      c.scale(floor.width/side,floor.width/side);
      const light=c.createRadialGradient(side*.46,side*.38,0,side/2,side/2,side*.68);
      light.addColorStop(0,"#204949");
      light.addColorStop(.7,"#103332");
      light.addColorStop(1,"#061f22");
      c.fillStyle=light;
      c.fillRect(0,0,side,side);
      c.save();
      c.translate(pad,pad);
      siding(c,extent);
      c.translate(extent,extent);
      c.rotate(Math.PI);
      siding(c,extent);
      c.restore();
      for (let i=0;i<=board.size;i++) {
        const k=pad+i*u, major=i%5===0;
        const paint=major?"#a1c8b04a":"#a1c8b02e";
        line(c,[[pad,k],[side-pad,k]],paint,major?1:.7);
        line(c,[[k,pad],[k,side-pad]],paint,major?1:.7);
        if (i===board.size) continue;
        const p=k+.5*u, tick=major?5:2;
        line(c,[[p,side-pad],[p,side-pad+tick]],"#a69466");
        line(c,[[side-pad,p],[side-pad+tick,p]],"#a69466");
        if (major) {
          label(c,i,p,pad/2,pad*.52,"#c3ccae");
          label(c,i,pad/2,p,pad*.52,"#c3ccae");
        }
      }
      c.strokeStyle="#ac905a";
      c.strokeRect(pad,pad,extent,extent);
      for (const x of [pad/2,side-pad/2]) for (const y of [pad/2,side-pad/2]) {
        disk(c,x,y,pad*.21,ink);
        disk(c,x,y-.6,pad*.16,"#cda46a");
        line(c,[[x-1.5,y+1],[x+1.5,y-2]],"#59412b");
      }
      for (const cell of board.walls) {
        const [x,y]=at(cell), r=u*.46;
        c.fillStyle="#081718";
        c.fillRect(x-r,y-r+1,2*r,2*r);
        const metal=c.createLinearGradient(x-r,y-r,x+r,y+r);
        metal.addColorStop(0,"#9faca4");
        metal.addColorStop(1,"#455d5b");
        c.fillStyle=metal;
        c.fillRect(x-r,y-r,2*r,2*r);
        line(c,[[x-r,y+r],[x-r,y-r],[x+r,y-r]],"#bac7b8",u*.06);
        line(c,[[x-r*.77,y+r*.77],[x+r*.77,y-r*.77]],"#3e5452",u*.13);
        if (u>=12) for (const d of [-1,1]) disk(c,x+d*r*.61,y+d*r*.61,.85,"#354647");
      }
      for (const name of zones) {
        const owner=board.enemyRelays.red===name?"blue":"red";
        const color=enamel[owner];
        const [x,y]=at(board[name][0]);
        for (const cell of board[name]) {
          const [cx,cy]=at(cell);
          c.fillStyle=owner==="red"?"#71362a":"#14587a";
          c.fillRect(cx-u*.5,cy-u*.5,u,u);
          c.strokeStyle=brass;
          c.lineWidth=Math.max(1,u*.06);
          c.strokeRect(cx-u*.46,cy-u*.46,u*.92,u*.92);
          const r=u*.18;
          line(c,[[cx-r,cy],[cx,cy-r],[cx+r,cy],[cx,cy+r],[cx-r,cy]],brass,Math.max(.8,u*.07));
        }
        c.lineWidth=2;
        c.strokeStyle=color;
        c.strokeRect(x-u*.5-1,y-u*.5-1,2*u+2,2*u+2);
        const edge=name==="west"?pad:side-pad;
        label(c,name[0].toUpperCase()+name.slice(1),(edge+x+u*.5)/2+(name==="west"?-u/2:u/2),
          y+u*.5,Math.min(13,side*.035),color);
      }
    }

    // Fit the ID plates around crowded crossings without hiding another piece.
    function plates(units,exclusions) {
      const font=Math.max(11,Math.min(15,side*.026));
      const w=font*2.3,h=font*1.85;
      const taken=units.map(v=>around(v.end,2*radius+4));
      const stems=[];
      const cells=exclusions.map(p=>around(at(p),u*.95));
      const cover=board.walls.map(p=>around(at(p),u*.85));
      for (const v of units) {
        const dx=v.team==="red"?-1:1,dy=v.id==="red-1"||v.id==="blue-2"?-1:1;
        let best=Infinity;
        for (const d of [0,1,2]) for (const [a,b] of [[dx,dy],[0,dy],[dx,0],[-dx,dy],[dx,-dy],[0,-dy],[-dx,0],[-dx,-dy]]) {
          const offset=[a*(w/2+radius+3+d*w),b*(h/2+radius+3+d*h)];
          const rect=around(v.end.map((n,i)=>n+offset[i]),w+3,h+3);
          if (rect.x<1||rect.y<1||rect.x+rect.w>side-1||rect.y+rect.h>side-1) continue;
          // Keep leaders clear of other pieces, labels and leaders.
          const stem=Array.from({length:6},(_,i)=>around(
            [v.end[0]+offset[0]*(i+1)/7,v.end[1]+offset[1]*(i+1)/7],6
          ));
          const cost=d*2+(a===-dx?1:0)+(b===-dy?2:0)
            +100*taken.filter(p=>overlaps(p,rect)).length
            +10*cells.filter(p=>overlaps(p,rect)).length
            +Math.min(3,cover.filter(p=>overlaps(p,rect)).length)
            +20*Number(stem.some(s=>taken.some((p,i)=>units[i]!==v && overlaps(s,p))))
            +15*Number(stems.some(s=>overlaps(s,rect)||stem.some(p=>overlaps(p,s))));
          if (cost<best) {
            best=cost;
            v.plate={offset,rect,font,w,h,stem};
          }
        }
        taken.push(v.plate.rect);
        stems.push(...v.plate.stem);
      }
    }

    function marker(v) {
      const {font,w,h,offset}=v.plate;
      const [x,y]=v.point, [cx,cy]=[x+offset[0],y+offset[1]];
      const color=enamel[v.team], r=radius;
      g.fillStyle=ink;
      g.strokeStyle=v.focus?brass:color;
      g.lineWidth=v.focus?2:1;
      g.beginPath();
      g.roundRect(cx-w/2,cy-h/2,w,h,3);
      g.fill();
      g.stroke();
      label(g,badge(v.id),cx,cy-font*.14,font,v.hull?color:"#b2aca0");
      const gauge=w*.8/v.max;
      for (let i=0;i<v.max;i++) {
        g.fillStyle=i<v.hull?color:"#484c44";
        g.fillRect(cx-w*.4+i*gauge,cy+h/2-5,gauge-.9,2.5);
      }
      if (v.focus) disk(g,x,y,r+3,brass);
      g.save();
      g.shadowColor=color;
      g.shadowBlur=v.focus?14:5;
      disk(g,x,y,r+1.4,ink);
      g.restore();
      if (!v.hull) {
        for (const d of [-1,1]) line(g,[[x-r,y+d*r],[x+r,y-d*r]],color,2);
        return;
      }
      const wheels=v.id.endsWith("1")?8:6;
      for (let i=0;i<wheels;i++) {
        const a=i*2*Math.PI/wheels;
        disk(g,x+r*.8*Math.cos(a),y+r*.8*Math.sin(a),r*.24,color);
      }
      disk(g,x,y,r*.86,color);
      disk(g,x,y,r*.61,v.team==="red"?"#8e301a":"#0b4f68");
      disk(g,x,y,r*.4,brass);
      disk(g,x-r*.12,y-r*.12,r*.15,"#fffcea");
    }

    function effects({round,phase,step}) {
      if (!round) return;
      for (const e of round.events) {
        if (phase==="fire" && e.kind==="shot") {
          const start=at(round.state.tanks[e.tank_id].position);
          const end=at(e.reason==="wall"?e.cell:round.state.tanks[e.target].position);
          const angle=Math.atan2(end[1]-start[1],end[0]-start[0]);
          const hit=e.reason==="hit";
          const color=hit?"#ffcd5e":"#e3ecdd";
          const points=[start,end].map(([x,y])=>[x-Math.sin(angle)*2,y+Math.cos(angle)*2]);
          line(g,points,ink,4);
          line(g,points,color,2,hit?[]:[2,4]);
          const [x,y]=between(...points,.57);
          const barb=d=>[x-5*Math.cos(angle+d),y-5*Math.sin(angle+d)];
          line(g,[barb(.6),[x,y],barb(-.6)],color,2);
          if (hit) for (let i=0;i<9;i++) {
            const a=i*2*Math.PI/9;
            line(g,[end,[end[0]+(radius+5)*Math.cos(a),end[1]+(radius+5)*Math.sin(a)]],color,1.7);
          }
        }
        if (phase==="move" && e.kind==="stop" && e.step===step) {
          const [x,y]=at(e.cell),r=u*.42;
          for (const d of [-1,1]) line(g,[[x-r,y+d*r],[x+r,y-d*r]],brass,2);
        }
        if (phase==="score" && e.kind==="score") {
          const [x,y]=at(board[board.enemyRelays[e.team]][0]);
          g.save();
          g.shadowColor=brass;
          g.shadowBlur=10;
          g.lineWidth=3;
          g.strokeStyle=brass;
          g.strokeRect(x-u*.5-2,y-u*.5-2,2*u+4,2*u+4);
          g.restore();
        }
      }
    }

    function paint(view, animate) {
      cancelAnimationFrame(frame);
      const {number,phase,step,selected,round}=view;
      const start=number>1?rounds[number-2].state:initial;
      const resolved=phase==="fire"||phase==="score";
      const planned=phase==="orders";
      const exclusions=zones.flatMap(name=>board[name]);
      const units=ids.map(id=>{
        const tank=start.tanks[id];
        const state=resolved?round.state.tanks[id]:tank;
        const path=planned?round.orders[id]?.path||[]:round?.paths[id]||[];
        const trail=[tank.position,...path.slice(0,phase==="move"?step:path.length)];
        const pos=resolved?state.position:planned?tank.position:trail.at(-1);
        exclusions.push(...trail);
        return {id,team:sideOf(id),pos,trail,end:at(pos),max:initial.tanks[id].hull,
          hull:state.hull,focus:id===selected,passed:!tank.hull};
      });
      const active=units.filter(v=>!v.passed||v.focus);
      plates(active,exclusions);
      const descriptions=units.map(v=>badge(v.id)+(v.hull
        ?" at ("+v.pos.join(", ")+"), "+v.hull+" hull"
        :" out"));
      const moment=number?"Round "+number+", "+phase+(step?" "+step:""):"Deployment";
      canvas.setAttribute("aria-label",moment+". "+descriptions.join(". "));
      const started=performance.now();
      function draw(now) {
        const t=animate?Math.min(1,Math.max(0,now-started)/240):1;
        g.drawImage(floor,0,0,side,side);
        for (const v of active) {
          const points=v.trail.map(at);
          v.point=v.end;
          if (t<1 && points.length===step+1 && step>0) {
            v.point=between(points.at(-2),points.at(-1),t*t*(3-2*t));
            points[step]=v.point;
          }
          if (points.length<2||resolved) continue;
          const color=enamel[v.team];
          const thickness=Math.max(1.75,Math.min(3,u*.16));
          line(g,points,"#061819b3",thickness+2);
          line(g,points,color,thickness,planned?[u*.36,u*.18]:[]);
          if (planned) disk(g,...points.at(-1),Math.max(2,u*.15),color);
          else for (const p of points.slice(0,-1)) disk(g,...p,thickness,color);
        }
        for (const v of active) {
          const plate=v.point.map((n,i)=>n+v.plate.offset[i]);
          line(g,[v.point,plate],ink,2);
          line(g,[v.point,plate],v.focus?brass:enamel[v.team]+"bd",1);
        }
        effects(view);
        for (const v of active) marker(v);
        if (t<1) frame=requestAnimationFrame(draw);
      }
      draw(started);
    }
    function show(number,phase,step=0,selected=null) {
      const adjacent=scene?.number===number && phase==="move" &&
        (step===1?scene.phase==="orders":scene.phase==="move"&&scene.step===step-1);
      scene={number,phase,step,selected,round:rounds[number-1]};
      if (side) paint(scene,adjacent&&!reduced.matches);
    }
    function resize() {
      const width=canvas.clientWidth;
      if (width<120) return;
      const size=Math.round(width*Math.min(window.devicePixelRatio||1,3));
      if (side===width && canvas.width===size) return;
      side=width;
      pad=Math.max(17,Math.min(25,side*.04));
      u=(side-2*pad)/board.size;
      radius=Math.max(3.4,Math.min(13,u*.42));
      floor.width=floor.height=canvas.width=canvas.height=size;
      g.scale(size/side,size/side);
      g.lineJoin="round";
      g.lineCap="round";
      etch();
      if (scene) paint(scene,false);
    }
    const observer=new ResizeObserver(resize);
    observer.observe(canvas);
    window.addEventListener("resize",resize);
    resize();
    show(0,"deployment");
    return {show,destroy() {
      observer.disconnect();
      window.removeEventListener("resize",resize);
      cancelAnimationFrame(frame);
    }};
  }

  window.TheatreBoard={mount};
})();
