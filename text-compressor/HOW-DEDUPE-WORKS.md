# How the `dedupe` mode works

`dedupe` replaces every repeated **line** with a small number back into a table of the unique
lines. Nothing is deleted — the numbers are references, so the file restores byte-for-byte.

## Traced example

Input, 6 lines / 3 distinct:

```
log: login ok
log: login ok
log: logout
log: login ok
log: timeout
log: logout
```

Output:

```
LINEDUP1                                       <- format tag
3                                              <- number of unique lines
log: login ok\0log: logout\0log: timeout       <- the table: each unique line ONCE
0 0 1 0 2 1                                    <- one id per original line
6                                              <- original line count
```

Read the id list back: `0,0,1,0,2,1` → `login ok`, `login ok`, `logout`, `login ok`,
`timeout`, `logout`. That is the original file.

## The four fields, in order

| field | what it holds | why |
|---|---|---|
| `LINEDUP1` | format tag | decode knows what it is looking at |
| count | how many unique lines | so the table field can be split correctly |
| table | the unique lines, joined by `\0` | each distinct line is stored exactly once |
| id list | one base-36 id per original line, space separated | this is where the saving, or the loss, happens |
| line count | total original lines | sanity check on decode |

Ids are **base 36** (`0`–`9`, `a`–`z`) rather than decimal, so 60 distinct lines fit in one
character instead of two. On a 4,000-line file that alone saves 1,735 bytes:

```
table (60 lines)      3,239 bytes
id list, base36       9,575 bytes
id list, decimal     11,310 bytes   (+1,735)
```

Since a `\0` joins the table entries, a `\0` *inside* a line would be ambiguous. Lines are
therefore escaped (`\` → `\\`, NUL → `\0`) on the way in and un-escaped on the way out. That
bug was found and fixed; before it, a line containing a NUL byte came back wrong.

## When it wins, and when it loses

The table costs `(unique line length + 1)` bytes once; each line costs
`ceil(log36(unique count)) + 1` bytes for its id. So:

- **wins** when lines repeat a lot: one long line appearing 100 times costs its length once
  plus ~100 ids.
- **loses** when most lines are unique: you pay the table *and* an id list that is nearly as
  long as the original.

Measured on real files:

| file | lines | unique | dedupe result |
|---|---|---|---|
| account dump, 60 distinct records | 4,000 | 60 | 215,999 → 12,833 B (**94% saved**) |
| 25 distinct records, 8 MB | 101,457 | 25 | 8.39 MB → 205 KB (**97.6%**) |
| mixed 50% duplicated, 8 MB | 94,098 | 47,074 | 8.39 MB → 4.80 MB (42.8%) |
| all lines unique, 8 MB | 137,093 | 137,093 | 8.39 MB → **9.03 MB (grows 7.6%)** |
| session-log-full.txt | 412 | 393 | 34,027 → 35,146 B (**grows 3.3%**) |

That last row is why `auto` exists: it only tries `dedupe` when a sample of the text looks
repetitive, and it only keeps the result if it actually beats gzip (usually `dedupe → gzip`,
which gets 98.8% on the 8 MB duplicate file).

## decode

Straight reversal — read the count, split the table, then map each id back to its line and
join with newlines. `dedupe_decompress` is ~12 lines:

```python
count = int(field1)
table = field2.split("\0")            # un-escaped per entry
ids   = field3.split(" ")
return "\n".join(table[int(i, 36)] for i in ids)
```

Nothing is guessed and nothing is lossy, which is why `dedupe` is a *reversible* mode: it
appears in `auto`, in `encoder.py`, and `decoder.py` restores it.

## Why it is not the same as "Remove Duplicate Lines"

| mode | what it does | reversible |
|---|---|---|
| `remove-duplicates` | **throws away** lines that already appeared | no |
| `dedupe` | replaces them with an id that points at the stored copy | **yes** |

`remove-duplicates` turns 4,000 lines into 60 and cannot be undone. `dedupe` turns them into
60 lines plus 4,000 ids and restores exactly.
