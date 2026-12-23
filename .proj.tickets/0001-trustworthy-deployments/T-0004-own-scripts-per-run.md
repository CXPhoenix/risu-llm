---
id: T-0004
title: "Each command runs its own scripts"
epic: 0001-trustworthy-deployments
status: done
blocked_by: [T-0001]
---

## Context

Two commands can overlap, also from different RISU versions, and each must run exactly the scripts of its
own version.

Terms and criteria: [spec](../../.proj.specs/0001-trustworthy-deployments/spec.en.md),
[matrix](../../.proj.specs/0001-trustworthy-deployments/traceability.md).

## Deliverable

Commands that overlap in time never run each other's incomplete or replaced scripts. `stop` and `status`
also work when the disk of the Remote Host is full.

## Acceptance criteria

Brackets name the part of a criterion that this ticket delivers; other tickets deliver the rest.

- [x] AC-65
- [x] A healthy v0.1.0 Deployment of each Inference Engine keeps working.

Matrix rows (counted from the top of each section, header excluded): section 6: 4.

### Settled in this ticket

These fill gaps of the spec.

- Decides where code shared by both engine families lives, in which language, and how it ships with the
  package. Later tickets build on it, so the plan states it for the user's approval.
- `stop` and `status` need no free disk space.
- Scripts of finished runs do not pile up on the Remote Host.
- Tests run `status` and `stop` of both deployment scripts with a full `/tmp` and with a full `/workspace`,
  also on Bash 5.0 (Ubuntu 20.04).
- The file that holds the time limits is one of the script files of a run; `stop` and `status` do not have
  to write it.
- Whatever replaces the upload, the two Hugging Face token variables of the Remote Host leave the environment before
  any other command runs, and only a model download gets one back (T-0003).

## 給使用者（zh-TW）

**這張票做什麼：** 讓每次執行都使用自己版本的腳本，不會和同時執行的另一個指令互相蓋掉。

**做完之後：** 兩個指令同時執行時各用各的腳本；遠端磁碟滿了，`stop` 和 `status` 仍然可用。

## Comments

### 2026-12-22 — breakdown approved

The user approved the breakdown of the epic into 28 tickets and the differences D1 to D6 in the master
session, after two rounds of review by an independent challenger and Codex. The corrections of the second
round were applied without a third review.

Merges after T-0002 and T-0003.

### 2026-12-23 — additions after T-0001

Decided by the master under the user's advance acceptance of 2026-12-22, from the reviews of T-0001: the
last 2 items under "Settled in this ticket". No criterion and no dependency changed.

### 2026-12-23 — design and test plan table

Decided by the master under the user's advance acceptance of 2026-12-22 (「中間所有都接受你的建議，按照你的建議處理」, said
in the master session about this batch) and the user's limits of 2026-12-23 on rare states, tests and
re-reviews (「同意，之後的 ticket 照這樣做」), after a review by a fresh challenger and Codex. The user has not
reviewed this table.

**Design.**

1. No script of a run is stored on the Remote Host. The core composes one text from the Bash and Python files
   of its own version and sends it to `bash -s` through stdin. One line that turns off tracing, echoing and
   automatic export comes first; nothing else runs before the whole text has been parsed. There is nothing to
   replace, nothing to remove, and nothing left after a lost connection. The three `prepare` scripts take the
   same way.
2. Code shared by both engine families is Python, one file per module in `src/risu/remote/`, shipped with the
   package and composed into the text. The Python inside `deploy_student_llama.sh` moves to `manager.py`,
   `limits.py`, `nginx_audit.py` and `supervise_vllm.py`. The move is a commit of its own without a change of
   behaviour, checked by a mechanical comparison. No general loader and no empty module for later tickets.
3. `status` and `stop` write no script and no limits, use no here-document, and create no folder they do not
   need.
4. The rule about the Hugging Face token leaves the Transport, which no longer has shell commands of its own. It
   stays in `ENV_PRELUDE` and in the script of `risu key`; the hand-over directly before the download stays.
5. A command checks for root before it looks for a Deployment.
6. The fixed paths of v0.1.0 are not read, written or removed. New Deployments have no `service.sh`; messages
   name `risu` commands. T-0027 replaces the management script of v0.1.0.
