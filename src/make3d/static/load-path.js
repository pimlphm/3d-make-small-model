// The path follows physical occurrences. The drawing selection stays independent.
const byId=id=>document.getElementById(id);
const fmt=(x,d=1)=>Number.isFinite(x)?x.toLocaleString('zh-CN',{maximumFractionDigits:d}):'—';
const caption = (name,labels) => {
  const label=labels.get(name);
  if (label) return label;
  const words=[
    [/^main_shaft$/,'主轴'],[/high_pressure_shaft/,'高压轴'],[/intermediate_pressure_shaft/,'中压轴'],
    [/inner_race/,'内圈'],[/roller/,'滚子'],[/outer_race/,'外圈'],[/housing|_support$/,'轴承座'],
    [/strut/,'承力支板'],[/stator_ring|_hub$/,'支承环'],[/casing|case|cowl|shell/,'机匣'],
    [/mount|flange/,'安装接口'],[/seat/,'座圈']];
  return words.find(([pattern])=>pattern.test(name))?.[1]||name;
};
const node=(tag,cls,text)=>{
  const el=document.createElement(tag);el.className=cls;
  if(text!==undefined)el.textContent=text;
  return el;
};
function diagram(host,paths,model,selected,choose) {
  host.replaceChildren();
  host.append(node('h4','','径向传力 · 转子自重'));
  const shafts=model.components;
  const lo=Math.min(...shafts.map(s=>s.end_z_m[0])), hi=Math.max(...shafts.map(s=>s.end_z_m[1]));
  const pos=z=>100*(z-lo)/(hi-lo);
  for(const shaft of shafts) {
    const lane=node('div','shaft-lane');
    const beam=node('div','shaft-member');
    const [a,b]=shaft.end_z_m;
    beam.style.left=pos(a)+'%';beam.style.width=(pos(b)-pos(a))+'%';lane.append(beam);
    const supports=paths.map((p,i)=>({p,i})).filter(({p})=>p.shaft===shaft.cad_part);
    for(const [j,{p,i}] of supports.entries()) {
      const x=pos(p.station_mm*.001);
      const pin=node('button','shaft-pin'+(p.connected?'':' open-joint'));
      pin.type='button';pin.style.left=x+'%';
      pin.setAttribute('aria-pressed',String(i===selected));
      pin.title=p.label+' · Z '+fmt(p.station_mm,3)+' mm';
      const side=(j===0 && x>27)||(j>0 && x>73)?'before':'after';
      pin.append(node('span',side,p.label+'  '+fmt(p.reaction_y_n)+' N'));
      pin.onclick=()=>choose(i);
      lane.append(pin);
    }
    host.append(lane);
  }
  host.append(node('small','','蓝线为转轴，竖线为支承，底线表示静止承力结构。轴向按位置排列，径向为示意。'));
}
export function loadPanel(display) {
  const panel=byId('load-panel'), picker=byId('path-station'), links=byId('path-links');
  const modes=byId('path-modes'), contacts=byId('path-contacts'), chart=byId('path-diagram');
  let paths=[], labels,model,spec,mode='all';
  function clear(){
    paths=[];mode='all';model=spec=undefined;panel.hidden=chart.hidden=true;
    picker.replaceChildren();links.replaceChildren();contacts.replaceChildren();chart.replaceChildren();
  }
  const route=()=>paths[picker.selectedIndex];
  function mark(kind) {
    mode=kind;
    for(const b of modes.children)b.setAttribute('aria-pressed',String(b.dataset.kind===kind));
    for(const b of links.querySelectorAll('button'))b.setAttribute('aria-pressed',String(kind===b.dataset.group));
  }
  function view(kind) {
    if(!route())return;
    mark(kind);
    display(kind,route(),model,spec,k=>caption(k,labels));
  }
  function choose(i) {
    picker.selectedIndex=i;
    render();view('path');
    byId('viewport').scrollIntoView({block:'start'});
  }
  function render() {
    const path=route(), index=picker.selectedIndex;
    const checked=paths.filter(p=>p.connected).length;
    const name=k=>caption(k,labels);
    links.replaceChildren();contacts.replaceChildren();
    byId('path-force').textContent='Z '+fmt(path.station_mm,2)+' mm'+
      (Number.isFinite(path.reaction_y_n)?'  ·  反力 Y '+fmt(path.reaction_y_n)+' N':'');
    const status=byId('path-status');
    status.classList.toggle('path-warn',!path.connected || path.balanced===false);
    status.textContent=(path.connected?'已核对实体接触 '+checked+' / '+paths.length:'连接待核')+
      (path.boundary==='casing_flange'?' · 至机匣法兰':'')+
      (path.balanced===false?' · 反力平衡待核':'')+' · 接口明细';
    for(const [i,key] of path.groups.entries()) {
      const edge=path.links?.[i-1];
      if (i) {
        const ok=edge?.connected;
        links.append(node('span',ok?'arrow':'path-warn',ok?'›':'×'));
        const proof=!ok?'待核':edge.method==='rolling_line'?'滚动线接触 '+fmt(edge.length_mm,3)+' mm':
          '接触面积 '+fmt(edge.area_mm2,3)+' mm²';
        const item=node('div','contact');
        item.append(node('span','',name(path.groups[i-1])+' → '+name(key)),node('span',ok?'':'path-warn',proof));
        contacts.append(item);
      }
      const b=node('button','',name(key));b.type='button';b.title=key;b.dataset.group=key;
      b.onclick=()=>view(mode===key?'path':key);
      links.append(b);
    }
    if(Number.isFinite(path.force_error_n)){
      const text='本轴转子重力 '+fmt(path.rotor_weight_n,2)+' N · 力平衡误差 '+path.force_error_n.toExponential(2)+
        ' N · 力矩误差 '+path.moment_error_nm.toExponential(2)+' N·m';
      contacts.append(node('p','',text));
    }
    if(model?.load_paths?.length) {
      chart.hidden=false;diagram(chart,paths,model,index,choose);
    }
    mark(mode);
  }
  picker.onchange=()=>{render();view('path');};
  for(const b of modes.children)b.onclick=()=>view(b.dataset.kind);
  function show(result){
    clear();
    paths=result.dynamics?.load_paths || result.load_paths || result.machine?.load_paths || [];
    if(!paths.length)return;
    spec=result.spec;
    model=result.dynamics;
    labels=new Map((result.machine?.components||[]).map(c=>[c.id,c.title||c.label]));
    paths.forEach((p,i)=>picker.add(new Option(p.label,String(i))));
    panel.hidden=false;
    render();
  }
  return {show,clear,mark,view,choose};
}
