---
id: T-0012
title: "`verify` and `status` tell the truth: llama.cpp and vLLM"
epic: 0001-trustworthy-deployments
status: done
blocked_by: [T-0002, T-0009]
---

## Context

The API model name alone never identifies a model. The Remote Host has to show what is loaded.

Terms and criteria: [spec](../../.proj.specs/0001-trustworthy-deployments/spec.en.md),
[matrix](../../.proj.specs/0001-trustworthy-deployments/traceability.md).

## Deliverable

`verify` makes all four checks and `status` the first three, both against the saved settings. `status`
prints one conclusion, the saved and the loaded model, and the command to run next.

## Acceptance criteria

Brackets name the part of a criterion that this ticket delivers; other tickets deliver the rest.

- [ ] AC-34 (without *unfinished operation*)
- [ ] AC-35 (without *unfinished operation*)
- [ ] AC-36
- [ ] AC-37
- [ ] A healthy v0.1.0 Deployment of each Inference Engine keeps working.

Matrix rows (counted from the top of each section, header excluded): section 1: 50, 51, 52, 53, 56, 57, 58;
section 2: 4, 5, 7, 8, 9, 12, 13, 14, 15, 16; section 6: 7; section 7: 4; section 8: 8.

### Settled in this ticket

These fill gaps of the spec.

- The request fields that ask for no reasoning are listed per Inference Engine, or "none".
- At the Inference Engine's own port, 401 and 403 count as refusing a wrong key.
- If the Gateway gives no answer to a request without a key, the message adds that key checking could not be
  confirmed. The next command stays the one AC-35 gives.
- In `status`, an Inference Engine that answers with an error or cannot be read is "cannot determine".
- This ticket fixes the wording that both engine lines share.
- The place in the pinned vLLM and llama.cpp sources that the stand-ins' answers copy is recorded.
- The tests of T-0001 that recognise lines of `status` change together with its wording.

### Approved differences from the spec

Where they differ from the spec, these apply.

- **D2** On running services, a model-list request with the valid key that gets 502, 503 or 504 from the
  Gateway, or 503 from the Inference Engine's own port, while the engine's process listens, counts as no
  answer: `deploy` leaves the services running and says so. Requests without a key or with a wrong key, the
  path outside the API, the reply check, and every check while an operation starts services follow the spec.

## 給使用者（zh-TW）

**這張票做什麼：** 讓 llama.cpp 和 vLLM 的 `verify`、`status` 直接問引擎載入了什麼，而不是只看紀錄。

**做完之後：** `status` 會說出實際在跑的模型、是否和設定相符，以及下一步該執行什麼；`verify` 失敗時會指出是哪一項檢查。

**和 spec 不同、你已同意的地方：**

- 服務執行中，帶正確 Key 查詢模型清單卻得到 502、503 或 504 時，算「忙碌」，`deploy` 不重新啟動服務。

## Comments

### 2026-12-22 — breakdown approved

The user approved the breakdown of the epic into 28 tickets and the differences D1 to D6 in the master
session, after two rounds of review by an independent challenger and Codex. The corrections of the second
round were applied without a third review.

### 2026-12-23 — additions after T-0001

Decided by the master under the user's advance acceptance of 2026-12-22, from the reviews of T-0001: the
last item under "Settled in this ticket". No criterion and no dependency changed.

### 2026-12-24 — plan and test plan table approved

Decided by the master under the user's advance acceptance of 2026-12-24, after a check by an independent challenger. The
corrections of that check are included. No code is written before T-0010 is merged and the plan has been compared with `main` again.

**Approach.** The Remote Host makes the checks and reports their results; the CLI derives the conclusion, the wording and the next
command. The order of AC-34 is written once, in the CLI, and T-0013 reports the same results from Bash. The format is that of T-0010.

**Order of the conclusions of `status`.** Operation in progress, of either engine family (`prepare` is not an operation and is named
in addition); leftover services; *the processes cannot be told: exit 1*; stopped; partly running; not answering; different from the
saved settings; *the model cannot be told: exit 1*; key check failed; running.

