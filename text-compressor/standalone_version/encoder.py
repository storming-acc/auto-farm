#!/usr/bin/env python3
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
from __future__ import annotations

import argparse, base64, gzip, heapq, io, json, lzma, os, re, sys, zlib
from collections import Counter

_RUNS = re.compile(r"(.)\1*", re.S)

# XZ preset by input size. Preset 6 gets the full ratio win on report-sized text; above a
# megabyte it costs seconds for a few percent, so the cheaper preset is used there.
XZ_PRESET_SMALL = 6

XZ_PRESET_BIG = 1

XZ_SMALL_LIMIT = 1024 * 1024     # chars

# ---------- shrink (lossy) ----------
ABBR = {"because":"bcuz","information":"info","approximately":"approx","development":"dev","management":"mgmt","government":"govt","environment":"env","experience":"exp","important":"imp","different":"diff","available":"avail","business":"biz","computer":"comp","technology":"tech","something":"sth","everything":"evrythg","understand":"understd","people":"ppl","about":"abt","after":"aftr","before":"b4","between":"btwn","through":"thru","without":"w/o","within":"w/in","however":"hwever","therefore":"there4","reference":"ref","description":"desc","function":"func","parameter":"param","argument":"arg","return":"ret","value":"val","number":"num","string":"str","object":"obj","array":"arr","message":"msg","error":"err","warning":"warn","success":"succ","failure":"fail","password":"pwd","username":"usr","address":"addr","example":"eg","versus":"vs","with":"w","and":"&","to":"2","you":"u","are":"r","why":"y","right":"rt","great":"gr8","later":"l8r","night":"nite","please":"pls","thanks":"thx","thankyou":"ty","hello":"hi","world":"wrld","friend":"frnd","friends":"frnds","family":"fam","school":"sch","teacher":"tchr","student":"stdnt","question":"q","answer":"ans","problem":"prob","solution":"sol","result":"res","reason":"rsn","system":"sys","program":"prog","software":"sw","hardware":"hw","internet":"net","website":"site","application":"app","document":"doc","file":"fl","folder":"fldr","picture":"pic","video":"vid","music":"mus","movie":"mov"}

FILLER = ["very","really","just","actually","basically","literally","quite","rather","somewhat","honestly","seriously","totally","completely","absolutely","definitely","certainly","obviously","clearly","simply","merely","mostly","mainly","generally","usually","typically","in fact","of course","needless to say","as a matter of fact","at the end of the day","in other words","for all intents and purposes"]

STOP = {"very","really","just","actually","basically","literally","quite","rather","somewhat","honestly","seriously","totally","completely","absolutely","definitely","certainly","obviously","clearly","simply","merely","the","a","an","and","or","but","of","to","in","on","for","with","at","by","is","are","was","were","be","been","it","this","that","these","those","i","you","he","she","we","they"}

# ---------- auto (candidates are scored in auto_compress, smallest wins) ----------
# only byte-exact reversible modes may appear here (clean/minify are lossless but not restorable)
AUTO_SLOW_LIMIT = 2048                 # chars — lz77 wins on tiny repetitive text, loses and costs 300ms at 4KB

# AUTO picks the gzip level by how much data has to go through zlib: level 9 costs ~2.5x
# the time of 6 on big input, but is nearly free on a small (e.g. already deduped) buffer.
AUTO_GZIP_LEVEL = 6

AUTO_GZIP_LEVEL_SMALL = 9

AUTO_SMALL_SOURCE = 2 * 1024 * 1024     # bytes

# ---------- clean (lossless) ----------
def smart_clean(t: str) -> str:
    t = t.replace("\r\n", "\n").replace("\r", "\n")
    lines = [re.sub(r"[ \t]{2,}", " ", l.rstrip()) for l in t.split("\n")]
    out, blanks = [], 0
    for l in lines:
        if l.strip() == "":
            blanks += 1
            if blanks <= 1: out.append(l)
        else:
            blanks = 0; out.append(l)
    while out and out[0].strip() == "": out.pop(0)
    while out and out[-1].strip() == "": out.pop()
    return "\n".join(out)

def remove_duplicates(t: str) -> str:
    seen, out = set(), []
    for l in t.replace("\r\n", "\n").split("\n"):
        if l not in seen: seen.add(l); out.append(l)
    return "\n".join(out)

