const PALETTE = ['#245c79', '#ad4553', '#347866', '#88699d', '#9b6a34', '#4e6c82'];
const PLAYBACK_MS = 28000;
const valueFormat = new Intl.NumberFormat('zh-CN', { maximumSignificantDigits: 7 });
const tickFormat = new Intl.NumberFormat('zh-CN', { maximumSignificantDigits: 4 });
const countFormat = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 0 });
const showValue = value => Number.isFinite(value) ? valueFormat.format(value) : '缺值';
const showTime = value => Number.isFinite(value) ? `${showValue(value)} s` : '时间未记录';

function template(host) {
  host.innerHTML = `
    <section class="tr-source" aria-label="试车数据来源">
      <label>试车记录 <select id="tr-trial" disabled><option value="">选择一条试车记录</option></select></label>
      <button class="tr-primary" id="tr-open" type="button" disabled>载入试车</button>
      <button id="tr-clear" type="button" disabled>清空</button>
      <p id="tr-status" role="status">正在检查本地试车记录…</p>
    </section>
    <div id="tr-empty" class="tr-empty">
      <h1>试车监测与回放</h1>
      <p>载入本地试车记录，查看实测时程、原始记录游标和候选异常窗口。</p>
    </div>
    <div id="tr-result" hidden>
      <section class="tr-overview" aria-labelledby="tr-title">
        <div><h1 id="tr-title"></h1><p id="tr-origin"></p></div>
        <dl id="tr-metrics"></dl>
      </section>
      <section class="tr-section" aria-labelledby="tr-timeline-heading">
        <div class="tr-section-bar">
          <div><h2 id="tr-timeline-heading">通道时程</h2><p id="tr-playback-note"></p></div>
          <div class="tr-tools"><button class="tr-primary" id="tr-play" type="button">播放记录</button><button id="tr-start" type="button">回到开头</button></div>
        </div>
        <div class="tr-scrubber">
          <label for="tr-position">记录位置</label><output id="tr-position-value" for="tr-position"></output>
          <input id="tr-position" type="range" min="0" step="1">
        </div>
        <div class="tr-workarea">
          <div class="tr-cursor">
            <div class="tr-cursor-head"><h3>数据游标</h3><div class="tr-tools"><button id="tr-previous" type="button" aria-label="上一条回放记录">‹</button><button id="tr-next" type="button" aria-label="下一条回放记录">›</button></div></div>
            <p id="tr-cursor-time"></p><p id="tr-cursor-stage"></p><p id="tr-cursor-event" hidden></p>
            <table aria-label="当前记录通道值"><tbody id="tr-cursor-values"></tbody></table>
          </div>
          <div id="tr-plots" class="tr-plots"></div>
        </div>
        <fieldset class="tr-channels"><legend>通道标签</legend><div id="tr-channel-list"></div></fieldset>
      </section>
      <section class="tr-section" aria-labelledby="tr-events-heading">
        <div class="tr-section-bar"><div><h2 id="tr-events-heading">异常窗口与观测峰值</h2><p>选择一条记录，可定位到实测源行。候选窗口为复核线索。</p></div></div>
        <div id="tr-events" class="tr-events"></div>
      </section>
      <section class="tr-section" aria-labelledby="tr-scatter-heading">
        <div class="tr-section-bar">
          <div><h2 id="tr-scatter-heading">转速–振动散点</h2><p>显示同一源记录的成对样本。点击已保留的回放点可定位。</p></div>
          <div class="tr-tools tr-scatter-controls"><label>横轴转速通道 <select id="tr-scatter-speed"></select></label><label>纵轴振动通道 <select id="tr-scatter-vibration"></select></label><label>叠加台次 <select id="tr-scatter-compare"></select></label></div>
        </div>
        <div class="tr-scatter-box">
          <div class="tr-scatter-header"><p id="tr-scatter-axis" class="tr-scatter-axis"></p><div id="tr-scatter-legend" class="tr-legend"></div></div>
          <div id="tr-scatter-frame" class="tr-frame tr-scatter-frame">
            <canvas role="img" aria-label="实测转速和振动通道散点"></canvas><i class="tr-scatter-point" hidden></i>
          </div>
          <p id="tr-scatter-cursor" class="tr-scatter-cursor"></p>
        </div>
        <p id="tr-scatter-note" class="tr-scatter-note" hidden>同名通道按原始刻度叠加。台次间单位可比性待核实。</p>
      </section>
      <details class="tr-provenance"><summary>数据来源与判读范围</summary><dl id="tr-provenance"></dl><p id="tr-evidence"></p></details>
    </div>`;
}

