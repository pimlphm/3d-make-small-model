const $ = id => document.getElementById(id);
let selectedFile, previewUrl, activeJob, startTime, timer, polling, modelReady = false;
let displayModel = () => {};
let highlightModel = () => {};
let conceptRecipe;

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
function busy(value) {
  $('generate').disabled = value || !modelReady; $('rebuild').disabled = value; $('rebuild-concept').disabled = value;
  $('history').disabled = value;
  if (value) {
    startTime = Date.now(); clearInterval(timer);
    timer = setInterval(() => { $('progress-time').textContent = `已运行 ${Math.floor((Date.now() - startTime) / 1000)} 秒 · 任务正在本地执行`; }, 1000);
  } else { clearInterval(timer); $('progress-time').textContent = ''; }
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
    const reset=()=>{$('structure-boxes').replaceChildren();highlightModel([]);};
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
  try {
    const model = await jsonFetch('/api/model'); modelReady = !!model.vision;
    $('model-status').textContent = model.vision ? `${model.model} · 图片输入已就绪` : `${model.model} 尚未连接视觉投影器，无法读取草图。`;
    $('model-status').classList.toggle('error', !modelReady);
  } catch (error) { $('model-status').textContent = error.message; $('model-status').classList.add('error'); }
  $('generate').disabled = !modelReady;
}
async function history(selectLatest = false) {
  const data = await jsonFetch('/api/jobs');
  const selected = $('history').value; $('history').replaceChildren(new Option('选择已生成的模型', ''));
  for (const job of data.jobs.filter(job => job.status === 'complete')) {
    $('history').add(new Option(new Date(job.created * 1000).toLocaleString('zh-CN') + ' · ' + job.id.slice(0, 10), job.id));
  }
  if (selected) $('history').value = selected;
  if (selectLatest && data.jobs.length) {
    const complete = data.jobs.find(job => job.status === 'complete');
    if (complete) { $('history').value = complete.id; await loadJob(complete.id); }
  }
}
async function showResult(result) {
  $('result').hidden = false;
  $('model-title').textContent = (result.spec?.name || '三维装配').replaceAll('_', ' ');
  $('part-count').textContent = `${result.spec?.parts?.length || 0} 个参数化部件组`;
  $('part-count').hidden = false;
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
    : '通用草图试验结果：几何导出已通过，请核对尺寸、孔和装配关系。';
  if (result.structure_graph) $('geometry-scope').textContent='发动机结构概念装配：请结合原图部件、推断标记和遗漏清单核对。';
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
  const labels = {step:'STEP',glb:'GLB',stl:'STL',model_json:'参数 JSON',bom:'部件清单',report:'验证报告',
    semantic_recipe:'图纸参数',measured_profile:'轮廓测量',profile_overlay:'原图测量对照',axial_recipe:'展开配方',constraint_receipt:'补全与约束记录',receipt:'生成记录',
    structure_graph:'部件结构图',structure_gate:'未确认结构',structure_inference:'结构识别记录',geometry_coverage:'几何覆盖记录'};
  for (const [key, label] of Object.entries(labels)) {
    if (!result.files[key]) continue;
    const a = document.createElement('a'); a.textContent = label; a.href = result.files[key];
    a.download = ''; $('downloads').append(a);
  }
  if (result.files.glb) {
    try { await displayModel(result.files.glb,result.structure_graph || {}); }
    catch (error) { $('view-error').textContent = '预览加载失败：' + error.message + '。可下载 STEP 或 GLB 文件继续查看。'; $('view-error').hidden = false; }
  }
}
async function loadJob(id) {
  activeJob = id;
  const job = await jsonFetch('/api/jobs/' + encodeURIComponent(id));
  if (job.status === 'complete') { await showResult(job.result); return; }
  if (job.status === 'failed') { status(job.message, 'failed'); return; }
  activeJob = id; busy(true); poll();
}
async function poll() {
  clearTimeout(polling);
  try {
    const job = await jsonFetch('/api/jobs/' + encodeURIComponent(activeJob)); status(job.message);
    if (job.status === 'complete') { busy(false); status(job.message, 'done'); await showResult(job.result); await history(); $('history').value = activeJob; return; }
    if (job.status === 'failed') { busy(false); status(job.message, 'failed'); return; }
    polling = setTimeout(poll, 2000);
  } catch (error) { busy(false); status(error.message, 'failed'); }
}
async function submit(url, payload) {
  busy(true); status('正在提交本地建模任务');
  try {
    const job = await jsonFetch(url, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(payload)});
    activeJob = job.id; poll();
  } catch (error) { busy(false); status(error.message, 'failed'); }
}
function selectFile(file) {
  if (!file) return false;
  selectedFile = undefined;
  if (file.size > 10 * 1024 * 1024 || (file.type && !['image/png','image/jpeg'].includes(file.type))) {
    status('请选择小于 10 MB 的 PNG 或 JPG 图片。', 'failed'); return false;
  }
  selectedFile = file;
  if (previewUrl) URL.revokeObjectURL(previewUrl); previewUrl = URL.createObjectURL(file);
  $('sketch-preview').src = previewUrl; $('sketch-preview').hidden = false; $('upload-label').hidden = true;
  return true;
}
$('image').addEventListener('change', () => selectFile($('image').files[0]));
for (const eventName of ['dragenter','dragover']) $('dropzone').addEventListener(eventName, event => {
  event.preventDefault(); $('dropzone').classList.add('dragging');
});
$('dropzone').addEventListener('dragleave', () => $('dropzone').classList.remove('dragging'));
$('dropzone').addEventListener('drop', event => {
  event.preventDefault(); $('dropzone').classList.remove('dragging');
  if (!selectFile(event.dataTransfer.files[0])) return;
  const transfer = new DataTransfer(); transfer.items.add(selectedFile); $('image').files = transfer.files;
});
for (const eventName of ['dragover','drop']) window.addEventListener(eventName, event => {
  if ([...event.dataTransfer.types].includes('Files')) event.preventDefault();
});
$('sketch-form').addEventListener('submit', async event => {
  event.preventDefault(); if (!selectedFile) return;
  try {
    const image_base64 = await new Promise((resolve, reject) => {
      const reader = new FileReader(); reader.onerror = reject;
      reader.onload = () => resolve(String(reader.result).split(',')[1]); reader.readAsDataURL(selectedFile);
    });
    await submit('/api/jobs', {image_base64, prompt:$('prompt').value, workflow:$('workflow').value});
  } catch (error) { status(error.message, 'failed'); }
});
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
$('history').addEventListener('change', () => { if ($('history').value) loadJob($('history').value).catch(error => status(error.message, 'failed')); });

