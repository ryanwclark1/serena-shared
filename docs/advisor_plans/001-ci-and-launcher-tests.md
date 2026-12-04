# Plan 001: Add CI and launcher characterization tests

> **Executor instructions**: Follow this plan step by step. Run every
> verification command and confirm the expected result before moving to the
> next step. If anything in the "STOP conditions" section occurs, stop and
> report — do not improvise. When done, update the status row for this plan
> in `docs/advisor_plans/README.md` — unless a reviewer dispatched you and told you they
> maintain the index.
>
> **Drift check (run first)**: `git diff --stat 91b8d51..HEAD -- .github/workflows/ci.yml tests/test_launcher.py tests/test_serena_shared.py README.md`
> If any in-scope file changed since this plan was written, compare the
> "Current state" excerpts against the live code before proceeding; on a
> mismatch, treat it as a STOP condition.

## Status

- **Priority**: P1
- **Effort**: M
- **Risk**: LOW
- **Depends on**: none
- **Category**: tests
- **Planned at**: commit `91b8d51`, 2026-12-04

## Why this matters

The process that starts Serena and the reaper that kills it live in `bin/serena-shared`. That file has no tests. The four existing unit tests cover only the stdio proxy's pre-init behavior and one reaper case. There is no CI, and the README runs tests with a machine-specific uv path, so a fresh clone does not have a single command that proves the launcher still works. Later plans change PID checks, the global lock, and idle shutdown. Those changes need a harness that already passes on today's behavior.

## Current state

- `bin/serena-shared` — bash launcher. Finds `serena`, takes the shared lock, starts one streamable-HTTP Serena per `(context, project)`, then execs `lib/proxy.py`.
- `lib/reaper.py` — idle reaper. `reap_once(now)` stops a live PID whose activity file is older than `IDLE_SECONDS`.
- `lib/proxy.py` — stdio-to-HTTP proxy. Tests import `mcp`, `anyio`, and `httpx`.
- `tests/test_serena_shared.py` — unittest. Four tests, all passing on 2026-12-04 with serena-agent's Python (`mcp==1.28.1`).
- `README.md` — "Development & Testing" tells the reader to run `~/.local/share/uv/tools/serena-agent/bin/python`.
- No `.github/` directory.
- Repo test style: unittest, `tempfile.TemporaryDirectory`, `unittest.mock`. No pytest. Match `tests/test_serena_shared.py`.
- Commit messages are imperative sentences, not conventional-commit prefixes. Example: `Add theme-adaptive SVG logos, social preview, and expanded README`.

Launcher behavior these tests must lock in (do not "fix" any of it in this plan):

```bash
# bin/serena-shared
REAL_SERENA=${SERENA_BIN:-...}
REAL_PYTHON=${SERENA_PYTHON:-...}
if [[ -n "${SERENA_SHARED_LIB:-}" ]]; then
  LIB_DIR=$SERENA_SHARED_LIB
fi
# SERENA_SHARED=0, or no .git / .serena/project.yml above cwd:
#   exec serena start-mcp-server --context "$context" --project-from-cwd
# Otherwise, after flock:
#   serena start-mcp-server --transport streamable-http --host 127.0.0.1
#   --port "$ready_port" --context "$context" --project "$project"
#   --enable-web-dashboard false --open-web-dashboard false
# Unknown arguments exit 2 with "unknown argument" on stderr.
```

Reaper behavior to lock in:

```python
# lib/reaper.py reap_once
# pid missing or <= 0, or pid not alive: unlink record and activity, do not call _stop
# pid alive and (now - activity_mtime) < IDLE_SECONDS: leave the files, do not call _stop
# pid alive and idle >= IDLE_SECONDS: _stop(pid), unlink, count it
# pid=abc (ValueError): skip the file, leave it on disk
```

The existing reaper test is the pattern. It writes records under a temp `servers/` directory and patches `reaper.SERVERS_DIR`, `reaper.IDLE_SECONDS`, `reaper._pid_alive`, and `reaper._stop`.

