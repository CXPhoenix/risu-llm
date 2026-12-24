---
id: T-0009
title: "The right Deployment, or a clear refusal"
epic: 0001-trustworthy-deployments
status: done
blocked_by: [T-0007]
---

## Context

A Remote Host can have settings of both engine families, or settings that cannot be read.

Terms and criteria: [spec](../../.proj.specs/0001-trustworthy-deployments/spec.en.md),
[matrix](../../.proj.specs/0001-trustworthy-deployments/traceability.md).

## Deliverable

Commands without `--engine` act on the family that has a state, or ask for `--engine`. Without a Deployment,
with unreadable settings, or with services of the other family running, they refuse with one clear message
and change nothing.

## Acceptance criteria

Brackets name the part of a criterion that this ticket delivers; other tickets deliver the rest.

- [x] AC-40
- [x] AC-58 (`switch`, `restart`, `verify`)
- [x] AC-62
- [x] AC-64 (the printed `risu stop` command)
- [x] AC-67 (the first six refusals)
- [x] AC-68
- [x] A healthy v0.1.0 Deployment of each Inference Engine keeps working.

Matrix rows (counted from the top of each section, header excluded): section 1: 22, 23, 38, 55, 63, 64;
section 3: 19; section 7: 9, 10, 11, 12.

### Settled in this ticket

These fill gaps of the spec.

- Saved settings gain the model source, requested revision, commit, size and modification time, and tell
  whether model and executable are intact. T-0010 and T-0012 make this visible.
- For a v0.1.0 Basalt record, repository and file are derived from the saved path. A path that does not have
  that form is a local model.
- The message of AC-68 says that the later first `deploy` stops a running service.
- A new refusal comes before the record of the operation is written.

## 給使用者（zh-TW）

**這張票做什麼：** 讓指令找對要操作的 Deployment；找不到、讀不到或有另一種引擎在執行時，清楚拒絕。

**做完之後：** 兩種引擎都有設定時會請你加上 `--engine`；設定檔壞掉時會指出是哪個檔案，不會亂改。

## Comments

### 2026-12-22 — breakdown approved

The user approved the breakdown of the epic into 28 tickets and the differences D1 to D6 in the master
session, after two rounds of review by an independent challenger and Codex. The corrections of the second
round were applied without a third review.

### 2026-12-23 — additions after T-0005

Decided by the master under the user's advance acceptance of 2026-12-22, from the reviews of T-0005: the last item
under "Settled in this ticket". No criterion and no dependency changed.

### 2026-12-23 — design and test plan table

Decided by the master under the user's advance acceptance of 2026-12-22, after a review by a fresh challenger. The user has
not reviewed this table and can overrule it. No code is written until T-0008 is merged, this plan has been compared with
`main` as it is then, and the master has judged the result.

**Design.**

1. One Bash function in a new file, `src/risu/remote/settings.sh`, makes refusals 2 to 5 of AC-67 for both engine families:
   `--engine` needed, unreadable settings, no Deployment, services of the other family. It runs after the lock is taken
   (refusal 1, T-0005) and before the deployment script. Refusal 6 (T-0007) follows, then those of T-0010.
2. Only after the refusals does an operation write its record, take the v0.1.0 lock of a family that it had not taken yet,
   create folders, install or download. The line in the lock file that names the running operation is written as soon as
   the family is known. The lock file of RISU itself may appear.
3. A family has a state when something is at the place of its saved settings, readable or not, when its operation is in
   progress, or when it has leftover services. T-0025 adds the unfinished operation. T-0008 writes this function; this
   ticket extends it. Whether a RISU process of a family runs is answered by T-0007.
4. During an operation, `status` names the operation first and then, if both families have a state, asks for `--engine`.
5. Settings are unreadable when they are not a regular file or lack what every version of RISU wrote: for llama.cpp and vLLM a
   JSON object with name and path, for Basalt its six values. An empty file is unreadable. Missing newer facts are not
   damage. Where the Remote Host cannot run the check, RISU does not call the settings unreadable.