function option(value, title) {
  const element = document.createElement('option');
  element.value = value;
  element.textContent = title;
  return element;
}

function textNode(tag, value) {
  const node = document.createElement(tag);
  node.textContent = value;
  return node;
}

function pairs(list, values, group = false) {
  list.replaceChildren();
  for (const [name, value] of values) {
    const nodes = [textNode('dt', name), textNode('dd', value)];
    if (!group) list.append(...nodes);
    else {
      const item = document.createElement('div');
      item.append(...nodes);
      list.append(item);
    }
  }
}

function rangeOf(values) {
  let low = Infinity;
  let high = -Infinity;
  for (const value of values) {
    if (!Number.isFinite(value)) continue;
    low = Math.min(low, value);
    high = Math.max(high, value);
  }
  if (!Number.isFinite(low)) return [0, 1];
  const pad = (high - low) * .06 || Math.abs(high) * .04 || .5;
  return [low - pad, high + pad];
}

function fit(canvas) {
  const width = canvas.clientWidth;
  const height = canvas.clientHeight;
  if (!width || !height) return;
  const dpr = Math.min(2, window.devicePixelRatio || 1);
  canvas.width = Math.round(width * dpr);
  canvas.height = Math.round(height * dpr);
  const ctx = canvas.getContext('2d');
  if (!ctx) return;
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.font = '11px "Microsoft YaHei UI", system-ui, sans-serif';
  return { ctx, width, height };
}

function line(ctx, x1, y1, x2, y2) {
  ctx.beginPath();
  ctx.moveTo(x1, y1);
  ctx.lineTo(x2, y2);
  ctx.stroke();
}

function tick(value) {
  if (value !== 0 && (Math.abs(value) < .001 || Math.abs(value) >= 1e5)) return value.toExponential(1);
  return tickFormat.format(value);
}

function chartAxes(frame, xDomain, yDomain, xLabel) {
  const { ctx, width, height } = frame;
  const left = 59, right = Math.max(left + 1, width - 18), top = 12, bottom = height - 39;
  const mapX = value => left + (right - left) * (value - xDomain[0]) / (xDomain[1] - xDomain[0]);
  const mapY = value => bottom - (bottom - top) * (value - yDomain[0]) / (yDomain[1] - yDomain[0]);
  ctx.fillStyle = '#506674';
  ctx.strokeStyle = '#e4ebf0';
  ctx.textAlign = 'right';
  ctx.textBaseline = 'middle';
  for (let i = 0; i <= 4; i++) {
    const value = yDomain[0] + i * (yDomain[1] - yDomain[0]) / 4;
    line(ctx, left, mapY(value), right, mapY(value));
    ctx.fillText(tick(value), left - 7, mapY(value));
  }
  const columns = width < 400 ? 3 : 4;
  ctx.textBaseline = 'top';
  for (let i = 0; i <= columns; i++) {
    const value = xDomain[0] + i * (xDomain[1] - xDomain[0]) / columns;
    ctx.textAlign = i === 0 ? 'left' : i === columns ? 'right' : 'center';
    line(ctx, mapX(value), top, mapX(value), bottom);
    ctx.fillText(tick(value), mapX(value), bottom + 5);
  }
  ctx.strokeStyle = '#8399a7';
  line(ctx, left, top, left, bottom);
  line(ctx, left, bottom, right, bottom);
  ctx.textAlign = 'center';
  ctx.fillText(xLabel, (left + right) / 2, height - 16);
  return { left, right, top, bottom, mapX, mapY, toX: px => xDomain[0] + (px - left) * (xDomain[1] - xDomain[0]) / (right - left) };
}

