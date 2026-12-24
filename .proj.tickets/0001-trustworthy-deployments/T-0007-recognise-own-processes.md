---
id: T-0007
title: "RISU recognises its own processes and refuses foreign ones"
epic: 0001-trustworthy-deployments
status: done
blocked_by: [T-0005]
---

## Context

RISU stops processes, and sends keys to ports. Both require certainty about whose process it is.

Terms and criteria: [spec](../../.proj.specs/0001-trustworthy-deployments/spec.en.md),
[matrix](../../.proj.specs/0001-trustworthy-deployments/traceability.md).

## Deliverable

A foreign process on either port makes `deploy`, `switch`, `restart` and `verify` exit 1 and name it, with
nothing changed. A process id that now belongs to another process counts as not running and is never
signalled. Before each request that carries a key, RISU has checked who listens on the port.

## Acceptance criteria

Brackets name the part of a criterion that this ticket delivers; other tickets deliver the rest.

- [x] AC-38
- [x] AC-39
- [x] AC-47
- [x] A healthy v0.1.0 Deployment of each Inference Engine keeps working.

Matrix rows (counted from the top of each section, header excluded): section 2: 2, 3; section 7: 1, 2, 3, 8;
section 8: 10.

### Settled in this ticket

These fill gaps of the spec.

- One implementation serves both engine families.
- The child processes of a v0.1.0 vLLM supervisor whose own record matches are RISU processes.
- The mark names the engine family, and counts only within the PID namespace of the script that looks. Check
  on real vLLM during AC-56 that its worker processes keep the mark.
- A child process whose parent is gone stays a RISU process.
- A process record that cannot be read counts as absent.
- A process counts as running until its last thread has ended, also when it was already ending before the
  command started.
- The functions of T-0001 that recognise a process by id and start time are the starting point. The test of
  T-0001 that writes a process record directly changes with the record's format.
- The supervisor of vLLM is recognised by both of its command lines, that of v0.1.0 and the present one.
- A command leaves no ended child process behind on a Remote Host whose PID 1 does not collect them.
- The check comes immediately before every single request that carries a key, streaming requests included. It also covers a
  value derived from a key and the key used between the Gateway and the Inference Engine. It passes only when a process of
  this Deployment listens; no listener is a failed check.
- An answer from the Gateway port counts only after the check of that port has passed.
- Two `verify` at the same time do not disturb each other.
- A new refusal comes before the record of the operation is written.

## 給使用者（zh-TW）

**這張票做什麼：** 讓 RISU 確實分辨哪些程序是自己啟動的，哪些不是。

**做完之後：** 連接埠被別的程式占用時，RISU 會拒絕並指出是誰；不會誤停別人的程序，也不會把 Key 送給它。

## Comments

### 2026-12-22 — breakdown approved

The user approved the breakdown of the epic into 28 tickets and the differences D1 to D6 in the master
session, after two rounds of review by an independent challenger and Codex. The corrections of the second
round were applied without a third review.

Merges after T-0006.

### 2026-12-23 — additions after T-0001

Decided by the master under the user's advance acceptance of 2026-12-22, from the reviews of T-0001: the
last 2 items under "Settled in this ticket". No criterion and no dependency changed.

### 2026-12-23 — additions after T-0004

Decided by the master under the user's advance acceptance of 2026-12-22, from the reviews of T-0004: the last
2 items under "Settled in this ticket". No criterion and no dependency changed.

### 2026-12-23 — additions after T-0005

Decided by the master under the user's advance acceptance of 2026-12-22, from the reviews of T-0005: the last 4 items
under "Settled in this ticket". No criterion and no dependency changed.

### 2026-12-23 — design and test plan table

Decided by the master under the user's advance acceptance of 2026-12-22, after a review by a fresh challenger whose 8
required corrections are included, and after a check on two real hosts. The user has not reviewed this table and can
overrule it.

**Design.**

1. One Bash file, `src/risu/remote/processes.sh`, answers two questions for both engine families: is the service in this
   process record still running, and who listens on this port. The Basalt script calls its functions; `manager.py` runs the
   same text as a child process. It is Bash because `status` and `stop` have to work on a Basalt
   host without a system-wide Python 3. It writes no file and needs no folder to exist.
