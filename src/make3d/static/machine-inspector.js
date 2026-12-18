const families = {
  turbofan: '涡扇发动机', turbojet: '涡喷发动机', turboprop: '涡桨发动机', turboshaft: '涡轴发动机',
  axial_compressor: '轴流压气机', axial_turbine: '轴流涡轮', centrifugal_compressor: '离心压缩机',
  centrifugal_pump: '离心泵', axial_pump: '轴流泵', mixed_flow_pump: '混流泵', pump: '泵',
  centrifugal_fan: '离心风机', axial_fan: '轴流风机', fan: '风机', electric_motor: '电动机',
  steam_turbine:'蒸汽轮机', turbocharger:'涡轮增压器', centrifugal_blower:'离心鼓风机', crossflow_fan:'贯流风机',
  flywheel:'辐条飞轮', v_belt_pulley:'V 带轮', pin_coupling:'弹性柱销联轴器',
  industrial_gas_turbine: '工业燃气轮机', gearbox: '齿轮传动装置', rotor: '转子组件', rotating_machine: '旋转机械',
};
const groupNames = {
  outer_casing: '外机匣', outer_casing_bypass: '外涵段外机匣', outer_casing_aft: '后段外机匣',
  core_casing: '核心机匣', core_casing_combustion: '燃烧段核心机匣', core_casing_turbine: '涡轮段核心机匣',
  core_rotor_drum: '核心转子鼓筒', main_shaft: '主轴', high_pressure_shaft: '高压轴', low_pressure_shaft: '低压轴',
  fan_rotor: '风扇叶片', fan_disk: '风扇轮盘', fan_stator: '风扇导叶', fan_casing: '风机外筒', fan_wheel_hub: '风机轮毂',
  inlet_lip: '进气唇口', inlet_spinner: '进气锥', outlet_centerbody: '尾喷中心体', exhaust_nozzle: '尾喷管',
  combustor_inner: '燃烧室内壁', combustor_outer: '燃烧室外壁', combustor_dome: '燃烧室头部',
  volute: '蜗壳', impeller: '叶轮', impeller_blades: '叶轮叶片', diffuser: '扩压器', shroud: '护罩',
  motor_housing: '电机壳体', stator: '静子', rotor: '转子', casing: '机匣', shaft: '轴', hub: '轮毂',
};
const operations = {
  bolt_row: '带杆螺栓', nut_row: '六角螺母', cylinder_row: '圆柱阵列', pipe:'扫掠管件', revolve: '旋转成形', tube: '管状实体', box: '块体', cylinder: '圆柱', cone: '圆锥', sphere: '球体',
  extrude: '拉伸成形', polyline_sweep: '沿轨迹扫掠', loft: '截面放样', ring: '环形实体',
  airfoil_blade_row: '叶型阵列', profiled_blade_row: '叶型阵列', profiled_blade: '单叶片', aero_blisk: '整体叶盘',
};
const quant = new Intl.NumberFormat('zh-CN', { maximumSignificantDigits: 5 });
const fmt = value => Number.isFinite(value) ? quant.format(value) : '—';
const withUnit = (value, unit) => Number.isFinite(value) ? `${fmt(value)} ${unit}` : '—';

function element(tag, text) {
  const node = document.createElement(tag);
  node.textContent = text;
  return node;
}

export function groupLabel(name) {
  if (Object.hasOwn(groupNames,name)) return groupNames[name];
  const bearing = /^(?:(lp|hp)_)?(front|rear)_(?:bearing_)?(inner_race|outer_race|housing|rollers|mount|strut)(?:_(\d+))?$/.exec(name);
  if (bearing) {
    const end = (bearing[1]==='lp'?'低压':bearing[1]==='hp'?'高压':'')+(bearing[2]==='front'?'前':'后');
    const item = {inner_race:'轴承内圈',outer_race:'轴承外圈',housing:'轴承座',rollers:'滚子',mount:'安装座',strut:'承力支板'};
    return end+item[bearing[3]]+(bearing[4]!==undefined?Number(bearing[4])+1:'');
  }
  const stage = /^(compressor|turbine)_(rotor|stator)_(\d+)(_disk)?$/.exec(name);
  if (stage) {
    const body = stage[1] === 'compressor' ? '压气机' : '涡轮';
    const role = stage[4] ? '轮盘' : stage[2] === 'rotor' ? '转子叶片' : '导叶';
    return `${body}第 ${Number(stage[3])} 级${role}`;
  }
  return name;
}

