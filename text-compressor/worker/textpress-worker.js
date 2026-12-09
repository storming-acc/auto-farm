/**
 * TextPress — Cloudflare Worker (single file, no imports, no node builtins).
 *
 * POST /encode?mode=auto      body: raw text      -> text/plain compressed container
 * POST /decode?mode=auto      body: container     -> text/plain restored text
 * POST /check?sha256=<hex>    body: container     -> JSON { match, ... }
 * GET  /modes                                     -> JSON list of modes
 * GET  /health                                    -> { ok: true }
 *
 * Containers are the same text format as the Python tool (GZIP:, LINEDUP1, RLE:, LZ77:,
 * DICTv1, AUTO1:), so data encoded here can be decoded by textpress.py and vice versa.
 *
 * Everything is verified before it is returned: /encode re-decodes its own output and
 * compares it to the input; /decode reports the SHA-256 of what it restored, and checks it
 * against ?sha256= when that is supplied.
 *
 * Limits: Workers have 128 MB of memory. Keep inputs under ~25 MB; that is enforced below.
 */

// Optional: with `compatibility_flags = ["nodejs_compat"]` in wrangler.toml, Workers expose
// node:zlib, which gives us Zstandard/Brotli with a large window. Those beat gzip by a wide
// margin on repetitive multi-report files. Without the flag the import fails and the modes
// are simply not offered — nothing else changes.
let nodeZlib = null;
try {
  nodeZlib = await import('node:zlib');
} catch {
  nodeZlib = null;
}

const MAX_BYTES = 25 * 1024 * 1024;
const AUTO_BIG = 262144;        // above this, only gzip/dedupe are attempted
const AUTO_LZ77_LIMIT = 2048;   // lz77 is O(n x window); wins on tiny repetitive text only
const AUTO_GZIP_SMALL = 2 * 1024 * 1024;

/* ---------------------------------------------------------------- base64 */
function b64encode(bytes) {
  let bin = '';
  const CH = 0x8000;
  for (let i = 0; i < bytes.length; i += CH) {
    bin += String.fromCharCode.apply(null, bytes.subarray(i, i + CH));
  }
  return btoa(bin);
}

