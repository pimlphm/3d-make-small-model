// The server owns all nominal values, status decisions and downloadable snapshots.
import {drawingZoomMarkup, mountDrawingZoom} from './drawing-zoom.js';

export async function post(url, body) {
  const response = await fetch(url, {method:'POST', headers:{'Content-Type':'application/json'},
    body:JSON.stringify(body)});
  const data = await response.json();
  if (!response.ok) throw Error(data.error || '操作失败');
  return data;
}

export function inspectionPanel(root, doc, toggle) {
  let state, request, zoom, dirty = false, busy = false, selected = 1, mode = '', run = 0;
  const get = id => root.querySelector('#qc-'+id);
  const canLeave = () => !busy && (!dirty || confirm('尚有未保存的检验记录，确认放弃修改？'));
  function close() {
    ++run;
    zoom?.destroy();
    zoom=undefined;
    root.hidden = true;
    root.replaceChildren();
    doc.hidden = false;
    toggle.textContent = '气泡质检';
    dirty = busy = false;
    state = null;
  }
  function select(id) {
    selected = id;
    root.querySelectorAll('[data-bubble]').forEach(el => el.classList.toggle('current', +el.dataset.bubble===id));
    const f = state.features[id-1];
    const tip = state.review?.items.find(item=>item.id===id);
    get('caption').textContent = '第 '+id+' 项　'+f.label+(tip ? '　·　建议 '+tip.tool+'。'+tip.review : '');
    const tr = get('rows').children[id-1], table = get('table');
    table.scrollTop = Math.max(0,tr.offsetTop-table.clientHeight/2);
  }
  function markDirty() {
    dirty = true;
    get('status').textContent = '未保存 · 保存后更新判定和下载文件';
    get('downloads').hidden = true;
    get('advice').hidden = true;
  }
  function collect() {
    return Array.from(get('rows').children, row => {
      const entry = {id:Number(row.dataset.bubble)};
      for (const input of row.querySelectorAll('input,select')) {
        if (!input.reportValidity()) throw Error('请检查第 '+entry.id+' 项');
        entry[input.name] = input.type==='number' ? (input.value==='' ? null : input.valueAsNumber) : input.value;
      }
      return entry;
    });
  }
  function instruction() {
    get('instruction').textContent = mode==='add' ? '请在图中点击需要复核的位置' :
      mode==='move' ? '点击图纸确定 '+selected+' 号气泡的新位置' : '点气泡或表格行可相互定位';
    get('canvas').classList.toggle('placing',!!mode);
    for (const key of ['move','add']) get(key).setAttribute('aria-pressed',String(mode===key));
  }
  function setMode(key) { mode = mode===key ? '' : key; instruction(); }
  function show() {
    const {features, review} = state;
    dirty = false;
    mode = '';
    get('operator').value = state.operator;
    get('lot').value = state.lot;
    get('preview').src = state.svg;
    get('large').href = state.svg;
    get('downloads').hidden = false;
    for (const key of ['dxf','csv','xlsx','json']) {
      get(key).href = state[key]; get(key).download = state.code+'-QC.'+key;
    }
    get('rows').replaceChildren();
    get('pins').replaceChildren();
    for (const f of features) {
      const pin = document.createElement('button');
      pin.type = 'button';
      pin.dataset.bubble = f.id;
      pin.style.left = f.x/420*100+'%';
      pin.style.top = f.y/297*100+'%';
      pin.title = f.id+' · '+f.label;
      pin.setAttribute('aria-label',pin.title);
      pin.onclick = () => select(f.id);
      get('pins').append(pin);
      const row = get('rows').insertRow();
      row.dataset.bubble = f.id;
      row.dataset.status = f.status;
      row.onfocusin = row.onclick = () => { if (selected!==f.id) select(f.id); };
      row.insertCell().textContent = f.id;
      row.insertCell().textContent = f.label;
      const input = (key, numeric=false) => {
        const field = document.createElement('input');
        field.name = key;
        field.setAttribute('aria-label','气泡 '+f.id+' '+({actual:'实测',lower:'下限',upper:'上限',tool:'检具',remark:'备注'})[key]);
        if (numeric) {field.type='number';field.step='any';field.min=f.unit==='°' ? -3600 : 0;field.max=f.unit==='°' ? 3600 : 1e8;}
        else field.maxLength = key==='remark' ? 160 : 80;
        if (f.drawing_limits && (key==='lower' || key==='upper')) {
          field.readOnly=true;
          field.title='源自图纸尺寸偏差，请在工程图内修改';
        }
        field.value = f[key] ?? '';
        row.insertCell().append(field);
        return field;
      };
      if (f.kind==='dimension') {
        row.insertCell().textContent = f.nominal+(f.unit==='°' ? '°' : '');
        for (const k of ['lower','upper','actual']) input(k,true);
        row.insertCell().textContent = f.status;
      } else {
        const cell = row.insertCell(); cell.colSpan=4;
        cell.textContent = f.kind==='manual' ? '人工补标' : '技术要求';
        const verdict = document.createElement('select');
        verdict.name='verdict';verdict.setAttribute('aria-label','气泡 '+f.id+' 复核结果');
        for (const value of ['待复核','合格','不合格']) verdict.add(new Option(value,value));
        verdict.value = f.status;
        row.insertCell().append(verdict);
      }
      const tool = input('tool');
      const tip = review?.items.find(t=>t.id===f.id);
      if (tip) {tool.placeholder = tip.tool; tool.title = '建议 '+tip.tool+'。'+tip.review;}
      input('remark');
    }
    const summary = ['不合格','合格','待检','待核定','待复核'].map(s=>[s,features.filter(f=>f.status===s).length])
      .filter(([,n])=>n).map(([s,n])=>s+' '+n).join('　');
    get('status').textContent = features.length+' 项　·　'+summary;
    get('advice').hidden = !review;
    if (review) {
      get('source').textContent = review.summary;
      get('gaps').replaceChildren(...review.gaps.map(s=>{const li=document.createElement('li');li.textContent=s;return li;}));
    }
    instruction();
    select(Math.min(selected,features.length));
  }
  async function submit(action, extra={}) {
    if (busy) return;
    const number = ++run;
    busy = true;
    try {
      const data = {...request,action};
      if (state) {
        data.version=state.version;
        data.edits=collect();data.lot=get('lot').value;data.operator=get('operator').value;
        if (extra.move) Object.assign(data.edits[selected-1],extra.move);
        if (extra.add) data.add=extra.add;
      }
      get('status').textContent = action==='ai'?'本地审图中，正在核对检具和遗漏项…':'正在生成检验记录…';
      get('work').inert=true;
      root.setAttribute('aria-busy','true');
      const updated = await post('/api/inspection',data);
      if (run!==number || !get('work')) return;
      state = updated;
      if (extra.add) selected = state.features.length;
      show();
      if (action!=='open') root.parentElement.oninspectionchange?.();
    } catch (e) {
      if (run===number && get('status')) get('status').textContent = e.message;
    } finally {
      if (run===number) {
        busy = false;
        if (get('work')) get('work').inert=false;
        root.removeAttribute('aria-busy');
      }
    }
  }
  function open(params) {
    request = params;
    selected=1;
    doc.hidden=true;root.hidden=false;toggle.textContent='返回工程图';
    root.innerHTML = '<div id="qc-status" role="status"></div><div id="qc-work">'+
      '<div class="qc-toolbar"><button id="qc-ai">AI 审图</button><button id="qc-save">保存并判定</button>'+
      '<label>批次 <input id="qc-lot" maxlength="64"></label><label>检验员 <input id="qc-operator" maxlength="64"></label>'+
      '<span id="qc-downloads" hidden><a id="qc-dxf">气泡 DXF</a><a id="qc-xlsx">检验表 Excel</a><a id="qc-csv">CSV</a><a id="qc-json">记录</a></span></div>'+
      '<div class="qc-layout"><div>'+
      drawingZoomMarkup('<div class="sheet-zoom-paper" id="qc-canvas"><img id="qc-preview" alt="零件气泡检验图"><div id="qc-pins"></div></div>', 'qc-large')+
      '<div class="qc-toolbar">'+
      '<button id="qc-add" title="保存已填内容并新增复核项">补标</button><button id="qc-move" title="移动当前气泡并保存">移位</button>'+
      '<button id="qc-auto">自动摆放</button><small id="qc-instruction"></small></div></div>'+
      '<div class="qc-notes"><h4>检验特性</h4><div id="qc-caption"></div>'+
      '<div id="qc-advice" hidden><p id="qc-source"></p><ul id="qc-gaps"></ul></div></div></div>'+
      '<div id="qc-table"><table><thead><tr><th>气泡</th><th>特性 / 要求</th><th>公称</th><th>下限</th><th>上限</th><th>实测</th><th>判定</th><th>检具</th><th>备注</th></tr></thead>'+
      '<tbody id="qc-rows"></tbody></table></div><small>长度用 mm，角度用 °。填写已核定的绝对上下限，含边界。技术要求由人工复核。概念图不作为生产放行依据。</small></div>';
    zoom = mountDrawingZoom(root.querySelector('.sheet-zoom'), {canPan:()=>!mode});
    get('work').oninput=markDirty;
    get('ai').onclick=()=>submit('ai');
    get('save').onclick=()=>submit('save');
    get('add').onclick=()=>setMode('add');
    get('move').onclick=()=>setMode('move');
    get('auto').onclick=()=>submit('save',{move:{x:null,y:null}});
    get('canvas').onclick = e => {
      if (!mode || !state) return;
      const rect=get('canvas').getBoundingClientRect();
      const x=420*(e.clientX-rect.left)/rect.width, y=297*(e.clientY-rect.top)/rect.height;
      if (mode==='add') {
        const label = prompt('补充检验要求');
        if (label?.trim()) submit('save',{add:{label:label.trim(),ax:x,ay:y}});
      } else submit('save',{move:{x,y}});
    };
    submit('open');
  }
  return {close,canLeave,dirty:()=>dirty||busy,toggle:params=>root.hidden?open(params):close()};
}
