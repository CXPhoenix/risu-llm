---
id: T-0008
title: "`stop` leaves nothing behind"
epic: 0001-trustworthy-deployments
status: done
blocked_by: [T-0007]
---

## Context

Success of `stop` must mean that the service is down.

Terms and criteria: [spec](../../.proj.specs/0001-trustworthy-deployments/spec.en.md),
[matrix](../../.proj.specs/0001-trustworthy-deployments/traceability.md).

## Deliverable

`stop` exits 0 only when no service process remains and both ports are free of them. It keeps models, saved
settings and the API Key, ends unwilling processes by force, stops leftover services, and leaves a running
`prepare` alone.

## Acceptance criteria

Brackets name the part of a criterion that this ticket delivers; other tickets deliver the rest.

- [x] AC-29
- [x] AC-30 (`stop`)
- [x] AC-32 (leftover services)
- [x] AC-58 (`stop`)
- [x] AC-61
- [x] AC-62 (`stop` with leftover services)
- [x] A healthy v0.1.0 Deployment of each Inference Engine keeps working.

Matrix rows (counted from the top of each section, header excluded): section 1: 45, 46, 47, 48, 49; section
6: 16; section 7: 6, 7.

### Settled in this ticket

These fill gaps of the spec.

- The case "still exists after being ended by force" is produced through the remote script seam. If that
  proves impossible, the coverage report says so and the user decides.
- After ending a process by force, the command waits until it is gone, up to the 10 seconds of AC-30.
- The time a vLLM supervisor gives its child processes is brought in line with AC-30.
- While `stop` waits, it says so.
- While a `prepare` runs next to a `stop`, other commands are still told of the `prepare` and its start, and a running
  `stop` is recognised as such. An empty line in the lock file means that the holder is not known yet.
- A file that cannot be removed does not keep `stop` from ending the other services, for both engine families.

## 給使用者（zh-TW）

**這張票做什麼：** 讓 `risu stop` 成功就代表服務真的全部停了。

**做完之後：** 不肯結束的程序會被強制結束；殘留的服務也停得掉；模型、設定和 Key 都會保留。

## Comments

### 2026-12-22 — breakdown approved

The user approved the breakdown of the epic into 28 tickets and the differences D1 to D6 in the master
session, after two rounds of review by an independent challenger and Codex. The corrections of the second
round were applied without a third review.

### 2026-12-23 — additions after T-0001

Decided by the master under the user's advance acceptance of 2026-12-22, from the reviews of T-0001: the
last 3 items under "Settled in this ticket". No criterion and no dependency changed.

### 2026-12-23 — additions after T-0005

Decided by the master under the user's advance acceptance of 2026-12-22, from the reviews of T-0005: the last 2 items
under "Settled in this ticket". No criterion and no dependency changed.

### 2026-12-23 — design and test plan table

Decided by the master under the user's advance acceptance of 2026-12-22, after a review by a fresh challenger whose 9
required corrections are included. The master's two additions (design items 2 and 4) came with the approval and were not
reviewed again. The user has not reviewed this table and can overrule it.

**Design.**

1. `stop` works from the processes of the Remote Host, not from the saved settings, and needs no Python. Both engine
   families use the same Bash functions, which stand beside those of T-0007 in `processes.sh`.
2. The processes of a family are: those that a valid process record names, those that carry the mark of the family, also
   when their parent is gone, and all descendants of these. The processes of the session in which RISU itself runs, and
   its ancestors, are never among them, whatever they carry; every service has a session of its own.
3. "Cannot tell" has the meaning of T-0007 and is kept apart from "none". A process that no record names and whose
   environment is not readable is not a RISU process.
