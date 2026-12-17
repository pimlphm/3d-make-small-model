// GLB solids are exported in assembly coordinates (metres, shaft along +Z).
// Recover the flexible shaft centerline from the FE nodes. Rigid attachments
// follow local transverse displacement and tangent; stators never enter here.
export function rotorMotion(THREE, entries, model, spec) {
  const byGroup = model?.motion_groups;
  if (!byGroup || !spec?.parts) return null;
  const groups = new Map();
  for (const part of spec.parts) {
    const role = byGroup[part.name];
    if(!role) continue;
    const group = {role,part,instances:[]};
    groups.set(part.name,group);
    const count = part.parameters.count || 1;
    if(count>1) for(let i=0;i<=count;i++) groups.set(part.name+'_'+String(i).padStart(3,'0'),group);
  }
  const active=new Set();
  for(const entry of entries) {
    const group=entry.names.map(name=>groups.get(name)).find(Boolean);
    if(!group) continue;
    group.instances.push({...entry,rotation:entry.mesh.quaternion.clone()});
    active.add(group);
  }
  const axis = new THREE.Vector3(0,0,1);
  const q = new THREE.Quaternion(), spin = new THREE.Quaternion();
  const point = new THREE.Vector3(), delta = new THREE.Vector3();
  function prepareBeam(entry, spec, stations) {
    const start=spec.position[2]/1000, end=start+spec.parameters.height/1000;
    const zs=[start,...stations.filter(z=>z>start+1e-8 && z<end-1e-8),end];
    const ri=(spec.parameters.inner_radius||0)/1000;
    const ro=(spec.parameters.outer_radius||spec.parameters.radius)/1000;
    // A ring at every FE station allows the otherwise two-ring CAD cylinder
    // to bend. Duplicate rim normals keep shoulder edges sharp.
    const vertices=[], indices=[], ringSize=80;
    const ring=(r,z)=>{for(let i=0;i<ringSize;i++) {
      const angle=i*2*Math.PI/ringSize;
      vertices.push(r*Math.cos(angle),r*Math.sin(angle),z);
    }};
    const strip=(r1,z1,r2,z2,continueStrip=false)=>{
      if(!continueStrip)ring(r1,z1);
      const first=vertices.length/3-ringSize;
      ring(r2,z2);
      for(let i=0;i<ringSize;i++) {
        const a=first+i,b=first+(i+1)%ringSize,c=a+ringSize,d=b+ringSize;
        if(r1>0) indices.push(a,b,c);
        if(r2>0) indices.push(b,d,c);
      }
    };
    for(let i=1;i<zs.length;i++)strip(ro,zs[i-1],ro,zs[i],i>1);
    if(ri) for(let i=zs.length-1;i>0;i--)strip(ri,zs[i],ri,zs[i-1],i<zs.length-1);
    strip(ri,start,ro,start);strip(ro,end,ri,end);
    const g=new THREE.BufferGeometry();
    g.setAttribute('position',new THREE.Float32BufferAttribute(vertices,3));
    g.setIndex(indices);
    entry.original=entry.mesh.geometry;
    entry.mesh.geometry=g;
    entry.base=vertices;
    entry.stride=ringSize;
  }
  const ranges = new Map();
  function locate(frame, shaft) {
    if(!ranges.has(shaft)) ranges.set(shaft,frame.mesh_parts.flatMap((s,i)=>s===shaft?[i]:[]));
    return ranges.get(shaft);
  }
  function sample(f,ids,z,scale) {
    let high=1;
    while(high<ids.length-1 && f.stations_m[ids[high]]<z)high++;
    const l=ids[high-1],r=ids[high],span=f.stations_m[r]-f.stations_m[l];
    const t=(z-f.stations_m[l])/span;
    const dx=f.x_um[r]-f.x_um[l],dy=f.y_um[r]-f.y_um[l];
    delta.set((f.x_um[l]+t*dx)*scale,(f.y_um[l]+t*dy)*scale,0);
    q.setFromUnitVectors(axis,point.set(dx*scale/span,dy*scale/span,1).normalize());
  }
  function reset() {
    for (const group of active) for(const e of group.instances) {
      e.mesh.position.copy(e.position);
      e.mesh.quaternion.copy(e.rotation);
      if(e.original) { e.mesh.geometry.dispose();e.mesh.geometry=e.original;e.original=null; }
    }
  }
  function apply(frame,scale) {
    if(!frame || (frame.time_s===0 && !frame.fault)) {reset();return;}
    spin.setFromAxisAngle(axis,frame.fault ? frame.phase_rad : frame.phase_rad/100);
    for (const {role,part,instances} of active) {
      const ids=locate(frame,role.shaft);
      if(ids.length<2)continue;
      if(role.beam) {
        for (const e of instances) {
          if(!e.original) prepareBeam(e,part,ids.map(i=>frame.stations_m[i]));
          const pos=e.mesh.geometry.getAttribute('position'), a=e.base;
          for(let start=0;start<pos.count;start+=e.stride) {
            const z=a[3*start+2];
            sample(frame,ids,z,scale);
            for(let i=start;i<start+e.stride;i++) {
              point.set(a[3*i],a[3*i+1],0).applyQuaternion(q).add(delta);
              pos.setXYZ(i,point.x,point.y,z+point.z);
            }
          }
          pos.needsUpdate=true;
          e.mesh.geometry.computeVertexNormals();
        }
      } else {
        sample(frame,ids,role.z,scale);
        q.multiply(spin);
        point.set(0,0,role.z).applyQuaternion(q);
        delta.sub(point); delta.z+=role.z;
        for(const e of instances) {
          e.mesh.quaternion.copy(q).multiply(e.rotation);
          e.mesh.position.copy(e.position).applyQuaternion(q).add(delta);
        }
      }
    }
  }
  // Only the animated preview of large blade rows uses clustered triangles.
  // Retain separate surfaces and every solid, and restore the original GLB on pause.
  const previews = new Map();
  function playback(playing) {
    if(entries.length < 150) return;
    if(playing && !previews.size) {
      for (const {mesh,fullName} of entries) {
        if(!/blade|rotor|stator|vane/i.test(fullName) || /disc|disk|shaft|lamination/i.test(fullName)) continue;
        const fine=mesh.geometry, pos=fine.getAttribute('position'), normal=fine.getAttribute('normal');
        if(!fine.index || !normal || pos.count<300)continue;
        fine.computeBoundingBox();
        const box=fine.boundingBox, span=box.getSize(new THREE.Vector3());
        const step=Math.max(span.x,span.y,span.z)/22;
        if(!step)continue;
        const vertex=new Map(), xyz=[],normals=[], counts=[], mapped=new Uint32Array(pos.count), faces=[];
        for(let i=0;i<pos.count;i++) {
          const x=pos.getX(i),y=pos.getY(i),z=pos.getZ(i);
          const nx=normal.getX(i),ny=normal.getY(i),nz=normal.getZ(i);
          const octant=(nx>0?1:0)+(ny>0?2:0)+(nz>0?4:0);
          const key=Math.floor((x-box.min.x)/step)+32*Math.floor((y-box.min.y)/step)+
              1024*Math.floor((z-box.min.z)/step)+32768*octant;
          if(!vertex.has(key)){
            vertex.set(key,counts.length);counts.push(0);
            xyz.push(0,0,0);normals.push(0,0,0);
          }
          const id=vertex.get(key);mapped[i]=id;
          const j=id*3;
          xyz[j]+=x;xyz[j+1]+=y;xyz[j+2]+=z;
          normals[j]+=nx;normals[j+1]+=ny;normals[j+2]+=nz;counts[id]++;
        }
        const index=fine.index.array;
        for(let i=0;i<index.length;i+=3){
          const a=mapped[index[i]],b=mapped[index[i+1]],c=mapped[index[i+2]];
          if(a!==b && b!==c && a!==c)faces.push(a,b,c);
        }
        if(faces.length<60 || faces.length>index.length*.75)continue;
        for(let i=0;i<xyz.length;i++)xyz[i]/=counts[Math.floor(i/3)];
        const preview=new THREE.BufferGeometry();
        preview.setAttribute('position',new THREE.Float32BufferAttribute(xyz,3));
        preview.setAttribute('normal',new THREE.Float32BufferAttribute(normals,3));
        preview.normalizeNormals();preview.setIndex(faces);
        previews.set(mesh,{fine,preview});
      }
    }
    for(const [mesh,pair] of previews) mesh.geometry=playing?pair.preview:pair.fine;
  }
  function dispose(){
    playback(false);
    reset();
    for(const {preview} of previews.values())preview.dispose();
    previews.clear();
  }
  return {apply,reset,playback,dispose};
}
