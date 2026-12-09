# Standalone encoder / decoder

Two independent files. Copy either one on its own — neither needs the other, and neither
needs anything else from this repository.

```
standalone_version/
├── encoder.py            compress only  (no decode code inside)
├── decoder.py            restore only   (no encode code inside, and NO verification)
└── build_standalone.py   regenerates both from ../text_compressor.py
```

Verified by copying the two files alone into an empty directory and running them there.

## Encoder

```bash
python3 encoder.py -i big.txt -o big.az            # auto: smallest reversible result
python3 encoder.py -i big.txt -o big.az -m xz
cat big.txt | python3 encoder.py -m gzip > big.az
python3 encoder.py --list                          # all modes

# a whole folder: compress everything, then restore it all
python3 encoder.py -d ~/notes                      # writes ~/notes/x.txt.az for each file
python3 decoder.py -d ~/notes                      # puts them back
```

Modes it may write:

| reversible (decoder.py restores these) | one-way (needs `--allow-lossy`) |
|---|---|
| `auto`, `xz`, `gzip`, `dedupe`, `lz77`, `huffman`, `lzw`, `rle`, `dictionary` | `smart-clean`, `remove-duplicates`, `minify-json`, `minify-code`, `strip-html`, `abbreviate`, `remove-filler`, `aggressive` |

A one-way mode is refused unless you pass `--allow-lossy`, because the decoder cannot undo
it. That is a deliberate guard, not an oversight:

```
$ python3 encoder.py -i log.txt -o log.az -m smart-clean
error: 'smart-clean' is one-way — decoder.py cannot restore it.
       pass --allow-lossy if that is what you want, or use a reversible mode:
       auto, xz, gzip, dedupe, lz77, huffman, lzw, rle, dictionary
```

## Decoder

```bash
python3 decoder.py -i big.az -o big.txt            # mode read from the header
python3 decoder.py -i big.az -o big.txt -m dedupe  # or say it explicitly
cat big.az | python3 decoder.py > big.txt
```

**There is no verification step**, by design: verification requires the original text or its
SHA-256, and a standalone decoder has neither. It restores whatever the container holds and
reports the sizes on stderr:

```
6,776 -> 34,027 bytes  mode=auto  0.00s
```

If you *do* want the output checked against the original, that lives in the full tool:

```bash
python3 ../decode.py -i big.az -o big.txt --against big.txt
python3 ../textpress.py decode -i big.az -o back.txt --against big.txt
```

Those will refuse to write anything when the restored bytes do not match. This decoder
simply does not make that promise.

## Why the two files really are separate

The generator emits a different `MODES` table per side, with the other direction set to
`None`, so the code for the missing half is never copied in:

```
$ grep -cE "def .*_decompress" encoder.py     -> 0
$ grep -cE "def .*_compress"   decoder.py     -> 0
```

Effect in practice:

- `encoder.py` cannot decode — there is no decode function to call.
- `decoder.py -d` (folder mode) is the one place it does check: it compares each restored
  file against the `.sha256` sidecar `encoder.py -d` wrote, and refuses to write a mismatch.
  With no sidecar it restores the file and prints `WARN ... restored without verification`.
- `decoder.py` cannot encode, and `decoder.py -m smart-clean` fails at argparse, because
  one-way modes are not in its table at all.

## Test results (run in an empty directory, only these two files present)

| test | result |
|---|---|
| 9 modes × 2 session-log samples (18 round-trips) | 18/18 identical |
| 8 MB all-unique | 8,388,656 → 4,983,080 B, restored identical (2.4 s) |
| 8 MB mixed | 8,388,612 → 810,699 B, restored identical (0.6 s) |
| 8 MB all-duplicate | 8,388,609 → 102,083 B, restored identical (0.4 s) |
| one-way mode without `--allow-lossy` | exit 1, no file written |
| decoder fed a one-way container | exit 1, clear error |
| stdin → stdout pipe | identical |
| mode auto-detected from header | `AUTO1:xz` recognised, 34,027 B restored |

## Regenerating

```bash
cd standalone_version && python3 build_standalone.py
wrote .../encoder.py (538 lines)
wrote .../decoder.py (389 lines)
```

It copies the engine functions straight out of `../text_compressor.py`, so after editing the
engine you only re-run this script — the two never silently drift.
