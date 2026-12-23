---
id: T-0005
title: "One operation at a time per Remote Host"
epic: 0001-trustworthy-deployments
status: done
blocked_by: [T-0004]
---

## Context

RISU must know which operation runs, and later whether one was left unfinished.

Terms and criteria: [spec](../../.proj.specs/0001-trustworthy-deployments/spec.en.md),
[matrix](../../.proj.specs/0001-trustworthy-deployments/traceability.md).

## Deliverable

While an operation or a `prepare` runs, for either engine family, the other changing commands, `verify` and
`key` are refused and told what is running since when. `status` reports the operation in progress.
`preflight` and `tunnel` still work.

## Acceptance criteria

Brackets name the part of a criterion that this ticket delivers; other tickets deliver the rest.

- [x] AC-33
- [x] AC-34 (*operation in progress*)
- [x] A healthy v0.1.0 Deployment of each Inference Engine keeps working.

Matrix rows (counted from the top of each section, header excluded): section 1: 51; section 6: 1, 2, 3, 5,
6.

### Settled in this ticket

These fill gaps of the spec.

- One record holds the running operation, its engine family, its earlier state and its outcome. Each
  operation fills it in; T-0026 displays it.
- One format in which scripts report facts; the CLI writes the message.
- Losing the output channel never stops an operation.
- `stop` and `status` work without a locking tool; the refused commands say what is missing.
- `status` names a running `prepare` without calling it an operation.
- An operation also takes the locks that v0.1.0 used, which holds off the v0.1.0 commands that take a lock.
- Until T-0024, `stop` during a running operation is refused. Nothing is released from `main` before the
  epic is complete.
- The v0.1.0 fixture gains a way to hold an operation of v0.1.0 in progress, for the last part of AC-33.
- The message format says which text goes to stdout and which to stderr, for every command and both
  families.
- A `stop` next to a deployment in progress does not remove the copy of the key that the engine is about to read.
- A record that cannot be written, on a full disk for example, does not keep `stop` from finishing.
- Recording works on a Remote Host that has only Basalt and no system-wide Python 3.

## 給使用者（zh-TW）

**這張票做什麼：** 讓同一台主機同時只能進行一個操作，並記下正在做什麼。

**做完之後：** 第二個指令會被拒絕，並說明是哪個操作、從何時開始；`status` 會顯示操作進行中。在 T-0024 完成前，操作進行中的 `stop` 會先被拒絕。

## Comments

### 2026-12-22 — breakdown approved

The user approved the breakdown of the epic into 28 tickets and the differences D1 to D6 in the master
session, after two rounds of review by an independent challenger and Codex. The corrections of the second
round were applied without a third review.

### 2026-12-23 — additions after T-0001

Decided by the master under the user's advance acceptance of 2026-12-22, from the reviews of T-0001: the
last 2 items under "Settled in this ticket". No criterion and no dependency changed.

### 2026-12-23 — additions after T-0002

Decided by the master under the user's advance acceptance of 2026-12-22, from the reviews of T-0002: the last
item under "Settled in this ticket". No criterion and no dependency changed.

### 2026-12-23 — additions after T-0004

Decided by the master under the user's advance acceptance of 2026-12-22, from the reviews of T-0004: the last
2 items under "Settled in this ticket". No criterion and no dependency changed.

### 2026-12-23 — design and test plan table

Decided by the master under the user's advance acceptance of 2026-12-22, after a review by a fresh challenger
whose 8 required corrections are included. The user has not reviewed this table and can overrule it.

**Design.**

1. One Bash file, `src/risu/remote/operation.sh`, goes into the text of every run once, after the environment is
   prepared and before RISU looks for a Deployment. This departs from "shared code is Python" (T-0004, design item 2):
   recording has to work without a system-wide Python 3, and the lock belongs to the Bash that lives as long as the run.
