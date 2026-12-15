import { inspectionPanel, post } from './inspection.js';
const $ = id => document.getElementById(id);
let generation = 0;

export function closeDrawing() {
  ++generation;
  $('drawing-panel').hidden = $('drawing-nav').hidden = true;
  $('drawing-panel').replaceChildren();
}

export function showDrawing(result, job, rescale) {
  closeDrawing();
  if (!result.files?.glb || !result.files.bom || !result.files.step || !result.spec) return;
  const panel = $('drawing-panel');
  panel.hidden = $('drawing-nav').hidden = false;
  panel.innerHTML = '<div class="drawing-bar"><h3>工程图</h3>' +
    '<select aria-label="图纸范围" id="drawing-part"><option value="">总图</option></select>' +
    '<select id="drawing-view" aria-label="工程图视图"><option value="">三视图</option><option value="section">轴向断面</option></select>' +
    '<button id="drawing-qc" disabled>气泡质检</button><button id="drawing-pack">全部单件图</button>' +
    '<a id="drawing-archive" hidden download="single-parts.zip">下载整包</a>' +
    '<a id="drawing-dxf" hidden>下载 DXF</a></div>' +
    '<div id="drawing-export" role="status"></div><section id="inspection" hidden></section>' +
    '<div id="drawing-message" role="status"></div>' +
    '<div id="drawing-document" hidden>' +
    '<a id="drawing-open" target="_blank" rel="noopener" title="在新窗口放大图纸"><img id="drawing-preview" alt="三维模型二维工程图"></a>' +
    '<details><summary>编辑图签与加工要求</summary>' +
    '<form id="drawing-edit"><div><label>名称<input name="title" required maxlength="96"></label>' +
    '<label>材料<input name="material" required maxlength="32"></label></div>' +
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
  const pack = $('drawing-pack'), archive = $('drawing-archive'), progress = $('drawing-export');
  let loaded = false, defaults = null, active = null, count = 0;
  pack.onclick = async () => {
    if (quality.dirty()) {progress.textContent = '请先保存当前检验记录';return;}
    pack.disabled = archive.hidden = true;
    progress.textContent = '正在生成单件图与检验表…';
    try {
      let start = true;
      while (pack.isConnected) {
        const data = await post('/api/drawing-pack',{job,start});
        if (data.status === 'failed') throw Error(data.error);
        if (data.status === 'complete') {
          archive.href = data.href+'?t='+Date.now();
          archive.hidden = false;
          progress.textContent = data.total+' 张单件三视图 · '+data.features+' 项检验 · 含已保存的三视图记录';
          archive.click();
          break;
        }
        start = false;
        progress.textContent = '正在打包单件三视图与检验表　'+data.done+' / '+(data.total || count);
        await new Promise(resolve=>setTimeout(resolve,1200));
      }
    } catch (e) {progress.textContent = e.message;}
    finally {pack.disabled = false;}
  };
  const modified = () => {archive.hidden = true; progress.textContent = '';};
  panel.oninspectionchange = modified;
  panel.onpartdrawing = name => {
    if (![...part.options].some(o=>o.value===name)) return;
    part.value=name;view.value='';part.onchange();
    panel.scrollIntoView({block:'start',behavior:'smooth'});
  };
  const fill = opt => {
    form.elements.title.value = opt.title;
    form.elements.material.value = opt.material;
    [...form.querySelectorAll('[name=note]')].forEach((el,i) => el.value = opt.notes[i]);
  };
  async function refresh(initial, options) {
    const current = ++generation;
    quality.close();
    const node = part.value || null, section = Boolean(view.value);
    $('drawing-qc').disabled = true;
    link.hidden = true;
    if (!loaded) doc.hidden = true;
    else $('drawing-open').hidden = true;
    msg.textContent = '正在生成工程图…';
    try {
      let data = initial;
      if (!data) {
        const response = await fetch('/api/drawings',{method:'POST',headers:{'Content-Type':'application/json'},
          body:JSON.stringify({job,node,section,options,remember:!!options})});
        data = await response.json();
        if (!response.ok) throw Error(data.error);
      }
      if (current !== generation) return;
      if (!loaded) {
        const bom = await (await fetch(result.files.bom)).json();
        if (current !== generation) return;
        const labels = new Map(data.parts.map(x=>[x.group,x.label]));
        count = bom.parts.length;
        pack.textContent = '全部单件图 ('+count+')';
        bom.parts.forEach((item,i) => {
          const prefix = 'P'+String(i+1).padStart(4,'0');
          const option = new Option(prefix+'  '+(labels.get(item.group)||item.group)+' · '+item.name,item.name);
          option.title = item.name;
          part.append(option);
        });
        loaded = true;
      }
      active = {job,node,section,options:data.options};
      defaults = data.defaults;
      $('drawing-qc').disabled = !count;
      if(options) modified();
      fill(data.options);
      link.href = data.dxf;
      link.download = data.code+'.dxf';
      $('drawing-open').href = $('drawing-preview').src = data.svg;
      link.hidden = doc.hidden = $('drawing-open').hidden = false;
      msg.textContent = (node ? data.code+'　·　'+node+'　·　' : '')+data.basis+'　·　1∶1 mm　·　'+data.dimensions_mm.length+' 项标注';
      if (location.hash==='#drawing-panel') panel.scrollIntoView({block:'start'});
    } catch(error) {
      if (current !== generation) return;
      msg.textContent = error.message+' ';
      const retry = document.createElement('button');
      retry.type = 'button'; retry.textContent = '重试';
      retry.onclick = () => refresh();
      msg.append(retry);
    }
  }
  part.onchange = view.onchange = () => {
    if (!quality.canLeave()) {
      part.value = active.node || ''; view.value = active.section ? 'section' : '';return;
    }
    doc.hidden = true;return refresh();
  };
  $('drawing-qc').onclick = async () => {
    if (!quality.canLeave()) return;
    if (!part.value) {
      part.selectedIndex=1; view.value='';
      await refresh();
      if ($('drawing-qc').disabled) return;
    }
    quality.toggle(active);
  };
  $('drawing-reset').onclick = () => { if(defaults) fill(defaults); };
  form.onsubmit = event => {
    event.preventDefault();
    const data = new FormData(form);
    refresh(null,{title:data.get('title'),material:data.get('material'),notes:data.getAll('note')});
  };
  refresh(result.drawing);
}
