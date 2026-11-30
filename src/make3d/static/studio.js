const $ = id => document.getElementById(id);
let selectedFile, previewUrl, activeJob, startTime, timer, polling, modelReady = false;
let displayModel = () => {};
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
    ? '轴向概念装配：保留图纸参数中的尺寸和级数，内部比例与叶型采用公开的概念规则。'
    : '通用草图试验结果：几何导出已通过，请核对尺寸、孔和装配关系。';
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
    semantic_recipe:'图纸参数',axial_recipe:'展开配方',constraint_receipt:'补全与约束记录',receipt:'生成记录'};
  for (const [key, label] of Object.entries(labels)) {
    if (!result.files[key]) continue;
    const a = document.createElement('a'); a.textContent = label; a.href = result.files[key];
    a.download = ''; $('downloads').append(a);
  }
  if (result.files.glb) {
    try { await displayModel(result.files.glb); }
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
    await submit('/api/jobs', {image_base64, prompt:$('prompt').value});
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
  const host = $('viewport');
  const renderer = new THREE.WebGLRenderer({antialias:true, alpha:false});
  renderer.setPixelRatio(Math.min(devicePixelRatio, 2)); renderer.setClearColor(0xe8eee9);
  renderer.localClippingEnabled = true; renderer.outputColorSpace = THREE.SRGBColorSpace;
  host.prepend(renderer.domElement);
  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(38, 1, 0.001, 1e8);
  const controls = new OrbitControls(camera, renderer.domElement); controls.enableDamping = true;
  scene.add(new THREE.HemisphereLight(0xffffff,0x8da892,2.6));
  const key = new THREE.DirectionalLight(0xffffff,3.1); key.position.set(2,4,3); scene.add(key);
  const fill = new THREE.DirectionalLight(0xf4f8ff,1.6); fill.position.set(-3,1,-2); scene.add(fill);
  const grid = new THREE.GridHelper(2,16,0xb1c4b6,0xd1ded3); scene.add(grid);
  let root, meshEntries = [], size = 1, center = new THREE.Vector3(), modelVersion = 0;
  const clip = new THREE.Plane(new THREE.Vector3(0,0,-1),0);
  const fit = () => {
    if (!root) return;
    const bounds = new THREE.Box3().setFromObject(root);
    bounds.getCenter(center);
    const direction = new THREE.Vector3(-.8,.5,1.4).normalize();
    const right = new THREE.Vector3().crossVectors(direction,camera.up).normalize();
    const up = new THREE.Vector3().crossVectors(right,direction).normalize();
    const tanY = Math.tan(THREE.MathUtils.degToRad(camera.fov/2)), tanX = tanY*camera.aspect;
    let distance = 0;
    for (const x of [bounds.min.x,bounds.max.x]) for (const y of [bounds.min.y,bounds.max.y]) for (const z of [bounds.min.z,bounds.max.z]) {
      const point = new THREE.Vector3(x,y,z).sub(center), depth = point.dot(direction);
      distance = Math.max(distance,Math.abs(point.dot(right))/tanX+depth,Math.abs(point.dot(up))/tanY+depth);
    }
    camera.position.copy(center).addScaledVector(direction,distance*1.12);
    camera.near = Math.max(size / 5000, .0001); camera.far = size * 100; camera.updateProjectionMatrix();
    controls.target.copy(center); controls.minDistance = size * .05; controls.maxDistance = size * 12; controls.update();
  };
  $('fit').onclick = fit;
  $('cutaway').onchange = () => {
    for (const entry of meshEntries) for (const mat of [].concat(entry.mesh.material)) {
      mat.clippingPlanes = $('cutaway').checked ? [clip] : []; mat.clipShadows = true; mat.needsUpdate = true;
    }
  };
  $('explode').oninput = () => {
    const amount = Number($('explode').value) / 100;
    for (const entry of meshEntries) entry.mesh.position.copy(entry.position).addScaledVector(entry.direction, amount * size * .7);
  };
  displayModel = async url => {
    const version = ++modelVersion; $('view-error').hidden = true;
    const gltf = await new GLTFLoader().loadAsync(url);
    if (version !== modelVersion) return;
    if (root) { scene.remove(root); root.traverse(obj => { if (obj.isMesh) { obj.geometry.dispose(); for (const m of [].concat(obj.material)) m.dispose(); } }); }
    root = gltf.scene;
    // CAD coordinates have a longitudinal Z axis; show this axis horizontally in the workspace.
    root.rotation.y = Math.PI / 2;
    scene.add(root); root.updateMatrixWorld(true);
    const box = new THREE.Box3().setFromObject(root); center = box.getCenter(new THREE.Vector3());
    size = box.getSize(new THREE.Vector3()).length(); if (!(size > 0)) throw new Error('模型没有可预览的几何实体。');
    clip.constant = center.z;
    meshEntries = [];
    root.traverse(obj => {
      if (!obj.isMesh) return;
      const worldCenter = new THREE.Box3().setFromObject(obj).getCenter(new THREE.Vector3());
      const direction = worldCenter.sub(center);
      if (direction.lengthSq() < 1e-15) direction.set(1,0,0);
      direction.normalize();
      // Convert world direction to the local frame without including parent translation.
      const worldRotation = obj.parent.getWorldQuaternion(new THREE.Quaternion()).invert();
      direction.applyQuaternion(worldRotation);
      meshEntries.push({mesh:obj,position:obj.position.clone(),direction});
      for (const material of [].concat(obj.material)) { material.side = THREE.DoubleSide; material.roughness = .48; }
    });
    grid.scale.setScalar(size); grid.position.copy(center); grid.position.y = box.min.y - size * .02;
    $('explode').value = 0; $('cutaway').checked = false; $('empty-view').hidden = true; fit();
  };
  const resize = () => { const width = host.clientWidth, height = host.clientHeight; renderer.setSize(width,height); camera.aspect = width/height; camera.updateProjectionMatrix(); };
  new ResizeObserver(resize).observe(host); resize();
  camera.position.set(2,1.5,2);
  renderer.setAnimationLoop(() => { controls.update(); renderer.render(scene,camera); });
}

try { await initViewer(); }
catch (error) { $('view-error').textContent = '三维预览无法启动：' + error.message + '。仍可生成和下载 CAD 文件。'; $('view-error').hidden = false; }
await checkModel();
await history(true).catch(error => status(error.message, 'failed'));
