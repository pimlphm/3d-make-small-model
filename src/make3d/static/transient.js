import {fetchStudy} from './analysis-fetch.js';
const stageTints = { startup: '#edf2fa', 'ramp-up': '#e2f1fa', steady: '#e5f2eb', 'ramp-down': '#faefdc', settle: '#f2edf7' };
const tone = { rpm: '#245c79', x: '#367967', y: '#a7475a' };
const number = new Intl.NumberFormat('zh-CN', { maximumSignificantDigits: 5 });
function fmt(value) {
  if (!Number.isFinite(value)) return '—';
  const magnitude = Math.abs(value);
  return magnitude && (magnitude < .001 || magnitude >= 1e7) ? value.toExponential(2) : number.format(value);
}
const withUnit = (value, unit) => `${fmt(value)} ${unit}`;
const labelFor = probe => probe.label ? `${probe.id} · ${probe.label}` : probe.id;

function template(host) {
  host.innerHTML = `<h4 id="transient-heading">启停仿真</h4>
    <p class="tv-status" role="status"></p>
    <div class="tv-dashboard" hidden>
      <dl class="tv-scores"></dl>
      <div class="tv-toolbar">
        <button class="tv-play" type="button">播放</button>
        <div class="tv-scrub"><label for="transient-position">时间</label><output for="transient-position"></output><input id="transient-position" type="range" min="0" step="1"></div>
        <button class="tv-reset" type="button">回到起点</button>
      </div>
      <div class="tv-workarea">
        <div class="tv-cursor">
          <p class="tv-phase"></p>
          <label>虚拟测点<select class="tv-probe"></select></label>
          <p class="tv-probe-location"></p>
          <dl class="tv-readings"></dl>
        </div>
        <div class="tv-plot-stack">
          <figure class="tv-plot" data-tv-plot="rpm"><figcaption>转速 <span>rpm</span></figcaption><div class="tv-plot-frame"><canvas role="img" aria-label="瞬态计算转速时程"></canvas><span class="tv-plot-cursor"></span></div></figure>
          <figure class="tv-plot" data-tv-plot="disp_rms_um"><figcaption>位移 RMS <span>µm</span></figcaption><div class="tv-plot-frame"><canvas role="img" aria-label="虚拟测点径向位移 RMS 时程"></canvas><span class="tv-plot-cursor"></span></div></figure>
          <figure class="tv-plot" data-tv-plot="velocity_rms_mm_s"><figcaption>振动速度 RMS <span>mm/s</span></figcaption><div class="tv-plot-frame"><canvas role="img" aria-label="虚拟测点径向振动速度 RMS 时程"></canvas><span class="tv-plot-cursor"></span></div></figure>
        </div>
      </div>
      <div class="tv-nav"><div class="tv-stages" role="group" aria-label="工况"></div></div>
      <div class="tv-nav" aria-label="回放与定位">
        <label>倍速 <select class="tv-rate"><option value="0.25">0.25×</option><option value="0.5">0.5×</option><option value="1" selected>1×</option><option value="2">2×</option></select></label>
        <button class="tv-displacement-peak" type="button" title="跳到位移峰值">位移峰值</button>
        <button class="tv-velocity-peak" type="button" title="跳到振动速度峰值">速度峰值</button>
        <a class="tv-link" href="#viewport">查看三维</a>
      </div>
      <div class="tv-motion">
        <figure><figcaption>横向位移 <span>X 绿，Y 红（µm）</span></figcaption><canvas class="tv-wave" role="img" aria-label="当前仿真时刻附近的横向位移预览波形"></canvas></figure>
        <figure><figcaption>轴心轨迹 <span>X–Y（µm）</span></figcaption><canvas class="tv-orbit" role="img" aria-label="由连续瞬态输出得到的局部轴心轨迹"></canvas></figure>
      </div>
      <div class="tv-downloads fe-links" hidden></div>
      <details class="tv-assumptions"><summary>计算依据</summary><ul></ul></details>
    </div>`;
}

function element(tag, text) {
  const node = document.createElement(tag);
  node.textContent = text;
  return node;
}

function list(container, entries, grouped = false) {
  container.replaceChildren();
  for (const [key, value, note] of entries) {
    const terms = [element('dt', key), element('dd', value)];
    if (!grouped) { container.append(...terms); continue; }
    const box = document.createElement('div');
    box.append(...terms);
    if (note) box.append(element('p', note));
    container.append(box);
  }
}

