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
| **`textpress.py`** | **YES** | Whole tool in one file: encode, decode, check, info, pack, unpack, modes, selftest. |
| `text_compressor.py` | no | The engine. `textpress.py` is generated from it; you never need it at runtime. |
| `index.html` + `app.js` + `style.css` | for the web page | Drag-and-drop UI. Needs all three together in one folder. |
| `standalone_version/encoder.py` | only if you want one-way files | Compress-only copy. No decoder in it at all. |
| `standalone_version/decoder.py` | pair it with the encoder | Restore-only copy. Cannot compress, and does not verify. |
| `worker/textpress-worker.js` | for Cloudflare | The same tool as a Worker, one file. `worker/README.md` has the deploy steps. |
| `HOW-DEDUPE-WORKS.md` | no | How the duplicate-reference format works, with a traced example. |
| `TEST-REPORT.md` | no | Test results. |
| `build_single.py` | no | Regenerates `textpress.py` after editing `text_compressor.py`. |

So there are two supported copies:

1. **`textpress.py` alone** — recommended. If you want the two tasks kept in physically
   separate files, `textpress.py encode` and `textpress.py decode` are already separate
   commands; nothing else needs to be on disk.
2. **`standalone_version/encoder.py` + `decoder.py`** — two files, each physically containing
   only its own half. Neither needs `text_compressor.py`. Use this when different people or
   machines genuinely must not hold both directions.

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

## Point it at a folder

```bash
python3 textpress.py pack   ~/notes      # compress every text file under it
python3 textpress.py unpack ~/notes      # put them all back
```

That is the whole thing. Details worth knowing:

| | what it does |
|---|---|
| prints | nothing on success; `-v` for per-file sizes and skips, `--json` for a summary |
| scope | walks subfolders too (`--no-recursive` to stop at the top level) |
| skips | `.git`, `.venv`, `node_modules`, dotfiles, symlinks, and by extension anything already compressed or binary (`.png`, `.zip`, `.pdf`, …) |
| also skips | files that are already TextPress output (checked by content, not just name), empty files, and anything that is not valid UTF-8 |
| originals | **never deleted**. You get `notes/a.txt` *and* `notes/a.txt.az` |
| each output | `notes/a.txt.az` plus `notes/a.txt.az.sha256` (the reference `unpack` checks against) |
| existing outputs | left alone unless you pass `--force` |
| safety | each file is decoded and compared before its output is written; a failure is reported as `BLOCK` and nothing is written |

```bash
python3 textpress.py pack ~/notes -v              # per-file sizes
python3 textpress.py pack ~/notes -n              # dry run: shows real sizes, writes nothing
python3 textpress.py pack ~/notes -m dedupe       # force one mode
python3 textpress.py pack ~/notes -s .tpz         # different suffix
python3 textpress.py pack ~/notes --include-hidden # include dotfiles too
python3 textpress.py pack ~/notes -q --json       # quiet, machine-readable summary
```

Exit codes: `0` all good · `1` some files failed (the rest still went through) · `3` at least one
file was blocked by verification. A failed or blocked file never stops the run — you get a
summary at the end either way.

`unpack` is the reverse, and it checks before writing:

```
[1/3] restored   33.2 KB  notes/log.txt.az -> notes/log.txt
[2/3] WARN  notes/plain.txt.az: no .sha256 sidecar — restored without verification
[3/3] BLOCK notes/bad.txt.az: sha256 mismatch, nothing written
# unpack: 2 files restored, 0 skipped, 0 failed, 1 blocked, 1 unverified
```

A `WARN` means that container had no sidecar, so there was nothing to compare against — the
file is still restored (it is your data), but a corrupted container in a mode without an
internal checksum could decode to wrong text without any way to notice.

## Day to day

```bash
python3 textpress.py encode big.txt          # -> big.txt.az   (says nothing)
python3 textpress.py decode big.txt.az       # -> big.txt      (says nothing)

python3 textpress.py pack   ~/notes          # -> a .az beside every text file
python3 textpress.py unpack ~/notes          # -> the originals back
```

Three rules the tool follows, everywhere:

1. **It writes a file.** No `-o` means "next to the input": `a.txt` → `a.txt.az`. Nothing
   is ever dumped into your terminal unless you ask with `-o -`.
2. **It never overwrites.** If `a.txt.az` is already there, it stops and says
   `error: a.txt.az exists — pass --force to overwrite`. Exit 1. Same for `decode`.
3. **It says nothing when it works.** Silence means success. `-v` brings back the size,
   mode and timing; errors and warnings always print.

```bash
python3 textpress.py encode big.txt -v       # 337,014 -> 6,623 bytes  saved 98.0%  ...
python3 textpress.py encode big.txt -o -     # the only way to get it on stdout
```

Asking what a file is, or whether it round-trips, writes nothing and always prints:

```bash
python3 textpress.py info  big.txt.az
python3 textpress.py check big.txt.az --against big.txt      # MATCH / MISMATCH
```

`textpress.py -h` has a worked example for every command, and so does
`textpress.py <command> -h`. A few you might not guess:

```bash
python3 textpress.py encode notes.txt -o n.out -m smart-clean --allow-lossy
python3 textpress.py pack ~/notes -n                     # dry run
python3 textpress.py pack ~/notes -v --json | jq .saved_percent
python3 textpress.py unpack ~/notes --remove-source --force
```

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