4. A signal is sent only to a process whose id and start time are both still those that were found. The Gateway is ended
   first, then everything else. The topmost process of a service is asked to end and looks after its children; children that
   outlive it are asked directly. After the grace period what is left is ended by force, children before their parent, and
   RISU waits up to 10 seconds until all of it is gone. A parent whose child does not end is not ended by force; both are
   named. A Gateway that does not end does not keep the Inference Engine from being ended. What is still there at the end of the
   10 seconds of its kind is named and makes the exit status 1, also when it ends while RISU handles the next kind.
   One exception to the order: at the end of the grace period the supervisor of vLLM may end its direct children by force
   itself. It takes over the processes that these leave behind and ends only after all of them, so the next `stop` still
   recognises them.
5. Grace periods: 45 seconds for llama.cpp and vLLM, 60 for Basalt, 45 for the Gateway, defined once, in Bash. The
   supervisor of vLLM gives its child processes the same time as the Inference Engine; `RISU_VLLM_WORKER_GRACE_SECONDS` is
   removed. The period for the Gateway no longer follows `SHUTDOWN_GRACE_SECONDS`. The grace periods and
   the 10 seconds after force add up to 125 seconds; with the locks, the looks at the processes and the end of the run a `stop`
   takes about 146 seconds at most, so that about 35 of the 180 seconds of AC-31 are left for T-0024.
6. Results of `stop`:

   | What is left | Exit | Message |
   |---|---|---|
   | nothing; also when a file cannot be removed, which is then named with the reason | 0 | as before, on stdout |
   | a process that still exists 10 seconds after force | 1 | its program and process id |
   | a process about which RISU cannot tell | 1 | the process; the other services are ended |
   | no saved settings and no leftover services | 1 | no Deployment; if the other family has one, its `--engine` value |

   While it waits, `stop` says on stderr for what and for how long at most, and says when it ends something by force.
7. `deploy`, `switch` and `restart` end the old services in the same way, and start nothing when one does not end. This
   ticket claims AC-30 for `stop` only; T-0014 and T-0015 verify it for the other commands.
8. The earlier state in the record of an operation comes from the same list. `none` still means that there are no saved
   settings, also with leftover services.
9. One function tells whether a family has a state: saved settings, an operation in progress, or leftover services. In
   this ticket only `stop` asks for leftover services; T-0009 extends it to the other commands. "No Deployment" is reported
   as `RISU-FACT`, `no-deployment`, the family, and `other` when the other family has a state.
10. **A `stop` next to a `prepare`.** `stop` has a lock file of its own, `/workspace/risu/stop.lock`, and takes it before
    `operation.lock` and the three locks of v0.1.0. It writes its operation, family and start time there, and into
    `operation.lock` when it holds that too. When `prepare` holds `operation.lock`, `stop` goes on and leaves the line of
    `prepare` as it is. An empty line means that the holder is not known yet: `stop` looks again for about 5 seconds and
    is then refused. Any other operation still refuses `stop`, until T-0024.
11. The other commands look at `stop.lock` before they look at the locks of v0.1.0, so that a running `stop` is named as
    such. This look does not wait. `status` names both a `prepare` and a `stop` next to it, and otherwise one operation.
    An operation of v0.1.0 still refuses `stop` (AC-33).

**For later tickets.** T-0009 uses the list and the function of item 9; `stop` needs no readable settings. For T-0024
`stop.lock` stays usable, but a `stop` next to another operation has to leave out the locks of v0.1.0, which that operation
holds, and needs a request of its own that names the operation, because the lock is free again once `stop` has ended. For
T-0025 and T-0026 the line in `stop.lock` tells whether a recorded `stop` is still in progress.

**Checked.** Prototypes of items 2 to 4, 10 and 11 in throw-away containers with Bash 5.2, most of them also with 5.0 or
4.4. The master reports from rented machines with an RTX 5090: `stop` of all three Inference Engines with a real model
ended within 2 seconds, the memory of the GPU was free afterwards and no process was left. Open until the short check
after the merge of T-0007: what is left when the parent process of a real Basalt is ended by force.

**Table.** "All stopped" always means: engine, its child process and Gateway are gone, nothing listens on the two ports,
and model, saved settings and key file are unchanged. The stand-ins gain one behaviour, `worker`: the engine starts a child
process that ignores the request to end and does not carry the mark.

