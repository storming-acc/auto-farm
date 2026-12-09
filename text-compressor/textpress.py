#!/usr/bin/env python3
"""TextPress — text compression in one file. Nothing to install, no other file needed.

    python3 textpress.py encode -i big.txt -o big.az          # auto (picks the best setting)
    python3 textpress.py encode -i big.txt -o big.az -m dedupe
    python3 textpress.py decode -i big.az -o back.txt         # verified against big.az.sha256
    python3 textpress.py decode -i big.az -o back.txt --against big.txt
    python3 textpress.py check  -i big.az --against big.txt   # compare only, writes nothing
    python3 textpress.py info   -i big.az                     # what mode/chain was used
    python3 textpress.py pack   ~/notes                       # compress every text file in a folder
    python3 textpress.py unpack ~/notes                       # restore them again
    python3 textpress.py modes                                # list modes
    python3 textpress.py selftest

`pack` never deletes anything and always writes a .sha256 sidecar next to each output, so
`unpack` can prove it restored the right bytes.

Nothing is written unless verification passes. Exit codes: 0 ok, 1 error, 2 usage,
3 verification mismatch.

Generated from text_compressor.py by build_single.py — do not edit by hand.
"""

from __future__ import annotations

import argparse, base64, gzip, heapq, io, json, lzma, os, re, sys, zlib
from collections import Counter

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

_RUNS = re.compile(r"(.)\1*", re.S)

def rle_compress(t: str) -> str:
    parts = ["RLE:"]
    for m in _RUNS.finditer(t):
        c = m.group(0)[0]
        parts.append(str(m.end() - m.start()) + ("\\" + c if c.isdigit() or c == "\\" else c))
    return "".join(parts)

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

def gzip_compress(t: str) -> str:
    return "GZIP:" + base64.b64encode(gzip.compress(t.encode(), mtime=0)).decode()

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

def dictionary_decompress(s: str) -> str:
    if s == "": return ""
    parts = s.split("\n")
    if parts[0] != "DICTv1": raise ValueError("Not dictionary data")
    rev = {v: k for k, v in json.loads(parts[1]).items()}
    return re.sub(r"§([a-z]+)§", lambda m: rev.get(m.group(1), m.group(0)), "\n".join(parts[2:]))

# XZ preset by input size. Preset 6 gets the full ratio win on report-sized text; above a
# megabyte it costs seconds for a few percent, so the cheaper preset is used there.
XZ_PRESET_SMALL = 6
XZ_PRESET_BIG = 1
XZ_SMALL_LIMIT = 1024 * 1024     # chars

def xz_preset_for(text: str) -> int:
    return XZ_PRESET_SMALL if len(text) <= XZ_SMALL_LIMIT else XZ_PRESET_BIG

def xz_compress(t: str) -> str:
    """LZMA/XZ: large (64 MB) dictionary window, so repeated blocks far apart still match.
    Much better than gzip when you keep many similar reports in one file."""
    return "XZ:" + base64.b64encode(lzma.compress(t.encode(), preset=xz_preset_for(t))).decode()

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

# ---------- shrink (lossy) ----------
ABBR = {"because":"bcuz","information":"info","approximately":"approx","development":"dev","management":"mgmt","government":"govt","environment":"env","experience":"exp","important":"imp","different":"diff","available":"avail","business":"biz","computer":"comp","technology":"tech","something":"sth","everything":"evrythg","understand":"understd","people":"ppl","about":"abt","after":"aftr","before":"b4","between":"btwn","through":"thru","without":"w/o","within":"w/in","however":"hwever","therefore":"there4","reference":"ref","description":"desc","function":"func","parameter":"param","argument":"arg","return":"ret","value":"val","number":"num","string":"str","object":"obj","array":"arr","message":"msg","error":"err","warning":"warn","success":"succ","failure":"fail","password":"pwd","username":"usr","address":"addr","example":"eg","versus":"vs","with":"w","and":"&","to":"2","you":"u","are":"r","why":"y","right":"rt","great":"gr8","later":"l8r","night":"nite","please":"pls","thanks":"thx","thankyou":"ty","hello":"hi","world":"wrld","friend":"frnd","friends":"frnds","family":"fam","school":"sch","teacher":"tchr","student":"stdnt","question":"q","answer":"ans","problem":"prob","solution":"sol","result":"res","reason":"rsn","system":"sys","program":"prog","software":"sw","hardware":"hw","internet":"net","website":"site","application":"app","document":"doc","file":"fl","folder":"fldr","picture":"pic","video":"vid","music":"mus","movie":"mov"}
def abbreviate(t: str) -> str:
    return re.sub(r"[A-Za-z]+", lambda m: ABBR.get(m.group().lower(), m.group()), t)

FILLER = ["very","really","just","actually","basically","literally","quite","rather","somewhat","honestly","seriously","totally","completely","absolutely","definitely","certainly","obviously","clearly","simply","merely","mostly","mainly","generally","usually","typically","in fact","of course","needless to say","as a matter of fact","at the end of the day","in other words","for all intents and purposes"]
def remove_filler(t: str) -> str:
    s = t
    for f in sorted(FILLER, key=len, reverse=True):
        s = re.sub(r"\b" + re.escape(f) + r"\b", "", s, flags=re.I)
    return re.sub(r" ([,.!?;:])", r"\1", re.sub(r"\n{3,}", "\n\n", re.sub(r"[ \t]+\n", "\n", re.sub(r"[ \t]{2,}", " ", s)))).strip()

STOP = {"very","really","just","actually","basically","literally","quite","rather","somewhat","honestly","seriously","totally","completely","absolutely","definitely","certainly","obviously","clearly","simply","merely","the","a","an","and","or","but","of","to","in","on","for","with","at","by","is","are","was","were","be","been","it","this","that","these","those","i","you","he","she","we","they"}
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

# ---------- auto (candidates are scored in auto_compress, smallest wins) ----------
# only byte-exact reversible modes may appear here (clean/minify are lossless but not restorable)
AUTO_SLOW_LIMIT = 2048                 # chars — lz77 wins on tiny repetitive text, loses and costs 300ms at 4KB

# AUTO picks the gzip level by how much data has to go through zlib: level 9 costs ~2.5x
# the time of 6 on big input, but is nearly free on a small (e.g. already deduped) buffer.
AUTO_GZIP_LEVEL = 6
AUTO_GZIP_LEVEL_SMALL = 9
AUTO_SMALL_SOURCE = 2 * 1024 * 1024     # bytes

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

