"""Build a self-contained offline browser for drawing-pack instance indexes."""
from collections.abc import Iterable, Mapping
from hashlib import blake2s, sha256
import json
from pathlib import Path
import re
from urllib.parse import quote


_DRAWING_FILES = ("svg", "qc_svg", "dxf", "qc_dxf", "step", "xlsx", "review")
_PACKAGE_FILES = (("BOM.csv", "零件清单"), ("Review.csv", "图纸审查汇总"),
                  ("Inspection.xlsx", "检验汇总表"), ("Inspection.csv", "检验 CSV"))
_BLADE_WORDS = {"airfoil", "airfoils", "blade", "blades", "vane", "vanes"}
_HARDWARE_WORDS = {
    "bearing", "block", "bolt", "carrier", "casing", "cover", "disc", "disk",
    "fastener", "guard", "holder", "hub", "liner", "lock", "nut", "pin",
    "plate", "retainer", "ring", "seal", "shaft", "shroud", "spacer", "support",
}
_BLADE_CHINESE = re.compile(
    r"(?:叶片|动叶|静叶|导叶)(?!(?:安装|保持|压板|定位|工装|固定|护罩|支[座架撑]|"
    r"座|连接|锁|销|轮盘|轮毂))"
)


def _text(value):
    return str(value).strip() if value is not None else ""


def drawing_inventory(receipt):
    """List instance drawing numbers from the BOM without loading geometry."""
    raw = Path(receipt["files"]["bom"]).read_bytes()
    source = json.loads(raw)
    if source.get("units") != "mm" or not source.get("parts"):
        raise ValueError("工程图需要包含零件实例的毫米制装配清单。")
    fingerprint = sha256(raw).hexdigest()[:8].upper()
    components = (receipt.get("machine") or {}).get("components", [])
    labels = {part["id"]: part for part in components if "id" in part}
    rows = []
    names = set()
    for i, part in enumerate(source["parts"], 1):
        name, group = part["name"], part["group"]
        if not isinstance(name, str) or not name or name in names:
            raise ValueError("装配清单缺少唯一零件实例。")
        names.add(name)
        family = labels.get(group, {})
        rows.append({
            "name": name, "group": group, "code": f"{fingerprint}-P{i:04d}",
            "title": part.get("title") or family.get("label") or group,
            "module": part.get("module") or family.get("module") or "",
            "part_no": part.get("part_no") or family.get("part_no") or "",
        })
    return {"parts": rows, "assembly_code": f"{fingerprint}-000"}


def _relative_path(value):
    if not isinstance(value, str):
        return None
    value = value.replace("\\", "/")
    pieces = value.split("/")
    if (value.startswith("/") or ":" in value or ".." in pieces
            or any(ord(char) < 32 or ord(char) == 127 for char in value)):
        return None
    return "/".join(piece for piece in pieces if piece not in {"", "."})


def _file_href(folder, path):
    relative = _relative_path(path)
    return quote(f"{folder}/{relative}" if folder else relative, safe="/") if relative else ""


def _is_blade(part, group, node, title):
    explicit = part.get("blade")
    if isinstance(explicit, bool):
        return explicit
    words = set(re.findall(r"[a-z]+", f"{group} {node}".lower()))
    return not (words & _HARDWARE_WORDS) and bool(
        words & _BLADE_WORDS or _BLADE_CHINESE.search(title)
    )


