---
title: serena-shared
---

<img class="serena-hero serena-hero--light" src="assets/logo-light.svg" alt="serena-shared">
<img class="serena-hero serena-hero--dark" src="assets/logo-dark.svg" alt="serena-shared">

[![CI](https://github.com/ryanwclark1/serena-shared/actions/workflows/ci.yml/badge.svg)](https://github.com/ryanwclark1/serena-shared/actions/workflows/ci.yml)
[![Docs](https://github.com/ryanwclark1/serena-shared/actions/workflows/docs.yml/badge.svg)](https://ryanwclark1.github.io/serena-shared/)

Share one [Serena](https://github.com/oraios/serena) MCP server, and the language servers it starts, across every agent session in the same project and context.

A stdio MCP client normally starts its own Serena process. On a large repository that process brings up Pyright, tsserver, rust-analyzer, gopls, and the rest of the language-server stack. Five sessions then means five of those stacks. `serena-shared` keeps the client command looking like stdio and attaches every session for one `(project, context)` to a single streamable-HTTP server on `127.0.0.1`.

## Why

| Setup, five sessions in one repository | Processes | Approximate RAM | Startup for sessions 2–5 |
| --- | --- | --- | --- |
| Standard stdio `serena` | 5× Serena + 5× language-server stacks | ~25–30 GB | ~20–30s each |
| `serena-shared` | 1× Serena + 1× language-server stack + 5× `proxy.py` (~8 MB) | ~5.8 GB | Under a second once the server is listening |

Figures vary with the repository and which language servers Serena starts. The shape of the savings is one stack instead of one stack per session.

## What it does

- **One server per project and context.** The key is the SHA-256 of the context, a NUL byte, and the project path. `codex` and `claude-code` in the same repository stay separate, and so do two repositories.
- **Stdio for the client, HTTP for the server.** Each client runs a small proxy. The proxy speaks MCP on stdin and streamable HTTP to the shared server.
- **Private stdio when there is no project.** Outside a `.git` or `.serena/project.yml` boundary, or with `SERENA_SHARED=0`, the launcher runs a normal stdio Serena.
- **No home-directory index.** If the resolved project root is `$HOME`, the launcher exits 1 and prints `refusing to index`.
- **Idle shutdown.** A background reaper stops a server that has been idle, and the process groups of its descendant tree, after 30 minutes.
- **No extra Python packages.** The proxy and the reaper use the `mcp`, `httpx`, and `anyio` already installed with `serena-agent`.

## Get started

- [Install serena-shared](install.md)
- [Point a client at it](quickstart.md)
- [See how a session is attached](how-it-works.md)
- [Change ports, idle time, and paths](configuration.md)
- [Read logs and restart a server](troubleshooting.md)
