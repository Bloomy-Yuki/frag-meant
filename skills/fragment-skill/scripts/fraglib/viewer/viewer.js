"use strict";
(async () => {

const $ = (id) => document.getElementById(id);
const meta = JSON.parse($("meta").textContent);
const N = meta.nodes, M = meta.links;
const canvas = $("view"), statusLine = $("status"), side = $("side"), tip = $("tip");
const calm = matchMedia("(prefers-reduced-motion: reduce)");
const narrow = matchMedia("(max-width: 760px)");
const number = (n) => n.toLocaleString("en-US");
const plural = (n, word) => `${number(n)} ${word}${n === 1 ? "" : "s"}`;

function el(tag, props = {}, ...children) {
  const e = Object.assign(document.createElement(tag), props);
  e.append(...children);
  return e;
}

function fail(...message) {
  statusLine.className = "fail";
  statusLine.replaceChildren(...message);
}
const readme = () => el("a", { href: "README.md", textContent: "README.md" });

$("project").textContent = meta.project;
$("counts").textContent = `${plural(N, "page")}, ${plural(M, "link")}`;

// ------------------------------------------------------------------ loading

const waiting = new Map();
window.FRAG = (name, text) => waiting.get(name)?.resolve(text);

// Base64 text of one part of the data: from this page, or from the folder next to it.
function part(name) {
  const inline = $(`part-${name}`);
  if (inline) {
    const text = inline.textContent;
    inline.remove();
    return Promise.resolve(text);
  }
  return new Promise((resolve, reject) => {
    waiting.set(name, { resolve });
    const s = el("script", { src: `${meta.dir}/${name}.js?v=${meta.parts[name]}`, async: true });
    s.onload = () => { s.remove(); waiting.delete(name); };
    s.onerror = () => { s.remove(); reject(new Error(`${meta.dir}/${name}.js could not be loaded`)); };
    document.head.append(s);
  });
}

const code = $("worker-code").textContent;
let worker = null, local = null, calls = 0;
const pending = new Map();

function runHere(task, data) {
  local ??= new Function(`${code}; return tasks;`)();
  return local[task](data);
}

function run(task, data) {
  if (!worker) return runHere(task, data);
  return new Promise((resolve, reject) => {
    pending.set(++calls, { resolve, reject, task, data });
    worker.postMessage({ id: calls, task, data });
  });
}

try {
  const receive = `onmessage = async ({ data: { id, task, data } }) => {
    try { const result = await tasks[task](data); postMessage({ id, result }, buffersOf(result)); }
    catch (e) { postMessage({ id, error: String(e && e.message || e) }); } };`;
  worker = new Worker(URL.createObjectURL(new Blob([code, receive], { type: "text/javascript" })));
  worker.onmessage = ({ data: { id, result, error } }) => {
    const p = pending.get(id);
    pending.delete(id);
    if (error) p.reject(new Error(error)); else p.resolve(result);
  };
  worker.onerror = () => {                            // not allowed here: do the work in the page
    worker = null;
    for (const p of pending.values()) runHere(p.task, p.data).then(p.resolve, p.reject);
    pending.clear();
  };
} catch { worker = null; }

// ------------------------------------------------------------------ WebGL

const dense = devicePixelRatio >= 1.5 || N > 200_000;
const gl = canvas.getContext("webgl2", { alpha: false, antialias: !dense, powerPreference: "high-performance" });
if (!gl) {
  fail("This browser or graphics driver has no WebGL 2, which the graph needs. The same pages can be read from ", readme(), ".");
  return;
}
canvas.addEventListener("webglcontextlost", (e) => { e.preventDefault(); lost = true; });
canvas.addEventListener("webglcontextrestored", () => location.reload());
let lost = false;
const multi = gl.getExtension("WEBGL_multi_draw");

function program(vertex, fragment) {
  const p = gl.createProgram();
  for (const [type, source] of [[gl.VERTEX_SHADER, vertex], [gl.FRAGMENT_SHADER, fragment]]) {
    const s = gl.createShader(type);
    gl.shaderSource(s, `#version 300 es\nprecision highp float;\n${source}`);
    gl.compileShader(s);
    gl.attachShader(p, s);
  }
  ["aPos", "aCol", "aPos2"].forEach((name, i) => gl.bindAttribLocation(p, i, name));
  gl.bindAttribLocation(p, 0, "aNode");
  gl.linkProgram(p);
  if (!gl.getProgramParameter(p, gl.LINK_STATUS) && !gl.isContextLost()) throw new Error(gl.getProgramInfoLog(p));
  const at = {};
  for (let i = gl.getProgramParameter(p, gl.ACTIVE_UNIFORMS) - 1; i >= 0; i--) {
    const { name } = gl.getActiveUniform(p, i);
    at[name] = gl.getUniformLocation(p, name);
  }
  gl.useProgram(p);
  ["uPlaces", "uLooks", "uPlaces2"].forEach((name, i) => { if (at[name]) gl.uniform1i(at[name], i); });
  return { p, at };
}

// Dots and links are drawn from lists of node numbers. Position and color are looked up in
// textures, so both lists share them and a new color scheme is one small upload.
const ROW = 2048;
const lookup = `
in uint aNode;
uniform highp usampler2D uPlaces; uniform highp sampler2D uLooks;
ivec2 cell() { return ivec2(aNode % ${ROW}u, aNode / ${ROW}u); }
vec3 placeIn(highp usampler2D t) { return vec3(texelFetch(t, cell(), 0).xyz) / 32767.5 - 1.; }
`;
const dotVertex = (kind) => `
${kind === "marked" ? "in vec3 aPos; in vec4 aCol;" : lookup}
${kind === "morph" ? "uniform highp usampler2D uPlaces2; uniform float uMix;" : ""}
uniform mat4 uM; uniform float uScale, uRadius, uMin, uMax, uDim; uniform vec2 uFog;
flat out vec3 vCol; flat out float vRound;
void main() {
  ${kind === "marked" ? "vec3 p = aPos * 2. - 1.;" : "vec3 p = placeIn(uPlaces); vec4 aCol = texelFetch(uLooks, cell(), 0);"}
  ${kind === "morph" ? "p = mix(p, placeIn(uPlaces2), uMix);" : ""}
  gl_Position = uM * vec4(p, 1.);
  float w = max(gl_Position.w, 1e-6);
  float size = 2. * uRadius * (1. + 3. * aCol.a) * uScale / w;
  gl_PointSize = clamp(size, uMin, uMax);
  // Far away dots cannot get smaller than a pixel, so they get darker instead.
  float shade = uDim * clamp(size / uMin, .5, 1.) * mix(1., .32, clamp((w - uFog.x) * uFog.y, 0., 1.));
  vCol = aCol.rgb * shade;
  vRound = step(3., gl_PointSize);
}`;
const dotFragment = `
flat in vec3 vCol; flat in float vRound; uniform float uSolid; out vec4 color;
void main() {
  vec2 d = gl_PointCoord * 2. - 1.;
  float r = dot(d, d) * vRound;
  if (r > 1.) discard;
  color = vec4(vCol * (1.05 - .5 * r * r), uSolid);
}`;
const dots = program(dotVertex("all"), dotFragment);
const morphDots = program(dotVertex("morph"), dotFragment);
const markedDots = program(dotVertex("marked"), dotFragment);

const lines = program(`${lookup}
uniform mat4 uM; uniform float uScale, uLength, uAlpha; uniform vec2 uFog;
flat out vec4 vCol;
void main() {
  gl_Position = uM * vec4(placeIn(uPlaces), 1.);
  float w = max(gl_Position.w, 1e-6);
  float seen = smoothstep(1., 6., uLength * uScale / w) * mix(1., .3, clamp((w - uFog.x) * uFog.y, 0., 1.));
  vCol = vec4(texelFetch(uLooks, cell(), 0).rgb * mix(.8, 1., uAlpha), uAlpha * seen);
}`, `
flat in vec4 vCol; out vec4 color;
void main() { color = vCol; }`);

// The links of the selected page: one strip of four corners per link, with a real width.
const ribbons = program(`
in vec3 aPos; in vec4 aCol; in vec3 aPos2;
uniform mat4 uM; uniform vec2 uPixel; uniform float uWidth, uAlpha, uNear;
out vec4 vCol;
void main() {
  vec4 a = uM * vec4(aPos * 2. - 1., 1.), b = uM * vec4(aPos2 * 2. - 1., 1.);
  if (a.w < uNear && b.w < uNear) { gl_Position = vec4(2., 2., 2., 1.); return; }
  if (a.w < uNear) a = mix(a, b, (uNear - a.w) / (b.w - a.w));
  if (b.w < uNear) b = mix(b, a, (uNear - b.w) / (a.w - b.w));
  vec2 along = (b.xy / b.w - a.xy / a.w) / uPixel;
  vec2 across = normalize(vec2(-along.y, along.x) + 1e-6);
  float end = float(gl_VertexID & 1), side = float(gl_VertexID >> 1) * 2. - 1.;
  vec4 p = mix(a, b, end);
  gl_Position = vec4(p.xy + across * side * uWidth * uPixel * p.w, 0., p.w);
  vCol = vec4(aCol.rgb, uAlpha * mix(1., .45, end));
}`, `
in vec4 vCol; out vec4 color;
void main() { color = vCol; }`);

function buffer(data) {
  const b = gl.createBuffer();
  gl.bindBuffer(gl.ARRAY_BUFFER, b);
  gl.bufferData(gl.ARRAY_BUFFER, data, gl.STATIC_DRAW);
  return b;
}

// One texel of four values per node.
function texture(data, internal, format, type) {
  const t = gl.createTexture(), rows = Math.ceil(N / ROW);
  gl.bindTexture(gl.TEXTURE_2D, t);
  gl.texStorage2D(gl.TEXTURE_2D, 1, internal, ROW, rows);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
  return { t, set() {
    gl.bindTexture(gl.TEXTURE_2D, t);
    const full = Math.floor(N / ROW);
    if (full) gl.texSubImage2D(gl.TEXTURE_2D, 0, 0, 0, ROW, full, format, type, data);
    if (N % ROW) gl.texSubImage2D(gl.TEXTURE_2D, 0, 0, full, N % ROW, 1, format, type, data, full * ROW * 4);
  } };
}
function bindTextures(...list) {
  list.forEach((t, i) => { gl.activeTexture(gl.TEXTURE0 + i); gl.bindTexture(gl.TEXTURE_2D, t.t); });
  gl.activeTexture(gl.TEXTURE0);
}

function attribute(slot, buf, size, type, stride, offset = 0, divisor = 0) {
  gl.bindBuffer(gl.ARRAY_BUFFER, buf);
  gl.enableVertexAttribArray(slot);
  gl.vertexAttribPointer(slot, size, type, true, stride, offset);
  gl.vertexAttribDivisor(slot, divisor);
}

function vertexArray(setup) {
  const v = gl.createVertexArray();
  gl.bindVertexArray(v);
  setup();
  gl.bindVertexArray(null);
  return v;
}

// A list of node numbers.
function nodeList(list) {
  const b = buffer(list);
  const vao = vertexArray(() => {
    gl.bindBuffer(gl.ARRAY_BUFFER, b);
    gl.enableVertexAttribArray(0);
    gl.vertexAttribIPointer(0, 1, gl.UNSIGNED_INT, 0, 0);
  });
  return { vao, free() { gl.deleteVertexArray(vao); gl.deleteBuffer(b); } };
}

// ------------------------------------------------------------------ the graph

// One entry per arrangement: 0 by links, 1 by links and folders. Each has all dots and links,
// and up to two selections of them: `shown` (what the filters let through) and `trace` (what
// is highlighted on top).
const views = [null, null];
let current = 0, morph = null;
const looks = new Uint8Array(N * 4);                  // color, and size in the last byte
const looksTexture = texture(looks, gl.RGBA8, gl.RGBA, gl.UNSIGNED_BYTE);
let spacing = 0.1, radius = 0.01;                     // typical distance between dots, and their size
let adjacency = null, names = null;

// Pages that many others are linked to are drawn bigger.
function resize() {
  const { outAt, inAt } = adjacency;
  for (let i = 0; i < N; i++) {
    const degree = outAt[i + 1] - outAt[i] + inAt[i + 1] - inAt[i];
    looks[i * 4 + 3] = Math.min(255, Math.log2(1 + degree) * 15);
  }
}
const sizeOf = (i) => 1 + 3 * looks[i * 4 + 3] / 255;

function addNodes(which, { pos, order, starts, sizes, sphere }) {
  const places = texture(pos, gl.RGBA16UI, gl.RGBA_INTEGER, gl.UNSIGNED_SHORT);
  places.set();
  if (!which) {
    // Measured where most dots are, so that they do not overlap in the dense parts.
    const local = Array.from(sizes, (n, c) => 1.6 * sphere[c * 4 + 3] / Math.cbrt(Math.max(n, 8))).sort((a, b) => a - b);
    spacing = local[local.length >> 1];
    radius = spacing * (N < 1000 ? 0.05 : 0.032);
  }
  views[which] = { pos, places, nodes: { order, starts, sizes, sphere, list: nodeList(order) }, links: null, shown: null, trace: null };
}

function addLinks(which, { index, starts, sizes, sphere, levels }) {
  views[which].links = { starts, sizes, sphere, levels, list: nodeList(index) };
}

// The part of an arrangement that `mask` lets through.
async function selection(which, mask) {
  const { nodes, links } = views[which], part = await run("keep", { which, mask });
  const list = nodeList(part.order), linkList = nodeList(part.index);
  return {
    nodes: { order: part.order, starts: part.starts, sizes: part.sizes, sphere: nodes.sphere, list },
    links: { starts: part.linkStarts, sizes: part.linkSizes, sphere: links.sphere, levels: links.levels, list: linkList },
    free() { list.free(); linkList.free(); },
  };
}
const baseOf = (view) => view.shown ?? view;

const place = (i, v = views[current]) => [0, 1, 2].map((k) => v.pos[i * 4 + k] / 65535 * 2 - 1);

// ------------------------------------------------------------------ camera

const FOV = Math.tan(25 * Math.PI / 180);
const HOME = 2.5;
const cam = { target: [0, 0, 0], q: [0, 0, 0, 1], dist: HOME, shift: [0, 0, 1] };
let width = 1, height = 1, ratio = 1, sharpness = 1;
const matrix = new Float32Array(16);
let right, up, ahead, eye, scale = 1, near = 0.001;

const add = (a, b, f = 1) => [a[0] + b[0] * f, a[1] + b[1] * f, a[2] + b[2] * f];
const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const mixed = (a, b, t) => a.map((v, i) => v + (b[i] - v) * t);

function turn([x, y, z, w], [a, b, c]) {              // rotate a vector by a quaternion
  const tx = 2 * (y * c - z * b), ty = 2 * (z * a - x * c), tz = 2 * (x * b - y * a);
  return [a + w * tx + y * tz - z * ty, b + w * ty + z * tx - x * tz, c + w * tz + x * ty - y * tx];
}

function spin(axis, angle) {                          // turn the camera around one of its own axes
  const s = Math.sin(angle / 2), c = Math.cos(angle / 2), [x, y, z, w] = cam.q;
  const [a, b, d] = axis.map((v) => v * s);
  const q = [w * a + x * c + y * d - z * b, w * b - x * d + y * c + z * a, w * d + x * b - y * a + z * c, w * c - x * a - y * b - z * d];
  const l = Math.hypot(...q);
  cam.q = q.map((v) => v / l);
}

function aim() {
  right = turn(cam.q, [1, 0, 0]); up = turn(cam.q, [0, 1, 0]); ahead = turn(cam.q, [0, 0, -1]);
  eye = add(cam.target, ahead, -cam.dist);
  const f = cam.shift[2] / FOV;
  scale = f * height * ratio / 2;
  near = Math.max(2e-5, cam.dist * 0.01);
  const far = Math.hypot(...eye) + 3, fx = f * height / width;
  const depth = (far + near) / (far - near), move = -2 * far * near / (far - near);
  for (let k = 0; k < 3; k++) {
    matrix[k * 4] = right[k] * fx + ahead[k] * cam.shift[0];
    matrix[k * 4 + 1] = up[k] * f + ahead[k] * cam.shift[1];
    matrix[k * 4 + 2] = ahead[k] * depth;
    matrix[k * 4 + 3] = ahead[k];
  }
  const w = -dot(ahead, eye);
  matrix[12] = -dot(right, eye) * fx + w * cam.shift[0];
  matrix[13] = -dot(up, eye) * f + w * cam.shift[1];
  matrix[14] = w * depth + move;
  matrix[15] = w;
}

// Pixel position (CSS pixels) and depth of a point.
function project([x, y, z]) {
  const m = matrix, w = m[3] * x + m[7] * y + m[11] * z + m[15];
  return [((m[0] * x + m[4] * y + m[8] * z + m[12]) / w + 1) * width / 2,
    (1 - (m[1] * x + m[5] * y + m[9] * z + m[13]) / w) * height / 2, w];
}

// Direction from the eye through a pixel, with length 1 along the view axis.
function ray(px, py) {
  const s = scale / ratio;
  const x = (px - width / 2 * (1 + cam.shift[0])) / s, y = -(py - height / 2 * (1 - cam.shift[1])) / s;
  return add(add(ahead, right, x), up, y);
}

// ------------------------------------------------------------------ drawing

const MAX_DRAWS = Math.ceil(N / 1024) + Math.ceil(M / 2048) + 32;
const counts = new Int32Array(MAX_DRAWS), firsts = new Int32Array(MAX_DRAWS);
let draws = 0;

function push(first, count) {
  const last = draws - 1;
  if (draws && firsts[last] + counts[last] === first) counts[last] += count;
  else { firsts[draws] = first; counts[draws++] = count; }
}

function flush(mode) {
  if (multi && draws > 1) multi.multiDrawArraysWEBGL(mode, firsts, 0, counts, 0, draws);
  else for (let i = 0; i < draws; i++) gl.drawArrays(mode, firsts[i], counts[i]);
  draws = 0;
}

const planes = new Float32Array(16);
function frustum() {
  const m = matrix;
  for (let p = 0; p < 4; p++) {                       // left, right, bottom, top
    const row = p >> 1, sign = p & 1 ? -1 : 1;
    let l = 0;
    for (let k = 0; k < 4; k++) {
      const v = m[k * 4 + 3] + sign * m[k * 4 + row];
      planes[p * 4 + k] = v;
      if (k < 3) l += v * v;
    }
    l = 1 / Math.sqrt(l);
    for (let k = 0; k < 4; k++) planes[p * 4 + k] *= l;
  }
}

function visible(s, c) {
  const x = s[c * 4], y = s[c * 4 + 1], z = s[c * 4 + 2], r = s[c * 4 + 3];
  for (let p = 0; p < 16; p += 4) if (planes[p] * x + planes[p + 1] * y + planes[p + 2] * z + planes[p + 3] < -r) return false;
  return true;
}

const LINKS_AT_REST = 2_500_000, LINKS_MOVING = 400_000;
const INK = 2.4, FAINTEST = 0.03, STRONGEST = 0.8;
const kept = new Uint8Array(Math.ceil(M / 2048) + 32);
const levelLength = (level) => 2 / 2 ** level;
let lastDrawn = { nodes: 0, links: 0 };

function dotUniforms({ p, at }, dim, min, max) {
  gl.useProgram(p);
  gl.uniform1f(at.uSolid, 1);
  gl.uniformMatrix4fv(at.uM, false, matrix);
  gl.uniform1f(at.uScale, scale);
  gl.uniform1f(at.uRadius, radius);
  gl.uniform1f(at.uMin, min * ratio);
  gl.uniform1f(at.uMax, max * ratio);
  gl.uniform1f(at.uDim, dim);
  gl.uniform2f(at.uFog, fog[0], fog[1]);
}
let fog = [0, 1];

// Dots of one selection. `dim` darkens them, `small` is their smallest size in pixels.
function drawDots({ starts, sizes, sphere, list }, look, dim, small, quality, area) {
  const view = views[current];
  dotUniforms(dots, dim, small, 48);
  bindTextures(view.places, look);
  gl.bindVertexArray(list.vao);
  let cover = 1;
  for (let c = 0; c < starts.length; c++) {
    if (!sizes[c] || !visible(sphere, c)) continue;
    const depth = (sphere[c * 4] - eye[0]) * ahead[0] + (sphere[c * 4 + 1] - eye[1]) * ahead[1]
      + (sphere[c * 4 + 2] - eye[2]) * ahead[2], r = sphere[c * 4 + 3];
    if (depth < -r) continue;
    cover += sizes[c] * Math.max(small * ratio, 3 * radius * scale / Math.max(depth, r, near)) ** 2;
    const px = r * scale / Math.max(depth - r, near);
    const count = Math.min(sizes[c], Math.ceil(Math.max(24, Math.min(1e6, px * px * 3)) * Math.max(quality, 0.1)),
      Math.ceil(sizes[c] * Math.max(quality * 2, 0.15)));
    push(starts[c], count);
    lastDrawn.nodes += count;
  }
  // Where dots would hide each other many times over, let them shine through instead.
  // Only while they are specks: up close, glassy balls are harder to read.
  const speck = Math.max(0, Math.min(1, 3 - 3 * radius * scale / ratio / cam.dist));
  const solid = 1 - speck * (1 - Math.max(0.1, Math.min(1, 1.5 * area / cover)));
  gl.enable(gl.DEPTH_TEST);
  gl.depthMask(solid > 0.7);
  if (solid < 1) {
    gl.uniform1f(dots.at.uSolid, solid);
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);
  } else gl.disable(gl.BLEND);
  flush(gl.POINTS);
}

// While the arrangement changes, chunks are valid for neither: a sample of each is enough.
function drawMorph({ starts, sizes, list }, look, dim, small, quality) {
  dotUniforms(morphDots, dim, small, 48);
  gl.uniform1f(morphDots.at.uMix, morph.t);
  bindTextures(views[0].places, look, views[1].places);
  gl.bindVertexArray(list.vao);
  gl.enable(gl.DEPTH_TEST);
  gl.depthMask(true);
  gl.disable(gl.BLEND);
  const share = Math.min(1, Math.max(quality, 0.2));
  for (let c = 0; c < starts.length; c++) if (sizes[c]) push(starts[c], Math.ceil(sizes[c] * share));
  flush(gl.POINTS);
}

// Links of one selection: only those longer than a pixel or so, and only as many as the eye
// can tell apart.
function drawLinks({ starts, sizes, sphere, levels, list }, look, dim, quality, atRest, area) {
  const widest = Math.hypot(canvas.width, canvas.height);
  let total = 0, ink = 0;
  for (let c = 0; c < starts.length; c++) {
    kept[c] = 0;
    if (!sizes[c] || !visible(sphere, c)) continue;
    const depth = (sphere[c * 4] - eye[0]) * ahead[0] + (sphere[c * 4 + 1] - eye[1]) * ahead[1]
      + (sphere[c * 4 + 2] - eye[2]) * ahead[2], r = sphere[c * 4 + 3];
    if (depth < -r) continue;
    const length = levelLength(levels[c]);
    if (length * scale / Math.max(depth - r, near) < 1) continue;
    kept[c] = 1;
    total += sizes[c];
    ink += sizes[c] * Math.min(widest, length * 0.5 * scale / Math.max(depth, near, r * 0.5));
  }
  if (!total) return;
  let share = Math.min(1, (atRest ? LINKS_AT_REST : LINKS_MOVING) * quality / total, quality * 3);
  let alpha = INK * area / (ink * share);
  if (alpha < FAINTEST) { share *= alpha / FAINTEST; alpha = FAINTEST; }
  gl.enable(gl.DEPTH_TEST);
  gl.depthMask(false);
  gl.enable(gl.BLEND);
  gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);
  gl.useProgram(lines.p);
  gl.uniformMatrix4fv(lines.at.uM, false, matrix);
  gl.uniform1f(lines.at.uScale, scale);
  gl.uniform1f(lines.at.uAlpha, Math.min(alpha, STRONGEST) * dim);
  gl.uniform2f(lines.at.uFog, fog[0], fog[1]);
  bindTextures(views[current].places, look);
  gl.bindVertexArray(list.vao);
  for (let c = 0; c < starts.length;) {
    const level = levels[c];
    for (; c < starts.length && levels[c] === level; c++) if (kept[c]) {
      const count = Math.ceil(sizes[c] * share);
      push(starts[c] * 2, count * 2);
      lastDrawn.links += count;
    }
    if (draws) { gl.uniform1f(lines.at.uLength, levelLength(level)); flush(gl.LINES); }
  }
}