# Modes the Worker can produce but this tool cannot read back. A Worker AUTO container
# naming one of these means the file was compressed with something we have no decoder for.
WORKER_ONLY = {"zstd", "brotli"}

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
    "smart-clean": ("Clean", "Lossless", smart_clean, None),
    "remove-duplicates": ("Clean", "Lossless", remove_duplicates, None),
    "minify-json": ("Minify", "Lossless", minify_json, None),
    "minify-code": ("Minify", "Lossless", minify_code, None),
    "strip-html": ("Minify", "Lossy", strip_html, None),
    "auto": ("Compress", "Reversible", auto_compress, auto_decompress),
    "dedupe": ("Compress", "Reversible", dedupe_compress, dedupe_decompress),
    "lz77": ("Compress", "Reversible", lz77_compress, lz77_decompress),
    "huffman": ("Compress", "Reversible", huffman_compress, huffman_decompress),
    "lzw": ("Compress", "Reversible", lzw_compress, lzw_decompress),
    "rle": ("Compress", "Reversible", rle_compress, rle_decompress),
    "gzip": ("Compress", "Reversible", gzip_compress, gzip_decompress),
    "xz": ("Compress", "Reversible", xz_compress, xz_decompress),
    "dictionary": ("Compress", "Reversible", dictionary_compress, dictionary_decompress),
    "abbreviate": ("Shrink", "Lossy", abbreviate, None),
    "remove-filler": ("Shrink", "Lossy", remove_filler, None),
    "aggressive": ("Shrink", "Lossy", aggressive, None),
}

def stats(s: str) -> dict:
    return {"chars": len(s), "bytes": len(s.encode()), "words": len(s.split()), "lines": s.count("\n") + (1 if s else 0)}


# ====================================================================== CLI
import argparse


def _read(path):
    if path == "-":
        return sys.stdin.buffer.read()
    with open(path, "rb") as f:
        return f.read()


def _write_atomic(path, data, mode=None):
    """Write then rename, so a half-written file is never visible.

    tempfile.mkstemp creates 0600 files, which would silently make every restored file
    owner-only. Pass the original's mode (folder mode does) or fall back to the umask.
    """
    import tempfile
    if path == "-":
        sys.stdout.buffer.write(data)
        sys.stdout.flush()
        return
    d = os.path.dirname(os.path.abspath(path)) or "."
    if mode is None:
        umask = os.umask(0)
        os.umask(umask)
        mode = 0o666 & ~umask
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".textpress-", suffix=".tmp")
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


def _detect(blob):
    tags = {"AUTO1:": "auto", "LINEDUP1\n": "dedupe", "LZ77:": "lz77",
            "HUFFMANv1\n": "huffman", "LZWv1\n": "lzw", "RLE:": "rle",
            "GZIP:": "gzip", "DICTv1\n": "dictionary"}
    for tag, mode in tags.items():
        if blob.startswith(tag):
            return mode
    return None


def _sidecar_path(p):
    return p + ".sha256"


