# Plan 006: Run the launcher without GNU-only tools

> **Executor instructions**: Follow this plan step by step. Run every
> verification command and confirm the expected result before moving to the
> next step. If anything in the "STOP conditions" section occurs, stop and
> report — do not improvise. When done, update the status row for this plan
> in `docs/advisor_plans/README.md` — unless a reviewer dispatched you and told you they
> maintain the index.
>
> **Drift check (run first)**: `git diff --stat 91b8d51..HEAD -- bin/serena-shared lib/reaper.py install.sh README.md tests/test_launcher.py tests/test_serena_shared.py`
> Plans 002 and 004 must be DONE. The launcher will not match the `91b8d51` excerpts; those excerpts are the baseline tools you are replacing. If `our_server` or `spawn_server` is missing, STOP. Do not rewrite identity or lock scope. Replace the tools those plans call.

## Status

- **Priority**: P2
- **Effort**: M
- **Risk**: MED
- **Depends on**: docs/advisor_plans/002-pid-identity.md, docs/advisor_plans/004-release-lock-before-ready.md
- **Category**: dx
- **Planned at**: commit `91b8d51`, 2026-12-04

## Why this matters

The README says the launcher runs on Linux and macOS and needs `bash`, `flock`, and `realpath`. The script also calls `sha256sum`, `timeout`, bash `/dev/tcp`, and the `setsid` binary. Stock macOS has none of those four. After this plan the script uses its existing Python for the hash, the port probe, the lock, and session detachment. `realpath` and `bash` stay. The server key for ASCII context and project paths stays the SHA-256 of `context`, a NUL byte, and `project`, so existing records still match.

You will verify on Linux. You cannot claim a macOS run you did not do. The done criteria are "no GNU-only commands left" plus Linux tests of the Python replacements, including the lock.

## Current state

Tools in `bin/serena-shared` as of `91b8d51` (plans 002 and 004 may have moved the call sites; the commands are still these):

```bash
key=$(printf '%s\0%s' "$context" "$project" | sha256sum | awk '{print $1}')

port_open() {
  timeout 0.3 bash -c "exec 3<>/dev/tcp/127.0.0.1/$1" >/dev/null 2>&1
}

exec 9>"$SHARED_DIR/lock"
flock 9
# ...
flock -u 9
exec 9>&-

ensure_reaper() {
  ( setsid "$REAL_PYTHON" "$REAPER" >>"$SHARED_DIR/reaper.log" 2>&1 </dev/null & )
}
```

README Requirements:

```markdown
- Linux or macOS with `bash`, `flock`, and `realpath`
```

`lib/reaper.py` after plan 002 dispatches `--capture` and `--matches` at the top of `main`, before the flock loop. Plan 003 may have changed `_stop`. Add new subcommands beside those, before any daemonize.

Plan 002's spawn Python closes fds 3 through 63 before forking, so a lock-holder fd inherited from the shell is not held open by Serena. Confirm that loop is still there. If a later edit removed it, put it back. A Serena child that inherits the lock fifo keeps the lock after the shell tries to release it.

`install.sh` symlinks or copies `lib/proxy.py` and `lib/reaper.py` only. Do not add a new file under `lib/`. New helpers are subcommands of `reaper.py`.

Hash bytes: `printf '%s\0%s' "$context" "$project" | sha256sum` over the shell's bytes. For ASCII paths, Python `context.encode() + b"\0" + project.encode()` (UTF-8) matches. Non-ASCII paths in a non-UTF-8 locale can change keys. Accept that. Do not shell out to `sha256sum` to preserve it.

## Commands you will need

| Purpose | Command | Expected on success |
|---------|---------|---------------------|
| Syntax | `bash -n bin/serena-shared install.sh` | exit 0 |
| Tests | `python -m unittest discover -s tests -v` | exit 0, `OK` |
| GNU-tool grep | see Done criteria | only allowed comment hits, or no hits |

## Scope

**In scope**:

- `bin/serena-shared`
- `lib/reaper.py`
- `tests/test_serena_shared.py`
- `tests/test_launcher.py` (only if a test invokes `sha256sum` or `flock` itself; update it to the new CLI)
- `README.md` (Requirements bullet only)
- `docs/advisor_plans/README.md` (status row only)

**Out of scope**:

- `install.sh`, as long as no new `lib/*.py` is added. If you think you need `lib/lock.py`, STOP and implement `--hold-lock` on the reaper instead.
- Do not change `capture_token`, `token_matches`, `our_server`, `spawn_server`, or the "wait after unlock" order from plans 002 and 004.
- Do not remove `realpath`. macOS 13 and current Linux both have it. If `realpath` is missing, the script may keep failing; do not reimplement it.
- Do not claim macOS was tested.

## Git workflow