// The links of the selected page, or a path.
function drawRibbons({ links, count, ribbons: strips, spots }, thickness) {
  gl.disable(gl.DEPTH_TEST);
  gl.enable(gl.BLEND);
  gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);
  gl.useProgram(ribbons.p);
  gl.uniformMatrix4fv(ribbons.at.uM, false, matrix);
  gl.uniform2f(ribbons.at.uPixel, 2 / canvas.width, 2 / canvas.height);
  gl.uniform1f(ribbons.at.uWidth, (links > 400 ? 0.5 : thickness) * ratio);
  gl.uniform1f(ribbons.at.uAlpha, Math.max(0.08, Math.min(0.9, 14 / Math.sqrt(links))));
  gl.uniform1f(ribbons.at.uNear, near);
  gl.bindVertexArray(strips);
  gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 4, links);
  gl.disable(gl.BLEND);
  dotUniforms(markedDots, 1.15, links > 2000 ? 3 : 6, 56);
  gl.bindVertexArray(spots);
  gl.drawArrays(gl.POINTS, 0, count);
}

function draw(quality, atRest = false) {
  const view = views[current];
  aim();
  frustum();
  gl.viewport(0, 0, canvas.width, canvas.height);
  gl.clearColor(0.047, 0.051, 0.059, 1);
  gl.depthMask(true);
  gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
  if (!view) return;
  const from = Math.hypot(...eye), reach = Math.min(2, Math.max(cam.dist * 2.5, spacing * 12));
  fog = [Math.max(0, Math.min(from - 1, cam.dist * 0.8)), 1 / reach];
  lastDrawn = { nodes: 0, links: 0 };
  const across = 1.1 * scale / Math.max(1, from), area = Math.min(canvas.width * canvas.height, across * across);
  const small = N > 100_000 ? 1 : 1.6, traced = view.trace && focus?.show === "dim";
  const quiet = traced ? 0.22 : marked || routed ? 0.35 : 1;
  if (morph) {
    drawMorph(baseOf(views[0]).nodes, looksTexture, quiet, small, quality);
    if (traced) drawMorph(views[0].trace.nodes, traceTexture, 1, small, quality);
  } else {
    const base = baseOf(view), effort = traced && !atRest ? quality * 0.25 : quality;   // it is only the backdrop then
    drawDots(base.nodes, looksTexture, quiet, small, effort, area);
    if (base.links) drawLinks(base.links, looksTexture, quiet, effort, atRest, area);
    if (traced) {
      gl.depthMask(true);
      gl.clear(gl.DEPTH_BUFFER_BIT);                  // nothing may hide what is highlighted
      const strength = marked ? 0.6 : 1;
      drawDots(view.trace.nodes, traceTexture, strength, focus.count < 20_000 ? 2.4 : small, quality, area);
      drawLinks(view.trace.links, traceTexture, strength, quality, atRest, area);
    }
    if (routed) drawRibbons(routed, 1.4);
    if (marked) drawRibbons(marked, 0.85);
  }
  gl.bindVertexArray(null);
}