2. The lock is `flock` on `/workspace/risu/operation.lock`, which is never deleted. `deploy`, `switch`, `restart`,
   `stop` and `prepare` hold it to their end; `status`, `verify` and `key` only look at it and create nothing. Everyone
   waits up to 1 second, so that a look refuses nobody. The holder writes one line into the file: operation, engine
   family (`-` for `prepare`) and start time. Services do not inherit the lock.
3. An operation then takes the three locks of v0.1.0 (`setup.lock` and `manager.lock` of `student-llm`, `setup.lock` of
   `basalt-llm`); the other commands only look at them. Who meets one that is held is told of an operation of v0.1.0
   and the time at which the lock file was opened.
4. Without `flock`, or where `/workspace` cannot be locked, `deploy`, `switch`, `restart`, `verify`, `key` and `prepare`
   exit 1 and say what is missing; `stop` works; `status` works and says that it cannot tell whether an operation runs.
5. The record is two files per engine family in `/workspace/risu/`, `<family>-change` and `<family>-stop`, so that a
   `stop` does not replace what AC-63 has to show. Lines of `name=value`: `operation`, `started`, `earlier` (`none`,
   `stopped`, `partly`, `running`, `unknown`), and at the end `ended` and `outcome` (`completed`, `failed`). The start is
   written to a temporary file and renamed, before anything is installed or downloaded; the end is appended in one write.
   Other tickets append lines of their own in between.
6. **Unfinished** is judged per engine family from both records, `-change` and `-stop`: a record without `outcome` that
   is not the operation in progress; a `deploy` or `switch` that has saved its settings does not count. In progress means that somebody holds the lock
   and that the line in the lock file has the operation, family and start time of the record; a lock held by `prepare` or
   by the other family says nothing about it. Only a later operation of the same family clears it: a completed `stop`, or
   a `deploy`, `switch` or `restart` that had touched a service and has an outcome. One that failed before it touched a
   service does not. An operation ended by a signal gets no `outcome`. T-0025 has to carry over `earlier` and the fact that
   something is unfinished before it replaces such a record. The record does not say yet whether the settings were saved
   or a service was touched; the tickets that need this append it.
7. The output of an operation passes through `tee -p /dev/null`, which reads on when the connection is gone. `prepare`
   gets this in T-0006, together with noticing the end of its session.
8. A script reports a fact as a line on stdout: `RISU-FACT`, name and values, separated by tabs. Now: `busy <operation>
   <family> <start>` and `missing <what>`. The core parses it, the CLI writes the message, with the time in the time zone
   of the Operator's computer. Later tickets add their own names.
9. stdout carries the answer of a command: all of `status`, the final result of `verify`, `stop`, `deploy`, `switch`,
   `restart` and `prepare`. Progress, output of installations, refusals and errors go to stderr.

**Where a run ends** (replaces that part of T-0004): all three Inference Engines end in the one `bash -s`. The Python of
llama.cpp and vLLM is its child, and its exit status is the exit status of the run. The lock is free once the last
process that inherited it has ended; `manager.py` does not pass it on to what it starts.

