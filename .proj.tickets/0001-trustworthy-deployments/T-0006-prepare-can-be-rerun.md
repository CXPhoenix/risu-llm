---
id: T-0006
title: "An interrupted `prepare` can simply be run again"
epic: 0001-trustworthy-deployments
status: review
blocked_by: [T-0005]
---

## Context

RISU tells the Operator to run `risu prepare` again after an interruption, so that has to work.

Terms and criteria: [spec](../../.proj.specs/0001-trustworthy-deployments/spec.en.md),
[matrix](../../.proj.specs/0001-trustworthy-deployments/traceability.md).

## Deliverable

When the SSH session of a `prepare` ends, its work ends within 60 seconds and other commands are no longer
refused because of it. The same `prepare`, including `--from-source`, then completes without manual
cleaning.

## Acceptance criteria

Brackets name the part of a criterion that this ticket delivers; other tickets deliver the rest.

- [ ] AC-66
- [ ] AC-25 (`prepare`)
- [ ] A healthy v0.1.0 Deployment of each Inference Engine keeps working.

Matrix rows (counted from the top of each section, header excluded): section 5: 10, 16.

### Settled in this ticket

These fill gaps of the spec.

- How a script notices that its SSH session has ended, and ends its child processes. The deployment scripts
  use the same means in T-0021 to T-0023.
- A test shows that the output of `prepare` contains no API Key and no internal key.
- A failing output does not end the work, and the end of standard input does not mean that the connection is lost
  (see the record of T-0004 on where each run ends).
- The file with the engine's environment is replaced in one step, also by `prepare --from-source`.
- `operation.sh` and the messages of the CLI about a running operation are tidied here, where the same lines change. The
  output is passed through before the lock is taken, and a missing `flock` is noticed before any file is created.
- Output that cannot be written on the Operator's computer is not reported as a lost connection.
- A test shows that the start time shown for an operation stays the same while it runs.

### Approved differences from the spec

Where they differ from the spec, these apply.

- **D1** A running system package installation (not its download) may finish after the 60 seconds of AC-22,
  AC-31 and AC-66. The download is done first and can be interrupted. Until the installation ends, nothing
  else of the operation goes on, no service is started, the lock is held and other commands are refused with
  that reason. `stop` keeps its 180 seconds. The message of AC-25 still says to wait a minute; a rerun that
  comes too early is refused with the reason.

## 給使用者（zh-TW）

**這張票做什麼：** 讓 `risu prepare` 中斷後會自己收尾，再執行一次就能完成。

**做完之後：** 安裝引擎途中斷線，60 秒內就會結束；重跑同一個指令即可，不必到主機上刪檔案。

**和 spec 不同、你已同意的地方：**

- 系統套件安裝到一半時會讓它做完，可以超過 60 秒；下載仍可中斷，期間其他指令會被拒絕並說明原因。

## Comments

### 2026-12-22 — breakdown approved

The user approved the breakdown of the epic into 28 tickets and the differences D1 to D6 in the master
session, after two rounds of review by an independent challenger and Codex. The corrections of the second
round were applied without a third review.

Merges before T-0007, which also changes how processes are recognised and ended.

### 2026-12-23 — additions after T-0002

Decided by the master under the user's advance acceptance of 2026-12-22, from the reviews of T-0002: the last
item under "Settled in this ticket". No criterion and no dependency changed.

### 2026-12-23 — additions after T-0004

Decided by the master under the user's advance acceptance of 2026-12-22, from the reviews of T-0004: the last
2 items under "Settled in this ticket". No criterion and no dependency changed.

### 2026-12-23 — design and test plan table

Decided by the master under the user's advance acceptance of 2026-12-22, after a review by a fresh challenger whose
corrections are included. The user has not reviewed this table and can overrule it. Implementation starts after T-0005
is merged.

**Design.**

1. One Bash file, `src/risu/remote/session.sh`, goes into the text after `operation.sh` of T-0005. It finds the `sshd`
   process this run belongs to and the process directly below it. The session has ended when that process has another
   parent. Without an `sshd` above it (another SSH server), the parent that Bash had at its start is watched. Neither
   output nor standard input is used as a sign.
2. `while_connected <function>` runs one step in a process group of its own and looks at the session every second. When
   it has ended, the whole group gets SIGTERM and 10 seconds later SIGKILL. It starts nothing in an ended session. The
   function runs in a child process: its variables do not come back, `exit` ends only that step, and it must not stand
   before `||` or in an `if`, because Bash then ignores `set -e` in it.
3. `prepare` gets the output relay of T-0005 before it takes the lock, so that a lost connection does not disturb an
   installation of system packages.
4. **D1**, only `prepare --from-source`: the packages are downloaded in an interruptible step. The main Bash then
   installs them itself without network access and holds the lock until that is done. The build is a further
   interruptible step, so it does not start in an ended session. During the installation the line in the lock file ends
   with `packages`, and the fact `busy` has it as a fifth value; the CLI names it as the reason.
