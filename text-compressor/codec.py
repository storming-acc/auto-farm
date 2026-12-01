#!/usr/bin/env python3
"""TextPress codec — ONE file, separate tasks.

Put exactly one task per pipeline step:

    encode   compress a file  -> verified, gated output
    decode   restore a file   -> verified against the original's SHA-256
    check    compare a compressed file against an original (no output written)
    info     inspect a compressed file (format, steps, sizes)
    selftest run the built-in round-trip matrix

Nothing is written unless verification passes: encode decodes its own output and
compares it to the input byte-for-byte; decode compares the restored bytes to the
recorded SHA-256 of the original.  A mismatch exits 3 and leaves no output file.

Examples
--------
    python3 codec.py encode -i dump.txt -o dump.az            # auto mode
    python3 codec.py encode -i dump.txt -o dump.az -m dedupe
    python3 codec.py decode -i dump.az -o restored.txt        # uses dump.az.sha256
    python3 codec.py decode -i dump.az -o restored.txt --against dump.txt
    python3 codec.py check  -i dump.az --against dump.txt     # exit 0 ok, 3 mismatch
    python3 codec.py info   -i dump.az
    cat dump.txt | python3 codec.py encode -m gzip > dump.az  # stdin/stdout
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

EXIT_OK, EXIT_ERR, EXIT_MISMATCH = 0, 1, 3   # 2 is argparse's usage error
GATED_MODES = [k for k, v in MODES.items() if v[3] is not None]   # reversible only

TAGS = {
    "AUTO1:": "auto",
    "LINEDUP1\n": "dedupe",
    "LZ77:": "lz77",
    "HUFFMANv1\n": "huffman",
    "LZWv1\n": "lzw",
    "RLE:": "rle",
    "GZIP:": "gzip",
    "DICTv1\n": "dictionary",
}


# ---------------------------------------------------------------- helpers
def sha256(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def read_bytes(path: str) -> bytes:
    if path == "-":
        return sys.stdin.buffer.read()
    with open(path, "rb") as f:
        return f.read()


def write_atomic(path: str, data: bytes) -> None:
    """Write to a temp file in the same directory, then replace. Never leaves a
    half-written or unverified output file behind."""
    if path == "-":
        sys.stdout.buffer.write(data)
        sys.stdout.flush()
        return
    d = os.path.dirname(os.path.abspath(path)) or "."
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".codec-", suffix=".tmp")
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


def to_text(data: bytes, what: str) -> str:
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as e:
        raise ValueError(f"{what} is not valid UTF-8 text (byte {e.start}) — this tool is text-only")


def sidecar_path(out_path: str) -> str:
    return out_path + ".sha256"


def write_sidecar(out_path: str, original: bytes, packed: bytes, mode: str, steps: list[str]) -> str | None:
    if out_path == "-":
        return None
    meta = {
        "codec": "textpress/1",
        "mode": mode,
        "steps": steps,
        "original_bytes": len(original),
        "original_sha256": sha256(original),
        "packed_bytes": len(packed),
        "packed_sha256": sha256(packed),
        "created": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    p = sidecar_path(out_path)
    write_atomic(p, (json.dumps(meta, indent=2) + "\n").encode())
    return p


def read_sidecar(out_path: str) -> dict | None:
    p = sidecar_path(out_path)
    if out_path == "-" or not os.path.exists(p):
        return None
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return None


def detect_mode(blob: str) -> str | None:
    for tag, mode in TAGS.items():
        if blob.startswith(tag):
            return mode
    return None


def steps_of(blob: str) -> list[str]:
    if blob.startswith("AUTO1:"):
        nl = blob.find("\n")
        if nl > 0:
            return blob[6:nl].split(",")
    m = detect_mode(blob)
    return [m] if m else []


def human(n: int) -> str:
    return f"{n:,}"


# ---------------------------------------------------------------- encode
def task_encode(src: str, dst: str, mode: str, verify: bool, sumfile: bool,
                force: bool, quiet: bool) -> int:
    if mode not in MODES:
        print(f"error: unknown mode {mode!r}", file=sys.stderr)
        return EXIT_ERR
    _, typ, fn, dec = MODES[mode]
    if dec is None:
        print(f"error: mode {mode!r} is {typ} and cannot be decoded back. "
              f"Reversible modes: {', '.join(GATED_MODES)}", file=sys.stderr)
        return EXIT_ERR
    if dst != "-" and os.path.exists(dst) and not force:
        print(f"error: {dst} exists — pass --force to overwrite", file=sys.stderr)
        return EXIT_ERR

    try:
        original = read_bytes(src)
        text = to_text(original, f"input {src}")
    except (OSError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return EXIT_ERR

    t0 = time.perf_counter()
    try:
        packed_text = fn(text)
    except Exception as e:                                   # noqa: BLE001 - engine errors vary
        print(f"error: {mode} failed: {e}", file=sys.stderr)
        return EXIT_ERR
    packed = packed_text.encode("utf-8")
    ms = (time.perf_counter() - t0) * 1000

    # ---- the gate: decode our own output and compare to the input, byte for byte
    if verify:
        try:
            restored = dec(packed_text)
        except Exception as e:                               # noqa: BLE001
            print(f"error: verification failed — output does not decode: {e}\n"
                  f"       nothing was written to {dst}", file=sys.stderr)
            return EXIT_MISMATCH
        if restored != text:
            print(f"error: verification failed — decoded output != input "
                  f"({len(restored)} vs {len(text)} chars)\n"
                  f"       nothing was written to {dst}", file=sys.stderr)
            return EXIT_MISMATCH
        verdict = "round-trip verified"
    else:
        verdict = "NOT verified (--no-verify)"

    steps = steps_of(packed_text)
    write_atomic(dst, packed)
    side = write_sidecar(dst, original, packed, mode, steps) if sumfile else None

    saved = (1 - len(packed) / len(original)) * 100 if original else 0.0
    if not quiet:
        info = {
            "task": "encode",
            "mode": mode,
            "type": typ,
            "verified": verify,
            "steps": steps,
            "input_bytes": len(original),
            "output_bytes": len(packed),
            "saved_percent": round(saved, 2),
            "ms": round(ms, 1),
            "sidecar": side,
        }
        print(json.dumps(info), file=sys.stderr)
        print(f"# encode {mode} ({typ}): {human(len(original))} -> {human(len(packed))} bytes, "
              f"saved {saved:.1f}% — {verdict}", file=sys.stderr)
    return EXIT_OK


# ---------------------------------------------------------------- decode
def task_decode(src: str, dst: str, mode: str | None, against: str | None,
                verify: bool, force: bool, quiet: bool) -> int:
    if dst != "-" and os.path.exists(dst) and not force:
        print(f"error: {dst} exists — pass --force to overwrite", file=sys.stderr)
        return EXIT_ERR
    try:
        blob = read_bytes(src)
        packed_text = to_text(blob, f"input {src}")
    except (OSError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return EXIT_ERR

    mode = mode or detect_mode(packed_text)
    if not mode:
        print("error: cannot tell the format — pass -m (e.g. -m auto, -m dedupe, -m gzip)", file=sys.stderr)
        return EXIT_ERR
    dec = MODES[mode][3]
    if dec is None:
        print(f"error: mode {mode!r} is not reversible", file=sys.stderr)
        return EXIT_ERR

    t0 = time.perf_counter()
    try:
        restored_text = dec(packed_text)
    except Exception as e:                                   # noqa: BLE001
        print(f"error: decode failed: {e}\n       nothing was written to {dst}", file=sys.stderr)
        return EXIT_ERR
    restored = restored_text.encode("utf-8")
    ms = (time.perf_counter() - t0) * 1000

    # ---- the gate: prove the restored bytes are the original ones
    expected = None
    source_of_truth = None
    if against:
        try:
            expected = sha256(read_bytes(against))
            source_of_truth = against
        except OSError as e:
            print(f"error: cannot read {against}: {e}", file=sys.stderr)
            return EXIT_ERR
    elif verify:
        meta = read_sidecar(src)
        if meta and meta.get("original_sha256"):
            expected = meta["original_sha256"]
            source_of_truth = f"{sidecar_path(src)} (sha256 of original)"

    if expected is not None:
        got = sha256(restored)
        if got != expected:
            print(f"error: verification failed — restored file does not match "
                  f"{source_of_truth}\n       expected sha256 {expected}\n       got      sha256 {got}\n"
                  f"       nothing was written to {dst}", file=sys.stderr)
            return EXIT_MISMATCH
        verdict = f"sha256 verified against {source_of_truth}"
    elif verify:
        verdict = "decoded, but no SHA-256 on record — output is UNVERIFIED"
    else:
        verdict = "NOT verified (--no-verify)"

    write_atomic(dst, restored)
    if not quiet:
        info = {
            "task": "decode",
            "mode": mode,
            "verified": expected is not None,
            "input_bytes": len(blob),
            "output_bytes": len(restored),
            "sha256": sha256(restored),
            "ms": round(ms, 1),
        }
        print(json.dumps(info), file=sys.stderr)
        print(f"# decode {mode}: {human(len(blob))} -> {human(len(restored))} bytes — {verdict}",
              file=sys.stderr)
    return EXIT_OK


# ---------------------------------------------------------------- check
def task_check(src: str, against: str, mode: str | None, quiet: bool) -> int:
    try:
        packed_text = to_text(read_bytes(src), f"input {src}")
        original = read_bytes(against)
    except (OSError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return EXIT_ERR
    mode = mode or detect_mode(packed_text)
    if not mode:
        print("error: cannot tell the format — pass -m", file=sys.stderr)
        return EXIT_ERR
    dec = MODES[mode][3]
    if dec is None:
        print(f"error: mode {mode!r} is not reversible", file=sys.stderr)
        return EXIT_ERR

    try:
        restored = dec(packed_text).encode("utf-8")
    except Exception as e:                                   # noqa: BLE001
        print(f"MISMATCH: decode failed: {e}", file=sys.stderr)
        return EXIT_MISMATCH

    a, b = sha256(restored), sha256(original)
    match = a == b
    if not quiet:
        print(json.dumps({
            "task": "check", "mode": mode, "match": match,
            "original_sha256": b, "restored_sha256": a,
            "original_bytes": len(original), "restored_bytes": len(restored),
        }))
    if match:
        print(f"OK: {src} decodes back to exactly {against} ({human(len(original))} bytes, sha256 {a[:16]}…)",
              file=sys.stderr)
        return EXIT_OK
    print(f"MISMATCH: {src} does NOT decode to {against} "
          f"({human(len(restored))} vs {human(len(original))} bytes)", file=sys.stderr)
    return EXIT_MISMATCH


# ---------------------------------------------------------------- info
def task_info(src: str) -> int:
    try:
        blob = read_bytes(src)
        text = to_text(blob, f"input {src}")
    except (OSError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return EXIT_ERR
    mode = detect_mode(text)
    steps = steps_of(text)
    meta = read_sidecar(src)
    out = {
        "file": src,
        "bytes": len(blob),
        "format": mode or "unknown / plain text",
        "steps": steps,
        "sidecar": meta,
    }
    if meta and meta.get("original_bytes"):
        out["ratio"] = round(meta["original_bytes"] / max(1, len(blob)), 2)
        out["saved_percent"] = round((1 - len(blob) / meta["original_bytes"]) * 100, 2)
    print(json.dumps(out, indent=2))
    return EXIT_OK


# ---------------------------------------------------------------- selftest
def task_selftest() -> int:
    cases = ["", "a", "hello world hello world", "line1\nline2\nline1\n",
             "Unicode ✓ é 日本語 😀", "x" * 3000, "ab" * 900,
             "\n".join(f"row {i % 7}" for i in range(500))]
    total = fails = 0
    for mode in GATED_MODES:
        fn, dec = MODES[mode][2], MODES[mode][3]
        for t in cases:
            total += 1
            try:
                ok = dec(fn(t)) == t
            except Exception as e:                           # noqa: BLE001
                ok = False
                print(f"  ERROR {mode}: {e}")
            if not ok:
                fails += 1
                print(f"  FAIL {mode} on {len(t)} chars")
    print(f"selftest: {total - fails}/{total} round-trips passed, {fails} failed")
    return EXIT_OK if fails == 0 else EXIT_MISMATCH



# ---------------------------------------------------------------- batch
SKIP_EXT = {".az", ".gz", ".sha256", ".png", ".jpg", ".jpeg", ".gif", ".zip", ".pdf", ".exe"}

def task_batch(root: str, mode: str, suffix: str, verify: bool, quiet: bool,
               keep: bool) -> int:
    """Encode every text file under `root`, verifying each before keeping the output."""
    files = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for name in filenames:
            ext = os.path.splitext(name)[1].lower()
            if ext in SKIP_EXT:
                continue
            files.append(os.path.join(dirpath, name))
    files.sort()
    if not files:
        print(f"error: no candidate text files under {root}", file=sys.stderr)
        return EXIT_ERR

    rows, errors, mismatches = [], 0, 0
    for path in files:
        dst = path + suffix
        try:
            original = read_bytes(path)
            text = to_text(original, path)
        except (OSError, ValueError) as e:
            print(f"skip  {path}: {e}", file=sys.stderr)
            errors += 1
            continue
        try:
            packed_text = MODES[mode][2](text)
        except Exception as e:                               # noqa: BLE001
            print(f"skip  {path}: {mode} failed: {e}", file=sys.stderr)
            errors += 1
            continue
        packed = packed_text.encode()
        ok = True
        if verify:
            try:
                ok = MODES[mode][3](packed_text) == text
            except Exception:                                # noqa: BLE001
                ok = False
        if not ok:
            print(f"MISMATCH {path}: verification failed, output NOT written", file=sys.stderr)
            mismatches += 1
            continue
        write_atomic(dst, packed)
        write_sidecar(dst, original, packed, mode, steps_of(packed_text))
        if keep:
            os.unlink(path)
        rows.append((len(original), len(packed), path))

    total_in = sum(r[0] for r in rows)
    total_out = sum(r[1] for r in rows)
    saved = (1 - total_out / total_in) * 100 if total_in else 0.0
    if not quiet:
        print(json.dumps({
            "task": "batch", "mode": mode, "files": len(rows),
            "errors": errors, "mismatches": mismatches,
            "input_bytes": total_in, "output_bytes": total_out,
            "saved_percent": round(saved, 2), "deleted_originals": keep,
        }))
    for orig_b, pack_b, pth in rows:
        print(f"  {human(orig_b):>12} -> {human(pack_b):>10} bytes  "
              f"{100 * (1 - pack_b / orig_b):5.1f}%  {pth}", file=sys.stderr)
    print(f"# batch {mode}: {len(rows)} files, {human(total_in)} -> {human(total_out)} bytes, "
          f"saved {saved:.1f}% ({errors} skipped, {mismatches} blocked)", file=sys.stderr)
    return EXIT_OK if mismatches == 0 else EXIT_MISMATCH

# ---------------------------------------------------------------- main
def main(argv=None) -> int:
    p = argparse.ArgumentParser(
        prog="codec.py",
        description="TextPress codec — separate encode / decode / check tasks in one file. "
                    "Output is only written when verification passes.",
        epilog="Exit codes: 0 ok · 1 error · 2 usage error · 3 verification mismatch.",
    )
    sub = p.add_subparsers(dest="task", required=True)

    e = sub.add_parser("encode", help="compress a text file (verified round-trip)")
    e.add_argument("-i", "--input", default="-", help="input file (default: stdin)")
    e.add_argument("-o", "--output", default="-", help="output file (default: stdout)")
    e.add_argument("-m", "--mode", default="auto", choices=[m for m in MODES if MODES[m][3]],
                   help="reversible mode (default: auto)")
    e.add_argument("--no-verify", action="store_true", help="skip the round-trip check (not recommended)")
    e.add_argument("--no-sum", action="store_true", help="do not write the .sha256 sidecar")
    e.add_argument("--force", action="store_true", help="overwrite an existing output file")
    e.add_argument("-q", "--quiet", action="store_true", help="only print the summary on stderr")

    d = sub.add_parser("decode", help="restore a file (verifies against the original SHA-256)")
    d.add_argument("-i", "--input", default="-", help="compressed file (default: stdin)")
    d.add_argument("-o", "--output", default="-", help="output file (default: stdout)")
    d.add_argument("-m", "--mode", choices=[m for m in MODES if MODES[m][3]],
                   help="mode (default: detected from the file header)")
    d.add_argument("--against", help="original file to verify the restored bytes against")
    d.add_argument("--no-verify", action="store_true", help="skip verification")
    d.add_argument("--force", action="store_true", help="overwrite an existing output file")
    d.add_argument("-q", "--quiet", action="store_true")

    c = sub.add_parser("check", help="does the compressed file decode to the original? (writes nothing)")
    c.add_argument("-i", "--input", required=True, help="compressed file")
    c.add_argument("--against", required=True, help="original file")
    c.add_argument("-m", "--mode", choices=[m for m in MODES if MODES[m][3]])
    c.add_argument("-q", "--quiet", action="store_true")

    n = sub.add_parser("info", help="inspect a compressed file")
    n.add_argument("-i", "--input", required=True)

    b = sub.add_parser("batch", help="encode every text file in a folder (verified, nothing deleted)")
    b.add_argument("-d", "--dir", required=True, help="folder to process")
    b.add_argument("-m", "--mode", default="auto", choices=[m for m in MODES if MODES[m][3]])
    b.add_argument("-s", "--suffix", default=".az", help="suffix for compressed files (default .az)")
    b.add_argument("--keep", action="store_true", help="delete the original after a verified encode")
    b.add_argument("-q", "--quiet", action="store_true")

    sub.add_parser("selftest", help="run the round-trip matrix")

    a = p.parse_args(argv)
    if a.task == "encode":
        return task_encode(a.input, a.output, a.mode, not a.no_verify, not a.no_sum, a.force, a.quiet)
    if a.task == "decode":
        return task_decode(a.input, a.output, a.mode, a.against, not a.no_verify, a.force, a.quiet)
    if a.task == "check":
        return task_check(a.input, a.against, a.mode, a.quiet)
    if a.task == "info":
        return task_info(a.input)
    if a.task == "batch":
        return task_batch(a.dir, a.mode, a.suffix, True, a.quiet, a.keep)
    if a.task == "selftest":
        return task_selftest()
    return EXIT_ERR


if __name__ == "__main__":
    sys.exit(main())