**Table.** "Refused" always means: exit 1; stderr names the operation and its start; the files below `/workspace`
(without `logs`, with the engine's copy of the key) and the service processes are unchanged.

| # | Seam | Test intent | Scope | Acceptance criterion | Boundary conditions | Expected result | Must turn it red | New containers |
|---|---|---|---|---|---|---|---|---|
| 1 | CLI | Every other command during a first `deploy` | llama.cpp | AC-33; AC-34; "Settled" 6, 7, 10 | no saved settings yet; `deploy` of the other family too | refused; `status` exits 0 with the operation; `preflight` and `tunnel` work; the lock refuses a `deploy` of v0.1.0 | the lock of RISU, or those of v0.1.0, not taken | 1 |
| 2 | CLI | A `restart` of an existing Deployment | Basalt, which starts services in another way | AC-33; AC-34 | `status` without `--engine`; the operation is then killed | `key`, `switch` refused; `status` exits 0 with operation and model; afterwards `stop` works at once | services keep the lock | 1 |
| 3 | CLI | A running `prepare`. Misses what it installs | 1; the three scripts share the way | AC-33; "Settled" 5 | no Deployment | `deploy`, `key`, `prepare` refused; `status` says that an engine is being installed, exit 1; free again afterwards | `prepare` takes no lock | 1 |
| 4 | CLI, v0.1.0 fixture | An operation of v0.1.0 holds its lock | both families, one host | AC-33 (last part); "Settled" 8 | `stop` and `prepare` too | refused; `status` exits 0 and names it | the locks of v0.1.0 not looked at | 1 |
| 5 | CLI | A host without `flock` | Basalt; for llama.cpp `status` and `stop` | AC-33 (cannot enforce); "Settled" 4 | `flock` moved away | the six commands say what is missing; `status` and `stop` exit 0 | going on without the lock; a check of its own left in a script | 1 |
| 6 | CLI | A running `verify` holds nothing up | llama.cpp | section 6, row 3 | the reply is delayed | `stop` exits 0 meanwhile | `verify` keeps the lock | 1 |
| 7 | CLI, Transport | The Operator's process ends during a `restart` | Basalt; shared by all | "Settled" 3 | cut off while the engine is ending | both services run with new process ids; `verify` exits 0 | output not passed through | 0 |
| 8 | file on the host | The record | Basalt without system Python 3; llama.cpp for the signal | "Settled" 1, 12 | `stop`; an operation ended by a signal in Bash and in Python | complete after `stop`; no `outcome` after a signal | recording with Python; the signal or exit status not looked at | 0 |
| 9 | CLI | `status` and `stop` on a full disk | existing test, 2 cases | "Settled" 11 | the lock file cannot be created | exit 0, services ended | a failed record or lock file ends `stop` | 0 |
| 10 | CLI | What goes to stdout | existing test, 3 engines | "Settled" 9 | successful `deploy`, `status`, `verify`, `stop` | stdout holds the answer and nothing else | `status` of Basalt on stderr | 0 |
| 11 | core | A fact that arrives in pieces | 1 | "Settled" 2 | text or an unfinished escape sequence before it; unknown name | parsed; values clean; unknown lines shown as text | parsing before the line is complete | 0 |
| 12 | CLI | v0.1.0 Deployments keep working | existing test, 3 engines | ticket, criterion 3 | | unchanged | | 0 |

New: 9 cases and 6 containers. `tests/ssh_host/` does not change. Row 8 reads the record itself, an exception from the
testing rules of the spec until T-0026 shows it through `status`.

**Interim, until T-0008:** `stop` during a `prepare` is refused. AC-61 is not met by this ticket.

**Known limits.**

- An operation holds off every v0.1.0 command that takes one of the v0.1.0 lock files present when the operation starts.
- The start time shown for an operation of v0.1.0 is the time at which its lock file was last opened by v0.1.0.
- When the outer Bash is asked to end, it ends after the step in progress; the operation then has no outcome.
- During an operation `status` and refused commands take about 1 second longer.

### 2026-12-23 — agreed for T-0006

Agreed with the master during stage 5, without a larger scope:

- The function that passes the output through can be called on its own before the lock is taken, and the end (release the
  lock, close the output, wait for `tee`) also serves `prepare`. This ticket does not give it to `prepare`.
- `prepare_linux_server.sh` takes no positional argument, so the action is cleared before it runs. Row 3 also sends
  `prepare --from-source` once and sees it stop at its own check of the host.
- The general message after Ctrl+C names `risu status`; the one for `prepare` comes with T-0006.
- The number of values of `busy` is not written down in more places than needed: T-0006 adds one.

### 2026-12-23 — implementation and coverage report table (stage 5)

Row 1 in 0ec0dbb, rows 2 to 4 in be5a1e8, rows 5 to 9 in 767963c, rows 10 to 12 in the commit of this entry. Affected
tests on that tree, two halves at the same time with `-n 2` each on Windows: 23 passed in 302 s and 193 passed in 594 s.
The one full run with coverage numbers is the final gate. The table includes the corrections of stages 6 to 8 below.

| Row | Test | Criterion | Seen red by | Not covered, and why |
|---|---|---|---|---|
| 1 | `test_one_operation.py::test_a_first_deploy_in_progress_keeps_other_operations_out` | AC-33, AC-34; "Settled" 2, 6, 7, 10 | RISU's lock not taken; the locks of v0.1.0 not taken | an operation in its other phases (installation, download, return); vLLM, which takes the same way as llama.cpp |
| 2 | `…::test_a_restart_in_progress_keeps_other_operations_out_until_it_is_ended` | AC-33, AC-34 | services started with the lock; one Ctrl+C did not end the held command | Ctrl+C during `deploy`, `switch` and `stop`: stage 8, once by hand |
| 3 | `…::test_a_prepare_in_progress_keeps_operations_out` | AC-33; "Settled" 5 | `prepare` takes no lock | what `prepare` installs; `prepare_vllm.sh`, which is sent in the same way |
| 4 | `…::test_an_operation_of_v010_in_progress_keeps_operations_out`, both families | AC-33 (last part); "Settled" 8 | the locks of v0.1.0 not looked at; `manager.lock` left out | the lock file of RISU may appear; an operation of v0.1.0 on an existing Deployment |
| 5 | `…::test_a_host_without_flock_only_reports_and_stops`; llama.cpp in the test of row 6 | AC-33 (cannot enforce); "Settled" 4 | going on without the lock; a check of its own in the classic script | a file system without locks: tried once by hand, not kept |
| 6 | `…::test_llama_cpp_stop_is_not_held_back_and_an_ended_restart_has_no_outcome` | section 6, row 3 | `verify` keeps the lock | `status` and `key`, which look in the same way |
| 7 | `…::test_a_basalt_restart_goes_on_without_the_operator_and_is_recorded` | "Settled" 3 | output not passed through | llama.cpp and vLLM: shared code |
| 8 | the tests of rows 6 and 7 | "Settled" 1, 12 | recording with Python; an ended Bash and an ended Python recorded as an outcome | `earlier=partly`, which needs a Deployment with one service gone |
| 9 | `test_own_scripts.py::test_status_and_stop_work_without_free_disk_space`, 2 cases | "Settled" 11 | a failed record ends `stop`; a failed record does not end `restart` | the reason of the system when the folder cannot be created |
| 10 | `test_deployment.py`, 3 engines | "Settled" 9 | `status` of Basalt on stderr | the completion messages of `prepare` and `restart`; `switch` uses the function of `deploy` |
| 11 | `test_parse.py::test_a_fact_in_the_output_is_read_once_its_line_is_complete` | "Settled" 2 | parsing before the line is complete | |
| 12 | `test_v010.py`, 3 engines, unchanged | ticket, criterion 3 | | |

New: 7 container tests and 1 without a container, 7 containers; 2 existing tests extended. One more container than
planned, so that rows 5 and 7 are separate tests. No existing assertion was changed.

Not covered by any test: the message after Ctrl+C for the other commands; a lock file that cannot be opened a second time
and a process record that disappears while it is read (both tried once by hand); output that cannot be written on the
Operator's computer (tried once by hand); ARM64; real engines; a real host.

### 2026-12-23 — stages 6 and 7, dispositions

Reviewed: a62166c against f1d03b6, by five fresh read-only contexts: Standards (31 findings), Spec (15), old against new
behaviour (14), security candidates (9) and an independent check of the candidates (2 more). Nothing high. Decided by the
master under the user's advance acceptance of 2026-12-22, after two independent challengers had looked at the
dispositions. The user has not reviewed them. Security report:
[security-T-0005.md](../../.proj.specs/0001-trustworthy-deployments/review/security-T-0005.md).

Corrected in 034d4b7:

| Finding | Severity | Correction |
|---|---|---|
| B-01 | medium | The reason given by the system, for example a full disk, is shown when a lock file or the record cannot be written |
| S-03, P-06, P-04, P-05 | medium, low | Tests: a failed operation, `prepare` during a first `deploy`, only `manager.lock` held |
| P-02 | medium | Design item 6 |
| S-01 | medium | The known limits state what is guaranteed |
| V-03 | low | An operation stops when a lock file cannot be opened; `stop` goes on |
| P-08, S-17, B-06 | low | The line of the previous operation is cleared as soon as the lock is taken |
| P-09, B-02 | low | The command named after Ctrl+C carries `--engine` |
| P-10 | low | A process record that disappears while `status` reads it counts as absent; a damaged one is still an error |
| S-15, S-18, S-05, S-06, S-09, S-14, S-16, S-19, S-20, S-26, S-29, P-07, P-12 | low | Comments, documents, one message printed twice, exactness of tests |

Moved: S-21, S-22, S-24 and S-25 (tidying of the same lines) to T-0006; V-01 and N-01 to T-0007; P-03 to T-0010; P-13 and
the rule of P-02 to T-0025; P-01 to T-0026; V-05 and S-10 to a later epic (key rotation); V-04 and V-09 to the next epic.
Not changed: the others, which are matters of taste, false positives, accepted design, or states that a teacher does not
meet.

Re-review of the corrections, one fresh context, one round: all are as described and nothing that worked was broken. Of its
6 findings, R-02 to R-06 are low and concern this text and two tests; they are corrected with the entry of stage 8. R-01, an
earlier behaviour of `stop` on a read-only `/workspace`, goes to T-0008.

### 2026-12-23 — stage 8, end to end

On 034d4b7: the wheel built from it, installed in an environment of its own on Windows, against local sshd containers
with stand-ins for the engines. The scripts are not kept.

| Check | Engines | Seen |
|---|---|---|
| `preflight`, `deploy`, `status`, `verify`, `key`, `switch`, `restart`, `status`, `stop` twice, `status` | all 3 | exit 0 each; with the key 200, without it 401; ports closed after `stop`; the same key all the time, shown by `key` only; stdout of `status`, `verify` and `stop` is the answer alone; no script file and no process of an operation left; `/workspace/risu` holds the lock file and the records, mode 700 and 600 |
| `status`, `key`, `stop`, `restart` during a held `switch` | vLLM | `status` exits 0 and names it; the others are refused with its name and start |
| Two `restart` at the same moment, 3 times | Basalt | exactly one exits 0, the other is refused; `verify` exits 0 afterwards |
| `status`, `restart`, `verify`, `stop` on a Deployment of v0.1.0 | llama.cpp | exit 0 each, same key |
| Time of `status`, `key`, `stop` compared with f1d03b6, median of 3 | llama.cpp, Basalt | differences below 0.1 s |
| One Ctrl+C on the held `switch` | vLLM | **failed**: the command waited for the end of the work on the host |

Corrected in the commit of this entry, decided by the master: when a command is interrupted, or its output cannot be
written on the Operator's computer, the Transport ends the connection at once. This was planned for T-0006. The test of
row 2 covers Ctrl+C only; it was seen red (no end within 20 s) and then green.

With the wheel of the corrected tree, one Ctrl+C each: `switch` (vLLM), a first `deploy` and `verify` (llama.cpp), `stop`
(Basalt) and `prepare` end within 0.2 s with exit 2. The work of `switch`, `deploy` and `stop` went on to its end on the
host. After the interrupted `verify` a `stop` is not refused. A normal end and a lost connection give the same exit
status and message as before.

Affected tests on the corrected tree, exit 0 each: `test_one_operation`, `test_own_scripts`, `test_basalt` 15 passed;
`test_transport`, `test_cli`, `test_core`, `test_remote_text`, `test_deployment`, `test_v010` 40 passed; `test_parse` 10
passed; `test_secrets` 8 passed.

The shared Bash file was also tried alone on Ubuntu 22.04, Ubuntu 26.04 and Rocky Linux 8: recording, releasing the lock
and going on without the output work there.

Not covered: Ctrl+C from a Linux or macOS computer outside the test suite, real engines, a real host, ARM64.

### 2026-12-23 — review committee

The committee (three models) looked at 5238fb4; all three agreed and named nothing that has to be corrected before the
merge. The master passes the low findings on to T-0006 and T-0007.

### 2026-12-23 — final gate

Released by the master. On 5238fb4ed4bb05cb9a5e9bb4256cbbc78d2b9128, clean tree before and after, containing `main` at
f1d03b6, two parts at the same time. Each ran once.

| Platform | Command | Exit | Result |
|---|---|---|---|
| Ubuntu 24.04 in WSL, Python 3.14.2 | `uv run pytest -n 4 --cov=risu --cov-report=term-missing` | 0 | 229 passed in 248.91s (0:04:08) |
| Windows, Python 3.14.11 | `uv run pytest -n 2 tests/test_cli.py tests/test_core.py tests/test_parse.py tests/test_remote_text.py tests/test_terminal.py` | 0 | 150 passed in 45.54s |

No warnings, nothing skipped.

| File | Statements | Missed | Coverage | Missed lines |
|---|---|---|---|---|
| `cli.py` | 237 | 10 | 96 % | 54-55, 203, 244, 281, 302-303, 384, 395, 402 |
| `deploy.py` | 147 | 10 | 93 % | 76, 104, 106, 112, 121, 137, 139, 141, 186, 309 |
| `preflight.py` | 40 | 0 | 100 % | |
| `terminal.py` | 53 | 0 | 100 % | |
| `transport.py` | 77 | 2 | 97 % | 99, 154 |
| Total | 554 | 22 | 96 % | |

The coverage report table of stage 5 holds for this commit. Of the missed lines two groups belong to this ticket: the
completion message of `prepare` (302-303) and the choice of the command named after Ctrl+C for `preflight` and `tunnel`
(395), which was tried by hand. The others are refusals of unusable options, messages about a wrong local setup or an
incomplete answer, and the options for name, context and parallel without a model. The files in `src/risu/remote/` run on
the Remote Host and have no number. The criteria are ticked as verified with stand-ins for the engines and not on a real
host; `stop` during a `prepare` (AC-61) is not among them.

READY TO MERGE at 5238fb4ed4bb05cb9a5e9bb4256cbbc78d2b9128

### 2026-12-23 — merged

Merged into the local `main` at fd119e2 with `--no-ff`; not pushed. The user authorised local merges for T-0001 to
T-0009 on the condition of a review against the global context and a committee of several models; all three members
agreed to 5238fb4. The code and tests on `main` equal that commit, so the suite was not run again.

**On real hosts.** Two rented machines with an RTX 5090, `main` at fd119e2, all three Inference Engines with a real model,
from Windows:

- An operation in progress (`switch` of llama.cpp, `restart` of vLLM and Basalt): `status` names it with its start; `key`
  and `deploy`, for llama.cpp `key`, `stop` and `verify`, are refused. The Operator's process was ended meanwhile: the
  operation went on to its end, the record says `completed`, the lock was free with the services running, and `verify`
  passed.
- The answer of `verify` is on stdout; each `stop` is recorded; no process or script of an operation is left.
- vLLM also as an upgrade of a Deployment made by v0.1.0 from PyPI: `status`, `verify`, `key`, `stop` and `restart` work,
  the files of v0.1.0 are unchanged.
- The checks of T-0002 to T-0004 on keys, tokens and scripts passed again.

A `restart` of llama.cpp ends within 6 seconds there, too fast to look at it in progress, so `switch` to a larger model was
used. Not checked there: Ctrl+C, a `prepare` in progress, a host without `flock`, ARM64.
