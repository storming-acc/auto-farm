# Best mode for StormSaken session logs

Measured on two versions of the log from the request:

| sample | size | lines | unique lines |
|---|---|---|---|
| `examples/session-log-sample.txt` (as pasted, friends list elided) | 4,045 B | 105 | 86 |
| `examples/session-log-full.txt` (friends list expanded to 312) | 34,027 B | 412 | 393 |

## Answer: **`auto`**

`auto` picks the smallest of the reversible candidates, and for this report that is `xz`
(whose 64 MB window beats gzip's 32 KB on the repeated URLs and section headers).

| mode | 4 KB sample | 34 KB full log | reversible? |
|---|---|---|---|
| **`auto`** | **45.2%** | **80.1%** | yes |
| `xz` | 45.0% | 80.1% | yes |
| `gzip` | 45.5% | 72.1% | yes |
| `lz77` | 7.2% | 26.0% | yes |
| `dictionary` | −0.2% | 4.5% | yes |
| `dedupe` | −4.9% | −3.3% | yes |
| `rle` | −72.5% | −96.4% | yes |
| `lzw` | −75.5% | 10.9% | yes |
| `huffman` | −458.9% | −425.0% | yes |
| `minify-code` | 20.6% | 43.3% | **no** |
| `aggressive` | 26.5% | 19.6% | **no** |
| `strip-html` | 6.1% | 4.6% | **no** |
| `smart-clean` | 5.5% | 3.7% | **no** |
| `remove-duplicates` | 2.0% | 0.2% | **no** |
| `abbreviate` | 0.3% | 0.0% | **no** |
| `minify-json` | n/a — the log is not JSON | | no |

If the log has to be readable again, **only the reversible rows are candidates** — every
one-way mode either deletes content or reformats it and cannot be decoded back.

Through the Cloudflare Worker (`worker/textpress-worker.js`, with `nodejs_compat`):

```
session-log-sample.txt  auto 52.3%   brotli 52.7%  zstd 45.6%  gzip 44.9%  lz77 9.2%
session-log-full.txt    auto 81.2%   brotli 81.3%  zstd 77.7%  gzip 72.4%  lz77 28.4%
```

Brotli wins in the Worker because it has a 16 MB window; `xz` is not exposed by Workers'
`node:zlib`, so the Python `xz` mode has no Worker equivalent.

## Why the usual "best" modes lose here

**`dedupe` is a loss.** It pays off when whole lines repeat. This report is mostly unique
lines with shared structure — the same `prefix:` per line, the same URL shape, the same
UUID four times. Only 19 of 412 lines repeat, so dedupe stores a per-line id list for
nothing. Gzip/xz already handle the shared structure with back-references.

**`rle`, `huffman`, `lzw` are far worse than the input.** They are educational formats with
headers that cost more than they save on prose-like text.

## The real win: compress a *history*, not one report

One report has little internal repetition, but 20 reports share almost everything. Same
data, both ways:

| approach | size | vs separate gzip |
|---|---|---|
| 20 separate `gzip` files (one per report) | 189,860 B | — |
| 20 separate `xz` files | 135,576 B | 28.6% better |
| one history file, `gzip` (32 KB window) | 184,169 B | 3.0% better |
| **one history file, `auto` → `xz` (64 MB window)** | **7,395 B** | **96.1% better** |

The 32 KB gzip window cannot even reach the previous copy of a 34 KB report — that is why
gzip gains almost nothing from appending. A 64 MB window sees all of it.

```bash
# append every new report, compress the history once
cat report.txt >> history.log
python3 textpress.py encode -i history.log -o history.az --force
python3 textpress.py decode -i history.az -o history.txt --against history.log
```

Verified: `680,529 -> 7,404 bytes, saved 98.9%, mode=auto steps=xz`, restored
byte-identically.

## Ideas I tested that did not help

| idea | result | why it failed |
|---|---|---|
| sort lines, store the permutation | 52.1% / 67.6% (worse than 59.2% / 79.1%) | the permutation costs more than the clustering saves |
| template the repeated profile URL (`profile=@<id>`) | +0.5 pts | gzip already stores the repeat as a ~10-byte back-reference |
| hoist the repeated UUID into a table | −0.2 pts | same reason |
| a per-report timestamp change | 9,497 → 9,493 B | no measurable effect |

So no custom mode is worth adding for this format — but switching the *container* (xz
instead of gzip) and compressing *many reports together* are both large, free wins.

## Recommendation

```
mode=auto                 # picks xz here, gzip/dedupe elsewhere — no decision needed
reversible only           # so the log can be read back
history.log + one encode  # do not compress each report on its own
```

Storage after this change, for 20 reports of 34 KB each:

```
before: 20 files x ~9.5 KB compressed  = 189,860 B
after : 1 history, auto (xz)           =   7,404 B      (-96.1%)
```