7. One runnable file with the classic script and its Python can still be produced from a checkout. `SOURCES.md`
   says how, and records for each of the four Python files the hash of the original script.
8. Which process a run ends in, and so which one receives a signal, is written down here once it is built;
   T-0006 and T-0021 to T-0024 need it.

**Table.** "Must turn it red" names the wrong behaviour that is put into the product once to see the row fail,
and is then taken out.

| # | Seam | Test intent | Scope | Acceptance criterion | Boundary conditions | Expected result | Must turn it red | New containers |
|---|---|---|---|---|---|---|---|---|
| 1 | Transport | An incomplete script does nothing. Misses a real break in the middle of a packet; a script without its end stands for it | 1, `tests/test_transport.py` | AC-65 (incomplete) | the first command would leave a file | exit status not 0, no file | the text is sent without the group around it | 0 (`host_a`) |
| 2 | CLI, processes, files | A `deploy` runs its own scripts while other scripts lie at every fixed path, and stores none of its own. Misses settings files that overlapping commands share (T-0005) | 1, vLLM: runs the whole classic path and starts the supervisor | AC-65 (replaced); "Settled" 3 and 5 | other scripts put there before the command and again during the download; the search for script content is first shown to find a known file; `run/vllm.json` holds the supervisor's arguments and is exempt | exit 0; the other scripts neither run nor changed; no script content in any other file, during the download and afterwards | the scripts are written to the fixed paths and run from there | 1 |
| 3 | CLI, processes | `status` and `stop` of both deployment scripts without free space. Misses services that a real `deploy` started; other tests stop those | 2: Ubuntu 24.04, and 20.04 with Bash 5.0; each holds the services of both families | "Settled" 2 and 4 | `/tmp` and `/workspace` full at the same time, no free inodes; folders, locks and records as v0.1.0 laid them out | `status` exits 0 and names the running services; `stop` exits 0 and their processes have ended | a here-document, or a file written, on the way to `stop` | 2 |
| 4 | CLI, v0.1.0 fixture | The files that v0.1.0 left at its fixed paths stay as they are | the existing test of T-0003, 3 engines, which the second criterion names | ticket, criterion 2 | after `status`, `verify`, `deploy`, `restart`, `switch`, `key` and `stop` | same hashes; every command as before | the manager is written to its fixed path | 0 |
| 5 | CLI | A login without root is told so, whatever is deployed. Takes the place of the test of the upload error | 1, `tests/test_cli.py` | ticket, criterion 2 | no Deployment on the host | exit 1; the message names root | the check comes after the search for a Deployment | 0 (`host_a`) |
| 6 | CLI, output | The Operator's token is not shown on a Remote Host whose shells print what they read | an existing test of T-0003 gets this environment | AC-49 | `SHELLOPTS=verbose` in the environment of the SSH session | no token in the output | the line that turns echoing off stands inside the group | 0 |

New: 5 cases and 3 containers; 2 existing tests extended.

Existing tests that change without a weaker assertion: `test_limits.py` sends the composed text;
`test_secrets.py` drops the upload commands and the script files from the processes that may hold a token
(`bash -s` does not join them) and finds the supervisor by its new command line; the third-party check in
`test_cli.py` covers `.py` files too; the test of the upload error goes with the upload. `tests/ssh_host/` does
not change: the image with Ubuntu 20.04 is built from the same Dockerfile with another base and tag.

**Before the design counts as settled:** with T-0002 and T-0003 on `main`, the existing tests of deployment,
Basalt, limits, secrets and v0.1.0 run over the new way of sending. If `deploy`, `switch` or vLLM do not work
with it, work stops and the master decides.

**Measured in throw-away containers** with a prototype made from both existing scripts, the same on Ubuntu 20.04
(Bash 5.0.17, Python 3.8.10) and Ubuntu 24.04 (Bash 5.2.21, Python 3.12.3):

- With no free space in `/tmp` and `/workspace`, `status`, `stop` and `status` exit 0 for both scripts and the
  processes end. Free inodes were not used up.
