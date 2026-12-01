#!/usr/bin/env python3
"""TextPress ENCODE ONLY.

This file does one thing: compress a text file. It has no decode task — see
decode.py for that. Verification (decoding its own output and comparing it to the
input) happens internally, because nothing is written unless the result is
provably restorable.

    python3 encode.py -i big.txt -o big.az                 # auto (best of the reversible set)
    python3 encode.py -i big.txt -o big.az -m dedupe
    python3 encode.py -i big.txt -o big.az --no-sum        # skip the .sha256 sidecar
    cat big.txt | python3 encode.py -m gzip > big.az

Exit codes: 0 written & verified · 1 error · 2 usage · 3 verification failed (nothing written)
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
ENCODABLE = [m for m in MODES if MODES[m][3] is not None]   # reversible only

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
    """temp file + replace: an unverified or partial output can never appear."""
    if path == "-":
        sys.stdout.buffer.write(data)
        sys.stdout.flush()
        return
    d = os.path.dirname(os.path.abspath(path)) or "."
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".encode-", suffix=".tmp")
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


def steps_of(blob: str) -> list[str]:
    if blob.startswith("AUTO1:"):
        nl = blob.find("\n")
        return blob[6:nl].split(",") if nl > 0 else ["auto"]
    for tag, mode in TAGS.items():
        if blob.startswith(tag):
            return [mode]
    return ["unknown"]


def human(n: int) -> str:
    return f"{n:,}"


def encode(src: str, dst: str, mode: str, verify: bool, sidecar: bool,
           force: bool, quiet: bool) -> int:
    if mode not in MODES:
        print(f"error: unknown mode {mode!r} (choices: {', '.join(ENCODABLE)})", file=sys.stderr)
        return EXIT_ERR
    typ, fn, dec = MODES[mode][1], MODES[mode][2], MODES[mode][3]
    if dec is None:
        print(f"error: {mode!r} is {typ} — it cannot be decoded back, so this tool refuses it.\n"
              f"       encodable modes: {', '.join(ENCODABLE)}", file=sys.stderr)
        return EXIT_ERR
    if dst != "-" and os.path.exists(dst) and not force:
        print(f"error: {dst} exists — pass --force to overwrite", file=sys.stderr)
        return EXIT_ERR

    try:
        original = read_bytes(src)
        text = original.decode("utf-8")
    except UnicodeDecodeError as e:
        print(f"error: input is not valid UTF-8 text (byte {e.start}) — this tool is text-only",
              file=sys.stderr)
        return EXIT_ERR
    except OSError as e:
        print(f"error: {e}", file=sys.stderr)
        return EXIT_ERR

    t0 = time.perf_counter()
    try:
        packed_text = fn(text)
    except Exception as e:                                    # noqa: BLE001
        print(f"error: {mode} failed: {e}", file=sys.stderr)
        return EXIT_ERR
    packed = packed_text.encode()
    ms = (time.perf_counter() - t0) * 1000

    if verify:                                   # the gate, before anything touches disk
        try:
            restored = dec(packed_text)
        except Exception as e:                                # noqa: BLE001
            print(f"error: verification failed — output does not decode: {e}\n"
                  f"       nothing was written to {dst}", file=sys.stderr)
            return EXIT_MISMATCH
        if restored != text:
            print(f"error: verification failed — decoded output != input "
                  f"({len(restored)} vs {len(text)} chars)\n"
                  f"       nothing was written to {dst}", file=sys.stderr)
            return EXIT_MISMATCH

    write_atomic(dst, packed)
    side = None
    if sidecar and dst != "-":
        meta = {"codec": "textpress/1", "mode": mode, "steps": steps_of(packed_text),
                "original_bytes": len(original), "original_sha256": sha256(original),
                "packed_bytes": len(packed), "packed_sha256": sha256(packed),
                "created": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        side = dst + ".sha256"
        write_atomic(side, (json.dumps(meta, indent=2) + "\n").encode())

    saved = (1 - len(packed) / len(original)) * 100 if original else 0.0
    if not quiet:
        print(json.dumps({"task": "encode", "mode": mode, "type": typ, "verified": verify,
                          "steps": steps_of(packed_text), "input_bytes": len(original),
                          "output_bytes": len(packed), "saved_percent": round(saved, 2),
                          "ms": round(ms, 1), "sidecar": side}), file=sys.stderr)
        print(f"# encode {mode} ({typ}): {human(len(original))} -> {human(len(packed))} bytes, "
              f"saved {saved:.1f}% in {ms/1000:.2f}s — "
              f"{'round-trip verified' if verify else 'NOT verified'}", file=sys.stderr)
    return EXIT_OK


def main(argv=None) -> int:
    p = argparse.ArgumentParser(
        prog="encode.py",
        description="TextPress — encode only. Compresses a text file and writes it only after "
                    "decoding it back to check it matches the input.",
        epilog="Exit codes: 0 ok · 1 error · 2 usage · 3 verification failed. Decoding lives in decode.py.",
    )
    p.add_argument("-i", "--input", default="-", help="input file (default: stdin)")
    p.add_argument("-o", "--output", default="-", help="output file (default: stdout)")
    p.add_argument("-m", "--mode", default="auto", choices=ENCODABLE,
                   help="reversible mode (default: auto = smallest of the safe set)")
    p.add_argument("--no-verify", action="store_true", help="skip the round-trip check (not recommended)")
    p.add_argument("--no-sum", action="store_true", help="do not write the .sha256 sidecar")
    p.add_argument("--force", action="store_true", help="overwrite an existing output file")
    p.add_argument("-q", "--quiet", action="store_true", help="only the summary line")
    a = p.parse_args(argv)
    return encode(a.input, a.output, a.mode, not a.no_verify, not a.no_sum, a.force, a.quiet)


if __name__ == "__main__":
    sys.exit(main())