2. Every answer is yes, no, or cannot tell. "Cannot tell" means that a process exists but the Remote Host does not let
   RISU read about it, or that the table of listeners is unreadable; the command then exits 1 and keeps the process record.
   An answer that `manager.py` does not understand is an error, never a "no".
3. The mark is the environment variable `RISU_SERVICE` with the engine family as its value. RISU gives it to every
   Inference Engine and Gateway that it starts, and child processes inherit it. It counts only for a process of root, in
   the PID namespace of the script that looks, and for its own family. vLLM also gets `SPT_NOENV=1`, with which processes
   that change their title keep their environment readable.
4. A process record of llama.cpp and vLLM keeps its format. That of Basalt gains the start time: one line, process id and
   start time. A record counts when the process id is readable, the process has a thread that has not ended, the start
   time (where recorded) is the same, the process runs as root, and it carries the mark or has the arguments of item 5.
   Otherwise the service is not running; that is no error and nothing is signalled.
5. Processes without the mark:

   | Process | Recognised by |
   |---|---|
   | v0.1.0: llama.cpp, its Gateway, the vLLM supervisor | process id, start time, the folder of the family in its arguments |
   | the vLLM supervisor with the present command line | process id, start time, its program in its arguments |
   | v0.1.0: Basalt and its Gateway | process id, RISU's configuration file as an argument of its own, the program as the file name of an argument |

   The name that the system shows for a process is not used: `basalt serve` replaces itself with a Python program.
6. A port passes when each of its listening sockets was opened by root and is held by a process of this engine family: one
   that carries the mark or matches a record, or a descendant of such a process. A socket that closes during the check is
   left out.
7. When the check is made:

   | When | Rule |
   |---|---|
   | `deploy`, `switch`, `restart` begin (saved and requested ports), `verify` begins (saved ports) | a foreign process on either port: refused, before the record of the operation, the check of the key file and any installation. No listener is accepted here |
   | after the old services were stopped, before an Inference Engine or a Gateway is started | nobody listens on its port, RISU's own processes included. RISU waits up to 10 seconds for this, then fails and names the process |
   | before every request of RISU to either port, with or without a key | a process of this Deployment listens; for a request to the Gateway, on both ports. While a service is getting ready, no listener means waiting on; a foreign process ends the operation at once. The request that asks whether the Gateway is ready also accepts that nobody listens on the engine port; every request of `verify` to the Gateway needs both |

   `stop`, `status` and `key` do not depend on who listens.
8. **What the second row guarantees:** when `restart` or `switch` succeeds, the answers came from the Inference Engine and
   the Gateway that this operation started. Until T-0008 there is one condition: no Inference Engine of the same family runs
   without a usable record and without listening yet, because a look at the port does not show it. T-0008 ends such a process
   before the start.
9. A refusal before any change is reported as `RISU-FACT`, `port`, then the port, the process id, the program, and
   `gateway` when the Deployment's own Gateway is running; unknown values are empty. The CLI writes the message and, with
   `gateway`, the complete `risu stop` command. During an operation the script itself writes the message, with the same facts.
10. The API Key is not passed on when an answer redirects to another address. Each `verify` writes its result through a
    temporary file of its own. A command collects its ended child processes before it ends.

Items 1, 4, 6 and 7 carry the corrections of 2026-12-24, decided by the master after the reviews of stages 6 and 7.

**Checked on real hosts by the master.** Two rented machines with an RTX 5090, Ubuntu 22.04, with the product of T-0006 at
89edcc3; Basalt v0.10.0, llama.cpp b12864 and vLLM 0.24.0, read-only except for the last point:

- Basalt runs as a Python program with both arguments of item 5. Its child process does not listen.
- For all three Inference Engines each port has one listening socket, its process is shown, and it leads to a process record.
  With vLLM it is the direct child of the supervisor.
- The services run as root in one PID namespace and their environment is readable.
- With the two variables of item 3 set through the host's environment, every vLLM process carried the mark after a
  `restart`, and `verify` passed.