// ------------------------------------------------------------------ frames

// Nothing is drawn while nothing moves. While something moves, `quality` (the share of
// dots and links that is drawn) follows what the graphics card can keep up with. Once it
// stops, the picture is completed over a few frames.
let quality = N + M > 1_500_000 ? 0.35 : 1, drawn = false, rested = 0;
let queued = false, lastFrame = 0, movedAt = -1e9, slow = 0, mostAtRest = 1, stirred = false, wasMoving = false;
let zoom = 0, anchor = null, flight = null, labelsDue = true;
const held = new Set(), glide = [0, 0];

function wake(moved = true) {
  if (moved) { stirred = true; movedAt = performance.now(); drawn = false; rested = 0; labelsDue = true; }
  if (!queued && !lost) { queued = true; requestAnimationFrame(frame); }
}

function frame(now) {
  queued = false;
  const gap = now - lastFrame, dt = Math.min(gap, 50);
  lastFrame = now;
  const moving = step(dt, now) || stirred;
  if (moving && wasMoving) adapt(gap);
  wasMoving = moving;
  stirred = false;
  if (moving) {
    movedAt = now; drawn = false; rested = 0; labelsDue = true;
    draw(quality);
    placeLabels();
    wake(false);
  } else if (now - movedAt < 90) {
    if (!drawn) draw(quality);
    drawn = true;
    placeLabels();
    wake(false);
  } else {
    if (rested && gap > 180) mostAtRest = rested;     // any more would make the next move start late
    if (rested < mostAtRest) {
      rested = Math.min(mostAtRest, rested ? rested * 2 : Math.max(0.1, quality / 2));
      draw(rested, true);
      wake(false);
    }
    if (labelsDue) { labelsDue = false; chooseLabels(); }
    placeLabels();
  }
}