| # | Seam | Test intent | Scope | Acceptance criterion | Boundary conditions | Expected result | Must turn it red | New containers |
|---|---|---|---|---|---|---|---|---|
| 1 | CLI | Services that do not end on request. Misses Nginx | llama.cpp and Basalt; the scripts and grace periods differ | AC-29; AC-30; section 1, rows 46, 47, 49; "Settled" 2, 4 | engine paused, with `worker`: Basalt by `stop`, with `status` and a second `stop` meanwhile; llama.cpp by `restart`. Then both: Gateway paused, the engine ends first and `worker` stays | `stop`: ended by force only after the grace period, all stopped, exit 0, waiting and force announced; `status` names one operation; the second `stop` is refused and told of the first and its start; run again, exit 0. `restart`: exit 0, old engine and `worker` gone, new process id | no force; only the parent ended; children listed after the request; a time limit of its own in `manager.py`; an empty line in `stop.lock` | 0 |
| 2 | CLI | A vLLM worker that needs 23 seconds. Misses real vLLM | vLLM with the default limits | "Settled" 3 | it ends by itself | not ended before; all stopped; exit 0 | the supervisor ends it by force earlier | 0 |
| 3 | CLI | Leftover services without `--engine` | vLLM, which has a supervisor | AC-32; AC-58; AC-62; section 1, rows 45, 48 | supervisor gone, settings and records moved away; then the same with saved settings of Basalt | alone: exit 0, all stopped, key kept; again: no Deployment, exit 1, nothing changed. With Basalt: `--engine` asked for, services still running; with it only vLLM is stopped; again: no Deployment, and `--engine basalt` named | only settings looked at; only records looked at; the list of one family taken for the other | 1 |
| 4 | CLI | Leftover services without a system-wide Python 3 | Basalt; existing test extended | AC-32 | settings, records and `python3` moved away; the environment of the Remote Host carries the mark, so `stop` does too | exit 0 without `--engine`, all stopped, record completed with `earlier=none` | Python used; `stop` counts itself | 0 |
| 5 | remote script | A process that still exists after force | Basalt; shared function | AC-30; "Settled" 1, 2 | the Gateway, for which the last signal is made to have no effect | exit 1 after grace period and 10 seconds, Gateway named with process id, engine ended; a normal `stop` then exits 0 | success without looking; no waiting; the engine left out | 0 |
| 6 | remote script | A process id taken over during the wait | Basalt; shared function | AC-38 | the engine ends and another process gets its id | exit 0; that process received no signal and lives on | only the process id compared | 0 |
| 7 | CLI | Files that cannot be removed | llama.cpp and Basalt; the files differ | "Settled" 6 | the record of the Gateway and the engine's copy of the key | all stopped, exit 0, both named | giving up at either file | 0 |
| 8 | CLI | `stop` next to a `prepare` | llama.cpp; the lock is shared | AC-61; section 6, row 16; "Settled" 5 | a real `prepare` in progress; then a holder that is not known at first, turns out to be a `prepare` and ends during the `stop` | `key` is told of the `prepare` and its start, `status` names both, all stopped, `prepare` still runs. Then `stop` is not refused; `key` and `deploy` are told of the `stop` and its start; its record is `completed` | the line of `prepare` replaced; `stop` taken for v0.1.0; `deploy` not refused; refused at an empty line | 1 |
| 9 | remote script | Default grace periods | existing test, both scripts | AC-30 | | 45, 60 and 45 seconds, no separate one for workers | a default changed | 0 |
| 10 | core | The line that reports "no Deployment" | existing cases extended | AC-58 | with and without `other` | parsed | not understood | 0 |
| 11 | CLI | v0.1.0 Deployments keep working; a full disk | existing tests | ticket, criterion 7 | | unchanged | | 0 |