def _stat_meta(path):
    """The file metadata worth putting back after a decode. Times in ns so nothing is lost."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    return {"mode": st.st_mode & 0o7777,
            "atime_ns": st.st_atime_ns,
            "mtime_ns": st.st_mtime_ns}


def _apply_meta(path, meta):
    """Restore mode and timestamps. Never fatal: metadata is a nicety, the bytes are not."""
    if not meta:
        return False
    try:
        if "mode" in meta:
            os.chmod(path, meta["mode"])
        if "mtime_ns" in meta:
            at = meta.get("atime_ns", meta["mtime_ns"])
            os.utime(path, ns=(at, meta["mtime_ns"]))
        return True
    except (OSError, TypeError, ValueError):
        return False


def _write_sidecar(out, original, packed, mode, steps, src_path=None):
    if out == "-":
        return None
    import hashlib
    import json as _json
    import time as _time
    meta = {"codec": "textpress/1", "mode": mode, "steps": steps,
            "original_bytes": len(original),
            "original_sha256": hashlib.sha256(original).hexdigest(),
            "packed_bytes": len(packed),
            "packed_sha256": hashlib.sha256(packed).hexdigest(),
            "created": _time.strftime("%Y-%m-%dT%H:%M:%SZ", _time.gmtime())}
    # so a decode can put the file back exactly as it was, not just with the right bytes
    original_meta = _stat_meta(src_path) if src_path else None
    if original_meta:
        meta["original"] = original_meta
    p = _sidecar_path(out)
    _write_atomic(p, (_json.dumps(meta, indent=2) + "\n").encode())
    return p


def _steps_of(blob):
    if blob.startswith("AUTO1:"):
        nl = blob.find("\n")
        return blob[6:nl].split(",") if nl > 0 else ["auto"]
    m = _detect(blob)
    return [m] if m else ["unknown"]


def cmd_encode(a):
    explicit_stdout = a.output == "-"
    if a.input is None:
        a.input = a.path if a.path else "-"
    elif a.path:
        print("error: give the input once, either as a path or with -i", file=sys.stderr)
        return 2
    # -o was never given: write a file next to the input and say nothing about it. Output
    # only goes to a terminal when the user asks for it with -o -.
    if a.output is None:
        if a.input == "-":
            print("error: reading from stdin — say where to write with -o FILE "
                  "(or -o - to print it)", file=sys.stderr)
            return 2
        a.output = a.input + a.suffix
    if not explicit_stdout and a.output != "-" and os.path.isdir(a.output):
        print(f"error: {a.output} is a folder — give a file name", file=sys.stderr)
        return 2
    # decode.py had these two as flags on decode; keeping them where the file they act on
    # comes from means there is one place to look instead of two scripts
    if a.info:
        return cmd_info(a)
    if a.check_only:
        if not a.against:
            print("error: --check-only needs --against <original file>", file=sys.stderr)
            return 2
        return cmd_check(a)
    if a.input != "-" and os.path.isdir(a.input):
        # same thing as `pack`, so pointing it at a folder works from either verb
        return cmd_pack(_ns(dir=a.input, mode=a.mode, suffix=a.suffix, force=a.force,
                            no_recursive=a.no_recursive, include_hidden=a.include_hidden,
                            dry_run=a.dry_run, verbose=a.verbose, quiet=a.quiet,
                            json=a.json, no_keep_time=a.no_keep_time))
    if a.mode not in MODES:
        print(f"error: unknown mode {a.mode!r} (try: python3 textpress.py modes)", file=sys.stderr)
        return 1
    typ, fn, dec = MODES[a.mode][1], MODES[a.mode][2], MODES[a.mode][3]
    if dec is None:
        if not a.allow_lossy:
            rev = [m for m, v in MODES.items() if v[3] is not None]
            print(f"error: {a.mode!r} is one-way — it cannot be decoded back.\n"
                  f"       pass --allow-lossy if that is what you want, or use one of:\n"
                  f"       {', '.join(rev)}", file=sys.stderr)
            return 1
        print(f"warning: {a.mode!r} is one-way — this output cannot be restored",
              file=sys.stderr)
    if a.output != "-" and os.path.exists(a.output) and not a.force:
        print(f"error: {a.output} exists — pass --force to overwrite", file=sys.stderr)
        return 1
    try:
        original = _read(a.input)
        text = original.decode("utf-8")
    except UnicodeDecodeError as e:
        print(f"error: not UTF-8 text (byte {e.start}) — this tool is text-only", file=sys.stderr)
        return 1
    except OSError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    import time as _time
    t0 = _time.time()
    try:
        packed_text = fn(text)
    except Exception as e:                                     # noqa: BLE001
        print(f"error: {a.mode} failed: {e}", file=sys.stderr)
        return 1
    packed = packed_text.encode()
    ms = (_time.time() - t0) * 1000
    if not a.no_verify and dec is not None:
        try:
            restored = dec(packed_text)
        except Exception as e:                                  # noqa: BLE001
            print(f"error: verification failed — output does not decode: {e}\n"
                  f"       nothing was written to {a.output}", file=sys.stderr)
            return 3
        if restored != text:
            print(f"error: verification failed — decoded output != input\n"
                  f"       nothing was written to {a.output}", file=sys.stderr)
            return 3
    _write_atomic(a.output, packed)
    if not a.no_sum:
        _write_sidecar(a.output, original, packed, a.mode, _steps_of(packed_text),
                       src_path=None if a.input == "-" else a.input)
    # the compressed file carries the original's timestamps, so `ls -l` on a packed
    # folder still shows when the content was written, not when it was compressed
    if a.input != "-" and not a.no_keep_time:
        _apply_meta(a.output, _stat_meta(a.input))
    saved = (1 - len(packed) / len(original)) * 100 if original else 0.0
    # Silent on success, like cp and gzip: the file is on disk, that is the report. --verbose
    # brings back the size/time line for when you want to know if it was worth it.
    if a.verbose:
        if dec is None:
            state = "ONE-WAY (cannot be restored)"
        elif a.no_verify:
            state = "UNVERIFIED"
        else:
            state = "verified"
        print(f"{a.output}: {len(original):,} -> {len(packed):,} bytes  saved {saved:.1f}%  "
              f"mode={a.mode} steps={','.join(_steps_of(packed_text))}  {ms/1000:.2f}s  "
              f"{state}", file=sys.stderr)
    return 0


def cmd_decode(a):
    if a.input is None:
        a.input = a.path if a.path else "-"
    elif a.path:
        print("error: give the input once, either as a path or with -i", file=sys.stderr)
        return 2
    if a.output is None:
        if a.input == "-":
            print("error: reading from stdin — say where to write with -o FILE "
                  "(or -o - to print it)", file=sys.stderr)
            return 2
        if a.input.endswith(a.suffix) and len(a.input) > len(a.suffix):
            a.output = a.input[:-len(a.suffix)]
        else:
            a.output = a.input + ".out"
    if a.output != "-" and os.path.isdir(a.output):
        print(f"error: {a.output} is a folder — give a file name", file=sys.stderr)
        return 2
    if a.input != "-" and os.path.isdir(a.input):
        return cmd_unpack(_ns(dir=a.input, suffix=a.suffix, force=a.force,
                              no_recursive=a.no_recursive, include_hidden=a.include_hidden,
                              dry_run=a.dry_run, quiet=a.quiet, json=a.json,
                              no_keep_time=a.no_keep_time,
                              remove_source=getattr(a, "remove_source", False)))
    if a.info:
        return cmd_info(a)
    if a.output != "-" and os.path.exists(a.output) and not a.force:
        print(f"error: {a.output} exists — pass --force to overwrite", file=sys.stderr)
        return 1
    import hashlib
    import json as _json
    try:
        blob = _read(a.input)
        packed_text = blob.decode("utf-8")
    except UnicodeDecodeError:
        print(f"error: {a.input} is not a TextPress text container", file=sys.stderr)
        return 1
    except OSError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    mode = a.mode or _detect(packed_text)
    if not mode:
        print("error: cannot tell the format — pass -m", file=sys.stderr)
        return 1
    dec = MODES[mode][3]
    if dec is None:
        print(f"error: {mode!r} is not reversible", file=sys.stderr)
        return 1
    try:
        restored = dec(packed_text).encode()
    except Exception as e:                                      # noqa: BLE001
        print(f"error: decode failed: {e}\n       nothing was written to {a.output}", file=sys.stderr)
        return 1
    expected, truth = None, None
    if a.against:
        expected, truth = hashlib.sha256(_read(a.against)).hexdigest(), a.against
    elif not a.no_verify:
        p = _sidecar_path(a.input)
        if a.input != "-" and os.path.exists(p):
            try:
                expected = _json.load(open(p, encoding="utf-8")).get("original_sha256")
                truth = p
            except Exception:                                   # noqa: BLE001
                expected = None
    if expected:
        got = hashlib.sha256(restored).hexdigest()
        if got != expected:
            print(f"error: verification failed — restored file does not match {truth}\n"
                  f"       expected {expected}\n       got      {got}\n"
                  f"       nothing was written to {a.output}", file=sys.stderr)
            return 3
        verdict = f"verified against {truth}"
    else:
        verdict = "no SHA-256 on record — unverified"
    _write_atomic(a.output, restored)
    meta = None
    if a.input != "-" and os.path.exists(_sidecar_path(a.input)):
        try:
            meta = _json.load(open(_sidecar_path(a.input), encoding="utf-8")).get("original")
        except Exception:                                       # noqa: BLE001
            meta = None
    if a.against and meta is None:
        meta = _stat_meta(a.against)          # fall back to the original we were given
    restored_meta = _apply_meta(a.output, meta) if a.output != "-" else False
    if a.verbose:
        print(f"{a.output}: {len(blob):,} -> {len(restored):,} bytes  mode={mode}  {verdict}"
              + ("  metadata restored" if restored_meta else ""), file=sys.stderr)
    return 0


def cmd_check(a):
    import hashlib
    try:
        packed_text = _read(a.input).decode("utf-8")
        original = _read(a.against)
    except (OSError, UnicodeDecodeError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    mode = a.mode or _detect(packed_text)
    if not mode:
        print("error: cannot tell the format — pass -m", file=sys.stderr)
        return 1
    try:
        restored = MODES[mode][3](packed_text).encode()
    except Exception as e:                                      # noqa: BLE001
        print(f"MISMATCH: decode failed: {e}", file=sys.stderr)
        return 3
    ok = hashlib.sha256(restored).hexdigest() == hashlib.sha256(original).hexdigest()
    print(("MATCH" if ok else "MISMATCH") + f": {a.input} vs {a.against} ({mode})")
    return 0 if ok else 3


def cmd_info(a):
    import json as _json
    blob = _read(a.input)
    try:
        text = blob.decode("utf-8")
    except UnicodeDecodeError:
        print("not a TextPress text container", file=sys.stderr)
        return 1
    mode = _detect(text)
    out = {"file": a.input, "bytes": len(blob), "format": mode or "unknown",
           "steps": _steps_of(text) if mode else []}
    p = _sidecar_path(a.input)
    if a.input != "-" and os.path.exists(p):
        try:
            meta = _json.load(open(p, encoding="utf-8"))
            out["sidecar"] = meta
            if meta.get("original_bytes"):
                out["ratio"] = round(meta["original_bytes"] / max(1, len(blob)), 2)
                out["saved_percent"] = round((1 - len(blob) / meta["original_bytes"]) * 100, 2)
        except Exception:                                       # noqa: BLE001
            pass
    print(_json.dumps(out, indent=2))
    return 0


def cmd_modes(_a):
    for k, (group, typ, _fn, dec) in MODES.items():
        print(f"  {k:20} [{group:8} {typ:10}] {'reversible' if dec else 'one-way'}")
    return 0


class _ns:
    """Plain attribute bag, so the cmd_* functions can be called without argparse."""

    def __init__(self, **kw):
        self.__dict__.update(kw)


def cmd_selftest(_a):
    cases = ["", "a", "hello world hello world", "line1\nline2\nline1\n",
             "Unicode \u2713 \u00e9 \u65e5\u672c\u8a9e", "x" * 3000,
             "\n".join(f"row {i % 7}" for i in range(500))]
    total = bad = 0
    for m, (g, t, fn, dec) in MODES.items():
        if dec is None:
            continue
        for c in cases:
            total += 1
            try:
                ok = dec(fn(c)) == c
            except Exception:                                   # noqa: BLE001
                ok = False
            if not ok:
                bad += 1
                print(f"  FAIL {m} on {len(c)} chars")
    # folder mode, end to end: pack a tree, delete the originals, unpack, compare
    import shutil
    import tempfile
    tmp = tempfile.mkdtemp(prefix="textpress-selftest-")
    try:
        src = os.path.join(tmp, "src")
        os.makedirs(os.path.join(src, "sub"))
        blobs = {
            "a.txt": "hello world\n" * 200,
            "sub/b.txt": "".join(f"row {i % 7} status=ok\n" for i in range(500)),
            "sub/uni.txt": "Unicode \u2713 \u00e9 \u65e5\u672c\u8a9e \U0001f600\n",
        }
        for name, body in blobs.items():
            with open(os.path.join(src, name), "w", encoding="utf-8") as f:
                f.write(body)
        rc = cmd_pack(_ns(dir=src, mode="auto", suffix=".tpz", force=False, no_recursive=False,
                          include_hidden=False, dry_run=False, verbose=False, quiet=True,
                          json=False))
        total += 1
        if rc != 0:
            bad += 1
            print("  FAIL pack returned", rc)
        for name in blobs:
            os.unlink(os.path.join(src, name))
        rc = cmd_unpack(_ns(dir=src, suffix=".tpz", force=False, no_recursive=False,
                            include_hidden=False, dry_run=False, quiet=True, json=False))
        total += 1
        if rc != 0:
            bad += 1
            print("  FAIL unpack returned", rc)
        for name, body in blobs.items():
            total += 1
            try:
                with open(os.path.join(src, name), encoding="utf-8") as f:
                    same = f.read() == body
            except OSError:
                same = False
            if not same:
                bad += 1
                print(f"  FAIL folder round-trip: {name}")
        # metadata: a file with an old timestamp and a non-default mode must come back as it
        # was, not with the time it was unpacked
        one = os.path.join(src, "a.txt")
        stamp = 1_483_000_000_000_000_000          # 2016-12-27, in ns
        try:
            os.utime(one, ns=(stamp, stamp))
            os.chmod(one, 0o640)
            cmd_pack(_ns(dir=src, mode="auto", suffix=".tpz", force=True, no_recursive=False,
                         include_hidden=False, dry_run=False, verbose=False, quiet=True,
                         json=False, no_keep_time=False))
            os.unlink(one)
            cmd_unpack(_ns(dir=src, suffix=".tpz", force=True, no_recursive=False,
                           include_hidden=False, dry_run=False, quiet=True, json=False,
                           no_keep_time=False, remove_source=False))
            st = os.stat(one)
            total += 2
            if st.st_mtime_ns != stamp:
                bad += 1
                print(f"  FAIL mtime not restored: {st.st_mtime_ns} != {stamp}")
            if (st.st_mode & 0o777) != 0o640:
                bad += 1
                print(f"  FAIL mode not restored: {oct(st.st_mode & 0o777)} != 0o640")
        except OSError as e:
            total += 2
            bad += 2
            print(f"  FAIL metadata round-trip: {e}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"selftest: {total - bad}/{total} round-trips passed")
    return 0 if bad == 0 else 3


# ====================================================================== folder mode
_FOLDER_SKIP_EXT = {
    ".az", ".tpz", ".gz", ".xz", ".bz2", ".zip", ".7z", ".rar", ".tar", ".sha256",
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".ico", ".pdf", ".exe", ".dll",
    ".mp3", ".mp4", ".m4a", ".wav", ".flac", ".mov", ".avi", ".mkv", ".woff", ".woff2",
    ".eot", ".ttf", ".otf", ".so", ".dylib", ".pyc", ".class", ".jar", ".db", ".sqlite",
}
_CONTAINER_TAGS = ("AUTO1:", "LINEDUP1\n", "LZ77:", "HUFFMANv1\n", "LZWv1\n", "RLE:",
                   "GZIP:", "XZ:", "DICTv1\n")


def _already_compressed(blob):
    """True if this file is already output from this tool (never compress it again)."""
    return blob.startswith(tuple(t.encode() for t in _CONTAINER_TAGS))


def _human_bytes(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:,.0f} {unit}" if unit == "B" else f"{n:,.1f} {unit}"
        n /= 1024.0


def _walk(root, recursive=True, include_hidden=False):
    """Every file under root, minus the places a text compressor should never go."""
    out = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        if not include_hidden:
            # never descend into .git, .venv, node_modules, ... and never into links
            dirnames[:] = [d for d in dirnames
                           if not d.startswith(".") and d != "node_modules"
                           and not os.path.islink(os.path.join(dirpath, d))]
        if not recursive:
            dirnames[:] = []
        for name in filenames:
            if name.startswith(".textpress-"):
                continue
            if not include_hidden and name.startswith("."):
                continue
            full = os.path.join(dirpath, name)
            if os.path.isfile(full):
                out.append(full)
    out.sort()
    return out


def _walk_text_files(root, suffix, recursive=True, include_hidden=False):
    """Candidate inputs for compression: not already compressed, not binary by extension."""
    return [p for p in _walk(root, recursive, include_hidden)
            if os.path.splitext(p)[1].lower() not in _FOLDER_SKIP_EXT
            and not (suffix and p.endswith(suffix))]


def _walk_containers(root, suffix, recursive=True, include_hidden=False):
    """Files to restore: everything ending in the container suffix."""
    return [p for p in _walk(root, recursive, include_hidden) if p.endswith(suffix)]


def cmd_pack(a):
    """Compress every text file under a folder. Originals are never removed."""
    root = a.dir
    if not os.path.isdir(root):
        print(f"error: {root} is not a folder", file=sys.stderr)
        return 2
    if a.mode not in MODES:
        print(f"error: unknown mode {a.mode!r} (try: python3 textpress.py modes)",
              file=sys.stderr)
        return 2
    if MODES[a.mode][3] is None:
        print(f"error: {a.mode!r} is {MODES[a.mode][1]} — folder mode only writes output "
              f"that can be restored", file=sys.stderr)
        return 2
    fn, dec = MODES[a.mode][2], MODES[a.mode][3]
    files = _walk_text_files(root, a.suffix, recursive=not a.no_recursive,
                             include_hidden=a.include_hidden)
    if not files:
        print(f"error: no text files found under {root}", file=sys.stderr)
        return 1

    import time as _time
    done, skipped, failed, mismatched = [], [], [], []
    total_in = total_out = 0
    t_start = _time.time()
    width = len(str(len(files)))

    for i, path in enumerate(files, 1):
        tag = f"[{i:>{width}}/{len(files)}]"
        dst = path + a.suffix
        try:
            original = _read(path)
        except OSError as e:
            failed.append((path, str(e)))
            print(f"{tag} FAIL  {path}: {e}", file=sys.stderr)
            continue
        if not original:
            skipped.append((path, "empty"))
            if not a.quiet:
                print(f"{tag} skip  {path}: empty file", file=sys.stderr)
            continue
        if _already_compressed(original):
            skipped.append((path, "already compressed"))
            if not a.quiet:
                print(f"{tag} skip  {path}: already a TextPress container", file=sys.stderr)
            continue
        try:
            text = original.decode("utf-8")
        except UnicodeDecodeError as e:
            skipped.append((path, f"not UTF-8 at byte {e.start}"))
            if not a.quiet:
                print(f"{tag} skip  {path}: not UTF-8 text (byte {e.start})", file=sys.stderr)
            continue
        if os.path.exists(dst) and not a.force:
            skipped.append((path, f"{os.path.basename(dst)} exists"))
            if a.verbose:
                print(f"{tag} skip  {path}: {os.path.basename(dst)} already exists "
                      f"(--force to redo)", file=sys.stderr)
            continue
        t0 = _time.time()
        try:
            packed_text = fn(text)
        except Exception as e:                                  # noqa: BLE001
            failed.append((path, f"{a.mode} failed: {e}"))
            print(f"{tag} FAIL  {path}: {a.mode} failed: {e}", file=sys.stderr)
            continue
        packed = packed_text.encode()
        try:
            ok = dec(packed_text) == text
        except Exception:                                       # noqa: BLE001
            ok = False
        if not ok:
            # the gate: a file that does not round-trip is never written
            mismatched.append(path)
            print(f"{tag} BLOCK {path}: verification failed, nothing written", file=sys.stderr)
            continue
        if not a.dry_run:
            src_meta = _stat_meta(path)
            _write_atomic(dst, packed, src_meta["mode"] if src_meta else None)
            # always written: the sidecar is the only thing that can catch a container that
            # still decodes but decodes to the wrong text (a flipped byte in an id list)
            _write_sidecar(dst, original, packed, a.mode, _steps_of(packed_text),
                           src_path=path)
            if src_meta and not getattr(a, "no_keep_time", False):
                _apply_meta(dst, src_meta)
        ms = (_time.time() - t0) * 1000
        done.append((path, len(original), len(packed)))
        total_in += len(original)
        total_out += len(packed)
        if getattr(a, "verbose", False):
            pct = 100 * (1 - len(packed) / len(original))
            print(f"{tag} {'would ' if a.dry_run else ''}{_human_bytes(len(original)):>9}"
                  f" -> {_human_bytes(len(packed)):>9}  {pct:5.1f}% saved  "
                  f"{ms:5.0f} ms  {path}", file=sys.stderr)

    elapsed = _time.time() - t_start
    saved = (1 - total_out / total_in) * 100 if total_in else 0.0
    if getattr(a, "verbose", False) or a.dry_run:
        print("", file=sys.stderr)
        print(f"# pack {a.mode}: {len(done)} files {'to write' if a.dry_run else 'written'}, "
              f"{len(skipped)} skipped, {len(failed)} failed, {len(mismatched)} blocked",
              file=sys.stderr)
        print(f"# {_human_bytes(total_in)} -> {_human_bytes(total_out)}, "
              f"saved {saved:.1f}%, {elapsed:.1f}s"
              + ("  (dry run — nothing written)" if a.dry_run else ""), file=sys.stderr)
        if skipped and a.verbose:
            for p, why in skipped:
                print(f"  skipped {p}: {why}", file=sys.stderr)
    if a.json:
        import json as _json
        print(_json.dumps({
            "task": "pack", "dir": root, "mode": a.mode, "dry_run": a.dry_run,
            "files": len(done), "skipped": len(skipped), "failed": len(failed),
            "blocked": len(mismatched),
            "input_bytes": total_in, "output_bytes": total_out,
            "saved_percent": round(saved, 2), "seconds": round(elapsed, 2),
            # per-file detail, so a script can act on individual results
            "results": [{"path": p, "input_bytes": i, "output_bytes": o,
                         "saved_percent": round(100 * (1 - o / i), 2) if i else 0.0}
                        for p, i, o in done],
        }))
    if mismatched:
        return 3
    return 0 if not failed else 1


def cmd_unpack(a):
    """Restore every container in a folder, checking it before writing the original."""
    root = a.dir
    if not os.path.isdir(root):
        print(f"error: {root} is not a folder", file=sys.stderr)
        return 2
    import hashlib
    files = _walk_containers(root, a.suffix, recursive=not a.no_recursive,
                             include_hidden=a.include_hidden)
    if not files:
        print(f"error: no *{a.suffix} files under {root}", file=sys.stderr)
        return 1

    done, skipped, failed, mismatched = [], [], [], []
    unverified = 0
    total_in = total_out = 0
    import time as _time
    t_start = _time.time()
    width = len(str(len(files)))

    for i, path in enumerate(files, 1):
        tag = f"[{i:>{width}}/{len(files)}]"
        dst = path[:-len(a.suffix)] if a.suffix else path + ".out"
        try:
            blob = _read(path).decode("utf-8")
        except (OSError, UnicodeDecodeError) as e:
            failed.append((path, str(e)))
            print(f"{tag} FAIL  {path}: {e}", file=sys.stderr)
            continue
        mode = _detect(blob) or "auto"
        dec = MODES.get(mode, (None, None, None, None))[3]
        if dec is None:
            failed.append((path, f"no decoder for {mode}"))
            print(f"{tag} FAIL  {path}: no decoder for mode {mode}", file=sys.stderr)
            continue
        if os.path.exists(dst) and not a.force:
            skipped.append((path, f"{os.path.basename(dst)} exists"))
            if not a.quiet:
                print(f"{tag} skip  {path}: {os.path.basename(dst)} already exists "
                      f"(--force to overwrite)", file=sys.stderr)
            continue
        try:
            text = dec(blob)
        except Exception as e:                                  # noqa: BLE001
            failed.append((path, str(e)))
            print(f"{tag} FAIL  {path}: {e}", file=sys.stderr)
            continue
        restored = text.encode()
        # check against the sidecar the encoder wrote, before anything lands on disk
        sumfile = _sidecar_path(path)
        want = None
        want_meta = None
        if os.path.exists(sumfile):
            try:
                import json as _json
                meta = _json.loads(open(sumfile, encoding="utf-8").read())
                want = meta.get("original_sha256")
                want_meta = meta.get("original")
            except (OSError, ValueError):
                want = None
        if want:
            if hashlib.sha256(restored).hexdigest() != want:
                mismatched.append(path)
                print(f"{tag} BLOCK {path}: sha256 mismatch, nothing written", file=sys.stderr)
                continue
        else:
            # no reference to check against. Still restore it (it is the user's data), but
            # say so: without a sidecar a corrupted container can decode to wrong text.
            unverified += 1
            print(f"{tag} WARN  {path}: no .sha256 sidecar — restored without verification",
                  file=sys.stderr)
        if not a.dry_run:
            meta = want_meta if want_meta else _stat_meta(path)
            _write_atomic(dst, restored, meta.get("mode") if meta else None)
            if (meta and not getattr(a, "no_keep_time", False)
                    and not _apply_meta(dst, meta) and not a.quiet):
                print(f"{tag} note  {path}: could not restore timestamps", file=sys.stderr)
            if getattr(a, "remove_source", False):
                # only ever after the restored file is written and verified: this cannot
                # lose data, because dst already holds the exact bytes
                for victim in (path, sumfile):
                    try:
                        os.unlink(victim)
                    except OSError:
                        pass
        done.append((path, len(restored), len(restored)))
        total_out += len(restored)
        if getattr(a, "verbose", False):
            print(f"{tag} {'would restore' if a.dry_run else 'restored'} "
                  f"{_human_bytes(len(restored)):>9}  {path} -> {dst}", file=sys.stderr)

    elapsed = _time.time() - t_start
    if getattr(a, "verbose", False) or a.dry_run:
        print("", file=sys.stderr)
        print(f"# unpack: {len(done)} files {'to restore' if a.dry_run else 'restored'}, "
              f"{len(skipped)} skipped, "
              f"{len(failed)} failed, {len(mismatched)} blocked"
              + (f", {unverified} unverified" if unverified else ""), file=sys.stderr)
        print(f"# {_human_bytes(total_out)} restored in {elapsed:.1f}s"
              + ("  (dry run — nothing written)" if a.dry_run else ""), file=sys.stderr)
    if a.json:
        import json as _json
        print(_json.dumps({
            "task": "unpack", "dir": root, "dry_run": a.dry_run,
            "files": len(done), "skipped": len(skipped), "failed": len(failed),
            "blocked": len(mismatched), "unverified": unverified,
            "restored_bytes": total_out,
            "seconds": round(elapsed, 2),
        }))
    if mismatched:
        return 3
    return 0 if not failed else 1


HELP_EPILOG = """\
examples
  compress one file            textpress.py encode notes.txt
                                 -> writes notes.txt.az, original untouched
  restore it                   textpress.py decode notes.txt.az
                                 -> writes notes.txt back, refuses if it exists
  a whole folder               textpress.py pack  ~/notes
  put the folder back          textpress.py unpack ~/notes

  pick a mode                  textpress.py encode dump.sql -m dedupe
  was it worth it?             textpress.py info dump.sql.az
  prove it round-trips         textpress.py check dump.sql.az --against dump.sql

  dry run, nothing written     textpress.py pack ~/notes -n
  script it                    textpress.py pack ~/notes -q --json | jq .saved_percent

