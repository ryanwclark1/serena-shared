# Plan 003: Stop language-server trees when reaping an idle server

> **Executor instructions**: Follow this plan step by step. Run every
> verification command and confirm the expected result before moving to the
> next step. If anything in the "STOP conditions" section occurs, stop and
> report — do not improvise. When done, update the status row for this plan
> in `docs/advisor_plans/README.md` — unless a reviewer dispatched you and told you they
> maintain the index.
>
> **Drift check (run first)**: `git diff --stat 91b8d51..HEAD -- lib/reaper.py tests/test_serena_shared.py`
> Plan 002 is required. If `lib/reaper.py` has no `def token_matches` or `_stop` still takes only a PID, STOP and finish plan 002 first. Diff against `91b8d51` will include plan 002; that is expected. Diff that changes `bin/serena-shared` is expected from plans 002 and 004. This plan must not depend on a particular launcher revision.

## Status

- **Priority**: P1
- **Effort**: M
- **Risk**: MED
- **Depends on**: docs/advisor_plans/002-pid-identity.md
- **Category**: bug
- **Planned at**: commit `91b8d51`, 2026-12-04

## Why this matters

`reaper.py` signals the process group of the recorded Serena PID. In serena-agent 1.7.0, language servers default to their own session (`solidlsp/ls_config.py` `start_independent_lsp_process: bool = True`, applied in `solidlsp/ls.py` when it constructs `StdioLanguageServer`). `killpg` on Serena does not reach them. Serena's streamable-HTTP lifespan does not call `SerenaAgent.on_shutdown()` (`serena/mcp.py` calls it only when `transport == "stdio"`). Direct children get Linux `PR_SET_PDEATHSIG` (`SIGTERM` only). Grandchildren of those language servers do not. Idle reap can leave the language-server tree, which is the memory this tool exists to release. After this plan, reap snapshots the descendant tree of a **verified** Serena PID and signals those process groups, re-checking each leader's start time before the signal.

## Current state

After plan 002, `_stop` looks like the original group signal, plus an identity recheck. Original body, still the right fallback for the root group:

```python
def _signal_group_or_pid(pid: int, sig: int) -> bool:
    try:
        os.killpg(pid, sig)
        return True
    except (OSError, ProcessLookupError):
        pass
    try:
        os.kill(pid, sig)
        return True
    except (OSError, ProcessLookupError):
        return False


def _stop(pid: int) -> None:
    if not _signal_group_or_pid(pid, signal.SIGTERM):
        return
    for _ in range(10):
        if not _pid_alive(pid):
            return
        time.sleep(0.3)
    _signal_group_or_pid(pid, signal.SIGKILL)
```

Plan 002 changes the signature to `_stop(pid, token)` and returns immediately when `token_matches(pid, token)` is false. Keep that guard.

Why the snapshot has to include more than Serena's group: a language server started with `start_new_session=True` has `pgid == pid`, different from Serena's pgid. Workers that did not call `setsid` share the language server's pgid.

`/proc/<pid>/task/<pid>/children` lists child PIDs separated by spaces. It exists on Linux. macOS has no `/proc`. On macOS, `ps -ax -o pid=,ppid=,pgid=` is the tree source.

Do not import `psutil`. The reaper stays stdlib-only, same as the rest of `lib/reaper.py`.

## Commands you will need

| Purpose | Command | Expected on success |
|---------|---------|---------------------|
| Tests | `python -m unittest tests.test_serena_shared -v` | exit 0, `OK` |
| Full suite | `python -m unittest discover -s tests -v` | exit 0, `OK` |

Use the Python from plan 001 that can import `mcp`.

## Scope

**In scope**:

- `lib/reaper.py`
- `tests/test_serena_shared.py`
- `docs/advisor_plans/README.md` (status row only)

**Out of scope**:

- `bin/serena-shared`. Do not change how servers are spawned.
- Do not set `start_independent_lsp_process` in Serena's config, and do not tell the user to. Those processes are in their own session on purpose during normal operation.
- Do not signal a process group whose leader was not in the snapshot.
- Do not lengthen the wait past 10 seconds.
- Do not add `psutil` or any third-party package.

