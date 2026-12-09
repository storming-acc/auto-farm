#!/usr/bin/env python3
"""TextPress — a tool specifically for compressing text.

Usage:
  python text_compressor.py "hello world hello world" -m gzip
  python text_compressor.py input.txt -m smart-clean -o output.txt
  cat input.txt | python text_compressor.py -m lzw
  python text_compressor.py compressed.txt -m gzip --decompress
  python text_compressor.py input.txt --compare
  python text_compressor.py --list

Modes (lossless / reversible / lossy) mirror the web app in index.html.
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

def main():
    p = argparse.ArgumentParser(description="TextPress — compress text (specifically, beautifully).")
    p.add_argument("input", nargs="?", help="Input file (omit to read stdin)")
    p.add_argument("text", nargs="?", help="Literal text (if no file given)")
    p.add_argument("-m", "--mode", default="smart-clean", choices=list(MODES), help="Compression mode")
    p.add_argument("-o", "--output", help="Output file (default: stdout)")
    p.add_argument("--decompress", action="store_true", help="Decompress instead (reversible modes only)")
    p.add_argument("--compare", action="store_true", help="Run all modes and rank by size")
    p.add_argument("--list", action="store_true", help="List modes and exit")
    args = p.parse_args()
    if args.list:
        for k, (g, t, _, dec) in MODES.items():
            print(f"  {k:20s} [{g:8s} {t:10s}] decompress={bool(dec)}")
        return
    if args.input and args.text is None:
        try: data = open(args.input, encoding="utf-8").read()
        except FileNotFoundError: data = args.input  # treat as literal text
    elif args.text is not None: data = args.text
    elif args.input: data = args.input
    else: data = sys.stdin.read()
    if args.compare:
        rows = []
        for k, (g, t, fn, _) in MODES.items():
            try: rows.append((len(fn(data).encode()), k, t, fn(data)))
            except Exception as e: rows.append((10**18, k, t, f"ERROR: {e}"))
        rows.sort()
        orig = len(data.encode())
        print(f"{'mode':20s} {'type':12s} {'bytes':>8s} {'saved':>8s}")
        for b, k, t, _ in rows:
            saved = f"{(1 - b / orig) * 100:.1f}%" if orig and b < 10**17 else "—"
            print(f"{k:20s} {t:12s} {b:8d} {saved:>8s}")
        return
    group, typ, fn, dec = MODES[args.mode]
    try:
        out = dec(data) if args.decompress else fn(data)
    except Exception as e:
        print(f"error: {e}", file=sys.stderr); sys.exit(1)
    if args.output: open(args.output, "w", encoding="utf-8").write(out)
    else: print(out, end="" if out.endswith("\n") else "\n")
    a, b = stats(data), stats(out)
    saved = (1 - b["bytes"] / a["bytes"]) * 100 if a["bytes"] else 0
    print(f"# {args.mode} ({typ}): {a['bytes']} -> {b['bytes']} bytes, saved {saved:.1f}%", file=sys.stderr)

if __name__ == "__main__":
    main()