New: 2 test functions and 2 containers. `tests/ssh_host/` does not change; the container of rows 5 and 6 gets the Docker
options that row 6 needs. Section 1, row 46 "engine gone" is in row 1 of T-0007, and so are the marks of the other family
and of another namespace; a process id that belongs to another process before `stop` begins is in its row 5. Existing tests
that change: `test_shortened_limits.py` (rows 1, 2, 7), `test_one_operation.py` (row 4; a refused `stop` may create
`stop.lock`), `test_basalt.py` (rows 5, 6), `test_limits.py`, `test_parse.py`. A read-only `/workspace` is tried once by
hand in stage 8.

**Known limits.**

- A child process of a v0.1.0 service whose parent was already gone before `stop` began is not recognised. When it listens,
  `restart` names it.
- When a child process is still there after it was ended by force and its parent has already ended, the next `stop` does not
  recognise it, with or without the mark. While its parent is there, both stay and keep the port until the Remote Host is
  restarted.
- A child process without the mark is not recognised when it outlives its parent and started after RISU had listed the
  processes, or when its state could not be read at that time.
- While a process of root is stuck in the kernel so that its environment cannot be read, `stop` waits and keeps the lock. Such
  a Remote Host has to be restarted.
- On a Remote Host that several people use, a process that another user runs through root can be counted in; the operation
  then fails or ends that process too.
- Containers that share a PID namespace: `stop`, `deploy`, `switch` and `restart` also end the services of the same family that
  RISU runs in the other container.
- The remaining processes of Nginx are not recognised when its main process has ended alone.
- A vLLM supervisor started by v0.1.0 keeps its own time for its children until the next `risu restart`.
- With `SHUTDOWN_GRACE_SECONDS` above 45, replies in progress are cut off after 45 seconds.
- When `deploy`, `switch` or `restart` of llama.cpp or vLLM fails after it has ended an engine that had no usable record, the
  engine is not started again; the message says so and names `risu restart`. A Gateway without a usable record is not started
  again either, and the message does not say so. T-0014, T-0016 and T-0018 replace this.
- When an old service of llama.cpp or vLLM does not end, these commands try once more before they fail: about 110 seconds for
  one kind of service, about 220 for both.
- A `deploy` that begins at the same moment as a `stop` can be refused without the name and start of the `stop`.
- When the place of a process record cannot be cleared, `restart` of Basalt fails after it has started the engine; `stop` ends it.
- When output cannot be delivered for more than 5 seconds at the end of a run, an SSH server other than OpenSSH may drop its end.
- When the disk is full and the line of a running `prepare` could not be written, `stop` is refused.
- A program that an Inference Engine starts for good inherits the mark and is ended too.
- When the environment file of the Remote Host itself carries the mark, processes of other login sessions count as RISU's.
- When the `grep` of the Remote Host does not have the options that RISU needs and there are no usable process records, `stop` may not see a
  service that is still running. A usual GPU host has the GNU version.

Before code is written, ticket and design are compared with `main` after the merge of T-0007.

### 2026-12-24 — compared with `main` after the merge of T-0007

Compared with `main` at 4ddf04a, which is part of this branch since 6b0d9d6. Decided by the master on 2026-12-24 under the
user's advance acceptance of 2026-12-22, who told the user that the scope has not changed. Goal, criteria, scope, the 11 rows and the 2 new containers have not changed.

**Already done by T-0007:** `stop` does not look at the ports, so a foreign process on a port does not hold it back.

**Added to the design.**

- Item 7: before `deploy`, `switch` or `restart` starts an Inference Engine or a Gateway, no process of the same kind and
  family is left, whether or not a record names it and whether or not it listens. This also holds for a `deploy` with equal
  settings. With it, design item 8 of T-0007 holds without a condition.
- Item 4: a process whose state is not readable while RISU waits counts as "cannot tell", never as ended.
- Item 2 uses `recorded_service`, `marked` and `process_start` as they are now. A process that a record names has to run as
  root; a descendant of a service counts under any user, for example a worker of Nginx. `process_start` also gives the
  session; its callers do not change. `own_process` and `listener` are not used for the list, because they answer another
  question: who holds a port.

