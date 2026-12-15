const svgNamespace = 'http://www.w3.org/2000/svg';
const fullTurn = 2 * Math.PI;
const format = new Intl.NumberFormat('zh-CN', {maximumFractionDigits: 3});
const geometryNames = {line: '直线', arc: '圆弧', circle: '整圆'};
const constraintNames = {coincident: '端点重合', horizontal: '水平', vertical: '竖直', parallel: '平行', perpendicular: '垂直'};
const dimensionBasis = {
  concept_default: '默认值',
  user_entered: '手动输入',
  drawing_annotation: '草图标注',
  measured_annotation: '草图标注',
  annotation: '草图标注'
};

function element(tag, value) {
  const node = document.createElement(tag);
  node.textContent = value;
  return node;
}

function elSvg(tag, attrs) {
  const node = document.createElementNS(svgNamespace, tag);
  for (const [name, value] of Object.entries(attrs)) node.setAttribute(name, value);
  return node;
}

function number(value, suffix = '') {
  return Number.isFinite(value) ? format.format(value) + suffix : '—';
}

function localArtifact(href) {
  if (typeof href !== 'string' || !href) return null;
  try {
    const url = new URL(href, location.href);
    return url.origin === location.origin && url.pathname.startsWith('/artifacts/') ? url.href : null;
  } catch {
    return null;
  }
}

function assignArtifact(node, prop, href) {
  const artifact = localArtifact(href);
  if (artifact) node[prop] = artifact;
  else node.removeAttribute(prop);
  node.hidden = !artifact;
  return Boolean(artifact);
}

function isPoint(value) {
  return Array.isArray(value) && value.length === 2 && value.every(Number.isFinite);
}

function turn(angle) {
  return ((angle % fullTurn) + fullTurn) % fullTurn;
}

function arcCurve(start, mid, end) {
  const ux = mid[0] - start[0], uy = mid[1] - start[1];
  const vx = end[0] - start[0], vy = end[1] - start[1];
  const determinant = 2 * (ux * vy - uy * vx);
  if (Math.abs(determinant) < 1e-10) return null;
  const uSquared = ux * ux + uy * uy, vSquared = vx * vx + vy * vy;
  const cx = start[0] + (vy * uSquared - uy * vSquared) / determinant;
  const cy = start[1] + (ux * vSquared - vx * uSquared) / determinant;
  const radius = Math.hypot(start[0] - cx, start[1] - cy);
  const angle = ([x, y]) => Math.atan2(y - cy, x - cx);
  const initial = angle(start);
  const finish = turn(angle(end) - initial);
  const sweep = turn(angle(mid) - initial) < finish ? 1 : 0;
  const span = sweep ? finish : fullTurn - finish;
  if (!Number.isFinite(radius) || radius <= 0 || span < 1e-8) return null;
  const bounds = [start, mid, end];
  for (const cardinal of [0, Math.PI / 2, Math.PI, 3 * Math.PI / 2]) {
    const delta = turn(sweep ? cardinal - initial : initial - cardinal);
    if (delta <= span) bounds.push([cx + radius * Math.cos(cardinal), cy + radius * Math.sin(cardinal)]);
  }
  return {radius, sweep, span, bounds};
}

function vectorPreview(svg, profile) {
  svg.replaceChildren();
  const group = elSvg('g', {transform: 'scale(1 -1)'});
  const holes = Array.isArray(profile.holes) ? profile.holes : [];
  const loops = [profile.outer, ...holes];
  const bounds = [];
  const totals = {line: 0, arc: 0, circle: 0};
  for (const [loopIndex, entities] of loops.entries()) {
    if (!Array.isArray(entities)) continue;
    const outline = elSvg('g', {class: loopIndex === 0 ? 'hp-outer' : 'hp-inner'});
    for (const entity of entities) {
      if (!entity) continue;
      let shape;
      if (entity.kind === 'circle' && isPoint(entity.center) && Number.isFinite(entity.radius) && entity.radius > 0) {
        const [cx, cy] = entity.center, radius = entity.radius;
        bounds.push([cx - radius, cy - radius], [cx + radius, cy + radius]);
        shape = elSvg('circle', {cx, cy, r: radius});
      } else if (isPoint(entity.start) && isPoint(entity.end)) {
        const [sx, sy] = entity.start, [ex, ey] = entity.end;
        if (entity.kind === 'line') {
          bounds.push(entity.start, entity.end);
          shape = elSvg('line', {x1: sx, y1: sy, x2: ex, y2: ey});
        } else if (entity.kind === 'arc' && isPoint(entity.mid)) {
          const arc = arcCurve(entity.start, entity.mid, entity.end);
          if (arc) {
            const {radius, span, sweep} = arc;
            bounds.push(...arc.bounds);
            shape = elSvg('path', {d: `M ${sx} ${sy} A ${radius} ${radius} 0 ${+(span > Math.PI)} ${sweep} ${ex} ${ey}`});
          }
        }
      }
      if (shape) {
        totals[entity.kind] += 1;
        shape.setAttribute('vector-effect', 'non-scaling-stroke');
        outline.append(shape);
      }
    }
    group.append(outline);
  }
  let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
  for (const [x, y] of bounds) {
    minX = Math.min(minX, x); minY = Math.min(minY, y);
    maxX = Math.max(maxX, x); maxY = Math.max(maxY, y);
  }
  const width = maxX - minX, height = maxY - minY;
  const hasGeometry = width > 0 && height > 0;
  svg.toggleAttribute('hidden', !hasGeometry);
  if (hasGeometry) {
    const pad = Math.max(width, height) * .09;
    svg.setAttribute('viewBox', `${minX - pad} ${-maxY - pad} ${width + pad * 2} ${height + pad * 2}`);
    svg.append(group);
  }
  return {totals, holeCount: holes.length, hasGeometry};
}