function adapt(gap) {
  if (gap > 25) {                                     // two late frames in a row: not just a hiccup
    if (++slow >= 2) {
      if (quality <= 0.06 && sharpness > 0.5 && slow > 12) { sharpness *= 0.8; slow = 0; fit(); }
      quality = Math.max(0.05, quality * 0.85);
    }
  } else { slow = 0; if (gap < 18.5) quality = Math.min(1, quality * 1.03); }
}

function step(dt, now) {
  let moving = false;
  if (flight) {
    const t = Math.min(1, (now - flight.start) / flight.time), e = t * t * (3 - 2 * t);
    if (flight.target) {
      cam.target = mixed(flight.from.target, flight.target, e);
      cam.dist = flight.from.dist ** (1 - e) * flight.dist ** e;
    }
    cam.shift = mixed(flight.from.shift, flight.shift, e);
    if (t >= 1) flight = null;
    moving = true;
  }
  if (morph) {
    morph.t += (morph.to - morph.from) * dt / (calm.matches ? 1 : 900);
    if ((morph.t - morph.to) * (morph.to - morph.from) >= 0) finishMorph();
    moving = true;
  }
  if (Math.abs(zoom) > 0.002) {
    const part = zoom * (1 - Math.exp(-dt / 55));
    zoom -= part;
    applyZoom(part);
    moving = true;
  } else zoom = 0;
  if (!dragging && Math.hypot(...glide) > 0.02) {
    rotate(glide[0] * dt, glide[1] * dt);
    const fade = Math.exp(-dt / 130);
    glide[0] *= fade; glide[1] *= fade;
    moving = true;
  }
  if (held.size) {
    aim();
    const speed = Math.max(cam.dist, spacing * 3) * dt * 0.0009 * (held.has("shift") ? 3 : 1);
    const go = (plus, minus) => (held.has(plus) || held.has(ALSO[plus]) ? speed : 0) - (held.has(minus) || held.has(ALSO[minus]) ? speed : 0);
    const f = go("w", "s"), r = go("d", "a"), u = go("e", "q");
    if (f || r || u) { cam.target = keepNear(add(add(add(cam.target, ahead, f), right, r), up, u)); moving = true; }
  }
  return moving;
}
const ALSO = { w: "arrowup", s: "arrowdown", a: "arrowleft", d: "arrowright" };