function drawTimeline(plot, domain) {
  const frame = fit(plot.canvas);
  if (!frame) return;
  const { ctx } = frame;
  const yDomain = rangeOf(plot.channels.flatMap(channel => channel.y));
  const geometry = chartAxes(frame, domain, yDomain, '距首条记录（秒）');
  const { left, right, top, bottom, mapX, mapY } = geometry;
  ctx.save();
  ctx.beginPath();
  ctx.rect(left, top - 1, right - left + 1, bottom - top + 2);
  ctx.clip();
  for (const channel of plot.channels) {
    ctx.strokeStyle = channel.color;
    ctx.lineWidth = 1.45;
    ctx.beginPath();
    let hasPoint = false;
    channel.x.forEach((time, i) => {
      const value = channel.y[i];
      if (!Number.isFinite(time) || !Number.isFinite(value)) { hasPoint = false; return; }
      if (channel.break_before?.[i]) hasPoint = false;
      if (hasPoint) ctx.lineTo(mapX(time), mapY(value));
      else ctx.moveTo(mapX(time), mapY(value));
      hasPoint = true;
    });
    ctx.stroke();
  }
  ctx.restore();
  plot.geometry = geometry;
  for (const overlay of [plot.cursor, plot.band]) {
    overlay.style.top = `${top}px`;
    overlay.style.height = `${bottom - top}px`;
  }
}

function groupTimeline(channels) {
  const speeds = new Map();
  const plots = [];
  for (const channel of channels) {
    if (channel.kind === 'speed') {
      if (!speeds.has(channel.unit)) speeds.set(channel.unit, []);
      speeds.get(channel.unit).push(channel);
    } else plots.push({ label: channel.label || channel.id, channels: [channel] });
  }
  return [...[...speeds.values()].map(group => ({ label: group.length > 1 ? '高低压转速通道' : group[0].label || group[0].id, channels: group })), ...plots];
}

function nearest(steps, target) {
  let left = 0;
  let right = steps.length - 1;
  while (right - left > 1) {
    const mid = (left + right) >> 1;
    if (steps[mid] < target) left = mid;
    else right = mid;
  }
  return Math.abs(steps[left] - target) <= Math.abs(steps[right] - target) ? left : right;
}

function prepareTrial(trial) {
  const cursor = trial.cursor;
  const channels = trial.channels.map((channel, index) => ({ ...channel, color: PALETTE[index % PALETTE.length] }));
  if (!cursor || cursor.x.length < 2 || cursor.rows.length !== cursor.x.length || !channels.length) {
    throw new Error('该次试车没有可回放的同步记录。');
  }
  const domain = [cursor.x[0], cursor.x.at(-1)];
  if (!domain.every(Number.isFinite) || domain[1] <= domain[0]) throw new Error('试车时间轴不可用。');
  return { ...trial, channels, domain, cursor, duration: domain[1] - domain[0],
    rows: new Map(cursor.rows.map((row, index) => [row, index])),
    byId: new Map(channels.map(channel => [channel.id, channel])) };
}

