---
id: T-0014
title: "Start and check, `restart` and the first `deploy`: llama.cpp and vLLM"
epic: 0001-trustworthy-deployments
status: done
blocked_by: [T-0003, T-0008, T-0012]
---

## Context

Both commands start services and then have to prove that the right model answers.

Terms and criteria: [spec](../../.proj.specs/0001-trustworthy-deployments/spec.en.md),
[matrix](../../.proj.specs/0001-trustworthy-deployments/traceability.md).

## Deliverable

A first `deploy` and a `restart` exit 0 only when all four checks pass. A failed first `deploy` leaves no
service. A failed `restart` stops everything it started and gives the reason. An open Gateway is closed
down.

## Acceptance criteria

Brackets name the part of a criterion that this ticket delivers; other tickets deliver the rest.

- [ ] AC-01
- [ ] AC-14
- [ ] AC-19 (`restart` and first `deploy`)
- [ ] AC-20
- [ ] AC-21 (`restart` and first `deploy`)
- [ ] AC-23 (settings cannot be saved, first `deploy`)
- [ ] AC-30 (`restart` and first `deploy`)
- [ ] AC-41
- [ ] AC-59 (`restart`)
- [ ] A healthy v0.1.0 Deployment of each Inference Engine keeps working.

Matrix rows (counted from the top of each section, header excluded): section 1: 1, 3, 18, 39, 40, 41, 42,
43, 44; section 2: 1, 6, 10, 11; section 3: 13; section 5: 6; section 7: 7.

### Settled in this ticket

These fill gaps of the spec.

- A Gateway that does not listen within 20 seconds of its start has failed.
- "Checked and validated before a service is stopped" holds for `restart` as AC-59 says.
- The time that a health answer takes counts towards the load limit. The stand-in gains a state "still
  loading".
- T-0009 already makes a `deploy` without saved settings end a running engine of its family first. The rest of AC-41 is
  delivered here.
- T-0008 already ends old services by force after the grace period and waits until they are gone; AC-30 for these commands is
  verified here.
- When a check fails after the Gateway was started, also because another program appeared on a port, the Gateway is stopped
  too.
- Whether an Inference Engine or a Gateway ran before a `restart` is told from the processes of the Remote Host, not only from
  the process records, so that a service without a usable record counts too.
- When an old service does not end, `restart` and the first `deploy` start nothing, not even when a second attempt to end it
  succeeds (AC-30).

### Approved differences from the spec

Where they differ from the spec, these apply.

- **D4** The tests of a failing Gateway validation (AC-11, AC-59) may replace Caddy. All other tests keep
  the real one, except those the spec already lists.

## 給使用者（zh-TW）

**這張票做什麼：** 讓 llama.cpp 和 vLLM 的 `restart` 與首次 `deploy` 通過四項檢查才算成功。

**做完之後：** 指定的模型真的載入、能回答，而且 Gateway 會檢查 Key，才會回報成功；首次部署失敗不會留下服務。

**和 spec 不同、你已同意的地方：**

- 測試「Gateway 組態檔驗證失敗」時，可以用替身取代 Caddy。

## Comments

### 2026-12-22 — breakdown approved

The user approved the breakdown of the epic into 28 tickets and the differences D1 to D6 in the master
session, after two rounds of review by an independent challenger and Codex. The corrections of the second
round were applied without a third review.

### 2026-12-23 — additions after T-0001

Decided by the master under the user's advance acceptance of 2026-12-22, from the reviews of T-0001: the
last item under "Settled in this ticket". No criterion and no dependency changed.

### 2026-12-23 — additions after T-0006 and the plans of T-0007 and T-0009

Decided by the master under the user's advance acceptance of 2026-12-22: the last item under "Settled in this ticket". No
criterion and no dependency changed.

### 2026-12-24 — additions after T-0007 and the plan of T-0008

Decided by the master under the user's advance acceptance of 2026-12-22: the last 2 items under "Settled in this ticket". No
criterion and no dependency changed.

### 2026-12-24 — additions after T-0008

Decided by the master under the user's advance acceptance of 2026-12-22: the last 2 items under "Settled in this ticket". No
criterion and no dependency changed.

### 2026-12-24 — plan and test plan table approved

Decided by the master under the user's advance acceptance of 2026-12-24, after a check by an independent challenger
("approve after changes"); the changes are included. Scope and criteria do not change. No code is written before T-0010,
T-0012, T-0011 and T-0013 are merged and the plan has been compared with `main` again. The plan was written from reading the
code at d239a5a; nothing was run.

**Order of the steps.** Until step 8 no service of a saved Deployment is stopped, except after an open Gateway.

| # | Step | `restart` | first `deploy` |
|---|---|---|---|
| 1 | Refusals of AC-67 | yes | yes |
| 2 | Look for an open Gateway; if found, stop everything, then record the operation | yes | no, there is no Deployment of its own |
| 3 | Key file usable | yes | if it exists |
| 4 | Saved model and executable intact (comparison of T-0010) | yes | – |
| 5 | Record the operation | yes | yes |
| 6 | Stop leftover services (AC-41) | – | yes |
| 7 | Install tools, download | – | yes |
| 8 | Executable runs and lists a GPU (vLLM: accepts the options), new Gateway configuration validated beside the current one | saved executable only | yes |
| 9 | Stop the old services | yes | yes |
| 10 | Start the Inference Engine, wait until it has loaded | yes | yes |
| 11 | Process and model check | yes | yes |
| 12 | Reply check at the Inference Engine's own port | a failure is remembered | yes |
| 13 | Start the Gateway, 20 seconds at most | yes | yes |
| 14 | Process check of both ports, key check | yes | yes |
| 15 | Save the settings | only if step 12 passed | yes |

`deploy` on an existing Deployment and `switch` use steps 10 to 14 too. After a failure they keep today's way back until T-0016
and T-0018.

**End states.** The first error always decides the message, also when stopping fails afterwards.