function appendFact(list, label, value, basis) {
  const item = document.createElement('div');
  item.append(element('dt', label), element('dd', value));
  if (basis) item.append(element('dd', basis));
  list.append(item);
}

function showConstraints(list, records) {
  list.replaceChildren();
  const counts = new Map();
  for (const record of Array.isArray(records) ? records : []) {
    const label = constraintNames[record?.kind];
    if (!label) continue;
    const state = record.status === 'exact' ? '已满足' : '待核对';
    const key = `${label} · ${state}`;
    counts.set(key, (counts.get(key) || 0) + 1);
  }
  for (const [key, count] of counts) list.append(element('li', `${key} ${count} 条`));
}

export function mountHandProfile(host, {onRebuild} = {}) {
  host.classList.add('hand-profile-panel');
  host.innerHTML = `
    <div class="hp-header">
      <h3 id="hand-profile-heading">二维草图</h3>
      <div class="hp-downloads"><a class="hp-dxf" download hidden>DXF</a><a class="hp-json" download hidden>图元 JSON</a></div>
    </div>
    <div class="hp-comparison">
      <figure class="hp-figure">
        <figcaption>原图</figcaption>
        <div class="hp-stage"><img class="hp-source" alt="本次输入的手绘草图" hidden><p class="hp-source-missing" hidden>原图不可用</p></div>
      </figure>
      <figure class="hp-figure">
        <figcaption>
          <span>CAD 轮廓</span>
          <div class="hp-toggle" role="group" aria-label="轮廓预览方式" hidden>
            <button class="hp-vector-mode" type="button" aria-pressed="true">矢量</button><button class="hp-overlay-mode" type="button" aria-pressed="false">叠加原图</button>
          </div>
        </figcaption>
        <div class="hp-stage hp-drawing">
          <svg class="hp-vector" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="以毫米为单位的 CAD 外轮廓与开孔" hidden></svg>
          <img class="hp-overlay" alt="提取的 CAD 轮廓叠加在手绘草图上" hidden>
        </div>
      </figure>
    </div>
    <dl class="hp-facts"></dl>
    <details class="hp-constraints" hidden><summary>拟合与约束</summary><p class="hp-summary"></p><ul></ul></details>
    <details class="hp-adjust" hidden>
      <summary>改尺寸</summary>
      <form class="hp-form">
        <label>宽度（mm）<input name="width_mm" type="number" min="0" step="any" required></label>
        <label>厚度（mm）<input name="thickness_mm" type="number" min="0" step="any" required></label>
        <button type="submit">重建</button>
      </form>
      <p class="hp-adjust-note"></p>
      <p class="hp-status" role="status" aria-live="polite" hidden></p>
    </details>`;
  const find = selector => host.querySelector(selector);
  const source = find('.hp-source'), overlay = find('.hp-overlay'), vector = find('.hp-vector');
  const toggle = find('.hp-toggle'), vectorMode = find('.hp-vector-mode'), overlayMode = find('.hp-overlay-mode');
  const form = find('.hp-form'), edit = find('.hp-adjust'), formStatus = find('.hp-status');
  const width = form.elements.namedItem('width_mm'), thickness = form.elements.namedItem('thickness_mm');
  const submit = form.querySelector('button[type=submit]');
  const summary = find('.hp-summary'), constraints = find('.hp-constraints');
  const facts = find('.hp-facts');
  let version = 0, measurements, showVector = false;

  function switchPreview(mode) {
    const showOverlay = mode === 'overlay' && !toggle.hidden;
    overlay.hidden = !showOverlay;
    vector.toggleAttribute('hidden', showOverlay || !showVector);
    vectorMode.setAttribute('aria-pressed', String(!showOverlay));
    overlayMode.setAttribute('aria-pressed', String(showOverlay));
  }

  function clear() {
    version += 1;
    measurements = undefined;
    host.hidden = true;
    edit.open = false;
    constraints.open = false;
    source.removeAttribute('src');
    overlay.removeAttribute('src');
    vector.replaceChildren();
    toggle.hidden = true;
    showVector = false;
    switchPreview('vector');
    submit.disabled = false;
    width.disabled = false;
    thickness.disabled = false;
    formStatus.hidden = true;
    formStatus.textContent = '';
  }

  function updateHeight() {
    if (!measurements) return;
    const input = width.valueAsNumber;
    const implied = measurements.height_mm * input / measurements.width_mm;
    find('.hp-adjust-note').textContent = `等比高度 ${number(implied, ' mm')}`;
  }

  function show(result) {
    clear();
    const profile = result?.hand_profile;
    if (!profile?.profile || !profile.measurements) return;
    const files = result.files || {};
    measurements = profile.measurements;
    const {width_mm, height_mm, thickness_mm, scale_basis, thickness_basis} = measurements;
    assignArtifact(find('.hp-dxf'), 'href', files.profile_dxf);
    assignArtifact(find('.hp-json'), 'href', files.profile_json);
    find('.hp-source-missing').hidden = assignArtifact(source, 'src', files.profile_input);
    toggle.hidden = !assignArtifact(overlay, 'src', files.profile_overlay);
    const {totals, holeCount, hasGeometry} = vectorPreview(vector, profile.profile);
    showVector = hasGeometry;
    switchPreview('vector');
    facts.replaceChildren();
    appendFact(facts, '宽度', number(width_mm, ' mm'), dimensionBasis[scale_basis]);
    appendFact(facts, '高度', number(height_mm, ' mm'), '按图比例');
    appendFact(facts, '厚度', number(thickness_mm, ' mm'), dimensionBasis[thickness_basis]);
    const groups = Object.entries(totals).filter(([, value]) => value > 0);
    const geometry = groups.map(([name, count]) => `${geometryNames[name]} ${count}`);
    if (holeCount) geometry.push(`闭合孔 ${holeCount}`);
    if (Number.isFinite(profile.fit?.rms_error_px)) geometry.push(`拟合误差（RMS）${number(profile.fit.rms_error_px, ' px')}`);
    summary.textContent = geometry.join(' · ');
    summary.hidden = !geometry.length;
    showConstraints(constraints.querySelector('ul'), profile.constraints);
    constraints.hidden = !geometry.length && !constraints.querySelector('li');
    width.value = width_mm;
    thickness.value = thickness_mm;
    updateHeight();
    edit.hidden = typeof onRebuild !== 'function';
    host.hidden = false;
  }

  source.addEventListener('error', () => {
    if (host.hidden) return;
    source.hidden = true;
    find('.hp-source-missing').hidden = false;
  });
  overlay.addEventListener('error', () => {
    if (host.hidden) return;
    toggle.hidden = true;
    switchPreview('vector');
  });
  vectorMode.addEventListener('click', () => switchPreview('vector'));
  overlayMode.addEventListener('click', () => switchPreview('overlay'));
  width.addEventListener('input', updateHeight);
  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (!measurements || typeof onRebuild !== 'function' || submit.disabled) return;
    const width_mm = width.valueAsNumber, thickness_mm = thickness.valueAsNumber;
    formStatus.hidden = false;
    formStatus.dataset.error = 'false';
    if (!(width_mm > 0 && thickness_mm > 0 && Number.isFinite(width_mm) && Number.isFinite(thickness_mm))) {
      formStatus.textContent = '请填写大于零的宽度和厚度。';
      formStatus.dataset.error = 'true';
      return;
    }
    if (width_mm === measurements.width_mm && thickness_mm === measurements.thickness_mm) {
      formStatus.textContent = '当前尺寸未改动。';
      return;
    }
    const activeVersion = version;
    submit.disabled = true;
    width.disabled = true;
    thickness.disabled = true;
    formStatus.textContent = '正在重建…';
    try {
      await onRebuild({width_mm, thickness_mm});
      if (version === activeVersion) formStatus.hidden = true;
    } catch (error) {
      if (version === activeVersion) {
        formStatus.dataset.error = 'true';
        formStatus.textContent = error.message || '未能重建，请重试。';
      }
    } finally {
      if (version === activeVersion) {
        submit.disabled = false;
        width.disabled = false;
        thickness.disabled = false;
      }
    }
  });
  clear();
  return {show, clear};
}
