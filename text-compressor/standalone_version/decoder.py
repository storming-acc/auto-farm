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

# ====================================================================== folder mode
SKIP_EXT = {
    ".az", ".tpz", ".gz", ".xz", ".bz2", ".zip", ".7z", ".rar", ".tar", ".sha256",
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".ico", ".pdf", ".exe", ".dll",
    ".mp3", ".mp4", ".m4a", ".wav", ".flac", ".mov", ".avi", ".mkv", ".woff", ".woff2",
    ".eot", ".ttf", ".otf", ".so", ".dylib", ".pyc", ".class", ".jar", ".db", ".sqlite",
}


def _human(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:,.0f} {unit}" if unit == "B" else f"{n:,.1f} {unit}"
        n /= 1024.0


def _walk(root, recursive=True, include_hidden=False):
    """Every file under root worth looking at; dotfolders, links and node_modules skipped."""
    out = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        if not include_hidden:
            dirnames[:] = [d for d in dirnames
                           if not d.startswith(".") and d != "node_modules"
                           and not os.path.islink(os.path.join(dirpath, d))]
        if not recursive:
            dirnames[:] = []
        for name in filenames:
            if name.startswith(".tptmp-"):
                continue
            if not include_hidden and name.startswith("."):
                continue
            full = os.path.join(dirpath, name)
            if os.path.isfile(full):
                out.append(full)
    out.sort()
    return out


def _write(path, data, mode=None):
    import tempfile
    d = os.path.dirname(os.path.abspath(path)) or "."
    if mode is None:
        umask = os.umask(0)
        os.umask(umask)
        mode = 0o666 & ~umask
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".tptmp-", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _mode_of(path):
    try:
        return os.stat(path).st_mode & 0o777
    except OSError:
        return None


def _stat_meta(path):
    try:
        st = os.stat(path)
    except OSError:
        return None
    return {"mode": st.st_mode & 0o7777,
            "atime_ns": st.st_atime_ns,
            "mtime_ns": st.st_mtime_ns}


def _apply_meta(path, meta):
    if not meta:
        return False
    try:
        if "mode" in meta:
            os.chmod(path, meta["mode"])
        if "mtime_ns" in meta:
            os.utime(path, ns=(meta.get("atime_ns", meta["mtime_ns"]), meta["mtime_ns"]))
        return True
    except (OSError, TypeError, ValueError):
        return False


def _sidecar(out_path, original, packed, mode, src_path=None):
    import hashlib
    import json as _json
    p = out_path + ".sha256"
    meta = {"codec": "textpress/1", "mode": mode, "steps": [mode],
            "original_bytes": len(original),
            "original_sha256": hashlib.sha256(original).hexdigest(),
            "packed_bytes": len(packed),
            "packed_sha256": hashlib.sha256(packed).hexdigest()}
    m = _stat_meta(src_path) if src_path else None
    if m:
        meta["original"] = m
    _write(p, (_json.dumps(meta, indent=2) + "\n").encode())


def _one_file(a):
    if a.output != "-" and os.path.exists(a.output) and not a.force:
        print(f"error: {a.output} exists — pass --force to overwrite", file=sys.stderr)
        return 1
    try:
        blob = sys.stdin.buffer.read() if a.input == "-" else open(a.input, "rb").read()
        container = blob.decode("utf-8")
    except UnicodeDecodeError:
        print("error: input is not a TextPress text container (not UTF-8)", file=sys.stderr)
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
        meta = None
        if a.input != "-":
            try:
                import json as _json
                meta = _json.loads(open(a.input + ".sha256", encoding="utf-8").read()).get("original")
            except (OSError, ValueError):
                meta = None
        _write(a.output, restored, meta.get("mode") if meta else None)
        if meta:
            _apply_meta(a.output, meta)

    if not a.quiet:
        print(f"{len(blob):,} -> {len(restored):,} bytes  mode={mode}  {ms/1000:.2f}s",
              file=sys.stderr)
    return 0