**Clarification of "answers with an error or cannot be read is 'cannot determine'".** It holds for the model check at its place in this
order. If the model could not be read because the key was refused (401, 403) or the key file is unusable, the conclusion is "key check
failed", as AC-34 and section 2 row 15 of the matrix say. vLLM is asked with its internal key: if only that key is refused and the key
check passes, the state cannot be determined. The rule is for `status` only; when services start, an HTTP error is a failed model
check.

**Decisions.**

| # | Matter | Decision |
|---|---|---|
| 1 | The streamed request of `verify` | kept as a warning that does not change the exit status, in `verify` only, after the four results, 30 seconds at most. `deploy`, `switch` and `restart` no longer send it (AC-23) |
| 2 | The 30 seconds of "no answer" | an input of the remote scripts, `RISU_ANSWER_LIMIT_SECONDS`, default 30, asserted by a test |
| 3 | The Inference Engine refuses the saved key | see the clarification above |
| 4 | An operation of the other engine family runs | also "operation in progress" |
| 5 | A next command for "stopped" | none; AC-35 names none |
| 6 | Leftover services | `status` exits 0 for both engine families, in the shared Bash; the test of T-0009 follows AC-34 |

**No reasoning.** llama.cpp and vLLM: `reasoning_effort: "none"`. If the answer is HTTP 400, the request is sent once more without the
field, within the same 300 seconds: vLLM 0.24.0 does not accept the value for every model.

**What changes at once at the end of `deploy`, `switch` and `restart`:** path, context and parallel slots are compared, redirects are
not followed, an answer may take 30 seconds, the failed check is named. T-0014 adds: the reply check before the Gateway starts, asking
again while there is no answer, AC-19.

**Real engine, observed by the master** on a rented host with llama.cpp b12864: the reported path equals the saved one, and the model
list, the properties and the refusals answered within 0.1 s also with 20 conversations at 2 slots. Paths through links, answers while
loading, and vLLM were still being observed when this was written.

**Known limits.**

- For an unusable key file, `status` and `verify` name `risu restart`, which refuses such a file until T-0020.
- If the Inference Engine does not answer, `status` takes about one minute.
- While a foreign process holds the port of the Inference Engine, nothing is sent through the Gateway, so `status` cannot say whether
  the Gateway checks keys. With leftover services it says neither that nor which model is loaded.
- If the running model differs from the saved one, `deploy` with equal settings fails, stops the services, loads the saved model and
  exits 1, until T-0016.
- If the file of vLLM's internal key is missing or was replaced while the engine runs, `status` cannot tell the model and exits 1.
- `status` of Basalt keeps its output until T-0013, except for leftover services and an operation in progress.

**Test plan table.** 3 new containers: A and B with llama.cpp, C with vLLM, in `tests/test_honest_status.py`. A state that differs from
the saved settings is made by a `switch` to a model with another path, name, context and parallel slots, after which the earlier
settings file is put back.