what it will not do
  Overwrite a file, ever, unless you pass --force. Nothing is deleted: `pack` writes
  a.txt.az next to a.txt and leaves a.txt alone. Standard input and output are only
  used when you pass `-` yourself.

exit codes
  0  ok          1  something failed       2  bad usage
  3  verification mismatch (nothing was written)

the short version
  textpress.py pack ~/notes      # compress everything under it
  textpress.py unpack ~/notes    # put it all back, byte for byte
"""

HELP_ENCODE = """\
examples
  textpress.py encode notes.txt                 # -> notes.txt.az
  textpress.py encode notes.txt -o notes.xz     # choose the name
  textpress.py encode notes.txt -m dedupe       # force a mode
  textpress.py encode ~/notes                   # a folder: same as 'pack'
  textpress.py encode notes.txt -n              # show the size, write nothing
  textpress.py encode notes.txt -q              # print nothing at all
  textpress.py encode big.az --check-only --against big.txt   # verify only

what gets written
  FILE.az plus FILE.az.sha256, containing the hash of the original. The hash is what
  makes a silent corruption detectable on the way back — a dedupe container that lost a
  byte can still decode, just to the wrong text.

refuses to
  overwrite anything without --force, or write a one-way mode without --allow-lossy.

exit codes  0 ok · 1 failed · 2 usage · 3 verification mismatch (nothing written)
"""

HELP_DECODE = """\
examples
  textpress.py decode notes.txt.az              # -> notes.txt
  textpress.py decode notes.txt.az --force      # replace an existing notes.txt
  textpress.py decode ~/notes                   # a folder: same as 'unpack'
  textpress.py decode notes.txt.az --info       # just tell me what's in it
  textpress.py decode notes.txt.az --against notes.txt   # prove it matches

