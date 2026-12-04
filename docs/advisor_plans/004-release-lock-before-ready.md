# Plan 004: Release the global lock before waiting for Serena

> **Executor instructions**: Follow this plan step by step. Run every
> verification command and confirm the expected result before moving to the
> next step. If anything in the "STOP conditions" section occurs, stop and
> report — do not improvise. When done, update the status row for this plan
> in `docs/advisor_plans/README.md` — unless a reviewer dispatched you and told you they
> maintain the index.
>
> **Drift check (run first)**: `git diff --stat 91b8d51..HEAD -- bin/serena-shared tests/test_launcher.py`
> Plan 002 must be DONE. It rewrote `read_record`, added `our_server`, and writes a `start=` field. Those diffs versus `91b8d51` are expected. If `our_server` does not exist in `bin/serena-shared`, STOP. Plan 006 may not have run yet; the lock is still `flock` unless you find `lock_acquire`. Use whichever is present.

## Status

- **Priority**: P1
- **Effort**: S
- **Risk**: MED
- **Depends on**: docs/advisor_plans/002-pid-identity.md
- **Category**: perf
- **Planned at**: commit `91b8d51`, 2026-12-04

## Why this matters

`bin/serena-shared` holds `flock` on `~/.serena/shared/lock` through `wait_until_ready`. That wait is up to `SERENA_SHARED_READY_TIMEOUT` (default 240 seconds) and covers Serena's cold start. A client opening a second project blocks for the whole wait, so the tool that exists to make the next session instant stalls every session while one project indexes. After this plan the lock covers only "read or write the record, including reserving the port". The ready wait happens after the lock is released. Ports named in any record count as taken even when they are not listening yet, so two projects cannot pick the same port during that wait.

## Current state

As of `91b8d51`, the lock wraps the whole start and the ready wait. Plan 002 keeps that shape and adds identity checks.

```bash
# bin/serena-shared, 91b8d51
mkdir -p "$SHARED_DIR/servers" "$SHARED_DIR/logs"
exec 9>"$SHARED_DIR/lock"
flock 9

# start_server() calls pick_port, spawns, write_record, then wait_until_ready
# caller:
read_record
if pid_alive "${pid:-}"; then
  if ! port_open "${port:-0}"; then
    wait_until_ready "$pid" "$port"
  fi
else
  start_server
  read_record
fi
# ... port check, touch activity, ensure_reaper ...
flock -u 9
exec 9>&-
```

`pick_port` only skips ports where `port_open` succeeds. A Serena that has a record but is not listening yet looks free.

After plan 002 the attach predicate is `our_server`, not `pid_alive`, and `start_server` writes `start=` only after `--capture` succeeds. Preserve both. `set -euo pipefail` is on. A failing `our_server` must stay in the condition of an `if`.

`wait_until_ready` prints a stderr line and returns 1 when the PID dies or the timeout expires. Keep that function's messages.

Plan 001's launcher tests live in `tests/test_launcher.py` and already set `SERENA_SHARED_DIR`, `SERENA_BIN`, `SERENA_PYTHON`, `SERENA_SHARED_LIB`, and a private port range. Reuse that harness. Do not open a second copy of it.

## Commands you will need

| Purpose | Command | Expected on success |
|---------|---------|---------------------|
| Syntax | `bash -n bin/serena-shared` | exit 0 |
| Launcher tests | `python -m unittest tests.test_launcher -v` | exit 0, `OK` |
| Full suite | `python -m unittest discover -s tests -v` | exit 0, `OK` |

## Scope

**In scope**:

- `bin/serena-shared`
- `tests/test_launcher.py`
- `docs/advisor_plans/README.md` (status row only)

**Out of scope**:

- `lib/reaper.py`, except if you discover plan 002's `--capture` is broken. Then STOP. Do not patch the reaper here.
- Do not change the `$HOME` branch (plan 005) or replace `flock` (plan 006).
- Do not delete another project's record because its port is reserved. A stale record occupies one port in a 100-port range until that project's own client drops it.

## Git workflow

- Branch: `advisor/004-release-lock-before-ready`
- One commit. Message: `Release the shared lock before waiting for Serena to listen`
- Do NOT push or open a PR.

## Steps

### Step 1: Reserve ports that records already name

Add `port_in_records` next to `pick_port`. It returns 0 when any file in `"$SHARED_DIR/servers"` other than the current `$record` and other than `*.activity` contains a line exactly `port=<candidate>`. Candidates are decimal strings. Do not `source` those files.

`pick_port` skips a candidate when `port_in_records` returns 0, then skips it when `port_open` returns 0, and otherwise prints it.

**Verify**: `bash -n bin/serena-shared` exits 0.

### Step 2: Split spawn from wait

Rename the work inside `start_server` that picks a port, spawns, captures a token, writes the record, and touches the activity file to `spawn_server`. It must not call `wait_until_ready`.

