const $ = id => document.getElementById(id);
const slots = ['a', 'b'];
const state = {presets: [], jobs: new Map(), selected: {a: '', b: ''}, parent: null,
  preset: null, baseParameters: {}, posting: false, refreshing: false, poll: null,
  active: null, view: 'iso', geometry: 'assembly'};
const viewers = new Map();
const statusLabels = {queued: '等待构造', running: '正在构造', complete: '已生成', failed: '构造未通过'};
const familyLabels = {fan: '风扇', compressor: '压气机', turbine: '涡轮'};
const constructionLabels = {integral: '整体叶盘', assembled: '装配式叶盘'};
const numberFormat = new Intl.NumberFormat('zh-CN', {maximumFractionDigits: 3});
let THREE, loader, synchronize = false, resizeFrame;

function message(text, kind = '') {
  $('task-status').textContent = text;
  $('task-status').dataset.state = kind;
}
function format(value) {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '—';
  if (value !== 0 && Math.abs(value) < .001) return value.toExponential(2);
  return numberFormat.format(value);
}
function create(tag, text, className) {
  const element = document.createElement(tag);
  if (text !== undefined) element.textContent = text;
  if (className) element.className = className;
  return element;
}
function safeUrl(raw, localOnly = false) {
  if (typeof raw !== 'string' || !raw) return null;
  try {
    const url = new URL(raw, location.href);
    if (!['http:', 'https:'].includes(url.protocol) || (localOnly && url.origin !== location.origin)) return null;
    return url.href;
  } catch { return null; }
}
async function jsonFetch(path, options = {}) {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 20000);
  try {
    const response = await fetch(path, {...options, signal: controller.signal,
      headers: {'Accept': 'application/json', ...options.headers}});
    const raw = await response.text();
    let result;
    try { result = JSON.parse(raw); }
    catch { throw new Error(`本地接口返回异常（HTTP ${response.status}），请检查叶盘工作台服务。`); }
    if (!response.ok) throw new Error(result.error || result.message || `HTTP ${response.status}`);
    return result;
  } catch (error) {
    if (error.name === 'AbortError') throw new Error('本地接口响应超时。已提交的任务可能仍在运行，请刷新记录核对。');
    throw error;
  } finally { clearTimeout(timeout); }
}
function selectedJob(slot) { return state.jobs.get(state.selected[slot]); }
function presetById(id) { return state.presets.find(item => item.id === id); }
function getParameters(job) { return job?.parameters || {}; }
function metrics(job) { return job?.result?.metrics || {}; }
function shortId(id) { return String(id || '').slice(0, 8); }
function createdAt(job) {
  if (!job?.created) return '时间未提供';
  const date = new Date(typeof job.created === 'number' ? job.created * 1000 : job.created);
  return Number.isNaN(date.getTime()) ? '时间未提供' : date.toLocaleString('zh-CN', {hour12: false});
}
function jobLabel(job) {
  const family = familyLabels[getParameters(job).family] || presetById(job.preset)?.label || '叶盘';
  const note = job.change_note ? ` · ${job.change_note.replace(/\s+/g, ' ').slice(0, 25)}` : '';
  return `${shortId(job.id)} · ${family} · ${statusLabels[job.status] || job.status}${note}`;
}

