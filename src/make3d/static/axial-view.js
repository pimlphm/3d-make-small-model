// Coordinates in this module are metres. The viewing ray is normal to the
// longitudinal cut. A pan changes the camera target, never the cutting datum.
import * as T from './vendor/three.module.js';

const clamp = T.MathUtils.clamp;
const vector = () => new T.Vector3();
const deg = Math.PI / 180;

// A mesh may be indexed, triangle soup, or split at a normal/UV seam. Weld
// the plane crossings, not the original mesh. Never fill an open contour.
export function sectionLoops(geometry, matrix, extent) {
  const pos = geometry.getAttribute('position'), index = geometry.index?.array;
  const n = pos.count, x = new Float64Array(n), y = new Float64Array(n), d = new Float64Array(n);
  // Classify coincident vertices consistently, including an axial seam.
  const eps = Math.max(extent * 1e-8, 1e-11), m = matrix.elements;
  for (let i=0;i<n;i++) {
    const a = pos.getX(i), b = pos.getY(i), c = pos.getZ(i);
    x[i] = a*m[0]+b*m[4]+c*m[8]+m[12];
    y[i] = a*m[1]+b*m[5]+c*m[9]+m[13];
    const z = a*m[2]+b*m[6]+c*m[10]+m[14];
    d[i] = Math.abs(z) < eps ? 0 : z;
  }
  const vertices = new Map(), edges = [];
  function hit(i,j) {
    const f = d[i]/(d[i]-d[j]);
    const a = x[i]+(x[j]-x[i])*f, b = y[i]+(y[j]-y[i])*f;
    const k = Math.round(a/eps)+','+Math.round(b/eps);
    let v = vertices.get(k);
    if (!v) vertices.set(k, v = {x:a, y:b, edges:[]});
    return v;
  }
  function segment(i,j,k) {
    const a = hit(i,j), b = hit(i,k);
    if (a === b || a.edges.some(e=>e.a===b || e.b===b)) return;
    const e = {a,b};
    edges.push(e); a.edges.push(e); b.edges.push(e);
  }
  for (let i=0;i<(index?.length ?? n);i+=3) {
    const a = index ? index[i] : i, b = index ? index[i+1] : i+1, c = index ? index[i+2] : i+2;
    const u = d[a]>0, v = d[b]>0, w = d[c]>0;
    if (u===v) { if (u!==w) segment(c,a,b); }
    else if (u===w) segment(b,c,a);
    else segment(a,b,c);
  }
  const loops = [];
  for (const start of edges) {
    if (start.used) continue;
    let v = start.a, e = start;
    const points = [];
    while (e) {
      e.used = true;
      points.push([v.x,v.y]);
      v = e.a===v ? e.b : e.a;
      if (v===start.a) {
        if (points.length>2) loops.push(points);
        break;
      }
      e = v.edges.find(edge=>!edge.used);
    }
  }
  return loops;
}

function sectionFace(entry, matrix, bounds) {
  const extent = bounds.getSize(vector()).length();
  const loops = sectionLoops(entry.mesh.geometry, matrix, extent);
  if (!loops.length) return;
  const path = new Path2D(), box = new T.Box2();
  for (const points of loops) {
    path.moveTo(...points[0]);
    for (const [x,y] of points) {
      path.lineTo(x,y);
      box.expandByPoint({x,y});
    }
    path.closePath();
  }
  const name = entry.fullName;
  const hot = /hpt_|lpt_|turbine|combust|injector|exhaust/.test(name);
  const shaft = /shaft|spindle/.test(name);
  const hardware = /bolt|stud|roller|_pin|_key|screw|ball_|_nut/.test(name);
  const shade = shaft ? '#a3c4d2' : hardware ? '#f3d2a0' : hot ? '#f2dfc7' :
    /disk|disc|_hub|_rotor|_inner_race/.test(name) ? '#bed3e0' : '#ebf1f5';
  return {path,box,shade,hardware,loops};
}