```python
# tests/test_serena_shared.py, TestReaper.test_parse_record_and_reap_stale_and_idle
stopped = reaper.reap_once(now=5000.0)
self.assertEqual(stopped, 1)
mock_stop.assert_called_once_with(12345)
```

Python for local verification on this machine, if `python3` cannot `import mcp`:

`/home/administrator/.local/share/uv/tools/serena-agent/bin/python`

That interpreter already has `mcp==1.28.1`, `httpx`, and `anyio`. Do not pip-install into the user's home or the repo. A venv under `/tmp` is fine if you need one.

## Commands you will need

| Purpose | Command | Expected on success |
|---------|---------|---------------------|
| Syntax | `bash -n bin/serena-shared install.sh` | exit 0 |
| Compile | `python -m compileall -q lib tests` | exit 0 |
| Tests | `python -m unittest discover -s tests -v` | exit 0, all tests ok |
| Drift | `git diff --stat 91b8d51..HEAD -- bin/serena-shared lib/proxy.py lib/reaper.py` | empty (this plan must not change them) |

`python` in the table means the interpreter chosen in Step 1.

## Scope

**In scope** (the only files you should modify):

- `.github/workflows/ci.yml` (create)
- `tests/test_launcher.py` (create)
- `tests/test_serena_shared.py` (add cases only)
- `README.md` (only the "Development & Testing" section)
- `docs/advisor_plans/README.md` (status row only)

**Out of scope** (do NOT touch, even though they look related):

- `bin/serena-shared`, `lib/proxy.py`, `lib/reaper.py`, `install.sh`. Characterization only. Behavior changes belong to plans 002–006.
- Do not add pytest, a `pyproject.toml`, or a runtime dependency manifest. Runtime still uses Serena's environment.
- Do not commit `__pycache__`, a venv, or `.serena/`.

## Git workflow

- Branch: `advisor/001-ci-and-launcher-tests`
- One commit when the suite is green. Message style: `Add CI and launcher characterization tests`
- Do NOT push or open a PR.

## Steps

### Step 1: Choose a Python and confirm the current suite

```bash
PY=python3
if ! "$PY" -c 'import mcp,anyio,httpx' 2>/dev/null; then
  if [[ -x "$HOME/.local/share/uv/tools/serena-agent/bin/python" ]]; then
    PY="$HOME/.local/share/uv/tools/serena-agent/bin/python"
  else
    python3 -m venv /tmp/serena-shared-test-venv
    /tmp/serena-shared-test-venv/bin/pip install 'mcp==1.28.1'
    PY=/tmp/serena-shared-test-venv/bin/python
  fi
fi
"$PY" -c 'import mcp,anyio,httpx; print("ok", mcp.__file__)'
"$PY" -m unittest discover -s tests -v
```

**Verify**: the import line prints `ok`, and unittest prints `Ran 4 tests` and `OK`.

If `mcp==1.28.1` does not satisfy the imports in `lib/proxy.py` (symbols listed in Current state), STOP. Do not relax the tests to hide an import error.

### Step 2: Add reaper characterization tests

Append cases to `TestReaper` in `tests/test_serena_shared.py`. Use the same temp-directory and `mock.patch.object` style as `test_parse_record_and_reap_stale_and_idle`.

1. `test_reap_keeps_live_recent_server` — record `pid=12345`, activity mtime `1000`, `reap_once(now=1010)`, `_pid_alive` true for 12345, `IDLE_SECONDS` 1800. Assert `stopped == 0`, `_stop` not called, record and activity still exist.
2. `test_reap_drops_record_without_pid` — record body `context='x'\n` only. Assert `stopped == 0`, `_stop` not called, record unlinked.
3. `test_reap_leaves_non_numeric_pid` — record body `pid=abc\n`. Assert `stopped == 0`, `_stop` not called, record still exists.

Do not change the existing test.

**Verify**: `"$PY" -m unittest tests.test_serena_shared -v` → `OK` and the three new names ran.

