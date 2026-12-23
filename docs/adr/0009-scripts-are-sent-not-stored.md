---
status: accepted
date: 2026-12-23
---

# Scripts are sent with each command and stored nowhere

Each command sends the whole text it needs, Bash and embedded Python, over its one SSH connection to
`bash -s`. Nothing of RISU's own programs is written to the Remote Host. The text stands in one group,
so Bash runs nothing of it before all of it has arrived. What stays on the host is the Deployment:
settings, keys, models, logs, installed engines, and the running services.

Until v0.1.0 the scripts were uploaded to fixed paths and started from there. Two commands, or two
versions of RISU, could replace a script that the other was about to run; a command cut off during the
upload left a file behind; and `status` and `stop` needed free disk space to say that the disk was full.
Uploading to a new folder for each run was the alternative. It was rejected because it needs disk space and
cleaning up, and a command that ends early leaves its folder behind.

## Consequences

- RISU cannot be run from the Remote Host itself. The management script that v0.1.0 left there is not
  updated any more.
- A process that outlives its command, such as the supervisor of vLLM, may not depend on a script file.
  It carries its program in its own arguments.
- The scripts use no here-document on the way to `status` and `stop`: older Bash writes a temporary file
  for it.
- Python embedded in the text is sent as ASCII literals, because Python 3.8 cannot read long non-ASCII lines
  from standard input.
- One runnable file can still be written from a checkout; `src/risu/remote/SOURCES.md` says how.
