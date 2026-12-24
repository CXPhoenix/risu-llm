---
id: T-0006
title: "An interrupted `prepare` can simply be run again"
epic: 0001-trustworthy-deployments
status: done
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

- [x] AC-66
- [x] AC-25 (`prepare`)
- [x] A healthy v0.1.0 Deployment of each Inference Engine keeps working.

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

**做完之後：** 安裝引擎途中斷線，主機察覺斷線後 60 秒內就會結束；重跑同一個指令即可，不必到主機上刪檔案。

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
| 1 | `test_prepare.py::test_an_interrupted_prepare_ends_and_can_be_run_again` | AC-66; AC-25 (`prepare`); section 5, rows 10 and 16; "Settled" 1 | the session never seen as ended; only SIGTERM sent; the connection not aborted; unfinished libraries kept | a network failure the host does not notice; an SSH server without `sshd` above the Bash, tried once by hand; Ubuntu 20.04 and a login shell other than Bash, tried by hand before |
| 2 | `…::test_an_interrupted_vllm_prepare_can_be_run_again` | AC-66; deliverable | an unusable `uv` kept; an incomplete environment kept; the environment rebuilt every time | the real packages, tried once by the master on a rented host |
| 3 | `…::test_an_interrupted_build_from_source_can_be_run_again` | D1; AC-25; AC-66; deliverable; "Settled" 3, 4 | the download outside of the interruptible step; `--from-source` missing in the message; the installation in the interruptible step; the build outside of it; no output relay; an unfinished checkout kept; the environment file overwritten in place | the real `apt-get`, tried by hand before; the real compiler; an interrupted compilation, tried with `make` before; a session that ends at the very end of the download |
| 4 | `test_v010.py`, vLLM | "Settled" 2; criterion 3 | a `prepare` that prints the key file | the other two scripts, which do not read a key either |
| 5 | `test_cli.py::test_remote_output_that_cannot_be_written_is_not_a_connection_problem`, `…::test_own_output_that_cannot_be_written_ends_without_a_traceback` (2 cases) | "Settled" 6 | the error treated as one of the connection | stderr that cannot be written either: exit status 120 instead of 2 |
| 6 | `test_one_operation.py::test_a_restart_in_progress_keeps_other_operations_out_until_it_is_ended` | "Settled" 7 | the time of the question shown | the other operations, which write the line in the same way; `prepare --from-source`, which writes it three times with the time of its start |
| tidying | `test_one_operation.py::test_a_prepare_in_progress_keeps_operations_out` | "Settled" 5 | `flock` looked for after the folder is created | that the output is passed through before the lock is taken: read in the code only |
| existing | `test_v010.py`, 3 engines | criterion 3 | | |

New: 3 container tests in `test_prepare.py` and 3 cases in `test_cli.py`; 3 existing tests extended (`test_one_operation.py`,
`test_v010.py`, `test_parse.py`, which reads the longer line). No existing assertion was changed. 4 more containers than
before, 1 more image (`risu-prepare-git`).

### 2026-12-23 — stages 6 and 7, dispositions

Reviewed: cba7ff3 against 2c982d5, by five fresh read-only contexts: Standards (18 findings), Spec (9), old against new
behaviour (14), security candidates (14) and an independent check of the candidates (2 more). Nothing high, 5 medium, no
exploitable weakness. Decided by the master under the user's advance acceptance of 2026-12-22, after two independent
challengers had looked at the dispositions. The user has not reviewed them. Security report:
[security-T-0006.md](../../.proj.specs/0001-trustworthy-deployments/review/security-T-0006.md).

Corrected in 89edcc3:

| Finding | Severity | Correction |
|---|---|---|
| P-01, P-02 | medium | Tests: `--from-source` run again with the command of the message; the download of the system packages interrupted |
| P-03, V-07 | medium; as a security candidate information | The environment of vLLM is complete only with its environment file and a usable `python`; otherwise both are made anew, also when `/workspace` outlived its container |
| S-01, P-05, P-07, S-03 | medium, low | This text: what the table does not cover, the known limits, and that row 5 has 3 cases that use containers |
| S-02, P-04 | medium, low | One needless removal is gone; a refused source folder is named, with what to do |
| V-01, V-02, B-03 | low | A source folder that was built is not removed; when its state cannot be read, `prepare` stops and names it |
| B-01, B-04 | low | A file that cannot be read is not reported as output that cannot be written; a command without a stdout ends normally |
| P-06 | low | The message says that the installation may be incomplete |
| P-08 | low | Test: without `flock`, no file is created |
| S-05, S-06, S-07, S-08, S-10, S-12, S-13, S-17 | low | Shared helpers of the tests, documents, comments, wording |
| noticed by the master | low | The archive of llama.cpp is kept until the CUDA libraries are in place |

Passed on by the master: V-03 to T-0021; V-06 and V-13 to the next epic; S-11 to the open questions. Not changed: the
others, which are matters of taste, false positives, accepted design, or states that a teacher does not meet.

**Known limits, complete list** (replaces the one of the design entry):

- A network failure that the Remote Host does not notice does not end `prepare`; AC-66 speaks of the session there.
- The end of a session is not noticed when a program outside the container brought it in, when the SSH server is not
  OpenSSH and the process that started the Bash does not end with the session, or, in a short moment at the start, when
  the login shell stays between `sshd` and Bash. `prepare` then runs to its end and releases the lock; a rerun is only refused until
  then. The `ubuntu-base` image of GPUtw is not such a host.
- When only the main Bash is killed, the current step still finishes and holds the lock. A program that leaves its process
  group during a build keeps the lock until it ends.
- A `prepare` that is interrupted on a host where llama.cpp was already installed (the prebuilt version while it is
  unpacked, `--from-source` while it compiles again) can leave `llama-server` unusable. Running services go on; `restart`,
  `switch` and `deploy` are refused before they stop a service; the same `prepare` again repairs it.
- After a restart of the Remote Host during a compilation: delete the folder of that version,
  `/workspace/linux-server-build/src/llama.cpp-b12864`, and run `prepare` again; keep changes of your own elsewhere first.
  During the installation of system packages: do what `apt-get` says.
- When `git` was ended by force while it brought an existing source folder up to date, it names a file ending in `.lock`:
  delete that file and run `prepare` again. A source folder that v0.1.0 left in the middle of the checkout is not
  completed, as before: delete that folder, `/workspace/linux-server-build/src/llama.cpp-b12864`, after keeping changes of
  your own elsewhere.
- A source or tool folder without the mark of RISU is refused with its name; delete it when it is not needed. An
  interruption at the moment at which the tool folder is made or removed can lead there.
- `prepare` keeps complete downloads only; it does not continue a partly downloaded file.
- When stderr cannot be written either, the exit status is 120.

Affected tests on the corrected tree, exit 0 each: on Windows `test_prepare`, `test_one_operation` 10 passed; `test_cli`,
`test_parse`, `test_transport`, `test_core`, `test_v010`, `test_limits` 63 passed; `test_secrets` 8 passed;
`test_remote_text`, `test_terminal` 121 passed; on Ubuntu 24.04 in WSL `test_prepare` 3 passed. A first run of `test_secrets`
was cut off by a time limit of the caller, not by a failure.

Re-review of the corrections, one fresh context, one round: all are as described, nothing that worked was broken, no
findings.

### 2026-12-23 — stage 8, end to end

On 89edcc3: the wheel built from it, installed in an environment of its own on Windows, against local sshd containers. The
script is not kept.