### Step 3: Add launcher tests

Create `tests/test_launcher.py`. It must not import `mcp`. It drives `bin/serena-shared` through a stub Serena and a stub lib directory.

Harness rules:

- Repo root: `Path(__file__).resolve().parent.parent`.
- Each test uses `tempfile.TemporaryDirectory`.
- Copy every `lib/*.py` from the repo into `<tmp>/lib/`, then overwrite only `proxy.py` and `reaper.py` with the stubs below. Future plans add modules under `lib/`; copying the directory keeps those tests working.
- Stub `proxy.py` appends `sys.argv[1:]` joined by tabs to `PROXY_LOG` and exits 0.
- Stub `reaper.py` appends its argv to `REAPER_LOG`. If `sys.argv[1]` is `--capture`, `--matches`, or `--once`, `os.execv` the real repo `lib/reaper.py` (path from env `REAL_REAPER`) with the same argv. Otherwise exit 0. Today's launcher never passes those flags; the delegate is for plan 002.
- Stub Serena is an executable Python file with a shebang of `sys.executable`. It appends argv (tab-joined) to `SERENA_STUB_LOG`. If `streamable-http` is in argv, bind `127.0.0.1` on the `--port` value and sleep in a loop. Otherwise exit 0.
- Environment for every launcher run: `SERENA_BIN` (stub), `SERENA_PYTHON` (`sys.executable`), `SERENA_SHARED_LIB` (temp lib), `SERENA_SHARED_DIR` (temp shared dir), `SERENA_SHARED_PORT_FIRST=45100`, `SERENA_SHARED_PORT_LAST=45140`, `SERENA_SHARED_READY_TIMEOUT=5`, plus the log paths and `REAL_REAPER`.
- Run `[sys.executable's sibling does not matter]` — run `["bash", "<repo>/bin/serena-shared", ...]` with `cwd` set, `timeout=15`, `capture_output=True`, `text=True`.
- `addCleanup` must SIGKILL any numeric `pid=` found in `<shared>/servers/*` (skip `*.activity`). Ignore `ProcessLookupError`.

Cases:

1. `test_unknown_argument_exits_2` — args `["--bogus"]`. returncode 2. stderr contains `unknown argument`. Stub log is empty.
2. `test_shared_zero_uses_private_stdio` — a project directory that contains `.git`, env `SERENA_SHARED=0`, args `["--context", "testctx"]`. returncode 0. The single stub log line contains `start-mcp-server` and `--project-from-cwd` and does not contain `streamable-http`. `<shared>/servers` does not exist or is empty.
3. `test_no_project_marker_uses_private_stdio` — cwd has neither `.git` nor `.serena/project.yml`. Same assertions as case 2.
4. `test_second_client_reuses_server` — project dir with a `.git` directory, args `["--context", "testctx"]`. First run returncode 0. Exactly one stub line, and that line contains `--transport`, `streamable-http`, `--host`, `127.0.0.1`, `--enable-web-dashboard`, `false`, `--project`, and the `realpath` of the project. Record file under `<shared>/servers/` has a `port=` line and a `pid=` line, both integers, port in 45100–45140. Proxy log has one line containing `http://127.0.0.1:<port>/mcp`. Second run returncode 0. Stub log still has one line. Proxy log has two lines. Reaper log is non-empty (the stub was started).
5. `test_two_projects_get_different_ports` — two directories, each with `.git`. Run once each. The two record ports differ. Stub log has two `streamable-http` lines.
6. `test_project_path_with_space` — directory name `proj ect` with `.git`. The stub's `--project` argument equals `realpath` of that directory (one argv field, not split).

Parse records by splitting on the first `=`. Do not `source` them. Do not assert that `start=` is absent.

**Verify**: `"$PY" -m unittest tests.test_launcher -v` → `OK`.

### Step 4: Add CI

Create `.github/workflows/ci.yml`:

