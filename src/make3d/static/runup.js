import {fetchStudy} from './analysis-fetch.js';
const SWEEP_PLAYBACK_MS = 12000;
const MAX_PLAYBACK_HZ = 2.4;
const TWO_PI = 2 * Math.PI;
const integer = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 0 });
const significant = new Intl.NumberFormat('zh-CN', { maximumSignificantDigits: 4 });
const format = (value, unit) => `${significant.format(value)} ${unit}`;

function template(host) {
  host.innerHTML = `<h4 id="runup-heading">稳态响应</h4>
    <p class="runup-status" role="status"></p>
    <div class="runup-body" hidden>
      <div class="runup-controls">
        <button class="runup-play" type="button">播放</button>
        <div class="runup-scrubber">
          <label for="runup-speed">转速</label>
          <output for="runup-speed" class="runup-speed-value"></output>
          <input id="runup-speed" type="range" min="0" step="1">
        </div>
        <button type="button" class="runup-peak" title="跳到峰值">峰值</button>
      </div>
      <dl class="runup-metrics">
        <div><dt>测点振幅</dt><dd class="runup-probe"></dd></div>
        <div><dt>扫速峰值</dt><dd class="runup-max"></dd><p class="runup-max-speed"></p></div>
        <div><dt>首阶固有频率</dt><dd class="runup-first"></dd></div>
        <div class="runup-fan" hidden><dt>叶尖线速度</dt><dd class="runup-tip"></dd></div>
        <div class="runup-fan" hidden><dt>叶片通过频率</dt><dd class="runup-passing"></dd></div>
      </dl>
      <div class="runup-plots">
        <figure class="runup-figure">
          <figcaption>轴心振动 <span class="runup-gain"></span></figcaption>
          <canvas class="runup-shaft" role="img" aria-label="计算的轴心横向变形和探针轨迹"></canvas>
        </figure>
        <figure class="runup-figure">
          <figcaption>振幅与转速</figcaption>
          <canvas class="runup-chart" role="img" aria-label="探针振幅随转速变化的曲线"></canvas>
        </figure>
      </div>
      <details class="runup-scope"><summary>计算依据</summary><ul></ul></details>
    </div>`;
}

function canvasFrame(canvas) {
  const width = canvas.clientWidth;
  const height = canvas.clientHeight;
  if (!width || !height) return;
  const density = Math.min(window.devicePixelRatio || 1, 2);
  const pixelWidth = Math.round(width * density);
  const pixelHeight = Math.round(height * density);
  if (canvas.width !== pixelWidth || canvas.height !== pixelHeight) {
    canvas.width = pixelWidth;
    canvas.height = pixelHeight;
  }
  const ctx = canvas.getContext('2d');
  ctx.setTransform(density, 0, 0, density, 0, 0);
  ctx.clearRect(0, 0, width, height);
  ctx.font = '11px system-ui, sans-serif';
  return { ctx, width, height };
}

function line(ctx, x0, y0, x1, y1) {
  ctx.beginPath();
  ctx.moveTo(x0, y0);
  ctx.lineTo(x1, y1);
  ctx.stroke();
}

function mark(ctx, x, y, radius, color) {
  ctx.beginPath();
  ctx.arc(x, y, radius, 0, TWO_PI);
  ctx.fillStyle = color;
  ctx.fill();
}

function curve(ctx, points, x, y) {
  ctx.beginPath();
  points.forEach((point, index) => {
    if (index === 0) ctx.moveTo(x(point), y(point));
    else ctx.lineTo(x(point), y(point));
  });
  ctx.stroke();
}

function sampleAt(sweep, rpm) {
  const { rpm: speeds, samples, probe_um: amplitudes } = sweep;
  let low = 0;
  let high = speeds.length - 1;
  while (high - low > 1) {
    const mid = (high + low) >> 1;
    if (speeds[mid] > rpm) high = mid;
    else low = mid;
  }
  const fraction = Math.max(0, Math.min(1, (rpm - speeds[low]) / (speeds[high] - speeds[low])));
  const interpolate = (a, b) => a + fraction * (b - a);
  const field = (key, node) => interpolate(samples[low][key][node], samples[high][key][node]);
  const displacement = (key, node, phase) => field(`${key}_real_m`, node) * Math.cos(phase)
    - field(`${key}_imag_m`, node) * Math.sin(phase);
  const probe = sweep.summary.probe_node;
  return {
    amplitude: interpolate(amplitudes[low], amplitudes[high]), displacement,
    peakPhase: -Math.atan2(field('x_imag_m', probe), field('x_real_m', probe)),
  };
}

