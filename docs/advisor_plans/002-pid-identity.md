# Plan 002: Identify shared Serena processes before attach or kill

> **Executor instructions**: Follow this plan step by step. Run every
> verification command and confirm the expected result before moving to the
> next step. If anything in the "STOP conditions" section occurs, stop and
> report — do not improvise. When done, update the status row for this plan
> in `docs/advisor_plans/README.md` — unless a reviewer dispatched you and told you they
> maintain the index.
>
> **Drift check (run first)**: `git diff --stat 91b8d51..HEAD -- bin/serena-shared lib/reaper.py tests/test_serena_shared.py tests/test_launcher.py`
> Plan 001 is expected to have added `tests/test_launcher.py` and tests in `tests/test_serena_shared.py`. It must not have changed `bin/serena-shared` or `lib/reaper.py`. If those two files differ from the excerpts below, STOP. If plan 001 is not DONE in `docs/advisor_plans/README.md`, STOP and run it first.

## Status

- **Priority**: P1
- **Effort**: M
- **Risk**: MED
- **Depends on**: docs/advisor_plans/001-ci-and-launcher-tests.md
- **Category**: bug
- **Planned at**: commit `91b8d51`, 2026-12-04

## Why this matters

Server records live in `~/.serena/shared/servers/` and survive crashes and reboots. The launcher treats a PID as Serena when `kill -0` succeeds. The reaper then `killpg`s that PID once the activity file is 30 minutes old. After the PID is reused, a client can attach to the wrong port, block for up to 240 seconds on a port that will never open, or the reaper can signal an unrelated process. After this plan, both sides trust a record only when a start token captured at spawn still matches that PID. A mismatch deletes the record and does not signal the process.

## Current state

`bin/serena-shared` liveness and record I/O, as of `91b8d51`:

```bash
pid_alive() {
  [[ -n "${1:-}" ]] && kill -0 "$1" >/dev/null 2>&1
}

read_record() {
  port=""
  pid=""
  if [[ -f "$record" ]]; then
    # shellcheck disable=SC1090
    source "$record"
  fi
}

write_record() {
  cat >"$record" <<EOF
port=$1
pid=$2
context=$(printf '%q' "$context")
project=$(printf '%q' "$project")
EOF
}
```

The spawn block prints the grandchild PID and execs Serena. `sys.argv` for `python -c '...' a b` is `['-c', a, b]`, so today `sys.argv[1]` is the log path and `sys.argv[2]` is the Serena binary:

```bash
  server_pid=$("$REAL_PYTHON" -c '
import os, sys
try:
    os.close(9)
except OSError:
    pass
pid = os.fork()
if pid > 0:
    os.waitpid(pid, 0)
    os._exit(0)
pid2 = os.fork()
if pid2 > 0:
    print(pid2, flush=True)
    os._exit(0)
os.setsid()
devnull = os.open(os.devnull, os.O_RDONLY)
os.dup2(devnull, 0)
os.close(devnull)
logfd = os.open(sys.argv[1], os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
os.dup2(logfd, 1)
os.dup2(logfd, 2)
os.close(logfd)
os.execv(sys.argv[2], sys.argv[2:])
' "$logfile" \
    "$REAL_SERENA" start-mcp-server \
    ...
```

Attach path:

```bash
read_record
if pid_alive "${pid:-}"; then
  if ! port_open "${port:-0}"; then
    wait_until_ready "$pid" "$port"
  fi
else
  start_server
  read_record
fi
```

`lib/reaper.py` decides with `os.kill(pid, 0)` only:

```python
def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except (OSError, ProcessLookupError):
        return False
    return True

# inside reap_once:
if pid <= 0 or not _pid_alive(pid):
    record.unlink(missing_ok=True)
    Path(str(record) + ".activity").unlink(missing_ok=True)
    continue
```

`/proc/<pid>/environ` shows the environment from the last `execve`, not later `putenv` calls. The nonce has to be in the environment before `execv`. A unit test must spawn a child with the variable already set; assigning `os.environ` inside the test process does not change `/proc/self/environ`.

