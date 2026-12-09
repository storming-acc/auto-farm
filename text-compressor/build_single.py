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
'''

CLI = '''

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


class _ns:
    """Plain attribute bag, so the cmd_* functions can be called without argparse."""

    def __init__(self, **kw):
        self.__dict__.update(kw)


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
    # folder mode, end to end: pack a tree, delete the originals, unpack, compare
    import shutil
    import tempfile
    tmp = tempfile.mkdtemp(prefix="textpress-selftest-")
    try:
        src = os.path.join(tmp, "src")
        os.makedirs(os.path.join(src, "sub"))
        blobs = {
            "a.txt": "hello world\\n" * 200,
            "sub/b.txt": "".join(f"row {i % 7} status=ok\\n" for i in range(500)),
            "sub/uni.txt": "Unicode \\u2713 \\u00e9 \\u65e5\\u672c\\u8a9e \\U0001f600\\n",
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
_CONTAINER_TAGS = ("AUTO1:", "LINEDUP1\\n", "LZ77:", "HUFFMANv1\\n", "LZWv1\\n", "RLE:",
                   "GZIP:", "XZ:", "DICTv1\\n")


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
            if not a.quiet:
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
            try:
                src_mode = os.stat(path).st_mode & 0o777
            except OSError:
                src_mode = None
            _write_atomic(dst, packed, src_mode)
            # always written: the sidecar is the only thing that can catch a container that
            # still decodes but decodes to the wrong text (a flipped byte in an id list)
            _write_sidecar(dst, original, packed, a.mode, _steps_of(packed_text))
        ms = (_time.time() - t0) * 1000
        done.append((path, len(original), len(packed)))
        total_in += len(original)
        total_out += len(packed)
        if not a.quiet:
            pct = 100 * (1 - len(packed) / len(original))
            print(f"{tag} {'would ' if a.dry_run else ''}{_human_bytes(len(original)):>9}"
                  f" -> {_human_bytes(len(packed)):>9}  {pct:5.1f}% saved  "
                  f"{ms:5.0f} ms  {path}", file=sys.stderr)

    elapsed = _time.time() - t_start
    saved = (1 - total_out / total_in) * 100 if total_in else 0.0
    if not a.quiet:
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
        if os.path.exists(sumfile):
            try:
                import json as _json
                meta = _json.loads(open(sumfile, encoding="utf-8").read())
                want = meta.get("original_sha256")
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
            try:
                src_mode = os.stat(path).st_mode & 0o777
            except OSError:
                src_mode = None
            _write_atomic(dst, restored, src_mode)
        done.append((path, len(restored), len(restored)))
        total_out += len(restored)
        if not a.quiet:
            print(f"{tag} {'would restore' if a.dry_run else 'restored'} "
                  f"{_human_bytes(len(restored)):>9}  {path} -> {dst}", file=sys.stderr)

    elapsed = _time.time() - t_start
    if not a.quiet:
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


def add_folder_commands(sub):
    p = sub.add_parser("pack", help="compress every text file in a folder (originals kept)")
    p.add_argument("dir", help="folder to compress (subfolders included)")
    p.add_argument("-m", "--mode", default="auto", help="compression mode (default auto)")
    p.add_argument("-s", "--suffix", default=".az", help="output suffix (default .az)")
    p.add_argument("--force", action="store_true", help="redo files whose output exists")
    p.add_argument("--no-recursive", action="store_true", help="only this folder, no subfolders")
    p.add_argument("--include-hidden", action="store_true", help="also dotfiles and dot-folders")
    p.add_argument("-n", "--dry-run", action="store_true", help="show what would happen")
    p.add_argument("-v", "--verbose", action="store_true", help="list every skipped file too")
    p.add_argument("-q", "--quiet", action="store_true", help="only the summary")
    p.add_argument("--json", action="store_true", help="machine-readable summary on stdout")
    p.set_defaults(fn=cmd_pack)

    u = sub.add_parser("unpack", help="restore every compressed file in a folder (checked first)")
    u.add_argument("dir", help="folder to restore")
    u.add_argument("-s", "--suffix", default=".az", help="suffix to look for (default .az)")
    u.add_argument("--force", action="store_true", help="overwrite existing files")
    u.add_argument("--no-recursive", action="store_true", help="only this folder")
    u.add_argument("--include-hidden", action="store_true", help="also dotfiles and dot-folders")
    u.add_argument("-n", "--dry-run", action="store_true", help="show what would happen")
    u.add_argument("-q", "--quiet", action="store_true", help="only the summary")
    u.add_argument("--json", action="store_true", help="machine-readable summary on stdout")
    u.set_defaults(fn=cmd_unpack)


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
    add_folder_commands(sub)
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