def _catalog(parts):
    instances = {}
    packages = {}

    def add(raw, folder, default_machine):
        code = _text(raw.get("code"))
        node = _text(raw.get("node"))
        if not (code or node):
            raise ValueError("零件实例缺少实体标识或图号")
        machine = _text(raw.get("machine")) or default_machine
        module = _text(raw.get("module"))
        group = _text(raw.get("group"))
        title = _text(raw.get("title")) or node or code
        key = (folder, machine, node or code)
        if key in instances:
            return
        identifier = blake2s(json.dumps(key, ensure_ascii=False).encode("utf-8"), digest_size=10)
        links = {}
        for kind in _DRAWING_FILES:
            href = _file_href(folder, raw.get(kind))
            if href:
                links[kind] = href
        instances[key] = {
            "id": identifier.hexdigest(), "code": code, "node": node, "title": title,
            "machine": machine, "module": module, "group": group,
            "part_no": _text(raw.get("part_no")), "count": raw.get("count"),
            "blade": _is_blade(raw, group, node, title), "links": links,
        }

    def add_package(folder, machine):
        packages.setdefault(folder, {
            "name": machine or folder or "本包",
            "links": [[_file_href(folder, path), label] for path, label in _PACKAGE_FILES],
        })

    flat_rows = []
    for item in parts:
        if "parts" in item:
            original_folder = item.get("folder", "")
            folder = _relative_path(original_folder)
            if folder is None:
                raise ValueError("解包目录必须是目录页下的相对路径")
            machine = _text(item.get("machine"))
            for part in item["parts"]:
                add(part, folder, machine)
            add_package(folder, machine)
        else:
            flat_rows.append(item)
            add(item, "", "")
    if flat_rows and len({_text(part.get("machine")) for part in flat_rows}) <= 1:
        add_package("", _text(flat_rows[0].get("machine")))

    return {"parts": list(instances.values()), "packages": list(packages.values())}


def index_html(parts: Iterable[Mapping], *, assemblies=False, packages=True) -> str:
    """Render packed instances without network resources or a separate data file.

    Pass one instance list, a combined list whose links are already relative to
    this page, or batches as {"machine": name, "folder": path, "parts": rows}.
    A batch folder is relative to the HTML file and prefixes its drawing links.
    """
    catalog = _catalog(parts)
    if not packages:
        catalog["packages"] = []
    rows = catalog["parts"]
    data = json.dumps(catalog, ensure_ascii=False, separators=(",", ":"))
    data = data.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
    return (
        _HTML.replace("__INSTANCE_COUNT__", f"{len(rows):,}")
        .replace("__FAMILY_COUNT__", f"{len({row['group'] for row in rows if row['group']}):,}")
        .replace("__MODULE_COUNT__", f"{len({row['module'] for row in rows if row['module']}):,}")
        .replace("__OVERVIEW__", '<a href="Assembly.html">整机与各总成图</a><a href="Occurrences.csv">装配实例表</a><a href="Families.csv">分组清单</a>' if assemblies else "")
        .replace("__CATALOG_DATA__", data)
    )