Linux `/proc/<pid>/stat` field 22 is `starttime`. The `comm` field is wrapped in parentheses and may contain spaces and parentheses. Parse it by taking the text after the last `)`, splitting on whitespace, and reading index 19 of that remainder (field 22 minus the two fields already consumed).

Do not rename these new symbols. Plans 003, 004, and 006 import them by name:

- `capture_token(pid: int, nonce: str) -> str`
- `token_matches(pid: int, token: str) -> bool`
- CLI `reaper.py --capture PID NONCE` and `reaper.py --matches PID TOKEN`
- bash function `our_server`
- record field `start=`

Module style in `lib/reaper.py`: `from __future__ import annotations`, stdlib only, `_log` for operator messages.

## Commands you will need

| Purpose | Command | Expected on success |
|---------|---------|---------------------|
| Syntax | `bash -n bin/serena-shared` | exit 0 |
| Tests | `python -m unittest discover -s tests -v` | exit 0, all tests ok |

Use the same Python plan 001 selected (the one that can `import mcp`). Launcher tests in `tests/test_launcher.py` do not need `mcp`.

## Scope

**In scope**:

- `lib/reaper.py`
- `bin/serena-shared`
- `tests/test_serena_shared.py`
- `tests/test_launcher.py` (only if a characterization test asserts the old kill-on-bare-pid behavior)
- `docs/advisor_plans/README.md` (status row only)

**Out of scope**:

- Do not change proxy exit behavior (`lib/proxy.py`).
- Do not walk language-server children. Plan 003 does that. `_stop` still signals only the verified Serena PID/group.
- Do not move `wait_until_ready` outside the lock. Plan 004 does that.
- Do not replace `flock`, `sha256sum`, `timeout`, `/dev/tcp`, or the `setsid` binary. Plan 006 does that.
- Do not add a new installed file. Identity stays in `lib/reaper.py`, which `install.sh` already links.
- Do not kill a PID just because a record names it and the token does not match. Delete the record only.

## Git workflow

- Branch: `advisor/002-pid-identity`
- One commit. Message: `Identify shared Serena processes before attaching or reaping`
- Do NOT push or open a PR.

## Steps

### Step 1: Add token helpers and CLI to the reaper

In `lib/reaper.py`, add `capture_token` and `token_matches`.

Token grammar, rejected unless it matches `^[A-Za-z0-9:._+-]+$`:

- Linux: `linux:<starttime>:<nonce>` where `starttime` is decimal and `nonce` is 32 lowercase hex characters.
- macOS (`sys.platform == "darwin"`): `macos:<epoch>:<nonce>` where `epoch` is the integer seconds of the process start (`LC_ALL=C ps -o lstart= -p PID`, parsed with `datetime.strptime(text, "%a %b %d %H:%M:%S %Y")` after collapsing repeated spaces). `token_matches` on macOS compares that epoch only. Document in the docstring that two processes started in the same wall-clock second can collide on macOS. Do not try to read another process's environment on macOS.

Linux `capture_token(pid, nonce)`:

1. Return `""` unless `nonce` matches `^[0-9a-f]{32}$`.
2. Read starttime as described above. Return `""` if the stat file cannot be read or the field is missing.
3. Read `/proc/<pid>/environ` as bytes. Return `""` if it cannot be read. Succeed only if it contains `b"SERENA_SHARED_NONCE=" + nonce.encode() + b"\0"` or the same bytes at the end of the file with no trailing NUL.
4. Return `linux:<starttime>:<nonce>`.

Linux `token_matches(pid, token)`:

1. Split the token on `:`. Require three fields, prefix `linux`, and the same nonce pattern.
2. Return False if the live starttime differs or the environ check fails.
3. Any `OSError`, `ValueError`, or `IndexError` returns False. Never raise to the reaper loop.

`main()` must dispatch subcommands before the flock and before the daemon loop:

- `--capture PID NONCE` — print `capture_token` and exit 0. If the token is empty, exit 1 and print nothing.
- `--matches PID TOKEN` — exit 0 if `token_matches`, else exit 1.
- `--once` and the no-flag daemon path stay as they are.

`--capture` / `--matches` must not create `reaper.lock` and must not loop.

