#!/usr/bin/env python3
"""Regenerates encoder.py and decoder.py in this folder from ../text_compressor.py.

The engine code is copied verbatim (only the functions each side needs), so the standalone
files can never drift from the main tool. Run this after editing text_compressor.py.

    python3 build_standalone.py
"""
import ast
import os

HERE = os.path.dirname(os.path.abspath(__file__))
SOURCE = os.path.join(HERE, "..", "text_compressor.py")

# ------------------------------------------------------------------ what each side needs
ENCODE_FUNCS = [
    "smart_clean", "remove_duplicates", "minify_json", "minify_code", "strip_html",
    "lz77_compress", "huffman_compress", "lzw_compress", "rle_compress", "gzip_compress",
    "dictionary_compress", "xz_preset_for", "xz_compress", "abbreviate", "remove_filler",
    "aggressive", "dedupe_compress", "_b36", "_gzip_at", "_best_level", "_unique_line_ratio",
    "auto_compress",
]
DECODE_FUNCS = [
    "lz77_decompress", "huffman_decompress", "lzw_decompress", "rle_decompress",
    "gzip_decompress", "dictionary_decompress", "xz_decompress", "dedupe_decompress",
    "auto_decompress",
]
# constants referenced by the kept functions (MODES is rebuilt per side below)
CONSTS = [
    "_RUNS", "XZ_PRESET_SMALL", "XZ_PRESET_BIG", "XZ_SMALL_LIMIT", "ABBR", "FILLER", "STOP",
    "AUTO_SLOW_LIMIT", "AUTO_GZIP_LEVEL", "AUTO_GZIP_LEVEL_SMALL", "AUTO_SMALL_SOURCE",
    "WORKER_ONLY",
]

ENCODE_HEADER = '''#!/usr/bin/env python3
"""TextPress — standalone ENCODER. This file does not decode, by design.

    python3 encoder.py -i big.txt -o big.az            # auto: picks the smallest safe mode
    python3 encoder.py -i big.txt -o big.az -m dedupe
    cat big.txt | python3 encoder.py -m gzip > big.az

Reversible modes (anything here can be restored by decoder.py):
    auto, xz, gzip, dedupe, lz77, huffman, lzw, rle, dictionary

One-way modes are also available, but decoder.py cannot undo them — the tool asks for
--allow-lossy before it will write one:
    smart-clean, remove-duplicates, minify-json, minify-code, strip-html,
    abbreviate, remove-filler, aggressive

Exit codes: 0 written · 1 error · 2 usage. (3 is reserved and unused here: this file has
no verification step.)
"""
'''

DECODE_HEADER = '''#!/usr/bin/env python3
"""TextPress — standalone DECODER. This file does not encode, by design.

    python3 decoder.py -i big.az -o big.txt            # mode read from the container header
    python3 decoder.py -i big.az -o big.txt -m dedupe
    cat big.az | python3 decoder.py > big.txt

There is no verification here on purpose: verification needs the original text (or its
SHA-256), which a standalone decoder does not have. It restores what the container holds
and reports what it did on stderr. If you want the output checked against the original,
use ../decode.py --against <original> or ../textpress.py decode --against <original>.

Exit codes: 0 written · 1 error (bad container, unknown mode) · 2 usage.
"""
'''