**Interface for later tickets.** T-0008 and T-0009 use the functions that read a record, recognise a process and tell
whether it has really ended. Listing all processes of a family has no caller in this ticket and is written in T-0008;
T-0009 uses it. Until T-0009, services of the other engine family on a port are refused with the message of this ticket.

**Table.** "Refused" always means: exit 1 and nothing on stdout; stderr names the port, the process id and the program; the
files below `/workspace` (without `logs` and the lock file, with the records of operations) and the service processes are
unchanged; the foreign process received no request. New tests go to `tests/test_own_processes.py`.

| # | Seam | Test intent | Scope | Acceptance criterion | Boundary conditions | Expected result | Must turn it red | New containers |
|---|---|---|---|---|---|---|---|---|
| 1 | CLI | Every command while a foreign process holds a port | vLLM and Basalt; the scripts begin differently | AC-39; AC-47; section 7, rows 1 to 3; "Settled" 3, 13 | before the first `deploy`; the own Gateway running without its engine; a process that the host does not show; marks of the other family and of another PID namespace | `deploy`, `switch`, `restart`, `verify` refused, with `risu stop` only while the own Gateway runs; "not shown" is said; `stop` exits 0 and the foreign process lives on | the check after the record of the operation; `stop` refused; family or namespace not looked at | 2 |
| 2 | CLI | A port taken after the first check | llama.cpp and Basalt; each waits in its own way | AC-47; section 2, row 2; section 8, row 10; "Settled" 11 | the engine port while the model loads; the Gateway port before the Gateway listens | exit 1, process named, no request received | an answer used before its sender is checked | 2 |
| 3 | CLI | The request with the key in the Basalt script | Basalt | AC-47; "Settled" 10 | the listener changes after the Gateway was ready | exit 1, no request received | this request without its own check | 0 |
| 4 | CLI | The listener changes during `verify` | vLLM, for the internal key; llama.cpp uses the same function | AC-47; section 2, row 3; "Settled" 10 | before the internal key is sent; between the reply and the streamed reply; no listener | exit 1 each time, no request received; without a listener the message says so | one check per command; the streamed request left out; no listener accepted | 1 |
| 5 | CLI | A record whose process id belongs to another process | classic and Basalt; the formats differ | AC-38; section 7, row 8; "Settled" 5 | only the start time differs; the format of v0.1.0; damaged content | `status` says not running, `verify` exits 1, `stop` and `restart` exit 0 without cleaning; no signal received | the start time not compared; a damaged record as an error | 0 |
| 6 | CLI | An own process that no record names | vLLM without its supervisor; Basalt without its record | AC-39; "Settled" 3, 4 | the engine still listens | vLLM: `verify` exits 0. Both: `restart` exits 1, names the process and starts no engine | vLLM started without the mark; the port not free before a start | 0 |
| 7 | CLI | An engine that was already ending | Basalt; shared function | "Settled" 6 | the main thread has ended, another runs on for 12 seconds | `status` says running; `stop` waits until it has ended | the end of the main thread taken for the end | 0 |
| 8 | processes on the host | No ended child process is left | llama.cpp, failed first `deploy`; Ubuntu 20.04 for the output | "Settled" 9 | PID 1 does not collect them | none left of `llama-server`, `bash`, `python3`, `tee` | not collected | 0 |
| 9 | processes on the host | Every service carries the mark | existing test, 3 engines and the Gateway | "Settled" 3 | | the mark of its own family | one start without it | 0 |
| 10 | file on the host | Another `verify` is writing its result | vLLM | "Settled" 12 | the shared temporary name is in use | exit 0 | one name for all | 0 |
| 11 | core | The line that reports a port | 1 | AC-39 | with and without a process id; a port that is no number | parsed; values clean; unknown lines shown as text | a line without process id not understood | 0 |
| 12 | CLI | v0.1.0 Deployments keep working | existing test, 3 engines | ticket, criterion 4; "Settled" 2, 7, 8 | the listener of vLLM is a child without the mark | unchanged | parent processes not looked at | 0 |

Row 1, changed on 2026-12-23 by the master before the test was written: on the Basalt host the foreign process carries a
mark that belongs to no engine family, not that of the other family. A mark of any value must not be enough.