| Case | End state | Next step named |
|---|---|---|
| Open Gateway, before or after the change | all stopped, exit 1, the reason first | `risu restart`; first `deploy`: the same command again |
| Any other failure from step 9 on, everything stopped | all stopped, exit 1 | the same |
| Failure, and a service could not be ended | exit 1, says that services may still run and names them | `risu stop` |
| An old service ended only at the second attempt | all stopped, exit 1 | `risu restart` |
| `restart`, only the reply check fails | services kept, exit 1, warning | `risu verify` |
| `restart`, settings cannot be written | services kept, exit 0, warning that the earlier record is still there | – |
| First `deploy`, settings cannot be written | all stopped, exit 1 | the same command again |

**Decisions.**

1. A first `deploy` that finds leftover services with an open Gateway stops them (AC-41) and goes on.
2. A `restart` whose reply check fails does not write the saved settings.
3. A `restart` that passes all four checks but cannot write the settings exits 0 with a warning (AC-59).
4. `restart` uses the saved executable. One that `prepare` installed later is used by the next `switch` to other settings; a
   `switch` with equal settings does not restart.
5. Whether services ran before is told from the processes. The sentence that old services are being stopped appears only then.
6. After a failure the old services are asked to end once more; nothing is started, whatever the result.
7. From T-0007: a Gateway that was started is stopped after any later failure, also when a foreign process appeared (V-05).
   Messages in the middle of an operation do not name `risu stop`, because the command itself stops the services (P-11).

**Known limits.**

- If the Gateway does not answer the look of step 2, it cannot be said whether it checks keys; `restart` goes on, up to 30 seconds
  later, and checks again after the start.
- After a first `deploy` has stopped leftover services, any failure leaves the Remote Host without a service.
- The health request that is under way when the load limit ends can take about 5 seconds more.
- A model file replaced between step 4 and step 9 is not noticed.
- `restart` refuses an unusable key file until T-0020.
- When `deploy` on an existing Deployment or `switch` returns to the earlier state, step 2 and AC-19 do not apply until T-0016 and
  T-0018.
- How vLLM answers while it loads has not been observed yet; the code waits for 200 on `/health` only.

**Test plan table.** 3 new containers with llama.cpp in `tests/test_start_and_check.py`: A (first `deploy`), B (`restart`), C (starts
from a v0.1.0 Deployment). vLLM is covered by existing tests, because only its internal key and its supervisor differ.
`tests/ssh_host/` does not change. "All stopped": no engine and no Gateway process, nobody listens on either port. Rows 2, 4, 10
and 11 also assert that the output holds no key.

| # | Criterion (matrix) | Seam | Test | Expected result | Must turn it red |
|---|---|---|---|---|---|
| 1 | AC-14, AC-21 (1: 3; 2: 10) | CLI, A | `--repo`; the engine accepts connections and never answers | exit 1 within the shortened limit, all stopped, no settings, key file and model kept | the time of an answer does not count; the engine is left |
| 2 | AC-01, AC-14 (2: 1, 6) | CLI, A | the same command twice: no answer to the model list; an empty reply that is held first | exit 1, the check is named; no second download; while the reply is held nobody listens on the Gateway port | Gateway started first; no answer passes; model fetched again |
| 3 | AC-23 (5: 6) | CLI, A | the settings cannot be written | exit 1, all stopped | services kept; exit 0 |
| 4 | AC-19, 20 seconds for the Gateway | CLI, A, Caddy replaced | the new Gateway is open; another time it never listens | all stopped; the first names the missing key check, the second fails after about 20 seconds | reported as a timeout; the Gateway stays; no limit |
| 5 | AC-01, AC-14 (1: 1; 2: 11) | CLI, A | another model; the engine answers 503 first, then is ready | exit 0, the new model is loaded | 503 is a failure; the model of the failed run is used |
| 6 | AC-41, AC-30 (1: 18; 7: 7) | CLI and script, A | services without settings and records; the download is held. Another time an old process outlives force | all stopped during the download and said so, then exit 0; the other time exit 1, the process named, no download, no start | stopped after the download; services found by records only; goes on although one is left |
| 7 | AC-59 (1: 39; 3: 13) | CLI, B | running without records: model file replaced; the saved executable lists no GPU. Stopped: executable gone while another one exists | exit 1, process ids unchanged; `stop` then `switch`; for the executable `prepare` then `switch`, without `stop` | checked after the stop; another executable used; records decide whether a service runs |
| 8 | AC-59, D4 | CLI, B, Caddy replaced | the Gateway configuration is not valid | exit 1, process ids unchanged | stopped before the validation |
| 9 | AC-59, AC-20 (1: 40, 42, 43) | CLI, B | only the Gateway runs and another model is saved; then an empty reply | exit 0 with the saved model; exit 1, services kept, warning | the model that ran before is loaded; services stopped |
| 10 | v0.1.0 (1: 40), AC-20 (1: 41) | CLI, C | `restart` as the first command after v0.1.0; then the model list answers 500 | exit 0, key unchanged; exit 1, all stopped, the engine started once, settings and key unchanged | a missing fact counts as not intact; the old services come back; a second try |
| 11 | AC-19, AC-30 (1: 44; 7: 7) | CLI, C, Caddy and `bash` replaced | the running Gateway becomes open while the key file is unusable; another time an old engine outlives force in the first attempt only | all stopped, no new engine, the open Gateway is the reason, `risu restart` named; the other time exit 1 and nothing started | the key file is checked first; started again after the stop; the second attempt leads to a start |
| 12 | AC-20, vLLM | CLI, existing `test_own_processes.py` | the engine ends while it loads | all stopped; the test no longer expects the Gateway to come back | the Gateway comes back |
| 13 | AC-01, v0.1.0 | CLI, existing `test_deployment.py` and `test_v010.py`, each Inference Engine | first deployment; the commands on a v0.1.0 Deployment | as before; the order of the progress lines may change | the reply check of vLLM uses the wrong key |

Not covered: the warning when `restart` cannot write the settings; the message about a port on a host where each look is very slow
(the time limit of that call is raised); an open Gateway on a full disk (it is stopped before the record is written).

### 2026-12-24 — additions to the plan

Decided by the master under the user's advance acceptance of 2026-12-24. Scope and criteria do not change.

