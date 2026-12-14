// Each cover tile is a stack of filled paths in the same 24-unit space on SVG and Canvas.
const SteelMaterials=(()=>{
 const plates={
  brass:[
   ['cover-edge','M4 0H20L24 4V20L20 24H4L0 20V4Z'],
   ['cover','M4 1H20L24 5V17L20 21H4L0 17V5Z'],
   ['cover-top','M5 1H19L23 5V7H1V5Z'],
   ['base','M6 5a1.5 1.5 0 1 0-3 0a1.5 1.5 0 1 0 3 0M21 5a1.5 1.5 0 1 0-3 0a1.5 1.5 0 1 0 3 0']
  ],
  slate:[
   ['cover','M0 0H24V24H0Z'],
   ['cover-edge','M0 21L21 0H24L0 24ZM0 6L6 0H9L0 9ZM15 24L24 15V18L18 24Z'],
   ['cover-top','M0 0H24V2H2V24H0Z']
  ],
  ceramic:[
   ['cover','M6 0H18Q24 0 24 6V18Q24 24 18 24H6Q0 24 0 18V6Q0 0 6 0Z'],
   ['cover-top','M7 3H17Q21 3 21 7V17Q21 21 17 21H7Q3 21 3 17V7Q3 3 7 3Z'],
   ['cover','M8 5H16Q19 5 19 8V16Q19 19 16 19H8Q5 19 5 16V8Q5 5 8 5Z']
  ]
 };
 function svg(parts,id){
  const layers=plates[SteelTheme.design()?.material];
  if(!layers)return null;
  const shape=layers.map(([token,d])=>'<path fill="var(--'+token+')" d="'+d+'"/>').join('');
  parts.push('<defs><g id="'+id+'">'+shape+'</g></defs>');
  return (x,y,size)=>parts.push('<use href="#'+id+'" transform="translate('+x+' '+y+') scale('+size/24+')"/>');
 }
 function canvas(ctx,colors){
  const layers=plates[SteelTheme.design()?.material];
  if(!layers)return null;
  const paths=layers.map(([token,d])=>[colors[token],new Path2D(d)]);
  return (x,y,size)=>{
   ctx.save();ctx.translate(x,y);ctx.scale(size/24,size/24);
   for(const [ink,path] of paths){ctx.fillStyle=ink;ctx.fill(path)}
   ctx.restore();
  };
 }
 return {svg,canvas};
})();