def minify_json(t: str) -> str:
    return json.dumps(json.loads(t), separators=(",", ":"))

def minify_code(t: str) -> str:
    out, i, in_str, in_line, in_block = [], 0, None, False, False
    while i < len(t):
        c, n = t[i], (t[i+1] if i + 1 < len(t) else "")
        if in_line:
            if c == "\n": in_line = False; out.append(c)
            i += 1; continue
        if in_block:
            if c == "*" and n == "/": in_block = False; i += 2
            else: i += 1
            continue
        if in_str:
            out.append(c)
            if c == "\\": out.append(n); i += 2; continue
            if c == in_str: in_str = None
            i += 1; continue
        if c in "\"'`": in_str = c; out.append(c); i += 1; continue
        if c == "/" and n == "/": in_line = True; i += 2; continue
        if c == "/" and n == "*": in_block = True; i += 2; continue
        out.append(c); i += 1
    lines = [re.sub(r"[ \t]{2,}", " ", l.strip()) for l in "".join(out).split("\n")]
    return "\n".join(l for l in lines if l != "")

def strip_html(t: str) -> str:
    import html as _html
    s = re.sub(r"<script[\s\S]*?</script>", " ", t, flags=re.I)
    s = re.sub(r"<style[\s\S]*?</style>", " ", s, flags=re.I)
    s = re.sub(r"<[^>]*>", " ", s)
    s = _html.unescape(s)
    return re.sub(r"[ \t]+", " ", re.sub(r"\n{3,}", "\n\n", re.sub(r"[ \t]*\n[ \t]*", "\n", s))).strip()

# ---------- compress (reversible) ----------
def lz77_compress(t: str) -> str:
    W, MAX, MIN = 4096, 258, 3
    out, i = ["LZ77:"], 0
    while i < len(t):
        best_len = best_dist = 0
        for j in range(max(0, i - W), i):
            l = 0
            while i + l < len(t) and l < MAX and t[j + l] == t[i + l]: l += 1
            if l > best_len: best_len, best_dist = l, i - j
        if best_len >= MIN: out.append(f"<{best_dist},{best_len}>"); i += best_len
        else:
            c = t[i]; out.append("\\" + c if c in "\\<" else c); i += 1
    return "".join(out)

def huffman_compress(t: str) -> str:
    if not t: return ""
    freq = Counter(t)
    if len(freq) == 1:
        ch = next(iter(freq)); return "HUFFMANv1\n" + json.dumps({ch: "0"}) + "\n" + "0" * len(t)
    counter = 0
    heap = [[f, counter, [ch, None, None]] for ch, f in freq.items()]
    counter += len(heap)
    heapq.heapify(heap)
    while len(heap) > 1:
        a, b = heapq.heappop(heap), heapq.heappop(heap)
        heapq.heappush(heap, [a[0] + b[0], counter, [None, a[2], b[2]]]); counter += 1
    codes = {}
    def walk(node, prefix):
        ch, left, right = node
        if ch is not None: codes[ch] = prefix or "0"; return
        walk(left, prefix + "0"); walk(right, prefix + "1")
    walk(heap[0][2], "")
    return "HUFFMANv1\n" + json.dumps(codes) + "\n" + "".join(codes[c] for c in t)

def lzw_compress(t: str) -> str:
    if not t: return ""
    alphabet = list(dict.fromkeys(t))
    d = {c: i for i, c in enumerate(alphabet)}; nxt = len(alphabet)
    codes, w = [], ""
    for c in t:
        wc = w + c
        if wc in d: w = wc
        else: codes.append(d[w]); d[wc] = nxt; nxt += 1; w = c
    if w: codes.append(d[w])
    return "LZWv1\n" + json.dumps(alphabet) + "\n" + ",".join(map(str, codes))

def rle_compress(t: str) -> str:
    parts = ["RLE:"]
    for m in _RUNS.finditer(t):
        c = m.group(0)[0]
        parts.append(str(m.end() - m.start()) + ("\\" + c if c.isdigit() or c == "\\" else c))
    return "".join(parts)

def gzip_compress(t: str) -> str:
    return "GZIP:" + base64.b64encode(gzip.compress(t.encode(), mtime=0)).decode()