| # | Criterion | Seam | Test | Expected result | Must turn it red |
|---|---|---|---|---|---|
| 1 | AC-34 | the function that derives the conclusion | `test_parse.py`, no container: each conclusion together with the later ones; engine error with a failed key check; refused key with a failed key check; refused internal key with a passed key check; no saved settings reported | the first in the order; exit 1; key check failed; exit 1; no conclusion and exit 0 | another order; an engine error shown as a key problem; "running" without a known model |
| 2 | AC-34, AC-35, AC-37 | CLI | existing first deployment, each Inference Engine | llama.cpp and vLLM: running, saved and loaded model; `verify` exits 0; Basalt unchanged | only the record is shown; Basalt fails |
| 3 | AC-34, AC-35, AC-37; matrix 2: 5, 8, 9 | CLI, A | all four facts differ | exit 0, both values of each fact, `risu restart`; `verify` exits 1 and names the model check | any of the four not compared; the model wrongly not intact |
| 4 | AC-34 to AC-37, D2; matrix 2: 7 | CLI, A | the model list is held; 503; 500; the Gateway is paused | first, second and fourth: not answering, `risu status` again; the fourth adds that key checking could not be confirmed; 500: exit 1 and the reason. Files and process ids unchanged | 503 is a failure; 500 does not exit 1; the added sentence is missing |
| 5 | AC-37; matrix 2: 16 | CLI, A | empty reply; only reasoning text; HTTP 500 | exit 1, reply check named; the second says that only reasoning came back | HTTP 200 is enough |
| 6 | AC-34, AC-35, AC-37; matrix 2: 4 | CLI, A | the engine is ended; the model file gets another time; `stop` | partly running with `risu restart`; then the commands of AC-59; stopped without a next command; `verify` names the process check | only the record is read; intactness is ignored |
| 7 | AC-35, AC-37; matrix 1: 53, 2: 14 | CLI, B | open Gateway for requests without a key, while the engine is gone; for chat requests with a wrong key only | said in both cases with `risu stop`, not `risu restart` | the chat path is not checked; checked only with a healthy engine |
| 8 | AC-34, AC-37; matrix 2: 12, 13, 15 | CLI, B | a path outside the API answers; the engine accepts a wrong key; the key file holds another key | key check failed, `risu restart`; `verify` gives the reason | any of them not checked; the third exits 1 in `status` |
| 9 | AC-34, AC-35, AC-37; matrix 1: 58, 8: 8 | CLI, B | unusable key file; the same with an open Gateway | said, with `risu restart`; `risu stop` in the second case; files unchanged, no key in the output | the Gateway is not checked without a key |
| 10 | AC-34, AC-36, AC-37 | CLI, C | as row 3; the supervising process is gone; the internal key file is moved away; the engine answers 400 to the reasoning field | four differences; running; exit 1 and no key file created; `verify` exits 0 | asked like llama.cpp; `status` creates the key; no second request |
| 11 | AC-35; matrix 7: 4 | CLI | existing test of foreign processes | exit 0, port, process id and program named, to be dealt with first; nothing sent to it | `status` is refused; a request is sent |
| 12 | AC-34, AC-35 | CLI | existing test of leftover services, vLLM | exit 0, leftover services, a `risu stop` command that works; services unchanged | shown as stopped |
| 13 | AC-34, AC-36; matrix 6: 7 | CLI | existing tests of a running operation | one conclusion, exit 0, also for the other family; not for `prepare` | two conclusions; exit 1 because something cannot be asked meanwhile |
| 14 | v0.1.0 | CLI | existing `test_v010.py`, each Inference Engine | passes as before | — |
| 15 | "No answer" | the action `limits` | `test_limits.py` | default 30 | another default |
| 16 | AC-37, AC-47 | CLI | existing tests of redirects, replaced listeners and a slow stream | redirects are not followed; no key reaches a foreign process; a failed stream is a warning, exit 0, within its limit | redirects followed; the stream decides |
| 17 | AC-34; matrix 2: 4 | CLI | existing test without free disk space, whose services do not listen | llama.cpp: partly running, both process ids | a process alone counts as running |

Leftover services of Basalt are tested in T-0013. Two existing tests change what they expect of the streamed request, from a failure to
a warning (`test_own_processes.py`, `test_shortened_limits.py`); that no key reaches a foreign process stays asserted. In
`test_deployment.py`, `test_one_operation.py`, `test_own_scripts.py` and `test_key.py` only the wording of `status` and `verify`
changes.

### 2026-12-24 — additions before the comparison with T-0010

Decided by the master under the user's advance acceptance of 2026-12-24, after comparing the plans of T-0010 to T-0019. Where these
entries differ from the plan above, they apply. Goal, criteria, number of containers and rows of the table are unchanged.

- **512 tokens.** The reply check always allows 512 tokens. `CLASSROOM_TEST_MAX_TOKENS` and the saved `test_tokens` are removed; an old
  value is ignored and is never a difference. If only reasoning came back, the message says that the model gave no answer within 512
  tokens and that another model is needed. A model that ignores the field for no reasoning can no longer be given more tokens.
- **Order of the key check.** Requests without a key and with a wrong key at the Gateway; the valid key; a wrong key at the Inference
  Engine's own port, on the chat path; a path outside the API. While a model is loading, the check so ends at the valid key with "no
  answer".
- **D2** covers the model list only. 503 from the properties of llama.cpp means that the model cannot be told.
- **Where results go.** `status` and `verify` print them on stdout. During `deploy`, `switch` and `restart` a check that did not pass is
  printed on stderr with its reason only; the next step comes from the script (T-0014).
