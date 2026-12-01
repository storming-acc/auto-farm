# Big example — 4,000 lines, 60 unique

Everything here was produced by the tool. Files are in `text-compressor/examples/`.

## INPUT — `examples/input-4000-lines.txt`

4,000 lines, **337,014 bytes**, only **60 unique** lines. First 6 lines:

```
user28@example.com | pass=Kx28#zQ | plan=free | created=2026-02-11 | status=active
user55@example.com | pass=Kx55#zQ | plan=enterprise | created=2026-02-11 | status=active
user35@example.com | pass=Kx35#zQ | plan=enterprise | created=2026-09-18 | status=active
user54@example.com | pass=Kx54#zQ | plan=team | created=2026-01-10 | status=active
user59@example.com | pass=Kx59#zQ | plan=enterprise | created=2026-06-15 | status=active
user49@example.com | pass=Kx49#zQ | plan=pro | created=2026-05-14 | status=active
...
```

Last 3 lines:

```
user36@example.com | pass=Kx36#zQ | plan=free | created=2026-01-10 | status=active
user09@example.com | pass=Kx09#zQ | plan=pro | created=2026-01-10 | status=active
user57@example.com | pass=Kx57#zQ | plan=pro | created=2026-04-13 | status=active
```

## OUTPUT — `examples/out.auto` (mode: Auto — best setting)

**6,623 bytes** — 98.0% smaller, 50.9× — and restores the original exactly.

```
AUTO1:dedupe,gzip
GZIP:H4sIALjRDmsC/6VayY4jyXLUub8iAJ1byMidhwF0kA6CBEE66AOSZDJJJvedhD5ebmbO0QCvAuxXjampJjMjPDw8fDG3qP/...
```

That is the whole file: a 1-line header naming the pipeline, then one line of Base64.

## What AUTO did: `dedupe` → `gzip`

**Step 1 — dedupe.** The 60 unique lines are written once as a table; the 4,000-line
sequence becomes 4,000 tiny base36 id references. Format (`examples/out.dedupe`, 14,696 B):

```
LINEDUP1                     <- format tag
61                           <- number of unique lines in the table
<61 lines joined by \0>      <- 5,055 bytes: every unique line, stored once
0 1 2 3 4 5 6 0 7 3 8 9 a b 7 c d e f a g 0 h i…      <- 4,001 ids, 9,622 bytes, base36
4001                         <- original line count
```

The first ids read `0 1 2 3 4 5 6 0 7 3 8 9` → line 0, line 1, line 2, line 3… then `0 7 3 8`
reuse earlier lines. **Nothing is deleted** — it is a reference, so every duplicate can be
rebuilt.

**Step 2 — gzip** that intermediate text: 14,696 B → **6,623 B** (the id list is highly
repetitive, so it compresses ~2.2×).

## Result

| mode | output | saved | time |
|---|---|---|---|
| **auto** | **6,623 B** | **98.0%** | 0.27 s |
| gzip | 13,229 B | 96.1% | 0.04 s |
| dedupe | 14,696 B | 95.6% | 0.04 s |
| original | 337,014 B | — | — |

## Restore

```bash
python3 text_compressor.py examples/out.auto -m auto --decompress -o restored.txt
diff examples/input-4000-lines.txt restored.txt   # no output = identical
```

Verified: `diff: IDENTICAL`, 4,000 lines back.

## Second example — same 4,000 lines, only 20 unique

`examples/input-4000-lines-20-unique.txt` (328,000 B, log-style):

| mode | output | saved |
|---|---|---|
| **auto** | **4,683 B** | **98.6%** |
| gzip | 9,069 B | 97.2% |
| dedupe | 9,660 B | 97.1% |

Example input lines:

```
2026-12-01T09:19:19 INFO  [worker-3] batch=1019 status=ok dur=39ms node=eu-west-1
2026-12-01T09:08:08 INFO  [worker-0] batch=1008 status=ok dur=28ms node=eu-west-1
2026-12-01T09:11:11 INFO  [worker-3] batch=1011 status=ok dur=31ms node=eu-west-1
```