- A text of 60 KB cut at 13 places: the 11 that lack the closing brace run nothing; the other 2 lack only the
  redirection after it.
- Python 3.8 needs the composed Python to be plain ASCII.

Not yet run with the prototype: `deploy`, `switch`, a vLLM Deployment.

**Known limits.**

- A Remote Host whose environment already exports a variable with the name that RISU uses for its Python text is
  not supported.
- Nothing is promised about using the management script of v0.1.0 on services that v0.2.0 started, until T-0027.

### 2026-12-23 — additions after T-0003

Decided by the master under the user's advance acceptance of 2026-12-22, from the reviews of T-0003: the last
item under "Settled in this ticket". No criterion and no dependency changed.

### 2026-12-23 — implementation and coverage report table (stage 5)

**Trial before the design counted as settled.** With T-0002 and T-0003 merged (a25bdff), a throw-away change sent
everything the new way: `uv run pytest -n 4 -q tests/test_limits.py tests/test_deployment.py tests/test_basalt.py
tests/test_secrets.py tests/test_v010.py tests/test_transport.py tests/test_cli.py tests/test_core.py`, 63 passed and
1 failed. The failure was the recorded hash of the changed script. `deploy`, `switch` and vLLM worked.

**The move** (91ff6ac). `manager.py`, `limits.py` and `nginx_audit.py` left `deploy_student_llama.sh`; the text sent
to the Remote Host was byte for byte the one before (SHA-256
`64e1fdb5eda3dd277352c900c6a2858cbdf989252b44af120245e7daec2f3d27`). `supervise_vllm.py` followed with 6748044,
because it starts in another way; its two functions differ from the original only in how the grace period arrives.

**Where a run ends (design, item 8).** Each command is one `bash -s` under the SSH session.

- llama.cpp and vLLM: that Bash replaces itself by Python for the last step, so the action runs in the same process
  id. The steps before it (`check`, `check-key`, `model-source`, `dependencies`) are children of the Bash.
- Basalt, `prepare`, `preflight` and `key`: the Bash runs to the end itself.
- The whole text has arrived before the first step, and every step reads an ended stdin. The end of stdin therefore
  says nothing about the connection.
- Python reads its program from `/dev/stdin` and not as `python3 -`, which would import a file of the same name from
  the current folder.

**Coverage report table.** Commit 6748044, affected tests only: the 10 files of rows 1 to 6 and their neighbours,
66 passed in 100 s and 30 passed in 228 s with `-n 4`. The one full run with coverage numbers is the final gate.

| Row | Test | Criterion | Seen red by | Not covered, and why |
|---|---|---|---|---|
| 1 | `test_transport.py::test_a_script_without_its_end_runs_nothing` | AC-65 (incomplete) | sending without the group: the first command ran | a real break inside a packet; a script without its end stands for it |
| 2 | `test_own_scripts.py::test_a_deploy_runs_its_own_scripts_and_stores_none` | AC-65 (replaced); "Settled" 3, 5 | the script written to its fixed path and run from there: found during the download | Basalt and llama.cpp, which take the same way; settings files that overlapping commands share (T-0005) |
| 3 | `test_own_scripts.py::test_status_and_stop_work_without_free_disk_space`, Ubuntu 24.04 and 20.04 | "Settled" 2, 4 | a here-document on the way to `stop`: 20.04 failed; a file written there: both failed | that no folder is created: the folders of a Deployment exist already. `deploy`, `switch` and vLLM on Ubuntu 20.04: the stand-ins need Python 3.12 |
| 4 | `test_v010.py::test_the_commands_work_on_a_v010_deployment_and_keep_its_key`, 3 engines | ticket, criterion 2 | the manager written to its fixed path: llama.cpp and vLLM failed | |
| 5 | `test_cli.py::test_a_login_without_root_is_told_so_before_the_search_for_a_deployment` | ticket, criterion 2 | the check after the search for a Deployment | `prepare`, whose scripts check root themselves |
| 6 | `test_secrets.py::test_the_token_reaches_only_the_download_step`, 3 engines | AC-49 | the line that turns echoing off moved into the group: all 3 failed | |
| existing | `test_secrets.py` | "Settled" 7; AC-46, AC-49 | | the only process that may hold a token is now the download |
| existing | `test_cli.py`, record of bundled scripts | AC-55 | | `.py` files included |