- Step 3 of a first `deploy` also checks what costs no time: the path given with `--model-path` exists and has the right format,
  and name and context are valid. If not, it exits 1 and changes nothing, so leftover services go on. Row 6 of the test plan gains
  this case (a path that does not exist); a stop before the check must turn it red.
- The refusal of `restart` gets its own sentences in the CLI and takes the Inference Engine from the saved settings, so that the
  printed `switch` command names it.
- Observed by the master on a real host with vLLM 0.24.0: the model list gives the saved path unchanged and the API model name;
  there is no `/props`; the listener is the child of the supervisor and its arguments show context and parallel slots;
  `reasoning_effort: "none"` works; a restart took about 57 seconds. The answers while loading were not observed.

### 2026-12-24 — plan adjusted to the plans of the other tickets

Decided by the master under the user's advance acceptance of 2026-12-24, after an independent challenger had compared the plans of
T-0010 to T-0019. Scope and criteria do not change. Where this entry differs from the ones above, it applies.

- **Record of the operation.** Only the refusals of AC-67 leave no record. Steps 2 to 5 are now: 2 look for an open Gateway (if
  found, stop everything, then record; if it cannot be told, record, then exit 1 with the services untouched); 3 record the
  operation; 4 key file and, for a first `deploy`, the inputs that cost no time; 5 saved model intact, saved executable there and
  able to run. The state before is read once, before anything is stopped. `deploy` and `switch` record before the check of the key
  file too. A first `deploy` that ends at step 4 leaves a `run` folder with only lock files, which is not a Deployment.
- **Refusal at step 5.** The Remote Host reports the saved settings first, so that the CLI knows the Inference Engine. The commands
  come from the function of T-0010; `restart` adds its first sentence, which says that no service was stopped or started. An
  executable that cannot run counts as missing (withdrawn on 2026-12-27, see below). One that lists no GPU does not: that is reported by itself at step 8, because
  `risu prepare` does not help there.
- **After a failure** the earlier Gateway configuration is not put back, because every start writes it again.
- Step 11 makes the process check for the port of the Inference Engine only.
- **Known limit added:** until T-0016, when a `deploy` with equal settings meets a busy Inference Engine, the Gateway opens only
  after the reply check, up to 300 seconds later.
- **Tests.** 2 new containers instead of 3: A (first `deploy`) and B (`restart`), which starts from a v0.1.0 Deployment and runs
  row 10 first, then rows 7, 8, 9 and 11. Row 7 also expects `--engine` in the printed commands and a record of the failed
  operation. The open Gateway uses the helper of T-0012.

### 2026-12-26 — plan compared with `main` before writing code

Compared with `main` at 21f1fd0, which contains T-0010, T-0012 and T-0011, by reading only; nothing was run. T-0013 (a778dd5) is
complete but not merged. It does not touch `manager.py`, `deploy_student_llama.sh` or the shared Bash files, so only the CLI, the
stand-ins and the tests are compared again after its merge. **The goal, the scope, every criterion and the breakdown stand.** The
proposals below wait for the master's judgement.

**Already there and used as it is:** the comparison for *intact* and the refusal (T-0010); a `deploy` with equal settings that starts
from the saved path, executable and arguments, whose condition `restart` joins; the check of the saved executable before a stop; the four
checks with their reports, the state "loading" with 503 and the helper that puts another Gateway in place (T-0012). The time a health
answer takes already counts towards the limit (AC-21).

**Adjustments proposed.**

1. The CLI, not the script, names the next step after a failed `restart`, with the connection options, by the rule `verify` has since
   T-0013: both services stopped, `risu restart`; only the reply check failed and both listen, `risu verify`; everything else,
   `risu status`. The Remote Host reports the state of both services in the existing format. So a failure after which a service is left names
   `risu status` instead of `risu stop`: it says what is left and what to do.
2. The look for an open Gateway stops the services itself before the operation is recorded.
3. The refusal of step 5 is made at the same place as that of `deploy` and ends with the same sentence; the entry of 2026-12-24 asked for
   another one.
4. An executable that cannot be run is reported as missing (withdrawn on 2026-12-27, see below). One that lists no GPU, or lacks an
   argument, keeps its own message.
5. A refusal in `settings.sh` because the state cannot be told leaves no record: the operation has not begun. From step 2 on it does.
6. Caddy is still unpacked at every operation. If that fails, it fails before a service is stopped, and a download that fills the disk
   gives back enough space for it. New: a partly unpacked file is removed, so that it does not hold the last free space.

**Files that are deleted or replaced by new code or at a new place.** Models, the key file and the saved settings are never deleted.

| Action | Path below `/workspace/student-llm` | If it is a link or a folder |
|---|---|---|
| delete, new | `bin/caddy-<major>.<minor>.new` after a failure | only the link is deleted |
| delete, existing function, two more places that call it | the process records in `run/`, `secrets/engine-api-key.txt` | only the link is deleted; a folder stays, and the message says that services may still run |
| replace, as before | `caddy/Caddyfile`, `config.json` | the link is replaced, not its target |

**Every place that will report a result** was followed to the source of its values: fixed words, states, ports, process ids and HTTP
status codes, or values that existing functions already hide a key in. There is no new outside value.

**Known limits added.** After an open Gateway was stopped, `risu restart` can still refuse, because of the key file (until T-0020) or
because the saved files are not intact; for the saved files it then names the next step, for the key file it does not (corrected on
2026-12-27). A process record that is a folder makes a complete stop look incomplete.

**Tests.** Row 11 uses the helper of T-0012 for the running Gateway. Rows 4 and 8 replace the Caddy archive. The stand-in only
gains "accepts and does not answer". Rows 7, 10 and 11 also check the printed command. `test_honest_status.py` changes what it expects
after a failed `restart`: all stopped instead of the earlier state. Not covered in addition: the removal of the partly unpacked file.

**Three parts**, each committed on its own:

| Part | Content | Rows |
|---|---|---|
| 1 | the new order of start and checks; first `deploy` with its input checks and leftover services | 1, 2, 3, 5, 6, 13 |
| 2 | `restart`: record, refusal, everything stopped after a failure, text and next step in the CLI | 7, 8, 9, 10, 12 |
| 3 | open Gateway before and after the change; an old service that ends only at the second attempt; the partly unpacked file | 4, 11 |