export function longitudinalAxes(spec) {
  const parts = (spec?.parts || []).filter(p => p.position &&
    !(p.rotation || []).slice(0,2).some(a=>Math.abs(a%180)>1e-6));
  const shafts = parts.filter(p => /(^|_)(shaft|spindle)(_|$)/i.test(p.name) &&
    ['cylinder','tube','revolve','shaft'].includes(p.operation));
  if (!shafts.length) {
    const hub = parts.find(p=>/^(hub|disk|flange|wheel|gear|rotor)(_|$)/.test(p.name))
      || parts.find(p=>['revolve','tube','cylinder','spur_gear'].includes(p.operation));
    if (hub) shafts.push(hub);
  }
  const axes = [];
  for (const {position:[x,y],name} of shafts) {
    if (!axes.some(p=>p.x===x && p.y===y)) axes.push({x,y,name});
  }
  return axes.length ? axes : [{x:0,y:0,name:'Z'}];
}

// Use only features actually present in the loaded assembly.
const landmarks = [
  ['风扇根部', /fan_(?:blade|rotor).*_00[01]$/],
  ['前轴承', /fan_front_rollers|^front_(?:bearing|roller)|^bearing_1/],
  ['机匣螺栓', /fan_case_joint_bolts|casing.*bolt/],
  ['高压支承', /hp_front_rollers/],
  ['级间封严', /hpc_0[34]_seal/],
  ['燃油喷嘴', /injector_lip|fuel_nozzle/],
  ['后轴承', /lp_rear_rollers|^rear_(?:bearing|roller)|^bearing_2/],
  ['连接螺栓', /joint_bolts|bolt|stud/],
  ['滚动体', /rollers|bearing_ball/],
  ['联轴器', /coupling_(?:pin|bolt)|coupling/],
  ['轴套', /sleeve|bushing/],
  ['叶根', /blade|impeller_vane/],
  ['齿轮', /gear/]
];

