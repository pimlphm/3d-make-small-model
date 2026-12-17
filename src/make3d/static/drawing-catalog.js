const number = new Intl.NumberFormat('zh-CN');
const order = new Intl.Collator('zh-CN', {numeric:true});
const pageSize = 50;
const normalize = value => String(value ?? '').normalize('NFKC').toLowerCase();

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

export function drawingCatalog(host, select, selectionChanged) {
  const find = id => host.querySelector('#'+id);
  const query = find('drawing-search'), module = find('drawing-module'), family = find('drawing-family');
  const summary = find('drawing-catalog-summary'), result = find('drawing-catalog-result');
  const rows = find('drawing-catalog-rows'), range = find('drawing-page-range');
  const previous = find('drawing-page-prev'), next = find('drawing-page-next');
  const filters = find('drawing-filters'), pages = find('drawing-pages');
  const reset = find('drawing-filter-reset');
  const checkModule = find('drawing-check-module'), clearSelection = find('drawing-check-clear');
  const checkCount = find('drawing-checked-count');
  let entries = [], shown = [], page = 0, selected = '';
  const checked = new Set();

  function selectedNodes() {
    return entries.filter(item=>checked.has(item.name)).sort((a,b)=>a.position-b.position).map(item=>item.name);
  }

  function syncChecks() {
    const members = module.value ? entries.filter(item=>item.module===module.value) : [];
    checkModule.hidden = !members.length;
    if (members.length) {
      const all = members.every(item=>checked.has(item.name));
      checkModule.textContent = (all ? '取消本总成勾选' : '勾选本总成')+'（'+number.format(members.length)+'）';
    }
    checkCount.textContent = '已勾选 '+number.format(checked.size)+' 件';
    clearSelection.disabled = !checked.size;
    for (const item of rows.querySelectorAll('.drawing-catalog-check')) item.checked = checked.has(item.dataset.node);
  }

  function changed() {
    syncChecks();
    selectionChanged(checked.size);
  }

  checkModule.onclick = () => {
    if (!module.value) return;
    const members = entries.filter(item=>item.module===module.value);
    const all = members.every(item=>checked.has(item.name));
    for (const item of members) {
      if (all) checked.delete(item.name);
      else checked.add(item.name);
    }
    changed();
  };
  clearSelection.onclick = () => { checked.clear(); changed(); };

  function options(control, values, title) {
    const old = control.value;
    control.replaceChildren(new Option(title, ''));
    for (const [key, info] of values) {
      control.add(new Option(`${info.label} (${number.format(info.count)})`, key));
    }
    control.value = values.has(old) ? old : '';
  }

  function families() {
    const values = new Map();
    for (const item of entries) {
      if (module.value && item.module !== module.value) continue;
      const info = values.get(item.group) || {label:item.familyLabel,count:0};
      info.count++;
      values.set(item.group, info);
    }
    options(family, values, '全部零件族');
  }

  function render() {
    rows.replaceChildren();
    let lastModule, lastGroup;
    for (const item of shown.slice(page * pageSize, (page + 1) * pageSize)) {
      if (lastModule !== item.module || lastGroup !== item.group) {
        const title = element('li', undefined, 'drawing-catalog-group');
        if (item.module) title.append(element('span', item.module));
        title.append(element('strong', item.familyLabel));
        rows.append(title);
        lastModule = item.module;
        lastGroup = item.group;
      }
      const row = element('li', undefined, 'drawing-catalog-row');
      const check = element('input', undefined, 'drawing-catalog-check');
      check.type = 'checkbox';
      check.dataset.node = item.name;
      check.setAttribute('aria-label', '勾选 '+item.code+' '+item.title);
      check.onchange = () => {
        if (check.checked) checked.add(item.name);
        else checked.delete(item.name);
        changed();
      };
      const button = element('button', undefined, 'drawing-catalog-item');
      button.type = 'button';
      button.dataset.node = item.name;
      button.setAttribute('aria-current', String(item.name === selected));
      button.title = '生成并查看 '+item.code;
      button.append(element('span', item.code, 'drawing-catalog-serial'));
      const name = element('span', undefined, 'drawing-catalog-name');
      name.append(element('strong', item.title));
      if (item.title !== item.name) name.append(element('small', item.name));
      button.append(name);
      button.append(element('span', item.partNo, 'drawing-catalog-part-no'));
      button.onclick = () => select(item.name);
      row.append(check,button);
      rows.append(row);
    }
    const start = page * pageSize + 1, end = Math.min((page+1)*pageSize, shown.length);
    range.textContent = shown.length ? `${number.format(start)}–${number.format(end)} / ${number.format(shown.length)} 件` : '';
    pages.hidden = !shown.length;
    previous.disabled = page === 0;
    next.disabled = end >= shown.length;
    syncChecks();
  }

  function filter() {
    const tokens = normalize(query.value).trim().split(/\s+/).filter(Boolean);
    shown = entries.filter(item => (!module.value || module.value === item.module)
      && (!family.value || family.value === item.group)
      && tokens.every(token => item.search.includes(token)));
    page = 0;
    result.textContent = shown.length ? `匹配 ${number.format(shown.length)} 件` : '没有匹配的零件';
    reset.disabled = !query.value && !module.value && !family.value;
    render();
  }

  module.onchange = () => { families(); filter(); };
  family.onchange = query.oninput = filter;
  reset.onclick = () => { query.value = module.value = family.value = ''; families(); filter(); query.focus(); };
  previous.onclick = () => { page--; render(); rows.scrollTop = 0; };
  next.onclick = () => { page++; render(); rows.scrollTop = 0; };

  function load(parts) {
    const titles = new Map();
    for (const item of parts) {
      const group = item.group || item.name;
      if (item.title && !titles.has(group)) titles.set(group, item.title);
    }
    checked.clear();
    entries = parts.map((item, index) => {
      const group = item.group || item.name;
      const module = String(item.module || '');
      const partNo = String(item.part_no || '');
      const familyLabel = titles.get(group) || group.replaceAll('_', ' ');
      const title = item.title || familyLabel;
      const serial = 'P'+String(index+1).padStart(4,'0');
      const code = item.code || serial;
      const search = normalize([serial, code, item.name, group, familyLabel, title, module, partNo].join(' '));
      return {name:item.name, group, module, partNo, familyLabel, title, serial, code, search, position:index};
    });
    entries.sort((a,b) => order.compare(a.module,b.module) || order.compare(a.group,b.group) ||
      a.position - b.position);
    const modules = new Map();
    for (const {module} of entries) {
      if (!module) continue;
      const info = modules.get(module) || {label:module,count:0};
      info.count++;
      modules.set(module, info);
    }
    options(module, modules, '全部总成');
    module.closest('label').hidden = !modules.size;
    families();
    summary.textContent = [modules.size && `${number.format(modules.size)} 个总成`,
      `${number.format(new Set(entries.map(item=>item.group)).size)} 个零件族`,
      `${number.format(entries.length)} 件`].filter(Boolean).join(' · ');
    filters.hidden = false;
    find('drawing-batch-actions').hidden = false;
    filter();
    return new Map(entries.map(item => [item.name,item]));
  }

  function setSelection(name) {
    selected = name;
    for (const button of rows.querySelectorAll('button')) {
      button.setAttribute('aria-current', String(button.dataset.node === name));
    }
  }

  return {load, setSelection, selectedNodes};
}