function constructionNote() {
  $('construction-note').textContent = $('construction').value === 'assembled'
    ? '叶片与盘体分件保存；未恢复榫头、榫槽、配合及轴向保持结构。'
    : '叶根与盘体构成连续实体；根部过渡与盘体仍为参数化概念。';
}
function applyEditor(preset, parameters, construction, parent = null) {
  if (!preset) throw new Error('此版本的参照已不可用，请重新选择部件参照。');
  state.preset = preset.id;
  state.baseParameters = {...preset.parameters, ...parameters};
  state.parent = parent;
  $('preset').value = preset.id;
  $('construction').value = construction || preset.construction;
  for (const input of document.querySelectorAll('[data-param]')) {
    const value = state.baseParameters[input.dataset.param];
    input.value = typeof value === 'number' && Number.isFinite(value) ? value : '';
    input.setCustomValidity('');
  }
  $('edit-origin').textContent = parent ? `基于版本 ${shortId(parent)} 继续` : '从参照参数新建';
  constructionNote();
}
function editVersion(slot) {
  const job = selectedJob(slot);
  if (!job) return;
  try {
    applyEditor(presetById(job.preset), getParameters(job), job.construction, job.id);
    $('change-note').value = '';
    message(`已载入版本 ${shortId(job.id)} 的完整参数。填写修改说明后生成下一轮。`);
    $('preset').focus({preventScroll: true});
    if (window.innerWidth < 881) document.querySelector('.design-panel').scrollIntoView({behavior: 'smooth'});
  } catch (error) { message(error.message, 'error'); }
}
function collectParameters() {
  const parameters = {...state.baseParameters};
  for (const input of document.querySelectorAll('[data-param]')) {
    if (input.value.trim() === '' || !Number.isFinite(Number(input.value))) throw new Error('请填写完整且有限的数值参数。');
    parameters[input.dataset.param] = Number(input.value);
  }
  if (parameters.tip_radius <= parameters.root_radius) throw new Error('尖部半径必须大于根部半径。');
  if (!Number.isInteger(parameters.count)) throw new Error('叶片数量必须是整数。');
  return parameters;
}
function updateBusy() {
  const pending = [...state.jobs.values()].some(job => ['queued', 'running'].includes(job.status));
  $('save-design').disabled = state.posting || pending || !state.preset;
  $('save-design').firstChild.textContent = state.posting ? '正在保存参数… ' : pending ? '正在生成本轮几何… ' : '生成并保存下一轮 ';
  $('refresh-jobs').disabled = state.refreshing;
}

const fileLabels = {glb: '整盘 GLB', step: '整盘 STEP', stl: '整盘 STL', single_blade_glb: '单叶 GLB',
  single_blade_step: '单叶 STEP', model_json: '模型参数', bom: '部件清单', report: '几何检查',
  design_report: '设计记录', receipt: '构造记录'};
