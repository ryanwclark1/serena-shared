# Configuration

Flags and environment variables are read by `serena-shared` on each client start. The reaper reads the idle and poll values from the environment it was started with.

## Flags

| Flag | Meaning |
| --- | --- |
| `--context NAME` | Client context stored in the server key. Default: `desktop-app`. `NAME` must be non-empty. |
| `--project PATH` | Project root. Skips the walk up to `.git` or `.serena/project.yml`. |

`--context=NAME` and `--project=PATH` are accepted too. Any other argument exits 2 with `unknown argument`.

## Environment

| Variable | Default | Description |
| --- | --- | --- |
| `SERENA_SHARED` | `1` | `0` runs a private stdio Serena and skips the shared server. |
| `SERENA_PROJECT` | empty | Project root when `--project` is omitted. |
| `SERENA_BIN` | `~/.local/share/uv/tools/serena-agent/bin/serena`, then `PATH` | `serena` executable. |
| `SERENA_PYTHON` | The `python` next to `SERENA_BIN`, then `python3` | Interpreter that can import `mcp`, `httpx`, and `anyio`. |
| `SERENA_SHARED_LIB` | `../lib` next to the launcher, or `~/.local/lib/serena-shared` | Directory containing `proxy.py` and `reaper.py`. |
| `SERENA_SHARED_DIR` | `~/.serena/shared` | Records, lock, and logs. |
| `SERENA_SHARED_IDLE_SECONDS` | `1800` | Idle time before the reaper stops a server. |
| `SERENA_SHARED_REAPER_POLL` | `60` | Seconds between reaper passes. |
| `SERENA_SHARED_PORT_FIRST` | `29100` | First localhost port the launcher may bind. |
| `SERENA_SHARED_PORT_LAST` | `29199` | Last localhost port the launcher may bind. |
| `SERENA_SHARED_READY_TIMEOUT` | `240` | Seconds to wait for a new server to listen. |

Example: keep idle servers for ten minutes and use a private state directory.

```bash
export SERENA_SHARED_IDLE_SECONDS=600
export SERENA_SHARED_DIR="$HOME/.serena/shared-work"
```

The port range is per state directory. Two checkouts that share `SERENA_SHARED_DIR` share the range and the records.