export function axialViewer(host, invalidate) {
  const get = id => document.getElementById(id);
  const ink = get('axial-ink'), ctx = ink.getContext('2d'), camera = new T.OrthographicCamera();
  const angleControl = get('section-angle'), axisControl = get('section-axis');
  const detail = get('section-detail'), boxButton = get('section-box'), nameTag = get('section-part');
  const origin = vector(), up = vector(), normal = vector(), span = new T.Box3();
  let items = [], faces = [], axes = [], mode, size, root;
  let cx, cy, scale, baseScale, w, h, ratio, zoom, angle, drag, boxMode = false;
  const pointers = new Map();
  const at = (x,y) => [cx+(x-w/2)/scale, cy-(y-h/2)/scale];
  const drawLine = (a,b,c,d) => { ctx.moveTo(a,b); ctx.lineTo(c,d); };
  const inView = b => b.max.x>cx-w/2/scale && b.min.x<cx+w/2/scale &&
    b.max.y>cy-h/2/scale && b.min.y<cy+h/2/scale;

  // Pick on the section curves in model space. A magnified image would
  // introduce pixel-size errors, especially for thin walls.
  const measure = get('section-measure');
  let measuring=false, points=[], snap;
  function clearMeasure(active=false) {
    points=[]; snap=null; measuring=active;
    measure.setAttribute('aria-pressed',String(active));
    ink.classList.toggle('measuring',active);
  }
  function nearest(x,y) {
    const [a,b]=at(x,y), tol=11/scale;
    let best, distance=tol;
    for (const {face} of faces) {
      const {min,max}=face.box;
      if (a<min.x-tol || a>max.x+tol || b<min.y-tol || b>max.y+tol) continue;
      for (const loop of face.loops) {
        let [u,v]=loop.at(-1);
        for (const [s,t] of loop) {
          const dx=s-u, dy=t-v;
          const f=clamp(((a-u)*dx+(b-v)*dy)/(dx*dx+dy*dy||1),0,1);
          const px=u+dx*f, py=v+dy*f, d=Math.hypot(a-px,b-py);
          if (d<distance && (mode!=='half' || py<=0)) { distance=d; best=[px,py]; }
          u=s; v=t;
        }
      }
    }
    return best;
  }
  function measureInk(left,datum) {
    const line=[...points];
    if (snap && points.length<2) line.push(snap);
    const coords=line.map(([x,y])=>[left+x*scale,datum-y*scale]);
    ctx.save();
    ctx.lineWidth=2; ctx.strokeStyle='#be420f'; ctx.fillStyle='#fff';
    if (coords.length===2) {
      ctx.beginPath(); drawLine(...coords[0],...coords[1]); ctx.stroke();
    }
    for (const p of coords) {
      ctx.beginPath(); ctx.arc(...p,4,0,Math.PI*2); ctx.fill(); ctx.stroke();
    }
    let text='在剖面轮廓上选取两点';
    if (line.length===2) {
      const dx=Math.abs(line[0][0]-line[1][0])*1000, dy=Math.abs(line[0][1]-line[1][1])*1000;
      text='≈ '+Math.hypot(dx,dy).toFixed(2)+' mm    轴向 '+dx.toFixed(2)+'    径向 '+dy.toFixed(2);
    }
    ctx.font='bold 12px Segoe UI, Microsoft YaHei, sans-serif'; ctx.textAlign='center';
    const width=ctx.measureText(text).width+22;
    ctx.fillStyle='#fffdf7'; ctx.fillRect((w-width)/2,46,width,26);
    ctx.fillStyle='#a1390e'; ctx.fillText(text,w/2,64);
    ctx.restore();
  }
  measure.onclick=()=>{ toggleBox(false); clearMeasure(!measuring); nameTag.hidden=true; draw(); };

  // Frame the stationary chain at its journal instead of fitting the whole
  // through shaft. The arrow is the solved reaction on the rotor at Z.
  let reaction;
  function focusPath(route){
    if(!mode)return;
    const members=items.filter(i=>!i.entry.names.includes(route.groups[0]));
    if(!members.length)return;
    // Pass the cutting plane through a physical strut rather than a gap
    // between two vanes. Use the closest strut to the gravity plane.
    const webs=members.filter(i=>/strut/.test(i.entry.fullName))
      .map(i=>i.world.getCenter(vector()).sub(origin)).sort((a,b)=>a.y-b.y);
    if(webs.length && webs[0].y<0){
      cut(Math.atan2(webs[0].z,-webs[0].y)/deg,false);
      clip();
    }
    const region=new T.Box3();
    members.forEach(i=>region.union(i.bounds));
    const station=vector().set(0,0,route.station_mm/1000).applyMatrix4(root.matrixWorld).sub(origin);
    const mid=region.getCenter(vector()), dims=region.getSize(vector());
    const half=Math.max(Math.abs(region.min.y),Math.abs(region.max.y));
    cx=mid.x;cy=-half*.37;
    zoom=clamp(Math.min((w-160)/Math.max(dims.x,half*.6),(h-134)/(half*1.30))/baseScale,1,256);
    reaction={z:station.x,force:route.reaction_y_n,angle,zoom};
    project();
  }
  function labelSeats(left,datum) {
    if(w<650 || measuring || mode!=='full' || !reaction || reaction.angle!==angle ||
       Math.abs(reaction.zoom-zoom)>.01 || boxMode)return;
    const anchors=new Map();
    for(const {face,entry} of faces) {
      if(!entry.pathLabel)continue;
      for(const loop of face.loops) {
        let bottom=Infinity,top=-Infinity;
        for(const [,y] of loop){bottom=Math.min(bottom,y);top=Math.max(top,y);}
        if(bottom>=0)continue;
        const mid=(bottom+Math.min(0,top))/2;
        let x=Infinity;
        for(let i=0;i<loop.length;i++){
          const [x0,y0]=loop[i],[x1,y1]=loop[(i+1)%loop.length];
          if((y0>mid)!==(y1>mid))x=Math.min(x,x0+(x1-x0)*(mid-y0)/(y1-y0));
        }
        x=left+x*scale;
        const y=datum-mid*scale;
        if(!(x>193 && x<w && y>47 && y<h-48))continue;
        if(!anchors.has(entry.pathLabel) || anchors.get(entry.pathLabel).y<y)
          anchors.set(entry.pathLabel,{x,y,label:entry.pathLabel});
      }
    }
    const tags=[...anchors.values()].sort((a,b)=>a.y-b.y);
    if(!tags.length)return;
    const x0=Math.max(146,Math.min(...tags.map(t=>t.x))-Math.min(w*.18,208));
    const gap=Math.min(32,(h-150)/tags.length);
    let prev=48;
    ctx.save();ctx.font='500 13px "Microsoft YaHei", sans-serif';ctx.textAlign='right';
    for(const [i,t] of tags.entries()){
      const y=Math.max(prev+gap,Math.min(t.y,h-64-gap*(tags.length-i-1)));
      prev=y;
      ctx.beginPath();ctx.moveTo(x0,y);ctx.lineTo(x0+21,y);
      ctx.lineTo(t.x-15,t.y);ctx.lineTo(t.x,t.y);ctx.lineWidth=1;ctx.strokeStyle='#347264';ctx.stroke();
      ctx.beginPath();ctx.arc(t.x,t.y,2.65,0,Math.PI*2);ctx.fillStyle='#086454';ctx.fill();
      ctx.fillStyle='#f8fbfcee';ctx.fillRect(x0-137,y-11,132,23);
      ctx.fillStyle='#173e48';ctx.fillText(t.label,x0-13,y+5,116);
    }
    ctx.restore();
  }
  function draw() {
    ctx.setTransform(ratio,0,0,ratio,0,0);
    ctx.clearRect(0,0,w,h);
    const left = w/2-cx*scale, datum = h/2+cy*scale;
    ctx.save();
    if (mode==='half') {
      ctx.beginPath(); ctx.rect(0,datum,w,Math.max(0,h-datum)); ctx.clip();
    }
    for (const {face,entry,odd} of faces) {
      const {box,path,hardware,shade} = face;
      if (!inView(box)) continue;
      const x0 = Math.max(0,left+box.min.x*scale), x1 = Math.min(w,left+box.max.x*scale);
      const y0 = Math.max(0,datum-box.max.y*scale), y1 = Math.min(h,datum-box.min.y*scale);
      ctx.save(); ctx.translate(left,datum); ctx.scale(scale,-scale);
      ctx.fillStyle = entry.marked ? '#7edacc' : shade;
      ctx.fill(path,'evenodd');
      if (!hardware && Math.min(x1-x0,y1-y0)>3.2) {
        ctx.save(); ctx.clip(path,'evenodd'); ctx.setTransform(ratio,0,0,ratio,0,0);
        ctx.beginPath();
        const height = y1-y0, step = 9;
        for (let x=x0-height;x<x1;x+=step) drawLine(x,odd?y0:y1,x+height,odd?y1:y0);
        ctx.strokeStyle = '#344e627e'; ctx.lineWidth = .85; ctx.stroke(); ctx.restore();
      }
      ctx.lineWidth = Math.min(1.45,.74+zoom*.08)/scale;
      ctx.lineJoin = 'round'; ctx.strokeStyle = entry.marked ? '#006b5c' : '#1c3448'; ctx.stroke(path);
      ctx.restore();
    }
    ctx.restore();
    // Dash-dot centreline. Scale follows the projection, including on HiDPI.
    ctx.beginPath(); ctx.setLineDash([19,5,3,5]); drawLine(0,datum,w,datum);
    ctx.strokeStyle = '#126779'; ctx.lineWidth = 1; ctx.stroke(); ctx.setLineDash([]);
    if(reaction && reaction.angle===angle && Number.isFinite(reaction.force) && mode==='full'){
      const sx=left+reaction.z*scale, sy=datum, sign=Math.sign(reaction.force);
      const tx=sx+14, ty=sy-49*sign;
      if(sx>0 && sx<w && ty>38 && ty<h-42) {
        const text='Ry  '+reaction.force.toLocaleString('zh-CN',{maximumFractionDigits:1})+' N';
        ctx.save();ctx.lineWidth=2.2;ctx.strokeStyle='#b74a0d';ctx.fillStyle='#b74a0d';
        ctx.beginPath();drawLine(sx,sy,sx,ty);ctx.stroke();
        ctx.beginPath();ctx.moveTo(sx,ty-2*sign);ctx.lineTo(sx-5,ty+9*sign);ctx.lineTo(sx+5,ty+9*sign);ctx.fill();
        ctx.beginPath();ctx.arc(sx,sy,3.5,0,Math.PI*2);ctx.fill();
        ctx.font='600 13px Segoe UI, sans-serif';ctx.textAlign='left';
        const tw=ctx.measureText(text).width, x=sx+tw+30>w?sx-14-tw:tx;
        ctx.fillStyle='#fff9eeef';ctx.fillRect(x-5,ty-13,tw+10,23);
        ctx.fillStyle='#93410f';ctx.fillText(text,x,ty+3);ctx.restore();
      }
    }
    labelSeats(left,datum);
    const mm = 83000/scale, p = 10**Math.floor(Math.log10(mm));
    const value = [5,2,1].find(n=>n*p<=mm)*p, pixels = value*scale/1000;
    const x = w-22-pixels, y = h-21;
    ctx.fillStyle = '#ffffffde'; ctx.fillRect(x-10,y-25,pixels+20,34);
    ctx.beginPath(); drawLine(x,y,x+pixels,y); drawLine(x,y,x,y-5); drawLine(x+pixels,y,x+pixels,y-5);
    ctx.strokeStyle = '#213e51'; ctx.lineWidth = 1.4; ctx.stroke();
    ctx.font = '11px Segoe UI, sans-serif'; ctx.fillStyle = '#213e51'; ctx.textAlign='center';
    ctx.fillText(+value.toPrecision(4)+' mm',x+pixels/2,y-8);
    if (boxMode && drag) {
      const {a,b,x,y} = drag;
      ctx.fillStyle='#15796b20'; ctx.fillRect(a,b,x-a,y-b);
      ctx.strokeStyle='#087366'; ctx.strokeRect(a,b,x-a,y-b);
    }
    if (measuring) measureInk(left,datum);
    get('section-zoom').textContent = zoom.toFixed(1)+'×';
  }

  function project() {
    if (!mode) return;
    scale = baseScale*zoom;
    const center = origin.clone().addScaledVector(up,cy);
    center.x += cx;
    camera.left = -w/2/scale; camera.right = -camera.left;
    camera.top = h/2/scale; camera.bottom = -camera.top;
    camera.position.copy(center).addScaledVector(normal, size*2+Math.abs(span.max.z));
    camera.up.copy(up); camera.lookAt(center);
    camera.near = size*1e-5; camera.far = size*4+Math.abs(span.max.z)+Math.abs(span.min.z);
    camera.updateProjectionMatrix(); camera.updateMatrixWorld(true);
    for (const {entry,bounds} of items) {
      entry.mesh.visible = inView(bounds) && (bounds.min.z<=0 || (mode==='half' && bounds.max.y>=0));
    }
    nameTag.hidden = true;
    draw(); invalidate();
  }

  function fit() {
    clearMeasure();
    zoom = 1; cx = (span.max.x+span.min.x)/2; cy = 0;
    detail.value = ''; project();
  }
  function resize(reset = false) {
    w = Math.max(host.clientWidth,1); h = Math.max(host.clientHeight,1);
    ratio = Math.min(window.devicePixelRatio||1,2.5);
    ink.width = Math.round(w*ratio); ink.height = Math.round(h*ratio);
    baseScale = Math.min((w-30)/(span.max.x-span.min.x||size),
      (h-106)/(2*Math.max(Math.abs(span.min.y),Math.abs(span.max.y))||size));
    if (!(baseScale>0)) baseScale = 1;
    if (reset) fit(); else project();
  }
  function cut(degrees, reset=true) {
    clearMeasure();
    angle = +( (degrees%360+360)%360 ).toFixed(3)%360;
    angleControl.value = angle;
    angleControl.dispatchEvent(new Event('input',{bubbles:true}));
    const {x,y} = axes[+axisControl.value];
    origin.set(x/1000,y/1000,0).applyMatrix4(root.matrixWorld);
    normal.set(0,Math.sin(angle*deg),Math.cos(angle*deg));
    up.set(0,normal.z,-normal.y);
    const matrix = new T.Matrix4().set(1,0,0,-origin.x, 0,up.y,up.z,-origin.dot(up),
      0,normal.y,normal.z,-origin.dot(normal), 0,0,0,1);
    faces = []; span.makeEmpty();
    const local = new T.Matrix4();
    for (const item of items) {
      const {entry,bounds} = item, mesh = entry.mesh;
      local.multiplyMatrices(matrix,mesh.matrixWorld);
      bounds.copy(mesh.geometry.boundingBox).applyMatrix4(local);
      span.union(bounds);
      if (bounds.min.z>=0 || bounds.max.z<=0) continue;
      const face = sectionFace(entry,local,bounds);
      if (face) faces.push({entry,face,odd:faces.length%2});
    }
    ink.dataset.faces = faces.length;
    ink.dataset.angle = angle;
    resize(reset);
  }

  function clip() {
    const planes = [new T.Plane().setFromNormalAndCoplanarPoint(normal.clone().negate(),origin)];
    if (mode==='half') planes.push(new T.Plane().setFromNormalAndCoplanarPoint(up,origin));
    for (const {materials} of items) for (const {mat} of materials) {
      mat.clippingPlanes = planes; mat.clipIntersection = mode==='half';
      mat.opacity = 1; mat.transparent = false; mat.depthWrite = true; mat.needsUpdate = true;
    }
    get('section-angle').title = '绕选定轴线转动剖切面，单位为度';
    invalidate();
  }
  function enter(next,model,entries,spec,length) {
    if (mode) { if (mode!==next) clearMeasure(); mode = next; clip(); project(); return; }
    mode = next; size = length; root = model;
    root.updateMatrixWorld(true);
    items = entries.filter(e=>e.mesh.visible).map(entry=>{
      const mesh = entry.mesh;
      if (!mesh.geometry.boundingBox) mesh.geometry.computeBoundingBox();
      const world = mesh.geometry.boundingBox.clone().applyMatrix4(mesh.matrixWorld);
      const materials = [].concat(mesh.material).map(mat => ({mat,props:{
        clippingPlanes:mat.clippingPlanes, clipIntersection:mat.clipIntersection,
        opacity:mat.opacity, transparent:mat.transparent, depthWrite:mat.depthWrite
      }}));
      return {entry,world,materials,bounds:new T.Box3()};
    });
    axes = longitudinalAxes(spec);
    if (entries.length>items.length) {
      const v = items.map(i=>i.world.getCenter(vector()));
      if (v.length===2 && Math.hypot(v[0].y-v[1].y,v[0].z-v[1].z)<size*.001) {
        const local = root.worldToLocal(v[0]);
        axes = [{x:local.x*1000,y:local.y*1000,name:'接合轴'}];
      }
    }
    axisControl.replaceChildren(...axes.map((p,i)=>{
      const o = new Option(axes.length>1?'轴 '+(i+1):'主轴',String(i));
      o.title = p.name+'  X '+p.x+'   Y '+p.y+' mm';return o;
    }));
    axisControl.hidden = axes.length<2;
    detail.replaceChildren(new Option('局部放大',''));
    const indices = new Set();
    for (const [label,pattern] of landmarks) {
      const i = items.findIndex(item=>pattern.test(item.entry.fullName));
      if (i<0 || indices.has(i)) continue;
      if (label==='叶根' && [...indices].some(j=>items[j].entry.fullName.includes('fan_rotor'))) continue;
      const o = new Option(label,String(i)); o.title=items[i].entry.names[0];
      detail.add(o); indices.add(i);
    }
    detail.hidden = indices.size===0;
    host.classList.add('axial-active');
    cut(0); clip();
  }
  function leave() {
    if (!mode) return;
    for (const {entry,materials} of items) {
      entry.mesh.visible = true;
      for (const {mat,props} of materials) { Object.assign(mat,props); mat.needsUpdate=true; }
    }
    clearMeasure();
    reaction=undefined; mode = root = drag = undefined; pointers.clear(); toggleBox(false);
    items = []; faces = []; axes = []; nameTag.hidden = true;
    host.classList.remove('axial-active'); ink.width=ink.height=1;
  }

  function focus(i) {
    clearMeasure();
    const item = items[i], center = item.world.getCenter(vector()).sub(origin);
    if (Math.hypot(center.y,center.z)>size*1e-5) {
      cut(Math.atan2(center.z,-center.y)/deg,false); clip();
    }
    const b = item.bounds, v = b.getCenter(vector()), dims = b.getSize(vector());
    cx = v.x; cy = v.y;
    if (/seal|sleeve|bushing|bearing_(inner|outer)_race/.test(item.entry.fullName) &&
        Math.hypot(center.y,center.z)<size*1e-5) {
      const face = faces.find(f=>f.entry===item.entry)?.face;
      const bottom = face?.loops.flat().filter(([,y])=>y<0).map(([,y])=>y) || [];
      if (bottom.length) {
        const lo=Math.min(...bottom), hi=Math.max(...bottom);
        cy=(lo+hi)/2; dims.y=hi-lo;
      }
    }
    if (/blade|_rotor/.test(item.entry.fullName) && dims.y>dims.x) {
      cy = b.max.y - .08*dims.y;
      dims.y *= .125; dims.x *= .75;
    }
    zoom = clamp(Math.min(w/(dims.x*2.8), (h-100)/(dims.y*4.2))/baseScale,1,256);
    project();
  }
  function magnify(factor,x=w/2,y=h/2,center=false) {
    const [a,b] = at(x,y);
    zoom = clamp(zoom*factor,.5,256);
    cx = a-(center?0:x-w/2)/(baseScale*zoom);
    cy = b+(center?0:y-h/2)/(baseScale*zoom);
    detail.value=''; project();
  }
  function toggleBox(active) {
    if (active && measuring) {clearMeasure();draw();}
    boxMode = active;
    boxButton.setAttribute('aria-pressed',String(active));
    ink.classList.toggle('boxing',active);
  }
  axisControl.onchange = ()=>{ cut(angle); clip(); };
  angleControl.onchange = ()=>{ cut(angleControl.valueAsNumber||0); clip(); };
  angleControl.onkeydown = e=>{ if (e.key==='Enter') angleControl.blur(); };
  detail.onchange = ()=>detail.value===''?fit():focus(+detail.value);
  get('section-in').onclick = ()=>magnify(1.6);
  get('section-out').onclick = ()=>magnify(1/1.6);
  get('section-zoom').onclick = fit;
  boxButton.onclick = ()=>toggleBox(!boxMode);
  const screen = get('section-screen');
  function expand(on) {
    host.classList.toggle('axial-screen',on);
    screen.textContent=on?'退出全屏':'全屏';
    screen.setAttribute('aria-pressed',String(on));
  }
  screen.onclick = ()=>expand(!host.classList.contains('axial-screen'));
  document.addEventListener('keydown',e=>{
    if (e.key==='Escape') {
      if (measuring) { clearMeasure(); draw(); }
      else if (boxMode) { toggleBox(false); drag=null; draw(); }
      else expand(false);
    }
  });
  const point = e => {
    const rect=ink.getBoundingClientRect();
    return [e.clientX-rect.left,e.clientY-rect.top];
  };
  ink.addEventListener('wheel',e=>{
    e.preventDefault();
    magnify(Math.exp(-clamp(e.deltaY*(e.deltaMode?32:1),-240,240)*.0023),...point(e));
  },{passive:false});
  ink.ondblclick = e=>!measuring && magnify(2.5,...point(e),true);
  ink.onpointerdown = e=>{
    if (e.button>1) return;
    ink.setPointerCapture(e.pointerId);
    const [a,b] = point(e);
    pointers.set(e.pointerId,[a,b]);
    drag = {a,b,x:a,y:b};
    if (pointers.size>1) toggleBox(false);
    nameTag.hidden=true;
  };
  const gap = ()=>Math.hypot(...[...pointers.values()].reduce((p,q)=>[p[0]-q[0],p[1]-q[1]]));
  ink.onpointermove = e=>{
    const [x,y] = point(e);
    if (!drag || !pointers.has(e.pointerId)) {
      if (measuring) { snap=nearest(x,y); draw(); return; }
      const [a,b] = at(x,y);
      let part;
      if (mode!=='half' || b<0) {
        ctx.save(); ctx.resetTransform();
        for (let i=faces.length-1;i>=0;i--) {
          const {face,entry} = faces[i];
          if (face.box.containsPoint({x:a,y:b}) && ctx.isPointInPath(face.path,a,b,'evenodd')) {
            part=entry.label ? entry.label+'  ·  '+entry.names[0] : entry.names[0]; break;
          }
        }
        ctx.restore();
      }
      nameTag.hidden=!part;
      if (part) nameTag.textContent=part;
      return;
    }
    const pinch = pointers.size===2, before = pinch && gap();
    pointers.set(e.pointerId,[x,y]);
    if (pinch) {
      const [p,q]=[...pointers.values()];
      if (before>1) magnify(gap()/before,(p[0]+q[0])/2,(p[1]+q[1])/2);
    } else if (!boxMode) {
      snap=null;
      cx-=(x-drag.x)/scale; cy+=(y-drag.y)/scale;
      detail.value=''; project();
    }
    drag.x=x; drag.y=y;
    if (boxMode) draw();
  };
  ink.onpointerleave = ()=>{ nameTag.hidden=true; if (snap) { snap=null;draw(); } };
  ink.onpointerup = e=>{
    if (measuring && drag && pointers.size===1) {
      const [x,y]=point(e);
      if (Math.hypot(x-drag.a,y-drag.b)>4) return;
      const p=nearest(x,y);
      if (!p) return;
      if (points.length===2) points=[];
      points.push(p); snap=null; draw();
    }
  };
  ink.onlostpointercapture = e=>{
    pointers.delete(e.pointerId);
    if (pointers.size) {
      const [x,y]=pointers.values().next().value;
      drag={a:x,b:y,x,y};return;
    }
    if (drag && boxMode) {
      const {a,b,x,y}=drag;
      toggleBox(false);
      if (Math.max(Math.abs(a-x),Math.abs(b-y))>=6)
        magnify(Math.min((w-34)/Math.abs(a-x),(h-104)/Math.abs(b-y)),(a+x)/2,(b+y)/2,true);
      else draw();
    }
    drag=null;
  };
  return {
    enter, leave, fit, resize, camera, draw, focusPath, get active(){return !!mode;},
    reset(){ leave(); expand(false); },
    capture(canvas) {
      const output=document.createElement('canvas');
      output.width=ink.width; output.height=ink.height;
      const g=output.getContext('2d');
      g.drawImage(canvas,0,0,ink.width,ink.height); g.drawImage(ink,0,0);
      return output.toDataURL('image/png');
    }
  };
}