function renderDownloads(slot, job) {
  const host = $('downloads-' + slot); host.replaceChildren();
  for (const [key, raw] of Object.entries(job?.result?.files || {})) {
    const href = safeUrl(raw, true);
    if (!href) continue;
    const anchor = create('a', fileLabels[key] || key.replaceAll('_', ' '));
    anchor.href = href; anchor.download = ''; anchor.title = key;
    host.append(anchor);
  }
}
function renderReference(slot, job) {
  const host = $('reference-' + slot); host.replaceChildren();
  const label = slot.toUpperCase();
  const reference = job?.result?.reference || (job ? presetById(job.preset)?.reference : null);
  host.append(create('h4', `${label} · ${reference?.title || '来源与假设'}`));
  if (!reference) { host.append(create('p', '选择版本后读取来源记录。')); return; }
  const sourceUrl = safeUrl(reference.url);
  if (sourceUrl) {
    const anchor = create('a', '查看原始技术资料 ↗'); anchor.href = sourceUrl;
    anchor.target = '_blank'; anchor.rel = 'noopener noreferrer'; host.append(anchor);
  }
  const localPages = reference.local_pages || reference.pages || [];
  if (Array.isArray(localPages)) for (const page of localPages) {
    if (!page || typeof page !== 'object') continue;
    const href = safeUrl(page.url, true);
    if (!href) continue;
    const anchor = create('a', page.label || page.title || '查看本地报告页');
    anchor.href = href; anchor.target = '_blank'; anchor.rel = 'noopener';
    const paragraph = create('p'); paragraph.append(anchor); host.append(paragraph);
  }
  for (const [key, title, empty] of [
    ['published_constraints', '文献参照条件（不等同当前参数）', '尚无指定的真实叶轮数值参照。'],
    ['assumptions', '设计假设与未恢复结构', '后台未提供假设清单，请下载设计记录核对。']
  ]) {
    host.append(create('h5', title));
    const items = reference[key];
    if (Array.isArray(items) && items.length) {
      const list = create('ul');
      for (const item of items) list.append(create('li', String(item)));
      host.append(list);
    } else host.append(create('p', empty));
  }
}
function renderRecord(slot, job) {
  $('record-' + slot).textContent = job ? JSON.stringify({
    id: job.id, status: job.status, created: job.created, preset: job.preset,
    construction: job.construction, parent_iteration: job.parent_iteration || null,
    change_note: job.change_note || '', parameters: getParameters(job)
  }, null, 2) : `未选择 ${slot.toUpperCase()}`;
}
function resolvePath(value, path) {
  return path.split('.').reduce((current, key) => current?.[key], value);
}
const metricRows = [
  ['部件类别', job => familyLabels[getParameters(job).family] || null],
  ['构造方式', job => constructionLabels[job?.construction] || null],
  ['周向叶片数', job => getParameters(job).count, '片'],
  ['径向叶高', job => metrics(job).span_mm, 'mm'],
  ['根部 / 尖部半径比', job => metrics(job).hub_tip_ratio],
  ['展弦比（叶高 / 加权平均全弦）', job => metrics(job).aspect_ratio_span_over_mean_chord],
  ['总扭转（尖部 − 根部）', job => metrics(job).twist_tip_minus_root_deg, '°'],
  ['叶根有效埋入', job => resolvePath(metrics(job), 'attachment_geometry.root_embed_effective_mm'), 'mm'],
  ['单叶体积', job => resolvePath(metrics(job), 'attachment_brep.single_blade_volume_mm3'), 'mm³'],
  ['盘体体积', job => resolvePath(metrics(job), 'attachment_brep.disk_volume_mm3'), 'mm³'],
  ['单叶 / 盘体交集体积', job => resolvePath(metrics(job), 'attachment_brep.single_blade_disk_common_volume_mm3'), 'mm³'],
  ['外露邻叶最小间距', job => resolvePath(metrics(job), 'attachment_brep.external_neighbor_gap_mm'), 'mm'],
  ['外露邻叶交集体积', job => resolvePath(metrics(job), 'attachment_brep.external_neighbor_overlap_mm3'), 'mm³'],
  ['叶根区域邻叶最小间距', job => resolvePath(metrics(job), 'attachment_brep.root_region_neighbor_gap_mm'), 'mm'],
  ['外露叶片实体通道检查', job => {
    const value = resolvePath(metrics(job), 'attachment_brep.external_blade_passage_clear');
    return value === true ? '无相交且有间隙' : value === false ? '有相交或零间隙' : null;
  }]
];
function renderMetrics() {
  const a = selectedJob('a'), b = selectedJob('b');
  const body = $('metrics-body'); body.replaceChildren();
  if (!a && !b) {
    const row = create('tr'), td = create('td', '选择版本后显示后台几何指标。'); td.colSpan = 4; row.append(td); body.append(row);
  } else for (const [label, read, unit] of metricRows) {
    const va = read(a), vb = read(b), row = create('tr');
    const heading = create('td', label); if (unit) heading.append(create('small', unit)); row.append(heading);
    for (const value of [va, vb]) row.append(create('td', typeof value === 'number' ? format(value) : value || '—'));
    let difference = '—';
    if (typeof va === 'number' && Number.isFinite(va) && typeof vb === 'number' && Number.isFinite(vb)) {
      const diff = Math.abs(vb - va) < 1e-10 ? 0 : vb - va;
      difference = (diff > 0 ? '+' : '') + format(diff);
    } else if (va != null && vb != null) difference = va === vb ? '相同' : '不同';
    row.append(create('td', difference));
    if (va != null && vb != null && va !== vb) row.children[2].classList.add('changed');
    body.append(row);
  }
  const stationBody = $('stations-body'); stationBody.replaceChildren();
  const ma = metrics(a).stations || [], mb = metrics(b).stations || [];
  if (!ma.length && !mb.length) {
    const row = create('tr'), td = create('td', '所选版本尚无后台截面指标；完整输入参数可在下方展开。'); td.colSpan = 7; row.append(td); stationBody.append(row);
  } else for (let i = 0; i < 3; i++) {
    const row = create('tr'); row.append(create('td', ['根部', '中部控制点', '尖部'][i]));
    for (const value of [ma[i]?.full_chord_mm, mb[i]?.full_chord_mm, ma[i]?.stagger_deg, mb[i]?.stagger_deg,
      ma[i]?.axial_chord_projection_mm, mb[i]?.axial_chord_projection_mm]) row.append(create('td', format(value)));
    stationBody.append(row);
  }
}
function renderVersion(slot) {
  const job = selectedJob(slot);
  $('edit-' + slot).disabled = !job || !presetById(job.preset);
  const meta = $('version-meta-' + slot);
  meta.textContent = job ? `${shortId(job.id)} · ${statusLabels[job.status] || job.status}\n${createdAt(job)}` : '尚未选择版本';
  meta.style.whiteSpace = 'pre-line';
  $('version-note-' + slot).textContent = job
    ? `${job.change_note || '此轮未提供修改说明。'}${job.parent_iteration ? `\n父版本 ${shortId(job.parent_iteration)}` : '\n起始版本'}`
    : '修改说明会随记录保存。';
  renderDownloads(slot, job); renderReference(slot, job); renderRecord(slot, job);
}
async function displaySelections() {
  for (const slot of slots) renderVersion(slot);
  renderMetrics();
  const loaded = await Promise.allSettled(slots.map(slot => loadModel(slot, selectedJob(slot))));
  for (const result of loaded) if (result.status === 'rejected') console.error('Rotor preview:', result.reason);
  fitViews();
}
function schedulePoll(delay = 2000) {
  clearTimeout(state.poll);
  state.poll = setTimeout(async () => {
    state.poll = null;
    try { await refreshJobs(); }
    catch (error) {
      message(error.message + ' 正在重新读取任务状态；也可手动刷新记录。', 'error');
      if (state.active) schedulePoll(4000);
    }
  }, delay);
}
async function refreshJobs(initial = false) {
  if (state.refreshing) return;
  state.refreshing = true; updateBusy();
  try {
    const data = await jsonFetch('/api/rotors/jobs');
    if (!Array.isArray(data.jobs)) throw new Error('历史记录接口缺少 jobs 数组。');
    state.jobs = new Map(data.jobs.map(job => [job.id, job]));
    const complete = data.jobs.filter(job => job.status === 'complete');
    if (initial) {
      const query = new URLSearchParams(location.search);
      const exampleDefault = complete[0]?.id?.startsWith('seed-') && state.jobs.has('seed-r4-fan') ? 'seed-r4-fan' : complete[0]?.id;
      state.selected.b = state.jobs.has(query.get('b')) ? query.get('b') : exampleDefault || '';
      const parent = selectedJob('b')?.parent_iteration;
      state.selected.a = state.jobs.has(query.get('a')) ? query.get('a')
        : parent && state.jobs.has(parent) ? parent : complete[1]?.id || '';
    }
    for (const slot of slots) {
      if (state.selected[slot] && !state.jobs.has(state.selected[slot])) state.selected[slot] = '';
      const select = $('revision-' + slot); select.replaceChildren(new Option('选择本地记录', ''));
      for (const job of data.jobs) select.add(new Option(jobLabel(job), job.id));
      select.value = state.selected[slot];
    }
    if (state.active) {
      const job = state.jobs.get(state.active);
      if (job && !['queued', 'running'].includes(job.status)) {
        message(job.status === 'complete' ? `版本 ${shortId(job.id)} 已保存。可对照几何、查看检查结果或继续设计。`
          : `版本 ${shortId(job.id)} 未通过构造：${job.message || '请检查参数。'}`, job.status === 'complete' ? '' : 'error');
        state.active = null;
      } else if (job) message(`${shortId(job.id)} · ${job.message || statusLabels[job.status]}`, 'busy');
    } else if (initial) {
      message(data.jobs.length ? `已读取 ${data.jobs.length} 个本地版本。${complete.length} 个版本有生成结果；可载入 A / B 对照。`
        : '尚无叶盘版本。选择参照、填写修改说明，生成第一轮。');
    }
    const pending = data.jobs.find(job => ['queued', 'running'].includes(job.status));
    if (pending && !state.active) {
      state.active = pending.id;
      message(`${shortId(pending.id)} · ${pending.message || statusLabels[pending.status]}`, 'busy');
    }
    // Metadata can change while a job runs. Reload geometry only when its file URL changes.
    await displaySelections();
    clearTimeout(state.poll); state.poll = null;
    if (pending) schedulePoll();
  } finally { state.refreshing = false; updateBusy(); }
}