### Step 2: Make reap fail closed

In `reap_once`, after parsing `pid`:

- Read `token = data.get("start", "")`.
- If `pid <= 0` or `not token_matches(pid, token)`: unlink the record and the `.activity` file, do not call `_stop`, do not increment `stopped`. This covers a dead PID, a reused PID, a pre-upgrade record with no `start=` field, and a corrupt token.
- If the token matches and the server is idle: call `_stop(pid, token)`.
- Change `_stop` to `_stop(pid: int, token: str)`. Its first line rechecks `token_matches(pid, token)` and returns without signaling when that is false. The rest of `_stop` stays the current SIGTERM-then-SIGKILL group-or-pid behavior.
- Unreadable records (`OSError` while reading) stay skipped, left on disk.
- Non-numeric `pid` stays skipped, left on disk (the existing `ValueError` path).

Update `test_parse_record_and_reap_stale_and_idle` so the idle record includes `start=linux:100:0123456789abcdef0123456789abcdef` and the test patches `reaper.token_matches` to return True only for `(12345, that token)`. Assert `_stop` was called once with `(12345, that token)`.

Update `test_reap_keeps_live_recent_server` from plan 001. A live recent record with **no** `start=` field must now be unlinked and must not call `_stop`. Add a sibling test that a live recent record with a matching token is kept and `_stop` is not called. Patch `token_matches` in that sibling; do not depend on `/proc` for the "kept" case.

Add:

- Alive PID, token present, `token_matches` false → record removed, `_stop` not called, `stopped == 0`.
- `capture_token` / `token_matches` round trip: `subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], env={**os.environ, "SERENA_SHARED_NONCE": nonce})` with a 32-hex nonce. Assert the token starts with `linux:`, `token_matches` is true, and a token with the last hex digit flipped is false. Kill the child in `finally`.
- CLI: `subprocess` `--matches` against that child returns 0, and `--matches` against pid `2147483647` returns 1.

**Verify**: `python -m unittest tests.test_serena_shared -v` → `OK`.

### Step 3: Write and check the token from the launcher

In `bin/serena-shared`:

1. Replace `read_record` so it never `source`s the file. Initialize `port=""`, `pid=""`, `start=""`. For each line `key=value`, accept only keys `port`, `pid`, and `start`, and store the raw value after the first `=`. Ignore `context` and `project` on read (the reaper still logs them).
2. Add `our_server`. It returns 1 unless `pid` and `port` match `^[0-9]+$` and `start` matches `^[A-Za-z0-9:._+-]+$`. Then it runs `"$REAL_PYTHON" "$REAPER" --matches "$pid" "$start"` and returns that status. Under `set -e`, call it only as the condition of `if`, never as a bare command.
3. Extend `write_record` to take a third argument and write `start=$3` between `pid` and `context`. The token is generated to match the grammar above, so it needs no quotes. Keep `printf '%q'` for context and project.
4. In the spawn Python, before the first `fork`:
   - Close every fd from 3 through 63 (`OSError` ignored). This replaces the `os.close(9)` only. The shell still holds its own fds.
   - Set `os.environ["SERENA_SHARED_NONCE"]` from `sys.argv[3]`.
   - `execv` must be `os.execv(sys.argv[2], [sys.argv[2], *sys.argv[4:]])`. The nonce is `sys.argv[3]` and must not be passed to Serena.
5. Bash around that Python: `nonce=$("$REAL_PYTHON" -c 'import secrets; print(secrets.token_hex(16))')`. Pass `"$logfile" "$REAL_SERENA" "$nonce"` and then the existing Serena arguments. Do not put `$nonce` after the Serena subcommand.
6. After the command substitution returns a numeric PID, `start_token=$("$REAL_PYTHON" "$REAPER" --capture "$server_pid" "$nonce" || true)`. If the token is empty, `kill -TERM "$server_pid"` (ignore failure) and return 1 from `start_server` **before** `write_record`. Do not write a record without a token.
7. `write_record "$ready_port" "$server_pid" "$start_token"`.
8. Replace the attach `if pid_alive` branch:
   - `read_record`
   - if `our_server`, keep today's wait-if-port-closed behavior
   - else remove `"$record"` and `"$record.activity"` if the record exists, clear `port`, `pid`, and `start`, and call `start_server`
   - Do not signal the old PID in the else branch.

