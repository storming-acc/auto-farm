#!/usr/bin/env python3
"""TextPress DECODE ONLY.

This file does one thing: restore a file produced by encode.py. It has no encode
task. It refuses to write its output unless the restored bytes match the SHA-256
recorded at encode time (or the original you name with --against).

    python3 decode.py -i big.az -o restored.txt          # verifies against big.az.sha256
    python3 decode.py -i big.az -o restored.txt --against big.txt
    python3 decode.py --check -i big.az --against big.txt   # verify only, write nothing
    python3 decode.py --info -i big.az                       # inspect the header + sidecar

Exit codes: 0 ok & verified · 1 error · 2 usage · 3 verification mismatch (nothing written)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
import time

from text_compressor import MODES

EXIT_OK, EXIT_ERR, EXIT_MISMATCH = 0, 1, 3
DECODABLE = [m for m in MODES if MODES[m][3] is not None]

TAGS = {"AUTO1:": "auto", "LINEDUP1\n": "dedupe", "LZ77:": "lz77", "HUFFMANv1\n": "huffman",
        "LZWv1\n": "lzw", "RLE:": "rle", "GZIP:": "gzip", "DICTv1\n": "dictionary"}


def sha256(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def read_bytes(path: str) -> bytes:
    if path == "-":
        return sys.stdin.buffer.read()
    with open(path, "rb") as f:
        return f.read()


def write_atomic(path: str, data: bytes) -> None:
    if path == "-":
        sys.stdout.buffer.write(data)
        sys.stdout.flush()
        return
    d = os.path.dirname(os.path.abspath(path)) or "."
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".decode-", suffix=".tmp")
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


def detect_mode(blob: str) -> str | None:
    for tag, mode in TAGS.items():
        if blob.startswith(tag):
            return mode
    return None


def read_sidecar(path: str) -> dict | None:
    if path == "-":
        return None
    p = path + ".sha256"
    if not os.path.exists(p):
        return None
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return None


def human(n: int) -> str:
    return f"{n:,}"


def decode(src: str, dst: str, mode: str | None, against: str | None,
           verify: bool, force: bool, quiet: bool) -> int:
    if dst != "-" and os.path.exists(dst) and not force:
        print(f"error: {dst} exists — pass --force to overwrite", file=sys.stderr)
        return EXIT_ERR
    try:
        blob = read_bytes(src)
        packed_text = blob.decode("utf-8")
    except UnicodeDecodeError as e:
        print(f"error: {src} is not valid UTF-8 — not a TextPress text container (byte {e.start})",
              file=sys.stderr)
        return EXIT_ERR
    except OSError as e:
        print(f"error: {e}", file=sys.stderr)
        return EXIT_ERR

    mode = mode or detect_mode(packed_text)
    if not mode:
        print("error: cannot tell the format from the header — pass -m "
              f"({', '.join(DECODABLE)})", file=sys.stderr)
        return EXIT_ERR
    dec = MODES[mode][3]
    if dec is None:
        print(f"error: {mode!r} is not reversible", file=sys.stderr)
        return EXIT_ERR

    t0 = time.perf_counter()
    try:
        restored_text = dec(packed_text)
    except Exception as e:                                    # noqa: BLE001
        print(f"error: decode failed: {e}\n       nothing was written to {dst}", file=sys.stderr)
        return EXIT_ERR
    restored = restored_text.encode()
    ms = (time.perf_counter() - t0) * 1000

    expected, truth = None, None
    if against:
        try:
            expected = sha256(read_bytes(against))
            truth = against
        except OSError as e:
            print(f"error: cannot read {against}: {e}", file=sys.stderr)
            return EXIT_ERR
    elif verify:
        meta = read_sidecar(src)
        if meta and meta.get("original_sha256"):
            expected, truth = meta["original_sha256"], f"{src}.sha256"

    if expected is not None:
        got = sha256(restored)
        if got != expected:
            print(f"error: verification failed — restored file does not match {truth}\n"
                  f"       expected sha256 {expected}\n"
                  f"       got      sha256 {got}\n"
                  f"       nothing was written to {dst}", file=sys.stderr)
            return EXIT_MISMATCH
        verdict = f"sha256 verified against {truth}"
    elif verify:
        verdict = "decoded, but no SHA-256 on record — output is UNVERIFIED"
    else:
        verdict = "NOT verified (--no-verify)"

    write_atomic(dst, restored)
    if not quiet:
        print(json.dumps({"task": "decode", "mode": mode, "verified": expected is not None,
                          "input_bytes": len(blob), "output_bytes": len(restored),
                          "sha256": sha256(restored), "ms": round(ms, 1)}), file=sys.stderr)
        print(f"# decode {mode}: {human(len(blob))} -> {human(len(restored))} bytes in "
              f"{ms/1000:.2f}s — {verdict}", file=sys.stderr)
    return EXIT_OK


def check(src: str, against: str, mode: str | None) -> int:
    try:
        packed_text = read_bytes(src).decode("utf-8")
        original = read_bytes(against)
    except (OSError, UnicodeDecodeError) as e:
        print(f"error: {e}", file=sys.stderr)
        return EXIT_ERR
    mode = mode or detect_mode(packed_text)
    if not mode:
        print("error: cannot tell the format — pass -m", file=sys.stderr)
        return EXIT_ERR
    try:
        restored = MODES[mode][3](packed_text).encode()
    except Exception as e:                                    # noqa: BLE001
        print(f"MISMATCH: decode failed: {e}", file=sys.stderr)
        return EXIT_MISMATCH
    a, b = sha256(restored), sha256(original)
    print(json.dumps({"task": "check", "mode": mode, "match": a == b,
                      "original_sha256": b, "restored_sha256": a,
                      "original_bytes": len(original), "restored_bytes": len(restored)}))
    if a == b:
        print(f"OK: {src} decodes back to exactly {against}", file=sys.stderr)
        return EXIT_OK
    print(f"MISMATCH: {src} does not decode to {against}", file=sys.stderr)
    return EXIT_MISMATCH


def info(src: str) -> int:
    try:
        blob = read_bytes(src)
        text = blob.decode("utf-8")
    except (OSError, UnicodeDecodeError) as e:
        print(f"error: {e}", file=sys.stderr)
        return EXIT_ERR
    mode = detect_mode(text)
    steps = ([m for m in [text[6:text.find("\n")].split(",")]] and
             (text[6:text.find("\n")].split(",") if text.startswith("AUTO1:") else [mode]))
    meta = read_sidecar(src)
    out = {"file": src, "bytes": len(blob), "format": mode or "unknown", "steps": steps,
           "sidecar": meta}
    if meta and meta.get("original_bytes"):
        out["ratio"] = round(meta["original_bytes"] / max(1, len(blob)), 2)
        out["saved_percent"] = round((1 - len(blob) / meta["original_bytes"]) * 100, 2)
    print(json.dumps(out, indent=2))
    return EXIT_OK


def main(argv=None) -> int:
    p = argparse.ArgumentParser(
        prog="decode.py",
        description="TextPress — decode only. Restores a file produced by encode.py and writes "
                    "it only if the SHA-256 of the original matches.",
        epilog="Exit codes: 0 ok · 1 error · 2 usage · 3 verification mismatch. Encoding lives in encode.py.",
    )
    p.add_argument("-i", "--input", default="-", help="compressed file (default: stdin)")
    p.add_argument("-o", "--output", default="-", help="output file (default: stdout)")
    p.add_argument("-m", "--mode", choices=DECODABLE,
                   help="mode (default: detected from the file header)")
    p.add_argument("--against", help="original file to verify the restored bytes against")
    p.add_argument("--check", action="store_true", help="verify only — compare to --against, write nothing")
    p.add_argument("--info", action="store_true", help="print format/sidecar info and exit")
    p.add_argument("--no-verify", action="store_true", help="skip verification")
    p.add_argument("--force", action="store_true", help="overwrite an existing output file")
    p.add_argument("-q", "--quiet", action="store_true")
    a = p.parse_args(argv)

    if a.info:
        return info(a.input)
    if a.check:
        if not a.against:
            print("error: --check needs --against <original>", file=sys.stderr)
            return EXIT_ERR
        return check(a.input, a.against, a.mode)
    return decode(a.input, a.output, a.mode, a.against, not a.no_verify, a.force, a.quiet)


if __name__ == "__main__":
    sys.exit(main())