function nearest(time, value) {
  let left = 0;
  let right = time.length - 1;
  while (right - left > 1) {
    const mid = (left + right) >> 1;
    if (time[mid] < value) left = mid;
    else right = mid;
  }
  return value - time[left] <= time[right] - value ? left : right;
}

function maximumIndex(values) {
  return values.reduce((peak, value, i) => value > values[peak] ? i : peak, 0);
}

function prepare(data) {
  const { timeline, animation, probes, summary, stages } = data;
  if (!timeline?.time_s?.length || timeline.time_s.length < 2 || !Array.isArray(probes) || !probes.length
      || !animation?.time_s?.length || !Array.isArray(stages) || !summary) throw Error('缺少可回放的瞬态测点数据。');
  const time = timeline.time_s;
  if (time.length !== timeline.rpm.length || time.length !== timeline.phase_rad.length || time.at(-1) <= time[0]
      || !animation.node_ids?.length || animation.time_s.length !== animation.x_um.length
      || animation.time_s.length !== animation.y_um.length) throw Error('瞬态采样轴或节点记录不完整。');
  const peaks = new Map();
  for (const probe of probes) {
    const signal = timeline.probes[probe.id];
    if (!signal || ['x_um','y_um','vx_mm_s','vy_mm_s','disp_rms_um','velocity_rms_mm_s'].some(key => signal[key]?.length !== time.length)) {
      throw Error('虚拟测点信号与仿真时间轴不一致。');
    }
    peaks.set(probe.id, { displacement: maximumIndex(signal.disp_rms_um), velocity: maximumIndex(signal.velocity_rms_mm_s),
      orbit: signal.x_um.reduce((max, x, i) => Math.max(max, Math.hypot(x, signal.y_um[i])), 0) });
  }
  let nodePeak = 0;
  animation.x_um.forEach((frame, i) => frame.forEach((x, j) => { nodePeak = Math.max(nodePeak, Math.hypot(x, animation.y_um[i][j])); }));
  if (!Number.isFinite(nodePeak)) throw Error('节点位移含无效采样。');
  return { ...data, time, first: time[0], last: time.at(-1), firstProbe: probes.find(probe => probe.id === summary.peak_rms_probe_id) || probes[0], peaks, nodePeak };
}

function fit(canvas) {
  const { clientWidth: width, clientHeight: height } = canvas;
  if (!width || !height) return;
  const dpr = Math.min(2, window.devicePixelRatio || 1);
  const w = Math.round(width * dpr), h = Math.round(height * dpr);
  if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
  const ctx = canvas.getContext('2d');
  if (!ctx) return;
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, width, height);
  ctx.font = '10px system-ui, sans-serif';
  return { ctx, width, height };
}

function segment(ctx, x1, y1, x2, y2, color) {
  ctx.strokeStyle = color;
  ctx.beginPath();
  ctx.moveTo(x1, y1);
  ctx.lineTo(x2, y2);
  ctx.stroke();
}

function axis({ ctx, width, height }, x0, x1, y0, y1, stageBands = []) {
  const left = 47, right = width - 13, top = 8, bottom = height - 25;
  const mapX = value => left + (value - x0) * (right - left) / (x1 - x0);
  const mapY = value => bottom - (value - y0) * (bottom - top) / (y1 - y0);
  for (const stage of stageBands) {
    ctx.fillStyle = stageTints[stage.id] || '#edf2f5';
    ctx.fillRect(mapX(stage.start_s), top, mapX(stage.end_s) - mapX(stage.start_s), bottom - top);
  }
  ctx.fillStyle = '#49626f';
  ctx.textBaseline = 'middle';
  ctx.textAlign = 'right';
  ctx.lineWidth = 1;
  for (let i = 0; i <= 3; i++) {
    const value = y0 + i * (y1 - y0) / 3;
    segment(ctx, left, mapY(value), right, mapY(value), '#dae4eb');
    ctx.fillText(fmt(value), left - 5, mapY(value));
  }
  const ticks = width < 360 ? 3 : 4;
  for (let i = 0; i <= ticks; i++) {
    const value = x0 + i * (x1 - x0) / ticks;
    const pixel = mapX(value);
    segment(ctx, pixel, top, pixel, bottom, '#dae4eb');
    ctx.textAlign = i === 0 ? 'left' : i === ticks ? 'right' : 'center';
    ctx.fillText(`${fmt(value)} s`, pixel, bottom + 11);
  }
  segment(ctx, left, bottom, right, bottom, '#96aebb');
  return { left, right, top, bottom, mapX, mapY, timeAt: x => x0 + (x - left) / (right - left) * (x1 - x0) };
}