**Changed in the table, without a new container.**

- Row 1 also covers an Inference Engine that no record names. Basalt, before it listens: in the existing test of an
  interrupted `restart` in `test_one_operation.py`, the record is removed and `restart` run again. vLLM, whose supervisor is
  gone: in `test_own_processes.py`, by a `deploy` with equal settings. Expected: exit 0, the earlier process gone, one engine
  running. Must turn it red: only recorded services ended before a start; the port alone looked at.
- Row 6 needs one Docker option, `--cap-add SYS_ADMIN`, which a test of T-0007 already uses. Tried: the other process gets
  the chosen id with it, and does not without it.
- Three assertions of T-0007 (its row 6) are replaced, because a service without a usable record no longer makes `restart`
  fail: the engine and the Gateway of Basalt in `test_basalt.py`, and vLLM in `test_own_processes.py`. That a port has to be
  free before a start stays covered by row 2 of T-0007, with a foreign process.

**Known limits of T-0007.**

| Limit | After this ticket |
|---|---|
| An own service without a usable record makes `deploy`, `switch` and `restart` fail | gone: it is ended first. `status` still says that it is not running, until T-0012 and T-0013 |
| A vLLM worker of v0.1.0 whose supervisor is gone has no mark and counts as another program | stays |
| A Basalt record of v0.1.0 holds a process id only, and its PID namespace is not compared | stays |
| The others | stay; they do not concern `stop` |

**Text to change when this ticket is complete:** in T-0007 the condition in design item 8, the third known limit and the
expected result of row 6; the comments that name T-0008 in `test_limits.py` and `test_shortened_limits.py`.

**On real hosts, reported by the master** (RTX 5090, Basalt v0.10.0, llama.cpp b12864, vLLM): when the parent process of
Basalt is ended by force, its child ends by itself within 3 seconds and frees the memory of the GPU; the Gateway stays and
carries the mark. Every service process of the three Inference Engines, among them 5 of vLLM, carries the mark and runs as
root in one PID namespace. The open point under "Checked" is settled, and nothing has to be added for it.

### 2026-12-24 — implementation and coverage report table (stage 5)

Listing and ending processes in a2d0db6, leftover services and "no Deployment" in 6edafec, `stop` next to a `prepare` in 6ebb4d3, the end of a
run and this entry in the commit of this entry. The one full run with coverage numbers is the final gate.