async function submitDesign(event) {
  event.preventDefault();
  if (state.posting || [...state.jobs.values()].some(job => ['queued', 'running'].includes(job.status))) return;
  try {
    const parameters = collectParameters();
    const changeNote = $('change-note').value.trim();
    if (!changeNote) { $('change-note').focus(); throw new Error('请填写本轮修改说明，便于后续比较。'); }
    const payload = {preset: state.preset, construction: $('construction').value,
      parameters, name: 'Rotor_Design', change_note: changeNote};
    if (state.parent) payload.parent_iteration = state.parent;
    state.posting = true; updateBusy(); message('正在保存本轮参数并提交本地几何构造…', 'busy');
    const data = await jsonFetch('/api/rotors/jobs', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(payload)});
    if (!data.id) throw new Error('后台未返回版本编号，请刷新记录核对，避免重复提交。');
    state.active = data.id;
    if (state.parent) state.selected.a = state.parent;
    else if (selectedJob('b')?.status === 'complete') state.selected.a = state.selected.b;
    state.selected.b = data.id;
    await refreshJobs();
  } catch (error) {
    message(error.message, 'error');
    // Refresh after rejected/uncertain submission without auto-submitting again.
    if (state.preset) refreshJobs().catch(() => {});
  } finally { state.posting = false; updateBusy(); }
}

