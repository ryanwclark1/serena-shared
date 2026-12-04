# How it works

```mermaid
flowchart LR
    C1["Agent session"] -->|stdio| P1["proxy.py"]
    C2["Agent session"] -->|stdio| P2["proxy.py"]
    P1 -->|"127.0.0.1:29100/mcp"| S["Serena and its language servers"]
    P2 -->|"127.0.0.1:29100/mcp"| S
    R["reaper.py"] -.->|"idle shutdown"| S
```

Each client invocation is one proxy. Serena is started once per project and context.

## Finding the project

The launcher accepts `--project` (or `SERENA_PROJECT`). Otherwise it walks from the working directory to the first directory that contains `.serena/project.yml` or `.git`.

When that walk finds nothing, a shared server would have no boundary. The launcher runs a private stdio Serena with `--project-from-cwd` instead. `SERENA_SHARED=0` does the same thing even inside a repository.

If the resolved path is `$HOME`, including an explicit `--project` of the home directory, the launcher prints `serena-shared: refusing to index $HOME` and exits 1. A repository that lives under your home directory and has its own `.git` or `.serena/project.yml` is a normal shared project.

## One record per server

The record name is the SHA-256 of the context, a NUL byte, and the absolute project path, encoded as UTF-8. ASCII paths stay stable across machines that use the same encoding. The record stores the port, pid, a start identity, the context, and the project.

The shared server listens on `127.0.0.1` in the range 29100–29199. A port already written in another record is left alone, and so is a port that is already accepting connections. The dashboard flags passed to Serena are off.

The launcher holds a global lock only while it reads or writes that record and, when needed, starts the process. The wait for Serena to listen happens after the lock is released, so a slow first project does not block a second project from choosing its own port.

## Start identity

At spawn the launcher captures a start identity for the new pid: on Linux, the kernel start time plus a nonce that is present in that process's initial environment. The record is written only when that capture succeeds.

A later client attaches only when the pid in the record is still that same process. The reaper uses the same check before it signals anyone. A missing token, a recycled pid, or a nonce that does not match causes the record to be deleted. Nothing is signaled in that case. Records written before this field existed are dropped the same way, without a kill.

## The proxy

`proxy.py` bridges stdio MCP to the server's streamable-HTTP endpoint. Some clients send `server/discover` and early notifications before `initialize` finishes. The proxy answers `server/discover` locally with JSON-RPC error `-32601` and drops those early notifications, so the HTTP server does not see them and reject the session.

When the proxy exits it sends `DELETE /mcp`, which drops the server-side session for that client. The shared Serena process keeps running for the other clients.

## Idle shutdown

`reaper.py` polls every 60 seconds. A server whose activity file is older than 1800 seconds is a candidate. Activity is the record's `.activity` file, touched while a client is attached.

For a verified server the reaper snapshots that process and its descendants, then signals the process groups whose leaders are in the snapshot. A process whose group leader sits outside the snapshot is signaled on its own. Groups that were never part of the snapshot are left alone. If the original server is still the same process after the attempt, the record stays so the next poll can retry. Both intervals are [configuration](configuration.md).
