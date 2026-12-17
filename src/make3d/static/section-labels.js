// Find a point in the visible material, not the centre of its bounding box.
// Intersect all loops together: the even/odd rule also excludes bores.
export function faceAnchor(face,side,bounds,preferLeft=false) {
  const {min,max}=face.box;
  const lo=Math.max(bounds.bottom,min.y,side===1?0:-Infinity);
  const hi=Math.min(bounds.top,max.y,side===-1?0:Infinity);
  if(lo>=hi || max.x<=bounds.left || min.x>=bounds.right)return;
  let best;
  // Axially symmetric parts can have disconnected radial intervals.
  for(const [a,b] of face.ranges) {
    const low=Math.max(lo,a), high=Math.min(hi,b);
    if(high<=low)continue;
    for(const f of [.5,.25,.75]) {
      const y=low+(high-low)*f, xs=[];
      for(const loop of face.loops) {
        let [x0,y0]=loop.at(-1);
        for(const [x1,y1] of loop) {
          if((y0>y)!==(y1>y))xs.push(x0+(x1-x0)*(y-y0)/(y1-y0));
          x0=x1;y0=y1;
        }
      }
      xs.sort((x,y)=>x-y);
      for(let j=1;j<xs.length;j+=2) {
        const left=Math.max(xs[j-1],bounds.left), right=Math.min(xs[j],bounds.right);
        if(left>=right)continue;
        const width=right-left, height=high-low;
        const score=Math.sqrt(width*height)*(f===.5?1:.8);
        if(!best || score>best.score)best={x:left+width*(preferLeft ? .13 : .5),y,score};
      }
    }
  }
  return best;
}
const font='600 12px "Segoe UI","Microsoft YaHei",sans-serif';
function badge(ctx,t,x,y,width) {
  const {ink,fill,code,name}=t.tag;
  ctx.save();
  ctx.font=font;ctx.textBaseline='middle';ctx.textAlign='center';
  const idWidth=Math.ceil(ctx.measureText(code).width)+13;
  ctx.beginPath();ctx.roundRect(x,y-12,width,24,4);
  ctx.fillStyle='#fffffffa';ctx.fill();ctx.strokeStyle=ink;ctx.lineWidth=1;ctx.stroke();
  ctx.clip();ctx.fillStyle=fill+'b0';ctx.fillRect(x,y-12,idWidth,24);
  ctx.fillStyle=ink;ctx.fillText(code,x+idWidth/2,y+.5);
  const room=width-idWidth-11;
  let s=name;
  if(ctx.measureText(s).width>room+15){
    while(s && ctx.measureText(s+'…').width>room)s=s.slice(0,-1);
    s+='…';
  }
  ctx.fillText(s,x+idWidth+(width-idWidth)*.5,y+.5,room);
  ctx.restore();
}
function leader(ctx,t,points) {
  ctx.save();ctx.lineJoin='round';ctx.lineCap='round';
  ctx.beginPath();ctx.moveTo(...points[0]);
  for(const p of points.slice(1))ctx.lineTo(...p);
  ctx.lineTo(t.x,t.y);
  ctx.lineWidth=3;ctx.strokeStyle='#ffffffdf';ctx.stroke();
  ctx.lineWidth=1.25;ctx.strokeStyle=t.tag.ink;ctx.stroke();
  ctx.beginPath();ctx.arc(t.x,t.y,2.65,0,2*Math.PI);
  ctx.fillStyle=t.tag.ink;ctx.fill();ctx.lineWidth=1;ctx.strokeStyle='#fff';ctx.stroke();
  ctx.restore();
}
export function legend(ctx,families,w) {
  ctx.save(); ctx.font=font;ctx.textAlign='left';ctx.textBaseline='middle';
  const width=families.reduce((a,f)=>a+ctx.measureText(f.title).width+36,0);
  const y=w<645?58:26;
  let x=Math.max(5,w-width-(w<645?9:78));
  ctx.beginPath();ctx.roundRect(x,y-13,width,26,4);ctx.fillStyle='#fffffff2';ctx.fill();
  for(const f of families) {
    x+=8;ctx.strokeStyle=f.ink;ctx.lineWidth=1.1;ctx.fillStyle=f.fill;
    ctx.fillRect(x,y-6,15,12);ctx.strokeRect(x,y-6,15,12);
    ctx.beginPath();
    if(f.slope) {
      for(const offset of [0,5]) {
        ctx.moveTo(x+offset,y-6*f.slope);ctx.lineTo(x+offset+10,y+6*f.slope);
      }
    } else { ctx.moveTo(x,y);ctx.lineTo(x+15,y); }
    ctx.stroke();ctx.fillStyle=f.ink;ctx.fillText(f.title,x+21,y+.5);
    x+=ctx.measureText(f.title).width+28;
  }
  ctx.restore();
}
// Place path callouts in radial order. Keep the other rows in axial order,
// reserving a column per label and preferring the currently selected part.
export function drawLabels(ctx,faces,{w,h,left,datum,scale,half,chain,zoom,focus}) {
  if(w<280 || h<250)return [];
  const pad=w<645?113:82;
  const closeup=zoom>2 && datum<pad && w>=720;
  const column=w>=510 && (chain || closeup);
  const edge=column?53:pad;
  const bounds={left:(9-left)/scale,right:(w-9-left)/scale,
    top:(datum-edge)/scale,bottom:(datum-h+edge)/scale};
  const used=new Set(), placed=[];
  const tagsFor=side=>{
    const tags=new Map();
    for(const {entry,face} of faces) {
      const tag=entry.section;
      if(used.has(tag.key))continue;
      // Use the visible portion of a long through-shaft to the right of
      // the callout gutter, even when its left end is outside the viewport.
      const gutter=column && !closeup && face.box.max.x*scale+left>w*.42?
        {...bounds,left:(Math.max(w*.32,210)-left)/scale}:bounds;
      const a=faceAnchor(face,side,gutter,column && !closeup);
      if(!a)continue;
      const x=left+a.x*scale, y=datum-a.y*scale;
      const size=a.score*scale;
      const selected=entry===focus||entry.marked;
      if(!selected && !chain && size<3)continue;
      const boost=/^(main_shaft|high_pressure_shaft|fan_rotor)$/.test(tag.key)?36:
        /fan_rear_case|outer_casing_bypass/.test(tag.key)?30:
        /disk|rotor|stator|guide|strut/.test(tag.key)?14:0;
      const rank=(selected?10000:0)+Math.min(60,size)+boost;
      if(!tags.has(tag.key) || tags.get(tag.key).rank<rank)tags.set(tag.key,{tag,x,y,rank});
    }
    return [...tags.values()];
  };
  if(column) {
    const tags=tagsFor(-1);
    // Spread opposing seals and cage rings onto opposite sides of a close-up.
    // When two tips share a radial station, route the farther tip first.
    const columns=closeup?[tags.filter(t=>t.x<w/2-1),tags.filter(t=>t.x>=w/2-1)]:[tags];
    const fits=columns.every((list,i)=>list.length*27<h-124 &&
      list.every(t=>(i?w-t.x:t.x)>185));
    if(tags.length && fits){
      for(const [side,list] of columns.entries()) {
        if(!list.length)continue;
        const sign=side?-1:1;
        list.sort((a,b)=>Math.round(a.y)-Math.round(b.y) || (b.x-a.x)*sign);
        const space=Math.min(...list.map(t=>side?w-t.x:t.x));
        const width=Math.min(185,space-37);
        const edge=Math.max(width+12,space-Math.min(w*.17,206));
        const x0=side?w-edge:edge;
        const gap=Math.min(33,(h-126)/list.length);
        const ys=list.map((t,i)=>Math.min(t.y,h-69-gap*(list.length-i-1)));
        if(closeup) for(let i=ys.length-2;i>=0;i--)ys[i]=Math.min(ys[i],ys[i+1]-gap);
        let prev=54-gap;
        for(const [i,t] of list.entries()){
          const y=Math.max(prev+gap,ys[i]);
          prev=y;
          leader(ctx,t,[[x0,y],[x0+16*sign,y],[t.x-12*sign,t.y]]);
          badge(ctx,t,side?x0:x0-width,y,width);
        }
      }
      return tags;
    }
  }
  const count=Math.max(1,Math.min(7,Math.floor((w-12)/166)));
  const slot=(w-12)/count;
  const rows=half?[-1]:[1,-1];
  for(const side of rows) {
    const tags=tagsFor(side), chosen=[];
    const y=side===1?pad-20:h-pad+17;
    for(let i=0;i<count;i++) {
      const mid=6+slot*(i+.5);
      const list=tags.filter(t=>t.x>=mid-slot/2 && t.x<mid+slot/2 && !used.has(t.tag.key));
      // Alternate emphasis so that large rotating disks do not crowd
      // their stationary neighbours out of every label slot.
      const prefer=(i+(side===1?0:1))%2===0?'rotating':'stationary';
      const weight=t=>t.rank-Math.abs(t.x-mid)/slot*15+(t.tag.role===prefer?34:0);
      list.sort((a,b)=>weight(b)-weight(a));
      const t=list[0];
      if(!t)continue;
      used.add(t.tag.key);
      const width=Math.min(178,slot-10);
      const x=Math.max(width/2+8,Math.min(w-width/2-8,mid));
      chosen.push({t,x,width});
    }
    for(const {t,x} of chosen)leader(ctx,t,[[x,y+12*side],[x,y+21*side]]);
    for(const {t,x,width} of chosen){badge(ctx,t,x-width/2,y,width);placed.push(t);}
  }
  return placed;
}