function disposeModel(root) {
  if (!root) return;
  const geometries = new Set(), materials = new Set(), textures = new Set();
  root.traverse(object => {
    if (object.geometry) geometries.add(object.geometry);
    for (const material of [].concat(object.material || [])) {
      materials.add(material);
      for (const value of Object.values(material)) if (value?.isTexture) textures.add(value);
    }
  });
  geometries.forEach(geometry => geometry.dispose()); textures.forEach(texture => texture.dispose());
  materials.forEach(material => material.dispose());
}
function viewerMessage(slot, text, error = false) {
  const node = $('viewer-message-' + slot); node.textContent = text;
  node.hidden = !text; node.dataset.state = error ? 'error' : '';
}
async function loadModel(slot, job) {
  const viewer = viewers.get(slot);
  if (!viewer) return;
  const key = state.geometry === 'single' ? 'single_blade_glb' : 'glb';
  const url = safeUrl(job?.result?.files?.[key], true);
  if (url && viewer.url === url && viewer.root) return;
  const token = ++viewer.loadToken; viewer.url = null;
  if (viewer.root) { viewer.scene.remove(viewer.root); disposeModel(viewer.root); viewer.root = null; viewer.bounds.makeEmpty(); }
  if (!job || job.status !== 'complete' || !url) {
    const text = !job ? '选择一个已生成的版本'
      : job.status === 'failed' ? `此轮构造未通过\n${job.message || '请修改参数后重试。'}`
      : job.status !== 'complete' ? `${statusLabels[job.status] || job.status}\n${job.message || ''}`
      : state.geometry === 'single' ? '此版本未保存单叶预览\n可切回整盘或下载文件查看。' : '此版本没有可用的 GLB 预览文件。';
    viewerMessage(slot, text, job?.status === 'failed'); return;
  }
  viewerMessage(slot, '正在读取本地几何…'); viewer.host.setAttribute('aria-busy', 'true');
  try {
    const gltf = await loader.loadAsync(url);
    if (token !== viewer.loadToken) { disposeModel(gltf.scene); return; }
    const root = gltf.scene;
    // Backend CAD exports GLB in metres; preserve coordinates and convert both scenes to mm.
    root.scale.multiplyScalar(1000); root.updateMatrixWorld(true);
    const origin = selectedJob(slot)?.result?.view_origin_mm;
    if (Array.isArray(origin) && origin.length === 3 && origin.every(Number.isFinite)) {
      root.position.sub(new THREE.Vector3(...origin)); root.updateMatrixWorld(true);
    }
    let meshCount = 0;
    root.traverse(object => {
      if (!object.isMesh) return;
      meshCount++;
      if (!object.geometry.hasAttribute('normal')) object.geometry.computeVertexNormals();
      object.material = Array.isArray(object.material) ? object.material.map(material => material.clone()) : object.material.clone();
      for (const material of [].concat(object.material)) {
        material.envMapIntensity = .9;
        material.side = THREE.DoubleSide;
        material.needsUpdate = true;
      }
    });
    const bounds = new THREE.Box3().setFromObject(root);
    if (!meshCount || bounds.isEmpty() || !Number.isFinite(bounds.getSize(new THREE.Vector3()).length()) || bounds.getSize(new THREE.Vector3()).length() <= 0) {
      disposeModel(root); throw new Error('文件没有有限且可显示的几何实体。');
    }
    viewer.root = root; viewer.url = url; viewer.bounds.copy(bounds); viewer.scene.add(root);
    viewerMessage(slot, '');
  } catch (error) {
    if (token !== viewer.loadToken) return;
    viewerMessage(slot, `预览未能加载：${error.message}\n可下载 STEP / GLB 文件查看。`, true);
  } finally {
    if (token === viewer.loadToken) viewer.host.removeAttribute('aria-busy');
  }
}
function mirrorCamera(from) {
  if (synchronize || !$('sync-views').checked) return;
  synchronize = true;
  try {
    for (const other of viewers.values()) {
      if (other === from) continue;
      other.camera.position.copy(from.camera.position);
      other.camera.up.copy(from.camera.up);
      other.controls.target.copy(from.controls.target);
      other.camera.zoom = from.camera.zoom;
      other.halfHeight = from.halfHeight;
      other.camera.near = from.camera.near; other.camera.far = from.camera.far;
      other.updateFrustum(); other.controls.update();
    }
  } finally { synchronize = false; }
}
function commonBounds() {
  if (!THREE) return null;
  const bounds = new THREE.Box3();
  for (const viewer of viewers.values()) if (viewer.root) bounds.union(viewer.bounds);
  return bounds.isEmpty() ? null : bounds;
}
function fitViews() {
  const bounds = commonBounds(); if (!bounds) return;
  const center = bounds.getCenter(new THREE.Vector3()), size = bounds.getSize(new THREE.Vector3()).length();
  const direction = (state.view === 'front' ? new THREE.Vector3(0, 0, -1)
    : state.view === 'side' ? new THREE.Vector3(1, 0, 0) : new THREE.Vector3(1.15, .65, -1.5)).normalize();
  const up = new THREE.Vector3(0, 1, 0);
  const right = new THREE.Vector3().crossVectors(up, direction).normalize();
  const vertical = new THREE.Vector3().crossVectors(direction, right).normalize();
  const minAspect = Math.min(...[...viewers.values()].map(viewer => Math.max(.1, viewer.host.clientWidth / Math.max(1, viewer.host.clientHeight))));
  let half = size * .1;
  for (const x of [bounds.min.x, bounds.max.x]) for (const y of [bounds.min.y, bounds.max.y]) for (const z of [bounds.min.z, bounds.max.z]) {
    const corner = new THREE.Vector3(x, y, z).sub(center);
    half = Math.max(half, Math.abs(corner.dot(vertical)), Math.abs(corner.dot(right)) / minAspect);
  }
  synchronize = true;
  try {
    for (const viewer of viewers.values()) {
      viewer.halfHeight = half * 1.17;
      viewer.camera.zoom = 1; viewer.camera.up.copy(up);
      viewer.camera.near = Math.max(.001, size / 1000); viewer.camera.far = size * 20;
      viewer.camera.position.copy(center).addScaledVector(direction, size * 3);
      viewer.controls.target.copy(center); viewer.updateFrustum(); viewer.controls.update();
    }
  } finally { synchronize = false; }
}
function setView(view) {
  state.view = view;
  for (const button of document.querySelectorAll('[data-view]')) button.setAttribute('aria-pressed', String(button.dataset.view === view));
  $('view-caption').textContent = {front: '正交前视 · 看向 +Z', side: '正交侧视 · 看向 −X', iso: '正交 45° 视图'}[view];
  fitViews();
}
async function initViewers() {
  THREE = await import('three');
  const [{OrbitControls}, {GLTFLoader}, {RoomEnvironment}] = await Promise.all([
    import('/static/vendor/OrbitControls.js'), import('/static/vendor/GLTFLoader.js'), import('/static/vendor/RoomEnvironment.js')
  ]);
  loader = new GLTFLoader();
  for (const slot of slots) {
    const host = $('viewer-' + slot);
    const renderer = new THREE.WebGLRenderer({antialias: true, alpha: false});
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.setClearColor(0xf0f3f5); renderer.outputColorSpace = THREE.SRGBColorSpace;
    renderer.toneMapping = THREE.ACESFilmicToneMapping; renderer.toneMappingExposure = .82;
    host.prepend(renderer.domElement);
    const scene = new THREE.Scene(), camera = new THREE.OrthographicCamera(-1, 1, 1, -1, .01, 10000);
    camera.position.set(800, 500, -1000);
    const controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = false; controls.minZoom = .1; controls.maxZoom = 30;
    const room = new RoomEnvironment(), pmrem = new THREE.PMREMGenerator(renderer), environment = pmrem.fromScene(room, .04);
    scene.environment = environment.texture; scene.environmentIntensity = .65; room.dispose(); pmrem.dispose();
    scene.add(new THREE.HemisphereLight(0xffffff, 0x65717c, .6));
    const key = new THREE.DirectionalLight(0xffffff, 1.8); key.position.set(-2, 4, -3); scene.add(key);
    const fill = new THREE.DirectionalLight(0xd8e4ee, .55); fill.position.set(3, 1, 3); scene.add(fill);
    const viewer = {host, renderer, scene, camera, controls, bounds: new THREE.Box3(), root: null, loadToken: 0, url: null, halfHeight: 300};
    viewer.updateFrustum = () => {
      const width = Math.max(1, host.clientWidth), height = Math.max(1, host.clientHeight), aspect = width / height;
      camera.left = -viewer.halfHeight * aspect; camera.right = viewer.halfHeight * aspect;
      camera.top = viewer.halfHeight; camera.bottom = -viewer.halfHeight; camera.updateProjectionMatrix();
    };
    const resize = () => {
      renderer.setSize(Math.max(1, host.clientWidth), Math.max(1, host.clientHeight)); viewer.updateFrustum();
      if (viewer.root) { cancelAnimationFrame(resizeFrame); resizeFrame = requestAnimationFrame(fitViews); }
    };
    new ResizeObserver(resize).observe(host); resize();
    controls.addEventListener('change', () => mirrorCamera(viewer));
    renderer.domElement.addEventListener('webglcontextlost', event => {
      event.preventDefault(); viewerMessage(slot, '三维显示上下文已中断。请刷新页面；版本与文件仍保留。', true);
    });
    viewers.set(slot, viewer);
    renderer.setAnimationLoop(() => renderer.render(scene, camera));
  }
  window.rotorWorkspace = {
    getState: () => ({selected: {...state.selected}, parent: state.parent, view: state.view, geometry: state.geometry,
      sync: $('sync-views').checked, viewers: Object.fromEntries([...viewers].map(([slot, viewer]) => [slot, {
        loaded: !!viewer.root, url: viewer.url, position: viewer.camera.position.toArray(),
        target: viewer.controls.target.toArray(), zoom: viewer.camera.zoom, halfHeight: viewer.halfHeight,
        bounds_mm: viewer.root ? {min: viewer.bounds.min.toArray(), max: viewer.bounds.max.toArray()} : null
      }]))}),
    capturePng: (slot = 'b') => {
      const viewer = viewers.get(slot); if (!viewer) return null;
      viewer.renderer.render(viewer.scene, viewer.camera); return viewer.renderer.domElement.toDataURL('image/png');
    }
  };
}