- **Next commands.** An Inference Engine that answers with an HTTP error: `risu status` again later, `risu restart` if it stays so. A
  refused or missing internal key of vLLM: `risu restart`, which makes both sides use the same file again; not for a file with an unusable
  format, which `restart` refuses. The commands of AC-59 come from one function of T-0010, and their engine is the saved one, not the
  option of the command.
- **Real engines, observed by the master.** llama.cpp b12864: a path through links is saved resolved and reported the same; while loading,
  no listener for 1 to 2 s, then 503. vLLM 0.24.0: name, path, context and parallel slots can be read as planned, and every check
  answered within 0.1 s also with 20 conversations. The path through links was still being observed for vLLM.
- **Known limit.** Without a reasoning parser, vLLM returns reasoning as part of the content, so the reply check cannot tell it from an
  answer.
- **Tests.** Row 4 also expects both commands for the HTTP error. Row 10 also expects `--engine vllm` in a printed `risu switch` when the
  command was given without `--engine`. Row 14 also has a saved `test_tokens` of 1024 (must turn it red: an old value counts as a
  difference). The helper that replaces the Gateway lives in `probes.py`.

### 2026-12-25 — comparison with `main` after T-0010

`main` d1e645c was merged into the branch without a conflict. **Goal, criteria, order of the conclusions and number of new containers
are unchanged; no premise of the plan has failed.** T-0010 delivered what the plan takes from it. Adjustments, proposed to the master
under the user's advance acceptance of 2026-12-24:

1. The CLI keeps results of several kinds in one list. The message about different settings uses only the differences in it.
2. If the engine does not answer or answers with an error, and the saved files are not intact, the commands of AC-59 contain
   `risu stop`. They are introduced as the step for a state that lasts, after `risu status` again, so that a busy service is not
   stopped at once.
3. For leftover services `status` keeps the line about a Deployment of the other engine family.
4. The Gateway that a test of T-0010 starts for itself becomes the shared helper in `probes.py`, and that test uses it.
5. Three tests read the saved settings "until T-0012". Converted to a refused `deploy`, whose message shows the saved source and
   whether the recorded files match: `test_deployment.py` (three engines) and `test_one_operation.py`. Not converted:
   `test_right_deployment.py`, because it proves that existing lines of the settings file stay as they are; its comment says so.
6. More messages of `verify` in `test_own_processes.py` change than the plan named. That no key reaches a foreign process stays
   asserted.

**Checked against what the review of T-0010 found.** Whether the saved model is intact is asked only through the function of T-0010,
also for settings without a record of the files. Commands that make things worse when pasted: adjustment 2. An engine that was not
restarted and cannot start again is left alone by the rule of T-0010. Only the family and the ports are passed to another program;
the path that an engine reports is shown and never part of a command; keys and tokens are hidden in every reported value.

**Known limits, added.**

- The Gateway does not check keys and the saved files are not intact: `status` names `risu stop`, as AC-35 says. A `restart` after it
  is refused and says what to do.
- If the running model differs from the saved one, a `deploy` with equal settings stops it and loads the saved model (see above). If
  that model does not load, no service is left. T-0016 changes this.

**Four parts,** each with its tests first: the conclusions and the wording in the CLI (row 1); `status` (rows 2, 3, 4, 6 to 9, 11 to
13, 15, 17); `verify` and the end of the operations (rows 3 to 9, 14, 16); vLLM, the converted tests and the documents (row 10).

### 2026-12-25 — stage 5, coverage report table

Brought up to date after the corrections of the review. Commit 92959b4, clean tree, Linux: `uv run pytest -n 4 --cov=risu --cov-report=term-missing` with the 19 test files that this ticket
affects: 276 passed, exit 0. Windows, a109b46, the same 19 files, each once: exit 0; after it only a comment of a script changed. The full run is the
final gate. Left out until then: `test_transport.py`, `test_exec_record.py`, `test_coverage.py`, `test_remote_script.py`. The rows are
those of the test plan table. In the third column, HS is `test_honest_status.py`.