function drawChart(canvas, view, rpm, amplitude) {
  const frame = canvasFrame(canvas);
  if (!frame) return;
  const { ctx, width, height } = frame;
  const { sweep, maxAmplitude } = view;
  const left = 52, right = width - 22, top = 20, bottom = height - 32;
  const max = Math.max(maxAmplitude * 1.12, 1e-9);
  const x = value => left + (right - left) * (value / view.maxRpm);
  const y = value => bottom - (bottom - top) * value / max;
  ctx.lineWidth = 1;
  ctx.fillStyle = '#4b6259';
  ctx.textBaseline = 'middle';
  for (let index = 0; index <= 3; index++) {
    const tick = max * index / 3;
    ctx.strokeStyle = '#dce7df';
    line(ctx, left, y(tick), right, y(tick));
    ctx.textAlign = 'right';
    const tickLabel = tick !== 0 && (tick < .01 || tick >= 1e4) ? tick.toExponential(1) : significant.format(tick);
    ctx.fillText(tickLabel, left - 7, y(tick));
  }
  const steps = width < 360 ? 3 : 4;
  for (let index = 0; index <= steps; index++) {
    const tick = view.maxRpm * index / steps;
    ctx.textAlign = index === 0 ? 'left' : index === steps ? 'right' : 'center';
    ctx.fillText(integer.format(tick), x(tick), bottom + 12);
  }
  ctx.textAlign = 'left';
  ctx.fillText('µm', 8, 9);
  ctx.textAlign = 'right';
  ctx.fillText('rpm', right, height - 5);

  ctx.beginPath();
  ctx.moveTo(x(0), bottom);
  sweep.rpm.forEach((speed, i) => ctx.lineTo(x(speed), y(sweep.probe_um[i])));
  ctx.lineTo(x(view.maxRpm), bottom);
  ctx.closePath();
  ctx.fillStyle = '#e2eee5';
  ctx.fill();
  ctx.strokeStyle = '#2f785e';
  ctx.lineWidth = 2;
  curve(ctx, view.indices, i => x(sweep.rpm[i]), i => y(sweep.probe_um[i]));

  ctx.strokeStyle = '#8c5e32';
  ctx.lineWidth = 1;
  ctx.setLineDash([4, 4]);
  line(ctx, x(rpm), top, x(rpm), bottom);
  ctx.setLineDash([]);
  mark(ctx, x(sweep.summary.peak_rpm), y(sweep.summary.peak_um), 3.5, '#347c64');
  mark(ctx, x(rpm), y(amplitude), 4, '#a76227');
}

function drawOrbit(ctx, sample, probe, phase, left, width, height, scale) {
  const cx = left + width / 2;
  const cy = height / 2;
  const radius = Math.min(width, height) * .34;
  ctx.strokeStyle = '#cbd9d2';
  ctx.lineWidth = 1;
  line(ctx, cx - radius, cy, cx + radius, cy);
  line(ctx, cx, cy - radius, cx, cy + radius);
  ctx.setLineDash([3, 3]);
  ctx.strokeStyle = '#638475';
  const phases = Array.from({ length: 49 }, (_, i) => i * TWO_PI / 48);
  curve(ctx, phases, angle => cx + sample.displacement('x', probe, angle) * scale,
    angle => cy - sample.displacement('y', probe, angle) * scale);
  ctx.setLineDash([]);
  mark(ctx, cx + sample.displacement('x', probe, phase) * scale,
    cy - sample.displacement('y', probe, phase) * scale, 3.5, '#a76227');
  ctx.fillStyle = '#4b6259';
  ctx.textAlign = 'center';
  ctx.fillText('探针轨迹', cx, height - 12);
}

function drawShaft(canvas, view, sample, phase) {
  const frame = canvasFrame(canvas);
  if (!frame) return;
  const { ctx, width, height } = frame;
  const { sweep, groups, maxDisplacement, leftStation, shaftLength, support } = view;
  const orbitWidth = width > 355 ? Math.min(108, width * .25) : 0;
  const margin = 22;
  const shaftWidth = width - orbitWidth - 2 * margin;
  const scaleX = shaftWidth / shaftLength;
  const x = node => margin + (sweep.stations_m[node] - leftStation) * scaleX;
  const laneHeight = (height - 34) / groups.length;
  const scaleY = maxDisplacement > 0 ? laneHeight * .29 / maxDisplacement : scaleX;
  groups.forEach((nodes, row) => {
    const midY = 14 + laneHeight * (row + .5);
    ctx.strokeStyle = '#91a99d';
    ctx.lineWidth = 1;
    ctx.setLineDash([5, 4]);
    line(ctx, x(nodes[0]), midY, x(nodes.at(-1)), midY);
    ctx.setLineDash([]);
    for (const node of nodes) {
      if (!support.has(node)) continue;
      const px = x(node);
      ctx.beginPath();
      ctx.moveTo(px, midY + 2);
      ctx.lineTo(px - 6, midY + 12);
      ctx.lineTo(px + 6, midY + 12);
      ctx.closePath();
      ctx.fillStyle = '#aec3b5';
      ctx.fill();
    }
    ctx.strokeStyle = '#24594d';
    ctx.lineWidth = 3;
    ctx.lineJoin = 'round';
    const y = node => midY - scaleY * sample.displacement('x', node, phase);
    curve(ctx, nodes, x, y);
    const probe = sweep.summary.probe_node;
    if (nodes.includes(probe)) mark(ctx, x(probe), y(probe), 4.5, '#a76227');
  });
  ctx.fillStyle = '#4b6259';
  ctx.textAlign = 'left';
  ctx.fillText(format(leftStation, 'm'), margin, height - 12);
  ctx.textAlign = 'right';
  ctx.fillText(format(leftStation + shaftLength, 'm'), width - orbitWidth - margin, height - 12);
  if (orbitWidth) {
    const orbitScale = maxDisplacement > 0 ? (orbitWidth * .31) / maxDisplacement : scaleX;
    ctx.strokeStyle = '#dce7df';
    line(ctx, width - orbitWidth, 20, width - orbitWidth, height - 24);
    drawOrbit(ctx, sample, sweep.summary.probe_node, phase, width - orbitWidth, orbitWidth, height, orbitScale);
  }
  return scaleY / scaleX;
}