| Row | Test | Criterion | Seen red by | Not covered, and why |
|---|---|---|---|---|
| 1 | `test_shortened_limits.py::test_shortened_reply_limit_and_grace_periods_are_obeyed`, llama.cpp and Basalt; `test_one_operation.py::test_a_restart_in_progress_keeps_other_operations_out_until_it_is_ended`; the vLLM case of `test_own_processes.py::test_a_foreign_process_on_a_port_is_named_and_left_alone`; `test_basalt.py::test_an_unusable_process_record_never_reaches_another_process` | AC-29, AC-30; section 1, rows 46, 47, 49 | no force; only the parent ended by force; children listed after the request; a time limit of its own in `manager.py`; only recorded services ended before a start; only the port, or only records, looked at before a start, which also stands for row 3 | Nginx; a child that starts during the grace period |
| 2 | `test_shortened_limits.py::test_stop_gives_a_vllm_worker_the_engine_grace_period` | "Settled" 3 | the supervisor's own 20 seconds; the supervisor without its own force | the default 45 seconds with real waiting: the default is in row 9 |
| 3 | `test_own_processes.py::test_stop_ends_services_that_no_settings_and_no_records_name` | AC-32, AC-58, AC-62; section 1, rows 45, 48; section 7, row 7 | only settings looked at; the list of one family taken for the other | leftover services of both families at once |
| 4 | `test_one_operation.py::test_a_basalt_restart_goes_on_without_the_operator_and_is_recorded` | AC-32 | the session of `stop` counted; Python used | llama.cpp and vLLM: `stop` does not need Python there either |
| 5 | `test_basalt.py::test_an_unusable_process_record_never_reaches_another_process` | AC-30; "Settled" 1, 2; section 7, row 6 | no waiting after force; the engine left out; success without looking; a parent ended before a child that stays, also when the state of that child cannot be read | the same for llama.cpp and vLLM: shared function |
| 6 | the same test | AC-38 | only the process id compared | |
| 5, 6 | the same test: a Gateway whose state cannot be read during the wait | design items 3, 4, 6 | taken for ended; the engine left out; forgotten while the engine is handled | readable again only while the engine is handled, and `grep` that cannot be run: tried by hand |
| 5, 6 | the same test: a Gateway that ends only after its 10 seconds, while the engine is handled | AC-30; design item 4 | only the final state looked at; the same process named twice | the last look at every kind after all have been handled has no test of its own |
| 5, 6 | the same test: which processes are read | design item 2 | processes of other users read | |
| 5, 6 | the same test: a Remote Host whose shell does not expand file names | design item 2 | the setting left as it is | the same setting in a file that RISU sources |
| 5, 6 | the same test and `test_one_operation.py`, `test_own_processes.py`: messages when a service does not end, cannot be told, or is not started again | design items 6, 7 | each of the three messages missing | `restart` of llama.cpp and vLLM with a process that force does not end: by hand |
| 7 | the test of row 1, both engines | "Settled" 6 | giving up at the record, or at the copy of the key | a read-only `/workspace`: by hand in stage 8 |
| 8 | `test_one_operation.py::test_stop_goes_on_next_to_a_prepare` | AC-61; section 6, row 16; "Settled" 5 | the line of `prepare` replaced; `stop.lock` not looked at; refused at an empty line; an empty line in `stop.lock` | Basalt, `switch`, and a `prepare` that installs system packages: tried by hand or shared code; the order in which the locks are taken |
| 9 | `test_limits.py` | AC-30 | a default changed | |
| 10 | `test_parse.py` | AC-58 | the line not understood | |
| 11 | `test_v010.py`, 3 engines, and `test_own_scripts.py`, full disk, unchanged | ticket, criterion 7 | | children of a v0.1.0 service that do not end on request: row 1 has a child without the mark. The full disk has no process that counts as a Gateway |

**Replaced assertions.** In row 6 of T-0007, `restart` had to fail and name the process when an own service had no usable record. Such a
service is now ended before the start, so three assertions require success, the earlier process gone and one engine running. The test of the
time for vLLM workers replaces the one for the removed limit; that a stuck worker is ended by force is now shown by asking the supervisor
directly. No other assertion was removed or relaxed. The comparisons of files leave out
`stop.lock`, which a refused `stop` may create.

**Added during stage 5, decided by the master.** When a run ends, also while a message is being written, it always ends its output; the output
is complete, the exit status is that of the run, and the locks are free. This holds for the operations of T-0005 and for `prepare` too.

The end of a run is covered at the end of the test of rows 5 and 6: red with neither of its two corrections, green with each alone. Not covered: a
run that ends in this way in the scripts of llama.cpp and vLLM or in `prepare`, which share the function.

Tried by hand, not kept: ending services and `stop` next to a `prepare` on Bash 4.4 and 5.0.

Rows 1 and 3 to 8 change files, functions or `/proc` on the host to fix a moment or a state: exceptions from the testing rules of the spec.

### 2026-12-24 — stages 6 and 7, dispositions

Reviewed: 691d305 against 4ddf04a, by five fresh read-only contexts: Standards (17 findings), Spec (18), old against new behaviour (13),
security candidates (10) and an independent check of the candidates (6 more). Nothing high. Decided by the master under the user's advance
acceptance of 2026-12-22, after two independent challengers had looked at the proposed dispositions. The user has not reviewed them. Security
report: [security-T-0008.md](../../.proj.specs/0001-trustworthy-deployments/review/security-T-0008.md).

Corrected in 11a3848 and the commit of this entry, each change of behaviour with a test seen red first:

| Finding | Severity | Correction |
|---|---|---|
| B-01 | medium | A repeated `stop` keeps naming a child process that does not end. Design item 4 |
| S-01, P-01, S-02, P-08 | medium (record) | A test for the force of the supervisor; the wrong behaviours of the plan that were not yet seen red; this table |
| V-01 | low to medium | Only the environment of processes of root is read |
| V-04 | low | RISU finds the processes also when the Remote Host turns off the expansion of file names in its shell |
| P-02 | low, then medium | A process about which RISU cannot tell is never forgotten; found by the test that this finding asked for. Design items 3 and 6 |
| B-02 | low | The message after a failed change says when the engine was not started, and names `risu restart` |
| B-04, P-03 | low | Basalt says that nothing new was started; every process about which RISU cannot tell is named |
| S-03 to S-06, S-08, S-10 to S-13, S-15, S-17, P-05, P-07, P-13, P-18 | low, information | Messages, comments, `SOURCES.md`, this text |

Moved by the master: the behaviour of B-02 to T-0014, T-0016 and T-0018; B-08 to T-0014 and T-0016; B-09 to T-0021, T-0022 and T-0024; P-06 to
T-0016 and T-0017; two remarks about interfaces to T-0009 and T-0025. Known limits: N-01, N-03, N-04, V-02, B-03, B-06, B-08, B-10, B-12, S-17.
Not changed: the others, which cannot be reached in practice, are as before this ticket, or are matters of taste.

Tried by hand on 691d305, not kept: `stop` and `deploy` begun at the same moment, 16 times: never both refused, never both at work. A reader that
begins 12 seconds late receives all of the output and the right exit status.

Re-review of the corrections, one fresh context, one round, on 221ec2f against 691d305: nothing high or medium, and no way found in which `stop`
reports success wrongly that can be reached in practice. Of its 15 findings, R-02, R-04, R-05, R-11 and R-13 are corrected in the commit of this
entry: one message, a comment, a test and this text. R-01 concerns this text only: tried by hand, the setting it names has no effect unless it
names the folder of the processes. The others are not changed: rare, and a repeated `stop` settles them.

### 2026-12-24 — stage 8, end to end

On 221ec2f: the wheel built from it, installed in an environment of its own on Windows, against local sshd containers with stand-ins for the
engines. The scripts are not kept. 11 cases, all passed.

| Check | Engines | Seen |
|---|---|---|
| From an empty host: `stop`, `preflight`, `deploy`, `key`, `status`, `verify`, `stop` twice, `restart`, `switch`, `verify`; settings and records moved away, `stop` twice | all 3 | the first and the last `stop` exit 1 with "no Deployment", everything else exits 0; stdout of `stop` is its answer alone; after each `stop` no service process, no process of the operation and no listener on the two ports; the same key all the time, shown by `key` only |
| A Deployment of v0.1.0: `key`, `stop` twice, `restart`, `verify`, `stop` | all 3 | exit 0 each; nothing left after `stop`; the same key |
| `stop` on a read-only `/workspace` | llama.cpp, Basalt | exit 0, nothing left; the files that cannot be removed are named with the reason |
| The script for a real host, with the real grace periods: a paused engine, no settings and records, a held `prepare` | all 3 | all as expected; the paused engine ended by force after 47, 49 and 64 seconds in all |

Not covered: real engines and a real host with this version, which the master checks; ARM64; a Linux or macOS computer for the Operator outside
the test suite.

### 2026-12-24 — review committee, round 1

On 825251e. Two of the three members agree; the third agrees after one correction. Decided by the master under the user's advance acceptance of
2026-12-22. The user has not reviewed it. In the commit of this entry:

- **Corrected, test seen red first:** a process that is still there 10 seconds after it was ended by force makes `stop` exit 1 and is named, also
  when it ends later in the same run. The other kind is still handled, and a process is named once. Design items 4 and 6.