def dictionary_compress(t: str) -> str:
    freq = Counter(re.findall(r"[A-Za-z]{3,}", t))
    d, n = {}, 0
    def code(x):
        s = ""
        while True:
            s = chr(97 + x % 26) + s; x = x // 26 - 1
            if x < 0: return s
    for w, f in freq.most_common():
        c = code(n); n += 1
        if (len(w) - len(c) - 2) * f <= 0: break
        d[w] = c
    enc = re.sub(r"[A-Za-z]{3,}", lambda m: f"§{d[m.group()]}§" if m.group() in d else m.group(), t)
    return "DICTv1\n" + json.dumps(d) + "\n" + enc

def xz_preset_for(text: str) -> int:
    return XZ_PRESET_SMALL if len(text) <= XZ_SMALL_LIMIT else XZ_PRESET_BIG

def xz_compress(t: str) -> str:
    """LZMA/XZ: large (64 MB) dictionary window, so repeated blocks far apart still match.
    Much better than gzip when you keep many similar reports in one file."""
    return "XZ:" + base64.b64encode(lzma.compress(t.encode(), preset=xz_preset_for(t))).decode()

def abbreviate(t: str) -> str:
    return re.sub(r"[A-Za-z]+", lambda m: ABBR.get(m.group().lower(), m.group()), t)

def remove_filler(t: str) -> str:
    s = t
    for f in sorted(FILLER, key=len, reverse=True):
        s = re.sub(r"\b" + re.escape(f) + r"\b", "", s, flags=re.I)
    return re.sub(r" ([,.!?;:])", r"\1", re.sub(r"\n{3,}", "\n\n", re.sub(r"[ \t]+\n", "\n", re.sub(r"[ \t]{2,}", " ", s)))).strip()

def aggressive(t: str) -> str:
    s = re.sub(r"[^\w\s]", " ", t.lower(), flags=re.UNICODE)
    words, out = [w for w in s.split() if w not in STOP], []
    for w in words:
        if not out or out[-1] != w: out.append(w)
    return " ".join(out)

# ---------- dedupe (reversible, duplicate-heavy text) ----------
def dedupe_compress(t: str) -> str:
    lines = t.split("\n")
    idx, table, ids = {}, [], []
    for l in lines:
        if l in idx: ids.append(idx[l])
        else: idx[l] = len(table); table.append(l); ids.append(len(table) - 1)
    # a NUL inside a line would be confused with the table separator, so escape it
    esc = [l.replace("\\", "\\\\").replace("\0", "\\0") for l in table]
    return ("LINEDUP1\n" + str(len(table)) + "\n" + "\0".join(esc) + "\n"
            + " ".join(_b36(i) for i in ids) + "\n" + str(len(lines)) + "\n")

def _b36(n: int) -> str:
    d = "0123456789abcdefghijklmnopqrstuvwxyz"; s = ""
    while True:
        s = d[n % 36] + s; n //= 36
        if n == 0: return s

def _gzip_at(chunk: str, level: int) -> str:
    return "GZIP:" + base64.b64encode(
        gzip.compress(chunk.encode(), compresslevel=level, mtime=0)).decode()

def _best_level(chunk: str) -> int:
    """Level 9 when the buffer is small enough that the extra time is negligible."""
    return AUTO_GZIP_LEVEL_SMALL if len(chunk) <= AUTO_SMALL_SOURCE else AUTO_GZIP_LEVEL

def _unique_line_ratio(t: str) -> float:
    """Cheap sample: how many lines repeat? Only lines seen in the sample are counted,
    so this is a lower bound on duplication — good enough to decide if dedupe is worth it."""
    lines = t.split("\n", 20001)
    sample = lines[:20000]
    if len(sample) < 200:
        return 1.0
    return len(set(sample)) / len([l for l in sample if l] or [1])

