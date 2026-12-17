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

export function drawingCatalog(host, select) {
  const find = id => host.querySelector('#'+id);
  const query = find('drawing-search'), module = find('drawing-module'), family = find('drawing-family');
  const summary = find('drawing-catalog-summary'), result = find('drawing-catalog-result');
  const rows = find('drawing-catalog-rows'), range = find('drawing-page-range');
  const previous = find('drawing-page-prev'), next = find('drawing-page-next');
  const filters = find('drawing-filters'), pages = find('drawing-pages');
  const reset = find('drawing-filter-reset');
  let entries = [], shown = [], page = 0, selected = '';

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
      const row = element('li');
      const button = element('button', undefined, 'drawing-catalog-item');
      button.type = 'button';
      button.dataset.node = item.name;
      button.setAttribute('aria-current', String(item.name === selected));
      button.append(element('span', item.serial, 'drawing-catalog-serial'));
      const name = element('span', undefined, 'drawing-catalog-name');
      name.append(element('strong', item.title));
      if (item.title !== item.name) name.append(element('small', item.name));
      button.append(name);
      button.append(element('span', item.partNo, 'drawing-catalog-part-no'));
      button.onclick = () => select(item.name);
      row.append(button);
      rows.append(row);
    }
    const start = page * pageSize + 1, end = Math.min((page+1)*pageSize, shown.length);
    range.textContent = shown.length ? `${number.format(start)}–${number.format(end)} / ${number.format(shown.length)} 件` : '';
    pages.hidden = !shown.length;
    previous.disabled = page === 0;
    next.disabled = end >= shown.length;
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

  function load(parts, metadata, code) {
    const labels = new Map(metadata.map(item => [item.group ?? item.id, item]));
    const titles = new Map();
    for (const item of parts) {
      const group = item.group || item.name;
      if (item.title && !titles.has(group)) titles.set(group, item.title);
    }
    const designCode = String(code || '').replace(/-P\d+.*$/, '') + '-';
    entries = parts.map((item, index) => {
      const group = item.group || item.name;
      const info = labels.get(group) || {};
      const module = String(item.module || info.module || '');
      const partNo = String(item.part_no || info.part_no || '');
      const familyLabel = info.label || titles.get(group) || group.replaceAll('_', ' ');
      const title = item.title || familyLabel;
      const serial = 'P'+String(index+1).padStart(4,'0');
      const search = normalize([serial, designCode+serial, item.name, group, familyLabel, title, module, partNo].join(' '));
      return {name:item.name, group, module, partNo, familyLabel, title, serial, search, position:index};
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
    filter();
    return new Map(entries.map(item => [item.name,item]));
  }

  function setSelection(name) {
    selected = name;
    for (const button of rows.querySelectorAll('button')) {
      button.setAttribute('aria-current', String(button.dataset.node === name));
    }
  }

  return {load, setSelection};
}
