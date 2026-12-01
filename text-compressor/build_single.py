#!/usr/bin/env python3
"""Builds textpress.py — a single-file, dependency-free version of the tool.

    python3 build_single.py

The engine is copied verbatim from text_compressor.py (up to its main()), so the two can
never drift: edit text_compressor.py, re-run this, and textpress.py is regenerated.
"""
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))

HEADER = '''#!/usr/bin/env python3
"""TextPress — text compression in one file. Nothing to install, no other file needed.

    python3 textpress.py encode -i big.txt -o big.az          # auto (picks the best setting)
    python3 textpress.py encode -i big.txt -o big.az -m dedupe
    python3 textpress.py decode -i big.az -o back.txt         # verified against big.az.sha256
    python3 textpress.py decode -i big.az -o back.txt --against big.txt
    python3 textpress.py check  -i big.az --against big.txt   # compare only, writes nothing
    python3 textpress.py info   -i big.az                     # what mode/chain was used
    python3 textpress.py modes                                # list modes
    python3 textpress.py selftest

Nothing is written unless verification passes. Exit codes: 0 ok, 1 error, 2 usage,
3 verification mismatch.

Generated from text_compressor.py by build_single.py — do not edit by hand.
"""
'''

CLI = '''

# ====================================================================== CLI
import argparse


def _read(path):
    if path == "-":
        return sys.stdin.buffer.read()
    with open(path, "rb") as f:
        return f.read()


def _write_atomic(path, data):
    import tempfile
    if path == "-":
        sys.stdout.buffer.write(data)
        sys.stdout.flush()
        return
    d = os.path.dirname(os.path.abspath(path)) or "."
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".textpress-", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _detect(blob):
    tags = {"AUTO1:": "auto", "LINEDUP1\\n": "dedupe", "LZ77:": "lz77",
            "HUFFMANv1\\n": "huffman", "LZWv1\\n": "lzw", "RLE:": "rle",
            "GZIP:": "gzip", "DICTv1\\n": "dictionary"}
    for tag, mode in tags.items():
        if blob.startswith(tag):
            return mode
    return None


def _sidecar_path(p):
    return p + ".sha256"


def _write_sidecar(out, original, packed, mode, steps):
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
    p = _sidecar_path(out)
    _write_atomic(p, (_json.dumps(meta, indent=2) + "\\n").encode())
    return p


def _steps_of(blob):
    if blob.startswith("AUTO1:"):
        nl = blob.find("\\n")
        return blob[6:nl].split(",") if nl > 0 else ["auto"]
    m = _detect(blob)
    return [m] if m else ["unknown"]


def cmd_encode(a):
    if a.mode not in MODES:
        print(f"error: unknown mode {a.mode!r} (try: python3 textpress.py modes)", file=sys.stderr)
        return 1
    typ, fn, dec = MODES[a.mode][1], MODES[a.mode][2], MODES[a.mode][3]
    if dec is None:
        print(f"error: {a.mode!r} is {typ} — not reversible, refusing to write it", file=sys.stderr)
        return 1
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
    if not a.no_verify:
        try:
            restored = dec(packed_text)
        except Exception as e:                                  # noqa: BLE001
            print(f"error: verification failed — output does not decode: {e}\\n"
                  f"       nothing was written to {a.output}", file=sys.stderr)
            return 3
        if restored != text:
            print(f"error: verification failed — decoded output != input\\n"
                  f"       nothing was written to {a.output}", file=sys.stderr)
            return 3
    _write_atomic(a.output, packed)
    if not a.no_sum:
        _write_sidecar(a.output, original, packed, a.mode, _steps_of(packed_text))
    saved = (1 - len(packed) / len(original)) * 100 if original else 0.0
    if not a.quiet:
        print(f"{len(original):,} -> {len(packed):,} bytes  saved {saved:.1f}%  "
              f"mode={a.mode} steps={','.join(_steps_of(packed_text))}  {ms/1000:.2f}s  "
              f"{'verified' if not a.no_verify else 'UNVERIFIED'}", file=sys.stderr)
    return 0


def cmd_decode(a):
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
        print(f"error: decode failed: {e}\\n       nothing was written to {a.output}", file=sys.stderr)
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
            print(f"error: verification failed — restored file does not match {truth}\\n"
                  f"       expected {expected}\\n       got      {got}\\n"
                  f"       nothing was written to {a.output}", file=sys.stderr)
            return 3
        verdict = f"verified against {truth}"
    else:
        verdict = "no SHA-256 on record — unverified"
    _write_atomic(a.output, restored)
    if not a.quiet:
        print(f"{len(blob):,} -> {len(restored):,} bytes  mode={mode}  {verdict}", file=sys.stderr)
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


def cmd_selftest(_a):
    cases = ["", "a", "hello world hello world", "line1\\nline2\\nline1\\n",
             "Unicode \\u2713 \\u00e9 \\u65e5\\u672c\\u8a9e", "x" * 3000,
             "\\n".join(f"row {i % 7}" for i in range(500))]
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
    print(f"selftest: {total - bad}/{total} round-trips passed")
    return 0 if bad == 0 else 3


def main(argv=None):
    p = argparse.ArgumentParser(prog="textpress.py",
                                description="TextPress — text compression in one file.")
    sub = p.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("encode", help="compress (verified before writing)")
    e.add_argument("-i", "--input", default="-")
    e.add_argument("-o", "--output", default="-")
    e.add_argument("-m", "--mode", default="auto")
    e.add_argument("--no-verify", action="store_true")
    e.add_argument("--no-sum", action="store_true")
    e.add_argument("--force", action="store_true")
    e.add_argument("-q", "--quiet", action="store_true", help="no summary line")
    e.set_defaults(fn=cmd_encode)
    d = sub.add_parser("decode", help="restore (verified against the original's SHA-256)")
    d.add_argument("-i", "--input", default="-")
    d.add_argument("-o", "--output", default="-")
    d.add_argument("-m", "--mode")
    d.add_argument("--against")
    d.add_argument("--no-verify", action="store_true")
    d.add_argument("--force", action="store_true")
    d.add_argument("-q", "--quiet", action="store_true", help="no summary line")
    d.set_defaults(fn=cmd_decode)
    c = sub.add_parser("check", help="compare a compressed file to the original, writes nothing")
    c.add_argument("-i", "--input", required=True)
    c.add_argument("--against", required=True)
    c.add_argument("-m", "--mode")
    c.set_defaults(fn=cmd_check)
    n = sub.add_parser("info", help="inspect a compressed file")
    n.add_argument("-i", "--input", required=True)
    n.set_defaults(fn=cmd_info)
    sub.add_parser("modes", help="list modes").set_defaults(fn=cmd_modes)
    sub.add_parser("selftest", help="run the round-trip matrix").set_defaults(fn=cmd_selftest)
    a = p.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
'''