def auto_compress(t: str) -> str:
    if not t:
        return ""
    big = len(t) > 262144
    # cheap trial level on big text; the real level is paid once, for the winner only
    trial_level = 1 if big else _best_level(t)
    cands = {"gzip": _gzip_at(t, trial_level)}
    ded = None
    # only pay for a dedupe pass when the text actually repeats
    if _unique_line_ratio(t) < 0.9:
        ded = MODES["dedupe"][2](t)
        cands["dedupe"] = ded
        cands["dedupe+gzip"] = _gzip_at(ded, _best_level(ded))
    cands["xz"] = MODES["xz"][2](t)      # large-window: wins on multi-report files
    if not big:
        cands["dictionary"] = MODES["dictionary"][2](t)
        cands["rle"] = MODES["rle"][2](t)
        if len(t) <= AUTO_SLOW_LIMIT:
            cands["lz77"] = MODES["lz77"][2](t)

    best_key = min(cands, key=lambda k: len(cands[k].encode()))
    best = cands[best_key]
    if big and best_key in ("gzip", "dedupe+gzip"):
        src = t if best_key == "gzip" else ded
        fine = _gzip_at(src, _best_level(src))
        if best_key == "dedupe+gzip" and len(fine.encode()) > len(cands["dedupe"].encode()):
            best, best_key = cands["dedupe"], "dedupe"
        else:
            best = fine
    return "AUTO1:" + ",".join(best_key.split("+")) + "\n" + best

MODES = {
    "smart-clean": ("Clean", "Lossless", smart_clean, None),
    "remove-duplicates": ("Clean", "Lossless", remove_duplicates, None),
    "minify-json": ("Minify", "Lossless", minify_json, None),
    "minify-code": ("Minify", "Lossless", minify_code, None),
    "strip-html": ("Minify", "Lossy", strip_html, None),
    "auto": ("Compress", "Reversible", auto_compress, None),
    "dedupe": ("Compress", "Reversible", dedupe_compress, None),
    "lz77": ("Compress", "Reversible", lz77_compress, None),
    "huffman": ("Compress", "Reversible", huffman_compress, None),
    "lzw": ("Compress", "Reversible", lzw_compress, None),
    "rle": ("Compress", "Reversible", rle_compress, None),
    "gzip": ("Compress", "Reversible", gzip_compress, None),
    "xz": ("Compress", "Reversible", xz_compress, None),
    "dictionary": ("Compress", "Reversible", dictionary_compress, None),
    "abbreviate": ("Shrink", "Lossy", abbreviate, None),
    "remove-filler": ("Shrink", "Lossy", remove_filler, None),
    "aggressive": ("Shrink", "Lossy", aggressive, None),
}


# ====================================================================== CLI
import argparse

REVERSIBLE = ["auto", "xz", "gzip", "dedupe", "lz77", "huffman", "lzw", "rle", "dictionary"]
ONE_WAY = ["smart-clean", "remove-duplicates", "minify-json", "minify-code", "strip-html",
           "abbreviate", "remove-filler", "aggressive"]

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


CONTAINER_TAGS = ("AUTO1:", "LINEDUP1\n", "LZ77:", "HUFFMANv1\n", "LZWv1\n", "RLE:",
                  "GZIP:", "XZ:", "DICTv1\n")


def _one_file(a):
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
        src_meta = _stat_meta(a.input) if a.input != "-" else None
        _write(a.output, packed, src_meta["mode"] if src_meta else None)
        _sidecar(a.output, raw, packed, a.mode,
                 src_path=None if a.input == "-" else a.input)
        if src_meta:
            _apply_meta(a.output, src_meta)

    if not a.quiet:
        saved = (1 - len(packed) / len(raw)) * 100 if raw else 0.0
        steps = out[6:out.find("\n")] if out.startswith("AUTO1:") else a.mode
        print(f"{len(raw):,} -> {len(packed):,} bytes  saved {saved:.1f}%  "
              f"mode={a.mode} steps={steps}  {ms/1000:.2f}s", file=sys.stderr)
    return 0