New: 7 cases, 1 of them without a container, and 5 containers. `tests/ssh_host/` does not change. The stand-ins gain one
behaviour, an engine that starts to listen when the test lets it. Row 10 shows that the usual temporary
name is not used; it does not run two `verify` at the same moment. Existing tests that change: `test_basalt.py` and `test_own_scripts.py` (format of the
record, rows 5 to 8), `test_one_operation.py` (how a test makes a process unreadable; same assertions), `test_secrets.py`
(row 9), and `one_host` in `conftest.py` (start command).

**Known limits.**

- The listener is checked immediately before each request; checking and connecting are two steps.
- A port counts as taken when a process listens on it, on any address. One that is only reserved is noticed when the service
  is started. The Gateway port is looked at when a command begins and again after the Inference Engine has loaded.
- While an own service runs without a usable record, `status` says that it is not running, and `deploy`, `switch` and
  `restart` fail and name the process. The Gateway of llama.cpp and vLLM is interrupted for a short time and comes back; that
  of Basalt stays stopped. T-0008 lets `stop` end such a service.
- A host that has been used with this version is not to be operated with v0.1.0 any more: its `stop` says that Basalt has
  stopped while the services still run.
- A vLLM worker whose supervisor is gone is recognised by its mark. One that v0.1.0 started has no mark and then counts as
  another program: the command is refused. Nginx is recognised by its arguments.
- The record of a Basalt service that v0.1.0 started holds a process id only. It is recognised by process id, owner, program
  and the path of the configuration file; its PID namespace is not compared.
- When a foreign process appears only while `verify` is running, the message does not mention `risu stop`; the next command
  does.
- `verify` also looks at the ports in `PUBLIC_PORT` and `PRIVATE_PORT` if the Remote Host exports them.
- The Remote Host needs `find`, `awk` and `grep`, and has to show RISU who listens. Otherwise the command exits 1.
- A command ended by force can leave a temporary file in the folder of the Deployment. One with a key in it is readable by
  root only.
- `risu tunnel` forwards a port and does not check who listens on it.
- Not tried: a host without IPv6, ARM64, Nginx.

Before code is written, this design is compared with `main` after the merge of T-0006.

### 2026-12-23 — compared with `main` after the merge of T-0006

Compared with `main` at c6dac11. Decided by the master under the user's advance acceptance of 2026-12-22, who told the user
the result: goal, criteria, order, scope, the 12 rows and the 5 containers have not changed, and nothing of this ticket was
already done. One rule of the design and two details of the table change:

- Design item 2 and 4: when the environment of a process is not readable, its arguments decide. "Cannot tell" is left for
  two cases: the state or the arguments of the process that a record names are not readable; or its start time is the
  recorded one while its arguments do not match and its environment is not readable. A process that no record names and
  whose environment is not readable is not a RISU process.
- Row 5: the process in the record of v0.1.0 is one whose environment is not readable.
- The test that makes a process unreadable covers its environment and its arguments; its assertions stay.

`prepare` now ends in the same way as an operation, so `test_prepare.py` is among the affected tests.

### 2026-12-24 — implementation and coverage report table (stage 5)

Records and mark in 6c06d99, refusals in 5c696b1, checks before requests and starts in d27d6cc, ended child processes and the
rest in 979e8f4. The shared test helpers were moved first, in 59518c1. The one full run with coverage numbers is the final
gate.