5. Ctrl+C aborts the connection at once, in the Transport, so that the session ends on the Remote Host too. This applies
   to every command. A connection lost after it was established has its own error, `ConnectionLost`, a kind of
   `ConnectError`. Here only `prepare` uses it: exit 2, wait a minute, and the same `risu prepare` with its options.
6. Running again: what is not known to be complete is made anew, and what is complete is kept. This covers the CUDA
   libraries, `uv`, the Python environment of vLLM, the build tools and the source code. A compilation goes on where it
   was. A file with the engine's environment is always replaced by renaming.

**For T-0021 to T-0023.** An interruptible Bash step: `while_connected`. A step that has to finish: called directly, then
`session_alive`. `restart` and `stop` use neither. `manager.py` can use the same comparison of the parent process, but
how it ends its work is designed in T-0021: it temporarily replaces a system file while it installs packages, so its
process group may not simply be ended.

**Effect of item 5 on the other commands.** They also end at once on Ctrl+C. What then happens on the Remote Host is the
matter of T-0005 (operations go on) and T-0021 to T-0023. The reviews of stages 6 and 7 look at `deploy` and `tunnel` in
particular.

**Measured** in throw-away containers with a real sshd, Ubuntu 24.04 (Bash 5.2) and 20.04 (Bash 5.0), with a trial version
of the Bash file:

- After the client was killed, all processes were gone within 1.5 to 2.2 seconds, and within 10.4 seconds when one
  ignored SIGTERM. The lock was free afterwards.
- Cut during an installation by the real `apt-get`: it finished (47 and 60 seconds), the lock was held until then, no
  further step ran, `dpkg --audit` reported nothing, and the same run then completed. These two runs used the version
  before the last two changes (the case without `sshd`, and the check before a step starts).
- Aborting the connection on cancellation ended the client and the session at once.
- Ubuntu 24.04 only: after SIGTERM to its group, `make` removed the object file being written, and the build then
  completed. The compiler was a stand-in that takes 3 seconds.

**Inferred, not measured:** that 10 seconds are enough for real CUDA compilers. SIGTERM reaches the compiler and `make`
at the same time, so the compiler does not have to finish its file first.

**Test plan table.** New file `tests/test_prepare.py`: 3 new cases, 3 containers; 1 existing case is extended. Downloads,
packages and compilers are replaced by stand-ins; `git` is real, in an image of its own built on the shared one, with a
name that cannot be mistaken for it. `tests/ssh_host/` does not change.

| # | Seam | Test intent | Scope | Criterion | Expected | Must turn red when |
|---|---|---|---|---|---|---|
| 1 | CLI | Ctrl+C during the download, then the session ended on the Remote Host during unpacking, then the same command again | llama.cpp, prebuilt | AC-66; AC-25; section 5, rows 10 and 16 | both end with exit 2 within 20 s and the message of design item 5, which does not say that the host cannot be reached; within 60 s no process of `prepare` is left, silent ones and one ignoring SIGTERM included; the rerun is not refused and exits 0; the libraries are complete; `preflight` reports the `llama-server` that `prepare` installed | the session is not checked; only SIGTERM is sent; the connection is not aborted; unfinished libraries are kept |
| 2 | CLI | interrupted while `uv` and while the packages are installed, then again | vLLM | AC-66; deliverable | exit 0 and `vllm --version` runs; one more run does not rebuild the complete environment | an unusable `uv` is kept; an incomplete environment is kept; it is rebuilt every time |
| 3 | CLI | `--from-source` interrupted during package installation, creation of the build tools and checkout, then again | llama.cpp from source | D1; AC-66; deliverable; "Settled" 3, 4 | the installation finishes with all its output; meanwhile another `prepare` is refused with the reason; afterwards no further step runs and the lock is free; the command from the message finally exits 0; the environment file was replaced by renaming | the installation is interruptible; the build does not use `while_connected`; the output relay is missing; an unfinished checkout is kept; the file is overwritten in place |
| 4 | CLI, v0.1.0 fixture | the existing v0.1.0 test also runs a successful `prepare`, before its `stop` | vLLM, the only engine with an internal key | "Settled" 2; criterion 3 | no API Key and no internal key in the output; key file and process ids unchanged | the output shows the content of a key file |
| existing | CLI | the v0.1.0 Deployments keep working | 3 engines | criterion 3 | unchanged | |

The stand-in for `apt-get` fails when nothing was downloaded first or when the installation could use the network. Not
covered by a test: what real packages and compilers do.

**Decisions of the master.** The change of the Transport belongs to this ticket. `packages` as a fifth value of `busy`
replaces a separate fact. The image with `git` and the table above are accepted, and so are these known limits, which
are neither handled nor tested:

- A network failure that the Remote Host does not notice does not end `prepare`; AC-66 speaks of the session there.
- A session brought into a container by a program outside it cannot be watched.
- When only the main Bash is killed, the current step still finishes and holds the lock.
- After a restart of the Remote Host or a forced end during a package installation or a compilation, manual cleaning can
  be needed.
- A folder of build tools that carries no mark of RISU is refused with its name. A second interruption while an
  unfinished folder is being removed can lead there.
- `prepare` keeps complete downloads only; it does not continue a partly downloaded file.

### 2026-12-23 — additions after T-0005

Decided by the master under the user's advance acceptance of 2026-12-22, from the reviews of T-0005: the last 3 items
under "Settled in this ticket". No criterion and no dependency changed.

### 2026-12-23 — adjustments after the merge of T-0005

The plan above stays approved. Changed by the merge, as told by the master:

- Aborting the connection on Ctrl+C (design item 5) is already on `main` since T-0005, also for output that cannot be
  written on the Operator's computer. `ConnectionLost` and the message of `prepare` stay here.
- The last 3 items under "Settled in this ticket" are new. The tidying gets a commit of its own, before the behaviour
  changes. The test of row 2 of T-0005 also compares two start times; a test without a container covers local output.

Added rows of the test plan:

| # | Seam | Test intent | Scope | Criterion | Expected | Must turn red when |
|---|---|---|---|---|---|---|
| 5 | CLI | output that cannot be written on the Operator's computer | 1, shared by all commands | "Settled" 6 | the command ends without a traceback and says neither that the host cannot be reached nor that the connection was lost | the error is treated as one of the connection |
| 6 | CLI | the start time of an operation, asked twice | existing test, Basalt | "Settled" 7 | the same time both times | the time of the question is shown |

### 2026-12-23 — implementation and coverage report table (stage 5)

Tidying in 67a4d23; rows 5 and 6 in 6cafebe and 67a4d23; row 1 in f53feae; row 2 in f0bc98a; row 3 in 8b3b4df; row 4 in
6d356f1. The one full run with coverage numbers is the final gate.

Affected tests on Windows, exit 0 each: `test_prepare`, `test_v010`, `test_one_operation` 14 passed in 253 s; `test_cli`,
`test_parse`, `test_secrets`, `test_own_scripts`, `test_transport`, `test_limits` 68 passed in 250 s; `test_deployment`,
`test_core`, `test_terminal`, `test_remote_text` passed. `test_prepare` on Ubuntu 24.04 in WSL: 3 passed in 61 s. Two
small changes to `prepare_linux_server.sh` came after these runs, before its commit: nothing is installed when the session
ended at the end of the download, and a source folder that holds only the mark is made anew. The test of row 3 and the
record of the scripts passed again afterwards; the first change has no test of its own.

| Row | Test | Criterion | Seen red by | Not covered, and why |
|---|---|---|---|---|
| 1 | `test_prepare.py::test_an_interrupted_prepare_ends_and_can_be_run_again` | AC-66; AC-25 (`prepare`); section 5, rows 10 and 16; "Settled" 1 | the session never seen as ended; only SIGTERM sent; the connection not aborted; unfinished libraries kept | a network failure the host does not notice; Ubuntu 20.04 and a login shell other than Bash, tried by hand before |
| 2 | `…::test_an_interrupted_vllm_prepare_can_be_run_again` | AC-66; deliverable | an unusable `uv` kept; an incomplete environment kept; the environment rebuilt every time | the real packages |
| 3 | `…::test_an_interrupted_build_from_source_can_be_run_again` | D1; AC-66; deliverable; "Settled" 3, 4 | the installation in the interruptible step; the build outside of it; no output relay; an unfinished checkout kept; the environment file overwritten in place | the real `apt-get`, tried by hand before; the real compiler; an interrupted compilation, tried with `make` before |
| 4 | `test_v010.py`, vLLM | "Settled" 2; criterion 3 | a `prepare` that prints the key file | the other two scripts, which do not read a key either |
| 5 | `test_cli.py::test_remote_output_that_cannot_be_written_is_not_a_connection_problem`, `…::test_own_output_that_cannot_be_written_ends_without_a_traceback` (2 cases) | "Settled" 6 | the error treated as one of the connection | stderr that cannot be written either: exit status 120 instead of 2 |
| 6 | `test_one_operation.py::test_a_restart_in_progress_keeps_other_operations_out_until_it_is_ended` | "Settled" 7 | the time of the question shown | the other operations, which use the same line |
| tidying | the existing tests, unchanged | "Settled" 5 | | |
| existing | `test_v010.py`, 3 engines | criterion 3 | | |

New: 3 container tests in `test_prepare.py` and 3 cases in `test_cli.py`; 3 existing tests extended (`test_one_operation.py`,
`test_v010.py`, `test_parse.py`, which reads the longer line). No existing assertion was changed. 4 more containers than
before, 1 more image (`risu-prepare-git`).