what it checks
  The restored bytes against notes.txt.az.sha256 (written by 'encode'). On a mismatch it
  writes nothing and exits 3. Pass --against ORIGINAL to check against the real file.

refuses to
  overwrite anything without --force.

exit codes  0 ok · 1 failed · 2 usage · 3 verification mismatch (nothing written)
"""

HELP_CHECK = """\
examples
  textpress.py check notes.txt.az --against notes.txt
  textpress.py check notes.txt.az -i notes.txt.az --against notes.txt -q   # exit code only

prints MATCH or MISMATCH and writes nothing.
exit codes  0 match · 3 mismatch · 1 could not read the file
"""

HELP_INFO = """\
examples
  textpress.py info notes.txt.az
  textpress.py info notes.txt.az | jq -r .steps[]
"""

HELP_MODES = """\
examples
  textpress.py modes
  textpress.py modes | grep reversible
"""

HELP_SELFTEST = """\
examples
  textpress.py selftest
  textpress.py selftest | tail -1     # the one number that matters
"""


HELP_PACK = """\
examples
  textpress.py pack ~/notes                  # every text file under it
  textpress.py pack ~/notes -n               # what would happen, writes nothing
  textpress.py pack ~/notes -v               # per-file sizes and what was skipped
  textpress.py pack ~/notes -m dedupe        # force a mode for all of them
  textpress.py pack ~/notes -s .tpz          # a different suffix
  textpress.py pack ~/notes --include-hidden # dotfiles too