During the red proof of row 2 the test first stayed green, because it put the other scripts back before it searched. It
now searches first, and then fails as it should.

Not covered by any test: the Nginx path (only the import of its module was tried by hand), what the `prepare` scripts
install, ARM64, real engines.

### 2026-12-23 — stages 6 and 7, dispositions

Reviewed: 47b64b0 against 1dbc77e, by five fresh read-only contexts: Standards (S), Spec (P), old against new
behaviour (B), security candidates (V) and an independent check of the candidates. Nothing high; no defect that this
change brought in and that had to be corrected before a merge. Decided by the master under the user's advance
acceptance of 2026-12-22. Security report: [security-T-0004.md](../../.proj.specs/0001-trustworthy-deployments/review/security-T-0004.md).

Corrected in d7c3318:

| Finding | Severity | Correction |
|---|---|---|
| P-01 | medium | Row 3 uses up space and inodes again before each `stop`, so both scripts stop their services on a full disk |
| S-02, P-02 | medium | Three messages name `risu prepare` and `risu deploy` |
| S-01, P-08 | medium | `limits.py` is recorded as written by RISU, which it is. This replaces the part of design item 7 that says all four Python files record the hash of the original script; the other three do |
| V-05, S-12 | low | A variable that the Remote Host exports under a name RISU uses is removed first. The first known limit under "design and test plan table" no longer applies |
| S-04, V-08 | low | `ENV_PRELUDE` turns off printing and automatic export after it has read the host's environment files; before that the first line of the Transport does it |
| S-10 | low | The last hint of `prepare --from-source` is one step, on the Operator's computer |
| S-05 to S-09, S-11, S-13, S-21, P-10 | low | A leftover variable, comments, a test name, a test condition without effect, statements in `SOURCES.md` |

Corrections to earlier entries of these Comments:

- P-05: the download is the only process that RISU starts with a token. The login shell and `bash -s`, which the
  Remote Host starts, still have the host's own token in their first environment (P-06). Only root can read it, and
  their child processes do not get it.
- S-14: the Transport sends one line and the group around the script, and has no other shell commands.
- P-03: a failing output must not end the work. That is not built here; T-0006 and T-0021 to T-0024 have to see to it.
- P-04: checked once by hand, not kept as a test. After `restart` by this version on a v0.1.0 Deployment of llama.cpp
  and of vLLM, the management script of v0.1.0 ran `status`, `stop` and `status` with exit 0 each and recognised the
  services.

Known limits, not corrected:

- B-03, P-12: when the disk is full or `/workspace` cannot be written, `deploy`, `switch`, `restart` and `prepare`
  exit 1 with the message of the system, in English. A running service is not touched (stage 8). Noted for T-0010.
- B-02: `status` and `stop` of llama.cpp and vLLM need the folder `run` of the Deployment.
- B-01: Basalt counts as ended if its process has not replaced the starting shell one second after the start. T-0007
  changes how processes are recognised.
- V-04: the text of a `deploy` with a token reaches the account that the Operator names before RISU can say that it
  is not root.
- B-05: a Remote Host whose shell runs in POSIX mode with Bash 5.0.
- B-06, V-07: line numbers and process names are less telling when somebody debugs on the host.
- P-06: as above.
- While a command for llama.cpp or vLLM runs, it has one child process that has ended and is not yet collected. On a
  Remote Host whose PID 1 does not collect such processes it stays; the result is not affected. Left to T-0007.

Other tickets: V-03 to T-0007; V-06 and B-04 to T-0027, which ships in the same version; V-01, V-02 and V-11 to the
next epic. The documents that still speak of an upload (D-01 to D-04) are the master's.

Not changed: S-03, S-15 to S-20, S-22, S-23, P-07, P-09, P-11, V-09, V-10, B-07, B-08, N-1. They are matters of taste,
false positives, states that nobody reaches, or settled by the checks below.