ENCODE_CLI = '''

# ====================================================================== CLI
import argparse

REVERSIBLE = ["auto", "xz", "gzip", "dedupe", "lz77", "huffman", "lzw", "rle", "dictionary"]
ONE_WAY = ["smart-clean", "remove-duplicates", "minify-json", "minify-code", "strip-html",
           "abbreviate", "remove-filler", "aggressive"]


def _b36_table():
    return None


def main(argv=None):
    p = argparse.ArgumentParser(
        prog="encoder.py",
        description="TextPress standalone encoder. Compresses text; never decodes.",
        epilog="Exit codes: 0 written, 1 error, 2 usage.",
    )
    p.add_argument("-i", "--input", default="-", help="input file (default: stdin)")
    p.add_argument("-o", "--output", default="-", help="output file (default: stdout)")
    p.add_argument("-m", "--mode", default="auto", choices=REVERSIBLE + ONE_WAY,
                   help="compression mode (default: auto = smallest reversible result)")
    p.add_argument("--allow-lossy", action="store_true",
                   help="permit a one-way mode, whose output this tool's decoder cannot restore")
    p.add_argument("--force", action="store_true", help="overwrite an existing output file")
    p.add_argument("-q", "--quiet", action="store_true", help="no summary line")
    p.add_argument("--list", action="store_true", help="list modes and exit")
    a = p.parse_args(argv)

    if a.list:
        print("reversible (restorable with decoder.py):")
        for m in REVERSIBLE:
            print(f"  {m}")
        print("one-way (decoder.py CANNOT restore these):")
        for m in ONE_WAY:
            print(f"  {m}")
        return 0

    if a.mode in ONE_WAY and not a.allow_lossy:
        print(f"error: {a.mode!r} is one-way — decoder.py cannot restore it.\\n"
              f"       pass --allow-lossy if that is what you want, or use a reversible mode:\\n"
              f"       {', '.join(REVERSIBLE)}", file=sys.stderr)
        return 1

    if a.output != "-" and os.path.exists(a.output) and not a.force:
        print(f"error: {a.output} exists — pass --force to overwrite", file=sys.stderr)
        return 1

    try:
        raw = sys.stdin.buffer.read() if a.input == "-" else open(a.input, "rb").read()
        text = raw.decode("utf-8")
    except UnicodeDecodeError as e:
        print(f"error: input is not valid UTF-8 text (byte {e.start}) — text only", file=sys.stderr)
        return 1
    except OSError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1

    import time as _time
    t0 = _time.time()
    try:
        out = MODES[a.mode][2](text)
    except Exception as e:                                     # noqa: BLE001
        print(f"error: {a.mode} failed: {e}", file=sys.stderr)
        return 1
    packed = out.encode()
    ms = (_time.time() - t0) * 1000

    if a.output == "-":
        sys.stdout.buffer.write(packed)
        sys.stdout.flush()
    else:
        import tempfile
        d = os.path.dirname(os.path.abspath(a.output)) or "."
        fd, tmp = tempfile.mkstemp(dir=d, prefix=".encoder-", suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(packed)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, a.output)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    if not a.quiet:
        saved = (1 - len(packed) / len(raw)) * 100 if raw else 0.0
        steps = out[6:out.find("\\n")] if out.startswith("AUTO1:") else a.mode
        print(f"{len(raw):,} -> {len(packed):,} bytes  saved {saved:.1f}%  "
              f"mode={a.mode} steps={steps}  {ms/1000:.2f}s", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
'''

DECODE_CLI = '''

# ====================================================================== CLI
import argparse

TAGS = [("AUTO1:", "auto"), ("LINEDUP1\\n", "dedupe"), ("LZ77:", "lz77"),
        ("HUFFMANv1\\n", "huffman"), ("LZWv1\\n", "lzw"), ("RLE:", "rle"),
        ("GZIP:", "gzip"), ("XZ:", "xz"), ("DICTv1\\n", "dictionary")]


def detect_mode(blob):
    for tag, mode in TAGS:
        if blob.startswith(tag):
            return mode
    return None


def main(argv=None):
    p = argparse.ArgumentParser(
        prog="decoder.py",
        description="TextPress standalone decoder. Restores text; never encodes. "
                    "No verification: it does not have the original to compare against.",
        epilog="Exit codes: 0 written, 1 error, 2 usage.",
    )
    p.add_argument("-i", "--input", default="-", help="compressed file (default: stdin)")
    p.add_argument("-o", "--output", default="-", help="output file (default: stdout)")
    p.add_argument("-m", "--mode", choices=["auto", "xz", "gzip", "dedupe", "lz77",
                                            "huffman", "lzw", "rle", "dictionary"],
                   help="mode (default: read from the container header)")
    p.add_argument("--force", action="store_true", help="overwrite an existing output file")
    p.add_argument("-q", "--quiet", action="store_true", help="no summary line")
    a = p.parse_args(argv)

    if a.output != "-" and os.path.exists(a.output) and not a.force:
        print(f"error: {a.output} exists — pass --force to overwrite", file=sys.stderr)
        return 1

    try:
        blob = sys.stdin.buffer.read() if a.input == "-" else open(a.input, "rb").read()
        container = blob.decode("utf-8")
    except UnicodeDecodeError:
        print(f"error: {a.input} is not a TextPress text container (not UTF-8)", file=sys.stderr)
        return 1
    except OSError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1

    mode = a.mode or detect_mode(container)
    if mode is None:
        print("error: cannot tell the format from the header — pass -m", file=sys.stderr)
        print("       expected one of: " + ", ".join(m for _, m in TAGS), file=sys.stderr)
        return 1

    import time as _time
    t0 = _time.time()
    try:
        text = MODES[mode][3](container)
    except Exception as e:                                     # noqa: BLE001
        print(f"error: decode failed ({mode}): {e}", file=sys.stderr)
        return 1
    restored = text.encode()
    ms = (_time.time() - t0) * 1000

    if a.output == "-":
        sys.stdout.buffer.write(restored)
        sys.stdout.flush()
    else:
        import tempfile
        d = os.path.dirname(os.path.abspath(a.output)) or "."
        fd, tmp = tempfile.mkstemp(dir=d, prefix=".decoder-", suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(restored)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, a.output)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    if not a.quiet:
        print(f"{len(blob):,} -> {len(restored):,} bytes  mode={mode}  {ms/1000:.2f}s", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
'''