const keepNear = (p) => { const l = Math.hypot(...p); return l > 6 ? p.map((v) => v * 6 / l) : p; };

function rotate(dx, dy) {
  const f = 3.2 / Math.min(width, height);
  spin([0, 1, 0], -dx * f);
  spin([1, 0, 0], -dy * f);
}

function pan(dx, dy) {
  aim();
  const f = cam.dist * ratio / scale;
  cam.target = keepNear(add(add(cam.target, right, -dx * f), up, dy * f));
}

// Zooming goes towards what is under the pointer, so there is no wall at the pivot.
function applyZoom(amount) {
  aim();
  const point = anchor ?? cam.target;
  const depth = dot(add(point, eye, -1), ahead), closest = spacing * 0.45;
  let f = Math.exp(amount);
  if (depth > 0 && depth * f < closest) f = Math.min(1, closest / depth);
  if (depth <= 0) f = 1;
  const at = add(point, add(eye, point, -1), f), out = Math.hypot(...at);
  if (out > 9 && f > 1) return;
  cam.dist = Math.max(closest * 0.5, depth * f);
  if (out > 1.3) cam.dist = Math.max(cam.dist, -dot(at, ahead));  // outside: turn around the whole graph
  cam.target = add(at, ahead, cam.dist);
}

function zoomAt(x, y, amount) {
  if (!anchor || performance.now() - anchor.time > 250 || Math.hypot(x - anchor.x, y - anchor.y) > 12) {
    aim();
    const hit = pick(x, y, 28);
    const depth = hit < 0 ? Math.max(cam.dist, spacing * 10) : project(place(hit))[2];
    anchor = Object.assign(add(eye, ray(x, y), depth), { x, y });
  }
  anchor.time = performance.now();
  zoom = Math.max(-3, Math.min(3, zoom + amount));
  flight = null;
  if (calm.matches) { applyZoom(zoom); zoom = 0; }
  wake();
}

function fly(target, dist, shift = freeSpace()) {
  zoom = 0; glide.fill(0); anchor = null;
  if (calm.matches) { if (target) Object.assign(cam, { target, dist }); cam.shift = shift; }
  else flight = { from: { target: cam.target, dist: cam.dist, shift: cam.shift }, target, dist, shift,
    start: performance.now(), time: target ? 650 : 250 };
  wake();
}

// The part of the window that nothing covers: how far its middle is off (as a share of the
// window), and its smaller side compared to the height of the window.
function freeSpace() {
  if (narrow.matches) {
    const above = $("panel").offsetHeight / height, below = side.offsetHeight / height;
    return [0, below - above, Math.min(width / height, Math.max(0.2, 1 - above - below))];
  }
  const beside = side.offsetWidth / width;
  return [-beside, 0, Math.min(1, width * (1 - beside) / height)];
}

function fit() {
  width = canvas.clientWidth || 1; height = canvas.clientHeight || 1;
  ratio = Math.min(devicePixelRatio || 1, 2, Math.sqrt(7e6 / (width * height))) * sharpness;
  canvas.width = Math.round(width * ratio); canvas.height = Math.round(height * ratio);
  if (!flight) cam.shift = freeSpace();
  wake();
}
new ResizeObserver(fit).observe(canvas);

// ------------------------------------------------------------------ picking

// The page under the pointer, or the closest one within `slack` pixels; -1 for none.
// Done on the CPU: chunks away from the pointer are skipped, and reading back from the
// graphics card would stall it.
function pick(px, py, slack = 6) {
  const view = views[current];
  if (!view || morph) return -1;
  const { pos } = view, m = matrix, d = ray(px, py), s = scale / ratio;
  const long = Math.hypot(...d);
  let best = -1, bestScore = Infinity;
  const consider = (i, bonus) => {
    const a = pos[i * 4] / 32767.5 - 1, b = pos[i * 4 + 1] / 32767.5 - 1, e = pos[i * 4 + 2] / 32767.5 - 1;
    const w = m[3] * a + m[7] * b + m[11] * e + m[15];
    if (w < near) return;
    const dx = ((m[0] * a + m[4] * b + m[8] * e + m[12]) / w + 1) * width / 2 - px;
    const dy = (1 - (m[1] * a + m[5] * b + m[9] * e + m[13]) / w) * height / 2 - py;
    const far = Math.sqrt(dx * dx + dy * dy), own = Math.min(24, Math.max(bonus ? 3 : 1, radius * sizeOf(i) * s / w));
    if (far > own + slack) return;
    // Under the pointer: the front one. Else: the closest on screen.
    const score = (far <= own ? w : 100 + far - own) - bonus;
    if (score < bestScore) { bestScore = score; best = i; }
  };
  // What is highlighted is drawn on top, so it also comes first here.
  for (const set of [routed, marked]) if (set) for (const i of set.pages) consider(i, 1000);
  if (best >= 0) return best;
  const layers = [baseOf(view).nodes];
  if (view.trace && focus?.show === "dim") layers.unshift(view.trace.nodes);
  for (const { order, starts, sizes, sphere } of layers) {
    for (let c = 0; c < starts.length; c++) {
      if (!sizes[c]) continue;
      const x = sphere[c * 4] - eye[0], y = sphere[c * 4 + 1] - eye[1], z = sphere[c * 4 + 2] - eye[2], r = sphere[c * 4 + 3];
      const t = (x * d[0] + y * d[1] + z * d[2]) / long;
      if (t < -r) continue;
      const reach = r + radius * 4 + slack * long / s * Math.max(0, t + r);
      if (x * x + y * y + z * z - t * t > reach * reach) continue;
      for (let k = starts[c], end = k + sizes[c]; k < end; k++) consider(order[k], 0);
    }
    if (best >= 0) break;
  }
  return best;
}

// ------------------------------------------------------------------ names

const decoder = new TextDecoder();
const cut = (at, i) => decoder.decode(names.raw.subarray(at[i], at[i + 1] - 1));
const labelOf = (i) => cut(names.labels, i);
function fileIndex(i) {
  let lo = 0, hi = names.firstPage.length - 1;
  while (hi - lo > 1) { const mid = lo + hi >> 1; if (names.firstPage[mid] <= i) lo = mid; else hi = mid; }
  return lo;
}
const fileOf = (i) => cut(names.files, fileIndex(i));
const pathOf = (i) => `${fileOf(i)}/${cut(names.pages, i)}`;

function pageAt(path) {
  const slash = path.lastIndexOf("/"), file = path.slice(0, slash), page = path.slice(slash + 1);
  for (let f = 0; f < names.firstPage.length - 1; f++) if (names.files[f + 1] - names.files[f] - 1 >= file.length && cut(names.files, f) === file)
    for (let i = names.firstPage[f]; i < names.firstPage[f + 1]; i++) if (cut(names.pages, i) === page) return i;
  return -1;
}