- Branch: `advisor/006-portable-launcher`
- One commit. Message: `Stop requiring GNU flock, sha256sum, timeout, and setsid`
- Do NOT push or open a PR.

## Steps

### Step 1: Reaper subcommands for key, port, and lock

In `lib/reaper.py` `main()`, handle these before daemonize and before the reaper flock. Preserve `--capture`, `--matches`, and `--once`.

`--key CONTEXT PROJECT`

- Print `hashlib.sha256(context.encode() + b"\0" + project.encode()).hexdigest()` and exit 0.
- Name the function `server_key(context: str, project: str) -> str`.

`--port-open PORT`

- Connect a TCP socket to `127.0.0.1` on that port with timeout `0.3`.
- Exit 0 if `connect` succeeds. Exit 1 on `OSError` or a non-numeric port.
- Name the function `port_is_open(port: int, timeout: float = 0.3) -> bool`.

`--hold-lock PATH`

- Open `PATH` with `os.O_RDWR | os.O_CREAT`, mode `0o644`.
- `fcntl.flock(fd, fcntl.LOCK_EX)`.
- Write `ok\n` to stdout and flush.
- Read stdin until EOF, then close the fd and return.
- Do not daemonize. Do not take `reaper.lock`.

Tests in `tests/test_serena_shared.py`:

1. `server_key("ctx", "proj ect")` equals `hashlib.sha256(b"ctx\0proj ect").hexdigest()`.
2. If `sha256sum` is on `PATH`, the same digest equals `printf '%s\0%s' 'ctx' 'proj ect' | sha256sum`. If the binary is absent, skip only this comparison, not the whole test.
3. Bind `127.0.0.1` on port 0, assert `port_is_open` is true for that port and false for a port you just closed.
4. `test_hold_lock_excludes_a_second_holder`:
   - Subprocess `python lib/reaper.py --hold-lock <tempfile>`.
   - Read `ok\n` from its stdout.
   - Start a second holder. It must not print `ok` within 0.4 seconds.
   - Close the first holder's stdin and wait for it.
   - The second holder then prints `ok` within 2 seconds.
   - Kill both in `finally`.

**Verify**: `python -m unittest tests.test_serena_shared -v` → `OK`.

### Step 2: Daemonize without the setsid binary

Add `_daemonize()` in `lib/reaper.py`:

- If `--once` is present, do not call it.
- Otherwise, before acquiring `reaper.lock`: `os.fork()`, parent `os._exit(0)`, child `os.setsid()`.
- Do not dup stdin/stdout/stderr onto `/dev/null`. The launcher redirects them to `reaper.log`, and that redirection has to survive.

`setsid()` fails with `PermissionError` if the caller is already a process-group leader. The fork makes the child not a leader. Call `setsid` only in the child.

Launcher `ensure_reaper` becomes:

```bash
ensure_reaper() {
  "$REAL_PYTHON" "$REAPER" >>"$SHARED_DIR/reaper.log" 2>&1 </dev/null &
}
```

No `setsid` binary and no extra subshell required. The short-lived parent exits; the child holds the reaper lock.

**Verify**: `bash -n bin/serena-shared` exits 0.

### Step 3: Point the shell at the subcommands

Replace the hash, port probe, and lock.

```bash
hash_key() {
  "$REAL_PYTHON" "$REAPER" --key "$1" "$2"
}
```

The key line becomes `key=$(hash_key "$context" "$project")`.

```bash
port_open() {
  "$REAL_PYTHON" "$REAPER" --port-open "$1"
}
```

Lock, in this order, so the fifo open cannot deadlock:

```bash
lock_acquire() {
  LOCK_HOLDER_DIR=$(mktemp -d "${SHARED_DIR}/lockholder.XXXXXX")
  mkfifo "$LOCK_HOLDER_DIR/fifo"
  "$REAL_PYTHON" "$REAPER" --hold-lock "$SHARED_DIR/lock" <"$LOCK_HOLDER_DIR/fifo" >"$LOCK_HOLDER_DIR/ready" &
  LOCK_HOLDER_PID=$!
  exec 7>"$LOCK_HOLDER_DIR/fifo"
  local i
  for i in 1 2 3 4 5 6 7 8 9 10; do
    if [[ -s "$LOCK_HOLDER_DIR/ready" ]] && grep -qx ok "$LOCK_HOLDER_DIR/ready"; then
      return 0
    fi
    if ! kill -0 "$LOCK_HOLDER_PID" 2>/dev/null; then
      echo "serena-shared: lock helper exited" >&2
      return 1
    fi
    sleep 0.05
  done
  echo "serena-shared: timed out waiting for the lock helper" >&2
  return 1
}

lock_release() {
  if [[ -n "${LOCK_HOLDER_PID:-}" ]]; then
    exec 7>&-
    wait "$LOCK_HOLDER_PID" || true
    rm -rf "$LOCK_HOLDER_DIR"
    LOCK_HOLDER_PID=""
    LOCK_HOLDER_DIR=""
  fi
}
```