| Row | Test | Criterion | Seen red by | Not covered, and why |
|---|---|---|---|---|
| 1 | `test_own_processes.py::test_a_foreign_process_on_a_port_is_named_and_left_alone`, Basalt and vLLM | AC-39, AC-47; "Settled" 3, 13 | no check; the check after the record of the operation; `stop` checking too; family, PID namespace, own Gateway or the user who opened the socket not looked at; the engine port needed while the Gateway gets ready | llama.cpp, which begins like vLLM; a table of listeners that is not readable |
| 2 | `…::test_a_port_taken_while_llama_cpp_gets_ready_receives_nothing`, `…::test_a_port_taken_while_basalt_gets_ready_receives_nothing` | AC-47; "Settled" 11 | the request sent, or its answer used, before the listener is looked at, for each of the two ports; the list of listeners read only once; for Basalt, the engine port needed while the Gateway gets ready | a holder that ends after it was found |
| 3 | the Basalt test of row 2 | AC-47; "Settled" 10 | the request with the key without its check; only the Gateway port looked at | the last request, without a key: tried once, not kept |
| 4 | `…::test_a_listener_replaced_during_a_vllm_verify_receives_nothing` | AC-47; "Settled" 10 | each of: no check in `request()`; requests to the Gateway left out; only the Gateway port looked at; the streamed request left out; no listener accepted, on either port | llama.cpp: same functions |
| 5 | `test_basalt.py::test_an_unusable_process_record_never_reaches_another_process`; `test_own_processes.py::test_a_record_that_points_at_another_process_never_reaches_it` | AC-38; "Settled" 5 | the start time not compared; a damaged record as an error; an unreadable environment taken for "cannot tell"; a process of another user accepted | `deploy` and `switch`, which read the record like `restart` |
| 6 | the vLLM case of row 1; the Basalt test of row 5 | AC-39; "Settled" 3, 4 | vLLM started without the mark; no look at the port before a start | |
| 7 | `test_basalt.py::test_stop_waits_until_an_engine_that_is_still_ending_has_ended` | "Settled" 6 | the main thread alone looked at | llama.cpp and vLLM: shared function |
| 8 | the llama.cpp test of row 2; `test_own_scripts.py::test_status_and_stop_work_without_free_disk_space` | "Settled" 9 | children not collected; only one of the two outputs waited for, on Ubuntu 20.04 | |
| 9 | `test_secrets.py::test_keys_reach_only_their_recipients`, 3 engines | "Settled" 3 | no mark; vLLM without `SPT_NOENV` | |
| 10 | the test of row 4 | "Settled" 12 | one temporary name for all | two `verify` at the same moment |
| 11 | `test_parse.py::test_a_port_that_another_program_holds_is_reported` | AC-39 | the line not understood | |
| 12 | `test_v010.py`, 3 engines, unchanged | ticket, criterion 4; "Settled" 2, 7, 8 | parent processes not looked at (vLLM); the arguments of v0.1.0 not known (all three) | |

Added by the master during stage 5: the API Key stays with the two ports when an answer redirects. Covered by the test of row
4 for llama.cpp and vLLM and by `test_basalt.py::test_a_local_model_is_verified_and_reached_through_a_tunnel_until_ctrl_c`.
Also covered beyond the table: a process that is ending and shows no arguments still counts as
running, and `stop` of llama.cpp keeps everything when it cannot tell.

Affected tests on 979e8f4, Windows, `-n 2` each, exit 0 each, no warnings: `test_own_processes`, `test_own_scripts`,
`test_basalt`, `test_secrets` 22 passed, and `test_one_operation`, `test_prepare`, `test_deployment` 13 passed, both runs on
the same content before the commit; `test_v010`, `test_shortened_limits`, `test_limits`, `test_parse`, `test_cli` 59 passed;
`test_key`, `test_remote_text`, `test_remote_script`, `test_core`, `test_terminal`, `test_transport`, `test_exec_record` 147
passed.

New: 6 container cases and 1 without a container, 6 containers. That is one container more than planned: row 5 for llama.cpp
has a host of its own, so that it does not depend on row 4. Existing tests extended: 5; no assertion was removed or relaxed.

Tried by hand, not kept: the functions of `processes.sh` on Bash 5.0 and 4.4.

Rows 5 and 10 write a record or occupy a file name themselves, and some tests replace `find`, `awk`, `grep` or `curl` on the
host to fix a moment: exceptions from the testing rules of the spec, which T-0026 can reduce.

Not covered by any test: a host that hides its table of listeners, or has no IPv6; the vLLM supervisor with the present
command line and without the mark; a recorded process whose start time matches while its arguments do not and its environment
is not readable; a mark of the other real family; requested ports that differ from the saved ones; a port that becomes free
while RISU waits for it; a check that takes longer than its limit (looked at once by hand); a service that ends just before
its signal; ARM64; Nginx; real engines and a real host with this version.

