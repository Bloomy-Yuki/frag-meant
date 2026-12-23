// The heavy, one-time work: unpacking the data and sorting it into chunks that can be
// skipped as a whole when they are off screen. Runs in a worker, or in the page when
// the browser does not allow workers for files opened from disk.
"use strict";

const NODES_PER_CHUNK = 1024, LINKS_PER_CHUNK = 2048;

async function unpack(text) {
  let bytes;
  if (Uint8Array.fromBase64) bytes = Uint8Array.fromBase64(text);
  else {
    const s = atob(text);
    bytes = new Uint8Array(s.length);
    for (let i = 0; i < s.length; i++) bytes[i] = s.charCodeAt(i);
  }
  // Not through a Blob: Safari cannot read those in a page that was opened from disk.
  const { readable, writable } = new DecompressionStream("gzip"), writer = writable.getWriter();
  writer.write(bytes).catch(() => {});                // a problem shows up on the reading side too
  writer.close().catch(() => {});
  return new Uint8Array(await new Response(readable).arrayBuffer());
}

// Sort 0..n-1 by 32-bit keys, 11 bits at a time.
function radixOrder(keys) {
  const n = keys.length;
  let from = new Uint32Array(n), to = new Uint32Array(n);
  for (let i = 0; i < n; i++) from[i] = i;
  const start = new Uint32Array(2049);
  for (let shift = 0; shift < 32; shift += 11) {
    start.fill(0);
    for (let i = 0; i < n; i++) start[(keys[i] >>> shift & 2047) + 1]++;
    if (start.indexOf(n) > 0) continue;               // all the same in these bits
    for (let i = 0; i < 2048; i++) start[i + 1] += start[i];
    for (let i = 0; i < n; i++) { const k = from[i]; to[start[keys[k] >>> shift & 2047]++] = k; }
    [from, to] = [to, from];
  }
  return from;
}

// Spread the low 10 bits of x, two zeros between any two of them.
const SPREAD = new Uint32Array(1024);
for (let i = 0; i < 1024; i++) for (let b = 0; b < 10; b++) if (i >> b & 1) SPREAD[i] |= 1 << 3 * b;

// Within a chunk the order is random, so the first part of it is a fair sample.
function shuffle(order, from, to, seed) {
  let r = seed * 2654435761 >>> 0 || 1;
  for (let i = to - 1; i > from; i--) {
    r ^= r << 13; r >>>= 0; r ^= r >>> 17; r ^= r << 5; r >>>= 0;
    const j = from + r % (i - from + 1), t = order[i];
    order[i] = order[j]; order[j] = t;
  }
}

// x, y, z of every node, 16 bits each, in one array of n * 4 (the last one is unused).
function positions(raw, n) {
  const p = new Uint16Array(raw.buffer, raw.byteOffset, n * 3), pos = new Uint16Array(n * 4);
  for (let i = 0; i < n; i++) { pos[i * 4] = p[i]; pos[i * 4 + 1] = p[n + i]; pos[i * 4 + 2] = p[2 * n + i]; }
  return pos;
}

// Chunks are {start, count, x, y, z, r} in flat arrays, in world units (-1..1).
function bounds(starts, end, visit) {
  const count = starts.length, sphere = new Float32Array(count * 4), sizes = new Uint32Array(count);
  const lo = [0, 0, 0], hi = [0, 0, 0];
  for (let c = 0; c < count; c++) {
    const from = starts[c], to = c + 1 < count ? starts[c + 1] : end;
    lo.fill(65535); hi.fill(0);
    visit(from, to, lo, hi);
    sizes[c] = to - from;
    let r = 0;
    for (let k = 0; k < 3; k++) {
      sphere[c * 4 + k] = (lo[k] + hi[k]) / 65535 - 1;
      r += (hi[k] - lo[k]) ** 2;
    }
    sphere[c * 4 + 3] = Math.sqrt(r) / 65535;
  }
  return { starts, sizes, sphere };
}

function nodeChunks(pos, n) {
  const keys = new Uint32Array(n);
  for (let i = 0; i < n; i++)
    keys[i] = (SPREAD[pos[i * 4] >> 6] | SPREAD[pos[i * 4 + 1] >> 6] << 1 | SPREAD[pos[i * 4 + 2] >> 6] << 2) >>> 0;
  const order = radixOrder(keys), starts = [];
  for (let s = 0; s < n; s += NODES_PER_CHUNK) {
    starts.push(s);
    shuffle(order, s, Math.min(n, s + NODES_PER_CHUNK), s + 1);
  }
  const chunks = bounds(new Uint32Array(starts), n, (from, to, lo, hi) => {
    for (let i = from; i < to; i++) for (let k = 0; k < 3; k++) {
      const v = pos[order[i] * 4 + k];
      if (v < lo[k]) lo[k] = v;
      if (v > hi[k]) hi[k] = v;
    }
  });
  return { order, ...chunks };
}