what it leaves alone
  .git, .venv, node_modules, dotfiles, symlinks, binary extensions (.png .zip .pdf ...),
  files that are already compressed (detected by their header, not their name), empty
  files, anything that is not UTF-8, and any file whose output already exists.

the originals
  never deleted, never modified. You get a.txt AND a.txt.az.

exit codes  0 ok · 1 some files failed · 3 something was blocked by verification
"""

HELP_UNPACK = """\
examples
  textpress.py unpack ~/notes                # restore everything under it
  textpress.py unpack ~/notes -n             # dry run, writes nothing
  textpress.py unpack ~/notes -v             # per-file detail
  textpress.py unpack ~/notes --remove-source --force   # delete the .az afterwards

what it checks
  Each restored file against its .sha256 before anything is written. A mismatch prints
  BLOCK, writes nothing, and the run exits 3. With no .sha256 it restores the file anyway
  but prints WARN and counts it as unverified — a dedupe container can lose a byte and
  still decode, to the wrong text.

exit codes  0 ok · 1 some files failed · 3 something was blocked
"""

def add_folder_commands(sub):
    p = sub.add_parser(
        "pack", formatter_class=argparse.RawDescriptionHelpFormatter,
        help="compress every text file in a folder (originals kept)",
        description="Walk a folder and compress every text file in it. Nothing is deleted "
                    "and nothing is overwritten: each a.txt gets an a.txt.az beside it.",
        epilog=HELP_PACK,
    )
    p.add_argument("dir", metavar="FOLDER", help="folder to compress (subfolders included)")
    p.add_argument("-m", "--mode", default="auto", metavar="MODE",
                   help="compression mode (default: auto)")
    p.add_argument("-s", "--suffix", default=".az", metavar="SUFFIX",
                   help="suffix for the outputs (default .az)")
    p.add_argument("--force", action="store_true", help="redo files whose output already exists")
    p.add_argument("--no-recursive", action="store_true", help="only this folder, no subfolders")
    p.add_argument("--include-hidden", action="store_true",
                   help="also dotfiles and dot-folders")
    p.add_argument("--no-keep-time", action="store_true",
                   help="do not copy the original's mode/timestamps onto the output")
    p.add_argument("-n", "--dry-run", action="store_true",
                   help="measure and report, write nothing")
    p.add_argument("-v", "--verbose", action="store_true",
                   help="per-file sizes, plus every file skipped and why")
    p.add_argument("-q", "--quiet", action="store_true",
                   help="accepted for old scripts; success is already silent")
    p.add_argument("--json", action="store_true",
                   help="machine-readable summary on stdout")
    p.set_defaults(fn=cmd_pack)

    u = sub.add_parser(
        "unpack", formatter_class=argparse.RawDescriptionHelpFormatter,
        help="restore every compressed file in a folder (checked before writing)",
        description="Walk a folder and restore every .az it finds. Each restored file is "
                    "checked against the .sha256 the encoder wrote, and nothing is written "
                    "if that check fails.",
        epilog=HELP_UNPACK,
    )
    u.add_argument("dir", metavar="FOLDER", help="folder to restore")
    u.add_argument("-s", "--suffix", default=".az", metavar="SUFFIX",
                   help="suffix to look for (default .az)")
    u.add_argument("--force", action="store_true", help="overwrite existing files")
    u.add_argument("--no-recursive", action="store_true", help="only this folder")
    u.add_argument("--include-hidden", action="store_true",
                   help="also dotfiles and dot-folders")
    u.add_argument("--no-keep-time", action="store_true",
                   help="do not restore the original's mode/timestamps")
    u.add_argument("--remove-source", action="store_true",
                   help="after a verified restore, delete the .az (needs --force)")
    u.add_argument("-n", "--dry-run", action="store_true",
                   help="measure and report, write nothing")
    u.add_argument("-v", "--verbose", action="store_true",
                   help="per-file sizes, plus every file skipped and why")
    u.add_argument("-q", "--quiet", action="store_true",
                   help="accepted for old scripts; success is already silent")
    u.add_argument("--json", action="store_true",
                   help="machine-readable summary on stdout")
    u.set_defaults(fn=cmd_unpack)


def main(argv=None):
    p = argparse.ArgumentParser(
        prog="textpress.py",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description="TextPress — text compression in one file. Reversible: every mode "
                    "this tool writes can be decoded back to the exact same bytes.",
        epilog=HELP_EPILOG,
    )
    p.add_argument("-V", "--version", action="version", version="textpress.py 1.0")
    sub = p.add_subparsers(dest="cmd", required=True, metavar="COMMAND")

    # ---------------------------------------------------------------- encode
    e = sub.add_parser(
        "encode", aliases=["compress"],
        formatter_class=argparse.RawDescriptionHelpFormatter,
        help="compress a file (or a folder) — always writes a file",
        description="Compress one text file, or every text file in a folder.",
        epilog=HELP_ENCODE,
    )
    e.add_argument("path", nargs="?", metavar="FILE",
                   help="file to compress (or a folder: same as 'pack')")
    e.add_argument("-i", "--input", metavar="FILE", help="same as FILE")
    e.add_argument("-o", "--output", metavar="FILE",
                   help="where to write (default: FILE.az)")
    e.add_argument("-m", "--mode", default="auto", metavar="MODE",
                   help="compression mode (default: auto = smallest safe one)")
    e.add_argument("--allow-lossy", action="store_true",
                   help="permit a one-way mode, whose output cannot be restored")
    e.add_argument("--no-verify", action="store_true",
                   help="skip the decode check before writing (not recommended)")
    e.add_argument("--check-only", action="store_true",
                   help="verify FILE against --against and write nothing")
    e.add_argument("--info", action="store_true",
                   help="print what a compressed file contains and write nothing")
    e.add_argument("--against", metavar="ORIGINAL",
                   help="original file, for --check-only")
    e.add_argument("--no-sum", action="store_true", help="do not write the .sha256 sidecar")
    e.add_argument("--force", action="store_true", help="overwrite an existing output file")
    e.add_argument("-s", "--suffix", default=".az", metavar="SUFFIX",
                   help="folder mode: suffix for the outputs (default .az)")
    e.add_argument("--no-recursive", action="store_true", help="folder mode: top level only")
    e.add_argument("--include-hidden", action="store_true",
                   help="folder mode: include dotfiles and dot-folders")
    e.add_argument("-n", "--dry-run", action="store_true",
                   help="measure and report, write nothing")
    e.add_argument("-v", "--verbose", action="store_true", help="also list skipped files")
    e.add_argument("--json", action="store_true", help="machine-readable summary")
    e.add_argument("--no-keep-time", action="store_true",
                   help="do not copy the original's mode/timestamps onto the output")
    e.add_argument("-q", "--quiet", action="store_true",
                   help="accepted for old scripts; success is already silent")
    e.set_defaults(fn=cmd_encode)

    # ---------------------------------------------------------------- decode
    d = sub.add_parser(
        "decode", aliases=["decompress"],
        formatter_class=argparse.RawDescriptionHelpFormatter,
        help="restore a compressed file (or a folder) — always writes a file",
        description="Restore one compressed file, or every compressed file in a folder.",
        epilog=HELP_DECODE,
    )
    d.add_argument("path", nargs="?", metavar="FILE",
                   help="compressed file to restore (or a folder: same as 'unpack')")
    d.add_argument("-i", "--input", metavar="FILE", help="same as FILE")
    d.add_argument("-o", "--output", metavar="FILE",
                   help="where to write (default: the name without .az)")
    d.add_argument("-m", "--mode", metavar="MODE",
                   help="mode (default: read from the file's own header)")
    d.add_argument("--against", metavar="ORIGINAL",
                   help="original file to verify the restored bytes against")
    d.add_argument("--info", action="store_true",
                   help="print what the file contains and write nothing")
    d.add_argument("--no-verify", action="store_true", help="skip the verification step")
    d.add_argument("--force", action="store_true", help="overwrite an existing file")
    d.add_argument("-s", "--suffix", default=".az", metavar="SUFFIX",
                   help="folder mode: suffix to look for (default .az)")
    d.add_argument("--no-recursive", action="store_true", help="folder mode: top level only")
    d.add_argument("--include-hidden", action="store_true",
                   help="folder mode: include dotfiles and dot-folders")
    d.add_argument("-n", "--dry-run", action="store_true",
                   help="measure and report, write nothing")
    d.add_argument("--json", action="store_true", help="machine-readable summary")
    d.add_argument("--remove-source", action="store_true",
                   help="folder mode: after a verified restore, delete the compressed file")
    d.add_argument("--no-keep-time", action="store_true",
                   help="do not restore the original's mode/timestamps")
    d.add_argument("-v", "--verbose", action="store_true",
                   help="report the size and what was verified")
    d.add_argument("-q", "--quiet", action="store_true",
                   help="accepted for old scripts; success is already silent")
    d.set_defaults(fn=cmd_decode)

    # ---------------------------------------------------------------- folder
    add_folder_commands(sub)

    # ---------------------------------------------------------------- inspection
    c = sub.add_parser(
        "check", formatter_class=argparse.RawDescriptionHelpFormatter,
        help="does a compressed file restore to the original? prints MATCH/MISMATCH",
        description="Restore in memory and compare to the original. Writes nothing.",
        epilog=HELP_CHECK,
    )
    c.add_argument("path", nargs="?", metavar="COMPRESSED", help="compressed file")
    c.add_argument("-i", "--input", metavar="FILE", help="same as COMPRESSED")
    c.add_argument("--against", metavar="ORIGINAL", help="the original file to compare with")
    c.add_argument("-m", "--mode", metavar="MODE", help="force a mode instead of detecting it")
    c.add_argument("-q", "--quiet", action="store_true", help="print nothing, only set the exit code")
    c.set_defaults(fn=cmd_check)

    n = sub.add_parser(
        "info", formatter_class=argparse.RawDescriptionHelpFormatter,
        help="what is inside a compressed file? (mode, size, sha256)",
        description="Report the format, size and recorded hash of a compressed file. "
                    "Writes nothing.",
        epilog=HELP_INFO,
    )
    n.add_argument("path", nargs="?", metavar="COMPRESSED", help="compressed file")
    n.add_argument("-i", "--input", metavar="FILE", help="same as COMPRESSED")
    n.set_defaults(fn=cmd_info)

    sub.add_parser(
        "modes", formatter_class=argparse.RawDescriptionHelpFormatter,
        help="list every compression mode",
        description="Every mode this tool knows, which are reversible and which are one-way.",
        epilog=HELP_MODES,
    ).set_defaults(fn=cmd_modes)

    sub.add_parser(
        "selftest", formatter_class=argparse.RawDescriptionHelpFormatter,
        help="run the built-in round-trip tests",
        description="Round-trip every reversible mode, then pack a throwaway folder, delete "
                    "the originals, unpack it and compare bytes and metadata.",
        epilog=HELP_SELFTEST,
    ).set_defaults(fn=cmd_selftest)

    a = p.parse_args(argv)

    # `info` and `check` take exactly one file each, and nothing else; map the positional
    # onto --input for them here. encode/decode handle their own, because they also have to
    # tell "not given" apart from "-".
    if getattr(a, "fn", None) in (cmd_check, cmd_info):
        if not a.input:
            a.input = a.path
        if not a.input:
            p.error(f"{a.cmd}: give the compressed file, e.g. textpress.py {a.cmd} big.az")

    # Anything that is asked to delete data has to be told to, in so many words
    if getattr(a, "remove_source", False) and not a.force:
        p.error("--remove-source deletes the .az after restoring it — only use it together "
                "with --force, so a copied command cannot quietly destroy a backup")

    return a.fn(a)



if __name__ == "__main__":
    sys.exit(main())
