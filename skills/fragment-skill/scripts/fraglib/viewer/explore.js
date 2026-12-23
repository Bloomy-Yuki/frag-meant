// ------------------------------------------------------------------ fields of the pages

// Per field: one byte per page (its value), or for categories a list per page.
const facetOf = new Map(meta.facets.map((f) => [f.key, f]));
let facetsReady = null;

function loadFacets() {
  return facetsReady ??= (async () => {
    const { raw } = await run("facets", { text: await part("facets") });
    let at = 0;
    for (const f of meta.facets) {
      if (f.many) {
        f.first = new Uint32Array(N + 1);
        for (let i = 0; i < N; i++) f.first[i + 1] = f.first[i] + raw[at + i];
        at += N;
      }
      const size = f.many ?? N;
      f.of = raw.subarray(at, at + size);
      at += size;
    }
  })().catch((e) => { facetsReady = null; say(e.message); throw e; });
}

// ------------------------------------------------------------------ colors

const PALETTE = ["#e8806a", "#5fb0ee", "#8fce72", "#d79be8", "#e9c258", "#5fd0c0", "#f08cb4", "#8f9df5",
  "#c9d468", "#e39b57", "#74c69a", "#b3a08c"];
const GRAY = "#9ea1a8", REST = "#787b82", UNSET = "#54575e";
const GOOD = "#7cc98a", FAIR = "#e9c258", BAD = "#ec6f62";
const MEANING = {
  reviewed: GOOD, "not reviewed": REST, "up to date": GOOD, stale: BAD, "not written": UNSET,
  high: BAD, medium: FAIR, low: GOOD, yes: PALETTE[1], none: REST, "not set": UNSET,
};

// Colors people picked themselves. The browser may not let a page from disk store anything.
let custom = {};
try { custom = JSON.parse(localStorage.getItem("frag-graph-colors")) ?? {}; } catch { /* keep the defaults */ }
const saveCustom = () => { try { localStorage.setItem("frag-graph-colors", JSON.stringify(custom)); } catch { /* until reload */ } };

const mix = (a, b, t) => `#${[1, 3, 5].map((i) => Math.round(parseInt(a.slice(i, i + 2), 16) * (1 - t)
  + parseInt(b.slice(i, i + 2), 16) * t).toString(16).padStart(2, "0")).join("")}`;
const rgb = (hex) => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16));