### 2026-12-24 — stages 6 and 7, dispositions

Reviewed: a9611cf against c6dac11, by five fresh read-only contexts: Standards (22 findings), Spec (14), old against new
behaviour (13), security candidates (14) and an independent check of the candidates (2 more). Nothing high. Decided by the
master under the user's advance acceptance of 2026-12-22, after two independent challengers had looked at the proposed
dispositions. The user has not reviewed them. Security report:
[security-T-0007.md](../../.proj.specs/0001-trustworthy-deployments/review/security-T-0007.md).

Corrected in 08664bc and 7b91e2d, the first four each with a test seen red first:

| Finding | Severity | Correction |
|---|---|---|
| B-01, P-01, N-01, B-03, P-02 | medium | After a failed `restart` the state with only the Gateway is restored and reported as such, and the report about the engine is kept. Design item 7 |
| B-02 | medium | A service that ends during the check is reported as ended. Design item 6 |
| V-01, V-02 | medium | A listening socket has to be opened by root. Design item 6 |
| V-03 | low to medium | The service in a process record has to run as root. Design item 4 |
| S-02, S-18, S-19, S-20, S-21 | medium, low | Tests wait for events, not for a number of seconds; whole messages are compared |
| V-08, B-04, P-13, S-05, S-06, S-08, P-05, S-11 | low | Messages when a check cannot be made or takes too long; exit status 1; a process that is already gone is no error; an unused value removed |
| S-01, S-09, S-12, S-13, S-14, S-22, P-06, P-07, P-08, P-14 | medium, low | This text, comments and `SOURCES.md` |

Moved by the master: V-05 and P-11 to T-0014, T-0015, T-0016 and T-0017; S-07, P-09 and B-13 to T-0009; N-02 to the open
questions. Known limits: V-04, V-06, V-14, B-06, B-07, B-08, B-09, B-10, B-12, P-10. Not changed: the others, which are matters
of taste, not reproducible, or states that a teacher does not meet.

Re-review of the corrections, one fresh context, one round: all are as decided, and every request with a key is still checked
first. Its 8 findings are low or for information. R-01, R-03, R-05 and R-06 concern this text and are corrected here; R-02 and
R-07 are corrected in 558c44f, tests only: the test of row 4 now also has nobody on the engine port, and was seen red with the
exception for the Gateway given to every request. R-04 and R-08 are not changed: rare, and nothing is sent.

Affected tests on the content of 7b91e2d, Windows, two parts with `-n 2` each, exit 0, no warnings: 78 passed in 437 s
(`test_own_processes`, `test_basalt`, `test_own_scripts`, `test_secrets`, `test_parse`, `test_cli`, `test_remote_text`,
`test_limits`) and 34 passed in 475 s (`test_v010`, `test_one_operation`, `test_deployment`, `test_shortened_limits`,
`test_prepare`, `test_key`). The changed test again on 558c44f: 1 passed.

### 2026-12-24 — stage 8, end to end

On 558c44f: the wheel built from it, installed in an environment of its own on Windows, against local sshd containers with
stand-ins for the engines. For each of the three Inference Engines once from an empty host and once on a Deployment of v0.1.0;
all six runs passed. The script is not kept.

| Check | Seen |
|---|---|
| `preflight` and `deploy` (empty host only), `key`, `status`, `verify`, `restart`, `switch`, `status`, `stop` | exit 0 each; the same key all the time, shown by `key` only; with the key 200, without it 401 |
| After `restart` and `switch` | every service carries the mark; both listening sockets were opened by root |
| Another program on the Gateway port: `restart`, `verify`, `stop` | the first two exit 1 and name port, process id and program; `stop` exits 0; the program received nothing |
| Afterwards `restart`, `verify`, `stop` twice, `status` | exit 0 each; ports closed, no service process left |

Not covered: real engines and a real host with this version, ARM64, a Linux or macOS computer for the Operator outside the
test suite.

### 2026-12-24 — review committee, round 1

