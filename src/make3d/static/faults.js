// Steady harmonic response. The solver owns the samples; animation only
// advances the frame index and never fabricates motion or instrumentation.
const id = name=>document.getElementById(name);
const fmt = v=>Number.isFinite(v)?String(+v.toPrecision(4)):'—';
const color = {base:'#4e8498',case:'#b54f23'};

function chart(svg, data, kind) {
  const x=46, y=15, width=246, h=132;
  const cases=[data.healthy,data.injected], orders=kind==='orders', orbit=kind==='orbit';
  const lines=[];
  const text=(u,v,t,anchor='middle')=>lines.push('<text x="'+u+'" y="'+v+'" text-anchor="'+anchor+'">'+t+'</text>');
  const line=(a,b,c,d)=>lines.push('<path d="M'+a+' '+b+'L'+c+' '+d+'" stroke="#dde6e8"/>');
  const peak=Math.max(.0001,...cases.flatMap(c=>orders?c.orders_um:orbit?[...c.x_um,...c.y_um].map(Math.abs):c.x_um.map(Math.abs)));
  const top=peak*1.1;
  const xf=i=>x+width*i/(data.time_s.length-1);
  const yf=v=>orders?y+h-h*v/top:y+h/2-h/2*v/top;
  const ox=v=>x+width/2+v*h/2/top;
  const sampleCount=data.animation.time_s.length;
  for(let i=0;i<=4;i++) {
    const v=y+h*i/4;line(x,v,x+width,v);
    if(!(i%2)) text(x-5,v+3,fmt(top*(1-i/(orders?4:2))),'end');
  }
  if (orbit) {
    for(const t of [-1,0,1]) {line(ox(t*top),y,ox(t*top),y+h);text(ox(t*top),y+h+15,fmt(t*top));}
  } else if (!orders) {
    for(let i=0;i<=4;i++) {
      const u=x+width*i/4; line(u,y,u,y+h);
      text(u,y+h+15,fmt(data.time_s.at(-1)*250*i));
    }
  }
  cases.forEach((c,k)=>{
    const stroke=k?color.case:color.base;
    if(orders) {
      const step=width/data.orders.length;
      c.orders_um.forEach((amp,i)=>{
        const u=x+(i+.5)*step;
        if(!k) text(u,y+h+15,data.orders[i]+'×');
        lines.push('<rect x="'+(u+(k?0:-6))+'" y="'+yf(amp)+'" width="5.8" height="'+(h+y-yf(amp))+
          '" fill="'+stroke+'"><title>'+data.orders[i]+'× · '+fmt(data.frequency_hz[i])+' Hz · '+fmt(amp)+' μm</title></rect>');
      });
    } else {
      const p=c.x_um.slice(0,orbit?sampleCount:undefined).map((v,i)=>
        (i?'L':'M')+(orbit?ox(v):xf(i)).toFixed(3)+' '+yf(orbit?c.y_um[i]:v).toFixed(3)).join('');
      lines.push('<path stroke="'+stroke+'" stroke-width="'+(k?1.9:2.3)+'" fill="none" '+
        (k?'':'stroke-dasharray="5 3" ')+'d="'+p+(orbit?'Z':'')+'"/>');
    }
  });
  if (!orders) lines.push('<circle data-marker r="4" fill="#a44119" stroke="white" stroke-width="1.5"/>');
  svg.innerHTML=lines.join('');
  const marker=svg.querySelector('[data-marker]');
  return frame=>{
    if (!marker) return;
    marker.setAttribute('cx',orbit?ox(data.injected.x_um[frame]):xf(frame));
    marker.setAttribute('cy',yf((orbit?data.injected.y_um:data.injected.x_um)[frame]));
  };
}

function download(data,fmt) {
  let content;
  if (fmt==='json') content=JSON.stringify(data);
  else {
    const rows=['time_s,rpm,shaft_index,probe_node,fault,severity,healthy_x_um,healthy_y_um,injected_x_um,injected_y_um'];
    data.time_s.forEach((v,i)=>rows.push([v,data.rpm,data.shaft,data.probe_node,data.fault,data.severity,
      data.healthy.x_um[i],data.healthy.y_um[i],data.injected.x_um[i],data.injected.y_um[i]].join(',')));
    content=rows.join('\r\n');
  }
  const a=document.createElement('a');
  a.href=URL.createObjectURL(new Blob([content],{type:fmt==='json'?'application/json':'text/csv;charset=utf-8'}));
  a.download='sim-'+data.fault+'-s'+(data.shaft+1)+'-'+Math.round(data.rpm)+'rpm.'+fmt;
  a.click(); setTimeout(()=>URL.revokeObjectURL(a.href),2000);
}