function trace(ctx, time, values, scale, color, start = 0, end = time.length - 1) {
  ctx.beginPath();
  ctx.strokeStyle = color;
  ctx.lineWidth = 1.6;
  for (let i = start; i <= end; i++) {
    const x = scale.mapX(time[i]), y = scale.mapY(values[i]);
    if (i === start) ctx.moveTo(x, y);
    else ctx.lineTo(x, y);
  }
  ctx.stroke();
}

function drawTrend(plot, view, values) {
  const frame = fit(plot.canvas);
  if (!frame) return;
  const topValue = Math.max(values[maximumIndex(values)] * 1.10, 1e-8);
  plot.scale = axis(frame, view.first, view.last, 0, topValue, view.stages);
  trace(frame.ctx, view.time, values, plot.scale, plot.color);
  plot.cursor.style.top = `${plot.scale.top}px`;
  plot.cursor.style.height = `${plot.scale.bottom - plot.scale.top}px`;
}

function drawMotion(wave, orbit, view, current, signal, peak) {
  const time = view.time;
  const halfWindow = .075;
  const mid = time[current];
  const start = nearest(time, Math.min(mid - halfWindow, view.last - 2 * halfWindow));
  const end = Math.max(start + 1, nearest(time, mid + halfWindow + Math.max(0, halfWindow - mid)));
  const displacement = Math.max(peak.orbit * 1.05, 1e-8);
  const waveFrame = fit(wave);
  if (waveFrame) {
    const scale = axis(waveFrame, time[start], time[end], -displacement, displacement);
    trace(waveFrame.ctx, time, signal.x_um, scale, tone.x, start, end);
    trace(waveFrame.ctx, time, signal.y_um, scale, tone.y, start, end);
    const x = scale.mapX(mid);
    waveFrame.ctx.setLineDash([3, 4]);
    segment(waveFrame.ctx, x, scale.top, x, scale.bottom, '#a04a50');
    waveFrame.ctx.setLineDash([]);
  }
  const plane = fit(orbit);
  if (!plane) return;
  const { ctx, width, height } = plane;
  const cx = width / 2, cy = height / 2 - 3;
  const radius = (Math.min(width, height) - 44) / 2;
  const x = value => cx + radius * value / displacement;
  const y = value => cy - radius * value / displacement;
  segment(ctx, cx - radius, cy, cx + radius, cy, '#c6d5df');
  segment(ctx, cx, cy - radius, cx, cy + radius, '#c6d5df');
  ctx.fillStyle = '#49626f';
  ctx.fillText('X', cx + radius + 6, cy + 4);
  ctx.fillText('Y', cx + 4, cy - radius - 2);
  ctx.textAlign = 'center';
  ctx.fillText(`±${withUnit(displacement, 'µm')}`, cx, height - 9);
  ctx.strokeStyle = tone.rpm;
  ctx.lineWidth = 1.6;
  ctx.beginPath();
  for (let i = start; i <= current; i++) {
    if (i === start) ctx.moveTo(x(signal.x_um[i]), y(signal.y_um[i]));
    else ctx.lineTo(x(signal.x_um[i]), y(signal.y_um[i]));
  }
  ctx.stroke();
  ctx.beginPath();
  ctx.arc(x(signal.x_um[current]), y(signal.y_um[current]), 4, 0, 2 * Math.PI);
  ctx.fillStyle = '#a45334';
  ctx.fill();
}

