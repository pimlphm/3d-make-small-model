const host=document.getElementById('fe-workspace');
host.innerHTML=`<details class="fe-panel"><summary>已审核矩阵与自定义响应</summary><div class="fe-content">
<p class="fe-boundary">此工具接收另行审核的 M/K/C/G 矩阵与 SI 自由度映射。请在来源中记录实际尺度、材料和支承的依据。</p>
<div class="fe-grid"><section class="fe-card" id="fe-input-section"><h3>工程输入与来源</h3>
<form id="fe-import-form"><label>矩阵 NPZ（已消除代数约束，最多 512 DOF / 16 MiB）<input id="fe-file" type="file" accept=".npz" required></label>
<label>矩阵来源与审核依据<textarea id="fe-source" rows="2" minlength="3" maxlength="500" required placeholder="说明真实尺度、材料、支承及 DOF 映射的审核记录。"></textarea></label>
<label>自由度单位<select id="fe-units" required><option value="">请选择已审核的单位映射</option><option value="translation">平动：m；载荷 N</option><option value="rotation">转动：rad；载荷 N·m</option><option value="mixed">混合自由度：按原 DOF 表分别核对</option></select></label>
<label><input id="fe-reviewed" type="checkbox" required>我确认导入的是已审核矩阵，来源与 DOF 顺序明确。</label><label><input id="fe-si" type="checkbox" required>矩阵及载荷采用一致的 SI 单位。</label>
<div class="fe-button-row"><button id="fe-import" type="submit">导入并检查格式</button><button id="fe-demo" type="button">载入独立 2 DOF 验证例</button></div></form>
<p class="fe-status-help">验证例只演示矩阵数值响应，来源与当前三维模型无关。</p></section>
<section class="fe-card" id="fe-analysis-section"><h3>工况、激励与观测</h3><form id="fe-solve-form">
<label>选用矩阵<select id="fe-model" required><option value="">请先导入矩阵</option></select></label><p id="fe-model-detail" class="fe-source-detail"></p>
<div class="fe-inline"><label>带符号转速 / rpm<input id="fe-rpm" value="0" required placeholder="0 或 R1=3000,R2=-5000"></label><label>余弦载荷幅值 / N 或 N·m<input id="fe-amplitude" type="number" step="any" value="1" required></label>
<label>载荷频率 / Hz<input id="fe-frequency" type="number" min="0" max="100000" step="any" value="2" required></label><label>仿真时长 / s<input id="fe-duration" type="number" min="0.000001" max="3600" step="any" value="1" required></label>
<label>施加载荷 DOF（从 0 开始）<input id="fe-load-dof" type="number" min="0" step="1" value="0" required></label><label>观测 DOF（从 0 开始）<input id="fe-observe-dof" type="number" min="0" step="1" value="0" required></label>
<label>均匀输出点数<input id="fe-points" type="number" min="2" max="20001" step="1" value="2001" required></label><label>求解方法<select id="fe-method"><option value="newmark">Newmark-β · Python / SciPy</option><option value="auto">矩阵指数传播 · 最多 128 DOF</option></select></label></div>
<p class="fe-solve-label">零初位移、零初速度。输入 Hz 与 rpm 分别换算为 rad/s；激励频率不自动等于转频。</p><button id="fe-solve" class="fe-main-button" type="submit" disabled>计算矩阵响应</button></form></section></div>
<div id="fe-message" class="fe-message" role="status" aria-live="polite">选择已审核矩阵，或载入独立验证例。</div>
<div class="fe-history"><label for="fe-history">响应记录</label><select id="fe-history"><option value="">选择已完成的响应</option></select></div>
<section id="fe-output-section" class="fe-output" hidden><h3>响应与数值证据</h3><div id="fe-metrics" class="fe-metrics"></div><p id="fe-assessment" class="fe-assessment"></p><div id="fe-charts" class="fe-charts"></div><div id="fe-downloads" class="fe-links"></div><ul id="fe-notes" class="fe-notes"></ul></section>
</div></details>`;
const $=id=>document.getElementById(id);let models=[],activeJob,pollTimer,startTime,responseVersion=0;
async function api(url,payload){const response=await fetch(url,payload===undefined?undefined:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});const value=await response.json();if(!response.ok)throw Error(value.error||`HTTP ${response.status}`);return value;}
function message(text,state=''){ $('fe-message').textContent=text;$('fe-message').className='fe-message '+state; }
function busy(value){$('fe-solve').disabled=value||!$('fe-model').value;$('fe-import').disabled=value;$('fe-demo').disabled=value;}
function showModel(){const model=models.find(m=>m.id===$('fe-model').value);$('fe-solve').disabled=!model;if(!model){$('fe-model-detail').textContent='';return;}$('fe-model-detail').textContent=`${model.source_description}\n${model.inspection.dof_count} DOF · SHA-256 ${model.inspection.source_sha256.slice(0,16)}… · 数值预检将在求解时执行`;$('fe-load-dof').max=$('fe-observe-dof').max=model.inspection.dof_count-1;}
async function reloadModels(selected){const data=await api('/api/fe/models');models=data.models;const current=selected ?? $('fe-model').value;$('fe-model').replaceChildren(new Option('请选择矩阵',''));for(const model of models)$('fe-model').add(new Option(`${model.source_filename} · ${model.inspection.dof_count} DOF`,model.id));if(current)$('fe-model').value=current;showModel();}
async function reloadJobs(){const data=await api('/api/fe/jobs');const selected=$('fe-history').value;$('fe-history').replaceChildren(new Option('选择已完成的响应',''));for(const job of data.jobs.filter(j=>j.status==='complete'))$('fe-history').add(new Option(new Date(job.created*1000).toLocaleString('zh-CN'),job.id));if(selected)$('fe-history').value=selected;}
function svgChart(title,x,y,color,unit){const valid=Array.isArray(x)&&Array.isArray(y)&&x.length===y.length&&x.length>1&&[...x,...y].every(Number.isFinite);if(!valid)throw Error('响应曲线数据不完整。');const ns='http://www.w3.org/2000/svg',fig=document.createElement('figure'),caption=document.createElement('figcaption');fig.className='fe-chart';caption.textContent=title+' · '+unit;fig.append(caption);const svg=document.createElementNS(ns,'svg');svg.setAttribute('viewBox','0 0 560 200');svg.setAttribute('role','img');svg.setAttribute('aria-label',title);const xmin=x[0],xmax=x.at(-1);let ymin=Math.min(...y),ymax=Math.max(...y);const pad=(ymax-ymin)*.07||Math.max(Math.abs(ymax)*.1,1e-15);ymin-=pad;ymax+=pad;const px=v=>70+(v-xmin)/(xmax-xmin)*470,py=v=>168-(v-ymin)/(ymax-ymin)*145;function text(tx,ty,value,anchor='start'){const e=document.createElementNS(ns,'text');e.setAttribute('x',tx);e.setAttribute('y',ty);e.setAttribute('font-size','10');e.setAttribute('fill','#718478');e.setAttribute('text-anchor',anchor);e.textContent=value;svg.append(e);}for(let i=0;i<4;i++){const yy=23+i*145/3,line=document.createElementNS(ns,'line');for(const[k,v]of Object.entries({x1:70,x2:540,y1:yy,y2:yy,stroke:'#e5ece5'}))line.setAttribute(k,v);svg.append(line);text(63,yy+3,(ymax-i*(ymax-ymin)/3).toExponential(2),'end');}const curve=document.createElementNS(ns,'polyline');for(const[k,v]of Object.entries({points:x.map((xx,i)=>`${px(xx).toFixed(2)},${py(y[i]).toFixed(2)}`).join(' '),fill:'none',stroke:color,'stroke-width':1.4}))curve.setAttribute(k,v);svg.append(curve);text(70,189,xmin.toFixed(3));text(540,189,xmax.toFixed(3)+' s','end');fig.append(svg);return fig;}
function showResult(result){const s=result.summary,c=result.chart;$('fe-output-section').hidden=false;$('fe-metrics').replaceChildren();for(const value of [`${s.dof_count} DOF`,s.method,`最大平衡残差 ${s.residual_max.toExponential(3)}`,`求解 ${s.solve_s.toFixed(4)} s`]){const span=document.createElement('span');span.textContent=value;$('fe-metrics').append(span);}$('fe-assessment').textContent=`${s.numerical_pass?'数值残差门通过':'数值残差门未通过'}；物理验证与工程验收尚未完成。分析来源：${s.source_description}`;const u=s.dof_units==='translation'?['m','m/s','m/s²']:s.dof_units==='rotation'?['rad','rad/s','rad/s²']:['广义位移（核对 DOF 表）','广义速度','广义加速度'];$('fe-charts').replaceChildren(svgChart(`DOF ${c.observe_dof} 位移`,c.t,c.q,'#2a7259',u[0]),svgChart('速度',c.t,c.v,'#b27a31',u[1]),svgChart('加速度',c.t,c.a,'#5377a0',u[2]),svgChart('归一化全阶平衡残差',c.t,c.residual,'#8c659d','无量纲'));$('fe-downloads').replaceChildren();for(const[key,label]of Object.entries({response_npz:'全自由度响应 NPZ',selected_csv:'观测 DOF CSV',summary_json:'工况与数值检查 JSON',report_md:'完整报告',chart_json:'预览数据'})){if(!result.files[key])continue;const a=document.createElement('a');a.textContent=label;a.href=result.files[key];a.download='';$('fe-downloads').append(a);}$('fe-notes').replaceChildren();for(const note of [...s.warnings,s.residual_scope,'本结果来自导入矩阵，未建立当前概念 STEP → 节点/DOF → 矩阵的来源贯通。']){const li=document.createElement('li');li.textContent=note;$('fe-notes').append(li);}}
async function poll(){
  clearTimeout(pollTimer);
  const id=activeJob, version=responseVersion;
  try{
    const job=await api('/api/fe/jobs/'+id);
    if(version!==responseVersion)return;
    message(job.message+(job.status==='running'?`\n已运行 ${Math.floor((Date.now()-startTime)/1000)} 秒`:''),job.status==='running'?'running':'');
    if(job.status==='complete'){
      showResult(job.result);busy(false);await reloadJobs();
      if(version===responseVersion)$('fe-history').value=id;
      return;
    }
    if(job.status==='failed'){busy(false);message(job.message,'error');return;}
    pollTimer=setTimeout(poll,1500);
  }catch(error){if(version===responseVersion){busy(false);message(error.message,'error');}}
}
$('fe-model').onchange=showModel;
$('fe-import-form').onsubmit=async event=>{event.preventDefault();busy(true);message('正在检查矩阵压缩包、数据类型与维数…','running');try{const file=$('fe-file').files[0];if(!file||file.size>16*1024*1024||!file.name.toLowerCase().endsWith('.npz'))throw Error('请选择不超过 16 MiB 的 NPZ 矩阵文件。');const encoded=await new Promise((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(String(reader.result).split(',')[1]);reader.onerror=()=>reject(Error('无法读取矩阵文件。'));reader.readAsDataURL(file);});const model=await api('/api/fe/models',{matrix_base64:encoded,filename:file.name,source_description:$('fe-source').value,dof_units:$('fe-units').value,reviewed:$('fe-reviewed').checked,si_units_confirmed:$('fe-si').checked});await reloadModels(model.id);message(`已导入 ${model.inspection.dof_count} DOF 矩阵。格式检查通过；M 对称正定、G 反对称与有限值将在隔离求解进程中检查。`);}catch(error){message(error.message,'error');}finally{busy(false);}};
$('fe-demo').onclick=async()=>{busy(true);message('正在载入独立数值验证例…','running');try{const model=await api('/api/fe/demo',{});await reloadModels(model.id);message('已载入独立 2 DOF 验证例，可直接计算。它不是当前三维模型的矩阵。');}catch(error){message(error.message,'error');}finally{busy(false);}};
$('fe-solve-form').onsubmit=async event=>{event.preventDefault();const version=responseVersion;busy(true);message('正在提交矩阵与工况…','running');try{const job=await api('/api/fe/jobs',{model_id:$('fe-model').value,rpm:$('fe-rpm').value,amplitude:Number($('fe-amplitude').value),frequency_hz:Number($('fe-frequency').value),load_dof:Number($('fe-load-dof').value),observe_dof:Number($('fe-observe-dof').value),duration_s:Number($('fe-duration').value),points:Number($('fe-points').value),method:$('fe-method').value});if(version!==responseVersion)return;activeJob=job.id;startTime=Date.now();poll();}catch(error){if(version===responseVersion){busy(false);message(error.message,'error');}}};
$('fe-history').onchange=async()=>{const id=$('fe-history').value;if(!id)return;try{const job=await api('/api/fe/jobs/'+id);if($('fe-history').value===id&&job.result){showResult(job.result);message('已加载本地矩阵响应记录。');}}catch(error){if($('fe-history').value===id)message(error.message,'error');}};
window.addEventListener('make3d:clear',()=>{
  responseVersion+=1;clearTimeout(pollTimer);activeJob=undefined;
  host.querySelector('details').open=false;
  $('fe-import-form').reset();$('fe-solve-form').reset();$('fe-model').value='';$('fe-history').value='';
  $('fe-output-section').hidden=true;
  showModel();busy(false);message('选择已审核矩阵，或载入独立验证例。');
});
Promise.all([reloadModels(),reloadJobs()]).catch(error=>message('矩阵响应入口暂不可用：'+error.message,'error'));
