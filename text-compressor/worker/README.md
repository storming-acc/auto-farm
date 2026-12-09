# Running TextPress on a Cloudflare Worker

Yes — but not by uploading the Python file. A Worker runs JavaScript (V8 isolates), so what
you deploy is a **JavaScript port** of the same engine, in one file:

```
worker/textpress-worker.js    the Worker (no imports, no node builtins)
worker/wrangler.toml          deploy config
worker/test-worker.mjs        local test suite (calls fetch() directly, no network)
```

## Deploy

```bash
cd text-compressor/worker
npx wrangler login
npx wrangler deploy
```

Then:

```bash
curl https://textpress.<you>.workers.dev/health

curl -X POST --data-binary @big.txt \
     "https://textpress.<you>.workers.dev/encode?mode=auto" -o big.az

curl -X POST --data-binary @big.az \
     "https://textpress.<you>.workers.dev/decode?sha256=<sha256 of big.txt>" -o back.txt
```

## Routes

| route | body | returns |
|---|---|---|
| `GET /health` | — | `{ ok, limits }` |
| `GET /modes` | — | mode list |
| `POST /encode?mode=auto` | raw text | container as `text/plain` |
| `POST /decode?mode=?sha256=` | container | restored text |
| `POST /check?sha256=` | container | `{ match: true/false }` |

Modes: `auto`, `gzip`, `dedupe`, `rle`, `lz77`, `dictionary` are **portable** — `textpress.py`
can decode anything the Worker produces with these. `zstd` and `brotli` are **Worker-only**
(`node:zlib` has no xz and Python has no decoder for these), so they must be asked for by
name. `auto` deliberately does **not** consider them: an AUTO container is guaranteed to be
readable by `textpress.py`.

The response headers carry the numbers so you do not need a second call:

```
x-textpress-mode: auto
x-textpress-steps: dedupe,gzip
x-textpress-original-bytes: 8388609
x-textpress-output-bytes: 102083
x-textpress-saved: 98.78
x-textpress-original-sha256: fb9aacc0...
x-textpress-verified: 1
```

`x-textpress-original-sha256` is exactly the value to pass to `/decode?sha256=` and
`/check?sha256=` afterwards.

## Verification still holds in the Worker

- `/encode` decodes its own output and compares it to the input; on any mismatch it returns
  **502** and no container.
- `/decode` returns the SHA-256 of what it restored, and if you pass `?sha256=` it returns
  **409** instead of the text when they differ.
- A corrupt/truncated container is rejected (422) — gzip bodies are checked against the
  CRC32 and ISIZE trailer, same as the Python tool.

## Interoperability (tested both directions)

The containers are byte-compatible with `textpress.py`:

```
JS worker -> Python textpress.py : 18/18 decoded byte-identically (6 portable modes x 3 samples)
Python textpress.py -> JS worker : 18/18 decoded byte-identically
```

So a file encoded by the Worker can be restored by the CLI offline, and vice versa — as long
as the mode is one of the six portable ones. Empty input is the one deliberate difference:
`POST /encode` answers **400** for an empty body (there is nothing to store), while
`textpress.py encode` writes a header-only container.

## Measured inside the Workers runtime API surface

```
mode   input           output      encode   decode   chain
auto   10.00 MB        1115 KB     660 ms   164 ms   gzip        (189k lines, mixed)
auto    8.39 MB        102 KB      210 ms    19 ms   dedupe,gzip (all duplicate)
```

## Limits — the part that actually matters

| limit | value | consequence |
|---|---|---|
| Worker memory | 128 MB | keep inputs **≤ 25 MB**; the Worker enforces this and returns 413 |
| CPU per request | 10 ms free / 30 s paid | 10 MB ≈ 0.7 s of CPU, so **you need the paid plan** for anything above ~1 MB |
| request body | 100 MB | not your bottleneck; memory is |
| subrequest / no fs | — | the Worker never touches disk, so no `-o` file writing; bytes in, bytes out |

Two practical consequences:

1. **Free plan cannot encode megabytes.** The 10 ms CPU budget is far below what 10 MB needs.
   On the free plan, use the Worker for small text only, or use `textpress.py` locally.
2. **The Worker cannot write files.** It is an HTTP service: you POST text, you get a
   container back. Keep the file layout to your own client/script.

If your goal is "compress files on my machine", the Worker adds nothing over
`textpress.py`. The Worker is the right choice when something *else* — a form, another
service, a browser app — needs to compress without shipping Python.

## Differences from the Python tool

| | `textpress.py` | Worker |
|---|---|---|
| modes | 17 (9 reversible + 8 one-way) | 7: auto, gzip, dedupe, rle, lz77, dictionary, + zstd/brotli (Worker-only) |
| verification | SHA-256 sidecar file | SHA-256 in headers / `?sha256=` |
| batch / folders | yes | no (no filesystem) |
| size ceiling | RAM only | 25 MB (enforced) |
| CPU | your machine | 10 ms free / 30 s paid |

`huffman`, `lzw` and the lossy modes were left out of the Worker on purpose: `huffman`/`lzw`
never beat gzip on text, and lossy modes would break the "restore exactly" guarantee.
`xz` is absent too — `node:zlib` does not implement it; `zstd`/`brotli` cover that ground.

## Local testing without deploying

```bash
cd text-compressor/worker
node test-worker.mjs        # 99 checks: routes, all modes, NUL/backslash fixtures, gate, limits, portability, 1 MB timing
```

It imports the Worker and calls `fetch()` directly — no account, no wrangler, no network.