$('design-form').addEventListener('submit', submitDesign);
$('design-form').addEventListener('invalid', event => {
  const details = event.target.closest('details'); if (details) details.open = true;
}, true);
$('preset').addEventListener('change', () => {
  try {
    const preset = presetById($('preset').value);
    applyEditor(preset, preset.parameters, preset.construction); $('change-note').value = '';
    message(`已载入${familyLabels[preset.family] || '叶盘'}参照参数。修改并保存后会新增一轮记录。`);
  } catch (error) { message(error.message, 'error'); }
});
$('construction').addEventListener('change', constructionNote);
$('reset-preset').addEventListener('click', () => {
  const preset = presetById(state.preset); if (!preset) return;
  applyEditor(preset, preset.parameters, preset.construction); $('change-note').value = '';
  message('已恢复当前参照的初始参数；历史版本保留。');
});
for (const slot of slots) {
  $('edit-' + slot).addEventListener('click', () => editVersion(slot));
  $('revision-' + slot).addEventListener('change', async () => {
    state.selected[slot] = $('revision-' + slot).value;
    await displaySelections();
  });
}
$('refresh-jobs').addEventListener('click', () => refreshJobs().then(() => {
  if (!state.active) message(`本地版本记录已刷新，共 ${state.jobs.size} 个版本。`);
}).catch(error => message(error.message, 'error')));
for (const button of document.querySelectorAll('[data-view]')) button.addEventListener('click', () => setView(button.dataset.view));
$('fit-views').addEventListener('click', fitViews);
$('geometry-mode').addEventListener('change', async () => { state.geometry = $('geometry-mode').value; await displaySelections(); });
$('sync-views').addEventListener('change', () => {
  $('scale-note').textContent = $('sync-views').checked
    ? '同一坐标与物理比例 · 拖动旋转，滚轮缩放，右键平移'
    : '独立视角 · 两窗缩放可能不同；点击适应视图恢复统一比例';
  if ($('sync-views').checked && viewers.size) mirrorCamera(viewers.get('b'));
});
window.addEventListener('pagehide', () => { clearTimeout(state.poll); for (const viewer of viewers.values()) viewer.renderer.setAnimationLoop(null); });
window.addEventListener('pageshow', event => {
  if (!event.persisted) return;
  for (const viewer of viewers.values()) viewer.renderer.setAnimationLoop(() => viewer.renderer.render(viewer.scene, viewer.camera));
  refreshJobs().catch(error => message(error.message, 'error'));
});

try { await initViewers(); }
catch (error) {
  console.error(error);
  for (const slot of slots) viewerMessage(slot, `三维预览无法启动：${error.message}\n仍可生成版本并下载CAD文件。`, true);
}
try {
  const data = await jsonFetch('/api/rotors/presets');
  if (!Array.isArray(data.presets) || !data.presets.length) throw new Error('后台没有可用的叶盘参照。');
  state.presets = data.presets; $('preset').replaceChildren();
  for (const preset of data.presets) $('preset').add(new Option(preset.label, preset.id));
  $('preset').disabled = false;
  applyEditor(data.presets[0], data.presets[0].parameters, data.presets[0].construction);
  await refreshJobs(true);
} catch (error) { message(`叶盘工作台未连接：${error.message}`, 'error'); }
updateBusy();