- **Text:** the supervisor of vLLM in design item 4; in the security report, which check has no test of its own.
- **Not changed:** a Remote Host whose `grep` does not have the options that RISU needs. Such a host often has a limited `tee` too, and then
  an operation is expected to fail before it looks at any process, but this check is not synchronous, so the case cannot be ruled out: it is a
  known limit. Tried by hand with Basalt and stand-ins for both programs: exit 1, no process ended.
  With only `grep` limited and valid process records, `stop` also exits 1 and names the processes about which it cannot tell;
  without such records it was not tried. Treating this result of `grep` as "cannot tell" everywhere would make `stop` fail on normal hosts.
- **Moved to T-0014 and T-0016 (AC-30):** what `restart` and `switch` report when an old service does not end at first and ends when they return to the
  earlier state.

The correction changes when a result is recorded and its message, not which process receives a signal. The third member looks at it again before
the final gate.

### 2026-12-24 — final gate

Released by the master after all three members of the committee had agreed. Decided by the master under the user's advance acceptance of
2026-12-22: the second look of the third member, with the master's own reading of the whole difference, is the re-review of the last correction.
On 10e104f33b3f2ed77626cd785ca7ddb65e79bf82, clean tree before and after, containing `main` at 4ddf04a, two parts at the same time. Each ran once.

| Platform | Command | Exit | Result |
|---|---|---|---|
| Ubuntu 24.04 in WSL, Python 3.14.2 | `uv run pytest -n 4 --cov=risu --cov-report=term-missing` | 0 | 244 passed in 521.81s (0:08:41) |
| Windows, Python 3.14.11 | `uv run pytest -n 2 tests/test_cli.py tests/test_core.py tests/test_parse.py tests/test_remote_text.py tests/test_terminal.py` | 0 | 154 passed in 54.30s |

No warnings, nothing skipped.

| File | Statements | Missed | Coverage | Missed lines |
|---|---|---|---|---|
| `cli.py` | 265 | 8 | 97 % | 56-57, 217, 258, 295, 413, 430, 438 |
| `deploy.py` | 169 | 10 | 94 % | 86, 114, 116, 122, 131, 147, 149, 151, 194, 353 |
| `preflight.py` | 40 | 0 | 100 % | |
| `terminal.py` | 53 | 0 | 100 % | |
| `transport.py` | 87 | 2 | 98 % | 107, 168 |
| Total | 614 | 20 | 97 % | |

The coverage report table of stage 5 holds for this commit, with the rows added by the corrections. None of the missed lines was changed by this
ticket. The files in `src/risu/remote/`, where most of this ticket is, run on the Remote Host and have no number: the table by row stands for
them. The criteria are ticked as verified with stand-ins for the engines; the master records the checks on real hosts.

After the gate only this ticket's text was changed: the results above, the ticks, one known limit and the wording about `grep` in round 1.

READY TO MERGE at 10e104f33b3f2ed77626cd785ca7ddb65e79bf82

### 2026-12-24 — merged

Checked on two rented machines with an RTX 5090 (Ubuntu 22.04) with the product of 825251e, before the correction of the committee: Basalt v0.10.0,
llama.cpp b12864 and vLLM 0.24.0, each with a Gemma 4 model. `stop` on running services, twice; a paused engine, ended by force after the grace
period (55 to 70 seconds in all) with the memory of the GPU free afterwards; services without a record, replaced by `restart`; `stop` next to a real
`prepare`, which went on; `stop` directly on the services of v0.1.0 (Basalt and llama.cpp). `stop` with neither settings nor records was seen with vLLM and
Basalt. For llama.cpp the check did not count: the Remote Host still had settings of Basalt, so RISU rightly asked for `--engine` (AC-62). The correction
changes only what `stop` reports when a service does not end in time; that part was checked with stand-ins.

Merged into the local `main` at 229ed12 with `--no-ff`; not pushed. The user authorised local merges for T-0001 to T-0009 on the condition of a
review against the global context and a committee of several models. All three members agreed, one after a correction. The code and tests on `main` equal the
gated commit 10e104f, so the suite was not run again.
