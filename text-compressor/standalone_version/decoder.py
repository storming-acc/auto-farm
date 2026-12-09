#!/usr/bin/env python3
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
from __future__ import annotations

import argparse, base64, gzip, heapq, io, json, lzma, os, re, sys, zlib
from collections import Counter

# Modes the Worker can produce but this tool cannot read back. A Worker AUTO container
# naming one of these means the file was compressed with something we have no decoder for.
WORKER_ONLY = {"zstd", "brotli"}

def lz77_decompress(s: str) -> str:
    if s == "": return ""
    if not s.startswith("LZ77:"): raise ValueError("Not LZ77 data")
    s, out, i = s[5:], [], 0
    while i < len(s):
        if s[i] == "\\": out.append(s[i+1] if i + 1 < len(s) else ""); i += 2; continue
        if s[i] == "<":
            end = s.index(">", i); d, l = map(int, s[i+1:end].split(","))
            for _ in range(l): out.append(out[-d])
            i = end + 1; continue
        out.append(s[i]); i += 1
    return "".join(out)

def huffman_decompress(s: str) -> str:
    if s == "": return ""
    parts = s.split("\n")
    if parts[0] != "HUFFMANv1": raise ValueError("Not Huffman data")
    rev = {v: k for k, v in json.loads(parts[1]).items()}
    out, cur = [], ""
    for b in "\n".join(parts[2:]):
        if b not in "01": continue
        cur += b
        if cur in rev: out.append(rev[cur]); cur = ""
    return "".join(out)

def lzw_decompress(s: str) -> str:
    if s == "": return ""
    parts = s.split("\n")
    if parts[0] != "LZWv1": raise ValueError("Not LZW data")
    d = json.loads(parts[1]); codes = [int(x) for x in "\n".join(parts[2:]).split(",") if x != ""]
    if not codes: return ""
    w = d[codes[0]]; out = [w]
    for k in codes[1:]:
        entry = d[k] if k < len(d) else w + w[0]
        out.append(entry); d.append(w + entry[0]); w = entry
    return "".join(out)

def rle_decompress(s: str) -> str:
    if s == "": return ""
    if not s.startswith("RLE:"): raise ValueError("Not RLE data")
    s, out, i = s[4:], [], 0
    while i < len(s):
        num = ""
        while i < len(s) and s[i].isdigit(): num += s[i]; i += 1
        if not num: raise ValueError("Bad RLE data")
        c = s[i]; i += 1
        if c == "\\": c = s[i]; i += 1
        out.append(c * int(num))
    return "".join(out)

def gzip_decompress(s: str) -> str:
    if s == "": return ""
    if not s.startswith("GZIP:"): raise ValueError("Not Gzip data")
    body = "".join(s[5:].split())          # tolerate wrapping/whitespace
    if len(body) % 4: raise ValueError("Truncated Gzip data (base64 length is not a multiple of 4)")
    raw = base64.b64decode(body, validate=True)
    # a complete gzip member ends with the 8-byte trailer: CRC32 + ISIZE
    if len(raw) < 18: raise ValueError("Truncated Gzip data (stream too short)")
    stored_crc = int.from_bytes(raw[-8:-4], "little")
    stored_len = int.from_bytes(raw[-4:], "little")
    out = gzip.decompress(raw)
    if (zlib.crc32(out) & 0xffffffff) != stored_crc:
        raise ValueError("Corrupt Gzip data (CRC32 mismatch)")
    if (len(out) & 0xffffffff) != stored_len:
        raise ValueError("Truncated Gzip data (length mismatch: got %d, expected %d)"
                         % (len(out), stored_len))
    return out.decode()

def dictionary_decompress(s: str) -> str:
    if s == "": return ""
    parts = s.split("\n")
    if parts[0] != "DICTv1": raise ValueError("Not dictionary data")
    rev = {v: k for k, v in json.loads(parts[1]).items()}
    return re.sub(r"§([a-z]+)§", lambda m: rev.get(m.group(1), m.group(0)), "\n".join(parts[2:]))

def xz_decompress(s: str) -> str:
    if s == "": return ""
    if not s.startswith("XZ:"): raise ValueError("Not XZ data")
    body = "".join(s[3:].split())
    if len(body) % 4: raise ValueError("Truncated XZ data (base64 length is not a multiple of 4)")
    raw = base64.b64decode(body, validate=True)
    try:
        out = lzma.decompress(raw)
    except lzma.LZMAError as e:
        raise ValueError("Corrupt or truncated XZ data: " + str(e))
    return out.decode()

def dedupe_decompress(s: str) -> str:
    if s == "": return ""
    if not s.startswith("LINEDUP1\n"): raise ValueError("Not dedupe data")
    p1 = s.index("\n", 9); count = int(s[9:p1])
    p2 = s.index("\n", p1 + 1)
    table = [u.replace("\\0", "\0").replace("\\\\", "\\")
             for u in (s[p1 + 1:p2].split("\0") if count else [])]
    p3 = s.index("\n", p2 + 1)
    raw = s[p2 + 1:p3].strip()
    if not raw: return ""
    return "\n".join(table[int(x, 36)] for x in raw.split(" "))

def auto_decompress(s: str) -> str:
    if s == "": return ""
    if not s.startswith("AUTO1:"): raise ValueError("Not auto-compressed data")
    nl = s.index("\n"); steps = s[6:nl].split(",")[::-1]; cur = s[nl + 1:]
    for st in steps:
        if st in WORKER_ONLY:
            raise ValueError(
                f"this file uses {st!r}, which only the Cloudflare Worker can decode. "
                f"Re-encode it with ?mode=auto on a Worker built after the portability fix, "
                f"or ask for ?mode=gzip/dedupe, which work everywhere.")
    for st in steps:
        dec = MODES[st][3]
        if dec is None: raise ValueError("Step " + st + " is not reversible")
        cur = dec(cur)
    return cur

MODES = {
    "auto": ("Compress", "Reversible", None, auto_decompress),
    "dedupe": ("Compress", "Reversible", None, dedupe_decompress),
    "lz77": ("Compress", "Reversible", None, lz77_decompress),
    "huffman": ("Compress", "Reversible", None, huffman_decompress),
    "lzw": ("Compress", "Reversible", None, lzw_decompress),
    "rle": ("Compress", "Reversible", None, rle_decompress),
    "gzip": ("Compress", "Reversible", None, gzip_decompress),
    "xz": ("Compress", "Reversible", None, xz_decompress),
    "dictionary": ("Compress", "Reversible", None, dictionary_decompress),
}


# ====================================================================== CLI
import argparse

TAGS = [("AUTO1:", "auto"), ("LINEDUP1\n", "dedupe"), ("LZ77:", "lz77"),
        ("HUFFMANv1\n", "huffman"), ("LZWv1\n", "lzw"), ("RLE:", "rle"),
        ("GZIP:", "gzip"), ("XZ:", "xz"), ("DICTv1\n", "dictionary")]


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