6. `stop` needs no readable settings. A `deploy` without saved settings stops a running engine of its family before it
   starts the requested model. That is the part of AC-41 which the message of AC-68 relies on; the rest belongs to T-0014.
7. Scripts report facts in the format of T-0005: `engine-needed`, `unreadable <family>`, `no-deployment <family>` with
   `other` and `leftover` where they apply, and `other-running <family>`. The CLI writes messages and commands.
8. One function of the CLI builds every command that a message suggests, by the rules of AC-64. On Windows, paths are given with
   forward slashes, so that ordinary ones need no quotes. Where a command has single quotes there, the next line says to
   replace them with double quotes in `cmd.exe`. T-0010 adds the options of `switch` and the rule for values from the Remote Host.
9. Nothing on the way of a Basalt command needs a system-wide Python 3.

**Saved facts.**

| Fact | llama.cpp and vLLM | Basalt |
|---|---|---|
| Source, repository, file | present | new: `SOURCE`, `REPO`, `FILE` |
| Requested revision, commit | present | new: `REVISION`, `COMMIT` |
| Path as requested, and after following links | present | `MODEL` present; new: `LOCATION` |
| Size and modification time in seconds | new: `model_files`, per file | new: `SIZE`, `MTIME` |
| Executable | present | present |

- Size and time are taken immediately before the engine is started. A `deploy` that starts no engine keeps the saved ones.
- For a vLLM directory they cover its configuration, tokenizer and weight files at the top level.
- The rule for **intact**: every recorded file exists with the recorded size and time, and the executable exists; further
  files do not matter; without recorded values, existing is enough. T-0010, the first to use it, writes the comparison.
- The Basalt commit is read after a download from Hugging Face, from what the hub library notes next to the file. `restart` and a
  `deploy` without a download keep the saved one. An empty value means unknown.
- A v0.1.0 Basalt record gets source, repository and file from its path, as settled above; revision and commit stay unknown.