def _folder(a):
    """Compress every text file in a folder. Never deletes, never overwrites."""
    if not os.path.isdir(a.dir):
        print(f"error: {a.dir} is not a folder", file=sys.stderr)
        return 2
    files = [p for p in _walk(a.dir, recursive=not a.no_recursive,
                              include_hidden=a.include_hidden)
             if os.path.splitext(p)[1].lower() not in SKIP_EXT
             and not p.endswith(a.suffix)]
    if not files:
        print(f"error: no text files found under {a.dir}", file=sys.stderr)
        return 1

    import time as _time
    t_start = _time.time()
    done = skipped = failed = 0
    total_in = total_out = 0
    width = len(str(len(files)))
    for i, path in enumerate(files, 1):
        tag = f"[{i:>{width}}/{len(files)}]"
        dst = path + a.suffix
        try:
            original = open(path, "rb").read()
        except OSError as e:
            failed += 1
            print(f"{tag} FAIL  {path}: {e}", file=sys.stderr)
            continue
        if not original:
            skipped += 1
            continue
        if original.startswith(tuple(t.encode() for t in CONTAINER_TAGS)):
            skipped += 1
            if not a.quiet:
                print(f"{tag} skip  {path}: already compressed", file=sys.stderr)
            continue
        try:
            text = original.decode("utf-8")
        except UnicodeDecodeError as e:
            skipped += 1
            if not a.quiet:
                print(f"{tag} skip  {path}: not UTF-8 text (byte {e.start})", file=sys.stderr)
            continue
        if os.path.exists(dst) and not a.force:
            skipped += 1
            if not a.quiet:
                print(f"{tag} skip  {path}: {os.path.basename(dst)} exists (--force)",
                      file=sys.stderr)
            continue
        try:
            packed_text = MODES[a.mode][2](text)
        except Exception as e:                                 # noqa: BLE001
            failed += 1
            print(f"{tag} FAIL  {path}: {a.mode} failed: {e}", file=sys.stderr)
            continue
        packed = packed_text.encode()
        src_meta = _stat_meta(path)
        _write(dst, packed, src_meta["mode"] if src_meta else None)
        _sidecar(dst, original, packed, a.mode, src_path=path)
        if src_meta:
            _apply_meta(dst, src_meta)               # output keeps the content's timestamp
        done += 1
        total_in += len(original)
        total_out += len(packed)
        if not a.quiet:
            pct = 100 * (1 - len(packed) / len(original))
            print(f"{tag} {_human(len(original)):>9} -> {_human(len(packed)):>9}  "
                  f"{pct:5.1f}% saved  {path}", file=sys.stderr)

    saved = (1 - total_out / total_in) * 100 if total_in else 0.0
    if not a.quiet:
        print(f"# encoded {done} files, {skipped} skipped, {failed} failed  "
              f"({_human(total_in)} -> {_human(total_out)}, saved {saved:.1f}%, "
              f"{_time.time() - t_start:.1f}s)", file=sys.stderr)
        print("# this tool cannot verify — run decoder.py --dir to check the output",
              file=sys.stderr)
    return 0 if failed == 0 else 1


def main(argv=None):
    p = argparse.ArgumentParser(
        prog="encoder.py",
        description="TextPress standalone encoder. Compresses text; never decodes.",
        epilog="Exit codes: 0 written, 1 error, 2 usage.",
    )
    p.add_argument("-i", "--input", default="-", help="input file (default: stdin)")
    p.add_argument("-o", "--output", metavar="FILE",
                   help="where to write (default: next to the input; use -o - for stdout)")
    p.add_argument("-d", "--dir", help="compress every text file under this folder instead")
    p.add_argument("-s", "--suffix", default=".az", help="output suffix in --dir mode")
    p.add_argument("--no-recursive", action="store_true", help="--dir: top level only")
    p.add_argument("--include-hidden", action="store_true", help="--dir: include dotfiles too")
    p.add_argument("-m", "--mode", default="auto", choices=REVERSIBLE + ONE_WAY,
                   help="compression mode (default: auto = smallest reversible result)")
    p.add_argument("--allow-lossy", action="store_true",
                   help="permit a one-way mode, whose output this tool's decoder cannot restore")
    p.add_argument("--force", action="store_true", help="overwrite an existing output file")
    p.add_argument("-v", "--verbose", action="store_true",
                   help="report the size and what was done")
    p.add_argument("-q", "--quiet", action="store_true",
                   help="accepted for old scripts; success is already silent")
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
        print(f"error: {a.mode!r} is one-way — decoder.py cannot restore it.\n"
              f"       pass --allow-lossy if that is what you want, or use a reversible mode:\n"
              f"       {', '.join(REVERSIBLE)}", file=sys.stderr)
        return 1

    if a.dir:
        return _folder(a)
    if a.output is None:
        if a.input == "-":
            print("error: reading from stdin — say where to write with -o FILE "
                  "(or -o - to print it)", file=sys.stderr)
            return 2
        a.output = a.input + ".az"
    return _one_file(a)


if __name__ == "__main__":
    sys.exit(main())