The committee (three models) looked at 099ef38: two members agreed, one agreed after changes. The changes concern this text
only; product and tests stay as they are. Its four remarks, decided by the master under the user's advance acceptance of
2026-12-22:

- A restored Gateway gets its configuration from the saved settings again: T-0016.
- A process of the same family without a usable record is ended before a start: T-0008. Until then it is the condition in design
  item 8.
- A refused command creates no folder and changes no permission: T-0009.
- A record with a process id only: a known limit, for Deployments of v0.1.0.

Three remarks of low severity about messages go to T-0015: naming the log file when Basalt has ended before it is verified;
naming the holder of a port when waiting for it takes too long; a program whose name is empty.

### 2026-12-24 — final gate

Released by the master after all three members of the committee had agreed. On 4a2d6d9c3bba043b55783b269f85b86bc468fb95, clean
tree before and after, containing `main` at c6dac11, two parts at the same time. Each ran once.

| Platform | Command | Exit | Result |
|---|---|---|---|
| Ubuntu 24.04 in WSL, Python 3.14.2 | `uv run pytest -n 4 --cov=risu --cov-report=term-missing` | 0 | 242 passed in 431.85s (0:07:11) |
| Windows, Python 3.14.11 | `uv run pytest -n 2 tests/test_cli.py tests/test_core.py tests/test_parse.py tests/test_remote_text.py tests/test_terminal.py` | 0 | 154 passed in 55.25s |

No warnings, nothing skipped.

| File | Statements | Missed | Coverage | Missed lines |
|---|---|---|---|---|
| `cli.py` | 259 | 8 | 97 % | 56-57, 209, 250, 287, 405, 422, 430 |
| `deploy.py` | 164 | 10 | 94 % | 86, 114, 116, 122, 131, 147, 149, 151, 196, 344 |
| `preflight.py` | 40 | 0 | 100 % | |
| `terminal.py` | 53 | 0 | 100 % | |
| `transport.py` | 87 | 2 | 98 % | 107, 167 |
| Total | 603 | 20 | 97 % | |

The coverage report table of stage 5 holds for this commit, with the tests added by the corrections. None of the missed lines
belongs to this ticket; they are the ones listed for T-0006, further down in the files. The files in `src/risu/remote/`, where
most of this ticket is, run on the Remote Host and have no number: the table by row stands for them. The criteria are ticked as
verified with stand-ins for the engines; the master records the checks on real hosts.

READY TO MERGE at 4a2d6d9c3bba043b55783b269f85b86bc468fb95

### 2026-12-24 — merged

Checked on two rented machines with an RTX 5090 (Ubuntu 22.04, kernel 7.0) with the product of 099ef38, which is the merged one: Basalt
v0.10.0, llama.cpp b12864 and vLLM, each with a Gemma 4 model; Basalt and llama.cpp from a Deployment of v0.1.0. All checks passed: both
listening sockets are opened by root and their holders are shown; every service process carries the mark; `status`, `verify`, `restart`,
`deploy` again, `switch` and `stop` exit 0; with another program on the engine port `deploy`, `restart` and `verify` exit 1 and name it, it
receives no request, and `stop` leaves it alone. When the parent process of Basalt is ended by force, its child ends by itself.

Merged into the local `main` at 43e48e8 with `--no-ff`; not pushed. The user authorised local merges for T-0001 to T-0009 on the condition of a
review against the global context and a committee of several models. All three members agreed, one after a second look at the reasons for
four remarks. The code and tests on `main` equal the gated commit 4a2d6d9, so the suite was not run again.

### 2026-12-24 — replaced by T-0008

Decided by the master. With T-0008, before `deploy`, `switch` or `restart` starts an Inference Engine or a Gateway, it ends every process of
the same kind and family, whether or not a record names it and whether or not it listens. This replaces three statements above, which stay as
the record of this ticket:

- Design item 8: the guarantee holds without the condition.
- The third known limit: a service without a usable record no longer makes these commands fail; it is ended first.
- Row 6, expected result: the start succeeds, the earlier process is gone and one engine runs. The assertions in `test_basalt.py` and
  `test_own_processes.py` say this now. That a port has to be free before a start is still covered by row 2.