**Table.** "Unchanged" means the files and folders below `/workspace` (without `logs` and RISU's lock file) and the service
processes.

| # | Seam | Test intent | Scope | Acceptance criterion | Expected result | Must turn it red | New containers |
|---|---|---|---|---|---|---|---|
| 1 | CLI | One family runs while the other is asked for; both have settings; leftover services | both families in turn | AC-40, AC-58, AC-62, AC-64, AC-67 | without a Deployment: named, with the `--engine` that reaches the other family; `deploy` and `restart` next to running services of the other family: refused, and the printed `risu stop` works as printed; everything unchanged; without `--engine` five commands ask for it, with it they act on that family only; leftover services: `risu stop` named | the other family not looked at; refusals 4 and 5 exchanged; a folder or record before a refusal | 1 |
| 2 | CLI | Settings that cannot be read | both families, read in two ways | AC-68, AC-67; "Settled" 3 | five commands exit 1, name the file and the way forward, unchanged; `status` exits 1 and says so; `stop` ends the services; `--engine` is asked for first; after moving the file away, a `deploy` of another model serves that model; a host that cannot check does not call them unreadable | an empty file taken for no Deployment; `stop` depending on the settings; refusals 2 and 3 or 3 and 5 exchanged; a running engine kept | 1 |
| 3 | CLI, in `test_cli.py` | An empty host; suggested commands can be pasted | the command that `key` suggests, built by the same function | AC-58, AC-64 | no Deployment, unchanged; an ordinary path without quotes works in `cmd.exe`, PowerShell and sh; a path with spaces and Chinese characters in PowerShell and sh, and in `cmd.exe` as the added line says; a path with a quotation mark: words, no command | backslashes kept; other quoting rules | 1 |
| 4 | CLI | A first `deploy` in progress, the other family has settings | existing test | AC-62, AC-67 | `status` names the operation, then asks for `--engine`, exit 1; `key` names the operation | only settings count as a state; refusals 1 and 2 exchanged | 0 |
| 5 | file on the host | The new facts | existing first `deploy`, 3 engines | "Settled" 1 | they match the files on the host | a fact missing; the requested name instead of the commit | 0 |
| 6 | file on the host | A `deploy` that loads nothing | llama.cpp, container of row 2 | "Settled" 1 | size and time stay those of loading; `stop` and `switch` to the same path renew them | taken at every save | 0 |
| 7 | file on the host | A v0.1.0 record | Basalt, container of row 2 | "Settled" 2 | after `restart`: repository and file for a path of that form, commit unknown; any other path is a local model | always local; always downloaded | 0 |
| 8 | CLI | No system-wide Python 3 | Basalt, existing test | design item 9 | `status`, `key` and `restart` work and size and time are recorded | Python in the shared part | 0 |
| 9 | CLI | A first `deploy` that meets a foreign process | test of T-0007 | AC-67 | no folder and no record | a folder before the refusal | 0 |
| 10 | CLI | v0.1.0 Deployments keep working | existing test, 3 engines | ticket, last criterion | unchanged | | 0 |

New: 3 cases and 3 containers. `tests/ssh_host/` does not change. Row 4 guards behaviour that already exists. Rows 5 to 8 read the
settings themselves, an exception from the testing rules of the spec as in T-0005, until T-0010 and T-0012 show them.

**Interim, until T-0012 and T-0013:** `status` with leftover services only says that there is no Deployment, names `risu stop` and
exits 1.

**Known limits.**

- A v0.1.0 Basalt model that the Operator put into RISU's own download folder counts as downloaded; T-0027 tests this.
- Settings that are complete but were edited to other values are not unreadable.
- Until T-0011, a Basalt download that did not reach the hub or a failed `switch` can leave a commit on record that does not
  belong to the file.
- A path that starts with `-` or `@`, or in `cmd.exe` holds `%`, may have to be adapted in a suggested command. In `cmd.exe` a
  path with `&` works only with the quotes replaced as the added line says.

### 2026-12-23 — design aligned with T-0007 and T-0008

Asked for by the master once the plans of T-0007 and T-0008 were approved. Neither is merged yet. The entry above stays valid
except for the following; scope, criteria, the rows of the table and the number of containers do not change.

- **Design item 3.** Whether processes of a family run is answered by the list of T-0008 (`find_services`), for refusal 5 as well as
  for leftover services. T-0008 asks for leftover services only in `stop`; this ticket asks for every command, and only where
  a family has no settings. "Has settings" means that something is at their place, readable or not.
- **When it cannot be told** whether a process belongs to a family, by the rules of T-0007 and T-0008, a command that needs the
  answer exits 1 and names the process. It says neither that there is no Deployment nor that nothing runs.
- **Design item 6.** That `stop` reads no settings is delivered by T-0008; row 2 confirms it for unreadable ones. The `deploy`
  without saved settings ends the engine with the function of T-0008.
- **Design item 7.** T-0008 introduces `no-deployment <family>` with `other` for `stop`. This ticket uses it for the other commands
  and adds `leftover`.
- **Refusal 6** (T-0007) comes before the check of the key file and before the record, and creates no folder itself. If services
  of the other family hold the port, refusal 5 names them first.
- **"Unchanged"** also leaves out the lock file of `stop` (T-0008). Row 9 adds the comparison of folders to the test of T-0007.
- **Existing test.** The one that runs `status` and `stop` without free disk space has stand-ins of both families running at once.
  Its `restart` moves behind the end of the other family's services; its assertions stay.

### 2026-12-24 — compared with `main` after the merge of T-0008

Compared with 27f1ed4, which contains T-0006 to T-0008. For the master to judge; no code is written before that.

**Unchanged:** the goal, the criteria, the scope, the order and the 3 new containers. The table gains one row without a container: the
part of row 1 about leftover services moves into the test of T-0008 that already produces them.

**Already delivered by T-0007 and T-0008:** `stop` without readable settings and for leftover services; the fact `no-deployment` with
`other` and its message; the check of the ports before the record. **Still to do:** refusals 2 to 5 in one place, AC-68, AC-64, the
saved facts, folders and permissions, and a `deploy` without saved settings that ends a recorded engine too.

**Interfaces as merged.** These replace the names in the entries above.

- `list_services` tells which processes of a family run. What it could not tell is kept apart and never counts as "none".
- `risu_has_state` gets three answers: yes, no, cannot be told. With settings in place the answer is yes without a look at processes.
  "In place" means that something is there, also for the earlier state in the record.
- When it cannot be told: `deploy`, `switch` and `restart` exit 1 with the reason, and so does every command but `stop` when no
  family has settings. `status`, `verify` and `key` go on with the only family that has settings. `stop` stays as T-0008 made it.
- `key` looks for leftover services as well. Listing the processes of a family took less than 0.1 s on a host with 400 processes; `key`
  as a whole takes about 1.1 s.
- "No Deployment" is one fact for all commands, with or without `--engine`; refusals of `status` go to stderr.

**From the committee: a refused command creates no folder and changes no permission.** The folder and the locks of v0.1.0 are made
with the record, all other folders and permissions after it, and only by `deploy`, `switch` and `restart`. `verify` of llama.cpp and
vLLM creates only its log folder when that is missing. "Unchanged" in the table now includes folders and permissions.

**Known limits of T-0007 and T-0008.**

| Limit | After this ticket |
|---|---|
| A refused command creates folders and sets permissions | gone |
| Services of the other family on a port are refused with the message about the port | gone for `deploy`, `switch` and `restart`; `verify` keeps it, AC-40 does not name it |
| Only `stop` looks for leftover services | gone |
| `status` says that a service without a usable record is not running | stays until T-0012 and T-0013 |
| `stop` is refused during an operation | stays until T-0024 |
| `verify` also looks at ports that the Remote Host exports | stays; T-0010 deals with the environment of the Remote Host |
| Containers that share a PID namespace; an environment file that carries the mark | stay; services seen that way can also cause refusal 5 |
| The others | stay; they do not concern this ticket |

**Table.** Rows not named here stay as they are; the old row 10 (v0.1.0 Deployments) is now row 11.

| # | Change |
|---|---|
| 1 | without leftover services |
| 2 | the engine that runs when the settings are moved away still has its record |
| 8 | also without `grep`: `key` without `--engine` still prints the key |
| 9 | compares folders and permissions; the test of T-0007 no longer lets the lock files of v0.1.0 appear |
| 10 (new) | CLI, existing test of T-0008, no container. AC-58, AC-62. With leftover services only, `verify`, `status` and `key` without `--engine` choose that family, exit 1, say that there is no Deployment and name `risu stop`; with settings of the other family they ask for `--engine`. Must turn it red: only `stop` looks for leftover services; `key` prints a key |

**Existing tests to adapt:** the ones named before still apply: the order of steps in the test without free disk space, valid settings in
`test_key.py`, and paths with forward slashes in the expected commands, now also in `test_own_processes.py`. No assertion is relaxed.

### 2026-12-24 — implementation and coverage report table (stage 5)

The master judged the comparison above and gave the go-ahead for code, decided under the user's advance acceptance of 2026-12-22,
with these additions. When the only family with settings is chosen although the other cannot be told, a line on stderr says so.
The v0.1.0 locks of a family whose folder exists are taken before any check, as T-0005 does; a first `deploy` takes them when it
writes the record and then looks once more whether another Deployment has appeared. The message about unreadable settings says that
the later `deploy` stops the old engine.

Commits: f15cde4 (refusals 2, 4 and 5), d0a14d4 (folders and permissions), 14a3692 (leftover services, three answers), 3358336
(unreadable settings), 5f77f4e (commands to paste), 10be7a9 (saved facts). Each began with a failing test. Tests on the code of
10be7a9, Windows, at most two at a time, exit 0 each: 20 passed in 782 s, 51 in 1068 s, 7 in 274 s and 168 in 145 s; together every
test file but `test_coverage.py`. The run with coverage numbers is the final gate.

| Row | Test | Criterion | Seen red by | Not covered, and why |
|---|---|---|---|---|
| 1 | `test_right_deployment.py::test_a_command_acts_on_the_right_deployment_or_refuses` | AC-40, AC-58, AC-62, AC-64, AC-67 | the other family not looked at; refusal 5 only for `deploy`; refusals 4 and 5 exchanged; a record before a refusal; the old locks judged by the folder; no second look | `switch` next to running services of the other family, which takes the same way as `restart`; Basalt asked for on a host that has only the other family; vLLM beyond `verify` |
| 2 | `…::test_unreadable_settings_keep_every_operation_but_stop_out` | AC-68, AC-67; "Settled" 3 | an empty file as no Deployment; `stop` asking for readable settings; refusals 2 and 3, and 3 and 5 exchanged; a running engine kept; a check that cannot run taken for damage | other kinds of damage than half a file, an empty file and a missing line; unreadable settings during an operation; `switch` and `verify` with unreadable settings of Basalt; a model path of several lines |
| 3 | `test_cli.py::test_the_commands_in_messages_can_be_pasted_into_a_shell` | AC-58, AC-64 | backslashes kept; other quoting rules; no quotes; a command in spite of a quotation mark | sh was not seen red one by one, the test passes there in the final gate; macOS; the words with further options |
| 4 | `test_one_operation.py::test_a_first_deploy_in_progress_keeps_other_operations_out` | AC-62, AC-67 | only settings counting as a state; `key` asking for `--engine` before it names the operation | |
| 5 | `test_deployment.py`, 3 engines | "Settled" 1 | a fact missing; the requested name as the commit; every file of a vLLM folder | |
| 6 | the test of row 2 | "Settled" 1 | size and time taken at every save | vLLM, which uses the same function |
| 7 | the test of row 2 | "Settled" 2 | always local; always downloaded; the known source derived again | |
| 8 | `test_one_operation.py::test_a_basalt_restart_goes_on_without_the_operator_and_is_recorded` | design item 9; AC-62 | Python in the shared part; "cannot be told" as no and as yes | a process whose state cannot be read, the other reason for "cannot be told"; `deploy` and `switch` refused for it; the line about the other family next to "no Deployment" |
| 9 | `test_own_processes.py::test_a_foreign_process_on_a_port_is_named_and_left_alone`, 2 engines | AC-67 | a folder or a permission before the refusal | `verify` creating its log folder |
| 10 | `test_own_processes.py::test_stop_ends_services_that_no_settings_and_no_records_name` | AC-58, AC-62 | only `stop` looking for leftover services; `key` going on without settings | leftover services of Basalt for commands other than `stop`; `switch` and `restart` were not seen red one by one |
| 11 | `test_v010.py`, 3 engines, unchanged | ticket, last criterion | | |
| facts | `test_parse.py::test_a_fact_in_the_output_is_read_once_its_line_is_complete` | AC-58, AC-62, AC-68 | facts not known | |

New: 3 tests and 3 containers as planned. Existing assertions changed only where the plan named it, in the wording of the message after
an interruption, and to make the comparison stricter. The test without free disk space has its steps in another order.

**Different from the plan.** The rule for settings of llama.cpp and vLLM stands in `settings.sh`; there is no new Python module. If
services of the other family appear while a first `deploy` prepares, they are looked for before the folder is made, so that this
refusal too leaves nothing. The message after an interruption ends with the command. The stand-in of the hub has one more file for
vLLM. Size and time of a Basalt model are taken before the old services are stopped, because the record is written then.

**Exceptions from the testing rules of the spec.** Besides rows 5 to 8, which read the settings, rows 1 and 8 replace commands of the
host (`mkdir`, `python3`, `grep`) to fix a moment or a cause that the CLI cannot produce.

**Known limits.**

- If the folder of a family exists without its v0.1.0 lock files, a refused command creates these empty files.
- A refused command can also leave RISU's own folder `/workspace/risu` with its lock files (T-0005). The comparisons of "unchanged"
  leave them out.
- A first `deploy` holds off v0.1.0 from the moment it writes the record.
- Services of the other family that start after the second look are not noticed.
- The remote part was run on Ubuntu 24.04, for `status` and `stop` also on 20.04. Not tried: Bash 4.4, ARM64.
  Real engines on real Remote Hosts were checked by the master with the product of 5b98be7 on two rented machines with an RTX 5090
  (Ubuntu 22.04), for all three engines; the master records the results.

### 2026-12-24 — stages 6 and 7, dispositions

Reviewed: 320691f against 27f1ed4, by five fresh read-only contexts: Standards (16 findings), Spec (10), old against new behaviour
(9), security candidates (11) and an independent check of the candidates (3 more). Nothing high. Decided by the master under the
user's advance acceptance of 2026-12-22, after two independent challengers had looked at the proposals. The user has not reviewed
them. Security report: [security-T-0009.md](../../.proj.specs/0001-trustworthy-deployments/review/security-T-0009.md).

Asked by the master and answered: "cannot be told" is handled apart from "no" by every caller, and 567 combinations of command,
settings, answers and `--engine` give the same result on Bash 4.4, 5.0 and 5.2; settings written by v0.1.0 pass the new check,
compared rule by rule; while a first model loads, no command suggests `risu stop`. When a `deploy` without saved settings fails
after it began to stop the old services, no service of llama.cpp or vLLM is left, or the message says that some may still run. When it
fails before that, for example because the model is not found or the download fails, the services that ran go on and that message does
not appear. Basalt writes its settings before it stops the old services and does not end an engine that
does not finish loading, as before this ticket.

| Finding | Severity | Correction |
|---|---|---|
| B-01 (V-01) | medium | Settings can be saved whatever the names of the files in a vLLM folder are |
| P-01 (B-05) | medium | Settings are read in the same way as they are checked |
| P-03 | medium | Tests: `switch` and `restart` with leftover services; `status` and `key` with settings of the other family |
| S-01 (B-06) | medium | A model path of Basalt has to be a single line |
| S-02 | medium | The exceptions from the testing rules are named above |
| B-02 (N-1) | low to medium | The messages after a failed first `deploy` say what is true now |
| P-02 (V-05) | low | `verify` and a refused command leave the permissions of the key file alone; `deploy`, `switch` and `restart` set them |
| N-2 | low | Of the text files of a vLLM folder only those of the tokenizer are recorded |
| S-04 | low | Messages speak of a kind of deployment instead of an engine family; the one about unreadable settings gives the way back too |
| P-04, P-07, S-06 | low | Tests: curly quotation marks; `status --engine` during a first `deploy`; refusals 1 and 2 exchanged |
| S-03, S-07, S-12, P-05, P-10 | low | Comments, `SOURCES.md`, README and this text |

Moved: B-07 and V-04 to T-0010; P-05 to T-0015; V-07 to the epic on trusted hosts and downloads. Known limits, below: P-08, P-09,
S-11, V-03, V-11, N-3, B-03, P-06, B-08. Not changed: V-06, which is the approved design; V-08, V-09, V-10, B-04, B-09, S-05, S-08,
S-09, S-10, S-13 to S-16, which have no effect in practice, are as before this ticket, or are matters of taste.

**More known limits.**

- When the Remote Host has no usable Python, the settings of llama.cpp and vLLM cannot be checked, and `key` reads the key file as
  usual. This is the approved design: what cannot be checked is not taken for broken. The key goes only to an Operator who can already
  log in as root.
- `stop` without `--engine` takes a kind of deployment about which it cannot tell for present, so it can say that the Remote Host has
  both kinds. With `--engine` it gives the real reason, and it does not stop the other kind.
- Without the `run` folder of an existing Deployment, `switch` and `restart` do not hold off v0.1.0.
- Some messages of the remote scripts name a `risu` command without the connection options.
- `status`, `key` and `verify` without `--engine` read the environments of other processes. While a process of the Remote Host is stuck in
  the kernel they can wait; with `--engine` they do not.
- On a Remote Host that several people use, a process that another user runs through root can cause refusal 5. The suggested
  `risu stop` can then end that process too.
- A `deploy`, `switch` or `restart` of vLLM fails if the file system cannot give size and time of a recorded file at that moment.
- If the key file cannot be used and the other family cannot be told, `key` speaks of the key file only.
- The reason for "cannot be told" names the process, not the kind of deployment.
- `verify` of vLLM restores its copy of the internal key when that is missing, and its permissions.
- Settings that v0.1.0 wrote under a language setting other than UTF-8, with other than ASCII characters in the path, are not readable.
- When a `deploy` without saved settings fails and the earlier file of the Gateway cannot be put back, the message says that services
  may still run although they have ended.

Corrected in 8bcbac4. For B-01, N-2, P-01 and P-02 the correction alone was taken back and its test seen red. Affected tests on that
code, Windows, one process: 89 passed in 2127 s, exit 0 (`test_right_deployment`, `test_key`, `test_own_processes`,
`test_one_operation`, `test_deployment`, `test_v010`, `test_basalt`, `test_secrets`, `test_own_scripts`, `test_shortened_limits`, `test_cli`,
`test_parse`).

### 2026-12-24 — review of the corrections, and stage 8 end to end

**Review of 320691f..8bcbac4**, one round by one fresh read-only context: nothing high or medium, seven low (R-01 to R-07). It found
the four corrections with a test of their own effective, the messages after a failed first `deploy` true, and the order of the
refusals and the three answers unchanged. Decided by the master under the user's
advance acceptance of 2026-12-22; the user has not reviewed them. No further review: this difference goes to the global review.

| Finding | Disposition |
|---|---|
| R-02 | Corrected: Chinese text in the saved settings and in the record of the inference test is written as it is |
| R-03 | Corrected: the comments say that a command refused before the record is written leaves folders and permissions alone |
| R-04 | Corrected: the message about unreadable settings names `--engine` too |
| R-06 | Corrected in part: a test guards that `merges.txt` is recorded. No test: the single line of a Basalt model path, and two of the three messages after a failed first `deploy` |
| R-07 | Corrected in part: `SOURCES.md`. Not changed: a waiting loop in a test without a limit |
| R-01 | Not changed: the folder of the key is closed to others before a download starts |
| R-05 | Not changed. That `LOCATION` can take two lines goes to T-0010 |

Corrected in 5b98be7. Seen red: Chinese text and `merges.txt`, and a file name that is not UTF-8, each with its correction alone
missing. Affected tests on that code, Windows, one process: 60 passed in 932 s, exit 0 (`test_parse`, `test_cli`,
`test_right_deployment`, `test_key`, `test_deployment`, `test_v010`, `test_own_processes`).

**End to end**, 8bcbac4. Surface: the CLI, installed from the built wheel on Windows, over SSH against throw-away local containers
(Ubuntu 24.04) with stand-in engines, a real Caddy and real files. Eight scenarios passed:

- llama.cpp, vLLM and Basalt, each: `preflight`, `deploy` from a repository, `status`, `verify`, `key`, `switch`, `restart`, `stop`
  twice, `restart` again with the same key; 200 with the key, 401 without; the ports closed after `stop`.
- A Deployment of v0.1.0 with each engine: `status`, `verify`, `key`, `restart`, `stop`; the key is the same and the new facts are
  recorded at the `restart`.
- Both kinds on one Remote Host: the refusals 2 to 5, leftover services, and unreadable settings with the way back; the suggested
  commands pasted as printed into PowerShell and cmd.exe.
- Ctrl+C during a first `deploy`: no message suggested `risu stop`, and the suggested `status` could be pasted.

The scenario with both kinds failed in its first run, because the check itself pasted the same `stop` twice and the second one was
rightly refused. It pasted that command once, into PowerShell, in the second run. No product code was changed in between.

After 5b98be7 the vLLM scenario and the three upgrades from v0.1.0 were run again with a wheel built from it: 4 passed. The other
four were not repeated; that commit changes for them one message, comments and how JSON is written.

Not covered end to end: real engines and GPUs, a real Remote Host, ARM64, and an Operator on macOS or Linux.

### 2026-12-24 — review committee, round 1

On d85f771: two members agree, Codex agrees after changes (four items). Decided by the master under the user's advance acceptance of
2026-12-22; the user has not reviewed it. Only text changes; `src` and `tests` stay as they are in 5b98be7, so no test was repeated.

| Item | Disposition |
|---|---|
| `key` when the settings cannot be checked | The security report was too broad and is corrected; known limit added. Approved design, no one new can get the key |
| What a refused command can leave | The folder `/workspace/risu` is named too |
| A failed `deploy` without saved settings | The statement here and N-1 in the security report hold only after the old services began to be stopped |
| `stop` without `--engine` when one kind cannot be told | Known limit added; raised by two members |
| `grep` that ends with 2 is not taken for "cannot be told" | Not changed: decided and written down in T-0008, because the other way `stop` would fail on normal hosts |

Codex looked at these changes in d4e3e3f and agrees, so all three members agree.

### 2026-12-24 — final gate

Released by the master for d4e3e3f6d858a537e344d7520822cbeaa3bac6c7, clean tree before and after, containing `main` at 27f1ed4. The
two parts ran one after the other instead of at the same time, decided by the master because the computer had little free memory;
the commands are unchanged. Each ran once.

| Platform | Command | Exit | Result |
|---|---|---|---|
| Ubuntu 24.04 in WSL, Python 3.14.2 | `uv run pytest -n 4 --cov=risu --cov-report=term-missing` | 0 | 247 passed in 430.38s (0:07:10) |
| Windows, Python 3.14.11 | `uv run pytest -n 2 tests/test_cli.py tests/test_core.py tests/test_parse.py tests/test_remote_text.py tests/test_terminal.py` | 0 | 155 passed in 45.95s |

No warnings, nothing skipped. The test that pastes the commands of messages is among the 247 on Linux, where it pastes into sh, and
among the 155 on Windows, where it pastes into PowerShell and cmd.exe.

| File | Statements | Missed | Coverage | Missed lines |
|---|---|---|---|---|
| `cli.py` | 289 | 11 | 96 % | 60-61, 157, 165, 249, 261, 290, 327, 445, 462, 470 |
| `deploy.py` | 182 | 10 | 95 % | 88, 116, 118, 124, 133, 149, 151, 153, 182, 370 |
| `preflight.py` | 40 | 0 | 100 % | |
| `terminal.py` | 53 | 0 | 100 % | |
| `transport.py` | 87 | 2 | 98 % | 107, 168 |
| Total | 651 | 23 | 96 % | |

Of the missed lines only 157 and 165 of `cli.py` are from this ticket. They run only on Windows, where the pasting test needs both; the
numbers are from Linux. The files in `src/risu/remote/`, where most of this ticket is, run on the Remote Host and have no number: the
coverage report table of stage 5, with the rows added by the corrections, stands for them. The criteria are ticked as verified with
stand-ins for the engines; the master records the checks on real hosts.

After the gate only this ticket's text was changed: the results above, the ticks, row 3 of the table, one known limit and the last
answer of the committee.

READY TO MERGE at d4e3e3f6d858a537e344d7520822cbeaa3bac6c7

### 2026-12-24 — merged

Checked on two rented machines with an RTX 5090 (Ubuntu 22.04) with the product of 5b98be7, which is the product on `main`: Basalt v0.10.0, llama.cpp
b12864 and vLLM 0.24.0, each with a Gemma 4 model. Basalt and vLLM began as Deployments of v0.1.0 from PyPI. Seen: every command
refused on an empty host, with nothing changed (Basalt, vLLM); `status` and `key` while a first model loads (llama.cpp); a settings file with a byte order
mark (llama.cpp, vLLM); and with each engine the saved size and time against the files, half a settings file, and settings moved away while the services
run, with the `deploy` that then replaces them and keeps the key. llama.cpp next to a Deployment of Basalt: refused while Basalt runs, and `--engine` asked for. vLLM with a folder that has a file
name that is not UTF-8. 257 checks passed. Two counted as failed because of the check itself: it built a model folder from links, which RISU refuses, and it
took the folder `tmp` for a leftover. The first was repeated with real files and passed; the second was looked at on the host.

Merged into the local `main` at 1392c7b with `--no-ff`; not pushed. The user authorised local merges for T-0001 to T-0009 on the condition of a
review against the global context and a committee of several models. All three members agreed, one after corrections of the text. The code and tests on `main` equal the
gated commit d4e3e3f, so the suite was not run again.