export function mountFaults({onFrame,onPlay,onActivate,onRelease}) {
  const panel=id('fault-panel'),nav=id('fault-nav');
  panel.innerHTML='<div class="fault-head"><h3>稳速故障注入</h3><span class="fault-key">健康</span><span class="fault-key injected">注入后</span>'+
    '<button type="button" id="fault-close">收起</button></div>'+
    '<div class="fault-controls"><select id="fault-shaft" aria-label="故障轴"></select>'+
    '<select id="fault-kind" aria-label="故障类型"><option value="unbalance">转子不平衡</option><option value="misalignment">联轴器不对中</option>'+
    '<option value="support">支承退化</option><option value="rub">局部碰摩</option></select>'+
    '<label>程度 <input type="range" id="fault-level" min="0" max="100" step="5" value="50"><output id="fault-degree">50%</output></label>'+
    '<label>转速 <input id="fault-rpm" type="number" min="1" step="any" placeholder="自动"> rpm</label>'+
    '<button type="button" id="fault-inject">注入</button><button type="button" id="fault-reset">复位</button></div>'+
    '<p id="fault-status" role="status"></p><div id="fault-result" hidden><div class="fault-values"></div>'+
    '<div class="fault-charts">'+['X 向位移 · μm / ms','轴心轨迹 · X / Y · μm','阶次位移 · μm RMS'].map((s,i)=>
      '<figure><figcaption>'+s+'</figcaption><svg role="img" aria-label="'+s+'" viewBox="0 0 315 173"></svg></figure>').join('')+'</div>'+
    '<div class="fault-motion"><button id="fault-play" type="button">三维回放</button><input aria-label="故障响应帧" id="fault-frame" type="range" min="0" step="1" value="0">'+
    '<output id="fault-time"></output><button type="button" id="fault-csv">导出 CSV</button></div>'+
    '<p id="fault-explain"></p><details><summary>仿真假设与计算记录</summary><p id="fault-equation"></p><ul></ul>'+
    '<button id="fault-json" type="button">下载工况 JSON</button></details></div>';
  const shaft=id('fault-shaft'),kind=id('fault-kind'),level=id('fault-level'),rpm=id('fault-rpm');
  const bar=id('fault-frame'),play=id('fault-play'),result=id('fault-result'),status=id('fault-status');
  let job,seq=0,data,pending,animation=0,frame=0,markers=[],active=false,delayed,previous;
  function pause() {
    if(animation) { cancelAnimationFrame(animation); animation=0; onPlay(false); }
    play.textContent='三维回放';
  }
  function release() {
    pause();
    if(active) {active=false; onRelease();}
  }
  function close() {
    release();pending?.abort();seq++;clearTimeout(delayed);
    nav.setAttribute('aria-expanded','false');panel.hidden=true;
  }
  function clear() {
    close();data=job=undefined;nav.hidden=true;
    shaft.replaceChildren();kind.value='unbalance';level.value=50;rpm.value='';
    id('fault-degree').textContent='50%';rpm.removeAttribute('max');
    result.hidden=true;status.textContent='';
  }
  function show(jobId,model) {
    clear(); job=jobId;
    if(model?.model_type!=='shaft-beam' || model.status!=='complete') return;
    const titles={main_shaft:'主轴',high_pressure_shaft:'高压轴',low_pressure_shaft:'低压轴',intermediate_pressure_shaft:'中压轴'};
    (model.components||[]).forEach(({cad_part},i)=>{
      const name=cad_part==='main_shaft' && model.components.some(p=>p.cad_part==='high_pressure_shaft')?'低压轴':titles[cad_part];
      shaft.add(new Option(name||cad_part||'轴 '+(i+1),String(i)));
    });
    shaft.hidden=shaft.length<2;nav.hidden=false;
  }
  function present(i,apply=true) {
    if(!data) return;
    const a=data.animation, k=i%a.time_s.length;
    frame=i;bar.value=i;
    for (const move of markers) move(i);
    id('fault-time').textContent=(1000*data.time_s[i]).toFixed(2)+' ms';
    if(!apply) return;
    if(!active) {onActivate();active=true;}
    onFrame({...a,probe_node:data.probe_node,rpm:data.rpm,phase_rad:a.phase_rad[k],
      time_s:data.time_s[i],x_um:a.x_um[k],y_um:a.y_um[k],fault:data.label});
  }
  function render() {
    const d=data, v=d.injected, base=d.healthy;
    const info=panel.querySelector('.fault-values');
    info.replaceChildren();
    for(const [label,b,a] of [['径向 RMS · μm',base.rms_um,v.rms_um],['速度 RMS · mm/s',base.velocity_rms_mm_s,v.velocity_rms_mm_s],
      ['1× · μm',base.orders_um[0],v.orders_um[0]],['2× · μm',base.orders_um[1],v.orders_um[1]]]) {
      const el=document.createElement('div');
      el.innerHTML='<small>'+label+'</small><span>'+fmt(b)+' → <b>'+fmt(a)+'</b></span>';
      info.append(el);
    }
    markers=[...panel.querySelectorAll('svg')].map((svg,i)=>chart(svg,d,['time','orbit','orders'][i]));
    bar.max=d.time_s.length-1;
    id('fault-explain').textContent=d.description;
    id('fault-equation').textContent=d.equation+' · 力平衡残差 '+d.quality.max_balance_residual.toExponential(2);
    panel.querySelector('ul').replaceChildren(...d.assumptions.map(note=>{
      const li=document.createElement('li');li.textContent=note;return li;
    }));
    status.textContent=(d.severity===0?'健康基线':d.label+' '+Math.round(100*d.severity)+'%')+' · '+fmt(d.rpm)+' rpm · 测点 Z '+fmt(d.station_m*1000)+' mm · 稳态仿真';
    rpm.max=d.max_rpm;rpm.value=d.rpm;result.hidden=false;
    present(0,false);
  }
  async function solve(reset=false) {
    clearTimeout(delayed);release();
    const token=++seq;pending?.abort();pending=new AbortController();
    result.hidden=true;data=undefined;
    if(reset) { level.value=0;id('fault-degree').textContent='0%'; }
    const params={job,fault:reset?'healthy':kind.value,severity:Number(level.value)/100,shaft:Number(shaft.value)};
    if (rpm.value && !reset) params.rpm=Number(rpm.value);
    if(reset && rpm.valueAsNumber>0 && rpm.checkValidity()) params.rpm=rpm.valueAsNumber;
    status.textContent='正在计算健康基线和注入响应…';
    try {
      const r=await fetch('/api/faults',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(params),signal:pending.signal});
      const caseData=await r.json();
      if(seq!==token)return;
      if(!r.ok) throw new Error(caseData.error||'求解未完成');
      data=caseData;render();
    } catch(e) { if(seq===token)status.textContent=e.message; }
  }
  function toggle() {
    if(!data) return;
    if(animation){pause();return;}
    present(frame);
    previous=performance.now();const start=frame;
    onPlay(true);play.textContent='暂停';
    const tick=now=>{
      const next=(start+Math.floor(Math.max(0,now-previous)*data.animation.time_s.length/2400))%data.time_s.length;
      if(next!==frame)present(next);
      animation=requestAnimationFrame(tick);
    };
    animation=requestAnimationFrame(tick);
  }
  nav.onclick=e=>{
    e.preventDefault();
    if(!panel.hidden){close();return;}
    panel.hidden=false;nav.setAttribute('aria-expanded','true');
    panel.scrollIntoView({block:'nearest'});
    if(!data) solve();
  };
  id('fault-inject').onclick=()=>{if(+level.value===0){level.value=50;id('fault-degree').textContent='50%';}solve();};
  id('fault-reset').onclick=()=>solve(true);
  id('fault-close').onclick=close;
  shaft.onchange=()=>solve();
  kind.onchange=()=>id('fault-inject').click();
  rpm.onchange=()=>solve();
  level.oninput=()=>{
    id('fault-degree').textContent=level.value+'%';
    pause();clearTimeout(delayed);delayed=setTimeout(()=>solve(),180);
  };
  bar.oninput=()=>{pause();present(Number(bar.value));};
  play.onclick=()=>{toggle();if(animation) id('viewport').scrollIntoView({block:'start'});};
  id('fault-csv').onclick=()=>download(data,'csv');
  id('fault-json').onclick=()=>download(data,'json');
  return {show,clear,pause,release,toggle,get active(){return active;},get playing(){return !!animation;}};
}