| Check | Host | Seen |
|---|---|---|
| `prepare`, Ctrl+C during the download and while the CUDA libraries are unpacked, then twice again, `preflight` | Ubuntu 24.04 and 20.04, stand-ins | exit 2 within 0.6 s with the command to run again; processes gone within 10.5 s (one ignores SIGTERM) and 1.6 s; lock free; then exit 0 each; `preflight` finds the installed `llama-server` |
| `prepare --from-source` with the real `apt-get`, `pip` and `git`, Operator's process ended during the download | Ubuntu 24.04 | processes gone after 2.3 s; nothing was installed |
| the same during the installation | Ubuntu 24.04 | `status` names it; the installation finished; `dpkg --audit` reports nothing; no further step ran |
| the same while `git` works | Ubuntu 24.04 | processes gone after 1.6 s |
| the same command again | Ubuntu 24.04 | goes on to the configuration of the build with the complete source of b12864 and stops there with exit 1, because the container has no CUDA Toolkit |
| A run whose Bash was brought in from outside of the container, its starter ended | Ubuntu 24.04, stand-ins | not noticed, as the known limit says: another `prepare` is refused, the run goes to its end, the lock is free, the next `prepare` exits 0 |
| Ctrl+C during a first `deploy` and during `tunnel` | Ubuntu 24.04, stand-ins | exit 2 and 0 within 0.6 s; `status` shows the `deploy` in progress |

The master also ran cba7ff3 against a rented host of GPUtw (Ubuntu 22.04): the Operator's process ended during the
download of the prebuilt llama.cpp; the lock was free within 6 seconds and no process was left; the same command then
completed in 20 seconds and `preflight` found the installed `llama-server`.

The master ran 89edcc3 with the real packages of vLLM on a rented host with an RTX 5090 (Ubuntu 22.04): `prepare --engine
vllm`, the Operator's process ended after 3.4 GB had been installed; the lock was free within 6 seconds and no process of
`prepare` was left; the same command then exited 0 after 324 seconds, and `deploy` with a real model, `verify` and `stop`
exited 0. This was done on 89edcc3 and not repeated on later commits; the automated tests use stand-ins for these packages.

Not covered: a compilation with CUDA, ARM64.

### 2026-12-23 — review committee, round 1

The committee (three models) looked at f02bade: two agreed, one agreed after changes. The master ordered these
corrections, made in the commit of this entry:

- A source folder is removed only when `git` says that it has no commit yet, which means that it was not fetched
  completely. When `git` itself fails, `prepare` stops and leaves the folder as it is, with or without a `build` folder.
  The committee had proposed to read `.git/HEAD` instead. That was not taken: in a folder where somebody made a branch of
  their own, that file looks like the one of an unfinished folder. The exit status of `git rev-parse` tells all these
  cases apart: 1 for an unfinished folder, 128 when `git` fails, 0 otherwise. Tried with git 2.43 and 2.25.
- A source folder that has the mark but no `.git` yet is refused with its name; the known limit on folders covers it.
- The environment file of vLLM is removed as a file, the environment as a folder.
- Tests: the source with a branch and a change of its own stays when `git` fails, with and without `build` (seen red
  before the correction); the limit of 60 seconds is checked after the lock was taken as well.
- Texts: the security report says which downloads are compared with a SHA-256; the explanation for the user speaks of the
  moment at which the host notices the end of the connection; the severity of V-07 is the same in both records.

Not changed, as decided by the master: the careful wording for read-only commands when output cannot be written, and a
command that has neither stdout nor a stderr that can be written.

Affected tests, exit 0 each: `test_prepare` 3 passed on Windows and on Ubuntu 24.04 in WSL; the record of the scripts 2
passed.

### 2026-12-23 — review committee, round 2

On 24910fa one of the three models agreed after changes; the master ordered this correction, made in the commit of this
entry. It replaces what round 1 changed about the source folder, and design item 6 as far as the source is concerned:

- `prepare --from-source` no longer removes an existing source folder in any case. Without one, the source is fetched into
  `llama.cpp-<ref>.tmp`, which only RISU uses, and gets its name when it is complete; an interruption leaves only the
  folder with `.tmp`, which is made anew. An existing folder is checked as before (mark, state readable, no changes)
  and then brought to the pinned version again, as on `main`.
- Checked first with git 2.43 and 2.25: a renamed folder keeps no trace of its earlier name, and the build folder is created
  after the renaming; an existing complete folder can be brought up to date again after SIGTERM during the fetch or the
  checkout; after SIGKILL a `.lock` file can stay (known limit). A folder that v0.1.0 left during the fetch is
  completed; one that it left during the checkout is not (known limit, unchanged).
