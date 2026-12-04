# Troubleshooting

State lives in `~/.serena/shared/` unless `SERENA_SHARED_DIR` points somewhere else.

```bash
ls ~/.serena/shared/servers/
tail -n 50 ~/.serena/shared/logs/*.log
tail -f ~/.serena/shared/reaper.log
```

`servers/<key>` is the record (`port`, `pid`, `start`, `context`, `project`). `servers/<key>.activity` is touched while a client is connected. `logs/<key>.log` is that server's stdout and stderr. A restart moves the log to `<key>.log.prev`.

## A session is private when you expected it to be shared

The working directory is not inside a project, or `SERENA_SHARED=0` is set. The launcher only shares a directory that contains `.git` or `.serena/project.yml`, or an explicit `--project` of such a directory. Run the client from the repository root, or pass `--project`.

## `refusing to index $HOME`

The project root resolved to your home directory. That includes a `.serena/project.yml` or `.git` sitting directly in `$HOME`, and an explicit `--project` of `$HOME`. Move the marker into the repository, or pass that repository as `--project`.

## The second client is slow, or Serena exits before it listens

The first start waits up to `SERENA_SHARED_READY_TIMEOUT` seconds. If Serena dies first, the launcher prints `Serena exited before it listened` and the last lines of `logs/<key>.log`. If it is still starting when the wait ends, the message is `Serena is still starting for <project> (<context>); retry this client.` Run the client again. The record is already written, and the next attempt attaches if the port is open.

`no free port in 29100-29199` means every port in the range is either recorded or already accepting connections. Widen `SERENA_SHARED_PORT_FIRST` and `SERENA_SHARED_PORT_LAST`, or remove a record whose server is gone.

## Restart one shared server

```bash
kill "$(awk -F= '/^pid=/ {print $2}' ~/.serena/shared/servers/<key>)"
```

The next client starts a fresh Serena. If the pid in the record has been reused by an unrelated process, the launcher drops the record and starts a server without signaling that pid.

## The reaper and today's checkout

The reaper is a long-lived process. A copy started before you updated the checkout keeps the code it loaded. After an install, an idle server is replaced on the next client start, and the reaper is started if it is not already running.
