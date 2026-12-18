const $ = id => document.getElementById(id);
const civilTurbofan = 'civil_turbofan';
let selectedFile, previewUrl, activeJob, startTime, timer, polling;
let isBusy = false;
let sketchSubmission = false;
let workspaceVersion = 0;
let displayModel = () => {};
import {loadPanel} from './load-path.js';
let clearViewer = () => {};
let pathView=()=>{};
const pathPanel=loadPanel((...args)=>pathView(...args));
let highlightModel = () => {}, isolateJoint = () => {};
let setTransientFrame = () => {}, setMotionModel = () => {}, playFault = () => {};
let partialJob, previewGLB, displayReady=false, lastSelectedInput;
import {mountFaults} from './faults.js';
const faults=mountFaults({
  onFrame:frame=>setTransientFrame(frame),
  onPlay:on=>playFault(on),
  onActivate:()=>{
    transientView?.stop();
    if (!$('restore-assembly').hidden) isolateJoint([]);
    if ($('viewport').classList.contains('axial-active')) $('view-exterior').click();
    if ($('explode').valueAsNumber) { $('explode').value=0; $('explode').oninput(); }
    $('motion-play').textContent='三维回放';
  },
  onRelease:()=>{
    setTransientFrame(null);
    $('motion-play').textContent=document.querySelector('.tv-play')?.textContent || '播放';
  }
});
let conceptRecipe;
import {axialViewer} from './axial-view.js';
import {bindSections,sectionKey,showSectionTip} from './section-palette.js';
import {rotorMotion} from './rotor-motion.js';
import {mountStudies} from './rotor-studies.js';
const studies = mountStudies($('rotor-studies'));
let transientView, transientModule, runupView, runupModule;
let machineInspector, machineInspectorModule, selectedParts = [];
let handProfileView, handProfileModule;

async function jsonFetch(url, options) {
  const response = await fetch(url, options);
  const value = await response.json();
  if (!response.ok) throw new Error(value.error || `HTTP ${response.status}`);
  return value;
}
function textList(id, items) {
  const root = $(id); root.replaceChildren();
  for (const text of items || []) { const li = document.createElement('li'); li.textContent = text; root.append(li); }
}
function status(message, state = '') {
  $('progress').hidden = false; $('progress').className = `progress ${state}`;
  $('progress-label').textContent = message;
}
function runningLabel(message = '') {
  if (/本机视觉/.test(message)) return '正在识别立体构型…';
  if (/有限元|模态/.test(message)) return '计算动力学…';
  if (/导出|构建|重建|生成概念装配/.test(message)) return '生成模型…';
  if (/草图|图像|识别|图片/.test(message)) return '读取草图…';
  return '建模中…';
}
function busy(value) {
  isBusy = value;
  $('refine-sketch').disabled=value;
  $('image').disabled = value; $('generate').disabled = value; $('rebuild').disabled = value; $('rebuild-concept').disabled = value;
  $('history').disabled = value;
  $('machine-family').disabled = value;
  $('create-machine').disabled = value;
  $('create-civil-turbofan').disabled = value;
  $('apply-machine').disabled = value;
  updateFamilyActions();
  if (value) {
    startTime = Date.now(); clearInterval(timer);
    timer = setInterval(() => { $('progress-time').textContent = `${Math.floor((Date.now() - startTime) / 1000)} 秒`; }, 1000);
  } else { clearInterval(timer); $('progress-time').textContent = ''; }
}
import {closeDrawing,showDrawing} from '/static/drawings.js';
function hideModelOutput() {
  faults.clear();partialJob=previewGLB=undefined;displayReady=false;
  $('refine-sketch').hidden=true;
  closeDrawing();
  pathPanel.clear();
  clearViewer();
  selectedParts = [];
  machineInspector?.clear();
  $('machine-inspector').hidden = true;
  $('parts-nav').hidden = true;
  handProfileView?.clear();
  $('hand-profile').hidden = true;
  $('profile-nav').hidden = true;
  studies.clear();
  $('shaft-scale').hidden = true;
  $('shaft-scale').querySelector('details').open = false;
  $('upgrade-rotor').hidden = true;
  transientView?.clear();
  runupView?.clear();
  $('transient-workspace').hidden = true;
  $('steady-sweep').open = false;
  $('steady-sweep').hidden = true;
  $('runup-workspace').hidden = true;
  conceptRecipe = undefined;
  $('result-nav').hidden = true;
  $('auto-fe').hidden = true;
  $('result').hidden = true;
  $('auto-fe-assumptions').open = false;
  $('build-details').open = false;
  $('extra-downloads').open = false;
  $('viewport').querySelector('.view-more').open = false;
  $('model-title').textContent = '三维视图';
  $('empty-view').hidden = false;
  $('viewport').classList.add('is-empty');
  $('view-error').hidden = true;
}
function resetWorkspace() {
  workspaceVersion += 1;
  clearTimeout(polling);
  activeJob = undefined;
  selectedFile = lastSelectedInput = undefined;
  sketchSubmission = false;
  if (previewUrl) URL.revokeObjectURL(previewUrl);
  previewUrl = undefined;
  $('image').value = '';
  $('machine-family').value = '';
  updateFamilyActions();
  $('sketch-preview').removeAttribute('src');
  $('sketch-preview').hidden = true;
  $('upload-label').hidden = false;
  $('generate').hidden = true;
  $('progress').hidden = true;
  $('history').value = '';
  hideModelOutput();
  $('fe-workspace').hidden = true;
  $('matrix-toggle').setAttribute('aria-expanded', 'false');
  dynamicsStatus('');
  busy(false);
}
function dynamicsStatus(text, state = '') {
  const message = $('auto-fe-status');
  message.textContent = text;
  message.hidden = !text;
  message.dataset.state = state;
  $('auto-fe-result').hidden = state !== 'complete';
}
function showMesh(model) {
  const preview = model.mesh_preview;
  const figure = $('auto-fe-preview'); figure.hidden = true;
  if (!preview?.points?.length || !preview.edges?.length) return;
  const canvas = $('auto-fe-mesh');
  const context = canvas.getContext('2d');
  if (!context) return;
  const shaft = model.model_type === 'shaft-beam';
  const projected = shaft ? preview.points.map((point, i) => [point[2], preview.point_parts?.[i] || 0])
    : preview.points.map(([x,y,z]) => [(x - z) * Math.sqrt(3) / 2, -y + (x + z) / 2]);
  const x = projected.map(point => point[0]), y = projected.map(point => point[1]);
  const left = Math.min(...x), right = Math.max(...x), top = Math.min(...y), bottom = Math.max(...y);
  const xScale = (canvas.width - 48) / (right - left);
  const yScale = (canvas.height - 48) / (bottom - top);
  const scale = shaft ? xScale : Math.min(xScale, yScale);
  if (!Number.isFinite(scale)) return;
  const points = projected.map(([px,py]) => [canvas.width / 2 + (px - (left + right) / 2) * scale,
    canvas.height / 2 + (py - (top + bottom) / 2) * (shaft ? Math.min(64, yScale) : scale)]);
  context.clearRect(0, 0, canvas.width, canvas.height);
  context.strokeStyle = '#568478'; context.lineWidth = 1.25; context.beginPath();
  for (const [i,j] of preview.edges) {
    context.moveTo(...points[i]); context.lineTo(...points[j]);
  }
  context.stroke();
  const supported = new Set(preview.support_nodes || []);
  for (const [i, [px,py]] of points.entries()) {
    context.beginPath(); context.arc(px, py, supported.has(i) ? 5 : 2, 0, 2 * Math.PI);
    context.fillStyle = supported.has(i) ? '#a86823' : '#285f50'; context.fill();
  }
  const legend = shaft ? '轴线按部件分行，保留轴向位置' : '实体网格等轴投影';
  canvas.setAttribute('aria-label', `${legend}，显示有限元节点和单元`);
  $('auto-fe-legend').textContent = supported.size ? `${legend} · 橙色为假定支承节点` : legend;
  figure.hidden = false;
}
function showDynamics(model) {
  if (!model) {
    dynamicsStatus('无动力学结果');
    return;
  }
  if (model.status !== 'complete') {
    dynamicsStatus(model.message || '当前装配未能生成概念有限元模型。', 'error');
    return;
  }
  const types = {'shaft-beam':'轴系梁单元', 'solid-hex8':'八节点实体单元'};
  const roles = model.rotor_parts;
  const scope = roles ? ' · 转动 ' + roles.included_count + ' 件 · 静止及支承 ' + roles.stationary_count + ' 件' + (roles.unresolved_count ? ' · ' + roles.unresolved_count + ' 件归属待核' : '') :
    (model.model_type === 'shaft-beam' ? ' · 旧版光轴模型' : ' · 静止工况');
  dynamicsStatus((types[model.model_type] || '有限元') + ' · 概念仿真' + scope, 'complete');
  const metrics = $('auto-fe-metrics'); metrics.replaceChildren();
  for (const [label, count] of [['节点', model.node_count], ['单元', model.element_count], ['自由度', model.dof_count]]) {
    const metric = document.createElement('div');
    const name = document.createElement('dt'); name.textContent = label;
    const value = document.createElement('dd'); value.textContent = count;
    metric.append(name, value); metrics.append(metric);
  }
  showMesh(model);
  const modes = $('auto-fe-modes'); modes.replaceChildren();
  if (model.modes_hz?.length) {
    const title = document.createElement('h4'); title.textContent = '弹性模态频率';
    const values = document.createElement('ol'); values.className = 'auto-fe-modes';
    const hz = new Intl.NumberFormat('zh-CN', {maximumSignificantDigits: 5});
    for (const frequency of model.modes_hz) {
      const item = document.createElement('li'); item.textContent = `${hz.format(frequency)} Hz`; values.append(item);
    }
    modes.append(title, values);
  }
  const downloads = $('auto-fe-files'); downloads.replaceChildren();
  const labels = {model_npz:'矩阵、网格与振型 NPZ', report_json:'建模报告 JSON', parts_json:'零件去向 JSON', studies_csv:'转子数据 CSV', studies_json:'转子特性 JSON'};
  for (const [key, href] of Object.entries(model.files || {})) {
    const link = document.createElement('a'); link.href = href; link.download = '';
    link.textContent = labels[key] || decodeURIComponent(href.split('/').at(-1)); downloads.append(link);
  }
  textList('auto-fe-notes', model.assumptions);
}
const familyLabels={fan_rotor:'风扇转子',spinner:'进气锥 / 轮毂',compressor_rotor:'压气机转子',compressor_stator:'压气机静子',
  combustor:'燃烧室',turbine_rotor:'涡轮转子',turbine_stator:'涡轮导向器',shaft:'轴系',bearing:'轴承 / 支承',
  core_casing:'核心机匣',outer_casing:'外机匣',bypass_duct:'外涵流道',inlet_lip:'进气唇口',exhaust_nozzle:'排气喷管',
  flange:'连接法兰',piping:'外部管路',strut:'框架支板',accessory:'附件',unknown:'待识别部件'};