### 2026-12-26 — adjustments approved

Decided by the master under the user's advance acceptance of 2026-12-24: all six adjustments of the entry above, with two additions.

- Row 11 also covers an open Gateway whose Deployment cannot be stopped completely: exit 1, the operation is recorded as failed with the
  state before the stop, and `risu status` is named. A missing record must turn it red.
- The removal of a partly unpacked Caddy concerns only the file that this run created; if its name is a link, only the link is deleted.

No code is written before T-0013 is merged and the CLI, the stand-ins and the tests have been compared with it.

### 2026-12-26 — compared again after T-0013

`main` at e725c44 is merged into this branch. Product and tests of T-0013 on `main` equal the commit that had been read (a778dd5), so the
plan stands. Two details of the next step after a failed `restart`: as in `verify`, `risu restart` is named only if no foreign process was
reported (corrected on 2026-12-27: one that takes a port after the old services were stopped is named in the error, or by the next `restart`,
which refuses and changes nothing); and because the CLI is shared, a failed `restart` of Basalt names `risu status` until T-0015 reports the services.

### 2026-12-26 — part 1 written

The master allowed code to be written. Rows 1, 2, 3, 5, 6 and 13: the engine's process, model and reply checks pass before the Gateway
starts; a first `deploy` checks its inputs, then stops leftover services before it installs or downloads anything.

- Seen red first because the behaviour was missing: the Gateway port closed while the reply is awaited; leftover services stopped before the
  download; a mistyped path leaves them running. The other cases of these rows passed at once, because `main` already behaved so; each was seen
  red with the guarded point broken on purpose, and the file was restored to the same SHA-256.
- Linux (WSL): the affected files pass. Nine of them (56 tests) ran before a progress line was moved, the new test, `test_deployment.py`,
  `test_v010.py`, `test_cli.py` and `test_limits.py` with the final content.
- Existing tests that changed: `test_deployment.py`, because the line about checked keys is no longer true when the reply is asked for; two
  in `test_cli.py`, because the model path is now checked before the executable.
- Not tested: an invalid name or context on the Remote Host, which the CLI passes on unchecked, leaves the services alone.

### 2026-12-27 — part 2 written

Rows 7, 8, 9, 10 and 12: `restart` starts from the saved settings and confirms them before it stops a service; after a failure everything is
stopped and nothing is started again; if only the reply check fails, the services keep running. The CLI names the next step.

- Seen red first because the behaviour was missing: a replaced model file refused; a saved executable that cannot run; everything stopped
  after a failure; services kept after an empty reply; the refusal and the next step in the CLI. The other cases passed at once; each was
  seen red with the guarded point broken on purpose, and the file was restored to the same SHA-256.
- The state before the operation reaches `manager.py` as an environment variable, not as an argument, so the command line of `restart` is
  unchanged for whatever recognises a running operation by it.
- Existing tests that changed: `test_own_processes.py` and `test_honest_status.py`, because a failed `restart` no longer returns to the
  earlier services; `test_parse.py`, because a failed `restart` now names a next step; `test_different_settings.py`, which used `restart`
  twice to start a Deployment whose model file had been replaced: `restart` refuses that now, so it uses `switch`.
- Not tested: the sentences for services that could not all be stopped after a failed `restart` or first `deploy` (part 3 covers `restart`);
  a vLLM executable that cannot run; settings that cannot be written after all checks passed, which was seen red and green once with a
  temporary assertion.
- Linux (WSL): `test_start_and_check.py`, `test_parse.py`, `test_cli.py` (69 passed), `test_own_processes.py`, `test_honest_status.py`
  (16 passed), `test_key.py`, `test_one_operation.py`, `test_v010.py`, `test_shortened_limits.py` and `test_different_settings.py`
  (30 passed, 1 failed). After the change to `test_different_settings.py` that file passes (2 passed); nothing else was changed after the
  earlier runs.

### 2026-12-27 — part 3 written

Rows 4 and 11, and the cleanup of a partly unpacked Caddy. `restart` looks for an open Gateway of its own Deployment before any other
change, stops all services if it finds one, and records the operation with the state read before the stop. A Gateway that has just been
started and does not refuse a request without a key fails at once, in every command that starts one.

- Seen red first because the behaviour was missing: the open Gateway named as the reason after the start and before the change; the sentence
  for services that could not all be stopped. The time limit of 20 seconds and the old engine that ends only at the second attempt passed at
  once; each was seen red with the guarded point broken on purpose, and the file was restored to the same SHA-256. So was the record of the
  operation in both cases of row 11.
- The removal of the partly unpacked file has no permanent test. It was checked with a temporary one: a failed
  rename, a version check that does not end within 20 seconds, a name that is a link (only the link is deleted), and an archive without a usable
  `caddy` while a file of that name is left from before (it stays).
- A fresh read-only reviewer read this part before the tests ran: nothing high or medium, 5 low. Decided by the master under the user's
  advance acceptance of 2026-12-24. Corrected: a Gateway that does not answer does not stop `restart` (new case); the test now proves that an
  open Gateway fails before the 20 seconds are over; the hint after those 20 seconds names only the address and port, because a wrong host or
  route now gives another reason; a repeated expression and the name of the second test. Not changed: the action `open-gateway` ends with 3
  when it finds one, which the script does not tell apart from other failures yet; T-0016 uses the same number.
- `restore_state` lost a branch for a Deployment without settings that no caller reaches any more.
- Unchanged: a refused command can leave the new Gateway configuration next to the one in use, as before this ticket. The next `deploy`, `switch`
  or `restart` overwrites it; no service reads it.

**Notes the master asked for**

- `require_free` waits up to 300 seconds instead of 60. It looks at the port up to 21 times with half a second in between. On a host where
  each look is slow, 60 seconds ended the call first, and the message then named neither the port nor the program that holds it.
- During the start the reply is asked for at the port of the engine; through the Gateway there is only the key check. It finds a Gateway that
  does not reach the engine or passes the wrong key on (the model list with the valid key is not 200), one that does not refuse a missing or a
  fixed wrong key for the model list and the chat route, or the valid key with one more character for the model list, and one that opens `/`,
  `/health`, `/slots`, `/props` or `/metrics`. The look before `restart` sends only the four requests with a missing or fixed wrong key. It does not find an error that concerns only a
  chat request with a valid key: its forwarding, size limit, time limit or streaming. `risu verify` sends that request through the Gateway.