// Where links to the pages go: on a GitHub Pages project site, the .md files are not served
// as they are, so go to the repository. Everywhere else they are next to this page.
const base = (() => {
  if (meta.linkBase) return meta.linkBase.replace(/\/*$/, "/");
  const owner = location.hostname.match(/^([\w-]+)\.github\.io$/);
  const [, repo, ...rest] = location.pathname.split("/");
  if (!owner || !rest.length) return "./";
  return `https://github.com/${owner[1]}/${repo}/blob/HEAD/${rest.slice(0, -1).map((p) => `${p}/`).join("")}`;
})();
const urlOf = (path) => base + path.split("/").map(encodeURIComponent).join("/");

const details = new Map();
function detailOf(i) {
  const p = Math.floor(i / meta.perPart);
  if (!details.has(p)) {
    const loading = part(`d${p}`).then(unpackJson);
    loading.catch(() => details.delete(p));
    details.set(p, loading);
  }
  return details.get(p).then((list) => list[i % meta.perPart]);
}
async function unpackJson(text) {
  return JSON.parse(decoder.decode(await runHere("text", { text })));
}

// ------------------------------------------------------------------ labels

const labelBox = $("labels");
const tracedPart = () => focus?.show === "dim" ? views[current].trace : null;
let labels = [];

function chooseLabels() {
  labels = [];
  if (!names || !views[current] || morph) { labelBox.replaceChildren(); return; }
  const chosen = [], seen = new Set();
  const want = (i, main) => { if (!seen.has(i)) { seen.add(i); chosen.push([i, main]); } };
  if (routed) routed.pages.forEach((i) => want(i, true));
  if (tracedPart()) want(focus.from, true);
  if (selected >= 0) {
    want(selected, true);
    neighbors(selected).slice(0, 60).forEach((i) => want(i, false));
  } else if (!routed) {
    // The biggest dots on screen, once they are big enough to be told apart.
    const { order, starts, sizes, sphere } = (tracedPart() ?? baseOf(views[current])).nodes, big = [];
    for (let c = 0; c < starts.length; c++) {
      if (!sizes[c] || !visible(sphere, c)) continue;
      const depth = dot([sphere[c * 4] - eye[0], sphere[c * 4 + 1] - eye[1], sphere[c * 4 + 2] - eye[2]], ahead) - sphere[c * 4 + 3];
      if (radius * 4 * scale / ratio / Math.max(depth, near) < 5) continue;
      for (let k = starts[c], end = k + sizes[c]; k < end; k++) {
        const i = order[k], [x, y, w] = project(place(i));
        const size = radius * sizeOf(i) * scale / ratio / w;
        if (w > near && size > 5 && x > 0 && x < width && y > 0 && y < height) big.push([size, i]);
      }
    }
    big.sort((a, b) => b[0] - a[0]);
    big.slice(0, 120).forEach(([, i]) => want(i, false));
  }
  const taken = [];
  for (const [i, main] of chosen) {
    if (labels.length >= 40) break;
    const at = place(i), [x, y, w] = project(at);
    if (w < near) continue;
    let text = labelOf(i);
    if (text.length > 42) text = `${text.slice(0, 41)}…`;
    const box = [x, y - 8, x + text.length * 7.3 + 24, y + 8];
    if (taken.some((t) => t[0] < box[2] && t[2] > box[0] && t[1] < box[3] && t[3] > box[1])) continue;
    taken.push(box);
    labels.push({ at, i, node: el("span", { textContent: text, className: main ? "main" : "" }) });
  }
  labelBox.replaceChildren(...labels.map((l) => l.node));
}

function placeLabels() {
  for (const { at, i, node } of labels) {
    const [x, y, w] = project(at), size = Math.min(24, Math.max(3, radius * sizeOf(i) * scale / ratio / w));
    node.style.transform = w < near ? "translate(-9999px, 0)" : `translate(${(x + size + 5).toFixed(1)}px, ${(y - 6).toFixed(1)}px)`;
  }
}

// ------------------------------------------------------------------ selection

let selected = -1, marked = null;
const uses = (i) => adjacency.outAdj.subarray(adjacency.outAt[i], adjacency.outAt[i + 1]);
const usedBy = (i) => adjacency.inAdj.subarray(adjacency.inAt[i], adjacency.inAt[i + 1]);
const neighbors = (i) => [...new Set([...uses(i).subarray(0, 200), ...usedBy(i).subarray(0, 200)])];
const OUT = [234, 165, 58], IN = [95, 176, 238], WHITE = [255, 255, 255];

// Links with a real width and their dots, drawn on top of everything. `links` is a list of
// [from, to, color], `spots` a list of [page, color].
function ribbonSet(links, spots) {
  const { pos } = views[current];
  // from (3 × 16 bit), to (3 × 16 bit), color
  const strip = new Uint16Array(links.length * 8), stripColor = new Uint8Array(strip.buffer);
  const spot = new Uint16Array(spots.length * 6), spotColor = new Uint8Array(spot.buffer);
  links.forEach(([from, to, color], k) => {
    for (let c = 0; c < 3; c++) {
      strip[k * 8 + c] = pos[from * 4 + c]; strip[k * 8 + 3 + c] = pos[to * 4 + c];
      stripColor[k * 16 + 12 + c] = color[c];
    }
  });
  spots.forEach(([node, color], k) => {
    for (let c = 0; c < 3; c++) { spot[k * 6 + c] = pos[node * 4 + c]; spotColor[k * 12 + 8 + c] = color[c]; }
    spotColor[k * 12 + 11] = looks[node * 4 + 3];
  });
  const strips = buffer(strip), points = buffer(spot);
  const set = {
    links: links.length, count: spots.length, pages: spots.map(([i]) => i),
    ribbons: vertexArray(() => {
      attribute(0, strips, 3, gl.UNSIGNED_SHORT, 16, 0, 1);
      attribute(2, strips, 3, gl.UNSIGNED_SHORT, 16, 6, 1);
      attribute(1, strips, 4, gl.UNSIGNED_BYTE, 16, 12, 1);
    }),
    spots: vertexArray(() => {
      attribute(0, points, 3, gl.UNSIGNED_SHORT, 12);
      attribute(1, points, 4, gl.UNSIGNED_BYTE, 12, 8);
    }),
    free() {
      gl.deleteVertexArray(set.ribbons); gl.deleteVertexArray(set.spots);
      gl.deleteBuffer(strips); gl.deleteBuffer(points);
    },
  };
  return set;
}

function mark(i) {
  marked?.free();
  marked = null;
  if (i < 0) return;
  const out = [...uses(i).subarray(0, 20_000)], into = [...usedBy(i).subarray(0, 40_000)];
  marked = ribbonSet([...into.map((j) => [j, i, IN]), ...out.map((j) => [i, j, OUT])],
    [...into.map((j) => [j, IN]), ...out.map((j) => [j, OUT]), [i, WHITE]]);
}

function viewOf(i) {                                  // how far away to look at a page from
  const at = place(i), far = neighbors(i).map((j) => Math.hypot(...add(place(j), at, -1))).sort((a, b) => a - b);
  const typical = far.length ? far[Math.floor(far.length * 0.7)] : 0;
  return Math.min(1.6, Math.max(typical * 2.6, spacing * 6));
}

function select(i, { go = true, remember = true } = {}) {
  if (!adjacency || !names || (i === selected && (i >= 0 || side.hidden))) return;
  selected = i;
  mark(i);
  labels = []; labelBox.replaceChildren();
  if (remember) {
    const hash = i < 0 ? "" : encodeURI(pathOf(i));
    if (location.hash.slice(1) !== hash) { ownHash = hash; location.hash = hash; }
  }
  if (i < 0) { side.hidden = true; side.replaceChildren(); fly(null); return; }
  showSide(i);
  if (go) fly(place(i), viewOf(i)); else fly(null);
}

let ownHash = null;
function fromHash() {
  const hash = location.hash.slice(1);
  if (hash === ownHash) { ownHash = null; return; }
  ownHash = null;
  let path = hash;
  try { path = decodeURI(hash); } catch { /* not ours */ }
  select(path ? pageAt(path) : -1, { remember: false });
}

function pageButton(i) {
  const b = el("button", { type: "button" }, el("span", { className: "name", textContent: labelOf(i) }),
    el("span", { className: "where", textContent: fileOf(i) }));
  b.onclick = () => choose(i);
  return el("li", {}, b);
}

function pageList(title, color, ids, empty, all) {
  const box = el("section"), list = el("ul"), PAGE = 100;
  const bar = el("i");
  bar.style.background = color;
  box.append(el("h3", {}, bar, title, el("small", { textContent: number(ids.length) })));
  if (!ids.length) { box.append(el("p", { className: "none", textContent: empty })); return box; }
  const more = el("button", { type: "button", className: "more" });
  if (all) box.append(all);
  let count = 0;
  const grow = () => {
    list.append(...Array.from(ids.subarray(count, count + PAGE), pageButton));
    count = Math.min(ids.length, count + PAGE);
    more.textContent = `Show ${number(Math.min(PAGE, ids.length - count))} more`;
    more.hidden = count >= ids.length;
  };
  more.onclick = grow;
  grow();
  box.append(list, more);
  return box;
}

function button(text, action, className = "") {
  const b = el("button", { type: "button", textContent: text, className });
  b.onclick = action;
  return b;
}

function fillSide(...content) {
  const close = button("×", () => { select(-1); canvas.focus(); }, "close");
  close.title = "Close (Esc)";
  close.setAttribute("aria-label", "Close");
  side.replaceChildren(close, ...content);
  side.scrollTop = 0;
  side.hidden = false;
}

async function showSide(i) {
  const path = pathOf(i), file = fileOf(i);
  const info = el("div");
  const wholeFiles = el("div");
  fillSide(el("h2", { textContent: labelOf(i) }), el("p", { className: "meta", textContent: file }), info,
    button("Find a path to another page", () => startPath(i)),
    pageList("Depends on", "var(--out)", uses(i), "Nothing else in this project.",
      button("Follow all links from here", () => startTrace(i, "out"))), wholeFiles,
    pageList("Used by", "var(--in)", usedBy(i), "Nothing found in this project.",
      button("Follow all links to here", () => startTrace(i, "in"))));
  const open = el("a", { className: "open", href: urlOf(path), target: "_blank", rel: "noopener",
    textContent: `Open ${path.slice(file.length + 1)}` });
  info.append(open);
  let detail;
  try { detail = await detailOf(i); }
  catch (e) { if (selected === i) info.append(el("p", { className: "none", textContent: `Summary and categories are missing: ${e.message}.` })); return; }
  if (selected !== i) return;
  const [kind, rows, summary, categories, health, risk, reviewed, stale, files] = detail;
  const facts = el("dl");
  const fact = (name, ...value) => facts.append(el("dt", { textContent: name }), el("dd", {}, ...value));
  fact("Categories", categories.length ? el("div", { className: "tags" }, ...categories.map((c) => el("span", { textContent: c }))) : "none yet");
  if (kind) fact("Kind", kind);
  if (rows) fact("Lines", rows.replace("-", "–"));
  if (health !== null) fact("Code health", `${health}/10`);
  if (risk) fact("Risk", risk);
  fact("Reviewed", (reviewed ? "yes" : "not yet") + (stale ? ", the code changed since the notes were written" : ""));
  info.replaceChildren(...summary ? [el("p", { className: "summary", textContent: summary })] : [], open, facts);
  if (files.length) wholeFiles.append(el("h3", { textContent: "Imports whole files" }), el("ul", {}, ...files.map((f) =>
    el("li", {}, el("a", { href: urlOf(`${f}/README.md`), target: "_blank", rel: "noopener", className: "name", textContent: f })))));
}

// ------------------------------------------------------------------ pointer and keys

const touches = new Map();
let dragging = false, travelled = 0, hoverAt = null, lastMove = 0;

canvas.addEventListener("pointerdown", (e) => {
  canvas.setPointerCapture(e.pointerId);
  touches.set(e.pointerId, { x: e.clientX, y: e.clientY });
  if (touches.size === 1) travelled = 0;
  dragging = true;
  glide.fill(0); zoom = 0;
  if (flight?.target) { flight = null; cam.shift = freeSpace(); }
  tip.hidden = true;
});

canvas.addEventListener("pointermove", (e) => {
  const t = touches.get(e.pointerId);
  if (!t) { if (e.pointerType !== "touch") { hoverAt = [e.clientX, e.clientY]; hoverSoon(); } return; }
  const dx = e.clientX - t.x, dy = e.clientY - t.y;
  travelled += Math.abs(dx) + Math.abs(dy);
  if (travelled < 4) return;
  canvas.classList.add("dragging");
  if (touches.size === 2) {
    const [a, b] = [...touches.values()], before = Math.hypot(a.x - b.x, a.y - b.y);
    t.x = e.clientX; t.y = e.clientY;
    const after = Math.hypot(a.x - b.x, a.y - b.y);
    pan(dx / 2, dy / 2);
    if (before > 10 && after > 10) { zoomAt((a.x + b.x) / 2, (a.y + b.y) / 2, 0); applyZoom(Math.log(before / after)); }
  } else {
    t.x = e.clientX; t.y = e.clientY;
    if (e.buttons & 6 || e.shiftKey) pan(dx, dy);
    else {
      rotate(dx, dy);
      const dt = Math.max(4, e.timeStamp - lastMove);
      glide[0] = glide[0] * 0.6 + dx / dt * 0.4; glide[1] = glide[1] * 0.6 + dy / dt * 0.4;
    }
  }
  lastMove = e.timeStamp;
  wake();
});

function release(e) {
  if (!touches.delete(e.pointerId)) return;
  if (touches.size) return;
  dragging = false;
  canvas.classList.remove("dragging");
  if (e.type === "pointerup" && travelled < 4 && e.button === 0) {
    aim();
    const hit = pick(e.clientX, e.clientY, e.pointerType === "touch" ? 16 : 6);
    if (hit >= 0) choose(hit, { go: false }); else if (pathFrom < 0) select(-1);
  }
  if (calm.matches || e.timeStamp - lastMove > 60 || e.shiftKey || e.button !== 0) glide.fill(0);
  wake();
}
canvas.addEventListener("pointerup", release);
canvas.addEventListener("pointercancel", release);
canvas.addEventListener("pointerleave", () => { hoverAt = null; tip.hidden = true; });
canvas.addEventListener("contextmenu", (e) => e.preventDefault());
canvas.addEventListener("dblclick", (e) => { aim(); const hit = pick(e.clientX, e.clientY); if (hit >= 0) fly(place(hit), viewOf(hit)); });
canvas.addEventListener("wheel", (e) => {
  e.preventDefault();
  const unit = e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? height : 1;
  zoomAt(e.clientX, e.clientY, Math.max(-0.6, Math.min(0.6, e.deltaY * unit * (e.ctrlKey ? 0.01 : 0.0018))));
  tip.hidden = true;
}, { passive: false });

let hoverQueued = false;
function hoverSoon() {
  if (hoverQueued) return;
  hoverQueued = true;
  requestAnimationFrame(() => {
    hoverQueued = false;
    if (!hoverAt || dragging || zoom || flight || !names) { tip.hidden = true; return; }
    const hit = pick(...hoverAt);
    canvas.classList.toggle("over", hit >= 0);
    tip.hidden = hit < 0;
    if (hit < 0) return;
    if (tip.page !== hit) { tip.page = hit; tip.replaceChildren(el("b", { textContent: labelOf(hit) }), el("span", { textContent: fileOf(hit) })); }
    const x = Math.min(hoverAt[0] + 14, width - tip.offsetWidth - 8), y = Math.min(hoverAt[1] + 16, height - tip.offsetHeight - 8);
    tip.style.transform = `translate(${x}px, ${y}px)`;
  });
}

addEventListener("keydown", (e) => {
  const typing = e.target.matches("input[type=search], select"), key = e.key.toLowerCase();
  if (key === "escape" && !typing) {
    if (pathFrom >= 0) stopFocus(); else if (!side.hidden) select(-1); else stopFocus();
    return;
  }
  if (typing || e.ctrlKey || e.metaKey || e.altKey) return;
  if (key === "/") { e.preventDefault(); $("query").focus(); return; }
  if (key === "0") { home(); return; }
  if (key === "shift") held.add(key);
  if (key.startsWith("arrow") && document.activeElement !== canvas && document.activeElement !== document.body) return;
  if (key === "+" || key === "=") zoomAt(width / 2 * (1 + cam.shift[0]), height / 2 * (1 - cam.shift[1]), -0.4);
  if (key === "-") zoomAt(width / 2 * (1 + cam.shift[0]), height / 2 * (1 - cam.shift[1]), 0.4);
  if ("wasdqe".includes(key) || key.startsWith("arrow")) {
    held.add(key); flight = null; e.preventDefault(); wake();
  }
});
addEventListener("keyup", (e) => held.delete(e.key.toLowerCase()));
addEventListener("blur", () => held.clear());
addEventListener("hashchange", () => names && adjacency && fromHash());

// ------------------------------------------------------------------ panel

const home = () => fly([0, 0, 0], HOME);
$("reset").onclick = home;
$("help-open").onclick = (e) => {
  $("help").hidden = !$("help").hidden;
  e.currentTarget.setAttribute("aria-expanded", String(!$("help").hidden));
};

let foldersReady = null;
$("by-folder").onchange = async (e) => {
  const box = e.target;
  if (!foldersReady) {
    say("Arranging by folder…");
    foldersReady = (async () => {
      const result = await run("nodes", { text: await part("folders"), n: N, which: 1 });
      const linked = await run("relink", { pos: result.pos });
      addNodes(1, result);
      addLinks(1, linked);
      await refresh();
    })();
  }
  try { await foldersReady; } catch (err) { say(err.message); box.checked = false; box.disabled = true; return; }
  say("");
  rearrange(box.checked ? 1 : 0);
};

function rearrange(to) {
  if (to === (morph ? morph.to : current)) return;
  if (morph) { morph.from = 1 - to; morph.to = to; wake(); return; }
  morph = { from: current, to, t: current };
  labels = []; labelBox.replaceChildren(); tip.hidden = true;
  wake();
}

function finishMorph() {
  current = morph.to;
  morph = null;
  if (focus?.steps) routed = remakeRoute();
  if (selected >= 0) { mark(selected); fly(place(selected), viewOf(selected)); } else if (focus) showFocus();
}

// {{EXPLORE}}

// ------------------------------------------------------------------ search

const query = $("query"), hits = $("hits");
const LOWER = Uint8Array.from({ length: 256 }, (_, c) => c >= 65 && c <= 90 ? c + 32 : c);
let choice = -1;

// Items of a name list that contain the bytes of `needle` (ASCII letters in either case).
function* containing(at, count, needle) {
  const { raw } = names, first = needle[0], end = at[count] - needle.length;
  let item = 0;
  outer: for (let i = at[0]; i < end; i++) {
    if (LOWER[raw[i]] !== first) continue;
    for (let k = 1; k < needle.length; k++) if (LOWER[raw[i + k]] !== needle[k]) continue outer;
    let lo = item, hi = count;
    while (hi - lo > 1) { const mid = lo + hi >> 1; if (at[mid] <= i) lo = mid; else hi = mid; }
    item = lo;
    yield item;
    i = at[item + 1] - 1;
  }
}

function search() {
  const text = query.value.trim();
  choice = -1;
  hits.hidden = !text;
  query.setAttribute("aria-expanded", String(!!text));
  query.removeAttribute("aria-activedescendant");
  if (!text) return;
  const needle = new TextEncoder().encode(text).map((c) => LOWER[c]), found = new Map(), wanted = text.toLowerCase();
  const rank = (label) => { const l = label.toLowerCase(); return l === wanted || l === `${wanted}()` ? 0 : l.startsWith(wanted) ? 1 : 2; };
  let looked = 0;
  for (const i of containing(names.labels, N, needle)) { found.set(i, rank(labelOf(i))); if (++looked > 3000) break; }
  if (found.size < 50) for (const f of containing(names.files, names.firstPage.length - 1, needle)) {
    for (let i = names.firstPage[f]; i < names.firstPage[f + 1]; i++) if (!found.has(i)) found.set(i, 3);
    if (found.size > 200) break;
  }
  const best = [...found].sort((a, b) => a[1] - b[1] || a[0] - b[0]).slice(0, 50);
  hits.replaceChildren(...best.map(([i], k) => {
    const li = el("li", { id: `hit-${k}` }, el("span", { className: "name", textContent: labelOf(i) }), el("span", { className: "where", textContent: fileOf(i) }));
    li.setAttribute("role", "option");
    li.setAttribute("aria-selected", "false");
    li.onpointerdown = (e) => e.preventDefault();
    li.onclick = () => take(i);
    li.page = i;
    return li;
  }));
  if (!best.length) hits.append(el("li", { className: "none", textContent: "No page or path matches." }));
}

function take(i) {
  hits.hidden = true;
  query.setAttribute("aria-expanded", "false");
  query.blur();
  if (i === selected && pathFrom < 0) fly(place(i), viewOf(i)); else choose(i);
}

let searchTimer = 0;
query.oninput = () => { clearTimeout(searchTimer); searchTimer = setTimeout(search, N > 200_000 ? 120 : 0); };
query.onfocus = () => { if (query.value.trim()) search(); };
query.onblur = () => { hits.hidden = true; query.setAttribute("aria-expanded", "false"); };
query.onkeydown = (e) => {
  const items = [...hits.querySelectorAll("li[role=option]")];
  if (e.key === "Escape") { if (query.value) { query.value = ""; search(); } else query.blur(); }
  else if (e.key === "Enter") {
    const picked = items[choice];
    clearTimeout(searchTimer);
    if (!picked) search();                            // the list may be older than the text
    const target = picked ?? hits.querySelector("li[role=option]");
    if (target) take(target.page);
  }
  else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
    e.preventDefault();
    if (!items.length) return;
    items[choice]?.setAttribute("aria-selected", "false");
    choice = (choice + (e.key === "ArrowDown" ? 1 : -1) + items.length) % items.length;
    items[choice].setAttribute("aria-selected", "true");
    items[choice].scrollIntoView({ block: "nearest" });
    query.setAttribute("aria-activedescendant", items[choice].id);
  }
};