| # | Seam | Tests | Measured coverage | Acceptance criterion | Uncovered, and why |
|---|---|---|---|---|---|
| 1 | the function that derives the conclusion; the CLI after the script has ended | the new tests of `test_parse.py` | `deploy.py` 98 %, `cli.py` 98 % | AC-34, AC-35, AC-37 | A name that is not a text, and the same for the path of vLLM: same code as the path of llama.cpp, tested in row 4 |
| 2 | CLI | `test_deployment.py`, 3 Inference Engines | remote scripts have no number | AC-34, AC-35, AC-37 | — |
| 3 | CLI, A | HS `…names_every_setting…` | as above | AC-34, AC-35, AC-37 | Another path with the same API name alone |
| 4 | CLI, A | HS `…does_not_answer…` | as above | AC-34 to AC-37, D2 | `verify` with HTTP 500 and an unreadable answer; 504 of the Gateway: same condition as 502 and 503 |
| 5 | CLI, A | HS `…does_not_answer…` | as above | AC-37 | — |
| 6 | CLI, A | HS `…partly_running…` | as above | AC-34, AC-35, AC-37, AC-59 | — |
| 7 | CLI, B | HS `…does_not_check_the_key…` | as above | AC-35, AC-37 | — |
| 8 | CLI, B | HS `…which_part_of_the_key_check…` | as above | AC-34, AC-37 | An engine that refuses a wrong key with 403. The key check when the engine disappears in the middle of it |
| 9 | CLI, B | HS `…unusable_key_file…` | as above | AC-34, AC-35, AC-37 | A missing and an empty key file: same function, tested in `test_key.py` for other contents |
| 10 | CLI, C | HS `…running_vllm…` | as above | AC-34 to AC-37 | — |
| 11 | CLI | `test_a_record_that_points_at_another_process_never_reaches_it` | as above | AC-35, AC-47 | — |
| 12 | CLI | `test_stop_ends_services_that_no_settings_and_no_records_name` | as above | AC-34, AC-35 | The printed command is compared, the one that runs has no `--engine` |
| 13 | CLI | `test_llama_cpp_stop_is_not_held_back_and_an_ended_restart_has_no_outcome` and the older tests of a running operation | as above | AC-34, AC-36 | — |
| 14 | CLI | `test_the_commands_work_on_a_v010_deployment_and_keep_its_key`, 3 Inference Engines | as above | the last criterion | The conclusion of `status` for Basalt: T-0013 |
| 15 | the action `limits` | `test_limits.py` | as above | "No answer" | — |
| 16 | CLI | `test_a_listener_replaced_during_a_vllm_verify_receives_nothing`, `test_shortened_reply_limit_and_grace_periods_are_obeyed` | as above | AC-37, AC-47 | A time-out of 60 seconds in the check of who listens |
| 17 | CLI | `test_status_and_stop_work_without_free_disk_space` | as above | AC-34 | — |

Missed lines: `cli.py` 108-109, 218, 226, 619, 785, 802, 810; `deploy.py` 88, 134, 138, 144, 153, 206, 611; `transport.py` 107, 116,
168. None was added by this ticket.

Not tested at all: several keys and a replaced key (RISU cannot get there), an nginx audit that passes, a stream that arrives slowly
line by line, real Inference Engines.

Every slice was seen to fail before its code was written, except these, which passed at once because earlier slices had already made them
true. Each was proved with one temporary change of the product code that made the test fail:

- Part 2: the commands to load the model again (row 6), an open Gateway (row 7), two of the three parts of the failed key check (row 8),
  the single conclusion during an operation (row 13), the foreign process on the engine's port (row 11).
- Part 3: the key check of `verify` (rows 7 and 8), the removed token setting (row 14), the messages of a replaced listener (row 16).
- Part 4: vLLM (row 10) except the reasoning field, and the converted tests.
- Not proved by a failure: an unreadable reply and HTTP 500 (row 5), the line about the earlier settings after a failed `restart`.

Different from the plan: `verify` also makes the key check when the process check failed, so that an open Gateway is always named (row 7);
when the Gateway refuses the saved key with 401, the paths outside the API are not asked, because that proves nothing; the stream has 30
seconds in all; the location that Basalt records for a download is still read from its record, because no command shows it.

### 2026-12-25 — stages 6 and 7, findings and dispositions

The six adjustments of the comparison with `main` above were approved by the master on 2026-12-25.

Reviewed: d1e645c against 0251832, by five fresh read-only contexts: Standards, Spec, old against new behaviour, security candidates,
and an independent check of the candidates and of every finding of severity medium. Nothing high. Six findings were tried out in
throw-away containers. Decided by the master under the user's advance acceptance of 2026-12-24, after two independent challengers had
looked at every proposal. The user has not reviewed them. Security report:
[security-T-0012.md](../../.proj.specs/0001-trustworthy-deployments/review/security-T-0012.md).