const skillLabels={'aero-image-routing':'图像投影','aero-component-identification':'部件识别','aero-assembly-topology':'装配拓扑',
  'aero-meridional-layout':'轴向布局','aero-blade-and-annulus':'叶片与环道','aero-casing-and-services':'机匣与管路',
  'aero-occlusion-and-evidence':'遮挡与证据','aero-structure-fidelity':'结构完整性'};
function showStructure(result) {
  const graph=result.structure_graph, gate=result.structure_gate, coverage=result.geometry_coverage;
  $('structure-review').hidden=!graph;
  if (!graph) return;
  const missing=gate?.unverified_expected_families || [];
  const observed=graph.components.filter(c=>c.status==='observed').length;
  const inferred=graph.components.filter(c=>c.status==='inferred').length;
  const unresolved=graph.components.length-observed-inferred;
  $('structure-summary').textContent=`检查 ${graph.components.length} 类部件：${observed} 类可见建议、${inferred} 类推断、${unresolved} 类未知；${missing.length} 类关键结构仍待确认。当前为概念装配。`;
  $('structure-scale').textContent=coverage?.scale_status==='nominal-unscaled' ? '相对比例 · 实际尺寸待定' : '尺寸仍需图纸核实';
  $('active-skills').replaceChildren();
  for (const id of result.skill_ids || []) {const tag=document.createElement('span');tag.textContent=skillLabels[id] || id;$('active-skills').append(tag);}
  $('structure-reference').src=result.files.structure_input || '';
  $('reference-evidence').hidden=!result.files.structure_input;
  $('structure-parts').replaceChildren(); $('structure-boxes').replaceChildren();
  for (const component of graph.components) {
    const row=document.createElement('tr');row.tabIndex=0;row.title=component.evidence;
    const represented=coverage?.component_coverage?.find(item=>item.component_id===component.id);
    const range=component.count_range || [], unit={axial_rows:'排',circumferential_blades:'片 / 圈',instances:'个',unknown:''}[component.count_unit];
    const count=range.length ? `${range[0]===range[1]?range[0]:range.join('–')} ${unit}` : '未确定';
    const status={observed:'图中可见 · 待核对',inferred:'推断',unknown:'未知'}[component.status];
    for (const value of [familyLabels[component.family] || component.family,status,count,represented?.geometry_groups.length?'概念表示':'待核对 / 未生成']) {
      const cell=document.createElement('td');cell.textContent=value;row.append(cell);
    }
    const focus=()=>{
      $('structure-boxes').replaceChildren();
      const b=component.bbox || [];
      if (b.length===4) {
        const rect=document.createElementNS('http://www.w3.org/2000/svg','rect');
        for (const [key,value] of Object.entries({x:b[0]*1000,y:b[1]*1000,width:(b[2]-b[0])*1000,height:(b[3]-b[1])*1000})) rect.setAttribute(key,value);
        $('structure-boxes').append(rect);
      }
      highlightModel(represented?.geometry_groups || []);
    };
    const reset=()=>{$('structure-boxes').replaceChildren();highlightModel(selectedParts, true);};
    row.onmouseenter=focus;row.onfocus=focus;row.onmouseleave=reset;row.onblur=reset;
    $('structure-parts').append(row);
  }
  textList('structure-unknowns',[
    ...(graph.unknowns || []),...missing.map(f=>'仍待确认：'+(familyLabels[f] || f)),
    ...(coverage?.unrepresented_visible_components || []).map(id=>'尚未生成对应几何：'+id),
    '单张图无法确定全部遮挡结构、真实叶型、壁厚、配合和公差；增加 skills 不会自动训练或更新模型权重。'
  ]);
}
async function checkModel() {
  const notice = $('model-status');
  try {
    const model = await jsonFetch('/api/model');
    notice.textContent = model.vision ? '' : '本地视觉模型未就绪，仍可按轮廓建模。';
    notice.hidden = Boolean(model.vision);
  } catch (error) { notice.textContent = '仍可按轮廓建模。'; notice.title = error.message; notice.hidden = false; }
}
async function history() {
  const data = await jsonFetch('/api/jobs');
  const selected = $('history').value; $('history').replaceChildren(new Option('选择记录', ''));
  for (const job of data.jobs.filter(job => ['complete', 'queued', 'running'].includes(job.status))) {
    const name = new Date(job.created * 1000).toLocaleString('zh-CN', {dateStyle:'short', timeStyle:'medium'});
    $('history').add(new Option(job.status === 'complete' ? name : name + ' · 建模中', job.id));
  }
  if (selected) $('history').value = selected;
}
async function showResult(result, jobId, version) {
  showDrawing(result,jobId,diameter=>{
    if (!isBusy && activeJob===jobId) submit('/api/rebuild-radial',{parent_job:jobId,outer_diameter_mm:diameter});
  });
  $('result-nav').hidden = false;
  $('auto-fe').hidden = false;
  showDynamics(result.dynamics);
  pathPanel.show(result);
  faults.show(jobId,result.dynamics);
  if (lastSelectedInput===selectedFile && selectedFile && !/\.dxf$/i.test(selectedFile.name))
    $('refine-sketch').hidden=false;
  if (result.hand_profile) {
    handProfileModule ??= import('/static/hand-profile.js');
    handProfileModule.then(({mountHandProfile}) => {
      if (workspaceVersion !== version) return;
      handProfileView ??= mountHandProfile($('hand-profile'), {
        onRebuild: dimensions => {
          if (isBusy || !activeJob) return false;
          return submit('/api/rebuild-profile', {...dimensions, parent_job: activeJob});
        }
      });
      handProfileView.show(result);
      if (location.hash === '#hand-profile') $('hand-profile').scrollIntoView({block:'start'});
    }).catch(error => {
      if (workspaceVersion !== version) return;
      $('hand-profile').hidden = false;
      $('hand-profile').textContent = `二维草图加载失败。${error.message}`;
    });
    $('profile-nav').hidden = false;
  }
  if (result.files?.bom) {
    machineInspectorModule ??= import('/static/machine-inspector.js');
    machineInspectorModule.then(async ({mountMachineInspector}) => {
      if (workspaceVersion !== version) return;
      machineInspector ??= mountMachineInspector($('machine-inspector'), {
        onHighlight: (names, isolate = false) => {
          selectedParts = names;
          isolateJoint(isolate ? names : []);
          highlightModel(names, true);
        }
      });
      await machineInspector.show(result);
      if (workspaceVersion === version && location.hash === '#machine-inspector') {
        $('machine-inspector').scrollIntoView({block:'start'});
      }
    }).catch(error => {
      if (workspaceVersion !== version) return;
      $('machine-inspector').hidden = false;
      $('machine-inspector').textContent = `零件清单加载失败。${error.message}`;
    });
    $('parts-nav').hidden = false;
  }
  if (result.dynamics?.status === 'complete' && result.dynamics.model_type === 'shaft-beam') {
    const machine = result.machine;
    if (['disc_rotor','stepped_shaft'].includes(machine?.family)) {
      const box = $('shaft-scale'), length = machine.dimensions_mm.length;
      const basis = {'nominal-unscaled':'按比例估算 · 假定全长','specified-length':'已校准全长','dxf-units':'DXF 全长'};
      box.querySelector('span').textContent = (basis[machine.scale_status] || '全长')+' '+Number(length.toPrecision(7))+' mm';
      box.querySelector('details').hidden = machine.scale_status === 'dxf-units';
      $('shaft-length').value = length;
      box.hidden = false;
    }
    if(result.dynamics.analyses) {
      studies.show(jobId,result.dynamics);
    } else if (result.files.step && result.files.bom && result.files.glb) {
      $('upgrade-rotor').hidden = false;
    }
    transientModule ??= import('/static/transient.js');
    transientModule.then(async ({mountTransient}) => {
      if (workspaceVersion !== version) return;
      transientView ??= mountTransient($('transient-workspace'), {
        onFrame: frame => { if (!faults.active) setTransientFrame(frame); }, onClear: () => {if(!faults.active)setTransientFrame(null);}
      });
      await transientView.show(result.dynamics, {jobId});
      if (workspaceVersion === version && location.hash === '#transient-workspace') {
        $('transient-workspace').scrollIntoView({block:'start'});
      }
    }).catch(error => {
      if (workspaceVersion !== version) return;
      $('transient-workspace').hidden = false;
      $('transient-workspace').textContent = `启停仿真视图加载失败。${error.message}`;
    });
    $('steady-sweep').hidden = false;
    const fan = result.spec?.parts?.find(part => part.name === 'fan_rotor' &&
      ['profiled_blade_row', 'airfoil_blade_row', 'blade_row'].includes(part.operation))?.parameters;
    runupModule ??= import('/static/runup.js');
    runupModule.then(({mountRunup}) => {
      if (workspaceVersion !== version) return;
      runupView ??= mountRunup($('runup-workspace'));
      return runupView.show(result.dynamics, {jobId, fan:fan && {tip_radius_m:fan.tip_radius / 1000, blade_count:fan.count}});
    }).catch(error => {
      if (workspaceVersion !== version) return;
      $('runup-workspace').hidden = false;
      $('runup-workspace').textContent = `运行视图加载失败。${error.message}`;
    });
  }
  $('result').hidden = false;
  const kindTitles = {turbofan:'涡扇发动机', axial_compressor:'轴流压气机', axial_turbine:'轴流涡轮'};
  $('model-title').textContent = result.metrics?.source === 'reference-template'
    ? result.machine.family_label + ' · 示例'
    : result.workflow==='spatial_concept' ? '空间构型 · 概念件'
    : result.metrics?.depth_unresolved ? '轮廓草模 · 深度待确认'
    : result.metrics?.source==='local-volume-fit' ? (result.metrics.recovery.volume_mode==='cuboid'?'透视长方体':'手绘回转体')
    : result.workflow==='universal_sketch' ? '草图补形 · 概念件' : result.hand_profile ? '手绘零件' : result.machine?.family_label ||
    kindTitles[result.recipe?.model_kind || result.structure_graph?.engine_kind] || (result.spec?.name || '三维装配').replaceAll('_', ' ');
  $('interpretation').textContent = result.metrics?.interpretation || '根据已编辑的模型参数重新构建。';
  textList('features', result.metrics?.observed_features);
  $('spec-editor').value = JSON.stringify(result.spec, null, 2);
  conceptRecipe = result.recipe && ['length_mm','diameter_mm','compressor_stages','turbine_stages'].every(
    key => typeof result.recipe[key] === 'number' && Number.isFinite(result.recipe[key])) ? structuredClone(result.recipe) : undefined;
  $('concept-controls').hidden = !conceptRecipe;
  $('geometry-scope').textContent = conceptRecipe
    ? (result.measured_profile
      ? (result.profile_measurement?.status === 'accepted'
        ? '按原图测得的机匣轮廓与级位置构建；完整外观和内部剖视可在上方切换。'
        : '继承原图轮廓，按所设尺寸与级数重建；修改后的级位置在记录中说明。')
      : '轴向概念装配：保留图纸尺寸和级数，未测得的轮廓与内部采用概念规则。')
    : result.hand_profile
      ? '三维实体随二维轮廓和厚度生成。可以核对轮廓、下载 DXF 或修改尺寸。'
      : result.machine
      ? '专用旋转机械概念装配。可在零件清单中查看独立实体、图纸标注和自动补全尺寸。'
      : '参数化概念装配。可核对尺寸、孔和装配关系。';
  if (result.metrics?.source==='bilateral-row-fit') {
    $('geometry-scope').textContent='机匣轮廓和各排位置来自图像。直径暂取 1000 mm，长度按图像比例估算，内部零件为概念补全。';
  }
  if (result.workflow==='universal_sketch') {
    $('geometry-scope').textContent=result.metrics?.depth_unresolved || result.metrics?.source==='local-volume-fit'
      ? result.metrics.interpretation : '依据可见线条补形。厚度和内部凸起为估计，打开原图测量对照可核对。';
  }
  if(result.workflow==='spatial_concept')$('geometry-scope').textContent=result.metrics.interpretation;
  if (result.machine?.reference_view==='industrial_cutaway') {
    const counts=result.machine.counts;
    $('geometry-scope').textContent='概念补全 · 压气机 '+counts.compressor_stages+' 级，涡轮 '+counts.turbine_stages+' 级。尺寸与叶排数以参数来源为准。';
  }
  if (result.structure_graph) {
    $('geometry-scope').textContent = result.geometry_coverage?.structure_gate_axial_fallback
      ? '按剖面生成的轴向概念装配。部件识别和仍未确认的结构见下方。'
      : '发动机结构概念装配。部件识别与图像依据见下方。';
  }
  showStructure(result);
  const assumptions = conceptRecipe ? [
    ...(result.recipe.assumptions || []),
    '未标注的内部比例、叶片型面、导叶和配合采用概念规则；完整规则可下载。',
    `程序记录了 ${result.procedural_tool?.constraint_corrections?.length || 0} 项未测量参数的约束调整，尺寸和级数保留输入值。`
  ] : (result.spec?.assumptions?.length ? result.spec.assumptions : ['未提供额外尺寸假设。请核对草图尺寸与模型参数。']);
  textList('assumptions', assumptions);
  if (conceptRecipe) {
    $('concept-length').value = conceptRecipe.length_mm;
    $('concept-diameter').value = conceptRecipe.diameter_mm;
    $('concept-compressor').value = conceptRecipe.compressor_stages;
    $('concept-turbine').value = conceptRecipe.turbine_stages;
  }
  $('downloads').replaceChildren();
  const otherDownloads = $('downloads-more');
  otherDownloads.replaceChildren();
  const labels = {step:'STEP',glb:'GLB',stl:'STL',model_json:'参数 JSON',bom:'部件清单',report:'验证报告',
    semantic_recipe:'图纸参数',measured_profile:'轮廓测量',profile_overlay:'原图测量对照',axial_recipe:'展开配方',constraint_receipt:'补全与约束记录',receipt:'生成记录',
    structure_graph:'部件结构图',structure_gate:'未确认结构',structure_inference:'结构识别记录',geometry_coverage:'几何覆盖记录',
    machine_recipe:'草图识别配方',machine_report:'尺寸与装配校核'};
  for (const [key, label] of Object.entries(labels)) {
    if (!result.files[key]) continue;
    const a = document.createElement('a'); a.textContent = label; a.href = result.files[key];
    a.download = ''; (['step', 'glb', 'stl'].includes(key) ? $('downloads') : otherDownloads).append(a);
  }
  $('extra-downloads').hidden = !otherDownloads.childElementCount;
  if (displayReady && previewGLB===result.files.glb) {
    setMotionModel(result.dynamics,result.spec,result.machine);
  } else if (result.files.glb) {
    try { await displayModel(result.files.glb,result.structure_graph || {},result.dynamics,result.spec,result.machine); }
    catch (error) {
      if (workspaceVersion !== version) return;
      $('view-error').textContent = '预览加载失败：' + error.message + '。可下载 STEP 或 GLB 文件继续查看。';
      $('view-error').hidden = false;
    }
  }
}
async function loadJob(id) {
  resetWorkspace();
  const version = workspaceVersion;
  if (!id) return;
  activeJob = id;
  $('history').value = id;
  busy(true);
  await poll(id, version);
}
function jobFailed(message) {
  busy(false); status(message, 'failed');
  dynamicsStatus('建模任务未完成。' + message, 'error');
  $('generate').hidden = !(sketchSubmission && selectedFile);
}
async function poll(id, version) {
  if (workspaceVersion !== version) return;
  clearTimeout(polling);
  try {
    const job = await jsonFetch('/api/jobs/' + encodeURIComponent(id)+(partialJob===id?'?brief':''));
    if (workspaceVersion !== version) return;
    if (job.status === 'complete') {
      $('progress').hidden = true;
      await showResult(job.result, id, version);
      if (workspaceVersion !== version) return;
      busy(false);
      await history().then(() => { if (workspaceVersion === version) $('history').value = id; }).catch(console.error);
      return;
    }
    if (job.status === 'failed') { if(previewGLB)hideModelOutput();jobFailed(job.message); return; }
    const early=job.model_ready && job.result;
    if (early && partialJob!==id) {
      partialJob=id;
      $('result-nav').hidden=false;$('auto-fe').hidden=false;
      dynamicsStatus('有限元计算中，已可查看三维和选择出图。');
      showDrawing(early,id,diameter=>{
        if (!isBusy && activeJob===id) submit('/api/rebuild-radial',{parent_job:id,outer_diameter_mm:diameter});
      });
    }
    const glb=early?.files?.glb || job.preview?.glb;
    if (glb && previewGLB!==glb) {
      $('model-title').textContent=early?(early.machine?.family_label||'三维视图'):
        job.preview?.type==='assembly'?(job.preview.machine?.family_label||'装配预览')+' · 实体校验中':'轮廓预览 · 正在核对装配';
      previewGLB=glb;
      try {
        await displayModel(glb, early?.structure_graph || {},null,early?.spec || job.preview?.spec,early?.machine || job.preview?.machine);
        if (workspaceVersion!==version) return;
        displayReady=true;
      } catch { displayReady=false; }
    }
    if (workspaceVersion!==version) return;
    status(previewGLB && !partialJob ? (job.preview?.type==='assembly'?'校验装配与 STEP…':'核对装配…') : runningLabel(job.message));
    polling = setTimeout(() => poll(id, version), partialJob===id?550:330);
  } catch (error) { if (workspaceVersion === version) jobFailed(error.message); }
}
async function submit(url, payload, version = ++workspaceVersion) {
  if (workspaceVersion !== version) return;
  sketchSubmission = url === '/api/jobs';
  hideModelOutput();
  $('history').value = '';
  if (!isBusy) busy(true);
  status('建模中…');
  try {
    const job = await jsonFetch(url, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(payload)});
    if (workspaceVersion !== version) { history().catch(console.error); return; }
    activeJob = job.id; poll(job.id, version);
  } catch (error) { if (workspaceVersion === version) jobFailed(error.message); }
}
function selectFile(file) {
  if (!file) return false;
  selectedFile = undefined;
  $('generate').hidden = true;
  const dxf = /\.dxf$/i.test(file.name);
  if (file.size > 10 * 1024 * 1024 || (!dxf && !/^image\/(png|webp|jpeg|gif|bmp|tiff|svg\+xml)$/i.test(file.type) &&
     !/\.(png|jpe?g|webp|gif|bmp|tiff?|svg)$/i.test(file.name))) {
    status('请选择不超过 10 MB 的图片、SVG 或轴系 DXF。', 'failed'); return false;
  }
  selectedFile = file;
  if (previewUrl) URL.revokeObjectURL(previewUrl);
  if (dxf) {
    $('sketch-preview').hidden=true; $('upload-label').hidden=false;
    return true;
  }
  previewUrl = URL.createObjectURL(file);
  $('sketch-preview').src = previewUrl; $('sketch-preview').hidden = false; $('upload-label').hidden = true;
  return true;
}
$('image').addEventListener('change', () => {
  const file = $('image').files[0];
  $('image').value = '';
  if (!isBusy && selectFile(file)) submitSketch();
});
for (const eventName of ['dragenter','dragover']) $('dropzone').addEventListener(eventName, event => {
  event.preventDefault(); if (!isBusy) $('dropzone').classList.add('dragging');
});
$('dropzone').addEventListener('dragleave', () => $('dropzone').classList.remove('dragging'));
$('dropzone').addEventListener('drop', event => {
  event.preventDefault(); $('dropzone').classList.remove('dragging');
  if (!isBusy && selectFile(event.dataTransfer.files[0])) submitSketch();
});
for (const eventName of ['dragover','drop']) window.addEventListener(eventName, event => {
  if ([...event.dataTransfer.types].includes('Files')) event.preventDefault();
});
function updateFamilyActions() {
  const family=$('machine-family').value;
  const imageSelected=selectedFile && !/\.dxf$/i.test(selectedFile.name);
  $('create-machine').hidden=!family || Boolean(imageSelected);
  $('apply-machine').hidden=!family || !imageSelected;
}
async function loadFamilies() {
  const data=await jsonFetch('/api/machines');
  for (const [id,name] of Object.entries(data.families)) {
    $('machine-family').add(new Option(name,id));
  }
  $('create-civil-turbofan').hidden = !Object.hasOwn(data.families, civilTurbofan);
  $('family-chooser').hidden=false;
}
$('machine-family').addEventListener('change',updateFamilyActions);
function createMachine(family) {
  if (!family || isBusy) return;
  resetWorkspace();
  submit('/api/machines',{family});
}
$('create-machine').addEventListener('click',()=>createMachine($('machine-family').value));
$('create-civil-turbofan').addEventListener('click',()=>createMachine(civilTurbofan));
$('apply-machine').addEventListener('click',()=>submitSketch());
async function uploadBytes(file) {
  // SVG is rasterized in an isolated image document, never inserted into the page.
  if (/\.svg$/i.test(file.name) || file.type==='image/svg+xml') {
    const url=URL.createObjectURL(new Blob([file],{type:'image/svg+xml'}));
    try {
      const image=new Image();image.src=url;await image.decode();
      const w=image.naturalWidth,h=image.naturalHeight;
      if(!w||!h) throw Error('SVG 缺少有效图幅');
      const canvas=document.createElement('canvas'),scale=2048/Math.max(w,h);
      canvas.width=Math.max(16,Math.round(w*scale));canvas.height=Math.max(16,Math.round(h*scale));
      const c=canvas.getContext('2d');c.fillStyle='white';c.fillRect(0,0,canvas.width,canvas.height);
      c.drawImage(image,0,0,canvas.width,canvas.height);
      return canvas.toDataURL('image/png').split(',')[1];
    } finally {URL.revokeObjectURL(url);}
  }
  return new Promise((resolve,reject)=>{
    const reader=new FileReader();reader.onerror=()=>reject(new Error('无法读取草图文件。'));
    reader.onload=()=>resolve(String(reader.result).split(',')[1]);reader.readAsDataURL(file);
  });
}
$('refine-sketch').onclick=()=>submitSketch(true);
async function submitSketch(detailed=false) {
  if (!selectedFile || isBusy) return;
  const file = selectedFile;
  const version = ++workspaceVersion;
  sketchSubmission = true;
  $('generate').hidden = true;
  busy(true); status('读取草图…');
  try {
    const image_base64=await uploadBytes(file);
    lastSelectedInput=file;
    const dxf=/\.dxf$/i.test(file.name);
    const family=$('machine-family').value;
    await submit('/api/jobs', {image_base64, detailed, bare_shaft:$('bare-shaft').checked, workflow:dxf?'shaft_dxf':'auto', ...(!dxf && family ? {family} : {})}, version);
  } catch (error) { if (workspaceVersion === version) jobFailed(error.message); }
}
$('shaft-calibrate').addEventListener('submit', event=>{
  event.preventDefault();
  if (!isBusy && activeJob) submit('/api/rebuild-shaft',{parent_job:activeJob, length_mm:Number($('shaft-length').value)});
});
$('upgrade-rotor').onclick = () => {
  if (!isBusy && activeJob) submit('/api/reanalyze-rotor',{parent_job:activeJob});
};
window.addEventListener('paste', event=>{
  if (isBusy || event.target.closest?.('textarea,input,[contenteditable]')) return;
  const file = [...(event.clipboardData?.files || [])].find(x=>x.type.startsWith('image/'));
  if(file && selectFile(file)) { event.preventDefault(); submitSketch(); }
});
$('sketch-form').addEventListener('submit', event => { event.preventDefault(); submitSketch(); });
$('rebuild').addEventListener('click', async () => {
  try { await submit('/api/rebuild', {spec:JSON.parse($('spec-editor').value)}); }
  catch (error) { status('参数格式错误：' + error.message, 'failed'); }
});
$('concept-form').addEventListener('submit', async event => {
  event.preventDefault(); if (!conceptRecipe) return;
  const recipe = {...structuredClone(conceptRecipe),
    length_mm:Number($('concept-length').value), diameter_mm:Number($('concept-diameter').value),
    compressor_stages:Number($('concept-compressor').value), turbine_stages:Number($('concept-turbine').value)};
  recipe.assumptions = ['整体尺寸与级数由用户修改；未标注的内部比例继承父任务的概念估计，原始模型说明保存在父任务记录中。'];
  const parent_job = $('history').value || activeJob;
  await submit('/api/rebuild-concept', {recipe, ...(parent_job ? {parent_job} : {})});
});
$('history').addEventListener('change', () => loadJob($('history').value));
$('matrix-toggle').addEventListener('click', () => {
  const panel = $('fe-workspace');
  panel.hidden = !panel.hidden;
  $('matrix-toggle').setAttribute('aria-expanded', String(!panel.hidden));
  if (!panel.hidden) {
    const details = panel.querySelector('details');
    if (details) details.open = true;
    panel.scrollIntoView({block:'start'});
  }
});
$('clear-workspace').addEventListener('click', () => {
  resetWorkspace();
  const url = new URL(location.href);
  for(const key of ['job','path','fault','view','focus']) url.searchParams.delete(key);
  $('bare-shaft').checked=false;
  url.hash = '';
  window.history.replaceState(null, '', url);
  window.dispatchEvent(new Event('make3d:clear'));
  history().catch(console.error);
});

