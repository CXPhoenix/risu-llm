---
id: T-0004
title: "Each command runs its own scripts"
epic: 0001-trustworthy-deployments
status: processing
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

- [ ] AC-65
- [ ] A healthy v0.1.0 Deployment of each Inference Engine keeps working.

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