export function mountTransient(host, { onFrame = () => {}, onClear = () => {} } = {}) {
  template(host);
  const find = selector => host.querySelector(selector);
  const dashboard = find('.tv-dashboard'), status = find('.tv-status'), play = find('.tv-play');
  const slider = find('#transient-position'), timer = find('output'), selector = find('.tv-probe');
  const phaseLabel = find('.tv-phase'), wave = find('.tv-wave'), orbit = find('.tv-orbit');
  const stages = find('.tv-stages'), rate = find('.tv-rate');
  const plots = [...host.querySelectorAll('[data-tv-plot]')].map((section, i) => ({ key: section.dataset.tvPlot,
    canvas: section.querySelector('canvas'), cursor: section.querySelector('.tv-plot-cursor'), color: [tone.rpm,tone.x,tone.y][i] }));
  let view, probe, request, animation = 0, current = 0, elapsed = 0, lastFrame = 0;

  function phaseAt(time) { return view.stages.find(stage => time < stage.end_s) || view.stages.at(-1); }
  function signal() { return view.timeline.probes[probe.id]; }

  function setPlayLabel() {
    play.textContent = animation ? '暂停' : view && current === view.time.length - 1 ? '重播' : '播放';
    const button = document.getElementById('motion-play');
    if (button) {
      button.textContent=play.textContent;
      button.dispatchEvent(new CustomEvent('playback',{detail:Boolean(animation)}));
    }
  }

  function stop() {
    cancelAnimationFrame(animation);
    animation = 0;
    setPlayLabel();
  }

  function present() {
    const time = view.time[current], rpm = view.timeline.rpm[current], phase = phaseAt(time);
    const source = signal();
    timer.value = withUnit(time, 's');
    slider.value = String(current);
    slider.setAttribute('aria-valuetext', `${timer.value} · ${fmt(rpm)} rpm`);
    phaseLabel.textContent = `${phase?.label || '运行'} · ${withUnit(rpm, 'rpm')}`;
    for (const button of stages.children) button.setAttribute('aria-pressed', String(phase?.id === button.dataset.phase));
    list(find('.tv-readings'), [['X 位移', withUnit(source.x_um[current], 'µm')], ['Y 位移', withUnit(source.y_um[current], 'µm')],
      ['X 速度', withUnit(source.vx_mm_s[current], 'mm/s')], ['Y 速度', withUnit(source.vy_mm_s[current], 'mm/s')],
      ['位移 RMS', withUnit(source.disp_rms_um[current], 'µm')], ['速度 RMS', withUnit(source.velocity_rms_mm_s[current], 'mm/s')]]);
    for (const plot of plots) if (plot.scale) plot.cursor.style.left = `${plot.scale.mapX(time)}px`;
    drawMotion(wave, orbit, view, current, source, view.peaks.get(probe.id));
  }

  function update3D() {
    const { timeline, animation: nodes } = view;
    const time = view.time[current];
    const index = nearest(nodes.time_s, time);
    const stage = phaseAt(time);
    onFrame({ time_s: time, rpm: timeline.rpm[current], phase_rad: timeline.phase_rad[current], stage: stage?.id, stage_label: stage?.label,
      stations_m: nodes.stations_m, nodes_m: nodes.nodes_m, mesh_parts: nodes.mesh_parts, support_nodes: nodes.support_nodes, node_ids: nodes.node_ids,
      x_um: nodes.x_um[index], y_um: nodes.y_um[index], max_deflection_um: view.nodePeak, probe_node: probe.node, probe_id: probe.id });
  }

  function pointAt(index) {
    current = index;
    present();
    update3D();
  }

  function seek(index) {
    if (!view) return;
    stop();
    pointAt(Math.min(view.time.length - 1, Math.max(0, index)));
    setPlayLabel();
  }

  function draw() {
    if (!view) return;
    const source = signal();
    for (const plot of plots) drawTrend(plot, view, plot.key === 'rpm' ? view.timeline.rpm : source[plot.key]);
    present();
  }

  function tick(now) {
    elapsed += Math.max(0, Math.min(100, now - lastFrame)) * Number(rate.value) / 1000;
    lastFrame = now;
    const next = nearest(view.time, elapsed);
    if (next !== current) pointAt(next);
    if (elapsed >= view.last) { stop(); return; }
    animation = requestAnimationFrame(tick);
  }

  function pickProbe() {
    probe = view.probes.find(item => item.id === selector.value) || view.firstProbe;
    selector.title = labelFor(probe);
    const detail = [`节点 ${probe.node}`];
    if (Number.isFinite(probe.station_m)) detail.push(`轴向 ${withUnit(probe.station_m, 'm')}`);
    find('.tv-probe-location').textContent = detail.join(' · ');
    const values = signal(), peaks = view.peaks.get(probe.id);
    list(find('.tv-scores'), [['最高转速', withUnit(view.summary.max_rpm, 'rpm')],
      ['位移 RMS 峰值', withUnit(values.disp_rms_um[peaks.displacement], 'µm'), withUnit(view.time[peaks.displacement], 's')],
      ['速度 RMS 峰值', withUnit(values.velocity_rms_mm_s[peaks.velocity], 'mm/s'), withUnit(view.time[peaks.velocity], 's')]], true);
    draw();
    update3D();
  }

  function fill() {
    const { probes, summary, assumptions, files } = view;
    selector.replaceChildren(...probes.map(item => new Option(labelFor(item), item.id)));
    selector.value = view.firstProbe.id;
    stages.replaceChildren(...view.stages.map(stage => {
      const button = element('button', stage.label);
      button.type = 'button';
      button.className = 'tv-stage';
      button.dataset.phase = stage.id;
      button.style.setProperty('--tv-tint', stageTints[stage.id] || '#edf2f5');
      button.addEventListener('click', () => seek(nearest(view.time, stage.start_s)));
      return button;
    }));
    const notes = [...(assumptions || [])];
    if (view.equation) notes.unshift(view.equation);
    if (Number.isFinite(summary.sample_rate_hz)) notes.push(`积分输出频率 ${withUnit(summary.sample_rate_hz, 'Hz')}。`);
    if (Number.isFinite(summary.preview_rate_hz)) notes.push(`当前回放使用 ${withUnit(summary.preview_rate_hz, 'Hz')} 带限预览。`);
    if (Number.isFinite(summary.rms_window_s)) notes.push(`RMS 时间窗 ${withUnit(summary.rms_window_s, 's')}。`);
    notes.push('横向位移全程按同一倍率放大。转动姿态以 1/100 速显示。大型装配播放时简化叶片显示网格，暂停恢复细节。');
    if (Number.isFinite(summary.max_balance_residual)) notes.push(`最大归一化动力平衡残差 ${summary.max_balance_residual.toExponential(2)}。`);
    if (Number.isFinite(summary.time_step_refinement_relative)) notes.push(`时间步加密后，核验指标相对差异 ${withUnit(summary.time_step_refinement_relative * 100, '%')}。`);
    if (view.source_model_sha256) notes.push(`有限元源模型 SHA-256 ${view.source_model_sha256}。`);
    find('.tv-assumptions ul').replaceChildren(...notes.map(note => element('li', note)));
    const links = find('.tv-downloads');
    links.replaceChildren();
    if (files?.probes_npz) {
      const link = element('a', '测点时程 NPZ');
      link.href = files.probes_npz;
      link.download = '';
      links.append(link);
    }
    links.hidden = !links.childElementCount;
    slider.max = String(view.time.length - 1);
    dashboard.hidden = false;
    pickProbe();
    setPlayLabel();
  }

  function clear() {
    request?.abort();
    request = undefined;
    stop();
    view = undefined;
    probe = undefined;
    current = 0;
    for (const plot of plots) plot.scale = undefined;
    dashboard.hidden = true;
    host.hidden = true;
    onClear();
  }

  async function show(model, { jobId } = {}) {
    clear();
    if (model?.status !== 'complete') return;
    host.hidden = false;
    status.dataset.error = 'false';
    if (model.model_type !== 'shaft-beam') { status.textContent = '启停仿真需要轴系模型。'; return; }
    const id = jobId || model.source_job_id;
    if (!id) { status.textContent = '缺少仿真记录。'; return; }
    status.textContent = '正在计算启停振动…';
    const pending = new AbortController();
    request = pending;
    try {
      const response = await fetchStudy(`/api/jobs/${encodeURIComponent(id)}/transient`, { signal: pending.signal });
      const data = await response.json();
      if (!response.ok || data.status !== 'complete') throw Error(data.error || data.message || '启停仿真未完成。');
      if (pending !== request) return;
      view = prepare(data);
      fill();
      status.textContent = `${withUnit(view.summary.duration_s, 's')}，${view.probes.length} 个虚拟测点`;
    } catch (error) {
      if (pending === request && error.name !== 'AbortError') {
        dashboard.hidden = true;
        status.dataset.error = 'true';
        status.textContent = error.message;
      }
    } finally {
      if (pending === request) request = undefined;
    }
  }

  play.addEventListener('click', () => {
    if (!view) return;
    if (animation) { stop(); return; }
    if (current === view.time.length - 1) seek(0);
    elapsed = view.time[current];
    lastFrame = performance.now();
    animation = requestAnimationFrame(tick);
    setPlayLabel();
  });
  find('.tv-reset').addEventListener('click', () => seek(0));
  slider.addEventListener('input', () => seek(slider.valueAsNumber));
  selector.addEventListener('change', pickProbe);
  find('.tv-displacement-peak').addEventListener('click', () => seek(view.peaks.get(probe.id).displacement));
  find('.tv-velocity-peak').addEventListener('click', () => seek(view.peaks.get(probe.id).velocity));
  const observer = new ResizeObserver(draw);
  for (const plot of plots) {
    observer.observe(plot.canvas);
    plot.canvas.addEventListener('click', event => {
      if (!view || !plot.scale) return;
      seek(nearest(view.time, plot.scale.timeAt(event.clientX - plot.canvas.getBoundingClientRect().left)));
    });
  }
  return { show, clear, stop };
}