function b64decode(str) {
  const bin = atob(str);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

/* ---------------------------------------------------------------- gzip */
async function gzipCompress(text) {
  const stream = new Blob([text]).stream().pipeThrough(new CompressionStream('gzip'));
  const buf = await new Response(stream).arrayBuffer();
  return new Uint8Array(buf);
}

async function gzipDecompress(bytes) {
  const stream = new Blob([bytes]).stream().pipeThrough(new DecompressionStream('gzip'));
  return await new Response(stream).text();
}

function crc32(bytes) {
  let table = crc32.table;
  if (!table) {
    table = crc32.table = new Int32Array(256);
    for (let i = 0; i < 256; i++) {
      let c = i;
      for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
      table[i] = c;
    }
  }
  let crc = -1;
  for (let i = 0; i < bytes.length; i++) crc = (crc >>> 8) ^ table[(crc ^ bytes[i]) & 0xff];
  return (crc ^ -1) >>> 0;
}

/* ---------------------------------------------------------------- base36 */
function b36(n) {
  const d = '0123456789abcdefghijklmnopqrstuvwxyz';
  let s = '';
  do {
    s = d[n % 36] + s;
    n = Math.floor(n / 36);
  } while (n > 0);
  return s;
}

/* ---------------------------------------------------------------- dedupe */
function dedupeCompress(t) {
  if (!t) return '';
  const lines = t.split('\n');
  const idx = new Map();
  const table = [];
  const ids = new Array(lines.length);
  for (let i = 0; i < lines.length; i++) {
    const l = lines[i];
    let id = idx.get(l);
    if (id === undefined) {
      id = table.length;
      idx.set(l, id);
      table.push(l);
    }
    ids[i] = id;
  }
  let idPart = '';
  for (let i = 0; i < ids.length; i++) idPart += (i ? ' ' : '') + b36(ids[i]);
  // a NUL inside a line would collide with the table separator, so escape it
  const escTable = table.map((l) => l.split('\\').join('\\\\').split('\u0000').join('\\0'));
  return 'LINEDUP1\n' + table.length + '\n' + escTable.join('\u0000') + '\n' + idPart + '\n' + lines.length + '\n';
}

function dedupeDecompress(s) {
  if (!s) return '';
  if (!s.startsWith('LINEDUP1\n')) throw new Error('Not dedupe data');
  const p1 = s.indexOf('\n', 9);
  const count = parseInt(s.slice(9, p1), 10);
  const p2 = s.indexOf('\n', p1 + 1);
  const table = count
    ? s.slice(p1 + 1, p2).split('\u0000').map((l) => l.split('\\0').join('\u0000').split('\\\\').join('\\'))
    : [];
  const p3 = s.indexOf('\n', p2 + 1);
  const raw = s.slice(p2 + 1, p3).trim();
  if (!raw) return '';
  const ids = raw.split(' ');
  const out = new Array(ids.length);
  for (let i = 0; i < ids.length; i++) {
    const v = table[parseInt(ids[i], 36)];
    if (v === undefined) throw new Error('Corrupt dedupe data (bad id ' + ids[i] + ')');
    out[i] = v;
  }
  return out.join('\n');
}

/* ---------------------------------------------------------------- rle */
function rleCompress(t) {
  if (!t) return '';
  // iterate by code point, not UTF-16 unit, so astral chars (emoji) are not split in half
  const chars = Array.from(t);
  let out = 'RLE:';
  let i = 0;
  while (i < chars.length) {
    const c = chars[i];
    let j = i + 1;
    while (j < chars.length && chars[j] === c) j++;
    const esc = c >= '0' && c <= '9' ? '\\' + c : c === '\\' ? '\\\\' : c;
    out += (j - i) + esc;
    i = j;
  }
  return out;
}

function rleDecompress(s) {
  if (!s) return '';
  if (!s.startsWith('RLE:')) throw new Error('Not RLE data');
  // decode run by run over code points for the same reason
  const chars = Array.from(s.slice(4));
  const out = [];
  let i = 0;
  while (i < chars.length) {
    let num = '';
    while (i < chars.length && chars[i] >= '0' && chars[i] <= '9') num += chars[i++];
    if (!num) throw new Error('Bad RLE data');
    let c = chars[i++];
    if (c === '\\') c = chars[i++];
    if (c === undefined) throw new Error('Truncated RLE data');
    out.push(c.repeat(parseInt(num, 10)));
  }
  return out.join('');
}

/* ---------------------------------------------------------------- dictionary */
const CODE_CHARS = 'abcdefghijklmnopqrstuvwxyz';
function dictCode(n) {
  let s = '';
  do {
    s = CODE_CHARS[n % 26] + s;
    n = Math.floor(n / 26) - 1;
  } while (n >= 0);
  return s;
}

function dictionaryCompress(t) {
  if (!t) return '';
  const words = t.match(/[A-Za-z]{3,}/g) || [];
  const freq = new Map();
  for (const w of words) freq.set(w, (freq.get(w) || 0) + 1);
  const sorted = [...freq.entries()].sort((a, b) => b[1] - a[1]);
  const dict = {};
  let n = 0;
  for (const [w, f] of sorted) {
    const code = dictCode(n);
    if ((w.length - code.length - 2) * f <= 0) break;
    dict[w] = code;
    n++;
  }
  if (!Object.keys(dict).length) return 'DICTv1\n{}\n' + t;
  const encoded = t.replace(/[A-Za-z]{3,}/g, (w) => (dict[w] ? '\u00a7' + dict[w] + '\u00a7' : w));
  return 'DICTv1\n' + JSON.stringify(dict) + '\n' + encoded;
}

function dictionaryDecompress(s) {
  if (!s) return '';
  if (!s.startsWith('DICTv1\n')) throw new Error('Not dictionary data');
  const p1 = s.indexOf('\n', 7);
  const dict = JSON.parse(s.slice(7, p1));
  const rev = {};
  for (const [w, c] of Object.entries(dict)) rev[c] = w;
  return s
    .slice(p1 + 1)
    .replace(/\u00a7([a-z]+)\u00a7/g, (m, c) => (rev[c] !== undefined ? rev[c] : m));
}

/* ---------------------------------------------------------------- lz77 */
function lz77Compress(t) {
  if (!t) return '';
  // Work on code points, not UTF-16 units, so distances and lengths mean the same thing
  // as they do in the Python implementation (and never split a surrogate pair).
  const chars = Array.from(t);
  const n = chars.length;
  const MIN = 3, MAX = 258, WINDOW = 32768, CHAIN = 24;
  const out = ['LZ77:'];
  const head = new Map();
  const prev = new Int32Array(n).fill(-1);

  const keyAt = (i) => {
    if (i + MIN > n) return -1;
    let k = 0;
    for (let d = 0; d < MIN; d++) k = (k * 33 + chars[i + d].codePointAt(0)) | 0;
    return k;
  };
  const insert = (i) => {
    const k = keyAt(i);
    if (k < 0) return;
    prev[i] = head.has(k) ? head.get(k) : -1;
    head.set(k, i);
  };

  let i = 0;
  while (i < n) {
    let bestLen = 0, bestDist = 0;
    const k = keyAt(i);
    if (k >= 0) {
      let cand = head.has(k) ? head.get(k) : -1;
      let chain = 0;
      while (cand >= 0 && i - cand <= WINDOW && chain < CHAIN) {
        let l = 0;
        while (l < MAX && i + l < n && chars[cand + l] === chars[i + l]) l++;
        if (l > bestLen) {
          bestLen = l;
          bestDist = i - cand;
          if (l === MAX) break;
        }
        cand = prev[cand];
        chain++;
      }
    }
    if (bestLen >= MIN) {
      out.push('<' + bestDist + ',' + bestLen + '>');
      for (let k2 = 0; k2 < bestLen; k2++) insert(i + k2);
      i += bestLen;
    } else {
      const c = chars[i];
      out.push(c === '\\' || c === '<' ? '\\' + c : c);
      insert(i);
      i++;
    }
  }
  return out.join('');
}

function lz77Decompress(s) {
  if (!s) return '';
  if (!s.startsWith('LZ77:')) throw new Error('Not LZ77 data');
  // walk code points, matching the encoder: distances are in code points, and the
  // output list holds one entry per code point so back-references line up.
  const chars = Array.from(s.slice(5));
  const out = [];
  let i = 0;
  while (i < chars.length) {
    const c = chars[i];
    if (c === '\\') {
      if (i + 1 >= chars.length) throw new Error('Truncated LZ77 data (dangling escape)');
      out.push(chars[i + 1]);
      i += 2;
      continue;
    }
    if (c === '<') {
      let end = i + 1;
      while (end < chars.length && chars[end] !== '>') end++;
      if (end >= chars.length) throw new Error('Bad LZ77 token');
      const parts = chars.slice(i + 1, end).join('').split(',');
      const d = Number(parts[0]), l = Number(parts[1]);
      if (!Number.isInteger(d) || !Number.isInteger(l) || d <= 0 || l < 0) {
        throw new Error('Bad LZ77 token');
      }
      if (d > out.length) throw new Error('Corrupt LZ77 data (bad distance)');
      for (let k = 0; k < l; k++) out.push(out[out.length - d]);
      i = end + 1;
      continue;
    }
    out.push(c);
    i++;
  }
  return out.join('');
}

/* ---------------------------------------------------------------- zstd / brotli */
function zstdCompress(t, level) {
  if (!t) return '';
  if (!nodeZlib || !nodeZlib.zstdCompressSync) throw new Error('zstd needs nodejs_compat');
  const bytes = new TextEncoder().encode(t);
  const out = nodeZlib.zstdCompressSync(bytes, { params: { [nodeZlib.constants.ZSTD_c_compressionLevel]: level } });
  return 'ZSTD:' + b64encode(new Uint8Array(out));
}

function zstdDecompress(s) {
  if (s === '') return '';
  if (!s.startsWith('ZSTD:')) throw new Error('Not Zstd data');
  if (!nodeZlib || !nodeZlib.zstdDecompressSync) throw new Error('zstd needs nodejs_compat');
  const body = s.slice(5).replace(/\s+/g, '');
  if (body.length % 4) throw new Error('Truncated Zstd data (bad base64 length)');
  const out = nodeZlib.zstdDecompressSync(b64decode(body));
  return new TextDecoder().decode(out);
}

function brotliCompress(t, quality) {
  if (!t) return '';
  if (!nodeZlib || !nodeZlib.brotliCompressSync) throw new Error('brotli needs nodejs_compat');
  const bytes = new TextEncoder().encode(t);
  const out = nodeZlib.brotliCompressSync(bytes, {
    params: {
      [nodeZlib.constants.BROTLI_PARAM_QUALITY]: quality,
      [nodeZlib.constants.BROTLI_PARAM_LGWIN]: 24,   // 16 MB window
    },
  });
  return 'BROTLI:' + b64encode(new Uint8Array(out));
}

function brotliDecompress(s) {
  if (s === '') return '';
  if (!s.startsWith('BROTLI:')) throw new Error('Not Brotli data');
  if (!nodeZlib || !nodeZlib.brotliDecompressSync) throw new Error('brotli needs nodejs_compat');
  const body = s.slice(7).replace(/\s+/g, '');
  if (body.length % 4) throw new Error('Truncated Brotli data (bad base64 length)');
  return new TextDecoder().decode(nodeZlib.brotliDecompressSync(b64decode(body)));
}

/* ---------------------------------------------------------------- modes */
const MODES = {
  zstd: { c: (t) => zstdCompress(t, 19), d: zstdDecompress, big: true, needsCompat: true },
  brotli: { c: (t) => brotliCompress(t, 11), d: brotliDecompress, big: true, needsCompat: true },
  dedupe: { c: dedupeCompress, d: dedupeDecompress, big: true },
  rle: { c: rleCompress, d: rleDecompress, big: false },
  lz77: { c: lz77Compress, d: lz77Decompress, big: false },
  dictionary: { c: dictionaryCompress, d: dictionaryDecompress, big: false },
  gzip: {
    c: async (t) => (t ? 'GZIP:' + b64encode(await gzipCompress(t)) : ''),
    d: async (s) => {
      if (!s) return '';
      if (!s.startsWith('GZIP:')) throw new Error('Not Gzip data');
      const body = s.slice(5).replace(/\s+/g, '');
      if (body.length % 4) throw new Error('Truncated Gzip data (bad base64 length)');
      const raw = b64decode(body);
      if (raw.length < 18) throw new Error('Truncated Gzip data');
      const storedCrc = (raw[raw.length - 8] | (raw[raw.length - 7] << 8) | (raw[raw.length - 6] << 16) | (raw[raw.length - 5] << 24)) >>> 0;
      const storedLen = (raw[raw.length - 4] | (raw[raw.length - 3] << 8) | (raw[raw.length - 2] << 16) | (raw[raw.length - 1] << 24)) >>> 0;
      const text = await gzipDecompress(raw);
      const bytes = new TextEncoder().encode(text);
      if (crc32(bytes) !== storedCrc) throw new Error('Corrupt Gzip data (CRC32 mismatch)');
      if ((bytes.length >>> 0) !== storedLen) throw new Error('Truncated Gzip data (length mismatch)');
      return text;
    },
    big: true,
  },
};

/* ---------------------------------------------------------------- auto */
function uniqueLineRatio(t) {
  const sample = t.split('\n', 20001).slice(0, 20000);
  const nonEmpty = sample.filter((l) => l).length;
  if (nonEmpty < 200) return 1;
  return new Set(sample).size / nonEmpty;
}

/** gzip candidates at level 1 first when the buffer is big (CompressionStream has one level). */
async function autoCompress(t) {
  if (!t) return '';
  const big = t.length > AUTO_BIG;
  const cands = [];
  cands.push(['gzip', await MODES.gzip.c(t)]);
  // zstd/brotli are NOT auto candidates on purpose: they often win by a few percent,
  // but textpress.py has no decoder for them, so AUTO would quietly produce a file the
  // CLI cannot restore. Ask for them by name (?mode=brotli) when you know you will only
  // ever decode with the Worker.
  if (uniqueLineRatio(t) < 0.9) {
    const ded = dedupeCompress(t);
    cands.push(['dedupe', ded]);
    cands.push(['dedupe+gzip', await MODES.gzip.c(ded)]);
  }
  if (!big) {
    cands.push(['rle', rleCompress(t)]);
    cands.push(['dictionary', dictionaryCompress(t)]);
    if (t.length <= AUTO_LZ77_LIMIT) cands.push(['lz77', lz77Compress(t)]);
  }
  cands.sort((a, b) => byteLength(a[1]) - byteLength(b[1]));
  const [key, best] = cands[0];
  return 'AUTO1:' + key.split('+').join(',') + '\n' + best;
}

async function autoDecompress(s) {
  if (!s) return '';
  if (!s.startsWith('AUTO1:')) throw new Error('Not auto-compressed data');
  const nl = s.indexOf('\n');
  const steps = s.slice(6, nl).split(',').reverse();
  let cur = s.slice(nl + 1);
  for (const st of steps) {
    const m = MODES[st];
    if (!m) throw new Error('Unknown step ' + st);
    cur = await m.d(cur);
  }
  return cur;
}

const FIRST_LINE = /^(AUTO1:|LINEDUP1|LZ77:|RLE:|GZIP:|DICTv1|ZSTD:|BROTLI:)/;

function detectMode(s) {
  if (s.startsWith('AUTO1:')) return 'auto';
  if (s.startsWith('LINEDUP1')) return 'dedupe';
  if (s.startsWith('LZ77:')) return 'lz77';
  if (s.startsWith('RLE:')) return 'rle';
  if (s.startsWith('GZIP:')) return 'gzip';
  if (s.startsWith('DICTv1')) return 'dictionary';
  if (s.startsWith('ZSTD:')) return 'zstd';
  if (s.startsWith('BROTLI:')) return 'brotli';
  return null;
}

function stepsOf(s) {
  if (s.startsWith('AUTO1:')) {
    const nl = s.indexOf('\n');
    return s.slice(6, nl).split(',');
  }
  const m = detectMode(s);
  return m ? [m] : [];
}

/* ---------------------------------------------------------------- helpers */
const encoder = new TextEncoder();
function byteLength(s) {
  return encoder.encode(s).length;
}

async function sha256Hex(str) {
  const buf = await crypto.subtle.digest('SHA-256', encoder.encode(str));
  return [...new Uint8Array(buf)].map((b) => b.toString(16).padStart(2, '0')).join('');
}

function json(obj, status = 200) {
  return new Response(JSON.stringify(obj, null, 2) + '\n', {
    status,
    headers: { 'content-type': 'application/json; charset=utf-8' },
  });
}

async function readBody(request) {
  const declared = Number(request.headers.get('content-length') || 0);
  if (declared > MAX_BYTES) throw new HttpError(413, `input too large (${declared} bytes, limit ${MAX_BYTES})`);
  const text = await request.text();
  if (byteLength(text) > MAX_BYTES) throw new HttpError(413, `input too large (limit ${MAX_BYTES} bytes)`);
  return text;
}

class HttpError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

/* ---------------------------------------------------------------- routes */
async function handleEncode(request, url) {
  const mode = url.searchParams.get('mode') || 'auto';
  const verify = url.searchParams.get('verify') !== '0';
  const text = await readBody(request);
  if (!text) throw new HttpError(400, 'empty body — POST the text you want compressed');

  if (mode !== 'auto' && !MODES[mode]) {
    throw new HttpError(400, `unknown mode "${mode}" (use: auto, ${Object.keys(MODES).join(', ')})`);
  }

  const t0 = Date.now();
  const out = mode === 'auto' ? await autoCompress(text) : await MODES[mode].c(text);
  const ms = Date.now() - t0;

  if (verify) {
    let back;
    try {
      back = mode === 'auto' ? await autoDecompress(out) : await MODES[mode].d(out);
    } catch (e) {
      throw new HttpError(502, `verification failed — output does not decode: ${e.message}`);
    }
    if (back !== text) throw new HttpError(502, 'verification failed — decoded output does not match the input');
  }

  const origBytes = byteLength(text);
  const outBytes = byteLength(out);
  const saved = origBytes ? (1 - outBytes / origBytes) * 100 : 0;
  const steps = stepsOf(out);
  return new Response(out, {
    headers: {
      'content-type': 'text/plain; charset=utf-8',
      'x-textpress-mode': mode,
      'x-textpress-steps': steps.join(','),
      'x-textpress-original-bytes': String(origBytes),
      'x-textpress-output-bytes': String(outBytes),
      'x-textpress-saved': saved.toFixed(2),
      'x-textpress-original-sha256': await sha256Hex(text),
      'x-textpress-ms': String(ms),
      'x-textpress-verified': verify ? '1' : '0',
    },
  });
}

async function handleDecode(request, url) {
  const body = await readBody(request);
  if (!body) throw new HttpError(400, 'empty body — POST the compressed container');
  const mode = url.searchParams.get('mode') || detectMode(body);
  if (!mode) throw new HttpError(400, 'cannot tell the format — pass ?mode=');
  if (mode !== 'auto' && !MODES[mode]) throw new HttpError(400, `unknown mode "${mode}"`);

  const t0 = Date.now();
  let text;
  try {
    text = mode === 'auto' ? await autoDecompress(body) : await MODES[mode].d(body);
  } catch (e) {
    throw new HttpError(422, `decode failed: ${e.message}`);
  }
  const ms = Date.now() - t0;
  const sha = await sha256Hex(text);

  const expect = url.searchParams.get('sha256');
  if (expect && expect.toLowerCase() !== sha) {
    throw new HttpError(409, `verification failed — restored sha256 ${sha} does not match ${expect}`);
  }

  return new Response(text, {
    headers: {
      'content-type': 'text/plain; charset=utf-8',
      'x-textpress-mode': mode,
      'x-textpress-sha256': sha,
      'x-textpress-verified': expect ? '1' : '0',
      'x-textpress-ms': String(ms),
    },
  });
}

async function handleCheck(request, url) {
  const body = await readBody(request);
  const expect = url.searchParams.get('sha256');
  if (!expect) throw new HttpError(400, 'pass ?sha256=<hex of the original>');
  const mode = url.searchParams.get('mode') || detectMode(body);
  if (!mode) throw new HttpError(400, 'cannot tell the format — pass ?mode=');
  let text;
  try {
    text = mode === 'auto' ? await autoDecompress(body) : await MODES[mode].d(body);
  } catch (e) {
    return json({ task: 'check', mode, match: false, error: e.message }, 409);
  }
  const sha = await sha256Hex(text);
  const match = sha === expect.toLowerCase();
  return json({ task: 'check', mode, match, expected: expect, got: sha,
    bytes: byteLength(text) }, match ? 200 : 409);
}

export default {
  async fetch(request) {
    const url = new URL(request.url);
    try {
      if (request.method === 'GET' && url.pathname === '/health') {
        return json({ ok: true, service: 'textpress', limits: { maxBytes: MAX_BYTES } });
      }
      if (request.method === 'GET' && url.pathname === '/modes') {
        const available = Object.keys(MODES).filter((m) => !MODES[m].needsCompat || nodeZlib);
        return json({ modes: ['auto', ...available], reversible: true, nodejs_compat: !!nodeZlib });
      }
      if (request.method === 'POST' && url.pathname === '/encode') return await handleEncode(request, url);
      if (request.method === 'POST' && url.pathname === '/decode') return await handleDecode(request, url);
      if (request.method === 'POST' && url.pathname === '/check') return await handleCheck(request, url);
      return json({ error: 'not found', routes: ['GET /health', 'GET /modes',
        'POST /encode?mode=auto', 'POST /decode', 'POST /check?sha256='] }, 404);
    } catch (e) {
      const status = e instanceof HttpError ? e.status : 500;
      return json({ error: e.message }, status);
    }
  },
};

export { MODES, autoCompress, autoDecompress, detectMode, FIRST_LINE, MAX_BYTES };
