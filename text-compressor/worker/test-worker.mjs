// Test harness: calls the Worker's fetch() directly, no network, no wrangler needed.
import worker from './textpress-worker.js';
import { readFileSync } from 'node:fs';
import { createHash } from 'node:crypto';

const sha = (s) => createHash('sha256').update(s).digest('hex');
let pass = 0, fail = 0;
function ok(name, cond, extra = '') {
  if (cond) { pass++; console.log(`  PASS  ${name}${extra ? '  ' + extra : ''}`); }
  else { fail++; console.log(`  FAIL  ${name}${extra ? '  ' + extra : ''}`); }
}
const call = (path, body, init = {}) =>
  worker.fetch(new Request('https://x.dev' + path, { method: body === undefined ? 'GET' : 'POST', body, ...init }));

console.log('=== routes ===');
let r = await call('/health');
ok('GET /health', r.status === 200 && (await r.json()).ok === true);
r = await call('/modes');
ok('GET /modes', r.status === 200);
r = await call('/nope');
ok('404 on unknown route', r.status === 404);

console.log('\n=== encode/decode round-trip, every mode ===');
const cases = {
  'empty-ish': 'a',
  prose: 'The quick brown fox jumps over the lazy dog. '.repeat(60),
  duplicates: Array.from({ length: 500 }, (_, i) => `user${i % 20}@example.com | pass=Kx${i % 20}#zQ | active`).join('\n'),
  unicode: 'Unicode ✓ é 日本語 😀 ×3 ×3 ×3\n'.repeat(30),
  runs: 'a'.repeat(3000) + 'b'.repeat(2000),
  tabs: 'name\tvalue\tflag\n' + Array.from({ length: 200 }, (_, i) => `row${i % 5}\t${i}\tok`).join('\n'),
  // NUL is the dedupe table separator and \\ is its escape character, so these must survive
  // both encode and decode. A bare "\0" here used to silently corrupt the container.
  nul: 'a\x00b\nc',
  'nul-in-dupes': 'a\x00b\na\x00b\na\x00b',
  backslash: 'back\\slash\nplain\\n',
  'nul+backslash': 'a\x00b\nback\\slash\na\x00b',
};
for (const [name, text] of Object.entries(cases)) {
  for (const mode of ['auto', 'gzip', 'dedupe', 'rle', 'lz77', 'dictionary', 'zstd', 'brotli']) {
    let enc;
    try { enc = await call(`/encode?mode=${mode}`, text); } catch (e) { ok(`${name}/${mode}`, false, 'threw: ' + e.message); continue; }
    if (enc.status !== 200) { ok(`${name}/${mode} encode`, false, 'status ' + enc.status + ': ' + (await enc.text()).slice(0, 120)); continue; }
    const container = await enc.text();
    const dec = await call(`/decode?sha256=${sha(text)}`, container);
    const back = dec.status === 200 ? await dec.text() : null;
    ok(`${name}/${mode}`, back === text,
      `${text.length} -> ${container.length} chars (${enc.headers.get('x-textpress-saved')}% saved)`);
  }
}

console.log('\n=== verification gate ===');
{
  const text = 'hello world\n'.repeat(200);
  const enc = await call('/encode?mode=gzip', text);
  const container = await enc.text();
  const goodSha = enc.headers.get('x-textpress-original-sha256');
  ok('encode returns original sha256', goodSha === sha(text));

  let d = await call(`/decode?sha256=${'0'.repeat(64)}`, container);
  ok('decode with wrong sha256 -> 409', d.status === 409, (await d.text()).slice(0, 80).replace(/\n/g, ' '));

  d = await call(`/decode?sha256=${goodSha}`, container);
  ok('decode with right sha256 -> 200', d.status === 200);

  d = await call('/decode', container.slice(0, Math.floor(container.length / 2)));
  ok('truncated container -> 4xx', d.status >= 400, 'status ' + d.status);

  const c = await call(`/check?sha256=${goodSha}`, container);
  const cj = await c.json();
  ok('check reports match', c.status === 200 && cj.match === true);

  const bad = await call(`/check?sha256=${'1'.repeat(64)}`, container);
  ok('check reports mismatch', bad.status === 409 && (await bad.json()).match === false);
}

console.log('\n=== limits and bad input ===');
{
  let d = await call('/encode', '');
  ok('empty body -> 400', d.status === 400);
  d = await call('/encode?mode=nope', 'hello');
  ok('unknown mode -> 400', d.status === 400);
  d = await call('/decode', 'this is not a container');
  ok('garbage container -> 4xx', d.status >= 400);
  // oversized: claim a big content-length
  d = await call('/encode', 'x', { headers: { 'content-length': String(30 * 1024 * 1024) } });
  ok('oversized declared body -> 413', d.status === 413);
}

console.log('\n=== speed on ~1 MB ===');
{
  const text = Array.from({ length: 9000 }, (_, i) => `2026-12-01T10:${i % 60}:00 INFO worker-${i % 8} job=${i * 7919 % 99991} ok`).join('\n');
  const t0 = Date.now();
  const enc = await call('/encode?mode=auto', text);
  const container = await enc.text();
  const t1 = Date.now();
  const dec = await call('/decode', container);
  await dec.text();
  const t2 = Date.now();
  ok('1 MB auto encode+decode', dec.status === 200,
    `${(text.length / 1048576).toFixed(2)} MB -> ${(container.length / 1024).toFixed(1)} KB, encode ${t1 - t0} ms, decode ${t2 - t1} ms, chain ${enc.headers.get('x-textpress-steps')}`);
}

console.log('\n=== AUTO stays portable (decodable by textpress.py) ===');
{
  // zstd/brotli are Worker-only. If AUTO ever picks one, every file encoded here becomes
  // unreadable by the CLI, so AUTO's recipe must be limited to the portable modes.
  const portable = new Set(['gzip', 'dedupe', 'rle', 'lz77', 'dictionary', 'xz']);
  for (const text of ['The quick brown fox. '.repeat(40), Array.from({ length: 300 }, (_, i) => `row ${i % 7} ok`).join('\n'), 'x'.repeat(5000)]) {
    const enc = await call('/encode?mode=auto', text);
    const steps = enc.headers.get('x-textpress-steps').split(',').filter(Boolean);
    ok(`auto recipe portable: ${steps.join('+') || 'none'}`, steps.every((m) => portable.has(m)));
  }
  // explicit zstd/brotli must still work when asked for by name
  for (const m of ['zstd', 'brotli']) {
    const text = 'worker-only mode. '.repeat(50);
    const enc = await call(`/encode?mode=${m}`, text);
    const dec = await call(`/decode?mode=${m}`, await enc.text());
    ok(`explicit ${m} still available`, dec.status === 200 && (await dec.text()) === text);
  }
}

console.log(`\nRESULT: ${pass} passed, ${fail} failed`);
process.exit(fail ? 1 : 0);