// Folders (ending in "/") and files that got a color. Nothing is colored until somebody picks
// it. Where one is inside another, the inner one wins.
const picked = new Map();
const PICKED = "frag-graph-folders";
try {
  const saved = JSON.parse(localStorage.getItem(PICKED))?.[meta.project] ?? {};
  for (const [path, color] of Object.entries(saved)) if (/^#[0-9a-f]{6}$/i.test(color)) picked.set(path, color);
} catch { /* start without any */ }
function savePicked() {
  try {
    const all = JSON.parse(localStorage.getItem(PICKED)) ?? {};
    localStorage.setItem(PICKED, JSON.stringify({ ...all, [meta.project]: Object.fromEntries(picked) }));
  } catch { /* until reload */ }
}
function pickFolder(path) {
  if (picked.has(path)) picked.delete(path);
  else {
    const used = new Set(picked.values());
    picked.set(path, PALETTE.find((c) => !used.has(c)) ?? PALETTE[picked.size % PALETTE.length]);
  }
  savePicked();
  paint(); showLegend(); wake();
}

// The pages of a folder or file: [first, after the last]. Pages are sorted, so they are one run.
function pagesIn(path) {
  const { raw, files, firstPage } = names, want = new TextEncoder().encode(path), folder = path.endsWith("/");
  let from = -1, to = -1;
  for (let f = 0; f < firstPage.length - 1; f++) {
    const at = files[f], size = files[f + 1] - 1 - at;
    let same = folder ? size > want.length : size === want.length;
    for (let k = 0; same && k < want.length; k++) same = raw[at + k] === want[k];
    if (same) { if (from < 0) from = f; to = f + 1; } else if (from >= 0) break;
  }
  return from < 0 ? [0, 0] : [firstPage[from], firstPage[to]];
}

function scheme(key) {
  if (key === "none") return { names: ["all pages"], sizes: [N], standard: () => GRAY };
  if (key === "folder") {
    const paths = [...picked.keys()].sort();
    return { names: paths, sizes: paths.map((p) => { const [a, z] = pagesIn(p); return z - a; }), standard: (k) => picked.get(paths[k]) };
  }
  const { values, counts } = facetOf.get(key);
  return { names: values, sizes: counts, standard: (k) => {
    if (key === "health" && k < 10) return k < 5 ? mix(BAD, FAIR, k / 4.5) : mix(FAIR, GOOD, (k - 4.5) / 4.5);
    if (values[k] === "not set") return UNSET;
    if (["category", "kind", "language", "reviewer"].includes(key)) return PALETTE[k] ?? REST;
    return MEANING[values[k]] ?? PALETTE[k % PALETTE.length];
  } };
}
let colorBy = "none";
const colorKey = (name) => `${colorBy}/${name}`;
function colorsNow() {
  const { names, standard } = scheme(colorBy);
  if (colorBy === "folder") return names.map((_, k) => standard(k));
  return names.map((name, k) => /^#[0-9a-f]{6}$/i.test(custom[colorKey(name)]) ? custom[colorKey(name)] : standard(k));
}

function paint() {
  const colors = colorsNow().map(rgb);
  const set = (i, [red, green, blue]) => { looks[i * 4] = red; looks[i * 4 + 1] = green; looks[i * 4 + 2] = blue; };
  if (colorBy === "none") for (let i = 0; i < N; i++) set(i, colors[0]);
  else if (colorBy === "folder") {
    const plain = rgb(/^#[0-9a-f]{6}$/i.test(custom["none/all pages"]) ? custom["none/all pages"] : GRAY);
    for (let i = 0; i < N; i++) set(i, plain);
    for (const path of [...picked.keys()].sort((a, b) => a.length - b.length)) {
      const color = rgb(picked.get(path)), [from, to] = pagesIn(path);
      for (let i = from; i < to; i++) set(i, color);
    }
  } else {
    const { of, first } = facetOf.get(colorBy);       // a page with several categories gets the most common one
    for (let i = 0; i < N; i++) set(i, colors[of[first ? first[i] : i]]);
  }
  looksTexture.set();
}

const LEGEND_ROWS = 13;
let paintSoon = 0;
function showLegend() {
  const { names: values, sizes } = scheme(colorBy), colors = colorsNow(), byFolder = colorBy === "folder";
  const used = values.map((_, k) => k).filter((k) => sizes[k]);
  const rows = (byFolder ? used : used.slice(0, LEGEND_ROWS)).map((k) => {
    const value = values[k], swatch = el("input", { type: "color", value: colors[k], title: "Change this color" });
    swatch.setAttribute("aria-label", `Color of ${value}`);
    swatch.oninput = () => {
      if (byFolder) { picked.set(value, swatch.value); savePicked(); }
      else { custom[colorKey(value)] = swatch.value; saveCustom(); }
      cancelAnimationFrame(paintSoon);
      paintSoon = requestAnimationFrame(() => { paint(); wake(); });
      $("colors-reset").hidden = false;
    };
    const name = colorBy === "none" ? el("span", { textContent: value })
      : button("", () => byFolder ? toggleFolder(value, pagesIn(value)) : toggleValue(colorBy, k));
    // Long paths break after a slash.
    if (colorBy !== "none") name.append(...value.split(/(?<=\/)(?=.)/).flatMap((part, i) => i ? [el("wbr"), part] : [part]));
    if (colorBy !== "none") { name.title = "Show only these pages"; name.filter = byFolder ? ["folder", value] : [colorBy, k]; }
    const row = el("li", {}, swatch, name, el("small", { textContent: number(sizes[k]) }));
    if (byFolder) {
      const remove = button("×", () => pickFolder(value), "remove");
      remove.title = "Remove this color";
      remove.setAttribute("aria-label", `Remove the color of ${value}`);
      row.append(remove);
    }
    return row;
  });
  if (rows.length < used.length) rows.push(el("li", { className: "none", textContent: `and ${used.length - rows.length} more` }));
  if (byFolder && !rows.length) rows.push(el("li", { className: "none", textContent: "Pick folders below to give them a color." }));
  $("legend").replaceChildren(...rows);
  $("legend").classList.toggle("folders", byFolder);
  $("picker").hidden = !byFolder;
  $("colors-suggest").hidden = !byFolder || picked.size > 0 || !meta.folders.length;
  $("colors-reset").textContent = byFolder ? "Remove all colors" : "Use the standard colors";
  $("colors-reset").hidden = byFolder ? !picked.size : !values.some((value) => custom[colorKey(value)]);
  for (const box of $("picker").querySelectorAll("input")) box.checked = picked.has(box.path);
  syncFilters();
}

$("colors-reset").onclick = () => {
  if (colorBy === "folder") { picked.clear(); savePicked(); }
  else { for (const value of scheme(colorBy).names) delete custom[colorKey(value)]; saveCustom(); }
  paint(); showLegend(); wake();
};
$("colors-suggest").onclick = () => {
  meta.folders.forEach((path, k) => picked.set(path, PALETTE[k % PALETTE.length]));
  savePicked();
  paint(); showLegend(); wake();
};

const colorSelect = $("color-by");
colorSelect.append(new Option("nothing", "none"), new Option("folder", "folder"),
  ...meta.facets.map((f) => new Option(f.name.toLowerCase(), f.key)));
colorSelect.onchange = async () => {
  const wanted = colorSelect.value;
  if (facetOf.has(wanted)) try { await loadFacets(); } catch { colorSelect.value = colorBy; return; }
  if (colorSelect.value !== wanted) return;           // changed again in the meantime
  colorBy = wanted;
  paint(); showLegend(); wake();
};

// ------------------------------------------------------------------ filters

// Within a field a page needs one of the chosen values; it has to pass every field.
const chosen = new Map();                             // field -> set of value numbers
const folders = new Map();                            // folder -> [first page, page after the last, ...]
let shownCount = N, refreshes = 0;

function filterMask() {
  const only = focus?.reached && focus.show !== "dim";
  if (!chosen.size && !folders.size && !only) return null;
  const mask = new Uint8Array(N).fill(folders.size ? 0 : 1);
  for (const ranges of folders.values()) for (let r = 0; r < ranges.length; r += 2) mask.fill(1, ranges[r], ranges[r + 1]);
  for (const [key, values] of chosen) {
    const { of, first } = facetOf.get(key), good = new Uint8Array(256);
    values.forEach((v) => { good[v] = 1; });
    if (!first) for (let i = 0; i < N; i++) mask[i] &= good[of[i]];
    else for (let i = 0; i < N; i++) {
      let any = 0;
      for (let k = first[i]; k < first[i + 1]; k++) any |= good[of[k]];
      mask[i] &= any;
    }
  }
  if (only) { const wanted = focus.show === "only"; for (let i = 0; i < N; i++) if (focus.reached[i] > 0 !== wanted) mask[i] = 0; }
  return mask;
}

// Work out again what each arrangement shows. Selections are made in the worker; when
// something changes meanwhile, the older result is thrown away.
async function refresh() {
  const turn = ++refreshes, mask = filterMask(), reached = focus?.show === "dim" ? focus.reached : null;
  const traced = reached && Uint8Array.from(reached, (d) => d > 0 ? 1 : 0);
  const made = await Promise.all(views.map(async (view, which) => view?.links && {
    view, shown: mask && await selection(which, mask), trace: traced && await selection(which, traced) }));
  if (turn !== refreshes) { made.forEach((m) => { m?.shown?.free(); m?.trace?.free(); }); return false; }
  for (const m of made) if (m) {
    m.view.shown?.free(); m.view.trace?.free();
    m.view.shown = m.shown; m.view.trace = m.trace;
  }
  shownCount = mask ? mask.reduce((a, b) => a + b, 0) : N;
  $("shown").hidden = !mask;
  $("shown").textContent = shownCount ? `Showing ${number(shownCount)} of ${plural(N, "page")}` : "No page passes all of these filters.";
  tip.hidden = true;
  wake();
  return true;
}

function toggle(map, key, value) {
  if (map.has(key)) map.delete(key); else map.set(key, value);
}
function toggleFolder(name, ranges) { toggle(folders, name, ranges); syncFilters(); refresh(); }
async function toggleValue(key, value) {
  const values = chosen.get(key) ?? new Set();
  if (values.has(value)) values.delete(value); else values.add(value);
  if (values.size) chosen.set(key, values); else chosen.delete(key);
  syncFilters();
  try { await loadFacets(); } catch { chosen.delete(key); syncFilters(); return; }
  refresh();
}
const isOn = ([key, value]) => key === "folder" ? folders.has(value) : !!chosen.get(key)?.has(value);

// Bring every checkbox, legend entry and tag in line with what is chosen.
function syncFilters() {
  for (const box of $("filters").querySelectorAll("input")) box.checked = isOn(box.filter);
  for (const b of $("legend").querySelectorAll("button")) if (b.filter) b.setAttribute("aria-pressed", String(isOn(b.filter)));
  const tags = [...folders].map(([name, ranges]) => [name, () => toggleFolder(name, ranges)]);
  for (const [key, values] of chosen) for (const v of values) {
    const { name, values: all } = facetOf.get(key);
    tags.push([`${name}: ${all[v]}`, () => toggleValue(key, v)]);
  }
  $("active").replaceChildren(...tags.map(([text, remove]) => {
    const b = button(text, remove);
    b.setAttribute("aria-label", `Remove the filter ${text}`);
    b.append(el("span", { textContent: "×" }));
    return b;
  }), ...tags.length > 1 ? [button("Clear all", clearFilters, "clear")] : []);
}
function clearFilters() { folders.clear(); chosen.clear(); syncFilters(); refresh(); }

function checkRow(text, count, checked, change, props) {
  const box = Object.assign(el("input", { type: "checkbox", checked }), props);
  box.onchange = change;
  return el("label", {}, box, el("span", { textContent: text }), el("small", { textContent: number(count) }));
}

// A long list that grows on demand.
function longList(items, row, step = 40) {
  const list = el("ul"), more = button("", () => grow(), "more");
  let count = 0;
  const grow = () => {
    list.append(...items.slice(count, count + step).map((item) => el("li", {}, ...row(item))));
    count += step;
    more.hidden = count >= items.length;
    more.textContent = `Show ${number(Math.min(step, items.length - count))} more`;
  };
  grow();
  return [list, more];
}

// Folders and files right inside a folder, from the sorted list of files.
function inside(prefix, from, to) {
  const found = [];
  for (let f = from; f < to; f++) {
    const rest = cut(names.files, f).slice(prefix.length), slash = rest.indexOf("/"), name = slash < 0 ? rest : rest.slice(0, slash + 1);
    const last = found.at(-1);
    if (last?.name === name) last.to = f + 1; else found.push({ name, path: prefix + name, from: f, to: f + 1 });
  }
  return found;
}
// The folder tree. `row` makes the checkbox of an entry from its name, path and pages.
function folderList(prefix, from, to, row) {
  return longList(inside(prefix, from, to), ({ name, path, from: a, to: z }) => {
    const entry = row(name, path, [names.firstPage[a], names.firstPage[z]]);
    if (!name.endsWith("/")) return [entry];
    const open = button("", () => {
      const now = open.getAttribute("aria-expanded") !== "true";
      open.setAttribute("aria-expanded", String(now));
      if (now && !below.childElementCount) below.append(...folderList(path, a, z, row));
      below.hidden = !now;
    }, "twist");
    open.setAttribute("aria-expanded", "false");
    open.setAttribute("aria-label", `Open ${path}`);
    const below = el("div", { hidden: true });
    return [open, entry, below];
  });
}

function filterSection(title, fill) {
  const box = el("details", {}, el("summary", { textContent: title }));
  box.ontoggle = () => { if (box.open && box.childElementCount === 1) box.append(...fill()); };
  return box;
}
$("filters").append(
  filterSection("Folder", () => folderList("", 0, names.firstPage.length - 1, (name, path, pages) =>
    checkRow(name, pages[1] - pages[0], folders.has(path), () => toggleFolder(path, pages), { filter: ["folder", path] }))),
  ...meta.facets.map((f) => filterSection(f.name, () => longList(f.values.map((_, k) => k).filter((k) => f.counts[k]),
    (k) => [checkRow(f.values[k], f.counts[k], isOn([f.key, k]), () => toggleValue(f.key, k), { filter: [f.key, k] })]))));

$("picker").ontoggle = () => {
  if ($("picker").open && $("picker").childElementCount === 1) $("picker").append(...folderList("", 0, names.firstPage.length - 1,
    (name, path, pages) => checkRow(name, pages[1] - pages[0], picked.has(path), () => pickFolder(path), { path })));
};

// ------------------------------------------------------------------ following links, and paths

// One thing at a time is in focus:
//   {from, direction, reached, count, far, show}: all pages that can be reached from one page
//   {from, to, steps, kind}: a path
let focus = null, routed = null, pathFrom = -1;
const traceLooks = new Uint8Array(N * 4);
const traceTexture = texture(traceLooks, gl.RGBA8, gl.RGBA, gl.UNSIGNED_BYTE);
const RAMP = { out: ["#ffcf70", "#a8452c"], in: ["#8fd0ff", "#4a4fc4"] };

// Breadth first from `start`; `reached` is the number of links away plus one, 0 for never.
function reach(start, direction) {
  const [at, adj] = direction === "out" ? [adjacency.outAt, adjacency.outAdj] : [adjacency.inAt, adjacency.inAdj];
  const reached = new Uint32Array(N), queue = new Uint32Array(N);
  let head = 0, tail = 1;
  queue[0] = start; reached[start] = 1;
  while (head < tail) {
    const i = queue[head++];
    for (let k = at[i]; k < at[i + 1]; k++) if (!reached[adj[k]]) { reached[adj[k]] = reached[i] + 1; queue[tail++] = adj[k]; }
  }
  return { reached, pages: queue.slice(0, tail), far: reached[queue[tail - 1]] - 1 };
}

function shortest(start, goal, directions) {
  const lists = { out: [adjacency.outAt, adjacency.outAdj], in: [adjacency.inAt, adjacency.inAdj] };
  const before = new Int32Array(N).fill(-1), queue = new Uint32Array(N);
  let head = 0, tail = 1;
  queue[0] = start; before[start] = start;
  while (head < tail && before[goal] < 0) {
    const i = queue[head++];
    for (const d of directions) {
      const [at, adj] = lists[d];
      for (let k = at[i]; k < at[i + 1]; k++) if (before[adj[k]] < 0) { before[adj[k]] = i; queue[tail++] = adj[k]; }
    }
  }
  if (before[goal] < 0) return null;
  const steps = [goal];
  while (steps[0] !== start) steps.unshift(before[steps[0]]);
  return steps;
}

// Show as much of the graph as these pages take up, leaving out the farthest few.
function flyTo(pages) {
  const some = pages.length > 4000 ? Array.from({ length: 4000 }, (_, k) => pages[Math.floor(k * pages.length / 4000)]) : [...pages];
  const at = some.map((i) => place(i)), middle = [0, 1, 2].map((k) => at.reduce((a, p) => a + p[k], 0) / at.length);
  const far = at.map((p) => Math.hypot(...add(p, middle, -1))).sort((a, b) => a - b)[Math.floor((at.length - 1) * 0.95)];
  fly(middle, Math.min(HOME, Math.max(far * 2.7, spacing * 8)));
}
function showFocus() {
  if (focus.steps) flyTo(focus.steps); else flyTo(focus.pages);
}

function startTrace(i, direction) {
  stopFocus(false);
  const found = reach(i, direction), [close, distant] = RAMP[direction].map(rgb);
  focus = { from: i, direction, show: "dim", count: found.pages.length - 1, ...found };
  for (const j of found.pages) {
    const t = Math.min(1, (found.reached[j] - 2) / Math.max(1, found.far - 1));
    for (let c = 0; c < 3; c++) traceLooks[j * 4 + c] = j === i ? 255 : close[c] + (distant[c] - close[c]) * t;
    traceLooks[j * 4 + 3] = looks[j * 4 + 3];
  }
  traceTexture.set();
  if (selected >= 0) select(-1, { remember: false });
  if (location.hash.length > 1) { ownHash = ""; location.hash = ""; }
  showBar();
  refresh().then((current) => { if (current && focus?.pages === found.pages) showFocus(); });
}

function startPath(i) {
  stopFocus(false);
  pathFrom = i;
  showBar();
  refresh();
}

const ROUTE = [238, 240, 245];
const remakeRoute = () => {
  routed?.free();
  const { steps } = focus;
  return ribbonSet(steps.slice(1).map((to, k) => [steps[k], to, ROUTE]), steps.map((i) => [i, ROUTE]));
};

function finishPath(to) {
  const from = pathFrom;
  pathFrom = -1;
  let kind = "out", steps = shortest(from, to, ["out"]);
  if (!steps) { kind = "in"; steps = shortest(from, to, ["in"]); }
  if (!steps) { kind = "any"; steps = shortest(from, to, ["out", "in"]); }
  focus = { from, to, kind, steps };
  if (steps) routed = remakeRoute();
  showBar();
  if (!steps) { focus = null; wake(); return; }
  showSteps();
  showFocus();
}

function showSteps() {
  const { from, to, kind, steps } = focus;
  if (selected >= 0) { selected = -1; mark(-1); ownHash = ""; location.hash = ""; }
  const told = kind === "any" ? "Neither page depends on the other. This is the shortest connection when links are followed in both directions."
    : `${labelOf(kind === "out" ? from : to)} depends on ${labelOf(kind === "out" ? to : from)}.`;
  const list = el("ol", { className: "steps" });
  steps.forEach((i, k) => {
    if (k) list.append(el("li", { className: "how", textContent: uses(steps[k - 1]).includes(i) ? "depends on" : "is used by" }));
    list.append(pageButton(i));
  });
  fillSide(el("h2", { textContent: "Shortest path" }), el("p", { className: "meta", textContent: plural(steps.length - 1, "link") }),
    el("p", { className: "summary", textContent: told }), list);
  labelsDue = true;
  wake();
}

function stopFocus(redraw = true) {
  if (!focus && pathFrom < 0 && $("focus").hidden) return;
  if (focus?.steps && !side.hidden && selected < 0) select(-1);
  focus = null; pathFrom = -1;
  routed?.free();
  routed = null;
  $("focus").hidden = true;
  if (redraw) refresh();
}

// What a click on a page does: select it, or complete a path.
function choose(i, options) {
  if (pathFrom >= 0 && i !== pathFrom) finishPath(i); else select(i, options);
}

function showBar() {
  const bar = $("focus");
  const name = (i) => {
    const text = labelOf(i);
    return el("b", { textContent: text.length > 60 ? `${text.slice(0, 59)}…` : text, title: text });
  };
  bar.hidden = false;
  if (pathFrom >= 0) {
    bar.replaceChildren(el("p", {}, "Path from ", name(pathFrom), ": click the other page, or search for it."), button("Cancel", () => stopFocus()));
    return;
  }
  if (focus.steps === null) {
    bar.replaceChildren(el("p", {}, "No links connect ", name(focus.from), " and ", name(focus.to), "."), button("Close", () => { bar.hidden = true; }));
    return;
  }
  if (focus.steps) {
    bar.replaceChildren(el("p", {}, "Shortest path: ", name(focus.from), " to ", name(focus.to), `, ${plural(focus.steps.length - 1, "link")}`),
      button("Show steps", showSteps), button("Stop", () => stopFocus()));
    return;
  }
  const { from, direction, count, far, show } = focus;
  const distance = far > 1 ? `, up to ${plural(far, "link")} away. Brighter is closer.` : ".";
  const select = el("select", {}, new Option("Dim the rest", "dim"), new Option("Hide the rest", "only"), new Option("Show only the rest", "others"));
  select.setAttribute("aria-label", "The other pages");
  select.value = show;
  const mine = focus;
  select.onchange = () => { if (focus === mine) { focus.show = select.value; refresh(); } };
  const note = el("small", { textContent: "Links come from the text of the code. What a compiler adds by itself is not included." });
  bar.replaceChildren(direction === "out" ? el("p", {}, "From ", name(from), `, links lead to ${plural(count, "page")}`, distance, note)
    : el("p", {}, `From ${plural(count, "page")}, links lead to `, name(from), distance, note),
  select, button("Stop", () => stopFocus()));
}

// On a small screen the options start closed.
const options = $("options");
options.open = !narrow.matches;
narrow.onchange = () => { options.open = !narrow.matches; };
options.ontoggle = () => { if (narrow.matches) fly(null); };