## Git workflow

- Branch: `advisor/003-reap-lsp-trees`
- One commit. Message: `Stop language-server process trees when reaping an idle Serena`
- Do NOT push or open a PR.

## Steps

### Step 1: Add a pure classifier

In `lib/reaper.py` add:

```python
def classify_snapshot(pgid_by_pid: dict[int, int]) -> tuple[set[int], set[int]]:
    """Return (group_ids_to_signal, single_pids).

    A process group is signaled only when its leader pid is part of the
    snapshot. Any snapshotted pid whose pgid is missing or whose leader is
    outside the snapshot is returned as a single pid.
    """
```

Rules:

- `groups` is the set of pgids that are themselves keys of `pgid_by_pid`.
- `singles` is the set of pids whose pgid is not a key of `pgid_by_pid`.
- A worker with `pid=21, pgid=20` and a leader `pid=20, pgid=20` contributes group `20` and is not also a single.
- A pid with `pgid=99` when `99` is not a key contributes that pid as a single.

This function performs no I/O and sends no signals.

**Verify**: unit test `test_classify_snapshot_keeps_foreign_groups_inside_the_tree`:

- Input `{10: 10, 20: 20, 21: 20, 30: 99}`
- Groups equal `{10, 20}`
- Singles equal `{30}`

### Step 2: Snapshot descendants

Add `snapshot_tree(root: int) -> dict[int, tuple[int, str]]` returning `pid -> (pgid, start_id)`.

Linux (`sys.platform != "darwin"`):

- `start_id` is the `/proc/<pid>/stat` starttime field, parsed the same way as plan 002 (text after the last `)`, whitespace split, index 19). If you already have that parser from `capture_token`, call it. Do not duplicate a second, looser parser.
- Children come from `/proc/<pid>/task/<pid>/children`.
- Walk breadth-first including `root`. Skip a pid you cannot stat. Do not raise.

macOS:

- One `ps -ax -o pid=,ppid=,pgid=` invocation, `LC_ALL=C`.
- Build the parent map and walk descendants of `root`, including `root`.
- `start_id` is the same epoch string `capture_token` uses for macOS, without the nonce (`LC_ALL=C ps -o lstart=`). A pid you cannot read is skipped.

On a platform you do not recognize, return `{}`.

Add `test_snapshot_tree_includes_self` : `snapshot_tree(os.getpid())` contains `os.getpid()` on Linux and on macOS. If `snapshot_tree` returns `{}` on Linux, the `/proc` walk is wrong. STOP and fix it. Do not skip this test.

### Step 3: Replace the body of `_stop`

Signature stays `_stop(pid: int, token: str) -> None`.

1. If `not token_matches(pid, token)`, return. Do not snapshot, do not signal.
2. `snap = snapshot_tree(pid)`.
3. If `snap` is empty, fall back to the plan 002 behavior: signal the verified root's group (or the pid if `killpg` fails), wait until the root is dead or 10 seconds have passed, then SIGKILL the root the same way. Still do not signal any other PID.
4. Otherwise classify ` {p: pg for p, (pg, _) in snap.items()} `.
5. SIGTERM every classified group with `os.killpg`, and SIGTERM every single with `os.kill`, but only after re-reading that pid's start id and confirming it equals the snapshotted start id. `OSError` / `ProcessLookupError` on a signal is ignored.
6. Wait until `_pid_alive(pid)` is false or 10 seconds elapse, checking **before** sleeping, sleeping 0.2s. A root that is already dead must not sleep.
7. SIGKILL using the same classify result and the same start-id recheck. Do not build a new process list for the SIGKILL pass. A PID that appeared after the snapshot is not signaled.

`reap_once` already calls `_stop` only after `token_matches`. Leave that order. After `_stop` returns:

- If `not _pid_alive(pid)` or `not token_matches(pid, token)`: unlink the record and the activity file, and increment `stopped`.
- If the PID is still the verified process: leave both files, do not increment `stopped`, and `_log` that the pid survived.