- If a first `deploy` cannot tell whether services are left, it announces that it stops leftover services first
  and that there is no service until the deployment is complete. If that fails, the lines after it apply: which process could not be read, that
  services may still be running, and `risu status`. The first line says what the command sets out to do, not what it has found; this also holds
  if a service cannot be stopped. It is reached only if the answer changes between two looks, because `deploy` refuses earlier when it cannot
  tell.
- `RISU_EARLIER` cannot be set by an option: the CLI passes a fixed set of names, and the script sets the variable anew for every `restart`,
  whatever the environment of the Remote Host holds. Only `restart` reads it.
- When the saved executable is there but cannot run, a `deploy` with equal settings keeps the message of T-0010; the master evaluates in
  T-0016 whether it should match `restart`. (Settled on 2026-12-27, see below: both give the same message.)
- Linux (WSL), one content for all: 15 affected test files, 151 passed, no failure. The clock of the test machine was checked before each group.


### 2026-12-27 — stages 6 and 7: review and security review

Surface: f835c8e to cca8a32. Four fresh read-only contexts (requirements; standards and simplicity; old against new behaviour and practical
use; security), one more that verified every candidate, then two challengers of the proposed dispositions. Nobody ran anything. Nothing high; 1
medium. Decided by the master under the user's advance acceptance of 2026-12-24; the user has not reviewed them.

| # | Finding (severity after verification) | Decision |
|---|---|---|
| R1 | After the old services were stopped another program takes a port; the failed `restart` still names `risu restart` (low) | Not changed: that command names the program, refuses and changes nothing |
| R2 | The reply and another check fail, and no service can be stopped: `risu verify` is named (low) | Not changed: hardly reachable, and `verify` names the other check |
| R3, R4, R6 | A saved executable that is there but cannot run: the printed steps could end without a service, the reason was not shown, "nothing was changed on the host" was not exact (medium) | Corrected: the special refusal is removed. `restart` ends before it stops a service, with the reason, `risu prepare` and, if that does not help, `risu switch`. This withdraws the decisions of 2026-12-24 and 2026-12-26 that counted it as missing; *Intact* in the spec only asks that it exists |
| R5 | An executable whose `--help` does not end is reported by its time limit (none) | Not changed: it ends before a service is stopped |
| R7 | `restart` no longer looks at a saved draft model, an mmproj file and extra arguments before it stops the services (none with the CLI) | Known limit, below |
| R8 | A failed audit of Nginx after the start ends `restart` (none with the CLI, which always uses Caddy) | Behaviour as decided in T-0012; the sentence in `SOURCES.md` corrected |
| R9 | "No service is started any more" was printed after `switch` had brought the earlier model back (low) | Corrected: the sentence only says that the end of the old services could not be confirmed |
| R10 | "The old service is not stopped yet" after leftover services had been stopped (low) | Corrected |
| R11 | `risu status` was announced as giving the reason, which it does not have (low) | Corrected: "see the present state" |
| R12 | A failed first `deploy` asked for another model and for the same command (low) | Corrected |
| R13 | A start report that cannot be written hides the reason of the failure (low, also on `main`) | Not changed: an earlier step fails first when the disk is full |
| R14 | A failed first `deploy` keeps the Gateway configuration (none) | Not changed: readable by root only, next to the key file that AC-14 keeps |
| R15 | `restart` does not say that the look before the change got no answer (low) | Known limit of 2026-12-24; the check after the start decides |
| R16 | An empty model file without a recorded size counts as intact (low) | Known limit, below; the spec allows it |
| R17 | Order of the start (low) | The order comes from the spec; assumption below |
| R18 | Cleaning up can be interrupted when the script is run by hand (none with the CLI) | Not changed |
| R19 | Whether services run was asked twice (low) | Corrected, with an assertion for a Deployment of which only the Gateway runs |
| R20 | A condition that is hard to read (low) | Corrected |
| R21 | Similar lines at two places (low) | Not changed: one function would need more parameters |
| R22 | Comments and sentences in `SOURCES.md` and in this ticket that were not exact (low) | Corrected |
| R23 | Two terms that differ from the glossary (low) | Corrected |
| R24 | Tests: a paused process without `finally`, a first line that did not fit, repeated helpers, tolerances (low) | The first two corrected; the rest not changed |
| R25 | Tests missing: an open Gateway found only after `restart` had started it; three assertions that the output holds no key (low) | Added. A program that appears on a port after the Gateway was started, `restart` as the first command on v0.1.0 with vLLM, and the refusals of `restart` with vLLM: in the coverage table |
| N1 | Found by a challenger: when the Inference Engine ends by itself, only the path of a log on the host was given, and the CLI cannot show it (medium) | Corrected: the last lines that this start wrote to the log are shown, with keys hidden |

**Known limits, added.** `restart` does not look at a saved draft model, an mmproj file or extra arguments before it stops the services; if one
of them is the cause, use `risu switch`. The options for them do not exist in the CLI. An empty model file of a Deployment of v0.1.0 counts as
intact, because no size was recorded. RISU assumes that the Remote Host has no other users who are not trusted.

**For other tickets**: T-0018 (a `switch` that needs a token of the download site, printed after `stop`), T-0020 (an open Gateway together with an
unusable key file), T-0021 (an environment for downloads that was only partly created; not confirmed).

- **Security review**: [security-T-0014.md](../../.proj.specs/0001-trustworthy-deployments/review/security-T-0014.md).

### 2026-12-27 — corrections after the reviews written

- **Saved executable that cannot run.** `restart` and a `deploy` that would start the Inference Engine end before they stop a service,
  with the reason, `risu prepare` and, if that does not help, `risu switch`; for vLLM both commands carry `--engine vllm`, because `switch` takes
  llama.cpp without it.
