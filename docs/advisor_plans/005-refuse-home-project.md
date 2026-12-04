# Plan 005: Refuse to launch when the project root is $HOME

> **Executor instructions**: Follow this plan step by step. Run every
> verification command and confirm the expected result before moving to the
> next step. If anything in the "STOP conditions" section occurs, stop and
> report — do not improvise. When done, update the status row for this plan
> in `docs/advisor_plans/README.md` — unless a reviewer dispatched you and told you they
> maintain the index.
>
> **Drift check (run first)**: `git diff --stat 91b8d51..HEAD -- bin/serena-shared README.md tests/test_launcher.py`
> Plans 001, 002, and 004 may already have edited `bin/serena-shared` below the `$HOME` check. The `$HOME` check itself should still match the excerpt. If that `if` block is gone or no longer calls `private_stdio`, STOP and reconcile with the live script before editing. Plan 001 must be DONE so `tests/test_launcher.py` exists.

## Status

- **Priority**: P2
- **Effort**: S
- **Risk**: LOW
- **Depends on**: docs/advisor_plans/001-ci-and-launcher-tests.md
- **Category**: bug
- **Planned at**: commit `91b8d51`, 2026-12-04

## Why this matters

If `~/.git` or `~/.serena/project.yml` exists, the launcher's walk selects `$HOME` as the project. The script prints `refusing to index $HOME` and then execs Serena with `--project-from-cwd`. From a directory inside `$HOME` that has no nearer project marker, Serena selects `$HOME` again and indexes the home directory. The README calls this a private-stdio fallback. The error string calls it a refusal. Those disagree, and the dangerous case still indexes home. After this plan, a resolved project of `$HOME` exits 1 and does not start Serena.

## Current state

`bin/serena-shared`, the guard as of `91b8d51` (it sits before `mkdir` of the shared dir and before the lock):

```bash
# ~/.serena/project.yml would make $HOME a Serena project. Refuse it even if
# a caller passes --project explicitly.
if [[ "$project" == "$HOME" ]]; then
  echo "serena-shared: refusing to index \$HOME" >&2
  private_stdio
fi
```

`private_stdio` is:

```bash
private_stdio() {
  exec "$REAL_SERENA" start-mcp-server --context "$context" --project-from-cwd
}
```

`project` has already been through `realpath`. `$HOME` has not. Compare against `realpath` of `$HOME`.

README line in "Key Features":

```markdown
- **Safe private-stdio fallback:** Automatically falls back to a private stdio Serena process when launched outside a `.git` / `.serena/project.yml` boundary, when `$HOME` would be indexed, or when `SERENA_SHARED=0`.
```

Keep the fallback for "no project marker" and for `SERENA_SHARED=0`. Remove `$HOME` from that sentence.

Launcher tests from plan 001 set `SERENA_BIN`, `SERENA_PYTHON`, `SERENA_SHARED_LIB`, and `SERENA_SHARED_DIR`, and they cleanup recorded PIDs. Add the new cases there. The test process's real `$HOME` must not be used as the guarded home; set `HOME` in the subprocess env to a temp directory.

## Commands you will need

| Purpose | Command | Expected on success |
|---------|---------|---------------------|
| Syntax | `bash -n bin/serena-shared` | exit 0 |
| Tests | `python -m unittest tests.test_launcher -v` | exit 0, `OK` |
| Full suite | `python -m unittest discover -s tests -v` | exit 0, `OK` |

## Scope

**In scope**:

- `bin/serena-shared` (the `$HOME` check and its comment only, plus a `home_real` assignment next to it)
- `README.md` (the one fallback bullet, and a single new sentence under Troubleshooting or Key Features)
- `tests/test_launcher.py`
- `docs/advisor_plans/README.md` (status row only)

**Out of scope**:

- Do not change `private_stdio`, the `SERENA_SHARED=0` path, or the empty-project path.
- Do not change record format, the lock, or the reaper.
- Do not special-case a subdirectory of `$HOME` that has its own `.git`. That subdirectory is a normal project and must still start a shared server.

## Git workflow

