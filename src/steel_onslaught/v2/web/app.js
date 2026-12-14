// A presentation of the server's board, orders, and resolved motion.
class Arena {
  constructor(canvas, onCell) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d");
    this.onCell = onCell;
    this.scene = {};
    this.cursor = null;
    this.layout = null;
    this.floor = document.createElement("canvas");
    this.floorKey = "";
    this.reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
    this.colors = {red:"#ff9478", blue:"#81dfdb"};
    this.observer = new ResizeObserver(() => this.paint());
    this.observer.observe(canvas);
    if (!onCell) return;
    canvas.tabIndex = 0;
    canvas.setAttribute("role", "application");
    this.describe();
    canvas.addEventListener("click", event => {
      if (!this.layout || !this.scene.state) return;
      const bounds = this.canvas.getBoundingClientRect();
      const {x, y, unit, left, top, cols, rows} = this.layout;
      const cell = [Math.floor((event.clientX - bounds.left - x) / unit),
                    Math.floor((event.clientY - bounds.top - y) / unit)];
      if (cell[0] < 0 || cell[1] < 0 || cell[0] >= cols || cell[1] >= rows) return;
      cell[0] += left; cell[1] += top;
      this.cursor = cell;
      this.describe();
      this.onCell(cell);
      this.paint();
    });
    canvas.addEventListener("keydown", event => {
      if (!this.scene.state || !this.layout) return;
      const dirs = {ArrowUp:[0,-1], ArrowRight:[1,0], ArrowDown:[0,1], ArrowLeft:[-1,0]};
      if (!(event.key in dirs) && !["Enter", " "].includes(event.key)) return;
      event.preventDefault();
      const cell = this.cursor || this.xy(this.scene.state.red);
      if (event.key in dirs) {
        this.cursor = cell.map((v, i) => Math.max(0, Math.min(this.layout.size - 1, v + dirs[event.key][i])));
      } else {
        this.onCell([...cell]);
      }
      this.describe();
      this.paint();
    });
    canvas.addEventListener("focus", () => {
      if (!this.cursor && this.scene.state) this.cursor = this.xy(this.scene.state.red);
      this.describe();
      this.paint();
    });
    canvas.addEventListener("blur", () => this.paint());
  }

  xy(p) { return Array.isArray(p) ? p : [p.x, p.y]; }
  label(p) { return String.fromCharCode(65 + p[0]) + (p[1] + 1); }
  same(a, b) { return !!a && !!b && this.xy(a).every((v,i) => v === this.xy(b)[i]); }
  describe() {
    const state = this.scene.state;
    const p = this.cursor || (state && this.xy(state.red));
    const positions = state ? ` Red ${this.label(this.xy(state.red))}. Blue ${this.label(this.xy(state.blue))}.` : "";
    const places = p && state ? [
      ...((this.scene.board?.walls || []).some(c => this.same(c,p)) ? ["solid cover"] : []),
      ...((this.scene.goals || []).some(c => this.same(c,p)) ? [this.scene.zone + " scoring relay"] : []),
      ...((this.scene.nextGoals || []).some(c => this.same(c,p)) ? [this.scene.nextZone + " upcoming relay"] : []),
      ...((this.scene.options || []).some(o => this.same(o.end,p)) ? ["reachable"] : [])
    ] : [];
    const name = p ? ` Cursor ${this.label(p)}${places.length ? ", " + places.join(", ") : ""}.` : "";
    this.canvas.setAttribute("aria-label", "Arena." + positions + name + (state ? " Arrow keys explore cells. Enter selects a cell." : ""));
  }
  set(scene) {
    const old = this.scene;
    this.scene = scene;
    if (!scene.state) this.cursor = null;
    else if (!old.state || (!this.same(old.state.red, scene.state.red) && document.activeElement !== this.canvas)) {
      this.cursor = this.xy(scene.state.red);
    }
    if (old.state !== scene.state || old.selected !== scene.selected) this.describe();
    this.paint();
  }
  line(ctx, pts, color, width = 1, dash = []) {
    if (pts.length < 2) return;
    ctx.save();
    ctx.strokeStyle = color; ctx.lineWidth = width;
    ctx.lineJoin = "round"; ctx.lineCap = "round"; ctx.setLineDash(dash);
    ctx.beginPath();
    pts.forEach(([x,y],i) => i === 0 ? ctx.moveTo(x,y) : ctx.lineTo(x,y));
    ctx.stroke(); ctx.restore();
  }
  poly(ctx, pts, fill, stroke, width = 1) {
    ctx.beginPath();
    pts.forEach(([x,y],i) => i === 0 ? ctx.moveTo(x,y) : ctx.lineTo(x,y));
    ctx.closePath();
    if (fill) {ctx.fillStyle = fill; ctx.fill();}
    if (stroke) {ctx.strokeStyle = stroke; ctx.lineWidth = width; ctx.stroke();}
  }
  circle(ctx, x, y, r, fill, stroke, width = 1) {
    ctx.beginPath(); ctx.arc(x, y, r, 0, Math.PI * 2);
    if (fill) {ctx.fillStyle=fill; ctx.fill();}
    if (stroke) {ctx.strokeStyle=stroke; ctx.lineWidth=width; ctx.stroke();}
  }
  at(p) {
    const [x,y] = this.xy(p);
    const l = this.layout;
    return [l.x + (x - l.left + .5) * l.unit, l.y + (y - l.top + .5) * l.unit];
  }
  // Aligned hull plates, articulated tracks and a traversing turret share a 100-unit drawing.
  tank(ctx, x, y, extent, side, heading, aim, opacity = 1) {
    const red = side === "red";
    const model = this.scene.board?.weapons?.[side]?.name || "Standard";
    const sniper = model === "Sniper";
    const brawler = model === "Brawler";
    const armor = red ? "#d65e49" : "#46a2ad";
    const trim = red ? "#ffb49a" : "#a2f1e5";
    const shade = red ? "#833e39" : "#285463";
    const ink = "#172429";
    ctx.save(); ctx.translate(x, y); ctx.scale(extent / 100, extent / 100);
    ctx.rotate(heading); ctx.globalAlpha *= opacity;
    ctx.save();
    ctx.scale(sniper ? 1.04 : 1, sniper ? .77 : brawler ? 1.1 : 1);
    for (const s of [-1,1]) {
      ctx.save(); ctx.scale(1,s);
      this.poly(ctx,[[-42,17],[-36,12],[30,12],[42,21],[42,28],[34,34],[-34,34],[-42,28]],ink);
      this.poly(ctx,[[-36,20],[-30,16],[31,16],[36,21],[34,29],[-34,29]],"#62645a");
      for (let t=-29;t<=30;t+=8) this.line(ctx,[[t,18],[t-2,28]],"#323835",3);
      this.poly(ctx,[[-37,21],[-30,16],[29,16],[35,21]],shade);
      this.line(ctx,[[-30,17],[27,17]],trim,1.5);
      ctx.restore();
    }
    this.poly(ctx,[[-40,-13],[-33,-20],[19,-20],[38,-10],[40,9],[23,19],[-34,19],[-40,12]],armor,ink,3.4);
    this.poly(ctx,[[21,-18],[36,-9],[36,7],[24,13],[17,9]],trim);
    this.poly(ctx,[[-35,10],[21,10],[35,5],[24,16],[-33,16]],shade);
    this.poly(ctx,[[-35,-11],[-19,-11],[-16,-6],[-16,8],[-35,8]],ink);
    for(let j=-7;j<8;j+=4) this.line(ctx,[[-32,j],[-20,j]],"#a4a393",1.8);
    this.line(ctx,[[-34,-14],[-20,-14]],trim,2);
    ctx.restore();
    ctx.rotate(aim - heading);
    const muzzle = sniper ? 55 : brawler ? 37 : 47;
    this.poly(ctx,[[4,-4],[muzzle,-4],[muzzle,3],[4,3]],"#62665b",ink,2.1);
    this.poly(ctx,[[muzzle-8,-6],[muzzle+2,-6],[muzzle+2,5],[muzzle-8,5]],ink);
    this.line(ctx,[[muzzle-6,-3.5],[muzzle,-3.5]],trim,2);
    this.poly(ctx,[[-17,-13],[2,-15],[14,-9],[18,-1],[11,10],[-7,14],[-18,8],[-21,-2]],armor,ink,2.7);
    this.poly(ctx,[[-17,4],[-6,9],[9,6],[15,-1],[12,8],[-7,13],[-17,8]],shade);
    this.line(ctx,[[-14,-11],[0,-13],[10,-8]],trim,2.8);
    this.circle(ctx,-5,-2,7,shade,ink,1.3);
    this.line(ctx,[[-9,-4],[-2,-4]],trim,1.8);
    if(red) {
      this.line(ctx,[[1,6],[6,3]],"#f2dabc",2.5);
      this.line(ctx,[[4,7.5],[9,4.5]],"#f2dabc",2.5);
    } else {
      this.poly(ctx,[[1,4],[6,1],[8,6]],"#e4ece2");
    }
    ctx.restore();
  }
  wall(ctx,p) {
    const [x,y] = this.at(p), unit=this.layout.unit;
    ctx.save(); ctx.translate(x,y); ctx.scale(unit,unit);
    ctx.fillStyle="#121d23";ctx.fillRect(-.40,-.38,.89,.86);
    ctx.fillStyle="#717e82";ctx.fillRect(-.45,-.45,.89,.82);
    ctx.fillStyle="#34454d";ctx.fillRect(-.42,-.42,.83,.72);
    ctx.fillStyle="#53636a";ctx.fillRect(-.38,-.38,.75,.61);
    this.line(ctx,[[-.36,-.35],[.34,-.35]],"#8a999d",.025);
    this.line(ctx,[[-.18,-.04],[.18,-.04]],"#758489",.022);
    for(const x of [-.28,.28]) for(const y of [-.26,.13]) this.circle(ctx,x,y,.028,"#2a383f");
    for(let i=0;i<4;i++) this.line(ctx,[[-.19+i*.10,.32],[-.13+i*.10,.25]],"#c7ac76",.035);
    ctx.restore();
  }
  flag(ctx,p,upcoming,marker) {
    const [x,y]=this.at(p), u=this.layout.unit;
    ctx.save(); ctx.translate(x,y); ctx.scale(u,u);
    ctx.fillStyle=upcoming?"#becbce10":"#edac4260";ctx.fillRect(-.47,-.47,.94,.94);
    if(upcoming) {
      ctx.setLineDash([.10,.09]);ctx.strokeStyle="#a1b5bb";ctx.lineWidth=.034;
      ctx.strokeRect(-.41,-.41,.82,.82);
    } else {
      for(const a of [-1,1]) for(const b of [-1,1])
        this.line(ctx,[[a*.23,b*.42],[a*.42,b*.42],[a*.42,b*.23]],"#f3b960",.046);
      for(let i=0;i<4;i++) this.line(ctx,[[-.16+i*.085,.34],[-.11+i*.085,.27]],"#b99555",.029);
    }
    if(marker) {
      ctx.fillStyle=upcoming?"#b6c7cc":"#ffe2a5";
      ctx.font="bold .32px ui-monospace,Menlo,monospace";
      ctx.textAlign="center";ctx.textBaseline="middle";ctx.fillText(marker,0,0);
    }
    ctx.restore();
  }
  base(ctx,w,h) {
    const wash=ctx.createLinearGradient(0,0,w,h);
    wash.addColorStop(0,"#18242b");wash.addColorStop(1,"#10191f");
    ctx.fillStyle=wash;ctx.fillRect(0,0,w,h);
  }
  floorImage(w,h,dpr) {
    const {board,goals:active,nextGoals:upcoming,zone,nextZone}=this.scene;
    const {x,y,unit:u,left,top,cols,rows}=this.layout;
    const key=JSON.stringify([w,h,dpr,left,top,cols,rows,board.walls,active,upcoming]);
    if(key===this.floorKey) return;
    this.floorKey=key;
    this.floor.width=this.canvas.width; this.floor.height=this.canvas.height;
    const ctx=this.floor.getContext("2d");
    ctx.setTransform(dpr,0,0,dpr,0,0); this.base(ctx,w,h);
    const spanX=cols*u, spanY=rows*u;
    ctx.fillStyle="#38474f";ctx.fillRect(x-2,y-2,spanX+4,spanY+4);
    for(let j=top;j<top+rows;j++) for(let i=left;i<left+cols;i++) {
      const [cx,cy]=this.at([i,j]), tileX=cx-u/2,tileY=cy-u/2;
      ctx.fillStyle=(i*7+j*11+i*j)%5===0?"#29383f":(i+j)%2===0?"#26343c":"#27353d";
      ctx.fillRect(tileX+.55,tileY+.55,u-1.1,u-1.1);
      if((i*5+j*17)%11===0) {
        this.line(ctx,[[tileX+u*.2,tileY+u*.72],[tileX+u*.29,tileY+u*.76],[tileX+u*.42,tileY+u*.71]],"#83919933",.8);
      }
      if((i+j)%3===0) {
        ctx.fillStyle="#97a6a744";ctx.fillRect(tileX+u*.21,tileY+u*.25,.8,.8);
      }
    }
    for(let i=0;i<=cols;i++) if((left+i)%4===0) this.line(ctx,[[x+i*u,y],[x+i*u,y+spanY]],"#67777f55",.9);
    for(let j=0;j<=rows;j++) if((top+j)%4===0) this.line(ctx,[[x,y+j*u],[x+spanX,y+j*u]],"#67777f55",.9);
    for(const p of upcoming) if(!active.some(q=>this.same(p,q))) this.flag(ctx,p,true,nextZone[0]);
    for(const p of active) this.flag(ctx,p,false,zone[0]);
    for(const p of board.walls || []) this.wall(ctx,p);
    const fs=Math.max(8,Math.min(11,u*.45));
    ctx.fillStyle="#aebdc2";ctx.font=`600 ${fs}px ui-monospace, Menlo, monospace`;
    ctx.textBaseline="middle";ctx.textAlign="center";
    for(let i=0;i<cols;i++) {
      const px=x+(i+.5)*u, label=String.fromCharCode(65+left+i);
      ctx.fillText(label,px,y-9);
      if(w>480 && h>360) ctx.fillText(label,px,y+spanY+10);
    }
    for(let j=0;j<rows;j++) {
      const py=y+(j+.5)*u, label=String(top+j+1);
      ctx.fillText(label,x-12,py);
      if(w>480 && h>360) ctx.fillText(label,x+spanX+12,py);
    }
    for(const dx of [0,spanX]) for(const dy of [0,spanY]) {
      const hx=x+dx,hy=y+dy;
      this.line(ctx,[[hx+(dx===0?5:-5),hy],[hx,hy],[hx,hy+(dy===0?5:-5)]],"#83959b",1.8);
    }
  }
  titleImage(ctx,w,h) {
    this.base(ctx,w,h);
    const u=Math.min(w,h)/7.2;
    ctx.save();
    for(let x=w*.5 % u;x<w;x+=u) this.line(ctx,[[x,0],[x,h]],"#74826d28",.8);
    for(let y=h*.48 % u;y<h;y+=u) this.line(ctx,[[0,y],[w,y]],"#74826d28",.8);
    const ax=w*.34,ay=h*.58,bx=w*.70,by=h*.32;
    for(const [px,py] of [[ax,ay],[bx,by]]) {
      const r=u*1.55;
      ctx.setLineDash([3,7]); this.circle(ctx,px,py,r,undefined,"#71806e77",1);ctx.setLineDash([]);
      this.line(ctx,[[px-r-6,py],[px-r+5,py]],"#6e7a68",1.2);
      this.line(ctx,[[px+r-5,py],[px+r+6,py]],"#6e7a68",1.2);
      this.line(ctx,[[px,py-r-5],[px,py-r+5]],"#6e7a68",1.2);
      this.line(ctx,[[px,py+r-5],[px,py+r+5]],"#6e7a68",1.2);
    }
    this.line(ctx,[[w*.03,h*.85],[ax-u*.9,ay+u*.55]],"#a5674980",2,[2,6]);
    this.line(ctx,[[w*.98,h*.12],[bx+u*.86,by-u*.55]],"#587a807d",2,[2,6]);
    // A large unscored field illustration introduces the two seats.
    this.tank(ctx,bx,by,u*2.1,"blue",Math.PI*.84,Math.PI*.83,.92);
    this.tank(ctx,ax,ay,u*2.45,"red",-.35,-.27,1);
    ctx.restore();
  }
  viewport(scene,size) {
    // Keep all legal destination choices visible. During playback the frame is pinned
    // to the whole round, so the camera never jumps ahead of a moving tank.
    if(scene.fullBoard) return {left:0,top:0,cols:size,rows:size};
    const r=scene.record;
    const cells=[...(scene.board.walls || []), ...scene.goals, ...scene.nextGoals];
    if(r) {
      for(const seat of ["red","blue"]) cells.push(r.start[seat],r.end[seat],...(r.orders[seat].path || []));
    } else {
      cells.push(scene.state.red,scene.state.blue,...(scene.options||[]).map(option=>option.end));
    }
    if(this.cursor && document.activeElement===this.canvas) cells.push(this.cursor);
    const points=cells.map(p=>this.xy(p));
    const extent=axis=>{
      const positions=points.map(p=>p[axis]);
      const low=Math.max(0,Math.min(...positions)-1), high=Math.min(size-1,Math.max(...positions)+1);
      const span=Math.min(size,Math.max(10,high-low+1));
      return [Math.min(size-span,Math.max(0,Math.floor((low+high+1-span)/2))),span];
    };
    const [left,cols]=extent(0),[top,rows]=extent(1);
    return {left,top,cols,rows};
  }
  paint() {
    const ctx=this.ctx;
    const w=this.canvas.clientWidth,h=this.canvas.clientHeight;
    if(!ctx || !w || !h) return;
    const dpr=Math.min(window.devicePixelRatio || 1,2.5);
    if(this.canvas.width!==Math.round(w*dpr)||this.canvas.height!==Math.round(h*dpr)) {
      this.canvas.width=Math.round(w*dpr);this.canvas.height=Math.round(h*dpr);
    }
    ctx.setTransform(dpr,0,0,dpr,0,0);
    const s=this.scene, n=Number(s.board?.size);
    if(!s.state || !n) {
      this.layout=null;
      const key=`intro-${w}-${h}-${dpr}`;
      if(key!==this.floorKey) {
        this.floorKey=key; this.floor.width=this.canvas.width;this.floor.height=this.canvas.height;
        const layer=this.floor.getContext("2d");layer.setTransform(dpr,0,0,dpr,0,0);this.titleImage(layer,w,h);
      }
      ctx.drawImage(this.floor,0,0,w,h);return;
    }
    const inset=w<440?20:25;
    const frame=this.viewport(s,n);
    const unit=Math.min((w-inset*2)/frame.cols,(h-inset*2)/frame.rows);
    if(unit<=0) return;
    this.layout={...frame,size:n,unit,x:(w-unit*frame.cols)/2,y:(h-unit*frame.rows)/2};
    this.floorImage(w,h,dpr);ctx.drawImage(this.floor,0,0,w,h);
    if(s.record) this.replay(ctx,s.record,Math.max(0,Math.min(1,s.progress ?? 1)));
    else this.planning(ctx);
    if(document.activeElement===this.canvas && this.cursor) {
      const [cx,cy]=this.at(this.cursor),r=unit*.48;
      ctx.save();ctx.strokeStyle="#fff";ctx.lineWidth=3;ctx.strokeRect(cx-r,cy-r,2*r,2*r);
      ctx.strokeStyle="#222d2b";ctx.lineWidth=1.4;ctx.setLineDash([4,2]);ctx.strokeRect(cx-r,cy-r,2*r,2*r);ctx.restore();
    }
  }
  route(ctx,points,color,actual=false) {
    if(points.length<2)return;
    const u=this.layout.unit;
    const pts=points.map(p=>this.at(p));
    this.line(ctx,pts,"#1020299c",Math.max(2.7,u*.11));
    this.line(ctx,pts,color,Math.max(1.6,u*(actual?.073:.055)),
      actual?[u*.09,u*.105]:[Math.max(3,u*.19),Math.max(2,u*.12)]);
    if(actual) return;
    for(const [x,y] of pts.slice(1,-1)) this.circle(ctx,x,y,Math.max(1.8,u*.07),color,"#f6f1e2",1);
  }
  bearing(a,b,fallback=0) {
    const [ax,ay]=this.xy(a),[bx,by]=this.xy(b);
    return ax===bx && ay===by ? fallback : Math.atan2(by-ay,bx-ax);
  }
  planning(ctx) {
    const {state,selected,path,options,preview,sightVisible}=this.scene,u=this.layout.unit;
    for(const option of options||[]) {
      const [x,y]=this.at(option.end);
      ctx.fillStyle="#e18d551c";ctx.fillRect(x-u*.46,y-u*.46,u*.92,u*.92);
      this.circle(ctx,x,y,Math.max(1.2,u*.045),"#f4b68ca8");
    }
    const steps=path || [], dest=selected || steps.at(-1);
    const start=state.red, target=state.blue;
    this.route(ctx,[start,...steps],this.colors.red);
    if(this.scene.action==="Smoke" && preview?.end) {
      const [x,y]=this.at(preview.end);
      ctx.save();ctx.setLineDash([u*.10,u*.09]);
      this.circle(ctx,x,y,u*.46,null,"#cededbbd",Math.max(1.4,u*.045));
      ctx.restore();
    }
    if(dest && !this.same(dest,start)) {
      const [x,y]=this.at(dest);
      ctx.save();ctx.translate(x,y);ctx.scale(u,u);
      this.poly(ctx,[[0,-.36],[.36,0],[0,.36],[-.36,0]],"#e6b39a55","#a64a2a",.054);ctx.restore();
      this.tank(ctx,x,y,u*.8,"red",this.bearing(steps.at(-2)||start,dest),this.bearing(dest,target),.48);
    }
    if(preview?.stop && preview.end) {
      const [x,y]=this.at(preview.end),v=u*.15;
      this.line(ctx,[[x-v,y-v],[x+v,y+v]],"#ff997b",Math.max(2,u*.09));
      this.line(ctx,[[x-v,y+v],[x+v,y-v]],"#ff997b",Math.max(2,u*.09));
    }
    if(preview && this.scene.action!=="Smoke" && sightVisible!==false) {
      const source=preview.end || dest || start;
      this.trace(ctx,source,target,preview,false,1,1,this.scene.board.weapons?.red);
    }
    for(const [seat,p,q] of [["red",start,target],["blue",target,start]]) {
      const a=this.bearing(p,q,seat==="red"?0:Math.PI);
      this.tank(ctx,...this.at(p),u*1.02,seat,seat==="red"?0:Math.PI,a);
    }
  }
  smoke(ctx,cell,phase) {
    const [x,y]=this.at(cell),u=this.layout.unit;
    const still=this.reduceMotion.matches;
    const drift=still ? .45 : phase;
    ctx.save();ctx.translate(x,y);ctx.scale(u,u);
    ctx.globalAlpha=still ? .9 : Math.min(1,.45+phase*4,(1-phase)*5);
    // Feathered lobes behind the chassis keep both its silhouette and the route visible.
    for(let i=0;i<8;i++) {
      const angle=i*Math.PI/4+.13;
      const spread=.35+.035*drift;
      const cx=Math.cos(angle)*spread,cy=Math.sin(angle)*spread-.035*drift;
      const radius=.27+.025*Math.sin(i*2);
      const mist=ctx.createRadialGradient(cx,cy,0,cx,cy,radius);
      mist.addColorStop(0,"#e0ebe7dd");mist.addColorStop(.64,"#c1d0cdb8");mist.addColorStop(1,"#afbfbd00");
      this.circle(ctx,cx,cy,radius,mist);
    }
    ctx.restore();
  }
  trace(ctx,from,to,sight,firing,intensity,reach,gun,smokeStop=false) {
    const a=this.at(from),b=this.at(to),u=this.layout.unit;
    if(this.same(from,to)) return;
    // An out-of-band order has no impact. Mark its origin when the target is too close
    // or a wall would make the disabled shot look like a cover interaction.
    const range=gun?.maximum ?? this.scene.board.attackRange;
    const inRange=sight.distance >= (gun?.minimum ?? 1) && sight.distance <= (range ?? Infinity);
    if (!inRange && (sight.distance < (gun?.minimum ?? 1) || sight.blocker)) {
      this.circle(ctx,...a,u*.46,null,"#98774a",Math.max(1.5,u*.05));
      return;
    }
    let fraction=1;
    const blocker=smokeStop ? null : sight?.blocker;
    if(smokeStop) fraction=Math.max(0,1-u*.60/Math.hypot(b[0]-a[0],b[1]-a[1]));
    if(blocker) {
      const mid=this.at(blocker);
      // Clip this display segment against the specific wall reported by the referee.
      fraction=0;
      for(let i=0;i<2;i++) {
        const d=b[i]-a[i];
        if(!d)continue;
        const entry=(mid[i]-Math.sign(d)*u*.5-a[i])/d;
        fraction=Math.max(fraction,entry);
      }
      fraction=Math.max(0,Math.min(1,fraction));
      if(!firing) {ctx.save();ctx.strokeStyle="#d5a14f";ctx.lineWidth=Math.max(1.4,u*.06);
      ctx.strokeRect(mid[0]-u*.44,mid[1]-u*.44,u*.88,u*.88);ctx.restore();}
    }
    const reachLimit=(firing || gun) && Number.isFinite(range) && sight.distance>0 ? Math.min(1,range/sight.distance) : 1;
    const reachesBlocker=fraction<=reachLimit;
    const end=a.map((v,i)=>v+(b[i]-v)*Math.min(fraction,reachLimit));
    const displayEnd=a.map((v,i)=>v+(end[i]-v)*reach);
    const ink=blocker?"#f5bd67":sight?.canHit?"#ffb69c":"#a3b6bc";
    ctx.save();ctx.globalAlpha*=intensity;
    if(firing) {
      const span=Math.hypot(end[0]-a[0],end[1]-a[1]);
      const barrel=gun?.name==="Sniper"?.56:gun?.name==="Brawler"?.39:.49;
      const muzzle=a.map((v,i)=>v+(end[i]-v)*Math.min(.88,u*barrel/(span || 1)));
      const shot=muzzle.map((v,i)=>v+(end[i]-v)*reach);
      this.line(ctx,[muzzle,shot],"#f0b45877",Math.max(3,u*.14));
      this.line(ctx,[muzzle,shot],"#fff1b5",Math.max(1.5,u*.052));
      this.circle(ctx,...shot,Math.max(1.5,u*.064),"#fff5ce");
    } else {
      this.line(ctx,[a,displayEnd],ink,Math.max(1.4,u*.06),[2,Math.max(3,u*.13)]);
    }
    if(blocker && inRange && reachesBlocker && reach>=1 && firing) {
      const [x,y]=end,[cx,cy]=this.at(blocker);
      const dx=x-cx,dy=y-cy;
      // A corner contact lights both incident faces. A face contact lights only that face.
      ctx.shadowColor="#ffab49";ctx.shadowBlur=Math.min(5,u*.12);
      for(const axis of [0,1]) {
        const offset=axis===0?dx:dy;
        if(Math.abs(offset)<u*.49) continue;
        const edge=Math.sign(offset)*u*.44;
        const pts=axis===0?[[cx+edge,cy-u*.37],[cx+edge,cy+u*.37]]:
          [[cx-u*.38,cy+edge],[cx+u*.38,cy+edge]];
        this.line(ctx,pts,"#ffc36c",Math.max(1.6,u*.045));
      }
      ctx.shadowBlur=0;
      const away=Math.atan2(a[1]-y,a[0]-x);
      for(const spread of [-1.1,-.62,0,.71,1.22]) {
        const angle=away+spread,len=u*(.18+.09*Math.abs(spread));
        this.line(ctx,[[x,y],[x+len*Math.cos(angle),y+len*Math.sin(angle)]],"#ffe8ab",Math.max(1,u*.028));
      }
      this.circle(ctx,x,y,Math.max(1.4,u*.06),"#fff6cf");
    }
    ctx.restore();
  }
  replay(ctx,r,t) {
    const u=this.layout.unit,start=r.start,end=r.end;
    const seats=["red","blue"];
    const maxSteps=Math.max(1,...seats.map(seat=>r.paths[seat].length));
    const ticks=Math.max(0,Math.min(1,(t-.08)/.53))*maxSteps;
    const positions={},headings={};
    for(const seat of seats) {
      const path=[start[seat],...r.paths[seat]].map(p=>this.xy(p));
      const k=Math.min(ticks,path.length-1),at=Math.floor(k),next=Math.min(path.length-1,at+1);
      const eased=this.reduceMotion.matches ? 0 : (k-at)**2*(3-2*(k-at));
      positions[seat]=path[at].map((v,i)=>v+(path[next][i]-v)*eased);
      const fallback=seat==="red"?0:Math.PI;
      headings[seat]=next!==at?this.bearing(path[at],path[next],fallback):at?this.bearing(path[at-1],path[at],fallback):fallback;
      if(t<.76) this.route(ctx,[path[0],...(r.orders?.[seat]?.path || [])],this.colors[seat]+"88");
      this.route(ctx,[...path.slice(0,at+1),positions[seat]],this.colors[seat]+(t<.84?"df":"99"),true);
    }
    const firing=t>=.61 && t<.86;
    const fire=(t-.61)/.25;
    if(firing) for(const seat of seats) {
      if(r.orders?.[seat]?.action==="Smoke") this.smoke(ctx,end[seat],fire);
    }
    for(const seat of seats) {
      const other=seat==="red"?"blue":"red";
      const aim=this.bearing(positions[seat],positions[other],headings[seat]);
      this.tank(ctx,...this.at(positions[seat]),u*1.02,seat,headings[seat],aim);
    }
    if(firing) {
      for(const seat of seats) {
        const other=seat==="red"?"blue":"red";
        if(String(r.orders?.[seat]?.action).toLowerCase()!=="attack") continue;
        const intensity=this.reduceMotion.matches?1:Math.min(1,(1-fire)*2.2);
        // Older standard records store only Red's directional blocker. Blue's
        // blocked discharge can be shown at source without guessing a wall.
        const smokeStop=r.smokeStops?.[seat]===true;
        if(!smokeStop && seat==="blue" && !r.sight.blockers && r.sight.blocker) {
          const [x,y]=this.at(end[seat]);
          this.circle(ctx,x,y,u*.45,null,"#b7a175",Math.max(1,u*.038));
          continue;
        }
        const sight = r.sight.blockers ? {...r.sight, blocker:r.sight.blockers[seat]} : r.sight;
        const gun = this.scene.board.weapons?.[seat];
        this.trace(ctx,end[seat],end[other],{...sight,canHit:r.hits[seat]},true,intensity,Math.min(1,fire*3),gun,smokeStop);
        if(!smokeStop && r.hits?.[seat] && fire>.31) {
          const [x,y]=this.at(end[other]);
          ctx.save();ctx.globalAlpha=.82*(1-fire);
          this.circle(ctx,x,y,u*(.37+fire*.28),undefined,"#bb5930",Math.max(2,u*.09));
          ctx.restore();
        }
      }
    }
    if(t>=.84) for(const seat of seats) {
      const delta=end[seat+"Score"]-start[seat+"Score"];
      if(!(delta>0)) continue;
      const [x,y]=this.at(end[seat]),fs=Math.max(9,Math.min(15,u*.41));
      ctx.save();ctx.font=`bold ${fs}px ui-monospace,Menlo,monospace`;
      ctx.textBaseline="middle";ctx.textAlign="center";
      const pulse=this.reduceMotion.matches ? 1 : Math.min(1,(t-.84)/.14);
      this.circle(ctx,x,y,u*(.41+.065*pulse),undefined,"#ffc473",Math.max(1.6,u*.047));
      const ly=y-u*.46,tag="+"+delta;
      ctx.fillStyle="#e9c05e";ctx.fillRect(x-fs,ly-fs*.65,fs*2,fs*1.3);
      ctx.fillStyle="#4b422d";ctx.fillText(tag,x,ly);ctx.restore();
    }
  }
}