- **Inference Engine that ends by itself.** Before the error, standard error shows up to 20 of the last lines that this start wrote to the
  log. Terminal sequences and control characters are removed first, then the API key, the internal key of vLLM and the token are hidden, and
  only then a line is cut at 300 characters. A line that is not complete at the place where reading begins is left out, and a line in which a
  key can no longer be recognised after the first step is hidden as a whole. No line can be taken for a report to the CLI. Keys are hidden as they are in the key
  file. The Gateway shows no log.
- `shown()` hides longer values first, so that a very short key does not split a longer one. This applies to every message.
- Seen red first because the behaviour was missing: the log of llama.cpp and of vLLM, the message for an executable that cannot run (its
  `--help` fails; the program it names is not there), the corrected sentences. Passed at once and seen red with the guarded point broken on
  purpose: hiding at all, hiding before cutting, the incomplete first line, the line hidden as a whole, the state given to the check of the
  saved files, an open Gateway found only after `restart` had started it. Each file was restored to the same SHA-256.
- The stand-ins of llama.cpp and vLLM can now write a text to their output and end; Basalt's could already.
- Not tested: a log that cannot be read (the error stays as it was), a first `deploy` whose engine ends by itself, and a log that still grows while
  it is read.
- Linux (WSL): `test_start_and_check.py`, `test_parse.py`, `test_cli.py` (69 passed), `test_own_processes.py`, `test_honest_status.py` (16 passed),
  `test_different_settings.py`, `test_v010.py`, `test_shortened_limits.py` (11 passed), `test_key.py`, `test_secrets.py` (20 passed). After
  that the log is read to its end instead of up to a limit, and a comment was corrected; `test_start_and_check.py` and the vLLM test of
  `test_own_processes.py` that shows the log ran again on the final content (3 passed).

### 2026-12-27 — second review of the corrections, and what followed

One fresh read-only reviewer read fb22108 to dcf7291 and ran nothing: nothing high, 1 medium, 6 low. Two of the findings concern the log format of
the Inference Engines; they were compared with the source of llama.cpp b12864 and vLLM v0.24.0. Decided by the master under the user's advance
acceptance of 2026-12-24; the user has not reviewed them.

| # | Finding (severity) | Decision |
|---|---|---|
| V1 | When a process that vLLM started fails, the last 20 lines of the log only refer to a cause above them (medium) | Corrected: up to 3 earlier error lines of this start are shown before them |
| V2 | An Inference Engine that ends after it had loaded, during the checks, showed no log (low) | Corrected |
| V3 | llama.cpp has a line with the last characters of a key (low) | Not changed: it is only written at a log level that RISU does not use |
| V4 | A first `deploy` and a `switch` named `risu switch` as a way out (low) | Corrected: only when the saved settings are used |
| V5 | An executable whose `--help` fails gave no reason, which the entry above claims (low) | Corrected: the last line it wrote is shown |
| V6 | No test needed the step that reads the keys again before the log is shown; one sentence of the security report said too much (low) | Corrected |
| V7 | A missing `vllm` did not name `risu prepare --engine vllm` (low, also on `main`) | Corrected |

- **Earlier error lines** are lines with the name of an exception and its text. The earliest are taken, the same text once, none that is already
  among the last 20 lines. They are hidden and cut like the others. Reading stays limited to the last 64 KiB; a log in the format of vLLM with
  three tracebacks took 13 KB in the test. The size with a real vLLM is seen in the tests on a rented machine.
- The log is shown when the Inference Engine that this start began no longer listens on its port, also while the process that watches vLLM still ends
  what is left. It is not shown for an engine that already ran before.
- **Known limit, added.** A secret in the log that RISU does not know is not hidden.
- Seen red first because the behaviour was missing: the earlier error lines with both Inference Engines; the log of an engine that ends during the
  checks, with both; the sentence without `risu switch`, with both; the reason of llama.cpp for a `--help` that fails.
- Passed at once and seen red with the guarded point broken on purpose: which errors are listed (the same text once, none that is among the last
  lines, at most three, the earliest), comparing before cutting and without spaces at the end, reading the keys again before the log is shown, the
  log shown once, no log while the engine still listens, no reason for a `--help` that ends with 0, no empty parentheses, the sentence for a missing
  `vllm`, the reason of vLLM. Each file was restored to the same SHA-256.
- Not tested: that no log is shown for an engine that ran before the command.
- Linux (WSL), final content: `test_start_and_check.py`, `test_own_processes.py` (9 passed), `test_different_settings.py`, `test_v010.py`,
  `test_remote_script.py`, `test_parse.py` (44 passed). All affected tests with coverage follow on the commit that contains the current `main`.

### 2026-12-27 — review committee, round 1

On 545fda6: `harness-reviewer` agrees; Codex and Gemini agree after changes. The master checked every point against the code and decided under the
user's advance acceptance of 2026-12-24; the user has not reviewed it.

| Point | Decision |
|---|---|
| The log was read to its end, which has no limit while a process still writes to it | Corrected: at most the 64 KiB that the text promised. If more follows, the last line, which can be incomplete, is left out |
| An engine that stops in the middle of a line can leave the beginning of a key at the end of the log | Corrected: that part is hidden from 4 characters on. The first 3 (`sk-`, `hf_`) are a public format |
| A long line of sequences that are never closed took seconds to clean | Corrected: 64 KiB took 3.3 s, now 0.001 s |
| Two sentences of the security report said too much; the name of a temporary file in this ticket | Corrected |
| A Gateway that answers 401 without a key and lets a wrong key pass has no test | In the coverage table |
| An answer whose status arrives and whose content does not counts as no answer | Known limit, below |
| A first `deploy` with leftover services and a token that has a space inside stops them before it refuses the token | Corrected after the confirmation, below |
| `restart` no longer looks for a new, broken index in the folder of a vLLM model whose files did not change | Corrected after the confirmation, below |
| A single carriage return inside a key in the log | Not changed: the Inference Engines do not write one |
| When the load limit ends, only the path of the log is given | Not changed: outside this ticket |

**Known limits, added.** In the look for an open Gateway before the change, an answer whose content does not arrive in time counts as no answer. As
long as that lasts, `status` and `verify` cannot tell either whether this Gateway checks keys, and say so.