function facts(list, entries) {
  list.replaceChildren(...entries.map(([key, value]) => {
    const box = document.createElement('div');
    box.append(element('dt', key), element('dd', value));
    return box;
  }));
}

function packageParts(bom, components) {
  if (bom?.units !== 'mm' || !Array.isArray(bom.parts) || !bom.parts.length) throw Error('部件清单缺少有效的毫米制实体数据。');
  const groups = new Map();
  const metadata = new Map((components || []).map(component => [component.id, component]));
  for (const part of bom.parts) {
    if (typeof part.name !== 'string' || !part.name) throw Error('部件清单中存在未命名的实体。');
    const id = part.group || part.name;
    const component = metadata.get(id);
    if (!groups.has(id)) groups.set(id, { id, label: component?.label || groupLabel(id), role: component?.role, parts: [] });
    groups.get(id).parts.push(part);
  }
  return [...groups.values()];
}

function boundsOf(parts) {
  const low = [Infinity, Infinity, Infinity], high = [-Infinity, -Infinity, -Infinity];
  for (const part of parts) {
    const bounds = part.bounds_mm;
    if (bounds?.length !== 2 || bounds.some(edge => edge.length !== 3 || !edge.every(Number.isFinite))) return '—';
    for (let index = 0; index < 3; index++) {
      low[index] = Math.min(low[index], bounds[0][index]);
      high[index] = Math.max(high[index], bounds[1][index]);
    }
  }
  return `${high.map((value, index) => fmt(value - low[index])).join(' × ')} mm`;
}

function evidenceFor(result) {
  const machine = result.machine || {};
  const kind = machine.family || machine.kind || result.recipe?.model_kind || result.structure_graph?.engine_kind;
  const title = machine.label || machine.family_label || families[kind] || (kind && kind !== 'unknown' ? kind : '参数化装配');
  const raw = [machine.evidence, machine.observations].flat();
  const evidence = raw.map(item => typeof item === 'string' ? item : item?.observation || item?.text || item?.evidence).filter(Boolean);
  if (machine.summary) evidence.unshift(machine.summary);
  const basisName = { 'estimated-aspect-ratio':'按图像比例估计','estimated-visible-rows':'按叶排间距估计',annotation: '图上标注', template: '概念模板', dxf:'DXF 图纸', silhouette:'轮廓比例', specified:'指定全长', inferred:'轮廓推断' };
  const record = (values, basis, labels, unit = '') => {
    for (const [key, label] of Object.entries(labels)) {
      const value = values?.[key];
      const origin = basisName[basis?.[key]];
      if (Number.isFinite(value) && origin) evidence.push(`${label} ${fmt(value)}${unit}（${origin}）。`);
    }
  };
  record(machine.dimensions_mm, machine.parameter_basis?.dimensions_mm, {
    length: '长度', outer_diameter: '外径', shaft_diameter: '轴径', port_diameter: '接口直径',
  }, ' mm');
  record(machine.counts, machine.parameter_basis?.counts, {
    compressor_stages: '压气机级数', turbine_stages: '涡轮级数', rotor_rows: '转子排数', shaft_sections:'轴段数', rotor_disks:'盘数',
    spokes:'轮辐数', pins:'柱销数', belt_grooves:'带槽数',
    impeller_blades: kind === 'axial_fan' ? '轴流风机叶片数' : '叶轮叶片数',
  });
  if (Array.isArray(machine.assumptions)) evidence.push(...machine.assumptions.filter(value => typeof value === 'string'));
  if (result.geometry_coverage?.scale_status === 'nominal-unscaled') evidence.push('当前草图用于确定相对比例，模型尺寸采用概念尺度。');
  return { title, evidence };
}