def _folder(a):
    """Restore every container in a folder. This is the only verification this pair has:
    the .sha256 sidecar the encoder wrote is compared before the file is written."""
    import hashlib
    import json as _json
    if not os.path.isdir(a.dir):
        print(f"error: {a.dir} is not a folder", file=sys.stderr)
        return 2
    files = [p for p in _walk(a.dir, recursive=not a.no_recursive,
                              include_hidden=a.include_hidden) if p.endswith(a.suffix)]
    if not files:
        print(f"error: no *{a.suffix} files under {a.dir}", file=sys.stderr)
        return 1

    import time as _time
    t_start = _time.time()
    done = skipped = failed = blocked = unverified = 0
    total = 0
    width = len(str(len(files)))
    for i, path in enumerate(files, 1):
        tag = f"[{i:>{width}}/{len(files)}]"
        dst = path[:-len(a.suffix)] if a.suffix else path + ".out"
        try:
            container = open(path, "rb").read().decode("utf-8")
        except (OSError, UnicodeDecodeError) as e:
            failed += 1
            print(f"{tag} FAIL  {path}: {e}", file=sys.stderr)
            continue
        mode = detect_mode(container)
        if mode is None:
            failed += 1
            print(f"{tag} FAIL  {path}: not a TextPress container", file=sys.stderr)
            continue
        if os.path.exists(dst) and not a.force:
            skipped += 1
            if not a.quiet:
                print(f"{tag} skip  {path}: {os.path.basename(dst)} exists (--force)",
                      file=sys.stderr)
            continue
        try:
            text = MODES[mode][3](container)
        except Exception as e:                                 # noqa: BLE001
            failed += 1
            print(f"{tag} FAIL  {path}: {e}", file=sys.stderr)
            continue
        restored = text.encode()
        want = None
        want_meta = None
        try:
            _m = _json.loads(open(path + ".sha256", encoding="utf-8").read())
            want = _m.get("original_sha256")
            want_meta = _m.get("original")
        except (OSError, ValueError):
            want = None
        if want:
            if hashlib.sha256(restored).hexdigest() != want:
                blocked += 1
                print(f"{tag} BLOCK {path}: sha256 mismatch, nothing written", file=sys.stderr)
                continue
        else:
            unverified += 1
            print(f"{tag} WARN  {path}: no .sha256 sidecar — restored without verification",
                  file=sys.stderr)
        meta = want_meta or _stat_meta(path)
        _write(dst, restored, meta.get("mode") if meta else None)
        if meta:
            _apply_meta(dst, meta)
        done += 1
        total += len(restored)
        if not a.quiet:
            print(f"{tag} restored {_human(len(restored)):>9}  {path} -> {dst}", file=sys.stderr)

    if not a.quiet:
        print(f"# decoded {done} files, {skipped} skipped, {failed} failed, {blocked} blocked"
              + (f", {unverified} unverified" if unverified else "")
              + f"  ({_human(total)} restored, {_time.time() - t_start:.1f}s)", file=sys.stderr)
    return 3 if blocked else (0 if failed == 0 else 1)


def main(argv=None):
    p = argparse.ArgumentParser(
        prog="decoder.py",
        description="TextPress standalone decoder. Restores text; never encodes. "
                    "It cannot verify on its own: it has no original to compare against. "
                    "In --dir mode it does compare against the .sha256 sidecars.",
        epilog="Exit codes: 0 written, 1 error, 2 usage, 3 sidecar mismatch.",
    )
    p.add_argument("-i", "--input", default="-", help="compressed file (default: stdin)")
    p.add_argument("-o", "--output", metavar="FILE",
                   help="where to write (default: next to the input; use -o - for stdout)")
    p.add_argument("-d", "--dir", help="restore every container under this folder instead")
    p.add_argument("-s", "--suffix", default=".az", help="suffix to look for in --dir mode")
    p.add_argument("--no-recursive", action="store_true", help="--dir: top level only")
    p.add_argument("--include-hidden", action="store_true", help="--dir: include dotfiles too")
    p.add_argument("-m", "--mode", choices=[m for _, m in TAGS],
                   help="mode (default: read from the container header)")
    p.add_argument("--force", action="store_true", help="overwrite an existing output file")
    p.add_argument("-v", "--verbose", action="store_true",
                   help="report the size and what was done")
    p.add_argument("-q", "--quiet", action="store_true",
                   help="accepted for old scripts; success is already silent")
    a = p.parse_args(argv)
    if a.dir:
        return _folder(a)
    if a.output is None:
        if a.input == "-":
            print("error: reading from stdin — say where to write with -o FILE "
                  "(or -o - to print it)", file=sys.stderr)
            return 2
        a.output = a.input[:-3] if a.input.endswith(".az") else a.input + ".out"
    return _one_file(a)


if __name__ == "__main__":
    sys.exit(main())