Replace `exec 9>"$SHARED_DIR/lock"` plus `flock 9` with `lock_acquire`. Replace `flock -u 9` plus `exec 9>&-` with `lock_release`. On the `spawn_server` failure path that exits 1, call `lock_release` first.

`wait_until_ready` stays after `lock_release` (plan 004). Do not move it back.

Confirm the spawn Python still closes fds 3–63 before fork, so fd 7 (the fifo write end) is not inherited by Serena.

If `tests/test_launcher.py` computes the record key with `sha256sum`, change it to `reaper.server_key` or to `python lib/reaper.py --key`. The stale-pid test in plan 002 does this.

**Verify**: `python -m unittest discover -s tests -v` → `OK`. The slow-start test from plan 004 must still pass. If it fails, the new lock is held across `wait_until_ready` or is not actually exclusive. Fix that. Do not delete the test.

### Step 4: README and the grep gate

Replace the Requirements bullet with:

```markdown
- Linux or macOS with `bash`, `realpath`, and Serena's Python (`mcp`, `httpx`, `anyio`)
```

Do not say `flock` is required.

**Verify**:

```bash
bash -n bin/serena-shared install.sh
if grep -nE 'sha256sum|\bflock\b|/dev/tcp|(^|[^A-Za-z_.])timeout([^A-Za-z_]|$)' bin/serena-shared \
  | grep -v 'SERENA_SHARED_READY_TIMEOUT'; then
  echo "GNU tools still referenced" >&2
  exit 1
fi
# os.setsid() inside the spawn Python is required. A setsid binary invocation is not.
if grep -nE '(^|[^A-Za-z_.])setsid([^A-Za-z_]|$)' bin/serena-shared | grep -v 'os.setsid'; then
  echo "setsid binary still referenced" >&2
  exit 1
fi
echo "no-gnu-tools"
```

Expected: `no-gnu-tools` and exit 0. `os.setsid()` in the double-fork Python is the one allowed `setsid` hit. Rephrase comments so they do not name `flock`, `sha256sum`, `timeout`, `/dev/tcp`, or the `setsid` binary.

`python -m unittest discover -s tests -v` → `OK`.

## Test plan

- `server_key` matches `hashlib.sha256(b"ctx\0proj ect")` and, when `sha256sum` exists, the shell pipeline.
- `port_is_open` true against a live `127.0.0.1` listener, false against a closed port.
- Two `--hold-lock` processes: the second blocks until the first stdin closes.
- Existing launcher suite, including second-client reuse and `test_slow_start_does_not_block_other_project`, passes with `flock` no longer called.
- Grep gate in Step 4.

## Done criteria

ALL must hold:

- [ ] `bash -n bin/serena-shared install.sh` exits 0
- [ ] The Step 4 grep exits 0 and prints `no-gnu-tools`
- [ ] `python -m unittest discover -s tests -v` exits 0
- [ ] `server_key("a", "b")` equals `hashlib.sha256(b"a\0b").hexdigest()` (covered by a test)
- [ ] `--hold-lock` exclusion test passed
- [ ] `wait_until_ready` is still after lock release
- [ ] `--capture` and `--matches` still work (plan 002 tests pass)
- [ ] No new file under `lib/` and `install.sh` unchanged
- [ ] No files outside the in-scope list are modified
- [ ] `docs/advisor_plans/README.md` status row for 006 is `DONE`

## STOP conditions

Stop and report back (do not improvise) if:

- `spawn_server` or `our_server` is missing. Plans 002 and 004 have not landed.
- `_daemonize` would have to dup the reaper's stdout to `/dev/null` to call `setsid`. Do not. Logs go to `reaper.log` via the shell redirection.
- The hold-lock test shows the second process acquires the lock while the first is still blocked on stdin. `flock` on this platform is not exclusive across processes. STOP. Do not invent a mkdir lock.
- The only way to close fd 7 in the Serena grandchild is to stop closing fds 3–63. Keep the close loop.
- You are about to document macOS as verified. Say the Linux suite passed and macOS was not run.

## Maintenance notes

- New shell code that needs a hash, a port probe, or a lock should call the reaper subcommands. Reintroducing `sha256sum`, `flock`, `timeout`, or `/dev/tcp` puts macOS back in the broken state this plan removes.
- The lock helper process is a child of the launcher. Serena must not inherit its fifo. Reviewers should look at the fd-close loop whenever the spawn Python changes.
- ASCII server keys are stable across this change. A non-UTF-8 locale with non-ASCII paths can change a key once. That is an accepted one-time split, not a reason to call `sha256sum`.
- `_daemonize` runs only for the long-running reaper. `--once`, `--capture`, `--matches`, `--key`, `--port-open`, and `--hold-lock` must stay in the foreground.