Run because the reviewers asked: the composed classic script does `status` and `stop` with exit 0 on Python 3.10, 3.13
and 3.14; the full text of all three `prepare` scripts parses on Ubuntu 20.04, 22.04 and 24.04; `prepare` with and
without `--from-source` on an empty Ubuntu 20.04 stops at the script's own first check.

After the corrections, on the tree of d7c3318: a file written by the `stop` of Basalt turned row 3 red on both Ubuntu
versions, and the first line of the Transport moved into the group turned row 6 red for all 3 engines. Then the
affected tests of stage 5 again with `-n 4`: 66 passed in 95 s and 30 passed in 218 s. The master decided that no
separate re-review follows; the committee sees the whole difference.

### 2026-12-23 — stage 8, end to end

On d7c3318: the wheel built from it, installed in an environment of its own, against local sshd containers with
stand-ins for the engines. Exit 0, 7 passed in 76 s; the script is not kept.

| Check | Engines | Seen |
|---|---|---|
| `preflight`, `deploy`, `status`, `verify`, `key`, `switch`, `restart`, `stop`, `status` | all 3 | exit 0 each; with the key 200, without it 401; both ports closed after `stop`; no script file of RISU in `/workspace`, `/tmp` or `/root` |
| `restart` of this version while v0.1.0 puts its scripts at the fixed paths and starts a `deploy` | vLLM, Basalt | `restart` and `verify` exit 0; the lock refused the `deploy` of v0.1.0 |
| `restart` on a full disk | llama.cpp, Basalt | exit 1, "No space left on device"; the same engine process still answers; `stop` then exits 0 and closes both ports |

Not covered: a real host, real engines, `deploy` on Ubuntu 20.04.

### 2026-12-23 — review committee

The committee (three models) looked at 61cd521, all three agreed; nothing had to be corrected. The master also checked
that the three `prepare` scripts create their folders themselves: on an Ubuntu 24.04 container without `/workspace`
the default one creates it and begins its download.

### 2026-12-23 — final gate

Released by the master. On 61cd52106f2a4eda209c885ad1e88701049e3084, clean tree before and after, containing `main` at
1dbc77e, two parts at the same time, as the user decided on 2026-12-23. Each ran once.

| Platform | Command | Exit | Result |
|---|---|---|---|
| Ubuntu 24.04 in WSL, Python 3.14.2 | `uv run pytest -n 4 --cov=risu --cov-report=term-missing` | 0 | 221 passed in 485.99 s (0:08:05) |
| Windows, Python 3.14.11 | `uv run pytest -n 2 tests/test_cli.py tests/test_core.py tests/test_parse.py tests/test_remote_text.py tests/test_terminal.py` | 0 | 149 passed in 66.33 s (0:01:06) |

No warnings, nothing skipped.

| File | Statements | Missed | Coverage | Missed lines |
|---|---|---|---|---|
| `cli.py` | 174 | 11 | 94 % | 48-49, 158, 173, 208, 226-227, 302, 311-312, 317 |
| `deploy.py` | 122 | 12 | 90 % | 63, 91, 93, 99, 108, 124, 126, 128, 169, 250-253 |
| `preflight.py` | 40 | 0 | 100 % | |
| `terminal.py` | 53 | 0 | 100 % | |
| `transport.py` | 73 | 2 | 97 % | 99, 149 |
| Total | 462 | 25 | 95 % | |

The coverage report table of stage 5 holds for this commit: which test covers which criterion has not changed, and row 3
now stops both scripts' services on a full disk. In `deploy.py` the missed lines are refusals of unusable options, the
options for name, context and parallel without a model, and the choice of the two `prepare` scripts for llama.cpp;
those two were checked by hand (stages 6 and 7). The files in `src/risu/remote/` run on the Remote Host and have no
number. The criteria are ticked as verified with stand-ins for the engines and not on a real host.

READY TO MERGE at 61cd52106f2a4eda209c885ad1e88701049e3084

### 2026-12-23 — merged

Merged into the local `main` at 72247b0 with `--no-ff`; not pushed. The user authorised local merges for T-0001 to
T-0009 on the condition of a review against the global context and a committee of several models; all three members
agreed to 61cd521. The code and tests on `main` equal that commit, so the suite was not run again.
