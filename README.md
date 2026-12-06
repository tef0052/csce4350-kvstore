# Simple Key-Value Store

A persistent key-value database for CSCE 4350, written in Python. It reads commands on STDIN, prints results on STDOUT, and saves every change to an append-only log file, `data.db`.

## Running

```bash
python3 main.py
```

Requires Python 3.10 or newer, with no other dependencies. Type commands one per line; `EXIT` (or end of input) quits. Commands are case-insensitive, and values containing spaces can be quoted: `SET msg "hello world"`.

## Commands

| Command | Output |
|---|---|
| `SET key value` | `OK` |
| `GET key` | the value, or an empty line if missing |
| `DEL key [key ...]` | number of keys removed |
| `EXISTS key [key ...]` | number of keys that exist |
| `MSET k1 v1 [k2 v2 ...]` | `OK` |
| `MGET k1 [k2 ...]` | one value per line (empty line if missing) |
| `EXPIRE key seconds` | `1` if set, `0` if the key is missing |
| `TTL key` | seconds left, `-1` if no expiry, `-2` if missing |
| `RANGE start end` | keys between start and end (inclusive), one per line, then `END`; `""` means no limit |
| `BEGIN` / `COMMIT` / `ABORT` | `OK` |
| `HSET hash field value` | `1` if new field, `0` if updated |
| `HGET hash field` | the value, or an empty line if missing |
| `HGETALL hash` | field and value on alternating lines |
| `LPUSH key value` / `RPUSH key value` | new list length |
| `LPOP key` | removes and prints the first item (empty line if none) |
| `LRANGE key start stop` | items one per line (negative indexes count from the end) |
| `INCR key` / `DECR key` | the new number |
| `FLUSHDB` | `OK` |
| `EXIT` | quits |

Missing values and empty results print an empty line, which is the format the Gradebot tester expects. Errors start with `ERR`.

## Design

- **`kvstore/index.py`**: the in-memory index. It is a hand-built sorted array searched with binary search; no built-in dict or map is used. Sorted keys make `RANGE` a simple scan, and setting an existing key replaces its value (last write wins).
- **`kvstore/storage.py`**: the append-only log. Each change is one JSON line added to the end of `data.db` and flushed with `fsync` right away. On startup the log is replayed from top to bottom to rebuild the index. A half-written last line, left by a crash, is skipped.
- **`kvstore/db.py`**: command logic. Each command is turned into simple log records (`SET`, `DEL`, `EXPIREAT`, `HSET`, `LPUSH`, `RPUSH`, `LPOP`, `FLUSHDB`), so replay produces exactly the same state.
  - **Expiration** stores an absolute expiry time. Expired keys are removed the next time they are accessed.
  - **Transactions** apply changes in memory but hold the log records until `COMMIT`, which writes them all at once. `ABORT` discards them and reloads from disk.
- **`kvstore/cli.py`**: the STDIN/STDOUT loop. It prints no prompt, so piped input works the same as typed input.

## Testing

```bash
python3 -m unittest discover -v   # unit tests
ruff check . && ruff format --check .   # lint + formatting
```

GitHub Actions (`.github/workflows/ci.yml`) runs lint, format check and tests on every push.

## Gradebot

Set the work directory to this repo and the run command to `python3 main.py`.

## AI Usage

I used Claude (Anthropic) as my main tool for this project. I gave it the
assignment description with the prompt "Here's my project for CSCE 3600," chose Python as the language, and used Claude to help configure the code: the sorted-array index, the append-only log storage, the command handling and CLI, the unit tests, and
the README.

My own work focused on setting up, testing, and verifying the project:

- **Environment setup:** I installed Python 3.12 on Windows and configured Git
  with my name and UNT email, troubleshooting the Windows Python alias issue
  along the way.
- **Local testing:** I ran the 24-test unit suite and tested the CLI by hand
  (SET/GET/EXIT) to confirm it worked on my machine before committing.
- **Version control:** I initialized the repository, organized the code into
  separate commits by component (index, storage, CLI, tests, CI), created the
  public GitHub repo, and pushed it, confirming the CI workflow ran on GitHub.
- **Grader verification:** I located the course's Gradebot repository and
  downloaded the Windows release. When the documented command failed, I used
  `--help` to find the correct `project-1` syntax. I deliberately ran it on the
  original code first to get a baseline score of 79.5%, which failed
  NonexistentGet, Range, and ListCommands.
- **Fixing failures:** I worked so it could match  the grader's expected format, and used it to update the output (empty line  for missing keys, an END marker after RANGE results) and add LPOP. I applied the update, reran the tests (now 26 passing), and reran Gradebot, which confirmed 99.5%.
- **Repo hygiene:** I kept the Gradebot binary outside the repository so it
  wouldn't be committed.

Claude also helped me with Git concepts (add vs. commit vs. push) and helped me
check that my use of AI matched this course's policy.
