# Which file do I copy?

## Short answer

**Copy `textpress.py`.** One file, no other file needed, no installs. Everything else is
optional or for the browser.

```bash
python3 textpress.py encode -i big.txt -o big.az       # compress
python3 textpress.py decode -i big.az -o back.txt      # restore
```

Tested by copying it alone to `/tmp` and running it against 8 MB files — works.

## What every file is

| file | copy it? | what it is |
|---|---|---|
| **`textpress.py`** | **YES** | Whole tool in one file: encode, decode, check, info, modes, selftest. |
| `encode.py` / `decode.py` | only if you want them split | Separate halves. **Both need `text_compressor.py` next to them.** |
| `codec.py` | optional | Split halves *plus* `batch` (whole folder) — also needs `text_compressor.py`. |
| `text_compressor.py` | needed by the three above | The engine. Each of them does `from text_compressor import MODES`. |
| `index.html` + `app.js` + `style.css` | for the web page | Drag-and-drop UI. Needs all three together in one folder. |
| `standalone_version/encoder.py` | only if you want one-way files | Compress-only copy. No decoder in it at all. |
| `standalone_version/decoder.py` | pair it with the encoder | Restore-only copy. Cannot compress, and does not verify. |
| `worker/textpress-worker.js` | for Cloudflare | The same tool as a Worker, one file. `worker/README.md` has the deploy steps. |
| `HOW-DEDUPE-WORKS.md` | no | How the duplicate-reference format works, with a traced example. |
| `TEST-REPORT.md` | no | Test results. |
| `build_single.py` | no | Regenerates `textpress.py` after editing `text_compressor.py`. |

So there are three supported copies:

1. **`textpress.py` alone** — recommended.
2. **`encode.py` + `decode.py` + `text_compressor.py`** — if you want the two tasks kept in
   physically separate files (e.g. different people run each step).
3. **`standalone_version/encoder.py` + `decoder.py`** — same split, but each file physically
   contains only its own half. Two files total, neither needs `text_compressor.py`.

For Cloudflare, copy the whole `worker/` folder (it is three small files).

## How AUTO works

`-m auto` (the default) tries a few round-trip-safe pipelines and keeps whichever produced
the fewest bytes. It never deletes anything, and decode works because the mode records the
recipe in the first line of the output:

```
AUTO1:dedupe,gzip
GZIP:H4sIA...
```

The header says: "undo gzip, then undo dedupe". That is the whole trick — decode reads the
header, applies the steps backwards, and verifies the SHA-256.

### What it tries, and in what order

| input | candidates run | why |
|---|---|---|
| any | `gzip` | always the baseline |
| text with repeated lines (sample says <90% unique) | `dedupe`, `dedupe → gzip` | one copy of each line + an id list |
| ≤256 KB | `rle`, `dictionary` | cheap there, and they can win on runs |
| ≤20 KB | `lz77` | O(n·window) — only affordable small |

**Not tried on large input:** `rle`, `dictionary`, `lz77`. They are structurally incapable of
beating gzip on text (they only win on `aaaa…` runs), and they cost seconds on megabytes.
Skipping them is what made encoding ~20× faster.

**Never tried:** `smart-clean`, `minify-code`, `minify-json`, `strip-html`, `abbreviate`,
`remove-filler`, `aggressive`. They are lossy or not byte-restorable, so AUTO would break its
own guarantee.

### The gzip level

- buffers ≤ 2 MB → level 9 (nearly free)
- larger → level 6 (level 9 costs 2.5× the time for ~0.6% size)
- a level-1 trial runs first to pick the winning pipeline, then the real level runs once

### Measured behaviour

| content | AUTO picks | saved |
|---|---|---|
| 8 MB, 137k unique lines | `gzip` | 36.5% |
| 8 MB, 25 unique lines | `dedupe → gzip` | 98.8% |
| 8 MB, 50% duplicated | `dedupe → gzip` | 90.3% |
| 4,000 lines of passwords, 60 unique | `dedupe → gzip` | 98.0% |
| 5,000 × `a` | `rle` | 99.6% |
| short prose / code | `lz77` or `gzip` | 50–90% |

## Everyday commands

```bash
# compress everything in a folder (verified, originals kept)
for f in *.txt; do python3 textpress.py encode -i "$f" -o "$f.az"; done

# restore
for f in *.az; do python3 textpress.py decode -i "$f" -o "${f%.az}"; done

# "did the output match the input?" without restoring anything
python3 textpress.py check -i big.az --against big.txt      # prints MATCH / MISMATCH

# what did AUTO actually use?
python3 textpress.py info -i big.az

# force one mode
python3 textpress.py encode -i big.txt -o big.az -m dedupe

# sanity check after copying the file somewhere new
python3 textpress.py selftest
```

Exit codes: `0` ok · `1` error · `2` usage · `3` verification mismatch. On a mismatch
nothing is written, so a failed run never leaves a bad file behind.
