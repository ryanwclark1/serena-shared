# Development

The test suite drives `bin/serena-shared` with a stub Serena and a private state directory, and it calls the reaper functions directly. Proxy tests import `mcp`, `httpx`, and `anyio` from Serena's environment.

```bash
bash -n bin/serena-shared install.sh
python3 -m compileall -q lib tests
python3 -m unittest discover -s tests -v
```

If `python3` cannot import `mcp`, run that same unittest command with `serena-agent`'s Python, or with a virtualenv that has `mcp==1.28.1`.

GitHub Actions on push and pull request installs `mcp==1.28.1` and runs `unittest discover -s tests`. The docs workflow builds this site with `mkdocs build --strict` and publishes `main` to GitHub Pages.

Launcher tests copy `lib/` into a temp directory and replace the proxy and the long-running reaper with stubs. Identity, port, key, and lock subcommands still execute `lib/reaper.py` from the checkout. Nothing in the suite writes to `~/.serena/shared`.