| Finding | Disposition |
|---|---|
| With another Inference Engine running than the saved one, `status` could not tell the state, and for a saved llama.cpp it named no next command (medium) | Corrected: "different", with both engines, the loaded model and `risu restart` |
| After an earlier state was restored, the message said that the services were as before although the saved model had been loaded again (medium) | Corrected: the message says so and points to `risu status` |
| A usable but very short key hid words of RISU itself in the reported results, so that `status` could end without a conclusion (found by a challenger) | Corrected: in reported results only values from outside are hidden. Other messages are still hidden as a whole |
| After 502, 503 or 504 the key check went on | Corrected: it ends there, after one more look at who listens |
| `verify` failed without naming a check when its record of the reply could not be written | Corrected: the record is gone, nothing used it |
| 401 and 403 from the properties of llama.cpp were an HTTP error; a refused key with a passed key check had no next command | Corrected: "key check failed" |
| An empty name or path from the engine counted as the same model | Corrected: the model cannot be told |
| The changed key was also sent while nobody listened on the port of the engine | Corrected: it is sent last, and only when both ports belong to this Deployment |
| A warning of `verify` could contain a whole script | Corrected; the case of the time-out has no test, because it needs a minute. The text of some connection errors stays English |
| Tests that could not turn red: the limit of the reply check, rows 8, 11, 13 and 14 | Corrected |
| Sentences in comments and documents that said more than the code does | Corrected |
| Names of programs with a control character, a second look without an earlier result, the sentence for processes that cannot be told | Not changed: a known limit, an interface of T-0014, and a case that is refused earlier |

**Decided here.** The nginx audit of `verify` is a warning like the streamed request: AC-37 ties the exit status to the four checks.
`deploy`, `switch` and `restart` still refuse a Gateway that fails it. An old `test_tokens` may stay in the settings file; it is ignored.
`status --engine` for a family without a Deployment, while the other family has an operation in progress, prints both lines and exits 1,
as before.

**Known limits, added.**

- `status` also asks while an operation is in progress. Who listens is checked immediately before each request; checking and
  connecting are two steps, as T-0007 says.
- If the services change during the checks, the result of that run can be incomplete, or name no reason. Another `status` tells.
- Another program that uses the port number of the Inference Engine on another address counts as holding the port. `status` then says
  that the engine does not listen, and names the program.
- A program whose name contains a control character is not named; `status` cannot tell the state then.
- A Deployment of the other engine family on the same Remote Host that holds the ports is called another program.
- Different from AC-35: with leftover services, `status` names neither a foreign process on a port nor an unusable key file. The next
  command, `risu stop`, is right in both cases.
- While an engine does not answer, `status` prints nothing for about one minute.
- The limits for an answer that is not streamed cover each read, not the whole answer.
- If the file of vLLM's internal key has an unusable format and there is another conclusion, `status` still names `risu restart`, which
  refuses such a file without touching the services.
- The reasons of the checks and the other messages of an operation arrive on two streams; their order is not guaranteed.
- After a failed operation that had not stopped the engine, RISU says that the services are as before, also in the rare case that the
  engine ended by itself in the meantime and was started again.
- An answer of the engine without any name, or of vLLM without a path, cannot be read; the other settings are then not compared.
- If the context or parallel of the running engine cannot be read, `verify` neither compares it nor says so; `status` says so.
- API keys are hidden in the saved settings that `status` shows. A saved context or parallel of up to seven digits is shown as a number.
- `deploy` with equal settings stops an engine that is too busy to answer and loads it again, until T-0016.

### 2026-12-26 — after the corrections

- **Second review**, one fresh read-only context, b66d701 to a109b46 and the documents: nothing high or medium, 11 low. Sentences that
  said more than the code does are corrected; the rest stays as it is or is a known limit above.