- Branch: `advisor/005-refuse-home-project`
- One commit. Message: `Refuse to launch Serena when the project root is the home directory`
- Do NOT push or open a PR.

## Steps

### Step 1: Exit instead of falling through

Replace the guard with:

```bash
home_real=$(realpath "$HOME")
# A ~/.git or ~/.serena/project.yml marker would make $HOME the project.
# private stdio uses --project-from-cwd and would select $HOME again.
if [[ "$project" == "$home_real" ]]; then
  echo "serena-shared: refusing to index \$HOME" >&2
  exit 1
fi
```

Do not call `private_stdio` on this path. Explicit `--project "$HOME"` from a real repository also exits 1. That is intentional: the previous behavior quietly indexed the cwd instead, which did not match the error string.

**Verify**: `bash -n bin/serena-shared` exits 0. `grep -n 'refusing to index' bin/serena-shared` shows the `exit 1` path and does not show `private_stdio` on the following line.

### Step 2: Tests

Add these cases to `tests/test_launcher.py`. Each sets `HOME` to a fresh temp directory and `SERENA_SHARED_DIR` to a directory inside it. Use the existing stub Serena. Assert the stub log does not gain a line.

1. `test_home_marker_does_not_start_serena` — `HOME/.serena/project.yml` exists (contents can be empty). cwd is `HOME/sub` with no `.git`. Args `["--context", "testctx"]`. returncode 1. stderr contains `refusing to index`. Stub log is empty.
2. `test_explicit_home_project_is_refused` — cwd is a normal project with `.git` inside the temp home, args `["--context", "testctx", "--project", home]`. returncode 1. stderr contains `refusing to index`. Stub log is empty.
3. `test_project_inside_home_still_starts` — cwd is `HOME/work` and `HOME/work/.git` exists. No marker on `HOME` itself. returncode 0. Stub log contains `streamable-http` and the realpath of `HOME/work`.

**Verify**: `python -m unittest tests.test_launcher -v` → `OK`.

### Step 3: README

Replace the fallback bullet so it no longer says `$HOME` would be indexed as a fallback. Keep the no-marker case and `SERENA_SHARED=0`.

Add one sentence beside it: if the resolved project root is `$HOME`, `serena-shared` exits 1 and does not start Serena, including when `--project` is `$HOME`.

**Verify**: `grep -n 'when `$HOME` would be indexed' README.md` prints nothing. `python -m unittest discover -s tests -v` → `OK`.

## Test plan

- Home marker, cwd inside home with no nearer marker: exit 1, Serena not executed.
- `--project "$HOME"` from a real repo: exit 1, Serena not executed.
- A repo that lives under `$HOME` and has its own `.git`: shared server still starts.
- Existing private-stdio tests (`SERENA_SHARED=0`, no marker) still pass.

## Done criteria

ALL must hold:

- [ ] `bash -n bin/serena-shared` exits 0
- [ ] The `$HOME` branch calls `exit 1` and does not call `private_stdio`
- [ ] The comparison uses `realpath` of `$HOME`
- [ ] `python -m unittest discover -s tests -v` exits 0, including the three new tests
- [ ] README fallback bullet does not list `$HOME` as a case that starts Serena
- [ ] No files outside the in-scope list are modified
- [ ] `docs/advisor_plans/README.md` status row for 005 is `DONE`

## STOP conditions

Stop and report back (do not improvise) if:

- The `$HOME` block is not the excerpt and you cannot find a single place that decides the home case. Report the live code.
- A test can only pass by unsetting the stub and calling the real `serena` binary. The stub must observe "not exec'd" by an empty log.
- `realpath "$HOME"` fails in the test environment. Use a real temp directory as `HOME`, not a missing path.

## Maintenance notes

- `find_project_root` stops at the nearest `.git` or `.serena/project.yml`. A home marker wins only when no nearer marker exists. Do not "fix" the walk to skip `$HOME`; the explicit exit is the guard.
- Reviewers should check case 3: a project stored under the home directory is the normal case and must keep working.
- Quietly indexing cwd when `--project` is `$HOME` is the old behavior. Do not restore it.