// Controls hold the editable draft and playback position. Accepted orders, forecasts,
// outcomes and scores always come from the local match service.
(() => {
  "use strict";
  const el = id => document.getElementById(id);
  const cell = ([x, y]) => String.fromCharCode(65 + x) + (y + 1);
  const title = seat => seat === "red" ? "Red" : "Blue";
  const notation = value => String(value || "").replace(/\((\d+),\s*(\d+)\)/g, (_, x, y) => cell([Number(x), Number(y)]));
  const make = (tag, text, className) => {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (className) node.className = className;
    return node;
  };
  const setText = (id, value) => {
    if (el(id).textContent !== value) el(id).textContent = value;
  };
  const visible = (id, yes) => { el(id).hidden = !yes; };
  new Arena(el("poster"));
  const arena = new Arena(el("board"), selectCell);
  const viewPath = id => "/api/matches/" + encodeURIComponent(id);
  const reduced = window.matchMedia("(prefers-reduced-motion: reduce)");
  let token = "", lunaAvailable = false;
  let session = null, epoch = 0, requestSerial = 0, creating = false, polling = false;
  let draft = null, previewSerial = 0, previewAbort, pollTimer, noticeTimer;
  let playback, seen = 0, frame = 0, lastTime = null, lastScreen = "", statKey = "", optionKey = "";
  let archiveSerial = 0;
  function notify(message, duration = 6500) {
    clearTimeout(noticeTimer);
    setText("notice", notation(message)); visible("notice", Boolean(message));
    if (message && duration) noticeTimer = setTimeout(() => visible("notice", false), duration);
  }
  async function api(path, body, signal, allowRenew = true) {
    const init = {cache: "no-store", signal};
    if (body !== undefined) {
      init.method = "POST";
      init.headers = {"Content-Type": "application/json", "X-SO-Token": token};
      init.body = JSON.stringify(body);
    }
    let response;
    try { response = await fetch(path, init); }
    catch (error) {
      if (error.name === "AbortError") throw error;
      throw new Error("Connection interrupted. Reconnecting to the local game…");
    }
    const data = await response.json();
    if (allowRenew && response.status === 403 && data.error?.includes("renew the local session")) {
      const fresh = await api("/api/bootstrap");
      token = fresh.token; lunaAvailable = fresh.lunaAvailable; updateLaunch();
      return api(path, body, signal, false);
    }
    if (!response.ok) {
      const error = new Error(String(data.error || "The game could not complete that request."));
      error.status = response.status;
      throw error;
    }
    return data;
  }
  function clearSession() {
    ++epoch; ++requestSerial; ++previewSerial;
    clearTimeout(pollTimer); cancelAnimationFrame(frame); previewAbort?.abort();
    session = null; draft = null; polling = false; creating = false;
    seen = 0; lastTime = null; lastScreen = ""; statKey = ""; optionKey = "";
    playback = {kind: "live", index: -1, progress: 1, playing: false};
    notify("");
  }
  function hashFor(id) { return "#match=" + encodeURIComponent(id); }
  function locationId() { return new URLSearchParams(location.hash.slice(1)).get("match"); }
  function setLocation(id) {
    const hash = id ? hashFor(id) : "";
    if (location.hash !== hash) history.pushState(null, "", location.pathname + location.search + hash);
  }
  function lobby() {
    clearSession(); visible("match", false); visible("lobby", true);
    el("match").removeAttribute("data-id"); el("match").removeAttribute("data-status");
    updateLaunch(); document.title = "Steel Onslaught V2";
  }
  function updateLaunch() {
    el("play-human").disabled = !token || creating;
    el("watch-luna").disabled = !token || !lunaAvailable || creating;
    setText("luna-note", token && !lunaAvailable ? "Sign in to Codex on this Mac to run Luna pilots." : "");
  }
  function show(view, fromHistory = false) {
    clearSession();
    visible("lobby", false); visible("match", true);
    session = view; seen = view.rounds.length;
    if (fromHistory && view.rounds.length && view.status !== "playing") {
      const round = new URLSearchParams(location.hash.slice(1)).get("round");
      const index = view.rounds.findIndex(record => String(record.number) === round);
      startPlayback(index < 0 ? 0 : index, "replay", true, index >= 0);
    } else if (view.mode === "luna" && view.rounds.length) {
      startPlayback(view.rounds.length - 1, "live", true);
    }
    sync(); schedulePoll();
    document.title = (view.mode === "luna" ? "Luna vs Luna" : "Your match") + " · Steel Onslaught";
  }
  function firstRelay(opening) { return "First relay · " + (opening === "blue" ? "East" : "West"); }
  function lobbySetup() {
    return {matchup:el("matchup").value, arena:el("arena").value,
      opening:el("opening").value, cards:el("cards").value};
  }
  async function createMatch(mode, setup = lobbySetup()) {
    if (creating || !token) return;
    creating = true; const nav = epoch;
    updateLaunch(); el("rematch").disabled = true;
    try {
      const view = await api("/api/matches", {mode, matchup:setup.matchup || "standard",
        arena:setup.arena || "switchyard", opening:setup.opening || "red", cards:setup.cards || "none"});
      if (nav !== epoch) return;
      setLocation(view.id); show(view);
      el("match-title").focus({preventScroll:true});
    } catch (error) { if (nav === epoch) notify(error.message); }
    finally { if (nav === epoch) creating = false; updateLaunch(); el("rematch").disabled = false; }
  }
  async function openMatch(id) {
    lobby(); const nav = epoch;
    try {
      const view = await api(viewPath(id));
      if (nav !== epoch) return;
      show(view, true);
    } catch (error) {
      if (nav !== epoch) return;
      if (error.status === 404) setLocation(null);
      notify(error.message);
    }
  }
  function schedulePoll() {
    clearTimeout(pollTimer);
    if (session?.status === "playing") pollTimer = setTimeout(refresh, document.hidden ? 3000 : 650);
  }
  function applyUpdate(view) {
    session = view;
    if (playback.kind === "live" && !playingRecord() && seen < view.rounds.length) {
      startPlayback(seen, "live", true);
    }
    sync();
    if (planning() && draft.retryPreview) previewDraft();
    schedulePoll();
  }
  async function refresh() {
    if (!session || polling) return;
    const id = session.id, nav = epoch, serial = ++requestSerial;
    polling = true;
    try {
      const view = await api(viewPath(id));
      if (nav !== epoch || serial !== requestSerial) return;
      applyUpdate(view);
    } catch (error) {
      if (nav === epoch && serial === requestSerial) notify(error.message, 2500);
    } finally {
      if (nav === epoch) { polling = false; schedulePoll(); }
    }
  }
  function playingRecord() { return playback.index >= 0 && !!session?.rounds[playback.index]; }
  function humanTurn() { return session?.mode === "human" && session.status === "playing" && !session.ready.red; }
  function planning() { return humanTurn() && !playingRecord(); }
  function newDraft() {
    const key = session.id + ":" + session.round;
    if (draft?.key === key) return;
    ++previewSerial; previewAbort?.abort();
    draft = {key, path: [], action: "Hold", draw: false, forecast: null, error: "", locking: false, accepted:false, commandId:null};
    optionKey = "";
    try {
      const saved = JSON.parse(sessionStorage.getItem("steel-draft:" + session.id));
      const actions = session.current.redSmoke ? ["Hold","Attack","Smoke"] : ["Hold","Attack"];
      if (saved?.key === key && Array.isArray(saved.path) && actions.includes(saved.action)) {
        Object.assign(draft, {path:saved.path, action:saved.action, draw:!!saved.draw, commandId:saved.commandId || null});
      }
    } catch { /* Storage can be unavailable in a private browser. */ }
    previewDraft();
  }
  function saveDraft() {
    const {key, path, action, draw, commandId} = draft;
    try { sessionStorage.setItem("steel-draft:" + session.id, JSON.stringify({key, path, action, draw, commandId})); }
    catch { /* The live order is still available in memory. */ }
  }
  function edit(path, action = draft.action) {
    if (!planning() || !draft || draft.locking || draft.accepted) return;
    draft.path = path; draft.action = action; draft.commandId = null;
    saveDraft(); previewDraft(); renderPlanner(); renderBoard();
  }
  function selectCell(chosen) {
    if (!planning() || !draft || draft.locking || draft.accepted) return;
    if (draft.draw) {
      if (draft.path.length >= session.board.maxSteps) { notify("The route already has four steps. Undo a step to change it."); return; }
      edit([...draft.path, chosen]); return;
    }
    const opt = session.options.find(option => String(option.end) === String(chosen));
    if (opt) edit(opt.path);
    else notify(cell(chosen) + " has no suggested route this round.");
  }
  async function previewDraft() {
    const serial = ++previewSerial, nav = epoch, current = draft;
    previewAbort?.abort(); previewAbort = new AbortController();
    current.forecast = null; current.error = ""; current.retryPreview = false;
    try {
      const forecast = await api(viewPath(session.id) + "/preview", {
        round: session.round, path:current.path, action:current.action
      }, previewAbort.signal);
      if (nav !== epoch || current !== draft || serial !== previewSerial) return;
      current.forecast = forecast;
    } catch (error) {
      if (nav !== epoch || current !== draft || serial !== previewSerial || error.name === "AbortError") return;
      current.error = notation(error.message); current.retryPreview = !error.status || error.status >= 500;
    }
    if (planning()) { renderPlanner(); renderBoard(); }
  }
  async function lock() {
    if (!planning() || !draft?.forecast || draft.locking || draft.accepted) return;
    const current = draft, id = session.id, nav = epoch;
    current.locking = true;
    current.commandId ||= crypto.randomUUID(); saveDraft(); renderPlanner();
    try {
      await api(viewPath(id) + "/order", {round:session.round, commandId:current.commandId, path:current.path, action:current.action});
      if (nav !== epoch) return;
      current.accepted = true;
      if (current === draft && planning()) renderPlanner();
      await refresh();
    } catch (error) {
      if (nav === epoch) { notify(error.message); await refresh(); }
    } finally {
      if (nav === epoch && current === draft) {
        current.locking = false; if (planning()) renderPlanner();
      }
    }
  }
  function startPlayback(index, kind, playing, singleRound = false) {
    if (!session?.rounds[index]) return;
    playback = {index, kind, playing, progress:0, singleRound};
    lastScreen = ""; lastTime = null;
    cancelAnimationFrame(frame);
    if (playing) frame = requestAnimationFrame(tick);
  }
  function returnLive() {
    cancelAnimationFrame(frame);
    playback = {kind:"live",index:-1,progress:1,playing:false};
    seen = session.rounds.length; lastTime = null; sync();
  }
  function playRound(index, playing = false) {
    if (!session.rounds.length) return;
    startPlayback(Math.max(0, Math.min(index, session.rounds.length - 1)), "replay", playing);
    if (!playing) playback.progress = 1;
    sync();
  }
  function tick(time) {
    if (!playingRecord() || !playback.playing) return;
    const elapsed = lastTime === null ? 0 : Math.min(250, time - lastTime);
    lastTime = time;
    const duration = reduced.matches ? 2700 : 3900;
    playback.progress = Math.min(1, playback.progress + elapsed * Number(el("speed").value) / duration);
    if (playback.progress >= 1) {
      seen = Math.max(seen, playback.index + 1);
      if (!playback.singleRound && playback.index + 1 < session.rounds.length) {
        startPlayback(playback.index + 1, playback.kind, true); sync(); return;
      }
      if (playback.kind === "live") { returnLive(); return; }
      playback.playing = false;
    }
    const key = stage();
    if (key !== lastScreen || !playback.playing) sync();
    else renderBoard();
    if (playback.playing) frame = requestAnimationFrame(tick);
  }
  function stage() {
    if (!playingRecord()) return "live";
    const p = playback.progress;
    return p < .08 ? "Orders" : p < .61 ? "Movement" : p < .84 ? "Fire" : "Outcome";
  }
  function head() {
    const record = playingRecord() ? session.rounds[playback.index] : null;
    let state = session.current;
    if (record) {
      const phase = stage();
      state = phase === "Outcome" ? record.end : record.start;
      if (phase === "Fire") {
        state = {...record.start, red:record.end.red, blue:record.end.blue,
          redPressure:record.end.redPressure, bluePressure:record.end.bluePressure,
          redSmoke:record.end.redSmoke, blueSmoke:record.end.blueSmoke};
      }
    }
    return {record,state,number:record?.number ?? session.round};
  }
  function relayWindow({record,number}) {
    const board=session.board,interval=board.goalInterval;
    const first=number-(number-1)%interval, shift=first+interval;
    const cycle=board.goalCycle;
    const goals=record?.goals ?? session.phaseGoals ?? board.goals;
    const sameGroup=(a,b)=>a.length===b.length && a.every(([x,y])=>b.some(p=>p[0]===x && p[1]===y));
    const index=cycle.findIndex(group=>sameGroup(group,goals));
    const terminal=session.status!=="playing" && (!record ||
      (record.result && record.number===session.round && stage()==="Outcome"));
    const end=Math.min(shift-1,board.roundLimit,terminal?number:Infinity);
    const candidate=index<0 ? (record?.nextGoals ?? session.nextGoals) : cycle[(index+1)%cycle.length];
    const nextGoals=!terminal && shift<=board.roundLimit && candidate && !sameGroup(candidate,goals) ? candidate : [];
    const name=group=>group.reduce((sum,p)=>sum+p[0],0)/group.length < (board.size-1)/2 ? "West" : "East";
    return {goals,nextGoals,zone:name(goals),nextZone:nextGoals.length?name(nextGoals):"",first,end,shift,terminal};
  }
  function renderBoard() {
    if (!session) return;
    const view=head();
    const {record,state}=view;
    const plot = planning() && draft;
    arena.set({board:session.board, state, ...relayWindow(view),
      options:plot ? session.options : [], selected:plot ? (draft.path.at(-1) || state.red) : null,
      path:plot ? draft.path : [], action:plot ? draft.action : null, preview:plot ? draft.forecast : null, draw:plot && draft.draw,
      sightVisible:el("sight-toggle").checked, record, progress:playback.progress});
  }
  function renderStats(state) {
    const key = JSON.stringify([session.mode,state]);
    if (key === statKey) return;
    statKey = key;
    const tanks = ["red","blue"].map(seat => {
      const panel = make("div",undefined,"fleet " + seat);
      const heading = make("div",undefined,"fleet-name");
      heading.append(make("b",title(seat)),make("small",(session.mode === "luna" ? "Luna" : seat === "red" ? "You" : "Local pilot") + " · " + cell(state[seat])));
      panel.append(heading);
      for (const metric of ["Hull","Pressure","Score"]) {
        const val = state[seat + metric];
        const cap = {Hull:session.board.maxHull, Pressure:session.board.maxPressure, Score:session.board.scoreTarget}[metric];
        const line = make("div",undefined,"stat-line" + (metric === "Score" ? " score-line" : ""));
        const score = make("strong",String(val)); score.append(make("small"," / " + cap));
        line.append(make("span",metric === "Score" ? "Relay points" : metric,"stat-label"),score);
        panel.append(line);
        if (metric !== "Score") {
          const bar = make("div",undefined,"meter " + metric.toLowerCase()); bar.setAttribute("aria-hidden","true");
          for (let i=0; i<cap; i++) bar.append(make("i",undefined,i<val?"on":""));
          panel.append(bar);
        }
      }
      if (session.board.cards === "smoke") {
        const line = make("div",undefined,"stat-line");
        line.append(make("span","Smoke card","stat-label"),make("strong",state[seat + "Smoke"] ? "Ready" : "Spent"));
        panel.append(line);
      }
      return panel;
    });
    el("stats").replaceChildren(...tanks);
  }
  function renderPlanner() {
    if (!draft || !planning()) return;
    const state = session.current, dest = draft.path.at(-1) || state.red;
    if (optionKey !== draft.key) {
      el("destination").replaceChildren(...session.options.map(opt => {
        const name = cell(opt.end) + " · " + (opt.path.length ? opt.path.length + (opt.path.length === 1 ? " step" : " steps") : "Stay put");
        const option = make("option",name); option.value = String(opt.end); return option;
      }));
      optionKey = draft.key;
    }
    el("destination").value = String(dest);
    el("draw").setAttribute("aria-pressed",String(draft.draw));
    setText("draw", draft.draw ? "Drawing path" : "Draw path");
    setText("route-path",[state.red,...draft.path].map(cell).join(" → ") + (draft.draw ? " · Select each step" : ""));
    const disabled = draft.locking || draft.accepted;
    el("undo").disabled = disabled || !draft.path.length;
    el("destination").disabled = disabled; el("draw").disabled = disabled;
    const smokeGame = session.board.cards === "smoke";
    visible("smoke-action",smokeGame); visible("smoke-help",smokeGame);
    if (smokeGame) {
      setText("smoke-count",state.redSmoke ? "1 card" : "Spent");
      setText("smoke-help",state.redSmoke
        ? "Smoke costs one card and zero pressure. You can move, then protect your final cell for this firing phase."
        : "You have spent your Smoke card.");
    }
    for (const radio of document.querySelectorAll("[name=action]")) {
      radio.checked = radio.value === draft.action;
      radio.disabled = disabled || (radio.value === "Smoke" && !state.redSmoke);
    }
    const forecast = draft.forecast;
    setText("cost",forecast ? forecast.cost + " reserved · " + (state.redPressure - forecast.cost) + " left" : "");
    el("lock").disabled = disabled || !forecast;
    el("lock").firstChild.textContent = draft.accepted ? "Order locked " : draft.locking ? "Locking… " : "Lock order ";
    if (!forecast) {
      setText("forecast-text",draft.error || "Checking the route…"); setText("forecast-deltas",""); return;
    }
    const gun = session.board.weapons?.red;
    const band = gun ? gun.minimum + "–" + gun.maximum : "1–" + session.board.attackRange;
    const outOfBand = gun && (forecast.distance < gun.minimum || forecast.distance > gun.maximum);
    const sight = outOfBand ? gun.name + " cannot hit at range " + forecast.distance + " (weapon band " + band + ")."
      : forecast.blocker ? "Wall at " + cell(forecast.blocker) + " blocks the shot."
      : forecast.canHit ? "Clear shot at range " + forecast.distance + "."
      : "Out of range (" + forecast.distance + ", weapon band " + band + ").";
    const stopped = forecast.stop ? " " + notation(forecast.stop) : "";
    let explanation = sight;
    if (draft.action === "Smoke") {
      explanation = "Red spends its Smoke card at " + cell(forecast.end) + " and does not fire. If Blue attacks, Smoke prevents an otherwise clear, in-range hit at Red’s final cell.";
    } else if (draft.action === "Attack" && state.blueSmoke && forecast.canHit) {
      explanation += " Blue can spend Smoke to prevent the hit.";
    }
    setText("forecast-text","If Blue holds at " + cell(state.blue) + ": " + explanation + stopped);
    const end = forecast.forecast;
    const spent = forecast.spent;
    const rows = [];
    if (end) {
      for (const seat of ["red","blue"]) {
        const hull = seat + "Hull", points = seat + "Score";
        const row = make("span",title(seat) + " · Hull " + state[hull] + " → " + end[hull] + " · Points " + state[points] + " → " + end[points]);
        rows.push(row);
      }
    }
    if (spent !== forecast.cost) rows.push(make("span",spent + " pressure spent if stopped."));
    el("forecast-deltas").replaceChildren(...rows);
  }
  function roundHighlights(r) {
    const moments = [];
    const onRelay = pos => r.goals.some(goal => goal[0] === pos[0] && goal[1] === pos[1]);
    for (const seat of ["red", "blue"]) {
      const other = seat === "red" ? "blue" : "red";
      const wall = r.sight.blockers ? r.sight.blockers[seat] : r.sight.blocker;
      if (r.smokeStops?.[seat]) {
        const scored = r.end[other + "Score"] > r.start[other + "Score"];
        moments.push({label:"Smoke save", progress:.74, priority:Number(scored),
          caption:smokeSave(r,seat)});
      } else if (r.orders[seat].action === "Attack" && !r.hits[seat] && wall &&
          r.sight.distance >= (session.board.weapons?.[seat]?.minimum ?? 1) &&
          r.sight.distance <= (session.board.weapons?.[seat]?.maximum ?? session.board.attackRange)) {
        const cover = r.sight.blockers || seat === "red" ? "Cover at " + cell(wall) : "Cover";
        const scored = r.end[other + "Score"] > r.start[other + "Score"];
        const moved = r.paths[other].length > 0;
        const destination = moved ? title(other) + " moved to " + cell(r.end[other]) + ". " : "";
        moments.push({label:"Blocked shot", progress:.74, priority:Number(scored) * 2 + Number(moved),
          caption:destination + cover + " stopped " + title(seat) + "’s shot at range " + r.sight.distance +
            "."});
      }
      if (!onRelay(r.end[other]) || r.end[other + "Score"] !== r.start[other + "Score"]) continue;
      const points = r.end[other + "Score"];
      const score = title(other) + " stayed at " + points + (points === 1 ? " point." : " points.");
      if (!onRelay(r.end[seat]) && r.hits[seat] && r.end[other + "Hull"] === 0 && r.end[seat + "Hull"] > 0) {
        moments.push({label:"Relay denial", progress:1, priority:2,
          caption:title(seat) + " eliminated " + title(other) + " on the relay before scoring. " + score});
      } else if (!onRelay(r.start[seat]) && onRelay(r.end[seat]) && r.end.redHull && r.end.blueHull) {
        moments.push({label:"Relay denial", progress:1, priority:1,
          caption:title(seat) + " entered the active relay at " + cell(r.end[seat]) + ". Both tanks occupied it, so " + score});
      }
    }
    return moments;
  }
  function renderHighlights() {
    const box = el("highlights");
    if (box.dataset.match === session.id && box.dataset.status === session.status) return;
    box.dataset.match = session.id; box.dataset.status = session.status;
    box.replaceChildren();
    if (session.status !== "finished") return;
    const highlights = new Map();
    session.rounds.forEach((round, index) => {
      for (const moment of roundHighlights(round)) {
        const previous = highlights.get(moment.label);
        if (!previous || moment.priority > previous.priority) highlights.set(moment.label, {...moment, index});
      }
    });
    for (const moment of highlights.values()) {
      const round = session.rounds[moment.index];
      const button = make("button", moment.label + " · R" + round.number + " ↗");
      button.onclick = () => {
        startPlayback(moment.index, "replay", false);
        playback.progress = moment.progress;
        playback.highlight = moment.caption;
        sync();
      };
      box.append(button);
    }
  }
  function updateTransport() {
    const rounds = session.rounds.length, record = playingRecord();
    visible("transport", rounds > 0); if (!rounds) return;
    const n = record ? playback.index + 1 : rounds;
    el("timeline").max = String(rounds); el("timeline").value = String(n);
    setText("playback-round", n + " / " + rounds);
    setText("pause",record && playback.playing ? "Pause" : record && playback.progress < 1 ? "Play" : "Play round");
    visible("skip",record && playback.progress < 1);
    el("prev").disabled = record && n === 1;
    el("next").disabled = n >= rounds;
    visible("live", playback.kind === "replay" && session.status === "playing");
  }
  function actionLabel(action) { return action === "Hold" ? "Hold fire" : action; }
  function renderOrders(record) {
    const objectives = session.mode === "luna" ? record.pilotIntents : null;
    const recorded = Boolean(objectives?.red || objectives?.blue);
    setText("report-title",recorded ? "Pilot objectives & orders" : "Revealed orders");
    visible("intent-note",session.mode === "luna" && !recorded);
    const relay = relayWindow({record,number:record.number});
    el("decisions").replaceChildren(...["red","blue"].map(seat => {
      const order = record.orders[seat], row = make("div",undefined,"decision");
      row.dataset.seat = seat;
      row.append(make("h3",title(seat)));
      if (recorded) {
        const objective = objectives[seat];
        row.append(make("p",objective || "Objective not recorded","pilot-objective"));
        if (objective === "Capture the active relay" || objective === "Contest the active relay") {
          row.append(make("p",relay.zone,"objective-zone"));
        } else if (objective === "Set up for the next relay" && relay.nextZone) {
          row.append(make("p",relay.nextZone + " · opens R" + relay.shift,"objective-zone"));
        }
      }
      const route = order.path.length ? [record.start[seat],...order.path].map(cell).join(" → ")
        : "Stay at " + cell(record.start[seat]);
      row.append(make("p",actionLabel(order.action) + " · " + route,"order-path"));
      return row;
    }));
  }
  function renderReport(record, phase) {
    visible("report",Boolean(record));
    const complete = Boolean(record) && phase === "Outcome";
    visible("round-detail",complete);
    if (!complete) el("round-detail").open = false;
    setText("round-json",complete && el("round-detail").open ? JSON.stringify(record,null,2) : "");
    if (!record) {
      el("decisions").replaceChildren(); el("events").replaceChildren();
      delete el("report").dataset.frame;
      return;
    }
    const key = session.id + "/" + record.number + "/" + phase;
    if (el("report").dataset.frame === key) return;
    el("report").dataset.frame = key;
    setText("report-no","R" + String(record.number).padStart(2,"0"));
    renderOrders(record);
    visible("effects",complete || phase === "Fire");
    el("events").replaceChildren();
    if (!complete && phase !== "Fire") return;
    setText("effects-title",complete ? "Observed result" : "Fire result");
    const list = make("ul");
    if (complete) {
      for (const seat of ["red","blue"]) {
        const planned = record.orders[seat].path.at(-1);
        if (planned && cell(planned) !== cell(record.end[seat])) {
          list.append(make("li",title(seat) + " stopped at " + cell(record.end[seat]) + ", short of the ordered " + cell(planned) + "."));
        }
      }
    }
    const profiled = (session.board.weapons || record.smokeStops) && profileShots(record);
    for (const event of record.events) {
      if (!complete && !/shot|hits? |hold fire|line of fire|distance|deploys smoke/i.test(event)) continue;
      if (profiled?.length && /shot|hits? |line of fire|distance/i.test(event)) continue;
      list.append(make("li",notation(event)));
    }
    if (profiled?.length) list.prepend(...profiled.map(shot => make("li",shot)));
    el("events").replaceChildren(list);
  }
  function smokeSave(record, shooter) {
    const target = shooter === "red" ? "blue" : "red";
    return title(target) + "’s Smoke at " + cell(record.end[target]) + " stopped " + title(shooter) + "’s shot at range " + record.sight.distance + ".";
  }
  function profileShots(r) {
    const shots = [];
    for (const seat of ["red","blue"]) {
      if (r.orders[seat].action !== "Attack") continue;
      if (r.smokeStops?.[seat]) { shots.push(smokeSave(r,seat)); continue; }
      const gun = session.board.weapons[seat], d = r.sight.distance;
      const actor = title(seat) + " " + gun.name;
      if (r.hits[seat]) shots.push(actor + " hit for " + gun.damage + " damage.");
      else if (d < gun.minimum) shots.push(actor + " missed at range " + d + " (minimum " + gun.minimum + ").");
      else if (d > gun.maximum) shots.push(actor + " missed at range " + d + " (maximum " + gun.maximum + ").");
      else {
        const wall = r.sight.blockers?.[seat];
        shots.push(actor + " fired into cover" + (wall ? " at " + cell(wall) : "") + ".");
      }
    }
    return shots;
  }
  function phaseCaption(record) {
    const name = stage();
    if (!record) {
      if (session.status !== "playing") return ["Final",session.result || "Match closed."];
      if (planning()) return ["Planning",draft.draw ? "Select each adjacent cell in order. Undo removes the last step."
        : "Select a reachable cell, then choose " + (session.current.redSmoke ? "Hold, Attack or Smoke." : "Hold or Attack.")];
      return ["Planning","Orders stay hidden until both seats lock."];
    }
    if (name === "Orders") {
      const summary = ["red","blue"].map(seat => {
        const order = record.orders[seat];
        const route = order.path.length ? "to " + cell(order.path.at(-1)) : "at " + cell(record.start[seat]);
        return title(seat) + " " + route + " · " + actionLabel(order.action);
      });
      return [name,summary.join("  /  ")];
    }
    if (name === "Movement") {
      const interrupted = record.events.find(event => /^(swap blocked between|both claim|(?:red|blue) stops before the occupied cell) /i.test(event));
      return [name,interrupted ? notation(interrupted) : "Both routes resolve together, one step at a time."];
    }
    if (name === "Fire" && (session.board.weapons || session.board.cards === "smoke")) {
      const deployments = record.events.filter(event => /deploys smoke/i.test(event)).map(notation);
      const shots = session.board.weapons || record.smokeStops ? profileShots(record)
        : record.events.filter(event => /shot|hit|hold fire|wall|misses|distance/i.test(event)).map(notation);
      return [name,[...deployments,...shots].join(" ") || "Both tanks held fire."];
    }
    if (name === "Fire") return [name,notation(record.events.find(e => /shot|hit|hold fire|line of fire|distance/i.test(e)) || "Actions resolve from the final positions.")];
    return [name,notation(record.result || record.events.at(-1))];
  }
  function sync() {
    if (!session) return;
    if (planning()) newDraft();
    const view = head();
    const {record,state,number} = view;
    const mode = session.mode === "luna" ? "Luna vs Luna" : "You vs local pilot";
    el("match").dataset.id = session.id; el("match").dataset.status = session.status;
    setText("match-title",session.board.name || "Relay arena");
    setText("round-limit","/ " + session.board.roundLimit); setText("score-target",String(session.board.scoreTarget));
    const loadouts = Object.entries(session.board.weapons || {}).map(([seat,gun]) => seat + " " + gun.name + " (" + gun.damage + " hull at " + gun.minimum + "–" + gun.maximum + ")");
    setText("mode-label",[mode,...loadouts,firstRelay(session.board.opening),...(session.board.cards === "smoke" ? ["Smoke cards"] : [])].join(" · ") + (playback.kind === "replay" ? " · Replay" : ""));
    setText("round-no",String(number).padStart(2,"0"));
    const relay=relayWindow(view);
    const rounds="R"+relay.first+(relay.first===relay.end?"":"–"+relay.end);
    const handoff=number===relay.first && number>1;
    setText("relay-active",relay.zone+(handoff?" now scores · ":" scores · ")+rounds);
    setText("relay-next",relay.terminal?"Closed R"+number:relay.nextZone?relay.nextZone+" opens R"+relay.shift:"Final window");
    setText("relay-cells","Scoring cells "+relay.goals.map(cell).join(", ")+".");
    visible("next-relay-key",Boolean(relay.nextZone));
    renderStats(state);
    visible("jump-order",planning());
    visible("order-panel",planning());
    visible("spectator",!planning() && (!record || session.mode === "luna" || session.status !== "playing"));
    visible("sight-key",planning());
    if (planning()) renderPlanner();
    const isFinal = session.status !== "playing" && (!record || playback.index === session.rounds.length - 1 && stage() === "Outcome");
    if (!planning()) {
      const aborted = session.status === "aborted";
      const terminalTitle = aborted ? "Aborted during round " + session.round + " planning" : "Match complete";
      const finalText = aborted ? (session.rounds.length ? "Round " + session.rounds.at(-1).number + " was the last resolved round." : "No rounds resolved.")
        : session.result || "Match closed.";
      setText("spectator-title",isFinal ? terminalTitle : record ? (playback.kind === "replay" ? "Replay" : "Round resolution") : session.mode === "luna" ? "Luna pilots" : "Order locked");
      visible("spectator-text",isFinal || !record);
      setText("spectator-text",isFinal ? finalText : record ? ""
        : session.pilotError ? "The match will resume when the pilot returns." : session.mode === "luna" ? "Two independent Luna pilots are choosing orders from this round’s board." : "Waiting for Blue. Your order is sealed.");
      setText("ready-list",!record && session.status === "playing" ? ["red","blue"].map(s => title(s) + (session.ready[s] ? " locked" : " planning")).join("   ·   ") : "");
      visible("ready-list",!record && session.status === "playing");
      visible("end-live",session.mode === "luna" && session.status === "playing" && !session.pilotError);
      visible("result-actions",session.status !== "playing"); el("replay").disabled = !session.rounds.length;
    }
    visible("pilot-error",Boolean(session.pilotError) && session.status === "playing");
    if (session.pilotError) setText("pilot-message",session.pilotError);
    const [phase,caption] = phaseCaption(record);
    setText("phase-label",phase); setText("map-caption",playback.highlight || caption);
    const showDecisions = Boolean(record) || (session.status !== "playing" && session.rounds.length > 0);
    el("match").dataset.revealed = String(showDecisions);
    visible("jump-report",showDecisions);
    renderReport(record || session.rounds.at(-1),record ? stage() : "Outcome");
    visible("highlights",isFinal || playback.kind === "replay");
    renderHighlights(); updateTransport(); renderBoard(); lastScreen = stage();
  }
  async function pilotControl(action) {
    if (!session) return;
    const nav = epoch, id = session.id;
    el("retry").disabled = true; el("abort").disabled = true;
    try {
      const updated = await api(viewPath(id) + "/" + action, {});
      if (epoch === nav) { ++requestSerial; applyUpdate(updated); }
    } catch (error) { if (nav === epoch) notify(error.message); }
    finally { el("retry").disabled = false; el("abort").disabled = false; }
  }
  async function showArchive() {
    const serial = ++archiveSerial;
    el("history-dialog").showModal(); setText("match-list","Loading matches…");
    try {
      const listing = await api("/api/matches");
      if (serial !== archiveSerial) return;
      const buttons = listing.matches.map(match => {
        const button = make("button",undefined,"match-line"), stack = make("span");
        button.dataset.id = match.id;
        const pilots = match.mode === "luna" ? "Luna vs Luna" : "You vs local pilot";
        stack.append(make("strong",match.arena || pilots));
        if (match.loadouts) {
          stack.append(make("small",pilots + " · Red " + match.loadouts.red + " / Blue " + match.loadouts.blue));
        }
        stack.append(make("small",firstRelay(match.opening) + (match.cards === "smoke" ? " · Smoke cards" : "")));
        stack.append(make("small","Round " + match.round + " · " + (match.result || "Active") + " · " + match.id.slice(-6)));
        button.append(stack,make("span",match.status === "playing" ? "Resume →" : "Replay ↺"));
        button.onclick = () => { el("history-dialog").close(); setLocation(match.id); openMatch(match.id); };
        return button;
      });
      el("match-list").replaceChildren(...(buttons.length ? buttons : [make("p","No matches yet.")]));
    } catch (error) { if (serial === archiveSerial) setText("match-list",error.message); }
  }
  el("round-detail").ontoggle = () => { if(el("round-detail").open && session) sync(); };
  el("jump-order").onclick = () => el("destination").focus();
  el("jump-report").onclick = () => el("report-title").focus();
  el("jump-map").onclick = () => el("board").focus();
  el("skip").onclick = () => {
    delete playback.highlight;
    cancelAnimationFrame(frame);
    if (playback.kind === "live" && playback.index + 1 === session.rounds.length) returnLive();
    else if (playback.kind === "live") { startPlayback(playback.index + 1, "live", true); sync(); }
    else { playback.progress = 1; playback.playing = false; sync(); }
  };
  el("home").onclick = () => { setLocation(null); lobby(); };
  el("play-human").onclick = () => createMatch("human");
  el("watch-luna").onclick = () => createMatch("luna");
  const preset = new URLSearchParams(location.search);
  for (const name of ["arena", "matchup", "opening", "cards"]) {
    const field = el(name), value = preset.get(name);
    if ([...field.options].some(option => option.value === value)) field.value = value;
  }
  el("archive").onclick = showArchive;
  el("rules").onclick = () => el("rules-dialog").showModal();
  document.querySelectorAll(".close-dialog").forEach(button => button.onclick = () => button.closest("dialog").close());
  el("history-dialog").addEventListener("close", () => { ++archiveSerial; });
  el("destination").onchange = event => {
    const option = session.options.find(entry => String(entry.end) === event.target.value);
    if (option) edit(option.path);
  };
  el("draw").onclick = () => { draft.draw = !draft.draw; saveDraft(); sync(); if (draft.draw) el("board").focus({preventScroll:true}); };
  el("undo").onclick = () => edit(draft.path.slice(0,-1));
  document.querySelectorAll("[name=action]").forEach(radio => radio.onchange = () => edit(draft.path,radio.value));
  el("sight-toggle").onchange = renderBoard;
  el("lock").onclick = lock;
  el("end-live").onclick = () => el("end-dialog").showModal();
  el("keep-live").onclick = () => el("end-dialog").close();
  el("confirm-end").onclick = () => { el("end-dialog").close(); pilotControl("abort"); };
  el("retry").onclick = () => pilotControl("retry");
  el("abort").onclick = () => pilotControl("abort");
  el("replay").onclick = () => playRound(0,true);
  el("rematch").onclick = () => createMatch(session.mode, session.board);
  el("pause").onclick = () => {
    if (playback.singleRound && playback.progress >= 1) {
      startPlayback(playback.index, "replay", true, true); sync(); return;
    }
    if (!playingRecord() || playback.progress >= 1) { playRound(playingRecord() ? playback.index : session.rounds.length-1,true); return; }
    delete playback.highlight;
    playback.playing = !playback.playing; lastTime = null;
    cancelAnimationFrame(frame);
    if (playback.playing) frame = requestAnimationFrame(tick);
    sync();
  };
  el("prev").onclick = () => playRound(playingRecord() ? playback.index - 1 : session.rounds.length - 1);
  el("next").onclick = () => playRound(playback.index + 1);
  el("timeline").oninput = event => playRound(Number(event.target.value) - 1);
  el("live").onclick = returnLive;
  window.addEventListener("popstate", () => { const id = locationId(); if (id) openMatch(id); else lobby(); });
  document.addEventListener("visibilitychange", () => { if (!document.hidden && session?.status === "playing") refresh(); });
  async function boot() {
    lobby();
    try {
      const config = await api("/api/bootstrap");
      token = config.token; lunaAvailable = config.lunaAvailable; updateLaunch();
      const id = locationId(); if (id) await openMatch(id);
    } catch (error) { notify(error.message); setTimeout(boot,2500); }
  }
  boot();
})();