function structureNotes(result) {
  const components = new Map((result.structure_graph?.components || []).map(component => [component.id, component]));
  const notes = new Map();
  const labels = { observed: '图片可见线索', inferred: '结构推断', unknown: '证据待核对' };
  for (const entry of result.geometry_coverage?.component_coverage || []) {
    const component = components.get(entry.component_id);
    if (!component?.evidence) continue;
    for (const name of entry.geometry_groups || []) {
      notes.set(name, `${labels[component.status] || '结构证据'} · ${component.evidence}`);
    }
  }
  return notes;
}

function localArtifact(path) {
  const url = new URL(path, location.origin);
  if (url.origin !== location.origin || !url.pathname.startsWith('/artifacts/')) throw Error('部件清单地址无效。');
  return url.href;
}

function template(host) {
  host.innerHTML = `<div class="mi-header"><div><h3 id="machine-inspector-heading">零件</h3><p class="mi-family"></p></div><div class="mi-header-actions"><dl class="mi-counts" hidden></dl><a class="mi-archive" download title="每件单独导出，沿用总装坐标" hidden>单件 STEP</a></div></div>
    <p class="mi-status" role="status"></p>
    <details class="mi-evidence" hidden><summary>尺寸与识别依据</summary><ul></ul><a class="mi-input" target="_blank" rel="noopener" hidden>原图 ↗</a></details>
    <div class="mi-workarea" hidden>
      <div class="mi-browser">
        <label>搜索零件<input class="mi-query" type="search" aria-describedby="mi-filter-count"></label>
        <p id="mi-filter-count"></p><ul class="mi-groups" aria-label="部件分组"></ul>
      </div>
      <div class="mi-detail" hidden>
        <div class="mi-detail-head"><div><h4></h4><code class="mi-detail-id"></code></div><div class="mi-actions"><button class="mi-unmark" type="button" hidden>取消高亮</button><a class="mi-view" href="#viewport" hidden>三维定位</a><a class="mi-section-view" href="#viewport" title="在内部剖视中显示当前高亮" hidden>剖视定位</a></div></div>
        <p class="mi-group-note" hidden></p><dl class="mi-facts"></dl>
        <details class="mi-joints" hidden><summary>查看连接</summary><div></div></details>
        <div class="mi-parts-wrap" tabindex="0" aria-label="该组的命名独立实体"><table class="mi-parts"><thead><tr><th scope="col">独立实体</th><th scope="col">体积 / cm³</th></tr></thead><tbody></tbody></table></div>
      </div>
    </div>`;
}