def main():
    src = open(os.path.join(HERE, "text_compressor.py"), encoding="utf-8").read()
    cut = src.index("def main():")
    engine = src[:cut].rstrip() + "\n"
    engine = engine.replace(
        "import argparse, base64, gzip, heapq, io, json, re, sys, zlib",
        "import argparse, base64, gzip, heapq, io, json, os, re, sys, zlib")
    engine = re.sub(r'^#!.*?\n', "", engine)                              # shebang
    engine = re.sub(r'^"""TextPress.*?"""\n', "", engine, flags=re.S)   # module docstring
    # the header docstring must stay first, so the __future__ import moves below it
    # strip the old usage block and any 'Usage:' examples that point at text_compressor.py
    engine = re.sub(r'^\s*Usage:.*?\n\n', "", engine, flags=re.S | re.M)
    for bad in ('python text_compressor.py', 'python3 text_compressor.py'):
        engine = "\n".join(l for l in engine.split("\n") if bad not in l)
    engine = re.sub(r'\n{3,}', "\n\n", engine)
    engine = engine.replace("from __future__ import annotations\n", "", 1)
    engine = "from __future__ import annotations\n\n" + engine.lstrip("\n")
    out = HEADER + "\n" + engine + CLI
    path = os.path.join(HERE, "textpress.py")
    with open(path, "w", encoding="utf-8") as f:
        f.write(out)
    print(f"wrote {path} ({len(out):,} chars, {len(out.splitlines()):,} lines)")


if __name__ == "__main__":
    main()