`spawn_server` still returns 1 without writing a record when the port range is exhausted or `--capture` returns empty (plan 002 kills the child it just spawned in that case). Keep that.

After the function returns 0, `port`, `pid`, and `start` are set and the record is on disk.

Replace the locked region with this order:

1. Acquire the existing lock (`flock 9` after `exec 9>"$SHARED_DIR/lock"`, or `lock_acquire` if plan 006 already replaced it).
2. `read_record`.
3. If `our_server` succeeds, remember `ready_port=$port` and `ready_pid=$pid`. Do not remove the record.
4. Otherwise remove `$record` and `$record.activity` if the record exists, clear `port` `pid` `start`, and call `spawn_server`. On failure, release the lock and exit 1. On success, remember `ready_port` and `ready_pid` from the variables `spawn_server` set.
5. Release the lock. With flock that is `flock -u 9` and `exec 9>&-`. With plan 006's helper, call `lock_release` only.
6. After the lock is released, if the port is not open, call `wait_until_ready "$ready_pid" "$ready_port"`. If that returns non-zero, exit 1.
7. Keep the existing "is not listening" check, activity touch, `ensure_reaper`, and `exec` of the proxy, all outside the lock.

No path may call `wait_until_ready` while the lock is held. Grep is the check.

**Verify**: `bash -n bin/serena-shared` exits 0. `python -m unittest tests.test_launcher -v` → `OK` (the old reuse and two-project tests still pass).

### Step 3: Add the non-interference test

Add `test_slow_start_does_not_block_other_project` to `tests/test_launcher.py`.

Extend the Serena stub so when `SERENA_STUB_DELAY` is set to a number of seconds, it writes `bound-wait` to the stub log, sleeps that long, then binds the port. Default remains bind-immediately so existing tests stay fast.

The test:

1. Project A and project B, each with `.git`, different directories, same context `testctx`.
2. Env `SERENA_STUB_DELAY=3` and `SERENA_SHARED_READY_TIMEOUT=10`.
3. Start A in a background `subprocess.Popen` with the same bash invocation as the other tests. Do not wait for it yet.
4. Poll until a record exists under the shared dir or 2 seconds pass.
5. Start B and wait for it with `timeout=8`.
6. B's returncode is 0. B's record exists. A's record exists. The ports differ.
7. Wall time from starting B to B returning is under 5 seconds. A is still inside its 3 second sleep when B is launched, so a lock held across A's ready wait would push B past 3 seconds and often past the 5 second budget. Use `time.monotonic`.
8. Cleanup kills both recorded PIDs and waits on the A process.

If B takes more than 5 seconds, the lock is still held across the wait or B is waiting on A's port. Do not raise the budget. Fix the lock scope.

**Verify**: `python -m unittest tests.test_launcher.LauncherTest.test_slow_start_does_not_block_other_project -v` → `OK`. Then `python -m unittest discover -s tests -v` → `OK`.

The class name in that command must match whatever class holds the other launcher tests. If plan 001 used a different class name, use that name.

## Test plan

- Existing reuse, two-project, spaced-path, and private-stdio tests still pass.
- New: a 3s delayed bind on project A does not keep project B from finishing within 5s, and the two records use different ports.
- New, if the harness can do it without sleeping: write a foreign record that names port `45100` with a fake pid, set the port range to `45100-45102`, and assert the launched server's port is not `45100`. One second of stub work is acceptable. Skip this only if the foreign record's key collides with the test project; put the foreign file at a fixed name `othermachine` that is not the sha256 of the test context and project.

## Done criteria

ALL must hold:

- [ ] `bash -n bin/serena-shared` exits 0
- [ ] `grep -n wait_until_ready bin/serena-shared` shows the call after the lock release. There is no `wait_until_ready` between the acquire and the release
- [ ] `python -m unittest discover -s tests -v` exits 0
- [ ] `test_slow_start_does_not_block_other_project` exists and passed in that run
- [ ] `pick_port` consults `port_in_records` before `port_open`
- [ ] No files outside the in-scope list are modified
- [ ] `docs/advisor_plans/README.md` status row for 004 is `DONE`

## STOP conditions

Stop and report back (do not improvise) if:

- `our_server` is missing. Plan 002 has not landed.
- The slow-start test cannot pass without holding the lock during `wait_until_ready`. That means port reservation is racy. Fix reservation; do not drop the test.
- Two concurrent spawns for the **same** project both exec Serena. The lock must still cover the same-key check-and-spawn.
- You need a new lock file per project. One global lock, held for a short critical section, is the design.

## Maintenance notes

- Anything added to the locked region runs while every other project is blocked. Keep I/O there to record reads, record writes, and the port scan.
- Plan 006 replaces `flock 9` / `flock -u 9` with `lock_acquire` / `lock_release`. The ready wait stays outside that pair.
- A record left behind by a crashed spawn keeps its port reserved. That is one slot in `SERENA_SHARED_PORT_FIRST`–`SERENA_SHARED_PORT_LAST`, not a leak of a process.
