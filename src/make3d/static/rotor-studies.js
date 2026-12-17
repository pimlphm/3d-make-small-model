import {fetchStudy} from './analysis-fetch.js';
const el = (tag, text) => {
  const n = document.createElement(tag);
  if (text !== undefined) n.textContent = text;
  return n;
};
const fmt = n => Number.isFinite(n) ? Number(n.toPrecision(4)).toLocaleString('zh-CN', {maximumSignificantDigits:4}) : '—';
const rpm = n => Math.round(n).toLocaleString('zh-CN') + ' rpm';
const green = '#0a7167', rust = '#b95526', slate = '#566f9a';
const plots = ['坎贝尔图', '不平衡响应', '相位', '静挠度', '支承刚度'];

function chartData(shaft, mode) {
  const {campbell:c, gravity:g, support:s, unbalance:u} = shaft;
  const intersections = c.crossings.filter(x => x.whirl === 'forward').sort((a,b) => a.rpm-b.rpm);
  const critical = intersections.map(x => rpm(x.rpm)).join('、');
  const series = (ys, label, color = green, dashed = false) => ({ys, label, color, dashed});
  if (mode === 0) return {
    xs:c.rpm, xunit:'rpm', yunit:'Hz', lines:[
      ...c.branches.map(b => series(b.hz, b.mode + (b.whirl === 'forward' ? ' 正' : ' 反'),
        b.whirl === 'forward' ? green : rust, b.whirl === 'backward')),
      series(c.rpm.map(n => n/60),'1×',slate,true)
    ],
    markers:intersections.map(p => [p.rpm,p.hz]),
    info:critical ? '正进动 1× 交点  ' + critical : '前 3 对模态在扫速范围内无正进动 1× 交点',
    legend:'实线 正进动  ·  橙色虚线 反进动  ·  蓝色 1×',
    selected:intersections[0]?.rpm
  };
  if (mode === 1 || mode === 2) return {
    xs:u.rpm, xunit:'rpm', yunit:mode === 1 ? 'μm' : '°',
    lines:[mode === 1 ? series(u.amplitude_um,'单峰') : series(u.phase_deg,'滞后角',slate)],
    markers:mode === 1 ? [[u.peak_rpm,u.peak_um]] : [],
    info:'峰值 ' + fmt(u.peak_um) + ' μm  ·  ' + rpm(u.peak_rpm),
    legend:'含陀螺项  ·  节点 ' + u.node + '  ·  等效偏心 1 μm  ·  阻尼比 2%',
    selected:u.peak_rpm
  };
  if (mode === 3) return {
    xs:g.stations_m.map(x => x*1000), xunit:'mm', yunit:'μm', lines:[series(g.sag_um,'挠度')],
    info:'最大绝对挠度 ' + fmt(g.max_sag_um) + ' μm  ·  支反力 ' + g.reactions_n.map(fmt).join(' / ') + ' N',
    legend:'水平放置  ·  挠度向下为正  ·  橙点为支承',
    markers:shaft.support_nodes.map(id => [g.stations_m[g.node_ids.indexOf(id)]*1000,0]),
    selected:g.stations_m[g.sag_um.findIndex(v => Math.abs(v) === g.max_sag_um)]*1000,
    downward:true
  };
  return {xs:s.stiffness_n_m.map(Math.log10), xunit:'N/m', yunit:'Hz', log:true,
    lines:[series(s.first_hz,'基频'), series(s.first_hz.map(() => s.rigid_hz),'简支',slate,true)],
    info:'简支基频 ' + fmt(s.rigid_hz) + ' Hz', legend:'横轴为单个支承径向刚度（对数）  ·  虚线为简支极限'};
}

function nearest(xs, x) {
  return xs.reduce((best,v,i) => Math.abs(v-x) < Math.abs(xs[best]-x) ? i : best,0);
}

function render(canvas, chart, selected) {
  const width = canvas.clientWidth, height = 218;
  if (!width) return;
  const dpr = Math.min(2,window.devicePixelRatio || 1);
  canvas.width = Math.round(width*dpr); canvas.height = height*dpr;
  const ctx = canvas.getContext('2d');
  ctx.scale(dpr,dpr);
  const left = 58, right = width-20, top = 21, bottom = height-31;
  const {xs,lines,xunit,yunit} = chart;
  const vals = lines.flatMap(line => line.ys.filter(Number.isFinite));
  const min = Math.min(...vals,0), max = Math.max(...vals,0);
  const yspan = (max-min || 1)*1.05;
  const x = v => left+(v-xs[0])/(xs.at(-1)-xs[0])*(right-left);
  const y = v => chart.downward ? top+(v-min)/yspan*(bottom-top) : bottom-(v-min)/yspan*(bottom-top);
  const line = (x1,y1,x2,y2,stroke) => {
    ctx.strokeStyle=stroke; ctx.lineWidth=1;
    ctx.beginPath(); ctx.moveTo(x1,y1); ctx.lineTo(x2,y2); ctx.stroke();
  };
  const tick = n => Math.abs(n)>=1e5 || (n!==0 && Math.abs(n)<.001) ? n.toExponential(1) : fmt(n);
  ctx.font='11px Segoe UI, Microsoft YaHei, sans-serif'; ctx.fillStyle='#506263';
  ctx.textAlign='right'; ctx.fillText(yunit,left-9,12);
  for(let j=0;j<=4;j++){
    const v=min+yspan*j/4;
    line(left,y(v),right,y(v),'#e2e9e7');
    ctx.fillText(tick(v),left-8,y(v)+4);
  }
  const count=width<480 ? 2 : 5;
  for(let j=0;j<=count;j++){
    const v=xs[0]+(xs.at(-1)-xs[0])*j/count;
    line(x(v),top,x(v),bottom,'#e7eeeb');
    ctx.textAlign=j===count?'right':'center';
    ctx.fillText(chart.log ? (10**v).toExponential(1) : tick(v),x(v),bottom+17);
  }
  ctx.fillText(xunit,right,12);
  line(left,y(0),right,y(0),'#c5d4d0');
  for (const s of lines) {
    ctx.beginPath(); ctx.strokeStyle=s.color; ctx.lineWidth=1.9; ctx.setLineDash(s.dashed?[5,3]:[]);
    let started=false;
    s.ys.forEach((v,i) => {
      if (!Number.isFinite(v)) { started=false; return; }
      if(started) ctx.lineTo(x(xs[i]),y(v)); else ctx.moveTo(x(xs[i]),y(v));
      started=true;
    });
    ctx.stroke();
  }
  ctx.setLineDash([]);
  const point = (a,b,r,color) => {
    ctx.beginPath(); ctx.arc(x(a),y(b),r,0,Math.PI*2);
    ctx.fillStyle=color; ctx.fill(); ctx.strokeStyle='white'; ctx.lineWidth=1; ctx.stroke();
  };

  const cursor=x(xs[selected]);
  line(cursor,top,cursor,bottom,'#99aba6');
  for (const s of lines) if(Number.isFinite(s.ys[selected])) point(xs[selected],s.ys[selected],3.5,s.color);
  for (const [a,b] of chart.markers || []) point(a,b,4.6,rust);
}