// Links are grouped by length first, because short ones only matter up close.
function linkChunks(pos, src, dst) {
  const m = src.length, keys = new Uint32Array(m);
  for (let e = 0; e < m; e++) {
    const a = src[e] * 4, b = dst[e] * 4;
    const x = pos[a] - pos[b], y = pos[a + 1] - pos[b + 1], z = pos[a + 2] - pos[b + 2];
    const level = Math.min(11, Math.max(0, 16 - Math.ceil(Math.log2(Math.sqrt(x * x + y * y + z * z) + 1))));
    keys[e] = (level << 27 | SPREAD[pos[a] + pos[b] >> 8] | SPREAD[pos[a + 1] + pos[b + 1] >> 8] << 1
      | SPREAD[pos[a + 2] + pos[b + 2] >> 8] << 2) >>> 0;
  }
  const order = radixOrder(keys), starts = [], levels = [];
  for (let s = 0; s < m;) {
    const level = keys[order[s]] >>> 27;
    let end = Math.min(m, s + LINKS_PER_CHUNK);
    if (keys[order[end - 1]] >>> 27 !== level) {
      let lo = s, hi = end - 1;                       // first link of the next level
      while (lo < hi) { const mid = lo + hi >> 1; if (keys[order[mid]] >>> 27 === level) lo = mid + 1; else hi = mid; }
      end = lo;
    }
    starts.push(s); levels.push(level);
    shuffle(order, s, end, s + 1);
    s = end;
  }
  const index = new Uint32Array(m * 2);
  for (let i = 0; i < m; i++) { index[i * 2] = src[order[i]]; index[i * 2 + 1] = dst[order[i]]; }
  const chunks = bounds(new Uint32Array(starts), m, (from, to, lo, hi) => {
    for (let i = from * 2; i < to * 2; i++) for (let k = 0; k < 3; k++) {
      const v = pos[index[i] * 4 + k];
      if (v < lo[k]) lo[k] = v;
      if (v > hi[k]) hi[k] = v;
    }
  });
  return { index, levels: new Uint8Array(levels), ...chunks };
}

let links = null;                                     // kept for the second arrangement
const drawn = [{}, {}];                               // per arrangement, to pick parts from later

// The items of a chunked list that pass, in the same chunks.
function sift({ list, starts, sizes }, unit, passes) {
  const kept = new Uint32Array(list.length), from = new Uint32Array(starts.length), count = new Uint32Array(starts.length);
  let end = 0;
  for (let c = 0; c < starts.length; c++) {
    from[c] = end / unit;
    for (let i = starts[c] * unit, stop = i + sizes[c] * unit; i < stop; i += unit)
      if (passes(list, i)) for (let k = 0; k < unit; k++) kept[end++] = list[i + k];
    count[c] = end / unit - from[c];
  }
  return { list: kept.slice(0, end), starts: from, sizes: count };
}
const copy = (list, { starts, sizes }) => ({ list: list.slice(), starts: starts.slice(), sizes: sizes.slice() });

const tasks = {
  text: ({ text }) => unpack(text),

  async nodes({ text, n, which }) {
    const pos = positions(await unpack(text), n), out = nodeChunks(pos, n);
    drawn[which].nodes = copy(out.order, out);
    return { pos, ...out };
  },

  async links({ text, n, m, pos }) {
    const raw = await unpack(text);
    const src = new Uint32Array(m), dst = new Uint32Array(m);
    const outAt = new Uint32Array(n + 1), inAt = new Uint32Array(n + 1);
    let at = 0, e = 0;
    const next = () => {
      let v = 0, unit = 1, byte;
      do { byte = raw[at++]; v += (byte & 127) * unit; unit *= 128; } while (byte & 128);
      return v;
    };
    for (let i = 0; i < n; i++) {
      const count = next();
      let t = 0;
      for (let k = 0; k < count; k++, e++) {
        const v = next();
        t = k ? t + v : i + (v & 1 ? -(v + 1) / 2 : v / 2);
        src[e] = i; dst[e] = t; inAt[t + 1]++;
      }
      outAt[i + 1] = e;
    }
    for (let i = 0; i < n; i++) inAt[i + 1] += inAt[i];
    const inAdj = new Uint32Array(m), fill = inAt.slice();
    for (e = 0; e < m; e++) inAdj[fill[dst[e]]++] = src[e];
    links = { src, dst };
    const out = linkChunks(pos, src, dst);
    drawn[0].links = copy(out.index, out);
    return { outAt, outAdj: dst.slice(), inAt, inAdj, ...out };
  },

  async relink({ pos }) {
    const out = linkChunks(pos, links.src, links.dst);
    drawn[1].links = copy(out.index, out);
    return out;
  },

  // The nodes in `mask` and the links between them.
  async keep({ which, mask }) {
    const nodes = sift(drawn[which].nodes, 1, (list, i) => mask[list[i]]);
    const between = sift(drawn[which].links, 2, (list, i) => mask[list[i]] && mask[list[i + 1]]);
    return { order: nodes.list, starts: nodes.starts, sizes: nodes.sizes,
      index: between.list, linkStarts: between.starts, linkSizes: between.sizes };
  },

  async facets({ text }) { return { raw: await unpack(text) }; },

  // Names stay UTF-8 bytes plus offsets: a million small strings would cost far more memory.
  async names({ text, n }) {
    const raw = await unpack(text), cut = [];
    for (let i = 0; i < raw.length && cut.length < 3; i++) if (raw[i] === 0) cut.push(i);
    const list = (from, to, count) => {
      const at = new Uint32Array(count + 1);
      let k = 1;
      for (let i = from; i < to; i++) if (raw[i] === 10) at[k++] = i + 1;
      at[0] = from; at[count] = to + 1;
      return at;
    };
    const counts = new TextDecoder().decode(raw.subarray(cut[0] + 1, cut[1])).split("\n");
    const firstPage = new Uint32Array(counts.length + 1);
    counts.forEach((c, i) => { firstPage[i + 1] = firstPage[i] + +c; });
    return { raw, firstPage, files: list(0, cut[0], counts.length), pages: list(cut[1] + 1, cut[2], n),
      labels: list(cut[2] + 1, raw.length, n) };
  },
};

const buffersOf = (result) => [...new Set(Object.values(result).map((v) => v.buffer))];