// ------------------------------------------------------------------ start

const say = (text) => { statusLine.textContent = text; };

window.fragGraph = { get quality() { return quality; }, get drawn() { return lastDrawn; }, get selected() { return selected; }, get focus() { return focus; }, get shown() { return shownCount; }, cam,
  colorCounts() {                                     // "r,g,b" -> dots of that color
    const counts = {};
    for (let i = 0; i < N; i++) { const c = looks.subarray(i * 4, i * 4 + 3).join(); counts[c] = (counts[c] ?? 0) + 1; }
    return counts;
  } };

try {
  paint();
  showLegend();
  say(`Loading ${plural(N, "page")}…`);
  const linkText = part("edges"), nameText = part("names");
  linkText.catch(() => {}); nameText.catch(() => {});
  addNodes(0, await run("nodes", { text: await part("links"), n: N, which: 0 }));
  wake();
  say(`Loading ${plural(M, "link")}…`);
  const linked = await run("links", { text: await linkText, n: N, m: M, pos: views[0].pos });
  adjacency = linked;
  resize();
  paint();
  addLinks(0, linked);
  $("by-folder").disabled = false;
  wake();
  say("Loading names…");
  names = await run("names", { text: await nameText, n: N });
  query.disabled = $("color-by").disabled = false;
  $("filters").hidden = false;
  labelsDue = true;
  wake();
  say("");
  if (location.hash.length > 1) fromHash();
} catch (e) {
  console.error(e);
  fail(`The graph could not be loaded: ${e.message}. ${meta.dir ? `The folder ${meta.dir}/ has to be next to this file. ` : ""}The same pages can be read from `, readme(), ".");
}

})();