export function mountStudies(host) {
  let abort, active, chart, data, observer, mode;
  function clear() {
    abort?.abort(); observer?.disconnect();
    host.hidden=true; host.replaceChildren();
    data=chart=undefined;
  }
  async function show(jobId, model) {
    clear();
    const request = abort = new AbortController();
    host.hidden=false; host.textContent='计算转子特性…';
    try {
      const response = await fetchStudy('/api/jobs/'+encodeURIComponent(jobId)+'/studies',{signal:request.signal});
      const result = await response.json();
      if (request.signal.aborted) return;
      if(!response.ok || !result.shafts?.length) throw Error(result.error || '转子结果不完整');
      data=result;
      const bar=el('div'), select=el('select'), headline=el('strong'), caption=el('div');
      const plot=el('canvas'), details=el('details'), readout=el('output'), tools=el('div'), line=el('div');
      bar.className='study-bar'; tools.className='study-tools'; line.className='study-line';
      select.setAttribute('aria-label','查看轴系');
      data.shafts.forEach((shaft,i) => {
        const id=model.components?.[shaft.mesh_part]?.cad_part;
        select.add(new Option(({main_shaft:'主轴',high_pressure_shaft:'高压轴',intermediate_pressure_shaft:'中压轴'})[id] || '轴 '+(i+1),String(i)));
      });
      select.hidden=data.shafts.length<2;
      const buttons = plots.map((name,i) => {
        const b=el('button',name); b.type='button'; b.onclick=()=>change(i);
        bar.append(b);return b;
      });
      bar.append(select);
      const download=el('a','导出 CSV');
      download.hidden=!model.files?.studies_csv;
      if(!download.hidden) {download.href=model.files.studies_csv;download.download='rotor-studies.csv';}
      tools.append(headline,download);line.append(caption);
      plot.tabIndex=0;plot.setAttribute('role','img');
      details.append(el('summary','工况与假设'));
      for(const text of data.assumptions) details.append(el('p',text));
      host.replaceChildren(bar,tools,plot,readout,line,details);
      function draw() {
        if(!chart) return;
        render(plot,chart,active);
        const v=chart.xs[active];
        const label=chart.log ? (10**v).toExponential(2) : fmt(v);
        const values = mode===0 && v===0 ? chart.lines.filter(s=>s.label.endsWith(' 正'))
          .map(s=>s.label.split(' ')[0]+' 阶 '+fmt(s.ys[active])) : chart.lines.map(s=>s.label+' '+fmt(s.ys[active]));
        readout.textContent=label+' '+chart.xunit+'   ·   '+values.join('   /   ')+' '+chart.yunit;
      }
      function change(i) {
        mode=i;
        buttons.forEach((b,k)=>b.setAttribute('aria-pressed',String(k===i)));
        const shaft=data.shafts[Number(select.value)];
        chart=chartData(shaft,i);
        active=Number.isFinite(chart.selected)?nearest(chart.xs,chart.selected):Math.floor(chart.xs.length/2);
        headline.textContent=chart.info;
        caption.textContent=chart.legend+'  ·  '+fmt(shaft.mass_kg)+' kg';
        plot.setAttribute('aria-label',plots[i]+'，'+chart.info+'。左右键查看采样点');
        draw();
      }
      select.onchange=()=>change(mode);
      plot.onpointermove=e=>{
        const f=(e.clientX-plot.getBoundingClientRect().left-58)/(plot.clientWidth-78);
        active=nearest(chart.xs,chart.xs[0]+f*(chart.xs.at(-1)-chart.xs[0]));draw();
      };
      plot.onkeydown=e=>{
        if(!['ArrowLeft','ArrowRight'].includes(e.key))return;
        e.preventDefault();active=Math.min(chart.xs.length-1,Math.max(0,active+(e.key==='ArrowRight'?1:-1)));draw();
      };
      change(0);observer=new ResizeObserver(draw);observer.observe(plot);
    } catch(e) { if(!request.signal.aborted)host.textContent='转子特性未完成 · '+e.message; }
  }
  return {show,clear};
}
