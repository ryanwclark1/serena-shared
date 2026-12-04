# Quickstart

Replace the MCP client's `serena start-mcp-server` command with `serena-shared`. The client still speaks stdio. The launcher decides whether this session joins a shared server.

Open the client from a project that contains `.git` or `.serena/project.yml`. The search starts at the working directory and walks toward `/`.

## Antigravity

`~/.gemini/config/mcp_config.json`:

```json
{
  "mcpServers": {
    "serena": {
      "command": "serena-shared",
      "args": ["--context", "antigravity"]
    }
  }
}
```

## Codex

`~/.codex/config.toml`:

```toml
[mcp_servers.serena]
command = "serena-shared"
args = ["--context", "codex"]
```

## Claude Code

`.mcp.json` or `~/.claude.json`:

```json
{
  "mcpServers": {
    "serena": {
      "command": "serena-shared",
      "args": ["--context", "claude-code"]
    }
  }
}
```

## Confirm the shared server

After the first client connects, a record appears under `~/.serena/shared/servers/`. A second client with the same context, started in the same project, appends another proxy and leaves a single Serena process listening.

```bash
ls ~/.serena/shared/servers/
tail -f ~/.serena/shared/logs/*.log
```

The context is part of the server key. `codex` and `claude-code` in one repository get two servers. The default context, when you omit `--context`, is `desktop-app`.

The first client waits until Serena listens, up to `SERENA_SHARED_READY_TIMEOUT` seconds (240 by default). Later clients attach as soon as the port is open.

## One private session

```bash
SERENA_SHARED=0 serena-shared --context codex
```

That skips the shared server and runs stdio Serena with `--project-from-cwd`.