_HTML = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>零件图纸目录 | 3D Maker</title>
<style>
:root{color-scheme:light;--ink:#162f3a;--muted:#516775;--line:#d5e2e7;--accent:#075c62;--paper:#fff;--wash:#edf3f5}
*{box-sizing:border-box}
body{margin:0;color:var(--ink);background:var(--wash);font:15px/1.55 "Microsoft YaHei","PingFang SC",sans-serif}
main{max-width:1600px;margin:auto;padding:28px clamp(16px,3vw,48px) 48px}
h1,h2,h3,p{margin:0}h1{font-size:clamp(25px,3vw,40px);line-height:1.2;letter-spacing:-.03em}
h2{font-size:18px}h3{font-size:17px;overflow-wrap:anywhere}
a{color:var(--accent)}button,input,select{font:inherit}
button:focus-visible,a:focus-visible,input:focus-visible,select:focus-visible{outline:3px solid #087c87;outline-offset:2px}
[hidden]{display:none!important}
.masthead{display:flex;justify-content:space-between;gap:22px;align-items:center;padding-bottom:23px;border-bottom:2px solid var(--accent);flex-wrap:wrap}
.stats{display:flex;flex-wrap:wrap;gap:8px 22px;color:var(--muted);font-size:13px}
.stats strong{color:var(--ink);font-size:21px;font-variant-numeric:tabular-nums;margin-right:6px}
.section{margin-top:22px}
.modules{display:grid;grid-template-columns:repeat(auto-fill,minmax(185px,1fr));gap:8px;margin-top:10px}
.module{background:var(--paper);border:1px solid var(--line);border-left:3px solid #88a9ad;border-radius:4px;text-align:left;padding:8px 11px;color:var(--ink);cursor:pointer;overflow-wrap:anywhere}
.module strong,.module small{display:block}.module small{color:var(--muted);margin-top:2px}
.module:hover,.module[aria-pressed=true]{border-color:var(--accent);background:#e3f1f0}
.packages{display:flex;flex-wrap:wrap;gap:7px 18px;margin-top:12px;font-size:13px}
.package{display:flex;gap:10px;align-items:center;flex-wrap:wrap}
.package strong{color:var(--muted)}
.workspace{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,.96fr);gap:16px;align-items:start}
.panel{background:var(--paper);border:1px solid var(--line);border-radius:6px;min-width:0}
.toolbar,.viewer-head{padding:13px 15px;border-bottom:1px solid var(--line)}
.filters{display:grid;grid-template-columns:repeat(auto-fit,minmax(125px,1fr));gap:8px;margin-top:10px}
.filters label{display:flex;flex-direction:column;min-width:0;font-size:13px;color:var(--muted);gap:3px}
.filters .search{grid-column:1/-1}
input,select{width:100%;min-width:0;border:1px solid #a0b5bc;border-radius:4px;padding:7px 9px;background:white;color:var(--ink)}
select{overflow:hidden;text-overflow:ellipsis}
.result-line,.pager{display:flex;justify-content:space-between;align-items:center;gap:7px;flex-wrap:wrap;color:var(--muted);font-size:13px}
.result-line{margin-top:9px}
.tscroll{overflow:auto;max-height:min(66vh,650px)}
table{width:100%;border-collapse:collapse;font-size:14px;table-layout:fixed}
th,td{padding:8px 9px;text-align:left;border-bottom:1px solid var(--line);vertical-align:top;overflow-wrap:anywhere}
th:first-child{width:27%}th:nth-child(2){width:45%}
th{background:#e9f1f3;color:#334f5b;position:sticky;top:0;z-index:1}
tr:hover td,tr.current td{background:#eef8f7}
td small,.part-meta{display:block;color:var(--muted);font-size:12px;overflow-wrap:anywhere}
.pick{padding:0;border:0;background:none;color:var(--accent);font-weight:700;text-align:left;cursor:pointer;overflow-wrap:anywhere}
.pick:hover{text-decoration:underline}
.pager{justify-content:flex-end}
.pager button,.tabs button{background:white;color:var(--ink);border:1px solid #a0b5bc;border-radius:4px;padding:4px 9px;cursor:pointer}
.pager button[disabled],.tabs button[disabled]{opacity:.55;cursor:default}
.viewer{position:sticky;top:12px}
.part-meta{margin-top:6px}
.tabs,.downloads{display:flex;flex-wrap:wrap;gap:6px;margin-top:11px}
.tabs button[aria-pressed=true]{background:var(--accent);border-color:var(--accent);color:white}
.sheet{min-height:200px;background:#e9eff1;padding:12px;display:grid;place-items:center}
.sheet a{display:block;width:100%;box-shadow:0 1px 6px #314b5530}
.sheet img{display:block;width:100%;height:auto;background:white}
.sheet p,.empty{padding:16px;color:var(--muted);text-align:center}
.downloads{margin:0;padding:12px 15px;border-top:1px solid var(--line)}
.downloads a{padding:4px 8px;border:1px solid #a0b5bc;border-radius:4px;text-decoration:none;font-size:13px}
.downloads a:hover{background:#e3f1f0}
@media(max-width:900px){.workspace{grid-template-columns:1fr}.viewer{position:static}.tscroll{max-height:none}}
</style>
</head>
<body>
<main>
<header class="masthead">
  <h1>零件图纸目录</h1>
  <div class="stats"><span><strong>__INSTANCE_COUNT__</strong>实体零件</span><span><strong>__FAMILY_COUNT__</strong>零件族</span><span><strong>__MODULE_COUNT__</strong>总成</span></div>
</header>
<section class="section" aria-labelledby="modules-label">
  <h2 id="modules-label">全部总成</h2>
  <p class="empty" id="no-modules" hidden>暂无总成数据</p>
  <div class="modules" id="modules"></div>
  <nav class="packages" id="packages" aria-label="批量文件">__OVERVIEW__</nav>
</section>
<div class="workspace section">
  <section class="panel" aria-labelledby="results-label">
    <div class="toolbar">
      <h2 id="results-label">零件检索</h2>
      <div class="filters">
        <label class="search">搜索<input id="query" type="search" placeholder="图号、设计号、零件名、实体或零件族" autocomplete="off"></label>
        <label id="machine-label" hidden>机型<select id="machine"></select></label>
        <label>总成<select id="module"></select></label>
        <label>零件族<select id="family"></select></label>
        <label>零件范围<select id="scope"><option value="">全部零件</option><option value="other">非叶片</option><option value="blade">叶片</option></select></label>
      </div>
      <div class="result-line">
        <span id="result-count" aria-live="polite"></span>
        <nav class="pager" id="pager" aria-label="搜索结果分页" hidden><button id="prev" type="button">上一页</button><span id="page"></span><button id="next" type="button">下一页</button></nav>
      </div>
    </div>
    <div class="tscroll" id="table-scroll">
      <table aria-label="零件实例"><thead><tr><th scope="col">图号 / 设计号</th><th scope="col">零件 / 实体</th><th scope="col">总成 / 零件族</th></tr></thead><tbody id="results"></tbody></table>
    </div>
    <p class="empty" id="no-results" hidden>没有符合条件的零件</p>
  </section>
  <section class="panel viewer" id="viewer" aria-labelledby="viewer-title">
    <div class="viewer-head">
      <h2 id="viewer-title">图纸预览</h2>
      <h3 id="part-title" hidden></h3>
      <p class="part-meta" id="part-meta"></p>
      <div class="tabs" id="tabs" aria-label="图纸类型" hidden>
        <button id="original" type="button" aria-pressed="true">原图</button>
        <button id="balloon" type="button" aria-pressed="false">气泡图</button>
      </div>
    </div>
    <div class="sheet">
      <a id="expand" target="_blank" rel="noopener" hidden><img id="drawing" alt=""></a>
      <p id="no-drawing">请选择一个零件</p>
    </div>
    <nav class="downloads" id="downloads" aria-label="单件下载" hidden></nav>
  </section>
</div>
<noscript><p class="section">请在浏览器中启用 JavaScript，以使用离线检索和图纸预览。</p></noscript>
</main>
<script type="application/json" id="catalog-data">__CATALOG_DATA__</script>
<script>
"use strict";
const get = (id) => document.getElementById(id);
const data = JSON.parse(get("catalog-data").textContent);
const collator = new Intl.Collator("zh-CN", {numeric:true, sensitivity:"base"});
const number = new Intl.NumberFormat("zh-CN");
const compare = (left, right) => collator.compare(left, right);
const norm = (value) => value.normalize("NFKC").toLowerCase();
const parts = data.parts.sort((a, b) =>
  Number(a.blade) - Number(b.blade) || compare(a.machine, b.machine) ||
  compare(a.module, b.module) || compare(a.title, b.title) || compare(a.code || a.node, b.code || b.node));
for (const part of parts) {
  part.search = norm([part.code, part.part_no, part.title, part.node, part.machine, part.module, part.group].join(" "));
}
const partsById = new Map(parts.map((part) => [part.id, part]));
const query = get("query"), machine = get("machine"), moduleFilter = get("module");
const family = get("family"), scope = get("scope");
const missing = {machine:"未注明机型", module:"未划分总成", group:"未分族"};
const downloads = [["dxf","原图 DXF"],["qc_dxf","气泡 DXF"],["step","STEP"],["xlsx","检验 Excel"],["review","图审 JSON"]];
const pageSize = 40;
let results = [], selected = null, page = 0, drawingMode = "svg";

function element(name, content) {
  const node = document.createElement(name);
  if (content !== undefined) node.textContent = content;
  return node;
}

function values(rows, key) {
  return [...new Set(rows.map((part) => part[key]))].sort((a, b) => !a - !b || compare(a,b));
}

function options(select, rows, key, allLabel) {
  const previous = select.value;
  const entries = values(rows, key).map((value) => new Option(value || missing[key], "v:" + value));
  select.replaceChildren(new Option(allLabel, ""), ...entries);
  if (entries.some((entry) => entry.value === previous)) select.value = previous;
}

function matches(part, select, key) {
  return select.value === "" || select.value === "v:" + part[key];
}

function drawModules(inMachine) {
  const subsets = new Map();
  for (const part of inMachine) {
    if (!subsets.has(part.module)) subsets.set(part.module, {count:0, nonBlade:0, groups:new Set()});
    const section = subsets.get(part.module);
    section.count++;
    if (!part.blade) section.nonBlade++;
    if (part.group) section.groups.add(part.group);
  }
  const buttons = [];
  for (const label of values(inMachine, "module")) {
    const item = subsets.get(label);
    const button = element("button");
    button.type = "button";
    button.className = "module";
    button.setAttribute("aria-pressed", String(moduleFilter.value === "v:" + label));
    const other = item.nonBlade < item.count ? " · 非叶片 " + number.format(item.nonBlade) : "";
    button.append(element("strong", label || missing.module),
      element("small", number.format(item.count) + " 件 · " + number.format(item.groups.size) + " 族" + other));
    button.addEventListener("click", () => {
      const value = "v:" + label;
      moduleFilter.value = moduleFilter.value === value ? "" : value;
      family.value = "";
      applyFilters();
      get("results-label").scrollIntoView({block:"nearest"});
      moduleFilter.focus({preventScroll:true});
    });
    buttons.push(button);
  }
  get("modules").replaceChildren(...buttons);
  get("no-modules").hidden = Boolean(buttons.length);
}

function applyFilters(preferred = null) {
  const inMachine = parts.filter((part) => matches(part, machine, "machine"));
  options(moduleFilter, inMachine, "module", "全部总成");
  const inModule = inMachine.filter((part) => matches(part, moduleFilter, "module"));
  options(family, inModule, "group", "全部零件族");
  drawModules(inMachine);
  const tokens = norm(query.value).trim().split(/\\s+/).filter(Boolean);
  results = inModule.filter((part) => matches(part, family, "group") &&
    (!scope.value || part.blade === (scope.value === "blade")) &&
    tokens.every((token) => part.search.includes(token)));
  const at = preferred ? results.indexOf(preferred) : -1;
  page = at < 0 ? 0 : Math.floor(at / pageSize);
  setPart(at < 0 ? results[0] : preferred);
  showPage();
}

function setPart(part) {
  const next = part || null;
  if (selected !== next) drawingMode = next?.links.svg ? "svg" : "qc_svg";
  selected = next;
  get("part-title").hidden = !next;
  get("part-title").textContent = next?.title || "";
  get("part-meta").textContent = next ?
    [next.machine, next.module, next.group, next.code, next.node && next.node !== next.code && next.node,
     next.part_no && "设计号 " + next.part_no,
     Number.isInteger(next.count) && "气泡 " + number.format(next.count)].filter(Boolean).join(" · ") : "";
  const links = next?.links || {};
  const items = [];
  for (const [key, label] of downloads) {
    if (!links[key]) continue;
    const link = element("a", label);
    link.href = links[key];
    link.download = "";
    items.push(link);
  }
  get("downloads").replaceChildren(...items);
  get("downloads").hidden = !items.length;
  showDrawing();
}

function showDrawing() {
  const links = selected?.links || {};
  const path = links[drawingMode];
  const original = get("original"), balloon = get("balloon");
  original.disabled = !links.svg;
  balloon.disabled = !links.qc_svg;
  original.setAttribute("aria-pressed", String(Boolean(links.svg) && drawingMode === "svg"));
  balloon.setAttribute("aria-pressed", String(Boolean(links.qc_svg) && drawingMode === "qc_svg"));
  get("tabs").hidden = !links.svg && !links.qc_svg;
  const image = get("drawing"), expand = get("expand"), message = get("no-drawing");
  message.hidden = Boolean(path);
  message.textContent = selected ? "此零件未提供图纸预览" : "请选择一个零件";
  expand.hidden = !path;
  if (path) {
    expand.href = path;
    expand.title = "在新窗口打开图纸";
    image.alt = selected.title + (drawingMode === "svg" ? " 原图" : " 气泡图");
    if (image.getAttribute("src") !== path) image.src = path;
  } else {
    image.removeAttribute("src");
    expand.removeAttribute("href");
  }
}

function showPage() {
  const rows = [];
  for (const part of results.slice(page * pageSize, (page + 1) * pageSize)) {
    const row = element("tr");
    const code = element("td");
    const button = element("button", part.code || part.node);
    button.type = "button";
    button.className = "pick";
    button.dataset.part = part.id;
    button.setAttribute("aria-label", "查看 " + part.title + " " + (part.code || part.node));
    button.setAttribute("aria-current", String(part === selected));
    row.classList.toggle("current", part === selected);
    button.addEventListener("click", () => {
      if (location.hash !== "#" + part.id) location.hash = part.id;
      pickFromHash();
      if (innerWidth <= 900) get("viewer").scrollIntoView({block:"start"});
    });
    code.append(button);
    if (part.part_no) code.append(element("small", part.part_no));
    const title = element("td", part.title);
    if (part.node && part.node !== part.title) title.append(element("small", part.node));
    const group = element("td", part.module || missing.module);
    group.append(element("small", part.group || missing.group));
    if (part.machine && !machine.value) group.append(element("small", part.machine));
    row.append(code, title, group);
    rows.push(row);
  }
  get("results").replaceChildren(...rows);
  get("table-scroll").scrollTop = 0;
  get("no-results").hidden = Boolean(results.length);
  get("result-count").textContent = "找到 " + number.format(results.length) + " 件";
  const pages = Math.max(1, Math.ceil(results.length / pageSize));
  get("pager").hidden = pages === 1;
  get("page").textContent = (page + 1) + " / " + pages;
  get("prev").disabled = page === 0;
  get("next").disabled = page + 1 === pages;
}

function pickFromHash() {
  const target = partsById.get(location.hash.slice(1));
  if (!target) return;
  const at = results.indexOf(target);
  if (at >= 0) {
    const nextPage = Math.floor(at / pageSize);
    setPart(target);
    if (nextPage !== page) {
      page = nextPage;
      showPage();
    } else {
      for (const button of get("results").querySelectorAll("button.pick")) {
        const current = button.dataset.part === target.id;
        button.setAttribute("aria-current", String(current));
        button.closest("tr").classList.toggle("current", current);
      }
    }
    return;
  }
  query.value = machine.value = moduleFilter.value = family.value = scope.value = "";
  applyFilters(target);
}

for (const pack of data.packages) {
  const group = element("div");
  group.className = "package";
  if (data.packages.length > 1) group.append(element("strong", pack.name));
  for (const [href, label] of pack.links) {
    const link = element("a", label);
    link.href = href;
    link.download = "";
    group.append(link);
  }
  get("packages").append(group);
}

options(machine, parts, "machine", "全部机型");
get("machine-label").hidden = values(parts, "machine").length <= 1;
machine.addEventListener("change", () => {
  moduleFilter.value = family.value = "";
  applyFilters();
});
moduleFilter.addEventListener("change", () => {
  family.value = "";
  applyFilters();
});
family.addEventListener("change", () => applyFilters());
scope.addEventListener("change", () => applyFilters());
query.addEventListener("input", () => applyFilters());
get("prev").addEventListener("click", () => { page--; showPage(); });
get("next").addEventListener("click", () => { page++; showPage(); });
get("original").addEventListener("click", () => { drawingMode = "svg"; showDrawing(); });
get("balloon").addEventListener("click", () => { drawingMode = "qc_svg"; showDrawing(); });
get("drawing").addEventListener("error", () => {
  get("expand").hidden = true;
  get("no-drawing").hidden = false;
  get("no-drawing").textContent = "图纸文件无法读取，请确认目录页与零件文件的相对位置。";
});
window.addEventListener("hashchange", pickFromHash);
applyFilters(partsById.get(location.hash.slice(1)));
</script>
</body>
</html>
"""
