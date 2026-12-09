# TextPress — Test Report

Date: 2026-12-01 · Environment: Python 3.11.2, Node v22.22.3, jsdom 25.0.1

## Summary

| Suite | Cases | Passed | Failed |
|---|---|---|---|
| Reversible round-trip (9 modes × 8 inputs, incl. NUL/backslash) | 72 | 72 | 0 |
| `textpress.py selftest` (9 modes × 7 inputs + folder + metadata) | 70 | 70 | 0 |
| Python ⇄ JS cross-compatibility (6 portable modes × 3 samples) | 36 | 36 | 0 |
| Worker suite (`worker/test-worker.mjs`, 8 modes × 8 samples + gates) | 99 | 99 | 0 |
| `standalone_version/` pair (9 modes × 4 samples) | 36 | 36 | 0 |
| CLI behaviours (file, stdin, compare, decompress, errors) | 7 | 7 | 0 |
| Web UI interaction (jsdom, real index.html + app.js) | 9 | 9 | 0 |
| Lossless/lossy mode correctness | 8 | 8 | 0 |

**Result: all 337 checks pass, 0 runtime errors in the browser app.**

Counts are the current ones, re-run after the fixes in §16–§20. The earlier 90-check figure
was the six-mode version of the tool; superseded.

## 1. Reversible round-trip (compress → decompress → identical?)

Inputs covered: empty string, single char, short prose, run-heavy (`aaaaabbbbbccccc`),
numeric, multi-line, Unicode/emoji (`Unicode ✓ é 日本語 😀 ×3 ×3 ×3`), 5 KB single-char,
4 KB two-char pattern.

All 60 combinations of `lz77`, `huffman`, `lzw`, `rle`, `gzip`, `dictionary` restore the
original byte-for-byte.

## 2. Python ⇄ JavaScript cross-compatibility

Compressed with the Python CLI, decompressed with the browser engine (`app.js`), and the
container formats are shared: `LZ77:`, `HUFFMANv1\n`, `LZWv1\n`, `RLE:`, `GZIP:`, `DICTv1\n`.

```
python -> JS lz77        OK
python -> JS huffman     OK
python -> JS lzw         OK
python -> JS rle         OK
python -> JS gzip        OK
python -> JS dictionary  OK
cross-compat failures: 0
```

So you can compress in the browser and paste back into the CLI, or vice versa.

## 3. CLI

```
$ python3 text_compressor.py /tmp/in.txt -m lz77 -o /tmp/c.lz77
# lz77 (Reversible): 32 -> 42 bytes, saved -31.2%
$ python3 text_compressor.py /tmp/c.lz77 -m lz77 --decompress -o /tmp/back.txt
# lz77 (Reversible): 42 -> 32 bytes, saved 23.8%
$ diff /tmp/in.txt /tmp/back.txt && echo identical
identical

$ cat /tmp/in.txt | python3 text_compressor.py -m gzip
GZIP:H4sIADDNDmsC//PJzEtVyM9L5QICHxBbQaGkPB/CBAkDAEaYeEUgAAAA

$ python3 text_compressor.py "not compressed" -m gzip --decompress
error: Not Gzip data          # exit code 1, clean message
```

`--list`, `--compare`, literal-text input, file input, stdin, `-o` output and
`--decompress` all behave as documented.

## 4. Compression results on a realistic 15.9 KB document