- Seen red first: the limit of reading, the beginning of a key at the end, the text after a sequence that is not closed. Hiding only from 5
  characters on, broken on purpose, is red too; the file was restored to the same SHA-256.
- That the last line is left out when more follows: only read; no test can hold the log at that moment.
- Linux (WSL): `test_start_and_check.py`, `test_own_processes.py`, `test_remote_script.py` (18 passed). Before the corrections, on 545fda6: 18 files with
  171 passed. All affected tests run again on the commit with the corrections.

### 2026-12-27 — review committee, confirmation of round 1

On 350912c: Codex confirms the three corrections and asks for three more changes. The master decided to make them, under the user's advance acceptance of
2026-12-24; the user has not reviewed it.

| Point | Decision |
|---|---|
| A very short key that is also the beginning of another secret kept the beginning of that secret at the end of the log from being recognised | Corrected: the end of the last line is looked at before keys are replaced |
| `main` checks the format of the folder of a vLLM model before a `restart` stops the services | Put back, for `restart` and for a `deploy` with equal settings that starts the Inference Engine. `status` does not change |
| A token that has a space or a control character inside | A `deploy` or `switch` that downloads is refused before it connects, so no service is stopped. The check on the Remote Host stays |

- Seen red first: all three. Hiding only from 5 characters on, broken on purpose, is red too; the file was restored to the same SHA-256.
- `test_secrets.py`: the check on the Remote Host is now tested with a token of the Remote Host itself, because the one of the Operator no longer gets there.
- Linux (WSL): `test_secrets.py` with the new test of `test_cli.py` (12 passed); then `test_start_and_check.py`, `test_own_processes.py`, `test_cli.py`,
  `test_parse.py`, `test_remote_script.py`, `test_v010.py`, `test_different_settings.py` (95 passed). All affected tests run again on the commit with
  these corrections.

### 2026-12-27 — review committee, second confirmation

On dc5bc3e: Codex asks for two more changes. The master decided to make them and to add no further rule of this kind, under the user's advance acceptance of
2026-12-24; the user has not reviewed it.

| Point | Decision |
|---|---|
| Two more ways in which a key that was not written to its end could be shown in part | Corrected with one simpler rule instead of the one of the two entries above: a last line without a line break is hidden as a whole when it holds any 4 characters in a row of a secret. Lines that end with a line break are hidden as before |
| A token of the Remote Host itself that has a space or a control character inside stopped leftover services before the first `deploy` refused it | Corrected: refused before a service is stopped. The token is not given to any program for this |

- **Known cost:** if a custom key holds a common word (for example `room`), an unfinished last line with that word is not shown.
- **Known limit:** when a terminal sequence took the beginning of a key and the line ends after only three more of its characters, these three are shown.
- Seen red first: the token of the Remote Host, and each of the two ways on its own.
- Linux (WSL): `test_secrets.py` with the test of the first `deploy` (9 passed); then `test_start_and_check.py`, `test_own_processes.py`, `test_cli.py`,
  `test_remote_script.py`, `test_remote_text.py`, `test_v010.py` (70 passed). All affected tests run again on the commit with these corrections.

### 2026-12-27 — review committee, third confirmation

On b9fc582: Codex confirms how the log is hidden and asks for one more change, which the master decided to make under the user's advance acceptance of
2026-12-24; the user has not reviewed it. The check of the token of the Remote Host before leftover services are stopped now follows the same rule as
the check before the download, for every kind of space and with every locale. The token reaches the check through standard input only.

- Seen red first: a no-break space inside the token.
- The same results with the locales C and C.UTF-8, seen once in a container: 9 tokens, among them one with no-break spaces only around it, which is accepted.
- Linux (WSL): `test_secrets.py` with the test of the first `deploy` (9 passed); then `test_start_and_check.py`, `test_own_processes.py`,
  `test_own_scripts.py`, `test_remote_script.py`, `test_remote_text.py` (27 passed). All affected tests run again on the commit with this correction.

### 2026-12-27 — real Inference Engines on a rented machine

Run and reported by the master on a new rented machine with Ubuntu 22.04 and one RTX 5090, deleted afterwards. The small corrections after
350912c did not run there.

| Inference Engine | Commit, model | Result |
|---|---|---|
| llama.cpp, deployed by v0.1.0, `restart` as the first command of this version | 545fda6, Gemma 4 12B Q8_0 | 58 checks passed. 8 failed because the check script was wrong; after its correction 17 more checks passed, and one did not apply: a Deployment existed, so the refusal was the one for different settings |
| vLLM, first `deploy` | 350912c, Gemma 4 12B FP8-Dynamic | 65 checks passed. One check ended the wrong process and was replaced by the next row |
| vLLM, ended while it loads | 350912c | 6 checks passed: everything stopped, the next step is named, and `restart` works again |
| vLLM, deployed by v0.1.0, `restart` as the first command of this version | 350912c | 12 checks passed; the key stays the same, `status` and `verify` are in order |

- **Covered:** the key stays the same; a model file that changed and an executable that is broken are refused, the services stay, and the reason from standard
  error is shown; a Gateway that does not check keys stops everything; `restart` after a stop; leftover services are stopped before a first `deploy`;
  no key and no `RISU-FACT` in the output.
- **GPU memory taken by another program:** with llama.cpp the last 20 lines of the log hold the reason (`cudaMalloc failed: out of memory`). With vLLM they
  hold only the traceback of the API server; the reason (`ValueError: Free memory on device cuda:0 (4.36/31.36 GiB) …`) is shown only among the
  earlier errors (V1). `restart` works again once the memory is free.
- **Real logs:** no part of the API key, with the default log level of llama.cpp, and no internal key. The log of one failed start of vLLM fits in 64 KiB.
- **Not covered:** a host whose image brings its own `llama-server`, a real vLLM that ends after it had loaded, a full disk.

### 2026-12-27 — review committee, end

All three members agree: `harness-reviewer` on 545fda6, Codex and Gemini on 936a10c. Nothing is left to change.

### 2026-12-27 — stage 5, coverage report table