MODE_TABLE = [  # (key, group, type, compress fn, decompress fn) — order matches the engine
    ("smart-clean", "Clean", "Lossless", "smart_clean", None),
    ("remove-duplicates", "Clean", "Lossless", "remove_duplicates", None),
    ("minify-json", "Minify", "Lossless", "minify_json", None),
    ("minify-code", "Minify", "Lossless", "minify_code", None),
    ("strip-html", "Minify", "Lossy", "strip_html", None),
    ("auto", "Compress", "Reversible", "auto_compress", "auto_decompress"),
    ("dedupe", "Compress", "Reversible", "dedupe_compress", "dedupe_decompress"),
    ("lz77", "Compress", "Reversible", "lz77_compress", "lz77_decompress"),
    ("huffman", "Compress", "Reversible", "huffman_compress", "huffman_decompress"),
    ("lzw", "Compress", "Reversible", "lzw_compress", "lzw_decompress"),
    ("rle", "Compress", "Reversible", "rle_compress", "rle_decompress"),
    ("gzip", "Compress", "Reversible", "gzip_compress", "gzip_decompress"),
    ("xz", "Compress", "Reversible", "xz_compress", "xz_decompress"),
    ("dictionary", "Compress", "Reversible", "dictionary_compress", "dictionary_decompress"),
    ("abbreviate", "Shrink", "Lossy", "abbreviate", None),
    ("remove-filler", "Shrink", "Lossy", "remove_filler", None),
    ("aggressive", "Shrink", "Lossy", "aggressive", None),
]


def build_modes(side):
    """MODES for one side only: the other direction is None, so the file cannot use it."""
    rows = []
    for key, group, typ, cf, df in MODE_TABLE:
        c = cf if side == "encode" else "None"
        d = df if side == "decode" else "None"
        if side == "decode" and d is None:
            continue                      # one-way modes have nothing to decode
        rows.append(f'    "{key}": ("{group}", "{typ}", {c}, {d}),')
    return "MODES = {\n" + "\n".join(rows) + "\n}\n"


def module_const(name_srcs, funcs, header, cli, modes_src_raw, mode_names=None):
    imports = ("from __future__ import annotations\n\n"
               "import argparse, base64, gzip, heapq, io, json, lzma, os, re, sys, zlib\n"
               "from collections import Counter\n")
    body = [imports]
    for name, chunk in name_srcs:
        body.append("\n" + chunk.rstrip() + "\n")
    for name in funcs:
        chunk = BY_NAME[name]
        body.append("\n" + chunk.rstrip() + "\n")
    body.append("\n" + modes_src_raw.rstrip() + "\n")
    return header + "".join(body) + cli


def main():
    src = open(SOURCE, encoding="utf-8").read()
    tree = ast.parse(src)
    lines = src.split("\n")

    def chunk(node):
        start = node.lineno - 1
        # include decorator-free defs plus any comment lines directly above
        while start > 0 and lines[start - 1].lstrip().startswith("#"):
            start -= 1
        return "\n".join(lines[start:node.end_lineno])

    global BY_NAME
    BY_NAME = {n.name: chunk(n) for n in tree.body if isinstance(n, ast.FunctionDef)}
    consts = {t.id: chunk(n) for n in tree.body if isinstance(n, ast.Assign)
              for t in n.targets if isinstance(t, ast.Name)}

    # only carry constants the kept functions actually mention, per side
    def used_consts(funcs):
        body = "\n".join(BY_NAME[f] for f in funcs if f in BY_NAME)
        return [(c, consts[c]) for c in CONSTS if c in consts and c in body]

    enc = module_const(used_consts(ENCODE_FUNCS), ENCODE_FUNCS, ENCODE_HEADER, ENCODE_CLI,
                       build_modes("encode"))
    dec = module_const(used_consts(DECODE_FUNCS), DECODE_FUNCS, DECODE_HEADER, DECODE_CLI,
                       build_modes("decode"))

    for name, text in (("encoder.py", enc), ("decoder.py", dec)):
        path = os.path.join(HERE, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        print(f"wrote {path} ({len(text.splitlines()):,} lines)")


if __name__ == "__main__":
    main()
