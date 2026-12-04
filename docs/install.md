# Installation

`serena-shared` is a bash launcher plus two Python modules. It uses the Python environment that already comes with Serena.

## Requirements

- Linux or macOS
- `bash` and `realpath`
- [Serena](https://github.com/oraios/serena), usually installed with `uv tool install serena-agent`

The launcher looks for `serena` at `~/.local/share/uv/tools/serena-agent/bin/serena`, then on `PATH`. Override that with [`SERENA_BIN`](configuration.md).

## Install from a checkout

```bash
git clone https://github.com/ryanwclark1/serena-shared.git
cd serena-shared
./install.sh
```

The default install symlinks into `~/.local`:

- `~/.local/bin/serena-shared` → `bin/serena-shared`
- `~/.local/lib/serena-shared/proxy.py` → `lib/proxy.py`
- `~/.local/lib/serena-shared/reaper.py` → `lib/reaper.py`

`~/.local/bin` needs to be on `PATH`. A symlink install follows this checkout, so pulling a new commit updates the command.

## Copy, move, or remove

```bash
./install.sh --copy
PREFIX=/usr/local ./install.sh --copy
./install.sh --uninstall
```

`--copy` writes regular files instead of symlinks. `PREFIX` defaults to `~/.local`. Uninstall removes `serena-shared`, `proxy.py`, and `reaper.py` from that prefix.

## Verify

```bash
command -v serena-shared
serena-shared --help-not-a-flag ; echo "exit=$?"
```

An unknown flag exits 2 and prints `unknown argument`. That is enough to show the launcher is the one on `PATH`. Client setup is the [quickstart](quickstart.md).