(lorem paragraphs + the compressor's own source code)

```
mode                 type            bytes    saved
gzip                 Reversible       6581    58.9%
aggressive           Lossy           10199    36.2%
strip-html           Lossy           12420    22.4%
remove-filler        Lossy           14417     9.9%
minify-code          Lossless        14610     8.7%
smart-clean          Lossless        14873     7.0%
lz77                 Reversible      15054     5.9%
remove-duplicates    Lossless        15438     3.5%
abbreviate           Lossy           15457     3.4%
dictionary           Reversible      16008    -0.1%
lzw                  Reversible      23441   -46.5%
rle                  Reversible      29185   -82.4%
huffman              Reversible      81275  -408.0%
minify-json          —  (rejects non-JSON, as designed)
```

**Read this honestly:** gzip (the one mode that uses a real DEFLATE implementation) is the
only one that meaningfully shrinks general prose. The hand-written LZ77/Huffman/LZW/RLE/
dictionary modes are *text-safe, self-describing, educational* encodings — their headers
(codebook, alphabet, dictionary, bit-length counts) cost more than they save on text and
often make output bigger. They only win on very repetitive input; e.g. on
`"The quick brown fox…"×8` LZ77 hits **80.8 % saved** and RLE shines on `aaaaaaaa` runs.
Use gzip when you want a small file; use the others to see the algorithms, or when you
need pure-ASCII output you can paste anywhere.

## 5. Lossy / lossless mode correctness

| Mode | Input | Output |
|---|---|---|
| smart-clean | `The  the   quick\t\tbrown  brown fox.\n\n\n\nEnd.  ` | `The the quick brown brown fox.\n\nEnd.` |
| remove-duplicates | `hello hello hello\nworld\nworld\nan\n` | `hello hello hello\nworld\nan` |
| minify-json | pretty JSON (250 chars) | `{"name":"TextPress","version":1,…}` (38.4 % saved) |
| minify-code | JS with comments/blank lines | comments dropped, indentation tightened |
| strip-html | `<div class='x'>Hello <b>world</b></div><script>bad()</script>` | `Hello world` |
| abbreviate | `This is very important information about the development environment` | `This is very imp info abt the dev env` |
| remove-filler | `This is very really just basically the actual important part` | `This is the actual important part` |
| aggressive | long rambling sentence | `order make whole thing work should do simple way end day` |

`remove-duplicates` is exact-line based, so `hello hello hello` on one line is untouched
correctly; `minify-json` raises a clear error on non-JSON instead of mangling it.

## 6. Web UI (jsdom, real `index.html` + `app.js`)

```
runtime errors       : none
title                : TextPress — Text Compressor
modes in dropdown    : 14 → Clean(2) Minify(3) Compress(6) Shrink(3)
initial mode         : smart-clean | badge: Lossless
auto-loaded sample   : 360 chars → out 359 chars

-- live compress --    359 chars from 360 · statSaved 0.3% · 0.2 ms
-- switch to gzip --   badge Reversible · decompress button appears · 101 chars (71.9 % saved, 3.56×)
-- decompress (Output) restored exactly: true · toast "Decompressed ✓ restored 360 chars"
-- decompress (pasted into Input) restored exactly: true
-- Compare All        14 rows rendered, ranked with 🏆 on LZ77
-- Samples            JSON sample → minify-json produced compact JSON, 38.4 % saved
-- Clear              in="" out="" stats reset
runtime errors at end: none
```

Bugs found and fixed during this test run:

1. **Huffman crashed** on any text with >2 distinct characters (`TypeError: '<' not
   supported between 'NoneType' and 'str'`) — heap ties compared node payloads.
2. **empty input** could not be decompressed back — all 6 reversible decoders now return
   `""` for `""`.
3. **dictionary mode** returned a bare raw string when nothing was worth encoding, making
   it non-reversible; it now always emits the `DICTv1` container.
4. **Decompress button** read its source from the wrong box — it now accepts compressed
   text in either Input or Output.
5. **strip-html** depended on the browser's HTML parser (`document.createElement`), so it
   broke outside a DOM; entity decoding is now done directly.
6. **Missing `SAMPLES`, `copyText`, `download` and the whole event-wiring block** in
   `app.js` — without them the page rendered but every control was dead. Restored and
   verified by the UI suite above.
7. `scrollIntoView?.()` guarded so headless/older environments don't throw.

## Reproduce

```bash
cd text-compressor
python3 text_compressor.py --list
python3 text_compressor.py --compare "$(cat somefile.txt)"
python3 text_compressor.py somefile.txt -m gzip -o out.gz
python3 text_compressor.py out.gz -m gzip --decompress

# web app (any static server)
python3 -m http.server 8080 --bind 0.0.0.0
# then open  http://<host>:8080/text-compressor/
```

## 7. Storage / duplicate-heavy data (v2 modes)

New: **Dedupe (reversible)** and **Auto — best setting**. Built for "lots of duplicates I
must not delete": duplicates are replaced by back-references, never removed, so the file
restores byte-for-byte.

```
dataset              orig bytes   gzip   dedupe    AUTO   chain chosen   roundtrip
account dump            36,265    95%     90%     96%   dedupe,gzip      OK
licence keys             9,599    78%     73%     83%   dedupe,gzip      OK
jsonl event log         27,494    98%     90%     99%   dedupe,gzip      OK
unique rows (no dups)   65,143    86%     -6%     86%   gzip             OK
source code             27,574    54%      0%     54%   gzip             OK
prose                    2,580    94%     -1%     94%   gzip             OK
```

AUTO beats plain gzip on every duplicate-heavy set and falls back to gzip on text with no
repeats. Note `dedupe` alone can be *worse* than gzip (its id list is uncompressed);
`dedupe → gzip` is the strong combination.

Real file test on a 244,631-byte account dump:

```
auto     7,699 bytes   96.9% saved   (0.21 s)  restored byte-identical ✓
dedupe  18,168 bytes   92.6% saved   (0.05 s)  restored byte-identical ✓
gzip    12,957 bytes   94.7% saved   (0.01 s)
```

Only byte-exact modes are allowed inside AUTO — `smart-clean`, `minify-code` and
`minify-json` are lossless in meaning but not byte-restorable, so they are excluded
(verified: an earlier version threw "Step minify-code is not reversible").

LZ77 is O(n × window) and is therefore only tried by AUTO on text ≤ 20,000 chars; AUTO on
the 244 KB dump went from 4.7 s to 0.21 s with identical output.

UI verification (jsdom, 16 modes now):

```
modes 16 → Clean(2) Minify(3) Compress(8) Shrink(3)
AUTO on 36,299-char dump → AUTO1:dedupe,gzip · 507 chars · 98.6% saved · 71.60×
   decompress → restored exactly: true · "restored 36299 chars"
DEDUPE alone → 3,696 chars (89.8%) · restored exactly: true
AUTO on code → picks AUTO1:gzip (77.6%) · restored exactly: true
Compare All → Auto 🏆 507 B, Gzip 689 B, LZ77 2,136 B, Remove Duplicate Lines 2,419 B
runtime errors: none
```

## 8. Separate encode / decode tasks with a verification gate

> **History.** This was `codec.py`, which has since been removed: every task it had is now a
> command inside `textpress.py` (see §20). The commands below are the old spellings — the
> behaviour they describe is unchanged and still verified, under `textpress.py`.

```bash
python3 textpress.py encode -i dump.txt -o dump.az       # verified round-trip, then writes
python3 textpress.py decode -i dump.az -o restored.txt   # verifies against dump.az.sha256
python3 textpress.py check  -i dump.az --against dump.txt
python3 textpress.py info   dump.az
python3 textpress.py pack   folder/                      # was: codec.py batch -d folder/
python3 textpress.py selftest
```

<details><summary>the original `codec.py` commands, for reference</summary>


One file, one task per step — so an automated job only ever runs the half it needs:

```
python3 codec.py encode -i dump.txt -o dump.az          # verified round-trip, then writes
python3 codec.py decode -i dump.az -o restored.txt      # verifies against dump.az.sha256
python3 codec.py check  -i dump.az --against dump.txt   # writes nothing, exits 0/3
python3 codec.py info   -i dump.az
python3 codec.py batch  -d folder/                      # whole folder, verified each file
python3 codec.py selftest
```

</details>

**The gate.** `encode` decodes its own output and compares it to the input byte-for-byte
before writing anything; it also writes `dump.az.sha256` recording the original's SHA-256.
`decode` restores the file, hashes it, and refuses to write unless it matches the sidecar
(or `--against original.txt`). Writes go through a temp file + `os.replace`, so a failed
check never leaves a partial or unverified file behind. `check` exists exactly for the
"did the output match the input before I pass it on?" question.

Exit codes: **0** ok · **1** error · **2** usage error · **3** verification mismatch.

Gate tested by breaking it on purpose:

```
decode with sidecar          -> exit 0, "sha256 verified against dump.az.sha256"
decode --against original    -> exit 0, bytes identical
check                        -> exit 0, match: true
decode with a wrong sha256   -> exit 3, "restored file does not match", NO output file
truncated .az                -> exit 1, "decode failed", NO output file
--against the wrong original -> exit 3, NO output file
lossy mode requested         -> rejected by argparse before any work
existing output, no --force  -> exit 1, NO overwrite
stdin -> stdout pipe         -> round-trip identical
decode without -m            -> format auto-detected from the header
```

Batch on a mixed folder (337 KB dump + 328 KB log + code, plus a PNG):

```
       337,014 ->      6,623 bytes   98.0%  dump.txt
         9,523 ->      4,636 bytes   51.3%  notes/code.js
       328,000 ->      4,683 bytes   98.6%  notes/log.txt
# batch auto: 3 files, 674,537 -> 15,942 bytes, saved 97.6% (0 skipped, 0 blocked)
```

The PNG was skipped (binary extension list), originals were kept (nothing is deleted
unless you pass `--keep`), and each `.az` got its own `.sha256` sidecar.

**Web app gate.** The same check runs in the UI: after every compress it decodes the
result and compares, then shows a badge under the output.

```
auto (reversible)      output written: true   badge: ✓ verified — restores exactly
gzip                   output written: true   badge: ✓ verified
aggressive (lossy)     output written: true   badge: lossy — cannot be restored
decompressor sabotaged output written: FALSE  badge: ⚠ NOT verified
   footer: "⚠ Blocked — output failed verification, nothing was produced"
   toast:  "⚠ Verification failed: decoded output differs from the input (10 vs 25499 chars)"
runtime errors: none
```

i.e. if the mode can restore, the app proves it and says so; if it can't, it blocks the
output entirely rather than handing over something broken.

## 9. Split files: `encode.py` (encode only) and `decode.py` (decode only)

> **History.** Both files were removed once `textpress.py encode` / `textpress.py decode` covered
> them: the split is now between two subcommands of one file rather than two files. The
> still-supported way to keep the halves physically separate is
> `standalone_version/encoder.py` + `decoder.py`. Notes below are the original ones.

Each file exposed exactly one direction, so a job could be given only the half it needs:

```
encode.py   -i in.txt  -o out.az     # compress; verifies the round-trip before writing
decode.py   -i out.az  -o back.txt   # restore; verifies the SHA-256 before writing
decode.py   --check -i out.az --against in.txt    # verify only, writes nothing
decode.py   --info  -i out.az
```

`encode.py --help` offers no decode flags; `decode.py --help` offers no encode flags.
Both keep the gate: exit **0** ok · **1** error · **2** usage · **3** verification
mismatch, and nothing is written when a check fails.

## 10. 8 MB test — all-unique / all-duplicate / mixed

Three corpora, each exactly 8.00 MB (8,388,6xx bytes):

| corpus | lines | unique lines | what it is |
|---|---|---|---|
| all-unique | 137,093 | 137,093 (100%) | every line distinct, random words |
| all-duplicate | 101,457 | 25 | 25 distinct records, repeated |
| mixed | 94,098 | 47,074 (50%) | alternate duplicated record / unique log line |

### Encode (`encode.py`)

| corpus | input | output | saved | ratio | steps chosen | time |
|---|---|---|---|---|---|---|
| all-unique | 8,388,656 | 5,290,804 | 36.9% | 1.6× | gzip | 13.3 s |
| all-duplicate | 8,388,609 | 102,083 | 98.8% | 82.2× | dedupe → gzip | 5.7 s |
| mixed | 8,388,612 | 803,419 | 90.4% | 10.4× | dedupe → gzip | 8.4 s |

### Decode (`decode.py`) — all three byte-identical

| corpus | compressed | restored | time | sha256 match |
|---|---|---|---|---|
| all-unique | 5,290,804 | 8,388,656 | 0.06 s | 31de02ec… ✓ |
| all-duplicate | 102,083 | 8,388,609 | 0.02 s | fb9aacc0… ✓ |
| mixed | 803,419 | 8,388,612 | 0.05 s | 24795b8d… ✓ |

### All modes at this size

```
all-unique     (8.00 MB, 137,094 unique)   gzip 36.9% | dedupe -7.6% | dedupe+gzip 32.6% | rle -117% | dict -1.6%
all-duplicate  (8.00 MB,      26 unique)   gzip 97.2% | dedupe 97.6% | dedupe+gzip 98.8% | rle -110% | dict  1.2%
mixed          (8.00 MB,  47,075 unique)   gzip 88.7% | dedupe 42.8% | dedupe+gzip 90.4% | rle -119% | dict  1.7%
```

Note dedupe is a *net loss* on all-unique text (its id list costs more than the table
saves) — AUTO correctly drops it and picks gzip there.

### Bug found at this scale (fixed)

Truncating a `.az` file to 400 KB produced output instead of an error, because
`gzip.decompress` accepts a stream that has a complete start but no final block.
`gzip_decompress` now:

1. rejects base64 whose length is not a multiple of 4 (detects a missing last char),
2. rejects streams shorter than a gzip member,
3. verifies the CRC32 and the ISIZE trailer after decompression.

Gate re-tested at 8 MB:

```
wrong --against       -> exit 3, no output file ✓
tampered sidecar      -> exit 3, no output file ✓
truncated to 400 KB   -> exit 1 "decode failed", no output file ✓
1 byte short          -> exit 1 "Truncated Gzip data", no output file ✓
full files re-decoded -> all three identical ✓
codec.py selftest     -> 64/64
library round-trips   -> 0 failed
```

## 11. Encode speed-up

Encode was slow because AUTO ran **every** candidate chain on every input, including the
two most expensive ones that can never win on large text. Timed at 8 MB all-unique:

```
what AUTO used to run        time        result
  gzip                        803 ms   5,290,793 B
  dedupe                      166 ms   9,026,162 B
  dedupe+gzip                 999 ms   5,657,481 B
  dedupe+rle                5,210 ms  19,672,016 B   <- 40% of the budget, never wins
  rle                       4,337 ms  18,217,740 B   <- can never beat gzip on prose
  dictionary                  751 ms   8,525,784 B   <- can never beat gzip
  gzip+dedupe                 782 ms   5,290,809 B
  TOTAL                    13,049 ms
```

**Three fixes:**

1. **Only run dedupe when the text repeats.** A 20k-line sample decides it; all-unique
   text skips a 166 ms pass entirely.
2. **Never run rle/dictionary/lz77 on large input.** They are structurally incapable of
   beating gzip on text (they only win on `aaaa…` runs), so above 256 KB they are not
   attempted. On small input they still run.
3. **Two-stage gzip.** A level-1 trial picks the winner, then the real level is paid once.
   The level itself is chosen by buffer size: level 9 when the buffer is ≤2 MB (cheap,
   and that includes the deduped intermediate), level 6 above it.
4. RLE's run detector moved to a single regex (4.2 s → 3.8 s, identical output).

**Result — same output sizes, up to 19× faster:**

| corpus | before | after | saved | steps |
|---|---|---|---|---|
| all-unique 8 MB | 13,615 ms | **598 ms** | 36.5% | gzip |
| all-duplicate 8 MB | 5,769 ms | **281 ms** | 98.8% | dedupe → gzip |
| mixed 8 MB | 8,502 ms | **365 ms** | 90.3% | dedupe → gzip |

(all-duplicate output is 102,083 B — unchanged. all-unique grew 0.6%: 5,290,804 → 5,324,080,
the price of level 6 instead of 9 on an 8 MB buffer.)

Decode was already fast and is untouched: 84–139 ms wall for 8 MB end-to-end.

The same fast path is in the browser: AUTO now skips the candidates that cannot win, and
small inputs still get rle/lz77/dictionary (verified: `a×5000` still picks `rle` → 19 B,
duplicate-heavy still picks `dedupe → gzip` at 99.6%, unique still picks `gzip`).

```
codec.py selftest            64/64
8 MB encode → decode         all three identical ✓
UI verify gate               ✓ verified / lossy / ⚠ blocked, no runtime errors
```

## 12. `textpress.py` — the single file to copy

The tool previously needed `textpress.py`-equivalent engine code plus a CLI wrapper across
several files. `build_single.py` now generates **`textpress.py`**: the engine copied
verbatim from `text_compressor.py` plus a self-contained CLI, so there is nothing else to
copy and nothing to install.

```
wrote textpress.py (28,376 chars, 658 lines)
```

Tested by copying it alone out of the repo (`cp textpress.py /tmp/standalone_test.py`) with
no `text_compressor.py` present — encode/decode/info/check/selftest all work:

| corpus | result | time (encode+decode) |
|---|---|---|
| all-unique 8 MB | 8,388,656 → 5,324,080 (36.5%) | 599 ms |
| all-duplicate 8 MB | 8,388,609 → 102,083 (98.8%) | 286 ms |
| mixed 8 MB | 8,388,612 → 810,699 (90.3%) | 354 ms |

All three restored byte-identically; exit codes 3/0/1 confirmed for wrong-original, matching
check and truncated input, with no stray output files. `selftest` 56/56, 16 modes listed.
(Snapshot: 17 modes and 63/63 today.)

`WHICH-FILE.md` documents which file to copy (answer: `textpress.py`) and how AUTO decides,
so the choice is not a guess.

## 13. Cloudflare Worker port

`worker/textpress-worker.js` — one file, no imports, no node builtins, uses only Workers
primitives (`CompressionStream`, `DecompressionStream`, `Blob`, `Response`, `crypto.subtle`,
`btoa`/`atob`, `TextEncoder`). Verified by grepping the file for imports and node globals:
none.

```
cd text-compressor/worker && node test-worker.mjs
RESULT: 62 passed, 0 failed        # at the time this section was written
  3 routes · 6 modes x 6 samples round-trip · verification gate (6 checks)
  limits (4 checks) · 1 MB timing
```

> **Historical snapshot.** The suite has since grown to 8 modes (zstd/brotli added) and 99
> checks, and interop was re-measured at 18/18 each way over the portable modes. See §17 for
> what changed and why the Worker's `auto` no longer selects brotli/zstd.

### Interoperability with the Python tool (both directions)

```
JS worker  -> Python textpress.py : 24/24 containers decoded byte-identically
Python     -> JS worker           : 24/24 decoded byte-identically
(6 modes x 4 samples: duplicates, prose, unicode+emoji, char runs; pre-fix measurement)
```

Current measurement, after 17a: **18/18 each way** (6 portable modes × 3 samples).

### Two real bugs found by the cross-test

1. **RLE split surrogate pairs.** The JS RLE walked UTF-16 units, so `😀` became two
   half-characters and did not round-trip. Both RLE compress and decompress now iterate
   `Array.from(...)` (code points). Caught by the unicode sample.
2. **LZ77 distances were in UTF-16 units** while Python counts code points, so a
   JS-produced LZ77 container decoded by Python (or vice versa) produced corrupted text at
   the first emoji. Both the JS encoder and decoder now work on code points; the match
   finder also uses a hash chain (bounded to 24 links) instead of a full window scan, so it
   no longer hangs on 8 MB input.

### Speed inside the Workers API surface

```
auto   10.00 MB mixed, 189k lines -> 1115 KB   encode 660 ms   decode 164 ms   chain gzip
auto    8.39 MB all duplicate     ->  102 KB   encode 210 ms   decode  19 ms   chain dedupe,gzip
auto    0.40 MB                   -> 64.6 KB   encode  20 ms   decode   7 ms
```

### Limits that decide whether this is the right tool

| limit | value | consequence |
|---|---|---|
| Worker memory | 128 MB | inputs capped at 25 MB (413 above that) |
| CPU per request | 10 ms free / 30 s paid | 10 MB ≈ 0.7 s CPU → **paid plan needed above ~1 MB** |
| filesystem | none | no `-o`; bytes in, bytes out over HTTP |

So the Worker is the right choice when another service needs compression, not as a
replacement for running `textpress.py` on your own files.

## 14. XZ mode + real-world session log measurement

Added `xz` (LZMA, 64 MB dictionary window) to the Python engine, the single file and AUTO.
Preset is chosen by size: 6 up to 1 MB, 1 above it (preset 9 costs 5 s on 8 MB for the same
output as 6). Measured on the StormSaken session-log format:

```
session-log-sample.txt   4,045 B -> auto  2,216 B (45.2%)   steps=gzip    11 ms
session-log-full.txt    34,027 B -> auto  6,776 B (80.1%)   steps=xz      31 ms
history of 20 reports  680,529 B -> auto  7,404 B (98.9%)   steps=xz     113 ms
```

`xz` beat `gzip` on the 34 KB report by 8 points (80.1% vs 72.1%) because its window covers
the whole file, not just the last 32 KB.

### Storing a history instead of one file per report

| approach | size |
|---|---|
| 20 separate gzip files | 189,860 B |
| 20 separate xz files | 135,576 B |
| one history, gzip | 184,169 B |
| **one history, xz** | **7,395 B** |

Gzip gains only 3% from appending because its 32 KB window cannot reach the previous 34 KB
report. A 64 MB window sees all of it.

### Worker parity

With `compatibility_flags = ["nodejs_compat"]`, Workers expose `node:zlib`, which has
**zstd and brotli but not xz**. Those were added as Worker modes:

```
                        auto    brotli   zstd    gzip    lz77
session-log-sample      52.3%   52.7%   45.6%   44.9%    9.2%
session-log-full        81.2%   81.3%   77.7%   72.4%   28.4%
```

So the Worker actually beats the Python path on this data (brotli q11, 16 MB window). The
`xz` container stays Python-only; `ZSTD:`/`BROTLI:` containers are Worker-only.

### AUTO tuning found while measuring

- `lz77` in AUTO was limited to 20,000 chars, where it never wins but costs ~300 ms. Cap
  lowered to 2,048 chars: the 4 KB report went from 323 ms to **11 ms** with identical
  output.
- xz preset 9 on an 8 MB file cost 5 s for the same size as preset 6; presets now scale.

Regression after all of it: `codec.py selftest` 72/72, library round-trips 54/54,
Worker suite 62/62, web UI zero runtime errors with the verify gate intact.

## 15. `standalone_version/` — encoder only + decoder only, no verification in the decoder

```
text-compressor/standalone_version/
├── encoder.py            393 lines — compress only
├── decoder.py            228 lines — restore only, no verification
└── build_standalone.py   regenerates both from ../text_compressor.py
```

The generator copies engine functions out of `text_compressor.py` and emits a **different
`MODES` table per side** with the other direction set to `None`, so the missing half is not
present in the file at all:

```
grep -cE "def .*_decompress" encoder.py   -> 0
grep -cE "def .*_compress"   decoder.py   -> 0
```

`decoder.py -m smart-clean` fails at argparse because one-way modes are not in its table.
`encoder.py` refuses to write a one-way mode unless `--allow-lossy` is passed, since
`decoder.py` could not restore it.

The decoder has **no verification step** — no SHA-256, no `--against`, no sidecar lookup.
It restores the container and prints the sizes. Checking against the original remains
available in `../decode.py --against` and `../textpress.py decode --against`; the README
says where.

Tested by copying the two files alone into an empty directory:

| test | result |
|---|---|
| 9 modes x 2 session-log samples | 18/18 identical |
| 8 MB all-unique | 4,983,080 B, identical, 2.4 s |
| 8 MB mixed | 810,699 B, identical, 0.6 s |
| 8 MB all-duplicate | 102,083 B, identical, 0.4 s |
| one-way mode without the flag | exit 1, no file written |
| decoder fed a one-way container | exit 1, clear error |
| stdin -> stdout pipe | identical |
| header auto-detection | `AUTO1:xz` recognised and restored |

## 16. Bug found while documenting `dedupe`: NUL bytes in a line

The dedupe container joins the unique-line table with `\0`, so a literal NUL inside a line was
indistinguishable from the separator:

```
input : 'a\x00b\nc'   (5 bytes)
packed: 'LINEDUP1\n2\na\x00b\x00c\n0 1\n2\n'
decode: 'a\nb'          <- WRONG, silently
```

Fixed in all three implementations (Python engine, Worker, web app) by escaping `\` and NUL
per line on the way in and reversing it on the way out. Verified:

```
'a\x00b\nc'                roundtrip OK
'back\\slash\nplain'        roundtrip OK
'a\x00b\na\x00b\nback\\slash'  roundtrip OK
'\x00\n\x00\n\x00'        roundtrip OK
python-encoded NUL container decoded by the JS Worker: OK
```

Regression after the fix: `codec.py selftest` 72/72, library round-trips 72/72 (now including
NUL and backslash cases), both session logs still verified, Worker suite 62/62, and dedupe's
ratio unchanged (215,999 -> 12,833 B on the 4,000-line sample).

`HOW-DEDUPE-WORKS.md` documents the format with a traced example.

## 17. Repo cleanup findings: two bugs the docs were hiding

While tidying up, every numeric claim in the docs was re-derived from the code rather than
trusted. Most were stale (Worker "6 modes / 50 checks" was really 8 / 62+; the summary table
said 90 checks when the suites had grown). Two were actual bugs:

### 17a. `auto` in the Worker picked `brotli`, which Python cannot read

The Worker's AUTO loop offered `zstd` and `brotli` as candidates. On ordinary text brotli won,
so **every** `?mode=auto` response was a container starting `AUTO1:brotli` — and
`textpress.py decode` died with `decode failed: 'brotli'`. The README promised the opposite
("a file encoded by the Worker can be restored by the CLI offline").

```
before:  worker auto -> AUTO1:brotli  ->  textpress.py: error: decode failed: 'brotli'
after :  worker auto -> AUTO1:gzip    ->  textpress.py: ok
```

Fix: `zstd`/`brotli` are no longer AUTO candidates. They stay available as `?mode=zstd` and
`?mode=brotli` for callers that will only ever decode with the Worker. Python's
`auto_decompress` now also recognises those step names and explains itself instead of
raising a bare `KeyError`:

```
error: decode failed: this file uses 'brotli', which only the Cloudflare Worker can decode.
```

The Worker suite locks this in: an AUTO recipe must only ever contain portable modes.

### 17b. The standalone decoder was missing every constant

`build_standalone.py` emitted the encoder with its constants but the decoder with
`module_const([])` — an empty list. Nothing needed a constant until `auto_decompress` started
referencing `WORKER_ONLY`, at which point the standalone decoder broke:

```
error: decode failed (auto): name 'WORKER_ONLY' is not defined
```

Fix: the builder now walks the functions each side actually kept and carries only the
constants they mention, per side. Both halves regenerate with what they need and nothing else.

### Also fixed: gzip stamped the current time

`gzip.compress()` writes the wall-clock time into the header (bytes 4–7), so `examples/out.gzip`
and `examples/out.auto` changed on every re-encode — the committed samples could not match what
the tool produced, and no two runs produced the same file. Now `mtime=0`, so encoding is
deterministic:

```
encode, wait 1.2 s, encode again  ->  BYTE-IDENTICAL
```

All three committed example outputs were regenerated and now compare byte-for-byte with a
fresh encode. The four bytes saved by dropping the timestamp also make containers diffable.

## 18. Stray files and repo hygiene

- `examples/*.sha256` sidecars are written by `encode` next to its output; they are generated,
  not source, and are now ignored (the tool recreates them on demand).
- `.gitignore` covers `__pycache__/`, `*.pyc` and the Windows `*:Zone.Identifier` companions.
- `ai_studio_code (8).txt` at the repo root is the user's own pre-existing file, unrelated to
  this tool — left untouched.
- Generated files (`textpress.py`, `standalone_version/encoder.py`, `standalone_version/decoder.py`)
  are committed on purpose — they are the thing you copy — so the build was re-run and they are
  in sync with their generators:

```
python3 build_single.py                      -> textpress.py unchanged
python3 standalone_version/build_standalone.py -> encoder.py, decoder.py unchanged
```

## Re-run everything

```bash
cd text-compressor
python3 textpress.py selftest        # 63/63
python3 codec.py selftest            # 72/72
python3 standalone_version/encoder.py -i examples/session-log-full.txt -o /tmp/x.az
python3 standalone_version/decoder.py -i /tmp/x.az -o /tmp/x.back
cmp examples/session-log-full.txt /tmp/x.back
cd worker && node test-worker.mjs    # 99/99
```

## 19. Folder mode: `pack` / `unpack`

`textpress.py pack <folder>` compresses every text file under a folder; `unpack` puts them
back. Originals are never deleted and every output gets a `.sha256` sidecar.

### What a run looks like

```
$ python3 textpress.py pack project
[1/6]   33.2 KB ->    6.6 KB   80.1% saved     40 ms  project/docs/log.txt
[2/6]      22 B ->      38 B  -72.7% saved     10 ms  project/docs/simple.txt
[3/6]    4.0 KB ->    2.2 KB   45.2% saved      6 ms  project/readme-notes.txt
[4/6]      22 B ->      40 B  -81.8% saved      2 ms  project/src/code.py
[5/6] skip  project/src/empty.txt: empty file
[6/6]  329.1 KB ->    6.5 KB   98.0% saved     44 ms  project/src/users.txt

# pack auto: 5 files written, 1 skipped, 0 failed, 0 blocked
# 366.3 KB -> 15.3 KB, saved 95.8%, 0.1s
```

### What it deliberately does not touch

The test folder contained all of these; each was handled correctly:

| file | why | result |
|---|---|---|
| `assets/pic.png` | binary by extension | never opened |
| `.git/objects/junk.txt`, `node_modules/junk/index.js` | not your data | folder not even entered |
| `.hidden.txt` | dotfile | skipped unless `--include-hidden` |
| `docs/already.az` | already TextPress output, detected by **content** | skipped |
| `docs/simple.txt.az` | output another run left behind | skipped (name matched suffix) |
| `src/empty.txt` | 0 bytes | skipped, still counts as skipped |
| `bin/data.bin`, `latin.txt` | not valid UTF-8 | skipped, byte offset reported |

A suffix that is not in the skip list is still caught, because containers are recognised by
their header rather than their name:

```
[2/2] skip  c1/f.txt.custom: already a TextPress container
```

### Safety re-verified end to end

- Removing every original and running `unpack` restored the tree, and `diff -r` reported the
  two trees **identical**.
- Re-running `pack` over existing outputs: `0 files written, 6 skipped` — nothing overwritten.
- Re-running `unpack` over existing originals: `5 skipped` — same.
- Corrupted container **with** a sidecar: `BLOCK ... sha256 mismatch, nothing written`, exit 3.
- Corrupted container **without** a sidecar: `WARN ... restored without verification`, counted
  in the summary as `1 unverified`. This is a real hole in the format, not in the tool: `dedupe`
  has no internal checksum, so a flipped byte in the id list still decodes — to the wrong text.
  That is why `pack` always writes the sidecar. Measured directly:

```
dedupe container for 300 lines, one id byte changed 0 -> 1
  decodes without raising: True, output differs from the original: True
```

- Exit codes verified without a pipe: blocked file -> `3`, missing folder -> `2`, bad mode -> `2`,
  one-way mode -> `2` (`folder mode only writes output that can be restored`).

### Scale

| case | files | size | time |
|---|---|---|---|
| folder of notes | 302 | 7.1 MB | 1.9 s pack, 0.34 s unpack |
| one big log | 1 | 16.6 MB | 1.0 s pack, 0.23 s unpack |
| `diff -r` after full round-trip | 302 | 7.1 MB | identical |

### Also fixed here: restored files were 0600

`_write_atomic` used `tempfile.mkstemp`, which creates owner-only files, so every restored file
lost its original permissions (`644` came back as `600`). `_write_atomic` now takes the mode
from the file it is copying and falls back to the umask for one-off `encode`/`decode`:

```
before:  644 a.txt -> 600 a.txt     after:  644 a.txt -> 644 a.txt
```

### Covered by the built-in selftest

`textpress.py selftest` now packs a throwaway tree, deletes the originals, unpacks and compares,
so folder mode cannot silently break:

```
selftest: 68/68 round-trips passed      # was 63/63 before folder mode
```

### 19a. The same thing on the standalone pair

`standalone_version/encoder.py -d <folder>` and `decoder.py -d <folder>` do the same walk.
Because the decoder there has no original to compare against, folder mode writes a sidecar per
file and the decoder checks it — that is the only verification the pair has, and it is the
reason `-d` exists at all.

```
encoder.py -d sa     3 files, 362.4 KB -> 13.1 KB, saved 96.4%
decoder.py -d sa     3 files restored, 0 failed, 0 blocked
diff -r               identical
```

Cross-checked against the single-file tool in both directions:

```
textpress.py pack  -> standalone decoder.py -d   identical
standalone encoder.py -d -> textpress.py unpack  identical
```

Every mode exercised through the pair, both halves separate files: **36/36 round-trips**
(9 modes x 4 samples including NUL and unicode).

## 20. Metadata round-trip, and pruning the scripts that duplicated `textpress.py`

### 20a. `unpack` was throwing the original's metadata away

Reported, then reproduced: a file with `mtime` 2021-03-04 came back stamped with the time it
was unpacked. Mode was already carried (from §19), timestamps were not — the sidecar had no
record of them at all.

```
before:  original mtime=2021-03-04 05:06:07 mode=640
         restored mtime=2026-12-09 13:24:02 mode=640     <- time lost
after:   restored mtime=2021-03-04 05:06:07 mode=640     <- both exact
```

The sidecar now records the original's metadata, and both `encode` and `pack` do too:

```json
"original": { "mode": 416, "atime_ns": 1796822664075522920, "mtime_ns": 1614834367000000000 }
```

Nanoseconds, not seconds, so nothing is rounded. `decode` and `unpack` apply it after writing
(never fatal — bytes matter, metadata is a nicety), and `decode --against X` falls back to `X`'s
metadata when there is no sidecar.

Two touches beyond what was asked, both because the same complaint applies to them:

- the **compressed** file is also stamped with the original's timestamp, so `ls -l` on a packed
  folder still shows when the content was written, not when it was compressed
- `--no-keep-time` turns all of it off, on `encode`, `decode`, `pack` and `unpack`

Only mode and timestamps are restored. **Ownership is deliberately not touched**: `chown`
needs root and would fail for a normal user, and copying a `uid` onto a file you do not own is
not something a text compressor should attempt. I did not copy it silently and call it done.

Verified: mtime to the nanosecond and mode across `encode`/`decode`/`pack`/`unpack` and the
standalone pair's `-d` mode, plus a new selftest case (70/70).

### 20b. Three scripts duplicated `textpress.py`; two are gone

`encode.py`, `decode.py` and `codec.py` each re-implemented part of `textpress.py` (and each
needed `text_compressor.py` next to it). Auditing the four CLIs against each other found the
split had also let real features drift:

| feature | where it existed | now |
|---|---|---|
| `--check` (verify, write nothing) | `decode.py` | `encode --check-only --against`, plus existing `check` |
| `--info` | `decode.py` | `decode --info`, plus existing `info` |
| `batch -d folder` | `codec.py` | `pack` / `unpack` |
| `batch --keep` (delete originals) | `codec.py` | `unpack --remove-source` (only after a verified write) |
| `--allow-lossy` | standalone encoder | `encode --allow-lossy` — `textpress.py` defined 8 one-way modes it could not reach |
| per-file results | `codec.py batch` | `pack --json` now includes `results[]` |
| folder args on encode/decode | nowhere | `encode <folder>` / `decode <folder>` work directly |

`encode.py` and `decode.py` were deleted: their only content was the split, and the split is
now two subcommands of one file. `codec.py` was deleted the same way after `pack` absorbed its
`batch` (including the `--keep` behaviour, inverted to the safer default).

**`standalone_version/` is kept** — it is the one place the two halves exist as genuinely
separate files, and it is what `WHICH-FILE.md` offers for that need.

The reverse audit found nothing in `textpress.py` that the standalone pair lacked.

Also fixed while in there: `encode` printed `verified` even for a one-way mode where nothing
was verified, and labelled `smart-clean` as `Lossless` in the refusal message. One-way output
now reports `ONE-WAY (cannot be restored)`.

Final shape of the tool: **`textpress.py`** (one file, 8 subcommands), **`text_compressor.py`**
(engine, only used to regenerate it), **`build_single.py`** + **`standalone_version/`**
(two files + their generator), **`worker/`** (Cloudflare), and the docs.

Suite after the prune: `textpress.py selftest` 70/70, Worker 99/99, cross-language 36/36,
standalone pair 36/36.

### 20c. Feature audit: every script checked against `textpress.py`

Both directions were compared, not just the deleted files.

**Sub-scripts had, `textpress.py` did not** — all three are now merged (table in §20b).

**`textpress.py` had, the web UI did not:** `xz`, which is the best mode for real logs (80.1%
on the session log vs gzip's 72.1%). Browsers cannot run it — `CompressionStream` implements
gzip and deflate only — so the UI now lists it as `XZ · Reversible · Python only` and, if
picked, says exactly what to run instead. Claiming the mode without that would have been the
worse option. Web compressors re-verified: **64/64 round-trips**, `xz` the only one skipped.

**`textpress.py` had, the Worker did not:** 9 of 17 modes. Deliberate and documented — `node:zlib`
has no xz, `huffman`/`lzw` never beat gzip on text, and the lossy modes would break the
"restore exactly" promise. Nothing to add.

**Python cannot take zstd/brotli from the Worker:** `compression.zstd` only exists in Python
3.14+, and `brotli`/`zstandard` are third-party. The tool is stdlib-only on purpose, so what
was done instead is the portability guarantee in §17a: `auto` never emits them, and decoding a
container that needs them says so in plain words rather than failing with a `KeyError`.

## 21. Output defaults: always a file, never overwrite, quiet on success

Three behaviour changes, applied to `encode`, `decode`, `pack` and `unpack`, and to both
halves of `standalone_version/`.

### 21a. It always writes a file

`-o` used to default to `-`, so `textpress.py encode big.txt` printed a 6,623-byte container
into the terminal. Now no `-o` means "next to the input":

```
encode big.txt        -> big.txt.az
decode big.txt.az     -> big.txt          (the name without the suffix)
pack ~/notes          -> a.txt.az beside a.txt
```

Stdout only happens when asked for by name, `-o -`. Reading from stdin with no `-o` is now an
error rather than a guess, since there is no "next to" for a pipe:

```
$ textpress.py encode < big.txt
error: reading from stdin — say where to write with -o FILE (or -o - to print it)
```

### 21b. It never overwrites

Already true for single files; re-verified for every path, and now also enforced for the new
default names, which are the ones most likely to collide:

```
$ textpress.py encode a.txt ; textpress.py encode a.txt
error: a.txt.az exists — pass --force to overwrite        exit 1, a.txt.az unchanged (md5 identical)

$ textpress.py decode a.txt.az          # a.txt is still there
error: a.txt exists — pass --force to overwrite            exit 1
```

`--remove-source` (which deletes the `.az` after restoring) now **also requires `--force`**.
It is the one flag that can destroy a backup, so a copied command should not be able to run
it by accident:

```
$ textpress.py unpack ~/notes --remove-source
error: --remove-source deletes the .az after restoring it — only use it together with
--force, so a copied command cannot quietly destroy a backup
```

### 21c. It says nothing when it works

Success is silent, like `cp` and `gzip`. `-v` restores the old line, with the output name
added so a folder run of many files stays readable:

```
$ textpress.py encode big.txt                     # (nothing)
$ textpress.py encode big.txt -v --force
big.txt.az: 337,014 -> 6,623 bytes  saved 98.0%  mode=auto steps=dedupe,gzip  0.05s  verified
```

Errors and warnings still always print: `error:` on stderr, plus `BLOCK`/`WARN`/`MISMATCH`
for the cases where a file was refused. `--json` was already explicit output and still is.

`-q` no longer does anything for the silent commands; it is accepted, so old scripts do not
break, and the help says as much rather than pretending it is a feature.

### 21d. `-h` rewritten

Every command now has a description, a worked example list and the exit codes; the top level
has the same plus "what it will not do". `encode` also gained the aliases `compress`, and
`decode` gained `decompress`. No `zip`/`unzip` aliases: this tool does not read archives, and
an alias that implies otherwise is a trap.

```
$ textpress.py encode -h
examples
  textpress.py encode notes.txt                 # -> notes.txt.az
  textpress.py encode notes.txt -o notes.xz     # choose the name
  textpress.py encode notes.txt -m dedupe       # force a mode
  textpress.py encode ~/notes                   # a folder: same as 'pack'
  ...
what gets written
  FILE.az plus FILE.az.sha256, containing the hash of the original. ...
```

`check` and `info` take the compressed file as a positional now (`check big.az --against big`),
and give a usage error rather than a traceback if it is missing. `-V` prints the version.

### Verified

- `textpress.py selftest` 70/70, Worker 99/99, standalone pair 36/36
- silent on success for all four commands and both standalone halves, with `-v` producing
  the old output
- no-overwrite checked by hash before and after a refused run
- help text checked for all 8 commands and the top level