async function initViewer() {
  const THREE = await import('three');
  const {OrbitControls} = await import('/static/vendor/OrbitControls.js');
  const {GLTFLoader} = await import('/static/vendor/GLTFLoader.js');
  const {RoomEnvironment} = await import('/static/vendor/RoomEnvironment.js');
  const {mergeVertices} = await import('/static/vendor/BufferGeometryUtils.js');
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
  const controls = new OrbitControls(camera, renderer.domElement); controls.enableDamping = true;
  const room = new RoomEnvironment(), pmrem = new THREE.PMREMGenerator(renderer);
  scene.environment = pmrem.fromScene(room,.04).texture; room.dispose(); pmrem.dispose();
  scene.environmentIntensity = .75;
  scene.add(new THREE.HemisphereLight(0xffffff,0x626d7e,.65));
  const key = new THREE.DirectionalLight(0xffffff,2); key.position.set(-2,4,3); scene.add(key);
  const fill = new THREE.DirectionalLight(0xdce7ff,.6); fill.position.set(3,1,-2); scene.add(fill);
  const grid = new THREE.GridHelper(2,16,0xc0c7d0,0xd8dee5); scene.add(grid);
  grid.material.transparent = true; grid.material.opacity = .3;
  let root, meshEntries = [], fitPoints = [], size = 1, center = new THREE.Vector3(), modelVersion = 0, inletDirection=-1;
  const clips = [new THREE.Plane(new THREE.Vector3(0,-1,0),0), new THREE.Plane(new THREE.Vector3(0,0,-1),0)];
  const applyCutaway = () => {
    for (const entry of meshEntries) for (const mat of [].concat(entry.mesh.material)) {
      mat.clippingPlanes = $('cutaway').checked && entry.shell ? (view === 'side' ? [clips[1]] : clips) : [];
      mat.clipIntersection = view !== 'side'; mat.clipShadows = true; mat.needsUpdate = true;
    }
  };
  const fit = () => {
    if (!root) return;
    root.updateMatrixWorld(true); fitPoints = [];
    for (const {mesh} of meshEntries) {
      const vertices = mesh.geometry.getAttribute('position');
      const stride = Math.max(1,Math.floor(vertices.count/700));
      for (let i = 0; i < vertices.count; i += stride) {
        fitPoints.push(new THREE.Vector3().fromBufferAttribute(vertices,i).applyMatrix4(mesh.matrixWorld));
      }
    }
    const bounds = new THREE.Box3().setFromObject(root);
    bounds.getCenter(center);
    camera = ['side','front'].includes(view) ? orthographic : perspective;
    controls.object = camera;
    const direction = (view === 'side' ? new THREE.Vector3(0,0,1)
      : view === 'front' ? new THREE.Vector3(inletDirection,0,0)
      : new THREE.Vector3(inletDirection*1.35,.55,1.65)).normalize();
    const right = new THREE.Vector3().crossVectors(direction,camera.up).normalize();
    const up = new THREE.Vector3().crossVectors(right,direction).normalize();
    const tanY = Math.tan(THREE.MathUtils.degToRad(perspective.fov/2)), tanX = tanY*aspect;
    let distance = 0;
    let halfWidth = 0, halfHeight = 0;
    for (const worldPoint of fitPoints) {
      const point = worldPoint.clone().sub(center), depth = point.dot(direction);
      distance = Math.max(distance,Math.abs(point.dot(right))/tanX+depth,Math.abs(point.dot(up))/tanY+depth);
      halfWidth = Math.max(halfWidth,Math.abs(point.dot(right)));
      halfHeight = Math.max(halfHeight,Math.abs(point.dot(up)));
    }
    const half = Math.max(halfHeight,halfWidth/aspect)*1.16;
    orthographic.left = -half*aspect; orthographic.right = half*aspect;
    orthographic.top = half; orthographic.bottom = -half; orthographic.zoom = 1;
    camera.position.copy(center).addScaledVector(direction,distance*1.12);
    camera.near = Math.max(size / 5000, .0001); camera.far = size * 100; camera.updateProjectionMatrix();
    controls.target.copy(center); controls.minDistance = size * .05; controls.maxDistance = size * 12; controls.update();
  };
  $('fit').onclick = fit;
  $('cutaway').onchange = applyCutaway;
  for (const preset of ['exterior','section','side','front']) $('view-'+preset).onclick = () => {
    view = preset; $('cutaway').checked = ['section','side'].includes(view);
    for (const name of ['exterior','section','side','front']) $('view-'+name).setAttribute('aria-pressed',String(name === view));
    applyCutaway(); fit();
  };
  $('explode').oninput = () => {
    const amount = Number($('explode').value) / 100;
    for (const entry of meshEntries) entry.mesh.position.copy(entry.position).addScaledVector(entry.direction, amount * size * .7);
  };
  displayModel = async (url,reference={}) => {
    const version = ++modelVersion; $('view-error').hidden = true;
    const gltf = await new GLTFLoader().loadAsync(url);
    if (version !== modelVersion) return;
    if (root) { scene.remove(root); root.traverse(obj => { if (obj.isMesh) { obj.geometry.dispose(); for (const m of [].concat(obj.material)) m.dispose(); } }); }
    root = gltf.scene;
    // CAD coordinates have a longitudinal Z axis; show this axis horizontally in the workspace.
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
      let hierarchyName = '', ancestor = obj;
      while (ancestor && ancestor !== root) { hierarchyName += ' '+ancestor.name; ancestor = ancestor.parent; }
      const shell = /casing|cowl|nacelle|duct|liner|inlet_lip|combustor_outer|combustor_inner|combustor_dome|nozzle_outer|cover/i.test(hierarchyName);
      // Weld triangulation duplicates before averaging render normals; CAD files retain their exact faces.
      if (shell || /spinner|centerbody|drum|blade|rotor|stator/i.test(hierarchyName)) {
        const oldGeometry = obj.geometry;
        const smooth = oldGeometry.clone(); smooth.deleteAttribute('normal');
        obj.geometry = mergeVertices(smooth,1e-6); obj.geometry.computeVertexNormals();
        smooth.dispose(); oldGeometry.dispose();
      }
      // Preserve single-material meshes: an array with no geometry groups
      // makes three.js render no triangles for ordinary GLB primitives.
      obj.material=Array.isArray(obj.material) ? obj.material.map(material=>material.clone()) : obj.material.clone();
      meshEntries.push({mesh:obj,position:obj.position.clone(),direction,shell,fullName:hierarchyName});
      for (const material of [].concat(obj.material)) {
        material.side = THREE.DoubleSide; material.envMapIntensity = .9;
        // GLTFLoader marks exports without NORMAL as flat; use the normals computed above.
        if (obj.geometry.hasAttribute('normal')) { material.flatShading = false; material.needsUpdate = true; }
      }
    });
    grid.scale.setScalar(size); grid.position.copy(center); grid.position.y = box.min.y - size * .02;
    $('explode').value = 0; $('cutaway').checked = view === 'section' || view === 'side';
    $('empty-view').hidden = true; applyCutaway(); fit();
  };
  const resize = () => { const width = host.clientWidth, height = host.clientHeight; renderer.setSize(width,height); aspect = width/height; perspective.aspect = aspect; perspective.updateProjectionMatrix(); fit(); };
  new ResizeObserver(resize).observe(host); resize();
  camera.position.set(2,1.5,2);
  renderer.setAnimationLoop(() => { controls.update(); renderer.render(scene,camera); });
  highlightModel = names => {
    for (const entry of meshEntries) for (const material of [].concat(entry.mesh.material)) {
      if (material.emissive) {material.emissive.setHex(names.some(name=>entry.fullName.includes(name))?0x195e76:0x000000);material.emissiveIntensity=.5;}
    }
  };
  // Explicit redraw also permits a reliable local preview capture in a background tab.
  window.make3dPreview = {capturePng: () => {
    resize(); controls.update(); renderer.render(scene,camera); return renderer.domElement.toDataURL('image/png');
  }};
}

try { await initViewer(); }
catch (error) { $('view-error').textContent = '三维预览无法启动：' + error.message + '。仍可生成和下载 CAD 文件。'; $('view-error').hidden = false; }
await checkModel();
await history(true).catch(error => status(error.message, 'failed'));