- **End to end**, the command line program, installed from the wheel of 92959b4 in an environment of its own, on Windows, against
  throw-away containers with sshd and stand-ins for the Inference Engines: `deploy`, `status`, `verify`, `switch`, `restart` and `stop`
  with llama.cpp, with vLLM, and on a Deployment that v0.1.0 had made. Seen: an ended engine, another key in the key file, a Gateway that
  does not check keys, another engine than the saved one, a Gateway that does not answer. The commands that `status` printed were run
  as printed and did what they say; `status` changed nothing on the host; no output contained a key; the key of v0.1.0 was kept. A real
  Remote Host with real engines was not used.

### 2026-12-26 — review committee, round 1

Three reviewers on 423aaf2: two agree, one agrees after changes. The master checked the points and decided them under the user's advance
acceptance of 2026-12-24. Corrected, each with its test first:

- With a key file that cannot be used and saved files that are not intact, `status` asks for the key file to be restored and then for
  another `status`. It no longer names `risu stop` and `risu switch`, because that `switch` is refused. An open Gateway still comes first.
- Partly running, with a check that got no answer and saved files that are not intact: another `status` comes first, as for "no answer".
- Results of checks without readable saved settings: "the checks were not finished", exit 1, with the reasons that are known and, for an
  open Gateway, `risu stop`. A value of the saved settings that RISU does not know is hidden like any other value from outside.
- The stand-in records the value of `reasoning_effort`, and the test compares it with `none`.
- Confirmation of these changes found one more: a saved engine name that RISU does not know was shown as it is in the list of differences
  of a refused `deploy`. It is hidden now, by the same function as in the saved settings: only the known engine names, and numbers of up
  to seven digits for context and parallel, are shown without a look at the key. Every place that reports a result was then
  followed to the source of each value; no other was found.
- Without readable saved settings, the command that `status` names keeps the `--engine` that was given.

Not changed: the version of Python (3.14 or later is required), a conversation with a wrong key that happens to be answered with 503, and
a reasoning text that is blank.

### 2026-12-26 — final gate

Clean tree, commit f1b7f2870f35499da73cdb847f0c783260c7cd4d, two processes on each side because of the free memory, one after the other:

- Linux, all tests: `uv run pytest -n 2 --cov=risu --cov-report=term-missing`: 289 passed, exit 0. Coverage: `cli.py` 98 %,
  `deploy.py` 98 %, `transport.py` 98 %, `preflight.py` and `terminal.py` 100 %, total 98 %.
- Windows, the Operator's side: `uv run pytest -n 2` with `test_cli.py`, `test_core.py`, `test_parse.py`, `test_remote_text.py` and
  `test_terminal.py`: 188 passed, exit 0.

Two earlier runs, on c8affcd and 4e1431f, were stopped before their end because the review committee asked for a correction. They
have no result.

Real Remote Hosts, run by the master on commit 423aaf2 (Ubuntu 22.04, RTX 5090): vLLM 0.24.0, a first `deploy`: 69 checks, all passed,
among them 20 conversations at the same time, a look during a `restart`, the Gateway and the engine each ended on its own, and a saved
context that had been changed. llama.cpp, upgraded from v0.1.0: 60 checks, all passed. The corrections after 423aaf2 (c8affcd, 4e1431f
and f1b7f28) were not run on a real Remote Host.

`main` is d1e645c and is contained in this branch.

READY TO MERGE at f1b7f2870f35499da73cdb847f0c783260c7cd4d

### 2026-12-26 — merged

Checked on a rented machine with an RTX 5090 (Ubuntu 22.04) with the product of 423aaf2: vLLM 0.24.0 as a first `deploy` (69 checks) and
llama.cpp as a Deployment of v0.1.0 from PyPI that was then upgraded (60 checks), each with a Gemma 4 model. All passed. Seen with each engine: 20
conversations at once, still "running"; `status` while a `restart` loads the model; the Gateway ended; the saved context changed; the engine
ended; stopped and started again; no key in any output. For llama.cpp one Ubuntu package of `prepare` was put on the machine by hand,
because its address no longer answers; this has nothing to do with the ticket. The corrections after 423aaf2 were checked in containers only.

Merged into the local `main` at c231e6f with `--no-ff`; not pushed. The user authorised local merges for T-0010 to T-0019 on the condition of a
review against the global context, a committee of several models and a complete test run. All three members agreed, one after
corrections of the code. The code and tests on `main` equal the gated commit f1b7f28 (289 tests on Linux, 188 on Windows), so the suite was not run again.