- Triggers: `push` and `pull_request`.
- Runner: `ubuntu-latest`.
- Steps: `actions/checkout@v4`, `actions/setup-python@v5` with Python `3.13`, `python -m pip install 'mcp==1.28.1'`, `bash -n bin/serena-shared install.sh`, `python -m compileall -q lib tests`, `python -m unittest discover -s tests -v`.
- No caching required. No deploy, no secrets.

**Verify**: `python3 -c 'import yaml,sys; yaml.safe_load(open(".github/workflows/ci.yml")); print("yaml-ok")'` if PyYAML is installed. If PyYAML is not installed, `python3 -c 'import pathlib; t=pathlib.Path(".github/workflows/ci.yml").read_text(); assert "unittest discover -s tests" in t and "mcp==1.28.1" in t; print("ci-ok")'` → `ci-ok`.

### Step 5: Point the README at the portable command

Replace only the code block under `## Development & Testing` so it is:

```bash
bash -n bin/serena-shared install.sh
python3 -m py_compile lib/proxy.py lib/reaper.py
python3 -m unittest discover -s tests -v
```

Under the block, add two sentences: the proxy tests import `mcp`, `httpx`, and `anyio`, which ship with `serena-agent`; if `python3` cannot import them, run the same unittest command with `serena-agent`'s Python or a venv that has `mcp==1.28.1`. Do not hardcode `/home/administrator/...`.

**Verify**: `grep -n 'uv/tools/serena-agent/bin/python' README.md` prints nothing. `bash -n bin/serena-shared install.sh` exits 0. `"$PY" -m unittest discover -s tests -v` exits 0.

## Test plan

- New reaper cases in `tests/test_serena_shared.py`, modeled on `test_parse_record_and_reap_stale_and_idle`.
- New file `tests/test_launcher.py` with the six cases in Step 3.
- No new production behavior, so there is no separate bug regression yet. Plans 002–006 add those assertions.

## Done criteria

ALL must hold:

- [ ] `"$PY" -m unittest discover -s tests -v` exits 0 and reports more than 4 tests
- [ ] `bash -n bin/serena-shared install.sh` exits 0
- [ ] `git diff --stat 91b8d51..HEAD -- bin/serena-shared lib/proxy.py lib/reaper.py install.sh` is empty
- [ ] `.github/workflows/ci.yml` exists, installs `mcp==1.28.1`, and runs `unittest discover -s tests`
- [ ] `README.md` no longer tells readers to run `~/.local/share/uv/tools/serena-agent/bin/python`
- [ ] `git status` shows no files outside the in-scope list (and no `__pycache__`)
- [ ] `docs/advisor_plans/README.md` status row for 001 is `DONE`

## STOP conditions

Stop and report back (do not improvise) if:

- The excerpts in Current state do not match the files (drift since `91b8d51`).
- Making the launcher tests pass seems to require editing `bin/serena-shared` or `lib/reaper.py`. The tests are wrong, or the plan is stale. Do not change production code.
- A launcher test hangs past its 15s timeout twice. Report the stderr of the run. Do not raise the timeout above 20s to hide a missing ready signal.
- `mcp==1.28.1` cannot import the symbols `lib/proxy.py` imports.
- The stub Serena is not killed on failure and you cannot reap it from the temp record. Fix cleanup before rerunning; do not leave listeners on 45100–45140.

## Maintenance notes

- Plan 002 changes unverified records so a live PID with no `start=` token is removed without `_stop`. It must update `test_reap_keeps_live_recent_server` in the same change. The launcher reuse test must keep passing via the stub's `--capture` / `--matches` delegate.
- Plan 004 adds a concurrency test to `tests/test_launcher.py`. Keep the harness (env vars, stubs, cleanup) in one helper so that test can call it.
- Plan 006 removes `flock`, `sha256sum`, `timeout`, `/dev/tcp`, and the `setsid` binary from the launcher. These characterization tests should still pass after that, because they use the public env vars rather than those tools directly.
- Reviewers should check that tests never read or write `~/.serena/shared` (every run sets `SERENA_SHARED_DIR`).