Update `test_parse_record_and_reap_stale_and_idle`. `_stop` is mocked there, so it does not kill, `_pid_alive` stays true, and `token_matches` stays true. The record must remain and `stopped` must be 0. Assert `_stop` was still called once with `(12345, token)`. Add a sibling test where `_pid_alive` is true before `_stop` and false after it (a list side_effect). That sibling expects the record to be removed and `stopped == 1`.

Add a test that calls the real `_stop` with:

- `token_matches` patched true
- `snapshot_tree` patched to `{10: (10, "s10"), 20: (20, "s20"), 21: (20, "s20"), 30: (99, "s30")}`
- a start-id reader patched to return the snapshotted ids
- `_pid_alive` patched false so the wait does not sleep
- `os.killpg` and `os.kill` patched

Assert `killpg` was called with `(10, SIGTERM)` and `(20, SIGTERM)`, and `os.kill` was called with `(30, SIGTERM)`. Assert `killpg` was not called with pgid `99`. Assert the same three targets received `SIGKILL`.

Add a test that `_stop` with `token_matches` false does not call `snapshot_tree` or `os.killpg`.

**Verify**: `python -m unittest tests.test_serena_shared -v` → `OK`.

### Step 4: Full suite

**Verify**: `python -m unittest discover -s tests -v` → `OK`. `bash -n bin/serena-shared` → exit 0. `git diff --name-only` shows no `bin/serena-shared` change from this plan's commit (compare against the branch point if earlier plans already changed it).

## Test plan

- `classify_snapshot` fixture `{10: 10, 20: 20, 21: 20, 30: 99}` as in Step 1.
- `snapshot_tree(os.getpid())` includes the current process.
- `_stop` signals group leaders 10 and 20 and single 30, and does not `killpg` 99.
- `_stop` does nothing when `token_matches` is false.
- `test_parse_record_and_reap_stale_and_idle` expects `stopped == 0` and the record kept when `_stop` is mocked and the PID stays alive. A sibling expects `stopped == 1` and the record removed when `_pid_alive` becomes false after `_stop`.

## Done criteria

ALL must hold:

- [ ] `python -m unittest discover -s tests -v` exits 0
- [ ] `classify_snapshot({10: 10, 20: 20, 21: 20, 30: 99})` returns groups `{10, 20}` and singles `{30}` (covered by a test, not a manual check)
- [ ] `_stop` returns before any signal when `token_matches` is false (covered by a test)
- [ ] The SIGKILL pass does not call `snapshot_tree` a second time (test patches it and asserts `call_count == 1`)
- [ ] No `psutil` import in `lib/reaper.py`
- [ ] No files outside the in-scope list are modified
- [ ] `docs/advisor_plans/README.md` status row for 003 is `DONE`

## STOP conditions

Stop and report back (do not improvise) if:

- Plan 002's `token_matches` is not in `lib/reaper.py`.
- `snapshot_tree(os.getpid())` is empty on Linux.
- You believe you need to signal every process group you can see in `ps`, rather than groups whose leaders are in the snapshot.
- Serena's layout no longer matches the versions cited above and language servers are in Serena's process group. Confirm with the installed `solidlsp` `start_independent_lsp_process` default. If it is now false, STOP and report that. Do not invent a different shutdown mechanism.
- The wait loop sleeps when `_pid_alive` is already false. The existing tests mock that and will become slow; fix the order instead of raising timeouts.

## Maintenance notes

- A descendant that exits and has its PID reused between snapshot and signal is skipped by the start-id recheck. Reviewers should look for any signal site that does not recheck.
- If `/proc/.../children` is empty because Serena already died, the snapshot is empty and only the root fallback runs. Callers must snapshot before SIGTERM. The order in Step 3 does that.
- Plan 006 may add reaper subcommands. Keep them in front of the daemon loop so importing `classify_snapshot` and running `--once` do not fork.
- pdeathsig remains a backstop for the direct language-server process. This plan is what covers grandchildren. Do not remove anything in Serena.