function prepareSweep(sweep) {
  const { rpm, stations_m: stations, mesh_parts: parts, samples, probe_um: amplitudes, summary } = sweep;
  if (rpm.length < 2 || rpm.length !== samples.length || rpm.length !== amplitudes.length
      || !stations.length || parts.length !== stations.length || !Number.isInteger(summary.probe_node)
      || summary.probe_node < 0 || summary.probe_node >= stations.length) {
    throw new Error('扫速记录缺少可播放的节点响应。');
  }
  const nodeGroups = new Map();
  parts.forEach((part, node) => {
    if (!nodeGroups.has(part)) nodeGroups.set(part, []);
    nodeGroups.get(part).push(node);
  });
  const groups = [...nodeGroups.values()].map(nodes => nodes.sort((a, b) => stations[a] - stations[b]));
  let maxDisplacement = 0;
  for (const sample of samples) {
    for (let node = 0; node < stations.length; node++) {
      const x = Math.hypot(sample.x_real_m[node], sample.x_imag_m[node]);
      const y = Math.hypot(sample.y_real_m[node], sample.y_imag_m[node]);
      maxDisplacement = Math.max(maxDisplacement, Math.hypot(x, y));
    }
  }
  const maxRpm = rpm.at(-1);
  const leftStation = Math.min(...stations);
  const shaftLength = Math.max(...stations) - leftStation;
  if (![maxRpm, shaftLength, maxDisplacement].every(Number.isFinite) || maxRpm <= 0 || shaftLength <= 0) {
    throw new Error('扫速记录的转速范围或节点数据无效。');
  }
  return { sweep, groups, leftStation, shaftLength, maxRpm, maxDisplacement, indices: Array.from(rpm.keys()),
    maxAmplitude: Math.max(...amplitudes), support: new Set(sweep.support_nodes) };
}