async function initViewer() {
  const THREE = await import('three');
  const {OrbitControls} = await import('/static/vendor/OrbitControls.js');
  const {GLTFLoader} = await import('/static/vendor/GLTFLoader.js');
  const {RoomEnvironment} = await import('/static/vendor/RoomEnvironment.js');
  const {mergeVertices,toCreasedNormals} = await import('/static/vendor/BufferGeometryUtils.js');
  const host = $('viewport');
  const renderer = new THREE.WebGLRenderer({antialias:true, alpha:false});
  renderer.setPixelRatio(Math.min(devicePixelRatio, 2)); renderer.setClearColor(0xe9edf1);
  renderer.localClippingEnabled = true; renderer.outputColorSpace = THREE.SRGBColorSpace;
  renderer.toneMapping = THREE.ACESFilmicToneMapping; renderer.toneMappingExposure = .82;
  host.prepend(renderer.domElement);
  const scene = new THREE.Scene();
  const perspective = new THREE.PerspectiveCamera(38, 1, 0.001, 1e8);
  const orthographic = new THREE.OrthographicCamera(-1,1,1,-1,.001,1e8);
  let camera = perspective, view = 'exterior', aspect = 1;
  const controls = new OrbitControls(camera, renderer.domElement); controls.enableDamping = true; controls.zoomToCursor = true;
  controls.enabled = false;
  const room = new RoomEnvironment(), pmrem = new THREE.PMREMGenerator(renderer);
  scene.environment = pmrem.fromScene(room,.04).texture; room.dispose(); pmrem.dispose();
  scene.environmentIntensity = .75;
  scene.add(new THREE.HemisphereLight(0xffffff,0x626d7e,.65));
  const key = new THREE.DirectionalLight(0xffffff,2); key.position.set(-2,4,3); scene.add(key);
  const fill = new THREE.DirectionalLight(0xdce7ff,.6); fill.position.set(3,1,-2); scene.add(fill);
  const grid = new THREE.GridHelper(2,16,0xc0c7d0,0xd8dee5); scene.add(grid);
  grid.visible = false;
  grid.material.transparent = true; grid.material.opacity = .3;
  let root, meshEntries = [], fitPoints = [], size = 1, center = new THREE.Vector3(), modelVersion = 0, inletDirection=-1, axialViewSign=1;
  let responseOverlay, lastResponseFrame, rotor, isolated = false, jointFocus = false, largeAssembly = false;
  let playing = false, modelSpec, industrialCut=false;
  playFault=on=>{
    rotor?.playback(on);invalidate();
    $('motion-play').textContent=on?'暂停':'三维回放';
  };
  $('motion-play').addEventListener('playback', e=>{
    if(faults.active) {
      if(e.detail) faults.release();
      else { $('motion-play').textContent=faults.playing?'暂停':'三维回放';return; }
    }
    playing = e.detail;
    if (playing && axial.active) changeView('exterior');
    rotor?.playback(playing); invalidate();
  });
  $('motion-play').onclick=()=> faults.active ? faults.toggle() : document.querySelector('.tv-play')?.click();
  let needsFrame = true;
  const invalidate = () => { needsFrame = true; };
  const axial = axialViewer(host,invalidate);
  controls.addEventListener('change', invalidate);
  renderer.domElement.addEventListener('webglcontextrestored', invalidate);
  const clips = [new THREE.Plane(new THREE.Vector3(0,-1,0),0), new THREE.Plane(new THREE.Vector3(0,0,-1),0)];
  const noClip = [], sideClip = [clips[1]];
  function paint(entry,colored) {
    for(const mat of [].concat(entry.mesh.material)) {
      if(mat.color) {
        if(colored) {
          if(!mat.sectionBase)mat.sectionBase=mat.color.clone();
          mat.color.set(entry.section.surface);
        } else if(mat.sectionBase) {
          mat.color.copy(mat.sectionBase);
          delete mat.sectionBase;
        }
      }
      if(mat.emissive) {
        mat.emissive.set(colored?entry.section.surface:entry.marked?0x195e76:0);
        mat.emissiveIntensity=colored?(entry.marked ? .36 : .09):.5;
      }
    }
  }
  // Test the same clipping planes as the renderer. Suppress picking during
  // orbit and playback, and only intersect once the pointer has settled.
  const shellRay=new THREE.Raycaster(), tip=$('section-part');
  let pickTimer;
  function cancelPick(){clearTimeout(pickTimer);tip.hidden=true;}
  renderer.domElement.addEventListener('pointerleave',cancelPick);
  controls.addEventListener('change',cancelPick);
  renderer.domElement.addEventListener('pointermove',e=>{
    if(!$('cutaway').checked || axial.active)return;
    cancelPick();
    if(e.buttons || playing || faults.playing)return;
    const {offsetX:x,offsetY:y}=e;
    pickTimer=setTimeout(()=>{
      if(!root || !$('cutaway').checked || axial.active || playing || faults.playing)return;
      const w=host.clientWidth,h=host.clientHeight;
      shellRay.setFromCamera({x:2*x/w-1,y:1-2*y/h},camera);
      let distance=Infinity,part;
      for(const e of meshEntries) {
        if(!e.mesh.visible)continue;
        for(const hit of shellRay.intersectObject(e.mesh,false)) {
          if(hit.distance>=distance)break;
          const mat=Array.isArray(e.mesh.material)?e.mesh.material[hit.face.materialIndex]:e.mesh.material;
          const planes=mat.clippingPlanes;
          if(planes?.length) {
            const behind=p=>p.distanceToPoint(hit.point)<0;
            if(mat.clipIntersection?planes.every(behind):planes.some(behind))continue;
          }
          part=e;distance=hit.distance;break;
        }
      }
      showSectionTip(tip,part,x,y,w);
    },80);
  });
  function paintAssembly() {
    cancelPick();
    const shellCut=$('cutaway').checked&&!axial.active;
    const key=$('cutaway-key');
    key.hidden=!shellCut;
    if(shellCut) key.replaceChildren(...sectionKey(meshEntries.filter(e=>e.mesh.visible)).map(f=>{
      const label=document.createElement('span');
      label.textContent=f.title;label.style.color=f.ink;label.style.borderColor=f.fill;
      return label;
    }));
    for(const e of meshEntries)paint(e,axial.active||shellCut);
    invalidate();
  }
  const applyCutaway = () => {
    paintAssembly();
    invalidate();
    const section = $('cutaway').checked, side = view === 'side';
    for (const entry of meshEntries) for (const mat of [].concat(entry.mesh.material)) {
      const planes = section && (entry.shell || isolated) ? (side ? sideClip : clips) : noClip;
      if(industrialCut && entry.shell) {
        // Use the opaque remaining wall in the physical cutaway, so the
        // opposite blade row does not bleed through the uncut casing.
        if(!mat.wallFinish)mat.wallFinish={opacity:mat.opacity,transparent:mat.transparent,depthWrite:mat.depthWrite};
        Object.assign(mat,section?{opacity:1,transparent:false,depthWrite:true}:mat.wallFinish);
      }
      if ((mat.clippingPlanes?.length || 0) !== planes.length || (planes.length && mat.clipIntersection === side)) {
        mat.needsUpdate = true;
      }
      mat.clippingPlanes = planes;
      mat.clipIntersection = !side;
      mat.clipShadows = true;
    }
  };
  const fitBox = bounds => {
    fitPoints = [];
    for (const x of [bounds.min.x,bounds.max.x]) for (const y of [bounds.min.y,bounds.max.y])
      for (const z of [bounds.min.z,bounds.max.z]) fitPoints.push(new THREE.Vector3(x,y,z));
  };
  const fit = () => {
    invalidate();
    if (!root) return;
    if (axial.active) { axial.fit(); return; }
    root.updateMatrixWorld(true); fitPoints = [];
    let bounds;
    if (largeAssembly) {
      bounds = new THREE.Box3();
      if (isolated) {
        for (const {mesh} of meshEntries) if (mesh.visible) bounds.expandByObject(mesh);
      } else {
        bounds.setFromObject(root);
      }
      fitBox(bounds);
    } else {
      for (const {mesh} of meshEntries) {
        if (!mesh.visible) continue;
        const vertices = mesh.geometry.getAttribute('position');
        const stride = Math.max(1,Math.floor(vertices.count/700));
        for (let i = 0; i < vertices.count; i += stride) {
          fitPoints.push(new THREE.Vector3().fromBufferAttribute(vertices,i).applyMatrix4(mesh.matrixWorld));
        }
      }
      bounds = isolated ? new THREE.Box3().setFromPoints(fitPoints) : new THREE.Box3().setFromObject(root);
    }
    if (isolated && jointFocus) {
      // Fit around the common envelope of the two seats. For a long tie rod
      // this shows the nut and its end of the rod, instead of the entire shaft.
      const boxes = meshEntries.filter(e=>e.mesh.visible).map(e=>new THREE.Box3().setFromObject(e.mesh));
      const land = boxes[0].clone().expandByScalar(size*1e-5).intersect(boxes[1]);
      const extent = land.getSize(new THREE.Vector3()).length();
      if (extent > 0 && extent < bounds.getSize(new THREE.Vector3()).length() * .55) {
        bounds = land.expandByScalar(extent*.31);
        fitBox(bounds);
      }
    }
    const target = bounds.getCenter(new THREE.Vector3());
    const span = bounds.getSize(new THREE.Vector3()).length();
    clips[0].constant = industrialCut && !isolated ? 0 : target.y; clips[1].constant = target.z;
    camera = ['side','front'].includes(view) ? orthographic : perspective;
    controls.object = camera;
    const direction = (view === 'side' ? new THREE.Vector3(0,0,1)
      : view === 'front' ? new THREE.Vector3(axialViewSign*inletDirection,0,0)
      : industrialCut && !isolated ? new THREE.Vector3(-.84,.40,1.92)
      : new THREE.Vector3(axialViewSign*inletDirection*(axialViewSign < 0 ? 3.6 : 1.35),.55,1.65)).normalize();
    const right = new THREE.Vector3().crossVectors(direction,camera.up).normalize();
    const up = new THREE.Vector3().crossVectors(right,direction).normalize();
    const tanY = Math.tan(THREE.MathUtils.degToRad(perspective.fov/2)), tanX = tanY*aspect;
    let distance = 0;
    let halfWidth = 0, halfHeight = 0;
    for (const worldPoint of fitPoints) {
      const point = worldPoint.clone().sub(target), depth = point.dot(direction);
      distance = Math.max(distance,Math.abs(point.dot(right))/tanX+depth,Math.abs(point.dot(up))/tanY+depth);
      halfWidth = Math.max(halfWidth,Math.abs(point.dot(right)));
      halfHeight = Math.max(halfHeight,Math.abs(point.dot(up)));
    }
    const half = Math.max(halfHeight,halfWidth/aspect)*1.16;
    orthographic.left = -half*aspect; orthographic.right = half*aspect;
    orthographic.top = half; orthographic.bottom = -half; orthographic.zoom = 1;
    camera.position.copy(target).addScaledVector(direction,distance*1.12);
    camera.near = Math.max(size / 5000, .0001); camera.far = size * 100; camera.updateProjectionMatrix();
    controls.target.copy(target); controls.minDistance = span * .002; controls.maxDistance = size * 12; controls.update();
  };
  // Filter actual GLB occurrences. No change to the geometry or solution.
  pathView = (kind,route,spec)=>{
    if(!root || !spec)return;
    const scope=new Set(route.groups);
    const visible=[];
    for(const e of meshEntries) {
      const k=e.section.key;
      const role=e.section.role;
      const match=kind==='all' || (kind==='rotor'?role==='rotating':
        kind==='fixed'?role==='stationary'||role==='rolling':kind==='path'?scope.has(k):k===kind);
      if(match) visible.push(e);
    }
    if(!visible.length){pathPanel.mark('all');return;}
    if(axial.active)changeView('exterior');
    if(playing)document.querySelector('.tv-play')?.click();
    faults.release();
    rotor?.reset();
    $('explode').value=0;
    const selected=new Set(visible);
    for(const e of meshEntries) {
      e.mesh.position.copy(e.position);
      e.mesh.visible=selected.has(e);
    }
    isolated=kind!=='all';jointFocus=false;
    $('restore-assembly').hidden=!isolated;
    if(responseOverlay)responseOverlay.group.visible=!isolated;
    highlightModel([],true);
    changeView(kind==='path'||kind==='fixed'?'section':'exterior');
    if(kind==='path')axial.focusPath(route);
    host.dataset.scope=kind;
    host.dataset.shown=String(visible.length);
    invalidate();
  };
  isolateJoint = names => {
    pathPanel.mark('all');
    host.dataset.scope='all';
    if (!root || (!isolated && !names.length)) return;
    if (axial.active) changeView('exterior');
    faults.release();
    const visible = meshEntries.filter(e => e.names.some(n => names.includes(n)));
    isolated = names.length === 2 && visible.length === 2;
    for (const e of meshEntries) e.mesh.visible = !isolated || visible.includes(e);
    jointFocus = isolated;
    $('restore-assembly').hidden = !isolated;
    grid.visible = !isolated;
    if (responseOverlay) responseOverlay.group.visible = !isolated;
    if (isolated) {
      $('explode').value = 0;
      $('explode').oninput();
      rotor?.reset();
      $('view-exterior').click();
      host.scrollIntoView({block:'center'});
    } else {
      if (lastResponseFrame) setTransientFrame(lastResponseFrame);
      applyCutaway(); fit();
    }
    invalidate();
  };
  $('restore-assembly').onclick = () => isolateJoint([]);
  $('fit').onclick = () => { jointFocus = false; fit(); };
  const presets = ['exterior','section','half','side','front'];
  function markPreset(preset) {
    view = preset;
    for (const name of presets) $('view-'+name).setAttribute('aria-pressed',String(name === view));
  }
  function changeView(preset) {
    if (!root) return;
    document.querySelector('.view-more').open = false;
    markPreset(preset);
    $('cutaway').checked=false;
    if (preset==='section' || preset==='half') {
      if (!axial.active) {
        faults.release();
        if (playing) document.querySelector('.tv-play')?.click();
        rotor?.playback(false); rotor?.reset();
        $('explode').value=0;
        for (const entry of meshEntries) entry.mesh.position.copy(entry.position);
        controls.enabled=false; grid.visible=false;
        scene.environmentIntensity = .46; renderer.toneMappingExposure = .73;
        if (responseOverlay) responseOverlay.group.visible=false;
        $('transient-view-legend').hidden=true;
      }
      axial.enter(preset==='section'?'full':'half',root,meshEntries,modelSpec,size);
      paintAssembly();
      return;
    }
    axial.leave(); controls.enabled=true; grid.visible=!isolated;
    scene.environmentIntensity = .75; renderer.toneMappingExposure = .82;
    if (lastResponseFrame) setTransientFrame(lastResponseFrame);
    applyCutaway(); fit();
  }
  $('cutaway').onchange = () => {
    if (axial.active) {changeView('exterior'); $('cutaway').checked=true;}
    applyCutaway();
  };
  for (const preset of presets) $('view-'+preset).onclick = () => changeView(preset);
  $('explode').oninput = () => {
    if (axial.active) changeView('exterior');
    invalidate();
    faults.release();
    const amount = Number($('explode').value) / 100;
    rotor?.reset();
    for (const entry of meshEntries) entry.mesh.position.copy(entry.position).addScaledVector(entry.direction, amount * size * .7);
    if (!amount && lastResponseFrame) setTransientFrame(lastResponseFrame);
  };
  const disposeModel = model => {
    const resources = new Set();
    scene.remove(model);
    model.traverse(obj => {
      if (!obj.isMesh) return;
      resources.add(obj.geometry);
      for (const material of [].concat(obj.material)) {
        resources.add(material);
        for (const value of Object.values(material)) if (value?.isTexture) resources.add(value);
      }
    });
    for (const resource of resources) resource.dispose();
  };
  function removeResponseOverlay() {
    $('transient-view-legend').hidden = true;
    if (!responseOverlay) return;
    root?.remove(responseOverlay.group);
    responseOverlay.group.traverse(object => {
      object.geometry?.dispose();
      object.material?.dispose();
    });
    responseOverlay = undefined;
  }
  function createResponseOverlay(frame) {
    const {nodes_m:nodes, mesh_parts:parts} = frame;
    const group = new THREE.Group();
    group.name = '仿真计算轴线';
    const groups = new Map();
    parts.forEach((part, index) => {
      if (!groups.has(part)) groups.set(part, []);
      groups.get(part).push(index);
    });
    const segments = [];
    for (const indices of groups.values()) {
      indices.sort((a,b) => nodes[a][2] - nodes[b][2]);
      const geometry = new THREE.BufferGeometry().setFromPoints(indices.map(i => new THREE.Vector3(...nodes[i])));
      const reference = new THREE.Line(geometry, new THREE.LineDashedMaterial({color:0x4d6069,
        dashSize:size / 45, gapSize:size / 75, depthTest:false}));
      reference.computeLineDistances(); reference.renderOrder = 98;
      const axis = new THREE.Line(geometry.clone(), new THREE.LineBasicMaterial({color:0x0097ad, depthTest:false}));
      axis.frustumCulled = false; axis.renderOrder = 99;
      group.add(reference, axis);
      segments.push({indices, positions:axis.geometry.getAttribute('position')});
    }
    const markers = new THREE.Points(new THREE.BufferGeometry().setFromPoints(nodes.map(node => new THREE.Vector3(...node))),
      new THREE.PointsMaterial({color:0x21d1e4, size:3, sizeAttenuation:false, depthTest:false}));
    markers.frustumCulled = false; markers.renderOrder = 100; group.add(markers);
    const probe = new THREE.Points(new THREE.BufferGeometry().setFromPoints([new THREE.Vector3()]),
      new THREE.PointsMaterial({color:0xf9a62d, size:8, sizeAttenuation:false, depthTest:false}));
    probe.frustumCulled = false; probe.renderOrder = 101; group.add(probe);
    const peak = Number(frame.max_deflection_um);
    const factor = Number.isFinite(peak) && peak > 0 ? Math.min(10000, Math.max(1, Math.round(size * .032 / (peak * 1e-6)))) : 1;
    root.add(group);
    return {group, nodes, factor, segments, probe, markers: markers.geometry.getAttribute('position')};
  }
  setTransientFrame = frame => {
    invalidate();
    lastResponseFrame = frame;
    if (!frame) { rotor?.reset(); removeResponseOverlay(); return; }
    if (axial.active) return;
    if (!root || !Array.isArray(frame.nodes_m) || !frame.nodes_m.length) return;
    if (responseOverlay?.nodes !== frame.nodes_m) {
      removeResponseOverlay();
      responseOverlay = createResponseOverlay(frame);
    }
    const {nodes, factor, segments, markers, probe} = responseOverlay;
    const scale = factor * 1e-6;
    responseOverlay.group.visible = !isolated && !(industrialCut && frame.time_s===0 && !playing && !frame.fault);
    if (!isolated && !$('explode').valueAsNumber) rotor?.apply(frame,scale);
    const write = (buffer, target, source) => {
      const [x,y,z] = nodes[source];
      buffer.setXYZ(target, x + frame.x_um[source] * scale, y + frame.y_um[source] * scale, z);
    };
    for (const {indices, positions} of segments) {
      indices.forEach((source, target) => write(positions,target,source));
      positions.needsUpdate = true;
    }
    nodes.forEach((_, index) => write(markers, index, index));
    markers.needsUpdate = true;
    const selected = frame.node_ids?.indexOf(frame.probe_node) ?? -1;
    probe.visible = selected >= 0;
    if (probe.visible) {
      const position = probe.geometry.getAttribute('position');
      write(position, 0, selected);
      position.needsUpdate = true;
    }
    const probeLabel = frame.fault ? ' · '+frame.fault+' · 慢放' : rotor ? ' · 转动 1/100 速' : '';
    $('transient-view-caption').textContent = `计算轴线 ×${factor.toLocaleString('zh-CN')} · ${frame.time_s.toFixed(3)} s · ${Math.round(frame.rpm)} rpm${probeLabel}`;
    $('transient-view-legend').hidden = industrialCut && frame.time_s===0 && !playing && !frame.fault;
  };
  setMotionModel=(dynamics,spec,machine)=>{
    bindSections(meshEntries,spec,dynamics,machine);
    paintAssembly();
    if(axial.active)axial.refresh();
    rotor?.dispose();
    rotor=rotorMotion(THREE,meshEntries,dynamics,spec);
    if(lastResponseFrame && !axial.active)setTransientFrame(lastResponseFrame);
    invalidate();
  };
  clearViewer = () => {
    delete host.dataset.scope;delete host.dataset.shown;
    cancelPick();$('cutaway-key').hidden=true;
    axial.reset(); markPreset('exterior'); modelSpec=undefined;
    modelVersion += 1;
    setTransientFrame(null);
    rotor?.dispose();
    if (root) disposeModel(root);
    root = undefined; rotor=undefined; isolated=false; $('restore-assembly').hidden = true;
    largeAssembly=false;
    meshEntries = []; fitPoints = [];
    grid.visible = false; controls.enabled = false;
    $('explode').value = 0; $('cutaway').checked = false;
  };
  displayModel = async (url,reference={},dynamics,spec,machine) => {
    const version = ++modelVersion; $('view-error').hidden = true;
    const gltf = await new GLTFLoader().loadAsync(url);
    if (version !== modelVersion) { disposeModel(gltf.scene); return; }
    const prior=root ? {view, angle:$('section-angle').value, screen:host.classList.contains('axial-screen')} : null;
    axial.reset(); markPreset('exterior'); modelSpec=spec;
    industrialCut=machine?.reference_view==='industrial_cutaway';
    scene.environmentIntensity = .75; renderer.toneMappingExposure = .82;
    if (root) { removeResponseOverlay(); rotor?.dispose(); disposeModel(root); }
    isolated=false; $('restore-assembly').hidden = true;
    root = gltf.scene;
    let meshCount = 0;
    root.traverse(obj => { if (obj.isMesh) meshCount++; });
    largeAssembly = meshCount >= 500;
    // CAD coordinates have a longitudinal Z axis; show this axis horizontally in the workspace.
    axialViewSign=['radial_impeller','flange_disk','spur_gear'].includes(spec?.name) ? -1 : 1;
    inletDirection=reference.intake_side==='right'?1:-1;
    root.rotation.y = inletDirection===1?-Math.PI/2:Math.PI/2;
    scene.add(root); root.updateMatrixWorld(true);
    const box = new THREE.Box3().setFromObject(root); center = box.getCenter(new THREE.Vector3());
    size = box.getSize(new THREE.Vector3()).length(); if (!(size > 0)) throw new Error('模型没有可预览的几何实体。');
    clips[0].constant = center.y; clips[1].constant = center.z;
    meshEntries = []; fitPoints = [];
    root.traverse(obj => {
      if (!obj.isMesh) return;
      const worldCenter = new THREE.Box3().setFromObject(obj).getCenter(new THREE.Vector3());
      const direction = worldCenter.sub(center);
      if (direction.lengthSq() < 1e-15) direction.set(1,0,0);
      direction.normalize();
      // Convert world direction to the local frame without including parent translation.
      const worldRotation = obj.parent.getWorldQuaternion(new THREE.Quaternion()).invert();
      direction.applyQuaternion(worldRotation);
      const names = [];
      let ancestor = obj;
      while (ancestor && ancestor !== root) { names.push(ancestor.name); ancestor = ancestor.parent; }
      const hierarchyName = names.join(' ');
      const shell = /casing|_case|outer_shell|_shell|housing|volute|stator_frame|cowl|nacelle|duct|liner|inlet_lip|combustor_outer|combustor_inner|combustor_dome|nozzle_outer|bypass_nozzle|cover|_scroll|crossflow_guide|cylinder_\d\d|joint_\d\d|_chest|exhaust_hood|bellmouth|compressor_neck|exhaust_neck/i.test(hierarchyName);
      // Weld triangulation duplicates before averaging render normals; CAD files retain their exact faces.
      if (largeAssembly) {
        if (!obj.geometry.hasAttribute('normal')) obj.geometry.computeVertexNormals();
      } else if (/shaft|disk|disc|_hub|_inner_race|_outer_race|rollers|flange|bolt|nut|bush|coupling_pin|washer|stud|collar|sleeve|clamp|_key|pedestal|_spoke/i.test(hierarchyName)) {
        const oldGeometry = obj.geometry;
        obj.geometry=toCreasedNormals(oldGeometry,Math.PI/5);
        if (obj.geometry!==oldGeometry) oldGeometry.dispose();
      } else if (shell || /spinner|centerbody|drum|blade|rotor|stator/i.test(hierarchyName)) {
        const oldGeometry = obj.geometry;
        const smooth = oldGeometry.clone(); smooth.deleteAttribute('normal');
        obj.geometry = mergeVertices(smooth,1e-6); obj.geometry.computeVertexNormals();
        smooth.dispose(); oldGeometry.dispose();
      }
      // Preserve single-material meshes: an array with no geometry groups
      // makes three.js render no triangles for ordinary GLB primitives.
      obj.material=Array.isArray(obj.material) ? obj.material.map(material=>material.clone()) : obj.material.clone();
      meshEntries.push({mesh:obj,position:obj.position.clone(),direction,shell,names,fullName:hierarchyName});
      for (const material of [].concat(obj.material)) {
        material.side = THREE.DoubleSide; material.envMapIntensity = .9;
        // GLTFLoader marks exports without NORMAL as flat; use the normals computed above.
        if (obj.geometry.hasAttribute('normal')) { material.flatShading = false; material.needsUpdate = true; }
      }
    });
    bindSections(meshEntries,spec,dynamics,machine);
    rotor = rotorMotion(THREE,meshEntries,dynamics,spec);
    grid.scale.setScalar(size); grid.position.copy(center); grid.position.y = box.min.y - size * .02;
    grid.visible = true; controls.enabled = true;
    $('explode').value = 0; $('cutaway').checked = industrialCut;
    host.classList.remove('is-empty');
    $('empty-view').hidden = true; applyCutaway(); fit();
    highlightModel(selectedParts, true);
    if (lastResponseFrame) setTransientFrame(lastResponseFrame);
    if (prior) {
      if(prior.screen) $('section-screen').click();
      if(prior.view!=='exterior') changeView(prior.view);
      if(axial.active && Number(prior.angle)) {
        $('section-angle').value=prior.angle;
        $('section-angle').dispatchEvent(new Event('change'));
      }
    }
  };
  const resize = () => { const width = host.clientWidth, height = host.clientHeight; renderer.setSize(width,height); aspect = width/height; perspective.aspect = aspect; perspective.updateProjectionMatrix(); if (axial.active) axial.resize(); else fit(); };
  new ResizeObserver(resize).observe(host); resize();
  camera.position.set(2,1.5,2);
  // Dense multi-stage GLBs should not render continuously at idle.
  renderer.setAnimationLoop(() => {
    if (!axial.active) controls.update();
    if (needsFrame) { needsFrame=false; renderer.render(scene,axial.active ? axial.camera : camera); }
  });
  highlightModel = (names, exact = false) => {
    invalidate();
    const selected = new Set(names);
    for (const entry of meshEntries) {
      const active = exact ? entry.names.some(name => selected.has(name)) : names.some(name => entry.fullName.includes(name));
      entry.marked=active;
      paint(entry,axial.active||$('cutaway').checked);
    }
    if (axial.active) axial.draw();
  };
  // Explicit redraw also permits a reliable local preview capture in a background tab.
  window.make3dPreview = {capturePng: () => {
    if (axial.active) {renderer.render(scene,axial.camera);return axial.capture(renderer.domElement);}
    controls.update(); renderer.render(scene,camera); return renderer.domElement.toDataURL('image/png');
  }};
}