- Test: a branch without a commit and a change of its own in the source stay, and so does the built `llama-server`, with
  a working `git` (seen red before the correction) and when `git` fails.

Affected tests, exit 0 each: `test_prepare` 3 passed on Windows and on Ubuntu 24.04 in WSL; the record of the scripts 2
passed.

The other two models agreed to 24910fa. Two texts were added on the order of the master: the message about a source whose
state cannot be read says what to do, and a comment says what a new pinned version of the CUDA libraries has to change.

### 2026-12-23 — review committee, round 3

On 417f8bb the model that had asked for changes agreed to the protection of existing source folders and named one more
point, corrected in the commit of this entry: the source is fetched in `linux-server-build/tmp/llama.cpp-source`, inside the
temporary folder of RISU, and then moved to its place in one step. It is no longer fetched beside the source folders, so
nothing there is ever removed. This replaces the folder with `.tmp` of round 2. The known limits do not change.

Affected tests on Windows, exit 0 each: the test of row 3 and the record of the scripts.

A second model agreed to 417f8bb in this round and asked for two things, included here: the test of row 3 also runs
`prepare --from-source` again on a complete, unchanged source folder, the way a rerun takes after an interrupted
compilation (seen red with the source folder moved into itself), and the known limit on SSH servers other than OpenSSH
names the process that started the Bash.

The third model agreed to 417f8bb as well. The model that had asked for changes looked at 7ec914f last and confirmed that its
objection is settled. All three agree.

### 2026-12-23 — final gate

Released by the master. On 7ec914f7633e824e00809be04da5509cdf447deb, clean tree before and after, containing `main` at
4fe583c, two parts at the same time. Each ran once.

| Platform | Command | Exit | Result |
|---|---|---|---|
| Ubuntu 24.04 in WSL, Python 3.14.2 | `uv run pytest -n 4 --cov=risu --cov-report=term-missing` | 0 | 235 passed in 372.67s (0:06:12) |
| Windows, Python 3.14.11 | `uv run pytest -n 2 tests/test_cli.py tests/test_core.py tests/test_parse.py tests/test_remote_text.py tests/test_terminal.py` | 0 | 153 passed in 56.31s |

No warnings, nothing skipped.

| File | Statements | Missed | Coverage | Missed lines |
|---|---|---|---|---|
| `cli.py` | 251 | 8 | 97 % | 56-57, 201, 242, 279, 397, 414, 422 |
| `deploy.py` | 155 | 10 | 94 % | 78, 106, 108, 114, 123, 139, 141, 143, 188, 319 |
| `preflight.py` | 40 | 0 | 100 % | |
| `terminal.py` | 53 | 0 | 100 % | |
| `transport.py` | 87 | 2 | 98 % | 107, 167 |
| Total | 586 | 20 | 97 % | |

The coverage report table of stage 5 holds for this commit, with the tests added by the corrections and the committee. Of
the missed lines two belong to this ticket: an error with a file name that is raised again (`cli.py` 414), tried once by hand,
and a script that ends without an exit status (`transport.py` 167), which was there before and now has the error of a lost
connection. The others are refusals of unusable options, messages about a wrong local setup or an incomplete answer. The
files in `src/risu/remote/` run on the Remote Host and have no number. The criteria are ticked as verified with stand-ins for
the engines and their packages; the checks on rented hosts are listed under stage 8, each with the commit it was done on.

READY TO MERGE at 7ec914f7633e824e00809be04da5509cdf447deb

### 2026-12-23 — merged

Merged into the local `main` at caec3d4 with `--no-ff`; not pushed. The user authorised local merges for T-0001 to
T-0009 on the condition of a review against the global context and a committee of several models. The committee needed
three rounds and a confirmation of the last change; its objections were about what `prepare --from-source` may delete.
The code and tests on `main` equal the gated commit 7ec914f, so the suite was not run again.
