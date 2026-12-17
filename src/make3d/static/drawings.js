import { inspectionPanel, post } from './inspection.js';
import { drawingCatalog } from './drawing-catalog.js';
import { drawingZoomMarkup, mountDrawingZoom } from './drawing-zoom.js';
const $ = id => document.getElementById(id);
const number = new Intl.NumberFormat('zh-CN');
let generation = 0;
let catalogRequest, drawingJob;

export function closeDrawing() {
  ++generation;
  catalogRequest?.abort();
  catalogRequest = undefined;
  drawingJob = undefined;
  $('drawing-panel').ondrawingclose?.();
  $('drawing-panel').ondrawingclose = null;
  $('drawing-panel').hidden = $('drawing-nav').hidden = true;
  if ($('drawing-catalog-nav')) $('drawing-catalog-nav').hidden = true;
  $('drawing-panel').onpartdrawing = null;
  $('drawing-panel').oninspectionchange = null;
  $('drawing-panel').replaceChildren();
}

export function showDrawing(result, job, rescale) {
  if (drawingJob === job && !$('drawing-panel').hidden) return;
  closeDrawing();
  if (!result.files?.glb || !result.files.bom || !result.files.step || !result.spec) return;
  drawingJob = job;
  const panel = $('drawing-panel');
  panel.hidden = $('drawing-nav').hidden = false;
  if ($('drawing-catalog-nav')) $('drawing-catalog-nav').hidden = false;
  panel.innerHTML = '<div class="drawing-bar"><h3>工程图</h3>' +
    '<button id="drawing-assembly" type="button" disabled>生成总装图</button>' +
    '<select aria-label="图纸范围" id="drawing-part" hidden><option value="">总装图</option></select>' +
    '<select id="drawing-view" aria-label="工程图视图"><option value="">三视图</option><option value="full">轴向全剖</option>' +
    '<option value="half">轴向半剖</option><option value="section">轴向断面</option></select>' +
    '<button id="drawing-redraw-section" type="button" hidden>按三维剖切重绘</button>' +
    '<button id="drawing-qc" disabled>气泡质检</button><button id="drawing-pack" disabled>全机图册</button>' +
    '<a id="drawing-archive" hidden download="single-parts.zip">下载图册</a>' +
    '<button id="drawing-print" hidden>打印 A3</button><a id="drawing-dxf" hidden>下载 DXF</a></div>' +
    '<div id="drawing-export" role="status"></div>' +
    '<section id="drawing-catalog" aria-labelledby="drawing-catalog-heading">' +
    '<header><div><h4 id="drawing-catalog-heading">整机部件目录</h4><p id="drawing-catalog-summary" role="status">正在读取部件清单…</p></div><p id="drawing-selection" hidden></p></header>' +
    '<div id="drawing-filters" hidden><label>搜索零件<input id="drawing-search" type="search" placeholder="名称、设计号或实例序号" autocomplete="off"></label>' +
    '<label>总成<select id="drawing-module"></select></label><label>零件族<select id="drawing-family"></select></label>' +
    '<button type="button" id="drawing-filter-reset">清除筛选</button></div>' +
    '<div id="drawing-batch-actions" hidden><span id="drawing-checked-count" aria-live="polite">已勾选 0 件</span>' +
    '<button type="button" id="drawing-check-module" hidden>勾选本总成</button><button type="button" id="drawing-check-clear" disabled>清空勾选</button>' +
    '<button type="button" id="drawing-selected-export" disabled>生成并下载所选三视图</button>' +
    '<a id="drawing-selected-download" hidden>再次下载所选 ZIP</a></div>' +
    '<p id="drawing-selected-progress" role="status"></p>' +
    '<p id="drawing-catalog-result" role="status"></p><ul id="drawing-catalog-rows" aria-label="部件实例"></ul>' +
    '<div id="drawing-pages" hidden><button type="button" id="drawing-page-prev">上一页</button>' +
    '<span id="drawing-page-range" aria-live="polite"></span><button type="button" id="drawing-page-next">下一页</button></div></section>' +
    '<section id="inspection" hidden></section>' +
    '<div id="drawing-message" role="status"></div>' +
    '<div id="drawing-document" hidden>' +
    drawingZoomMarkup('<div class="sheet-zoom-paper"><img id="drawing-preview" alt="三维模型二维工程图"></div>', 'drawing-open') +
    '<details id="drawing-review"><summary>出图审查</summary><p></p><a download>下载检查记录</a></details>' +
    '<details><summary>图签、尺寸偏差与加工要求</summary>' +
    '<form id="drawing-edit"><div><label>名称<input name="title" required maxlength="96"></label>' +
    '<label>材料<input name="material" required maxlength="32"></label></div>' +
    '<div><label>单位名称<input name="organization" maxlength="30" required></label><label>图样版次<input name="revision" maxlength="8" required></label></div>' +
    '<div><label>设计人员<input name="designer" maxlength="12"></label><label>制图日期<input name="date" type="date"></label></div>' +
    '<fieldset id="drawing-limits"><legend>独立尺寸偏差 · mm</legend><small>仅填写有设计依据的偏差。留空表示待核定，填写后同步检验极限。</small><div></div></fieldset>' +
    [1,2,3,4].map(i=>'<label>要求 '+i+'<input name="note" required maxlength="66"></label>').join('') +
    '<div><button>更新工程图</button><button type="button" id="drawing-reset">恢复默认</button></div></form></details></div>';
  const part = $('drawing-part'), view = $('drawing-view'), link = $('drawing-dxf');
  const msg = $('drawing-message'), doc = $('drawing-document'), form = $('drawing-edit');
  if (result.machine?.radial_profile) {
    const scale = document.createElement('details');
    scale.innerHTML = '<summary>校准外径</summary><form><label>外径 <input type="number" required step="any" min="5" max="10000"> mm</label> <button type="submit">按比例重建</button></form>';
    const diameter = scale.querySelector('input');
    diameter.value = result.machine.dimensions_mm.outer_diameter;
    scale.querySelector('form').onsubmit = event => {event.preventDefault();rescale(diameter.valueAsNumber);};
    msg.after(scale);
  }
  const quality = inspectionPanel($('inspection'), doc, $('drawing-qc'));
  const zoom = mountDrawingZoom(doc.querySelector('.sheet-zoom'));
  const viewer = $('viewport'), redraw = $('drawing-redraw-section');
  const viewerEvents = new AbortController();
  const viewerObserver = new MutationObserver(updateRedraw);
  if (viewer) viewerObserver.observe(viewer,{attributes:true,attributeFilter:['class']});
  for (const id of ['section-axis','section-angle']) $(id)?.addEventListener('input',updateRedraw,{signal:viewerEvents.signal});
  panel.ondrawingclose = () => {
    quality.close(); zoom.destroy(); viewerObserver.disconnect(); viewerEvents.abort();
  };
  const pack = $('drawing-pack'), archive = $('drawing-archive'), progress = $('drawing-export');
  const exportSelected = $('drawing-selected-export'), downloadSelected = $('drawing-selected-download');
  const selectedProgress = $('drawing-selected-progress');
  const assembly = $('drawing-assembly'), selection = $('drawing-selection');
  const catalogHost = $('drawing-catalog');
  const catalog = drawingCatalog(catalogHost, name => chooseSheet(name, view.value), count => {
    exportSelected.disabled = !count || selectionPending;
    if (!selectionPending) {
      downloadSelected.hidden = true;
      selectedProgress.textContent = '';
    }
  });
  let defaults = null, active = null, count = 0, currentSheet;
  let instances = new Map(), waitingForCatalog, drawingPending = false, selectionPending = false;
  msg.textContent = '点击图号生成单件图，或勾选后批量下载。';
  pack.onclick = async () => {
    if (quality.dirty()) {progress.textContent = '请先保存当前检验记录';return;}
    pack.disabled = archive.hidden = true;
    progress.textContent = '正在生成单件图与检验表…';
    try {
      let start = true;
      while (pack.isConnected) {
        const data = await post('/api/drawing-pack',{job,start});
        if (!pack.isConnected) return;
        if (data.status === 'failed') throw Error(data.error);
        if (data.status === 'complete') {
          archive.href = data.href+'?t='+Date.now();
          archive.hidden = false;
          progress.textContent = number.format(data.total)+' 张单件三视图 · '+number.format(data.features)+' 项检验 · 含已保存的三视图记录';
          archive.click();
          break;
        }
        start = false;
        progress.textContent = '正在打包单件三视图与检验表　'+number.format(data.done)+' / '+number.format(data.total || count);
        await new Promise(resolve=>setTimeout(resolve,1200));
      }
    } catch (e) {progress.textContent = e.message;}
    finally {pack.disabled = false;}
  };
  exportSelected.onclick = async () => {
    const nodes = catalog.selectedNodes();
    if (!nodes.length || selectionPending) return;
    if (quality.dirty()) {
      selectedProgress.textContent = '请先保存当前检验记录。';
      return;
    }
    selectionPending = exportSelected.disabled = downloadSelected.hidden = true;
    selectedProgress.textContent = '正在生成所选 '+number.format(nodes.length)+' 张三视图…';
    try {
      let data = await post('/api/drawing-selection',{job,start:true,nodes});
      while (exportSelected.isConnected) {
        if (data.status === 'failed') throw Error(data.error);
        if (data.status === 'complete') {
          downloadSelected.href = data.href;
          downloadSelected.download = 'selected-drawings.zip';
          const current = catalog.selectedNodes();
          downloadSelected.hidden = current.length !== nodes.length || current.some((name,i)=>name !== nodes[i]);
          selectedProgress.textContent = '已生成 '+number.format(data.total)+' 张所选三视图，ZIP 内含 DXF 和 SVG。';
          downloadSelected.click();
          break;
        }
        selectedProgress.textContent = '正在生成所选三视图　'+number.format(data.done)+' / '+number.format(data.total);
        await new Promise(resolve=>setTimeout(resolve,500));
        if (!exportSelected.isConnected) return;
        data = await post('/api/drawing-selection',{job,batch:data.batch});
      }
    } catch (error) {
      selectedProgress.textContent = error.message;
    } finally {
      selectionPending = false;
      exportSelected.disabled = !catalog.selectedNodes().length;
    }
  };
  const modified = () => {archive.hidden = true; progress.textContent = '';};
  panel.oninspectionchange = modified;
  panel.onpartdrawing = name => {
    if (!instances.size) { waitingForCatalog = name; return; }
    chooseSheet(name);
    panel.scrollIntoView({block:'start',behavior:'smooth'});
  };

  function option(item) {
    const caption = item.code+'  '+item.title+' · '+item.name;
    const choice = new Option(caption, item.name);
    choice.title = item.name;
    return choice;
  }

  function updateSelection(name) {
    const item = instances.get(name);
    if (part.hidden) part.replaceChildren(new Option('总装图',''), ...(item ? [option(item)] : []));
    part.value = name;
    catalog.setSelection(name);
    selection.hidden = !item;
    if (item) selection.textContent = item.code+' · '+item.title;
    assembly.textContent = name ? '查看总装图' : '生成总装图';
    updateRedraw();
  }

  function useViewerSection(node, selectedView) {
    return !node && ['full','half'].includes(selectedView) && !!viewer?.classList.contains('axial-active');
  }

  function viewerOrientation(node, selectedView) {
    if (!useViewerSection(node,selectedView)) return {};
    return {section_axis:Number($('section-axis')?.value || 0),section_angle:Number($('section-angle')?.value || 0)};
  }

  function updateRedraw() {
    const orientation = viewerOrientation(part.value,view.value);
    redraw.hidden = orientation.section_axis === undefined;
    if (!redraw.hidden) redraw.title = `轴 ${orientation.section_axis+1} · ${orientation.section_angle}°`;
  }

  async function loadCatalog() {
    catalogRequest?.abort();
    const request = new AbortController();
    catalogRequest = request;
    const summary = catalogHost.querySelector('#drawing-catalog-summary');
    summary.textContent = '正在读取部件清单…';
    try {
      const response = await fetch('/api/drawing-inventory', {method:'POST',signal:request.signal,
        headers:{'Content-Type':'application/json'},body:JSON.stringify({job})});
      const bom = await response.json();
      if (!response.ok) throw Error(bom.error || '部件清单读取失败');
      if (request.signal.aborted || !catalogHost.isConnected) return;
      if (!Array.isArray(bom.parts) || !bom.parts.length) throw Error('部件清单为空');
      instances = catalog.load(bom.parts);
      count = instances.size;
      assembly.disabled = pack.disabled = false;
      pack.textContent = '全机图册（'+number.format(count)+'）';
      // Retain the familiar selector for small models. Large models use the paged directory.
      if (count <= 120) {
        part.hidden = false;
        part.replaceChildren(new Option('总装图',''), ...bom.parts.map(item=>option(instances.get(item.name))));
      }
      updateSelection(active?.node || '');
      if (active?.node && !drawingPending) $('drawing-qc').disabled = false;
      if (waitingForCatalog) {
        const name = waitingForCatalog;
        waitingForCatalog = undefined;
        if (instances.has(name)) {panel.onpartdrawing(name); return;}
      }
    } catch (error) {
      if (request.signal.aborted || !catalogHost.isConnected) return;
      summary.textContent = error.message+' ';
      const retry = document.createElement('button');
      retry.type = 'button';
      retry.textContent = '重新读取';
      retry.onclick = loadCatalog;
      summary.append(retry);
    }
  }

  async function chooseSheet(name, selectedView='') {
    if (name && !instances.has(name)) return false;
    if (!quality.canLeave()) {
      updateSelection(active?.node || '');
      view.value = active?.view || '';
      return false;
    }
    updateSelection(name);
    view.value = selectedView;
    updateRedraw();
    doc.hidden = true;
    return refresh();
  }

  const fill = opt => {
    for (const key of ['organization','revision','designer','date']) form.elements[key].value=opt[key]||'';
    const limits = $('drawing-limits').querySelector('div');
    limits.replaceChildren();
    for (const [i,anchor] of currentSheet.anchors.entries()) {
      const row=document.createElement('div');
      const name=document.createElement('span');
      name.textContent=anchor.label+'  '+(anchor.diameter?'Ø':'')+Number(currentSheet.dimensions_mm[i].toFixed(3));
      row.append(name);
      for (const [j,desc] of ['下偏差','上偏差'].entries()) {
        const input=document.createElement('input');
        input.type='number';input.step='0.000001';input.min='-10000';input.max='10000';
        input.name=anchor.key;input.value=opt.deviations?.[anchor.key]?.[j]??'';
        input.placeholder=desc;input.setAttribute('aria-label',name.textContent+' '+desc);
        input.oninput=()=>row.querySelectorAll('input').forEach(e=>e.setCustomValidity(''));
        row.append(input);
      }
      limits.append(row);
    }
    form.elements.title.value = opt.title;
    form.elements.material.value = opt.material;
    [...form.querySelectorAll('[name=note]')].forEach((el,i) => el.value = opt.notes[i]);
  };
  async function refresh(initial, options) {
    const current = ++generation;
    drawingPending = true;
    quality.close();
    const node = part.value || null, requestedView = view.value;
    const section = requestedView === 'section';
    const section_mode = ['full','half'].includes(requestedView) ? requestedView : undefined;
    const orientation = options && active?.node === node && active?.view === requestedView
      ? {section_axis:active.inspectionRequest.section_axis,section_angle:active.inspectionRequest.section_angle}
      : viewerOrientation(node,requestedView);
    $('drawing-qc').disabled = true;
    link.hidden = $('drawing-print').hidden = true;
    doc.hidden = true;
    msg.textContent = '正在生成工程图…';
    try {
      let data = initial;
      if (!data) {
        const response = await fetch('/api/drawings',{method:'POST',headers:{'Content-Type':'application/json'},
          body:JSON.stringify({job,node,section,section_mode,...orientation,options,remember:!!options})});
        data = await response.json();
        if (!response.ok) throw Error(data.error);
      }
      if (current !== generation) return;
      const currentView = data.section_mode || (data.section === true ? 'section' : requestedView);
      const changed = active?.code !== data.code;
      const inspectionRequest = {job,node,section,section_mode,options:data.options,
        section_axis:data.section_axis ?? orientation.section_axis,
        section_angle:data.section_angle ?? orientation.section_angle};
      active = {node,view:currentView,code:data.code,inspectionRequest};
      view.value = currentView;
      updateRedraw();
      defaults = data.defaults;
      currentSheet = data;
      const review = $('drawing-review'), flags = data.drafting;
      review.querySelector('summary').textContent = '出图审查　'+flags.checks.filter(x=>x.passed).length+' 项结构检查通过 · 待复核 '+flags.pending.length+' 项';
      review.querySelector('p').textContent = '待复核　'+flags.pending.join('、')+'。图纸未审定，禁止直接投产。';
      review.querySelector('a').href = data.review_url;
      review.querySelector('a').download = data.code+'-review.json';
      $('drawing-print').hidden = false;
      $('drawing-qc').disabled = !node;
      if(options) modified();
      fill(data.options);
      link.href = data.dxf;
      link.download = data.code+'.dxf';
      $('drawing-open').href = $('drawing-preview').src = data.svg;
      link.hidden = doc.hidden = $('drawing-open').hidden = false;
      if (changed) zoom.reset();
      const viewName = view.selectedOptions[0]?.textContent || '';
      const orientationText = data.section_mode && !node
        ? `　·　轴 ${(data.section_axis ?? 0)+1} · ${data.section_angle ?? 0}°` : '';
      msg.textContent = data.code+'　·　'+(node ? node+'　·　' : '')+viewName+orientationText+'　·　'+data.basis+'　·　A3 横向　'+flags.scale+'　·　模型 1:1 mm　·　'+data.dimensions_mm.length+' 项尺寸';
      if (location.hash==='#drawing-panel') panel.scrollIntoView({block:'start'});
      return true;
    } catch(error) {
      if (current !== generation) return;
      msg.textContent = error.message+' ';
      const retry = document.createElement('button');
      retry.type = 'button'; retry.textContent = '重试';
      retry.onclick = () => refresh();
      msg.append(retry);
    } finally {
      if (current === generation) drawingPending = false;
    }
  }
  part.onchange = () => chooseSheet(part.value, view.value);
  view.onchange = () => {
    updateRedraw();
    if (active && !drawingPending) chooseSheet(part.value,view.value);
  };
  redraw.onclick = () => {if (!drawingPending && quality.canLeave()) refresh();};
  assembly.onclick = async () => {
    if ((part.value || !currentSheet || active?.view !== view.value) && !await chooseSheet('',view.value)) return;
    $('restore-assembly')?.click();
  };
  $('drawing-qc').onclick = async () => {
    if (!active?.node || !quality.canLeave()) return;
    quality.toggle(active.inspectionRequest);
  };
  $('drawing-print').onclick = () => {
    const picture = $('inspection').hidden ? $('drawing-preview') : $('qc-preview');
    if (!picture || !picture.complete || !picture.naturalWidth) return;
    const copy=picture.cloneNode(false);
    copy.id='drawing-print-sheet';
    copy.hidden=true;
    document.body.append(copy);
    copy.decode().then(()=>window.print()).finally(()=>copy.remove());
  };
  $('drawing-reset').onclick = () => { if(defaults) fill(defaults); };
  form.onsubmit = event => {
    event.preventDefault();
    if (drawingPending) return;
    const data = new FormData(form);
    const fields={notes:data.getAll('note'),deviations:{...currentSheet.options.deviations}};
    for (const k of ['title','material','organization','revision','designer','date']) fields[k]=data.get(k);
    for (const anchor of currentSheet.anchors) {
      const pair=data.getAll(anchor.key);
      if (pair.every(v=>v==='')) { delete fields.deviations[anchor.key];continue; }
      if (pair.length!==2 || pair.includes('') || !(Number(pair[0])<Number(pair[1]))) {
        const field=form.querySelector('[name="'+anchor.key+'"]');
        field.setCustomValidity('上下偏差必须同时填写，下偏差须小于上偏差。');
        field.reportValidity();return;
      }
      fields.deviations[anchor.key]=pair.map(Number);
    }
    refresh(null,fields);
  };
  loadCatalog();
}