try { await initViewer(); }
catch (error) { $('view-error').textContent = '三维预览无法启动：' + error.message + '。仍可生成和下载 CAD 文件。'; $('view-error').hidden = false; }
checkModel();
await Promise.all([loadFamilies().catch(console.warn),history().catch(error => status(error.message, 'failed'))]);
const requestedJob = new URLSearchParams(location.search).get('job');
if (requestedJob && !isBusy && !activeJob && [...$('history').options].some(option => option.value === requestedJob)) {
  await loadJob(requestedJob);
  // Bookmarks target an existing model only. Opening the studio without a
  // job still starts with an empty viewport.
  const request = new URLSearchParams(location.search), type = request.get('view');
  const preset = request.get('fault');
  if ($('history').value===requestedJob && !$('load-panel').hidden && request.has('path')) {
    const slot=Number(request.get('path'));
    if(Number.isInteger(slot) && slot>=0 && slot<$('path-station').options.length) pathPanel.choose(slot);
  }
  if ($('history').value===requestedJob && !$('fault-nav').hidden &&
      ['unbalance','misalignment','support','rub'].includes(preset)) {
    $('fault-kind').value=preset;
    $('fault-nav').click();
  }
  if ($('history').value===requestedJob && ['full','half'].includes(type) &&
      !$('viewport').classList.contains('is-empty')) {
    $(type==='full'?'view-section':'view-half').click();
    const target = request.get('focus');
    if (target) {
      const select = $('section-detail');
      const option = [...select.options].find(o=>o.title===target);
      if (option) {select.value=option.value;select.dispatchEvent(new Event('change'));}
    }
  }
}