export function mountMachineInspector(host, { onHighlight = () => {} } = {}) {
  template(host);
  const find = selector => host.querySelector(selector);
  const status = find('.mi-status'), body = find('.mi-workarea'), detail = find('.mi-detail'), filter = find('.mi-query');
  const rows = find('.mi-groups'), parts = find('.mi-parts tbody'), counts = find('.mi-counts');
  const viewLink = find('.mi-view'), sectionLink = find('.mi-section-view'), removeMark = find('.mi-unmark'), archive = find('.mi-archive');
  let request, groups = [], visible = [], selected, selectedPart, notes = new Map();
  let hasPreview = false, interfaces = [];
  const joints = find('.mi-joints');
  function showJoints() {
    const current = selectedPart || (selected.parts.length === 1 ? selected.parts[0] : null);
    const links = current ? interfaces.filter(link => link.a === current.name || link.b === current.name) : [];
    joints.hidden = !links.length;
    joints.querySelector('summary').textContent = '查看连接 · ' + links.length;
    joints.querySelector('div').replaceChildren(...links.map(link => {
      const other = link.a === current.name ? link.b : link.a;
      const button = element('button', '');
      button.type = 'button';
      button.dataset.mate = other;
      button.disabled = !hasPreview;
      const line = link.method === 'rolling_line';
      const value = line ? withUnit(link.length_mm, 'mm') : withUnit(link.area_mm2, 'mm²');
      button.append(element('span', other), element('strong', (line ? '滚道 ' : link.method === 'coaxial_pattern' ? '阵列 ' : '贴合 ') + value));
      button.title = '单独查看这两个实体';
      button.onclick = () => {
        removeMark.hidden = false;
        onHighlight([current.name,other], true);
      };
      return button;
    }));
  }

  function clearMark() {
    removeMark.hidden = true;
    viewLink.hidden = true;
    sectionLink.hidden = true;
    onHighlight([]);
  }

  function mark(names) {
    const marking = hasPreview && Boolean(names.length);
    removeMark.hidden = !marking;
    viewLink.hidden = !marking;
    sectionLink.hidden = !marking || !document.getElementById('view-section');
    onHighlight(marking ? names : []);
  }

  function showFacts() {
    const item = selectedPart || selected;
    detail.querySelector('h4').textContent = selected.label;
    find('.mi-detail-id').textContent = selectedPart ? item.name : item.id;
    const summary = find('.mi-group-note');
    const note = notes.get(selectedPart?.name) || notes.get(selected.id);
    summary.textContent = note || '';
    summary.hidden = !note;
    const entries = selectedPart ? [['成形方式', operations[item.operation] || item.operation || '—'],
      ['外包尺寸 X × Y × Z', boundsOf([item])], ['实体体积', withUnit(item.volume_mm3 / 1000, 'cm³')],
      ['表面积', withUnit(item.area_mm2 / 100, 'cm²')], ['实体有效性', item.solid_valid === true ? '通过' : item.solid_valid === false ? '有异常' : '未记录']]
      : [['独立实体', fmt(selected.parts.length)], ['外包尺寸 X × Y × Z', boundsOf(selected.parts)],
        ['实体有效性', `${fmt(selected.parts.filter(part => part.solid_valid).length)} / ${fmt(selected.parts.length)} 已通过`]];
    if (selected.role === 'rotating' || selected.role === 'stationary') entries.unshift(['结构角色', selected.role === 'rotating' ? '旋转部件' : '静止部件']);
    if (selected.id.endsWith('_bearing_rollers')) entries[0][1] = '滚子 · 装配位置';
    showJoints();
    facts(find('.mi-facts'), entries);
  }

  function showParts() {
    const match = visible.find(entry => entry.group === selected);
    const items = match?.parts || selected.parts;
    parts.replaceChildren(...items.map(part => {
      const row = document.createElement('tr');
      const name = document.createElement('td');
      const button = element('button', part.name);
      button.type = 'button';
      button.setAttribute('aria-pressed', String(selectedPart === part));
      button.addEventListener('click', () => {
        selectedPart = part;
        for (const other of parts.querySelectorAll('button')) other.setAttribute('aria-pressed', String(other === button));
        showFacts();
        mark([part.name]);
      });
      const sheet = element('button', '单件图');
      sheet.type = 'button';
      sheet.className = 'part-sheet';
      sheet.title = '打开 '+part.name+' 的单件图与检验表';
      sheet.onclick = () => {
        button.click();
        document.getElementById('drawing-panel')?.onpartdrawing?.(part.name);
      };
      name.append(button,sheet);
      row.append(name, element('td', fmt(part.volume_mm3 / 1000)));
      return row;
    }));
  }

  function choose(entry, highlight = false) {
    selected = entry?.group;
    selectedPart = undefined;
    detail.hidden = !selected;
    for (const button of rows.querySelectorAll('button')) button.setAttribute('aria-pressed', String(button.dataset.group === selected?.id));
    if (!selected) { clearMark(); return; }
    showFacts();
    showParts();
    if (highlight) mark(selected.parts.map(part => part.name));
  }

  function matching() {
    const tokens = filter.value.toLowerCase().trim().split(/\s+/).filter(Boolean);
    const fits = (...values) => tokens.every(token => values.join(' ').toLowerCase().includes(token));
    visible = groups.flatMap(group => {
      const items = fits(group.id, group.label) ? group.parts : group.parts.filter(part => fits(group.id, group.label, part.name, operations[part.operation] || part.operation));
      return items.length ? [{ group, parts: items }] : [];
    });
    find('#mi-filter-count').textContent = !tokens.length ? '' : visible.length ? `${fmt(visible.length)} 组` : '无匹配零件';
    rows.replaceChildren(...visible.map(entry => {
      const row = document.createElement('li');
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'mi-group';
      button.dataset.group = entry.group.id;
      button.append(element('span', entry.group.label), element('small', `${fmt(entry.parts.length)} 件`));
      button.addEventListener('click', () => choose(entry, true));
      row.append(button);
      return row;
    }));
    const retained = visible.find(entry => entry.group === selected);
    if (!retained || (selectedPart && !retained.parts.includes(selectedPart))) clearMark();
    if (!retained || !selectedPart || !retained.parts.includes(selectedPart)) choose(retained || visible[0]);
    else {
      for (const button of rows.querySelectorAll('button')) button.setAttribute('aria-pressed', String(button.dataset.group === selected.id));
      showParts();
    }
  }

  function clear() {
    request?.abort();
    request = undefined;
    groups = [];
    visible = [];
    selected = undefined;
    selectedPart = undefined;
    notes = new Map();
    interfaces = [];
    joints.open = false;
    hasPreview = false;
    clearMark();
    filter.value = '';
    rows.replaceChildren();
    parts.replaceChildren();
    counts.hidden = true;
    archive.hidden = true;
    archive.removeAttribute('href');
    detail.hidden = true;
    body.hidden = true;
    host.hidden = true;
  }

  async function show(result) {
    clear();
    if (!result) return;
    host.hidden = false;
    hasPreview = Boolean(result.files?.glb);
    status.dataset.error = 'false';
    const { title, evidence } = evidenceFor(result);
    find('.mi-family').textContent = title;
    const evidencePanel = find('.mi-evidence');
    evidencePanel.querySelector('ul').replaceChildren(...evidence.map(item => element('li', item)));
    const inputLink = find('.mi-input');
    inputLink.hidden = true;
    inputLink.removeAttribute('href');
    const source = result.files?.machine_input || result.files?.structure_input;
    if (source) {
      try {
        inputLink.href = localArtifact(source);
        inputLink.hidden = false;
      } catch { /* Only expose same-origin source artifacts. */ }
    }
    evidencePanel.hidden = !evidence.length && inputLink.hidden;
    evidencePanel.open = false;
    if (result.files?.parts_zip) {
      try {
        archive.href = localArtifact(result.files.parts_zip);
        archive.hidden = false;
      } catch { /* A result without a local archive can still show its component inventory. */ }
    }
    if (!result.files?.bom) { status.textContent = '无零件清单。'; return; }
    status.textContent = '正在读取零件…';
    const pending = new AbortController();
    request = pending;
    try {
      const response = await fetch(localArtifact(result.files.bom), { signal: pending.signal });
      if (!response.ok) throw Error(`部件清单读取失败（${response.status}）。`);
      const bom = await response.json();
      if (pending !== request) return;
      groups = packageParts(bom, result.machine?.components);
      notes = structureNotes(result);
      const links = result.machine?.geometry_verification?.connections?.interfaces;
      interfaces = Array.isArray(links) ? links : [];
      const headline = [['部件组', fmt(groups.length)], ['独立实体', fmt(bom.parts.length)]];
      if (interfaces.length) headline.push(['接触对', fmt(interfaces.length)]);
      facts(counts, headline);
      counts.hidden = false;
      status.textContent = '';
      body.hidden = false;
      matching();
    } catch (error) {
      if (pending === request && error.name !== 'AbortError') {
        status.dataset.error = 'true';
        status.textContent = error.message;
      }
    } finally {
      if (pending === request) request = undefined;
    }
  }

  filter.addEventListener('input', matching);
  removeMark.addEventListener('click', clearMark);
  sectionLink.addEventListener('click', () => document.getElementById('view-section')?.click());
  return { show, clear };
}