Leave `wait_until_ready` where it is (still inside the locked section, still called from `start_server` after a successful write).

**Verify**: `bash -n bin/serena-shared` exits 0. `grep -n 'source ' bin/serena-shared` prints nothing.

### Step 4: Run the launcher suite

`python -m unittest tests.test_launcher -v`

The reuse test must still show one Serena stub process and a record that now also contains a `start=linux:...` line. If `--capture` hits the stub reaper, the stub from plan 001 delegates to the real `lib/reaper.py`. Do not point `REAL_REAPER` at the stub.

If `test_reap_keeps_live_recent_server` still expects a bare PID to be kept, that test was not updated in Step 2. Fix the test, not the reaper.

**Verify**: `python -m unittest discover -s tests -v` → `OK`.

## Test plan

- Round trip `capture_token` / `token_matches` on a real child process with `SERENA_SHARED_NONCE` set in its initial environment.
- CLI `--matches` true for that child and false for a nonexistent PID.
- Reap: matching idle token calls `_stop(pid, token)`.
- Reap: missing token, and a token `token_matches` rejects, unlink and do not call `_stop`.
- Reap: matching token and a fresh activity file is kept.
- Existing launcher tests cover "a new server gets a record and a second client does not spawn another Serena". Add one launcher assertion in `test_second_client_reuses_server`: the record's `start=` line matches `^start=linux:[0-9]+:[0-9a-f]{32}$`.
- Add `test_stale_pid_starts_a_new_server`: before launching, write a record for the same key the script will compute (`printf '%s\0%s' testctx "$project" | sha256sum`) with `pid=2147483647`, `port=1`, `start=linux:1:0123456789abcdef0123456789abcdef`. One run must succeed, the stub log must contain one `streamable-http` line, and the new record's pid must not be `2147483647`. Computing the key in the test with `sha256sum` is fine; production code still uses `sha256sum` until plan 006.

## Done criteria

ALL must hold:

- [ ] `bash -n bin/serena-shared` exits 0
- [ ] `grep -n 'source ' bin/serena-shared` prints nothing
- [ ] `python -m unittest discover -s tests -v` exits 0
- [ ] `grep -n 'def capture_token\|def token_matches\|def our_server' lib/reaper.py bin/serena-shared` shows `capture_token` and `token_matches` in `lib/reaper.py` and `our_server` in `bin/serena-shared`
- [ ] A manual grep of `reap_once` shows `_stop` is only reached after `token_matches` is true
- [ ] No files outside the in-scope list are modified
- [ ] `docs/advisor_plans/README.md` status row for 002 is `DONE`

## STOP conditions

Stop and report back (do not improvise) if:

- `bin/serena-shared` or `lib/reaper.py` does not match the excerpts (something other than plan 001 changed them).
- `--capture` on a freshly exec'd child with `SERENA_SHARED_NONCE` in its initial environment returns empty on Linux. Do not fall back to `kill -0`.
- The only way you can see to keep the nonce is to put it on Serena's command line. Do not. Serena must not see that argument.
- Fixing a failing launcher test seems to require skipping `token_matches` when `/proc` is unreadable. Unreadable identity is a failed match.
- You need to edit `install.sh` because identity lives in a new file. Keep it in `lib/reaper.py` instead.

## Maintenance notes

- Pre-upgrade records have no `start=` field. The next client drops them and starts a new Serena. The previous process is not signaled. That one-time leak is intentional.
- Plan 003 replaces the body of `_stop(pid, token)` and must keep the `token_matches` recheck as the first action.
- Plan 004 splits `start_server` but must keep "capture succeeds, then write_record, and `our_server` is the only attach predicate".
- Plan 006 must keep `--capture` and `--matches` working when it adds more reaper subcommands.
- Reviewers should check the spawn `execv` argv: Serena's argv[0] is the Serena path, and the nonce is not in that list. A wrong slice starts Serena with the nonce as its subcommand.