export function mountTestRun(host) {
  template(host);
  const find = selector => host.querySelector(selector);
  const choose = find('#tr-trial');
  const open = find('#tr-open');
  const status = find('#tr-status');
  const result = find('#tr-result');
  const position = find('#tr-position');
  const play = find('#tr-play');
  const plotList = find('#tr-plots');
  const scatterFrame = find('#tr-scatter-frame');
  const scatterCanvas = scatterFrame.querySelector('canvas');
  const scatterMark = scatterFrame.querySelector('i');
  const scatterSpeed = find('#tr-scatter-speed');
  const scatterVibration = find('#tr-scatter-vibration');
  const scatterCompare = find('#tr-scatter-compare');
  let catalog, active, request, selectedEvent, chosenChannels = new Set();
  let plots = [], scatter, geometry, gapTime, current = 0, frame = 0, playedTime = 0, lastFrameTime = 0;

  function setStatus(message, error = false) {
    status.textContent = message;
    status.classList.toggle('tr-error', error);
  }

  function updateButtons() {
    play.textContent = frame ? '暂停回放' : active && current >= active.cursor.x.length - 1 ? '重新播放' : '播放记录';
    find('#tr-previous').disabled = current <= 0;
    find('#tr-next').disabled = !active || current >= active.cursor.x.length - 1;
  }

  function pause() {
    cancelAnimationFrame(frame);
    frame = 0;
    updateButtons();
  }

  function valueAt(id) { return gapTime === undefined ? active.cursor.values[id]?.[current] : undefined; }

  function gapAt(time) {
    return (active.source.gaps || []).find(gap => time > gap.start_s && time < gap.end_s);
  }

  function highlight() {
    const time = gapTime ?? active.cursor.x[current];
    for (const plot of plots) {
      const scale = plot.geometry;
      if (!scale) continue;
      plot.cursor.style.left = `${scale.mapX(time)}px`;
      if (selectedEvent && selectedEvent.end_s > selectedEvent.start_s) {
        const lo = Math.max(scale.left, scale.mapX(selectedEvent.start_s));
        const hi = Math.min(scale.right, scale.mapX(selectedEvent.end_s));
        plot.band.style.left = `${lo}px`;
        plot.band.style.width = `${Math.max(0, hi - lo)}px`;
        plot.band.hidden = false;
      } else plot.band.hidden = true;
    }
    const speed = valueAt(scatter?.speed_id);
    const vibration = valueAt(scatter?.vibration_id);
    scatterMark.hidden = !geometry || !Number.isFinite(speed) || !Number.isFinite(vibration);
    if (!scatterMark.hidden) {
      const x = geometry.mapX(speed);
      const y = geometry.mapY(vibration);
      scatterMark.style.left = `${x}px`;
      scatterMark.style.top = `${y}px`;
      scatterMark.hidden = x < geometry.left || x > geometry.right || y < geometry.top || y > geometry.bottom;
    }
    if (scatter) find('#tr-scatter-cursor').textContent = gapTime === undefined
      ? `${active.id} · 源记录 ${countFormat.format(active.cursor.rows[current])} · ${scatter.speed_id} ${showValue(speed)} · ${scatter.vibration_id} ${showValue(vibration)}`
      : '记录中断 · 此时段无实测样本';
  }

  function renderCursor() {
    position.value = String(current);
    const record = active.cursor.rows[current];
    const elapsed = gapTime ?? active.cursor.x[current];
    const label = gapTime === undefined ? `${showTime(elapsed)} · 第 ${countFormat.format(record)} 条源记录`
      : `${showTime(elapsed)} · 记录中断`;
    find('#tr-position-value').value = label;
    position.setAttribute('aria-valuetext', label);
    const time = gapTime === undefined ? active.cursor.time?.[current] : undefined;
    find('#tr-cursor-time').textContent = time ? `${time} · 第 ${countFormat.format(record)} 条源记录` : label;
    const stage = gapTime === undefined && (active.stages || []).find(item => elapsed >= item.start_s && elapsed < item.end_s);
    find('#tr-cursor-stage').textContent = stage ? `历史判读区段 · ${stage.label}` : '';
    const eventLabel = find('#tr-cursor-event');
    eventLabel.hidden = !selectedEvent;
    eventLabel.textContent = selectedEvent?.title || '';
    const values = find('#tr-cursor-values');
    values.replaceChildren();
    for (const channel of active.channels) {
      if (!chosenChannels.has(channel.id)) continue;
      const row = document.createElement('tr');
      const name = textNode('th', channel.id);
      name.scope = 'row';
      row.append(name, textNode('td', showValue(valueAt(channel.id))));
      values.append(row);
    }
    updateButtons();
    highlight();
  }

  function seek(index, event = undefined) {
    if (!active) return;
    pause();
    gapTime = undefined;
    current = Math.max(0, Math.min(active.cursor.x.length - 1, index));
    selectedEvent = event;
    for (const button of host.querySelectorAll('[data-tr-event]')) {
      button.setAttribute('aria-pressed', String(button.dataset.trEvent === event?.id));
    }
    renderCursor();
  }

  function renderTimelines() {
    observer.disconnect();
    plots = [];
    plotList.replaceChildren();
    for (const group of groupTimeline(active.channels.filter(channel => chosenChannels.has(channel.id)))) {
      const figure = document.createElement('figure');
      figure.className = 'tr-plot';
      const label = document.createElement('figcaption');
      const series = document.createElement('span');
      series.className = 'tr-legend';
      for (const channel of group.channels) {
        const legend = textNode('span', channel.id);
        legend.style.setProperty('--series-color', channel.color);
        legend.title = channel.unit;
        series.append(legend);
      }
      const unit = textNode('small', group.channels[0].unit);
      unit.className = 'tr-unit';
      series.append(unit);
      label.append(textNode('strong', group.label), series);
      const body = document.createElement('div');
      body.className = 'tr-frame';
      const canvas = document.createElement('canvas');
      canvas.setAttribute('role', 'img');
      canvas.setAttribute('aria-label', `${group.label}的实测时程`);
      const band = document.createElement('i');
      band.className = 'tr-band';
      band.hidden = true;
      const cursor = document.createElement('i');
      cursor.className = 'tr-ruler';
      body.append(canvas, band, cursor);
      figure.append(label, body);
      plotList.append(figure);
      const plot = { canvas, band, cursor, channels: group.channels };
      canvas.addEventListener('click', event => {
        if (!plot.geometry) return;
        const x = event.clientX - canvas.getBoundingClientRect().left;
        const time = plot.geometry.toX(x);
        const gap = gapAt(time);
        seek(nearest(active.cursor.x, gap?.start_s ?? time));
        if (gap) { gapTime = time; renderCursor(); }
      });
      plots.push(plot);
      observer.observe(canvas);
    }
    if (!plots.length) plotList.append(textNode('p', '选择通道标签以显示时程。'));
    observer.observe(scatterCanvas);
    draw();
    renderCursor();
  }

  function drawScatter() {
    const surface = fit(scatterCanvas);
    geometry = undefined;
    scatter = active.scatter.find(pair => pair.speed_id === scatterSpeed.value && pair.vibration_id === scatterVibration.value);
    const title = active.byId.get(scatterVibration.value);
    find('#tr-scatter-axis').textContent = title ? `${title.id}（${title.unit}）` : '';
    const compared = catalog.trials.find(trial => trial.id === scatterCompare.value);
    const overlay = compared?.scatter.find(pair => pair.speed_id === scatterSpeed.value && pair.vibration_id === scatterVibration.value);
    const series = [{ id: active.id, points: scatter?.points || [], color: '#245c79', fill: 'rgba(36, 92, 121, .56)' }];
    if (overlay?.points.length) series.push({ id: compared.id, points: overlay.points, color: '#a45131', fill: 'rgba(164, 81, 49, .6)' });
    const legend = find('#tr-scatter-legend');
    legend.replaceChildren(...series.filter(series => series.points.length).map(record => {
      const tag = textNode('span', record.id);
      tag.style.setProperty('--series-color', record.color);
      return tag;
    }));
    find('#tr-scatter-note').hidden = !compared;
    const points = series.flatMap(record => record.points);
    const { ctx, width, height } = surface || {};
    if (!surface || !points.length) {
      if (surface) {
        ctx.fillStyle = '#526574';
        ctx.textAlign = 'center';
        ctx.fillText('所选通道没有成对有效记录', width / 2, height / 2);
      }
      scatterMark.hidden = true;
      find('#tr-scatter-cursor').textContent = '';
      return;
    }
    const xDomain = rangeOf(points.map(point => point[0]));
    const yDomain = rangeOf(points.map(point => point[1]));
    const speed = active.byId.get(scatterSpeed.value);
    geometry = chartAxes(surface, xDomain, yDomain, `${speed.id}（${speed.unit}）`);
    for (const record of series) {
      ctx.fillStyle = record.fill;
      for (const point of record.points) {
        ctx.fillRect(geometry.mapX(point[0]) - 1.15, geometry.mapY(point[1]) - 1.15, 2.3, 2.3);
      }
    }
    scatterCanvas.setAttribute('aria-label', `${title.id}（${title.unit}）和 ${speed.id}（${speed.unit}）的实测散点`);
  }

  function draw() {
    if (!active) return;
    for (const plot of plots) drawTimeline(plot, active.domain);
    drawScatter();
    highlight();
  }
  const observer = new ResizeObserver(draw);

  function renderEvents(trial) {
    const list = find('#tr-events');
    list.replaceChildren();
    for (const event of trial.events || []) {
      const item = document.createElement('article');
      item.className = 'tr-event';
      const interval = event.end_s > event.start_s;
      const trigger = document.createElement('button');
      trigger.type = 'button';
      trigger.textContent = '定位';
      trigger.dataset.trEvent = event.id;
      trigger.setAttribute('aria-label', `定位${event.title}`);
      trigger.setAttribute('aria-pressed', 'false');
      const index = trial.rows.get(event.source_row);
      trigger.disabled = index === undefined;
      trigger.onclick = () => {
        seek(index, event);
        find('.tr-scrubber').scrollIntoView({ block: 'nearest' });
        position.focus({ preventScroll: true });
      };
      const meta = document.createElement('div');
      const title = textNode('h3', event.title || (interval ? '候选窗口' : '观测峰值'));
      const span = interval ? `${showTime(event.start_s)} 至 ${showTime(event.end_s)}` : showTime(event.peak_s);
      const time = [span, event.time, event.source_row ? `源记录 ${countFormat.format(event.source_row)}` : ''].filter(Boolean).join(' · ');
      meta.append(title, textNode('p', time));
      const reading = textNode('span', event.channel_id && Number.isFinite(event.value) ? `${event.channel_id} ${showValue(event.value)}` : '');
      reading.className = 'tr-event-value';
      item.append(meta, reading, trigger);
      list.append(item);
    }
    if (!list.childElementCount) list.append(textNode('p', '该试车暂无线索标记。'));
  }

  function renderTags(trial) {
    const list = find('#tr-channel-list');
    list.replaceChildren();
    for (const channel of trial.channels) {
      const label = document.createElement('label');
      const input = document.createElement('input');
      input.type = 'checkbox';
      input.checked = chosenChannels.has(channel.id);
      input.onchange = () => {
        if (input.checked) chosenChannels.add(channel.id);
        else chosenChannels.delete(channel.id);
        renderTimelines();
      };
      label.style.setProperty('--series-color', channel.color);
      label.append(input, textNode('strong', channel.id), textNode('span', channel.label || channel.unit));
      list.append(label);
    }
  }

  function pickTrial(id) {
    const selected = catalog?.trials.find(trial => trial.id === id);
    if (!selected) return;
    pause();
    try { active = prepareTrial(selected); }
    catch (error) { clear(); setStatus(error.message, true); return; }
    const { source, channels, cursor } = active;
    chosenChannels = new Set(channels.map(channel => channel.id));
    current = 0;
    selectedEvent = undefined;
    gapTime = undefined;
    choose.value = id;
    open.disabled = false;
    find('#tr-clear').disabled = false;
    find('#tr-empty').hidden = true;
    result.hidden = false;
    setStatus('已载入实测记录');
    find('#tr-title').textContent = active.id;
    find('#tr-origin').textContent = [source.file, source.first_time && source.last_time ? `${source.first_time} – ${source.last_time}` : ''].filter(Boolean).join(' · ');
    pairs(find('#tr-metrics'), [['源记录', countFormat.format(source.rows)], ['回放记录', countFormat.format(cursor.rows.length)],
      ['可用通道', countFormat.format(channels.length)], ['记录时长', showTime(source.duration_s)]], true);
    position.max = String(cursor.x.length - 1);
    find('#tr-playback-note').textContent = `本地实测回放 · 约 ${tick(active.duration / (PLAYBACK_MS / 1000))} 倍速`;
    scatterSpeed.replaceChildren(...channels.filter(channel => channel.kind === 'speed').map(channel => option(channel.id, channel.id)));
    scatterVibration.replaceChildren(...channels.filter(channel => channel.kind === 'vibration').map(channel => option(channel.id, channel.id)));
    scatterCompare.replaceChildren(option('', '仅当前台次'), ...catalog.trials.filter(trial => trial.id !== id).map(trial => option(trial.id, trial.id)));
    scatterCompare.disabled = catalog.trials.length < 2;
    if (channels.some(channel => channel.id === 'V22')) scatterVibration.value = 'V22';
    selectPreferredSpeed();
    const metadata = [['源文件', source.file], ['原表起止时间', `${source.first_time || '—'} – ${source.last_time || '—'}`], ['原表列数', countFormat.format(source.column_count)]];
    if (Number.isFinite(source.sample_interval_s)) metadata.push(['源记录典型间隔', showTime(source.sample_interval_s)]);
    if (source.sha256) metadata.push(['SHA-256', source.sha256]);
    if (typeof source.time_role === 'string') metadata.push(['时间口径', source.time_role]);
    if (typeof source.quality === 'string') metadata.push(['数据质量', source.quality]);
    if (Array.isArray(source.gaps)) metadata.push(['记录时间断点', countFormat.format(source.gaps.length)]);
    pairs(find('#tr-provenance'), metadata);
    const evidence = catalog.evidence_scope;
    find('#tr-evidence').textContent = typeof evidence === 'string' ? evidence : Array.isArray(evidence) ? evidence.join(' ') : '';
    renderEvents(active);
    renderTags(active);
    renderTimelines();
  }

  function step(now) {
    playedTime += Math.max(0, Math.min(100, now - lastFrameTime)) * active.duration / PLAYBACK_MS;
    lastFrameTime = now;
    const gap = gapAt(playedTime);
    const next = nearest(active.cursor.x, gap?.start_s ?? playedTime);
    const nextGapTime = gap ? playedTime : undefined;
    if (next !== current || gapTime !== nextGapTime) {
      current = next;
      gapTime = nextGapTime;
      renderCursor();
    }
    if (playedTime >= active.domain[1]) { pause(); return; }
    frame = requestAnimationFrame(step);
  }

  function selectPreferredSpeed() {
    const preferred = active.scatter.find(pair => pair.default_reference && pair.vibration_id === scatterVibration.value);
    if (preferred) scatterSpeed.value = preferred.speed_id;
  }

  function clear() {
    pause();
    observer.disconnect();
    active = undefined;
    current = 0;
    selectedEvent = undefined;
    gapTime = undefined;
    result.hidden = true;
    find('#tr-empty').hidden = false;
    find('#tr-clear').disabled = true;
    find('#tr-cursor-values').replaceChildren();
    find('#tr-events').replaceChildren();
    plotList.replaceChildren();
    plots = [];
    scatter = undefined;
    geometry = undefined;
    choose.value = '';
    open.disabled = true;
    setStatus(catalog ? `本地已有 ${countFormat.format(catalog.trials.length)} 条可载入试车` : '选择一条本地试车记录');
  }

  async function load() {
    request?.abort();
    const pending = new AbortController();
    request = pending;
    try {
      const response = await fetch('/api/test-bench/replay', { signal: pending.signal });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || '本地试车记录读取失败。');
      if (pending !== request) return;
      catalog = data;
      choose.replaceChildren(option('', '选择一条试车记录'), ...catalog.trials.map(trial => option(trial.id, trial.id)));
      choose.disabled = !catalog.trials.length;
      clear();
      const linkedTrial = new URLSearchParams(location.search).get('trial');
      if (linkedTrial && catalog.trials.some(trial => trial.id === linkedTrial)) pickTrial(linkedTrial);
    } catch (error) {
      if (pending === request && error.name !== 'AbortError') setStatus(error.message, true);
    }
  }

  choose.onchange = () => { open.disabled = !choose.value; };
  open.onclick = () => pickTrial(choose.value);
  find('#tr-clear').onclick = clear;
  find('#tr-start').onclick = () => seek(0);
  position.oninput = () => seek(position.valueAsNumber);
  find('#tr-previous').onclick = () => seek(current - 1);
  find('#tr-next').onclick = () => seek(current + 1);
  play.onclick = () => {
    if (!active) return;
    if (frame) { pause(); return; }
    if (current >= active.cursor.x.length - 1) seek(0);
    playedTime = gapTime ?? active.cursor.x[current];
    lastFrameTime = performance.now();
    frame = requestAnimationFrame(step);
    updateButtons();
  };
  scatterSpeed.onchange = () => { drawScatter(); highlight(); };
  scatterVibration.onchange = () => { selectPreferredSpeed(); drawScatter(); highlight(); };
  scatterCompare.onchange = () => { drawScatter(); highlight(); };
  scatterCanvas.onclick = event => {
    if (!active || !geometry || !scatter) return;
    const box = scatterCanvas.getBoundingClientRect();
    const x = event.clientX - box.left;
    const y = event.clientY - box.top;
    let nearestPoint;
    let distance = 18 * 18;
    for (const point of scatter.points) {
      if (!active.rows.has(point[3])) continue;
      const delta = (geometry.mapX(point[0]) - x) ** 2 + (geometry.mapY(point[1]) - y) ** 2;
      if (delta < distance) { nearestPoint = point; distance = delta; }
    }
    if (nearestPoint) seek(active.rows.get(nearestPoint[3]));
  };
  return { load, clear };
}

const host = document.getElementById('test-run-workspace');
if (host) mountTestRun(host).load();