Measured on Linux at 936a10c, clean tree, one process: 18 files with 175 tests, all passed, 2606 s, exit 0. Coverage: `cli.py` 98 %, `deploy.py` 98 %,
`preflight.py` 100 %, `terminal.py` 75 %, `transport.py` 94 %, total 96 %. The lines without coverage are not from this ticket. The scripts that run on the
Remote Host have no coverage number. The 18 files are `test_start_and_check`, `test_parse`, `test_cli`, `test_own_processes`, `test_honest_status`,
`test_key`, `test_one_operation`, `test_different_settings`, `test_v010`, `test_shortened_limits`, `test_right_deployment`, `test_secrets`,
`test_downloads`, `test_deployment`, `test_limits`, `test_basalt`, `test_remote_script` and `test_remote_text`.

A is `test_first_deployment_opens_the_gateway_only_after_the_engine_passed`, B is
`test_restart_checks_first_and_starts_nothing_after_a_failure`, both in `test_start_and_check.py`. B starts from a v0.1.0 Deployment, so
the planned container C is not needed.

| # | Seam | Tests | Acceptance criterion | Uncovered, and why |
|---|---|---|---|---|
| 1 | CLI, A | A | AC-14, AC-21 | The unshortened limit: `test_limits.py` checks the values |
| 2 | CLI, A | A | AC-01, AC-14 | — |
| 3 | CLI, A | A | AC-23 | — |
| 4 | CLI, A, Caddy replaced | A | AC-19, the 20 seconds | An open Gateway on a full disk: it is stopped before the record is written. Nginx: same function |
| 5 | CLI, A | A | AC-01, AC-14 | — |
| 6 | CLI and script, A | A | AC-41, AC-30 | A name or context that is not valid does not stop the services: not tested, same function and same place as the model path. Whether services are left cannot be told: only read |
| 7 | CLI, B | B; the sentences in `test_parse.py` | AC-59 | The refusals of saved files with vLLM: same function; its message for an executable that cannot run, and the format of the model folder, are tested in `test_own_processes.py`. That a `deploy` with equal settings checks the folder too: same function |
| 8 | CLI, B, Caddy replaced | B | AC-59, D4 | A program that appears on a port after the Gateway was started: rare, only read; the process check that finds it is tested in `test_honest_status.py` |
| 9 | CLI, B | B | AC-59, AC-20 | — |
| 10 | CLI, B | B | the last criterion, AC-20 | — |
| 11 | CLI, B, Caddy and `bash` replaced | B | AC-19, AC-30 | A Gateway that answers 401 without a key and lets a wrong key pass: not tested at the start; the same key check is tested with `status` and `verify` in `test_honest_status.py`. It cannot be told whether the Gateway is open: rare, `restart` records, exits 1 and leaves the services alone; only read. That the action `open-gateway` ends with 3 and not another number: the script treats every failure alike |
| 12 | CLI | `test_own_processes.py`, vLLM; `test_honest_status.py`, another context | AC-20 | — |
| 13 | CLI | `test_deployment.py`, `test_v010.py`, each Inference Engine | AC-01, the last criterion | `restart` as the first command on a v0.1.0 Deployment with vLLM: B does it with llama.cpp; with vLLM by the scenario of stage 8 and on a rented machine |
| 14 | CLI: the engine ends by itself | B, llama.cpp; `test_own_processes.py`, vLLM | AC-20, AC-42 | A log that cannot be read, an engine that ran before the command, and the last line left out when more follows: only read. The size of a real log: seen on a rented machine |
| 15 | CLI: a token with a space or a control character inside | `test_cli.py`, Operator, `deploy` and `switch`; A, Remote Host, first `deploy`; `test_secrets.py`, Remote Host, `switch` | AC-41 | Basalt stops services only after the model is there, so a refusal leaves them alone: only read |

Not tested on their own: settings that cannot be written after a `restart` passed all checks (seen red and green once with a temporary
assertion); the removal of the partly unpacked Caddy (temporary test); the message about a port on a host where each look is very slow; a first
`deploy` whose own services cannot all be stopped after a failed check. Real Inference Engines are not part
of these tests; the entry about the rented machine says what was seen with them.

### 2026-12-27 — stage 8, end to end

Surface: the `risu` program installed from the wheel of 936a10c on Windows, over SSH against throw-away local containers with stand-ins for llama.cpp and
vLLM and the real Caddy. A script that is not committed drove it: 4 passed, 221 s, exit 0. A first run on 545fda6, before the corrections of the review
committee, passed too, after two wrong expectations of the script were corrected.

| Step, with llama.cpp and with vLLM | Result |
|---|---|
| First `deploy`, the Inference Engine ends while it loads | exit 1; the earlier error and the last 20 lines of its log; no service, no saved settings |
| First `deploy`, the reply is empty; the same command again | exit 1 and no service; then exit 0, 200 with the key and 401 without |
| `restart` | exit 0, new processes, the same key |
| `restart`, the Inference Engine ends while it loads, with the keys in its log | exit 1, all stopped, no key shown; the printed `risu restart`, pasted into PowerShell: exit 0 |
| `restart`, only the reply fails | exit 1, the services stay; the printed `risu verify`: exit 1, and 0 when the model answers |
| `restart` with a Gateway that does not check keys | exit 1, all stopped; the printed `risu restart`: exit 0, 401 without a key |
| `restart` without the saved model file, then with an executable that cannot run | exit 1 both times; the services stay, nothing but the record of the operation is written; exit 0 when it is back |
| `stop` | exit 0, both ports closed |
| `restart` as the first command on a Deployment of v0.1.0, then `status`, `verify`, `stop` | exit 0, the same key |

Not covered here: real Inference Engines and GPUs, a real Remote Host, an Operator on macOS or Linux.

### 2026-12-27 — final gate and merged

Final gate at 00c8757, clean tree, no test failed or skipped: 308 tests on Linux (two processes, 1586 s, exit 0, coverage of the Operator's side 98 %) and 194
tests of the Operator's side on Windows (56 s, exit 0).

Merged into the local `main` at 1195957 with `--no-ff`; not pushed. The user authorised local merges for T-0010 to T-0019 on the condition of a review
against the global context, a committee of several models and a complete test run. All three members agreed. The code and tests on `main` equal the
gated commit, so the suite was not run again.
