// One catalogue for section faces, GLB surfaces, leader tags and load-path buttons.
// The short number is the 1-based group position within this assembly, not a part number.
import {groupLabel} from './machine-inspector.js';

export const families = {
  rotating:   {short:'转', title:'转子', fill:'#ffba79', ink:'#963d0a', slope:-1},
  stationary: {short:'静', title:'静子', fill:'#8dc9f1', ink:'#155587', slope:1},
  rolling:    {short:'滚', title:'滚动体',fill:'#d2b2fa', ink:'#623398', slope:0},
  unknown:    {short:'待', title:'待确认',fill:'#ccd4db', ink:'#455763', slope:0}
};
// Each row keeps a common hue family, with variations for adjacent components.
// Columns are the cut surface, the shaded mesh and the callout/contour ink.
const tints = {
  rotating:[
    ['#ffc073','#e88733','#8c4408'], ['#ff9878','#e45d36','#9c3117'],
    ['#ffb292','#ec7446','#933817'], ['#ffcf85','#ed9b38','#884605'],
    ['#ffae60','#eb741c','#a24008']
  ],
  stationary:[
    ['#95cafa','#5095da','#195590'], ['#a0dfe7','#359eae','#096271'],
    ['#a8c0ef','#668cce','#304f90'], ['#83cde9','#358fbd','#065f88'],
    ['#bdd9f8','#78acd9','#295782'], ['#8edcd2','#35a39f','#09625d']
  ],
  rolling:[['#d5b5ff','#a474d1','#623398']],
  unknown:[['#d1d8dd','#9ca8b4','#455763']]
};
function variant(key,role,index,motion) {
  if(role==='rotating') {
    if(motion?.beam || /(?:^|_)shaft$/.test(key))return motion?.shaft || /high_pressure/.test(key) ? 1 : 0;
    if(/inner_race|_disk|_disc/.test(key))return 1;
    if(/rotor|blade/.test(key))return 4;
  }
  if(role==='stationary') {
    if(/outer_race/.test(key))return 2;
    if(/housing|_support$/.test(key))return 1;
    if(/_hub$|_ring$/.test(key))return 4;
    if(/strut|stator|_guide/.test(key))return 5;
    if(/flange|mount|_joint_/.test(key))return 3;
    if(/cas(e|ing)|shell/.test(key))return 0;
  }
  return index%tints[role].length;
}
export function sectionCatalog(spec,dynamics,machine) {
  const meta=new Map((machine?.components||[]).map(c=>[c.id,c]));
  const motion=dynamics?.motion_groups||{};
  const classified=dynamics?.rotor_parts?.unresolved_count===0 && Object.keys(motion).length>0;
  const groups=new Map();
  const pathRoles=new Map();
  for(const path of dynamics?.load_paths||machine?.load_paths||[]) {
    const inner=path.groups.findIndex(k=>k.endsWith('_inner_race'));
    if(inner>=0) path.groups.forEach((key,i)=>pathRoles.set(key,i<=inner?'rotating':'stationary'));
  }
  function add(key) {
    const c=meta.get(key), index=groups.size, member=Object.hasOwn(motion,key)?motion[key]:null;
    const rolling=c?.rolling_between || /(?:^|_)(?:rollers?|bearing_balls?|rolling_elements?)(?:_|$)/i.test(key);
    let role='unknown';
    if(rolling)role='rolling';
    else if(member)role='rotating';
    else if(classified && specKeys.has(key))role='stationary';
    else if(c?.role==='rotating' || c?.role==='stationary')role=c.role;
    else if(pathRoles.has(key))role=pathRoles.get(key);
    const family=families[role];
    const [fill,surface,ink]=tints[role][variant(key,role,index,member)];
    const code=family.short+String(index+1).padStart(2,'0');
    const name=(c?.title||c?.label||groupLabel(key))
      .replace(/^([高中低]压[前后])([前后](?:保持架|挡油环))/,'$1轴承·$2');
    const tag={key,code,name,role,fill,surface,ink,family};
    groups.set(key,tag);
    return tag;
  }
  const specKeys=new Set((spec?.parts||[]).map(p=>p.name));
  specKeys.forEach(add);
  for(const k of [...meta.keys(),...pathRoles.keys(),...Object.keys(motion)]) if(!groups.has(k))add(k);
  function resolve(names) {
    for(const n of names) {
      const item=groups.get(n)||groups.get(n.replace(/_\d{3,}$/,''));
      if(item)return item;
    }
    return add(names.find(Boolean)||'未命名');
  }
  return {groups,resolve};
}

export function bindSections(entries,spec,dynamics,machine) {
  const catalog=sectionCatalog(spec,dynamics,machine);
  for(const e of entries) {
    const tag=e.section=catalog.resolve(e.names);
    const occurrence=e.names.find(n=>n.startsWith(tag.key+'_') && /^\d{3,}$/.test(n.slice(tag.key.length+1)));
    const instance=occurrence?' · 第 '+(Number(occurrence.slice(tag.key.length+1))+1)+' 件':'';
    e.sectionTitle=tag.code+'  '+tag.name+instance+'  ·  '+(occurrence||e.names[0]||tag.key);
  }
}

export function styleTag(node,tag) {
  node.dataset.role=tag.role;
  node.style.setProperty('--part-ink',tag.ink);
  node.style.setProperty('--part-tint',tag.fill);
}

export function showSectionTip(nameTag,part,x,y,w) {
  nameTag.hidden=!part;
  if(part) {
    if(nameTag.textContent!==part.sectionTitle || nameTag.dataset.role!==part.section.role) {
      styleTag(nameTag,part.section);nameTag.textContent=part.sectionTitle;
    }
    nameTag.style.left=Math.max(5,Math.min(x+14,w-nameTag.offsetWidth-6))+'px';
    nameTag.style.top=(y<88?y+17:y-43)+'px';
  }
}

export function sectionKey(entries) {
  const roles=new Set(entries.map(e=>e.section.role));
  return Object.keys(families).filter(role=>roles.has(role)).map(role=>families[role]);
}