export function mountRunup(host) {
  template(host);
  const find = selector => host.querySelector(selector);
  const heading = find('#runup-heading');
  const status = find('.runup-status');
  const body = find('.runup-body');
  const slider = find('#runup-speed');
  const play = find('.runup-play');
  const shaft = find('.runup-shaft');
  const chart = find('.runup-chart');
  const speedText = find('.runup-speed-value');
  const probeText = find('.runup-probe');
  const gainText = find('.runup-gain');
  const fanFields = [...host.querySelectorAll('.runup-fan')];
  let request, view, fan, animation = 0;
  let speed = 0, phase = 0, previousTime = 0, lastGain = '';

  function updateControls() {
    play.textContent = animation ? '暂停' : speed >= view.maxRpm ? '重播' : speed > 0 ? '继续' : '播放';
  }

  function stop() {
    cancelAnimationFrame(animation);
    animation = 0;
    if (view) updateControls();
  }

  function draw() {
    if (!view) return;
    const sample = sampleAt(view.sweep, speed);
    const gain = drawShaft(shaft, view, sample, phase);
    if (Number.isFinite(gain)) {
      const label = `横向位移 ×${significant.format(gain)}`;
      if (label !== lastGain) { gainText.textContent = label; lastGain = label; }
    }
    drawChart(chart, view, speed, sample.amplitude);
    slider.value = String(speed);
    const rpmText = `${integer.format(speed)} rpm`;
    speedText.value = rpmText;
    slider.setAttribute('aria-valuetext', rpmText);
    probeText.textContent = format(sample.amplitude, 'µm');
    if (fan) {
      find('.runup-tip').textContent = format(TWO_PI * fan.tip_radius_m * speed / 60, 'm/s');
      find('.runup-passing').textContent = format(fan.blade_count * speed / 60, 'Hz');
    }
  }

  function frame(now) {
    const elapsed = Math.max(0, Math.min(100, now - previousTime));
    previousTime = now;
    speed = Math.min(view.maxRpm, speed + (elapsed * view.maxRpm) / SWEEP_PLAYBACK_MS);
    phase += TWO_PI * Math.min(MAX_PLAYBACK_HZ, speed / 6000) * elapsed / 1000;
    draw();
    if (speed === view.maxRpm) { stop(); return; }
    animation = requestAnimationFrame(frame);
  }

  function seek(target) {
    stop();
    speed = target;
    phase = sampleAt(view.sweep, speed).peakPhase;
    updateControls();
    draw();
  }

  play.addEventListener('click', () => {
    if (animation) { stop(); return; }
    if (speed >= view.maxRpm) seek(0);
    previousTime = performance.now();
    animation = requestAnimationFrame(frame);
    updateControls();
  });
  slider.addEventListener('input', () => seek(slider.valueAsNumber));
  find('.runup-peak').addEventListener('click', () => seek(view.sweep.summary.peak_rpm));
  const resize = new ResizeObserver(draw);
  resize.observe(chart);
  resize.observe(shaft);

  function clear() {
    request?.abort();
    request = undefined;
    stop();
    view = undefined;
    fan = undefined;
    speed = 0;
    phase = 0;
    body.hidden = true;
    host.hidden = true;
  }

  async function show(model, options = {}) {
    clear();
    if (!model || model.status !== 'complete') return;
    host.hidden = false;
    if (model.model_type !== 'shaft-beam') {
      heading.textContent = '实体振动模态';
      const mass = (model.components || []).reduce((sum, part) => sum + (part.mesh_mass_kg || 0), 0);
      status.textContent = model.modes_hz?.length
        ? `当前为自由边界实体。${mass > 0 ? `网格质量约 ${format(mass, 'kg')}。` : ''}首阶弹性模态 ${format(model.modes_hz[0], 'Hz')}。`
        : '当前为自由边界实体，可查看上方有限元网格和模态信息。';
      return;
    }
    heading.textContent = '稳态响应';
    const jobId = options.jobId || model.source_job_id;
    if (!jobId) { status.textContent = '缺少扫频记录。'; return; }
    status.textContent = '正在计算扫频响应…';
    const pending = new AbortController();
    request = pending;
    try {
      const response = await fetchStudy(`/api/jobs/${encodeURIComponent(jobId)}/runup`, { signal: pending.signal });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || '扫速计算暂时不可用。');
      if (request !== pending) return;
      view = prepareSweep(data);
      const { summary } = data;
      const geometry = options.fan || { tip_radius_m: summary.fan_tip_radius_m, blade_count: summary.fan_blades };
      if (geometry && Number.isFinite(geometry.tip_radius_m) && geometry.tip_radius_m > 0
          && Number.isInteger(geometry.blade_count) && geometry.blade_count > 0) fan = geometry;
      for (const field of fanFields) field.hidden = !fan;
      status.textContent = `0–${integer.format(view.maxRpm)} rpm`;
      find('.runup-max').textContent = format(summary.peak_um, 'µm');
      find('.runup-max-speed').textContent = `${integer.format(summary.peak_rpm)} rpm`;
      find('.runup-first').textContent = format(summary.first_natural_hz, 'Hz');
      const list = find('.runup-scope ul');
      const notes = [...(data.assumptions || [])];
      notes.push(`采用假设的不平衡激励，阻尼比 ${significant.format(100 * summary.damping_ratio)}%。`);
      notes.push(`回放按转速插值，横向位移等比放大，振动相位最高以 ${MAX_PLAYBACK_HZ} Hz 慢放。`);
      if (summary.speed_range_basis) notes.push(summary.speed_range_basis);
      if (Number.isFinite(summary.probe_station_m)) notes.push(`位移探针设在轴向 ${format(summary.probe_station_m, 'm')} 处。`);
      if (Number.isFinite(summary.max_balance_residual)) notes.push(`最大归一化平衡残差为 ${summary.max_balance_residual.toExponential(2)}。`);
      if (fan) notes.push('叶尖线速度和叶片通过频率由草拟叶片几何及同一显示转速换算。');
      list.replaceChildren(...notes.map(note => {
        const item = document.createElement('li');
        item.textContent = note;
        return item;
      }));
      slider.max = String(view.maxRpm);
      body.hidden = false;
      seek(0);
    } catch (error) {
      if (request === pending && error.name !== 'AbortError') {
        status.textContent = error.message || '扫速结果加载失败。';
      }
    } finally {
      if (request === pending) request = undefined;
    }
  }

  return { show, clear };
}
