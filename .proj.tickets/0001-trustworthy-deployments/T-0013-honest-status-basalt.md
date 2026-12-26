---
id: T-0013
title: "`verify` and `status` tell the truth: Basalt"
epic: 0001-trustworthy-deployments
status: done
blocked_by: [T-0003, T-0012]
---

## Context

The same as T-0012 for Basalt, whose script makes its own checks.

Terms and criteria: [spec](../../.proj.specs/0001-trustworthy-deployments/spec.en.md),
[matrix](../../.proj.specs/0001-trustworthy-deployments/traceability.md).

## Deliverable

`verify` and `status` meet the same criteria for Basalt, with the same wording.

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
- Every start of Basalt gets its own configuration file, which is never rewritten; the context is read from
  it.
- The place in the pinned Basalt sources that the stand-in's answers copy is recorded.
- The tests of T-0001 that recognise lines of `status` change together with its wording.

### Approved differences from the spec

Where they differ from the spec, these apply.

- **D2** On running services, a model-list request with the valid key that gets 502, 503 or 504 from the
  Gateway, or 503 from the Inference Engine's own port, while the engine's process listens, counts as no
  answer: `deploy` leaves the services running and says so. Requests without a key or with a wrong key, the
  path outside the API, the reply check, and every check while an operation starts services follow the spec.

## 給使用者（zh-TW）

**這張票做什麼：** 讓 Basalt 的 `verify` 和 `status` 做到和 T-0012 一樣的事。

**做完之後：** 三種引擎的狀態說明用同一套文字；Basalt 也能說出實際載入的模型。

**和 spec 不同、你已同意的地方：**

- 服務執行中，帶正確 Key 查詢模型清單卻得到 502、503 或 504 時，算「忙碌」，`deploy` 不重新啟動服務。

## Comments

### 2026-12-22 — breakdown approved

The user approved the breakdown of the epic into 28 tickets and the differences D1 to D6 in the master
session, after two rounds of review by an independent challenger and Codex. The corrections of the second
round were applied without a third review.

After this ticket, the master may propose a short check on a rented host that the real engines report their
loaded model as the stand-ins do. It needs the user's approval and gates nothing.

### 2026-12-23 — additions after T-0001

Decided by the master under the user's advance acceptance of 2026-12-22, from the reviews of T-0001: the
last item under "Settled in this ticket". No criterion and no dependency changed.

### 2026-12-24 — plan and test plan table approved

Decided by the master under the user's advance acceptance of 2026-12-24, after a check by an independent challenger. The
corrections of that check are included. No code is written before T-0010, T-0012 and T-0011 are merged and the plan has been
compared with `main` again.

**Approach.** The script makes the checks in plain Bash, without a system-wide Python, and reports the results and reason codes of
T-0012. The order of the conclusions, the wording and the next command stay in the CLI, where T-0012 writes them once.

- The checks are `check_process`, `check_model`, `check_key` and `check_reply`. They start and stop nothing, never end the script and
  always return 0; the caller looks at the problems they list.
- Fields are taken from the answers with one regular expression each: Basalt v0.10.0 writes its JSON without escaping characters
  outside ASCII (`serve/handler.py`), and RISU refuses model paths with quotes, backslashes or line breaks. A name or path with an
  escaped character cannot be read; it is not "different". In a reply, escaped characters are ordinary content.
- The loaded path equals the saved one if the text is the same or both name the same file. The context comes from the configuration
  file named in the arguments of the process that listens on the port of the Inference Engine.
- Every start writes its own `run/config.XXXXXX.json` before the old services are stopped, and never changes it afterwards. The others
  are deleted once the old services have ended; `stop` deletes all. The fixed file of v0.1.0 is neither written nor deleted any more.
- A request with the valid key goes through the Gateway only while both ports belong to this Deployment's services. Requests without a
  key or with a wrong one need the Gateway only, but nothing is sent while a foreign process holds the port of the Inference Engine.
- `verify` makes the reply check only when the other three have passed.

**No reasoning.** Basalt: `reasoning_effort: "none"`.

**Decisions.**

| # | Matter | Decision |
|---|---|---|
| 1 | The properties endpoint answers 503 | cannot be determined: exit 1 with the reason and `risu restart`. D2 names the model list only and is not extended |
| 2 | The context of a process of v0.1.0 | unknown, left out of the checks, and `status` says so: its configuration file may have been rewritten since the start |
| 3 | Old configuration files | deleted after the old services have ended; all of them by `stop` |
| 4 | An Inference Engine that reports its model as not loaded | no code of its own, "cannot be read": RISU's settings do not lead to that state |
| 5 | A second request without the reasoning field after HTTP 400, as for vLLM | not made: Basalt knows the value |

**Real engine, observed by the master** on a rented host with Basalt v0.10.0: path and name equal the saved ones, also when the path
is a link; the properties, the model list and the refusals answered within 0.1 s also with 20 conversations; the listening process
has `--config` in its arguments; while the model loads, the properties do not answer and the model list does; with
`reasoning_effort: "none"` a reply has content and no reasoning text.

**What changes at once at the end of `deploy`, `switch` and `restart`:** path, name and context are compared; the wrong key, the chat
path, a path outside the API and the port of the Inference Engine are checked; a reply needs content; no answer is a failure. As
before, a failed check leaves the services running until T-0015.

**`status` after a failed operation, until T-0015.** The new settings are saved before the old services stop. Failed before that: as
before the operation. The model did not finish loading: partly running. The Inference Engine ended: stopped. A failed process, model
or key check: the conclusion of that check.

**Known limits.**

- Until T-0015, after an operation that failed only at the reply check `status` says running, because it does not make that check.
  `verify` names it.
- For an unusable key file, `status` and `verify` name `risu restart`, which refuses such a file until T-0020.
- If the Inference Engine does not answer, `status` takes about one minute.
- With a context too small for 512 tokens the reply check cannot pass (from the sources, not run). The default is 8192.
- An operation that fails before the old services stop leaves one small unused configuration file until the next start or `stop`.

**Test plan table.** 2 new containers, D and E, in `tests/test_honest_status.py`; the other rows use containers of existing tests. The
order of the conclusions is covered by the test of T-0012 without a container. The stand-in answers like the recorded answers of the
real engine. `tests/ssh_host/` does not change.

| # | Criterion (matrix) | Seam | Test | Expected result | Must turn it red |
|---|---|---|---|---|---|
| 1 | AC-34, AC-35, AC-37 (1: 51, 56) | CLI, existing first deployment | `status` and `verify` after a Basalt `deploy` | running, saved and loaded model with context; `verify` exits 0; parallel slots not mentioned | the old output is still printed |
| 2 | AC-34, AC-37 (2: 8) | CLI, D | a model path with Chinese characters, a leading `//`, `/./` and `..` | `deploy` exits 0; running | only the text is compared; a field inside the chat template is taken |
| 3 | AC-34, AC-35, AC-37 (1: 57; 2: 5, 8, 9) | CLI, D | `switch` to another path, name and context, then the earlier settings file is put back | exit 0, different, both values of the three facts, `risu restart`; `verify` exits 1 and names the model check; services unchanged | any of the three not compared; the context taken from the saved settings |
| 4 | one configuration file per start (2: 9) | CLI and files on the host, D | a `switch` to another context fails between writing its configuration and stopping the services, because the engine's copy of the key cannot be written; then `restart`; then `stop` | running with the earlier context, the running process's file unchanged; one file after `restart`, none after `stop` | the file in use is rewritten; old files stay |
| 5 | AC-34 to AC-37, D2 (1: 52; 2: 7) | CLI, D | the properties are held; answer 500; lack the path; the model list through the Gateway gets 503; the Gateway is paused | first, fourth and fifth: not answering, `risu status` again; the fifth adds that key checking could not be confirmed; second and third: exit 1 with the reason. Files and process ids unchanged | a missing path shown as another model; 503 is a failure; the added sentence is missing |
| 6 | AC-37 (2: 16) | CLI, D | a normal reply with line breaks and quotes; blank content; no content, but reasoning text that contains a content field | the first exits 0, with 512 tokens requested; the others exit 1 and name the reply check; the third says that only reasoning came back | HTTP 200 is enough; escaped characters make a reply unreadable; the field inside the text is taken |
| 7 | AC-34, AC-35, AC-37 (1: 57; 2: 4) | CLI, D | the engine is ended; the model file gets another time; `stop` | partly running with `risu restart`; then the commands of AC-59; stopped. `verify` names the process check | only the record is read; intactness is not reported |
| 8 | AC-35, AC-37 (1: 53, 57; 2: 14) | CLI, E | open Gateway for requests without a key, while the engine is gone; for chat requests with a wrong key only | said in both cases, with `risu stop` | the chat path is not checked; checked only with a healthy engine |
| 9 | AC-34, AC-37 (2: 12, 13, 15) | CLI, E | a path outside the API answers; the engine accepts a wrong key; the key file holds another key | key check failed, `risu restart`; `verify` gives the reason | any of them not checked; the third exits 1 in `status` |
| 10 | AC-34, AC-35, AC-37 (1: 58; 8: 8) | CLI, existing key file cases of `test_key.py` | `status` with an unusable key file | said, with `risu restart`; no key in the output, files unchanged | the Gateway is not checked without a key |
| 11 | AC-34, AC-35 (7: 4) | CLI, E | only the services are left; then a foreign process holds the port of the engine | leftover services and a `risu stop` that works, services unchanged; port, process id and program named, nothing sent to it | shown as stopped; a request is sent |
| 12 | AC-36 | CLI, existing test without a system-wide Python | `status` and `verify` | running, exit 0, files unchanged | a check needs Python; `status` creates a file |
| 13 | AC-34, AC-36 (6: 7) | CLI, existing test of a running operation | `status` while a Basalt `restart` is held | only operation in progress, exit 0 | two conclusions; exit 1 because something cannot be asked meanwhile |
| 14 | v0.1.0 | CLI, existing `test_v010.py` | `status` and `verify` of Basalt, then `restart` | exit 0, running, the context said to be unknown; known after `restart` | the context shown as different; the fixed file trusted |
| 15 | "No answer" | the action `limits` | existing `test_limits.py` | default 30 | another default |

Row 50 of section 1 (no Deployment) is covered by existing tests.

Existing tests whose expected behaviour changes: `test_key.py` (the message for an unknown reply no longer quotes it; the log of the
engine stays covered; the configuration file has another place), `test_shortened_limits.py` (`stop` does not keep the configuration
file), `test_basalt.py` (a redirected chat request is named by its status; the target still receives nothing). Only wording changes in
the other lines about `status` and `verify` in `test_basalt.py`, `test_deployment.py`, `test_right_deployment.py`,
`test_own_scripts.py`, `test_one_operation.py` and `test_own_processes.py`; that a foreign process receives nothing stays asserted.

### 2026-12-24 — aligned with the plans of T-0010 to T-0019

Decided by the master under the user's advance acceptance of 2026-12-24, after an independent comparison of the ten plans. Scope,
criteria and the rows of the test plan table do not change.

- Order of the key check, as in T-0012: requests without a key and with a wrong one through the Gateway; the valid key; a wrong key at
  the port of the Inference Engine; a path outside the API. 502, 503 and 504 count as busy only for the model list with the valid key
  (D2). A 503 for the wrong key at the engine's port is a failed check, and the message says that a refusal could not be confirmed.
- `check_process` takes the port of the Gateway as an optional argument. Without it only the port of the Inference Engine is looked
  at. T-0015 needs this before it starts the Gateway, and tests it.
- The listed problems carry the result, the reason and its values, so that a caller can report one of them later.
- If it cannot be told which services run or who listens, no request is sent and the check counts as not passed; `status` and
  `verify` exit 1 with the reason.
- The exception that T-0012 makes in the CLI for the earlier output of Basalt is removed here.
- Failed checks go to stderr for `deploy`, `switch` and `restart`, and to stdout for `status` and `verify`.
- The order of the operation record is not changed here. `status` and `verify` write none; T-0015 changes it for Basalt.
- The tests use the behaviours of the stand-ins and the Gateway helper of T-0012. This ticket adds only behaviours for the properties
  endpoint.

### 2026-12-26 — compared again with `main` after T-0010, T-0012 and T-0011

Compared by reading; no test was run. **Scope, criteria and the breakdown do not change.** The test plan table keeps its 15 rows and 2
new containers.

**What `main` changes for the plan.**

- The exception in the CLI for the earlier output of Basalt: T-0012 already treats check results without readable saved settings as
  "checks not finished", exit 1. What is left is a `status` that ends with 0 and reports neither. No script does that once Basalt
  reports its results, so the exception goes and that case gets the same conclusion. Basalt needs nothing more: its saved settings are
  checked field by field before any command uses them.
- T-0011 made `status` of Basalt name the model file, because the messages about space point to it. The lines for the saved and the
  loaded settings replace that line and hold the full path. The saved settings are reported first, so the path is also shown when the
  services cannot be asked.
- `README.md` says that only llama.cpp and vLLM ask the running services and make the four checks. This ticket makes that untrue and
  changes the two sentences.
- `verify` uses the two sentences of T-0012 for its progress and its success.
- Order and details of the key check follow T-0012 as merged: the valid key with one more character is the last refusal, sent only while
  the engine listens; 502, 503 or 504 for the valid key is reported alone; the port of the engine is asked through the chat path; the
  paths outside the API are not asked if the Gateway refuses the key of the key file.
- An unreadable name or path is reported as such and left out of the loaded settings; the other differences are still reported.
- Settings are compared as they are and hidden only when they are reported.

**Every value from outside that the script reports, and its source.** `risu_fact` hides nothing itself.

| Result | Value | Source | Shown |
|---|---|---|---|
| `saved` | name, path | saved settings | API Key and token hidden |
| | context | saved settings, a positive number | as it is up to 7 digits, otherwise hidden as above |
| `service` | port, process ids | saved settings, checked to be a port; the process list | as they are |
| `loaded` | name, path | the answer of the engine | hidden as above |
| | context | the configuration file of the running process, digits only | hidden as above |
| `check` | HTTP status, port, process id | numbers | as they are |
| | name of a foreign program | the process list | hidden as above |
| | both values of a difference | saved or requested settings; the engine | hidden as above |
| `files`, `different`, `difference` | values of the model options and of the settings | saved settings; the options of this command | hidden as above, already on `main` |

The Inference Engine, the names of results, reasons, services and options, the paths asked and the path of the key file are fixed words
of RISU and shown as they are.

**The same questions as in the earlier reviews.**

- Following a printed command: if the key file is missing, `restart` of Basalt creates a new key, and every key handed out earlier
  becomes invalid (AC-45, already on `main`); `restart` of llama.cpp and vLLM refuses until T-0020. AC-35 and AC-37 name `risu restart`
  here. Proposed to the master: `status` and `verify` say this before the command, for Basalt until T-0020 makes it true for all. With an
  unusable key file and saved files that are not intact, the CLI already asks for the key file first; Basalt reports what that needs.
- Two corrections together: the process that holds a port is looked up again for the engine after both ports were looked at; two model
  files that are one file on disk count as the same model; the configuration files in `run/` are not taken for process records.
- v0.1.0 without a record of size, time or place: the files count as intact, as in T-0010.
- Full disk: `status` and `verify` write nothing. A start that cannot write its configuration file ends with a sentence before it stops a
  service.

**Known limits, added.** A service of v0.1.0 whose process record is gone counts as another program, for every Inference Engine. With
leftover services `status` has no saved model path to show, for every Inference Engine, as on `main` before this ticket.

**Added to rows of the test plan table.** 5: `verify` as well while the model list gets 503. 6: a reply later than the limit for other
answers still passes; the request asks for no reasoning. 8: the valid key with one more character is let through; it is not sent without
an engine. 9: a key equal to a fixed word hides only values from outside. 10: the unusable key file together with a changed model file
names neither `risu stop` nor `risu switch`. 14: a model path that holds the key. The existing test of a full disk covers the new output.

**Four parts,** each with its tests first and a commit at its end: one configuration file per start and the limit for an answer (rows 4
and 15); `status` with the process, model and key checks, the stand-in, the CLI and `README.md` (rows 1 to 5, 7 and 11 to 14); the other
cases of the key check (rows 5 and 8 to 10); `verify`, the reply check and the end of `deploy`, `switch` and `restart` (row 6 and the
`verify` part of the other rows).

### 2026-12-26 — comparison approved, code started

Decided by the master under the user's advance acceptance of 2026-12-24:

- The comparison above, its adjustments, the two sentences of `README.md`, the added known limit and the four parts are approved.
- Missing key file: `status` and `verify` of Basalt say, before `risu restart`, that a restart creates a new key and that every key
  handed out earlier becomes invalid; if the file can be found, it is restored first and `risu status` is asked again. Only when the file
  is really missing; an empty file counts as missing, because `restart` treats it so. An unusable content keeps today's rules. Part of row
  10. T-0020 extends it to the other Inference Engines.
- `status` shows the path of the saved model with every conclusion that has saved settings, also when nothing runs or the processes cannot
  be read, because the messages about space point there. Kept by tests. With leftover services there are no saved settings and no path, as
  before.

**Part 1** (rows 4, files, and 15): every start of Basalt writes its own configuration file and never changes it; the earlier ones are
deleted once the old services have ended, all of them by `stop`; the fixed file of v0.1.0 stays as it is. Affected tests on Windows:
`uv run pytest -q tests/test_limits.py tests/test_v010.py tests/test_basalt.py tests/test_key.py`, 40 passed;
`tests/test_shortened_limits.py`, `tests/test_own_processes.py` and the Basalt test of `tests/test_honest_status.py`, 13 passed.

**Part 2** (rows 1 to 5, 7 and 11 to 14, the `status` part): `status` of Basalt asks the running services and reports the same facts as
the other Inference Engines; the CLI no longer accepts a `status` without saved settings and without checks; the stand-in answers
`/props` like Basalt v0.10.0; line 65 of `README.md`. Affected tests on Windows, in several runs, every last run without a failure:
`tests/test_parse.py`, `tests/test_limits.py`, `tests/test_deployment.py` (49 passed), `tests/test_honest_status.py` (9; its two Basalt
tests again after the last addition), `tests/test_basalt.py` (5), `tests/test_right_deployment.py`, `tests/test_own_scripts.py` (5),
`tests/test_one_operation.py` (8), `tests/test_v010.py`, `tests/test_key.py` (16), `tests/test_own_processes.py`, `tests/test_cli.py`
(45), `tests/test_shortened_limits.py` (5), `tests/test_secrets.py` (8).

- `tests/test_shortened_limits.py`: the test asked `status` first and then tried a second `stop` while the first one still waited for the
  engine. `status` now waits for the engine's answer, so the first `stop` was over by then. The second `stop` is tried first; no assertion
  was removed or relaxed, and one was added: a service that ends while `status` asks it is not reported as giving no answer.
- With an engine or a Gateway that does not answer, `status` of Basalt can take up to the limit for an answer (30 seconds) for each
  question, as for the other Inference Engines.
- Characters outside ASCII in the path of a model: Basalt v0.10.0 writes them unescaped (`serve/handler.py`, lines 342 to 347; answers
  recorded from a real one hold them and no `\u` escape), so `status` reads such a path. Known limit: a control character other than a
  line break in the path, a tab for example, is escaped, and `status` then says that it cannot read the engine's answer and names
  `risu status` and `risu restart`. Neither changes the answer; the file needs another name and a `risu switch` to it. The services are
  not affected. The name of a model allows only letters, digits, dots, underscores and hyphens.

**Part 3** (rows 5 and 8 to 10): the key check of Basalt has the same steps, order and stops as that of the other Inference Engines; 502,
503 and 504 for the valid key are "busy", not a failed key check. A missing or empty key file has its own reason, `key-missing`: `status`
names both ways, restoring the file or a `risu restart` that creates a new key and makes the earlier ones invalid. The CLI does the same for
`verify`, which reports it from part 4 on. Affected tests on Windows, no failure: `tests/test_parse.py` (27 passed),
`tests/test_honest_status.py` (9), `tests/test_key.py` (12), `tests/test_deployment.py` (3), `tests/test_v010.py` (4),
`tests/test_basalt.py` (5), `tests/test_one_operation.py` (8), the two Basalt tests of `tests/test_shortened_limits.py`. After that run one
test only got a new name.

- Not tested on their own: 502 and 504 (503 is), a listener that changes right after a busy answer, a request to the engine's own port or
  outside the API that gets no answer, and a missing key file while the services end during `status`. They use the code of tested cases.

**Part 4** (row 6 and the `verify` part of the other rows): `verify` of Basalt and the end of its `deploy`, `switch` and `restart` do the
process, model, key and reply checks in the order of the other Inference Engines and name the checks that failed. The reply check wants
the text of an answer, not only HTTP 200. An unusable or missing key file is reported by the checks instead of ending `verify` before
them. A reply that RISU cannot read is no longer quoted. Line 66 of `README.md`. Affected tests on Windows, one process, every last run
without a failure: `tests/test_parse.py` (27 passed), `tests/test_cli.py` (38), `tests/test_limits.py` (19), `tests/test_deployment.py`
(3), `tests/test_honest_status.py` (9, in two runs), `tests/test_basalt.py` (5), `tests/test_own_processes.py` (7),
`tests/test_shortened_limits.py` (5), `tests/test_key.py` (12), `tests/test_one_operation.py` (8), `tests/test_v010.py` (4),
`tests/test_different_settings.py` (2), `tests/test_downloads.py` (3), `tests/test_secrets.py` (8), `tests/test_own_scripts.py` (3),
`tests/test_right_deployment.py` (2).

- Existing assertions about the old wording of Basalt's `verify` now expect the wording of the other Inference Engines. The assertions that
  a program of someone else receives nothing and that no key is shown are unchanged.
- Two differences from the other Inference Engines: a reply whose message has no content field at all "cannot be read" instead of being
  "empty"; the extra progress line after a successful reply check is not printed. Both exit with the same status.
- Not tested on their own: services that end or are replaced between two checks of `verify` (tried once by hand: the process check failed,
  the other program received nothing); a reply after the limit; an HTTP error other than a redirect for the chat request; listeners that
  cannot be determined during `verify`; a failed check at the end of `deploy` or `switch` (that of `restart` is tested).

### 2026-12-26 — stages 6 and 7, findings and dispositions

Reviewed: 21f1fd0 against efef62c, by five fresh read-only contexts: Standards, Spec, old against new behaviour, security candidates,
and an independent check of every candidate. 56 findings, several of them the same; nothing high; no security finding above low.
Decided by the master under the user's advance acceptance of 2026-12-24, after two independent challengers had looked at every
proposal. The user has not reviewed them.

| Finding | Disposition |
|---|---|
| After a failed reply check `verify` no longer named the log file of the engine (medium) | Corrected for an HTTP error and for no answer in time, where the log can hold the reason |
| The test of a replaced listener ended at the process check and no longer reached the check that comes before a request with the valid key (medium) | Corrected: the listener now changes directly before that request; a round in which the engine ends by itself is added |
| No test turned red if the Gateway were not checked while the key file is missing, as row 10 demands (medium) | Corrected: a test with a missing key file and a Gateway that does not check keys |
| No coverage report table before the review (medium) | Added below, before the second review |
| Key file missing and saved files not intact: `status` did not say what to do if the key file cannot be found (medium) | Corrected: one more line with the `risu switch` command, that it stops the running services and that the keys handed out earlier become invalid |
| `verify` no longer named a next command when a service has ended, as `main` did for Basalt | Corrected for every Inference Engine: `risu restart` when both services have ended and no other program holds a port; otherwise `risu status`, which also looks at the saved files |
| `status` of a stopped Deployment with a missing key file did not say that `risu restart` creates a new key | Corrected: the same two lines as with running services |
| Rows 6, 10 and 12, and the reason when the processes cannot be read: assertions missing | Corrected |
| Sentences in comments and in `tests/README.md` that were not exact, an unused import | Corrected |
| Another version of Basalt that is already installed (medium, uncertain) | Known limit, below |
| `risu key` with a missing key file; the message about a new key when the start fails afterwards; the copy of the key that the running engine uses | Notes in T-0020 |
| An open Gateway at the end of `deploy`, `switch` or `restart` has no next command | AC-19, in T-0015, T-0017 and T-0019 |
| Running the script by hand with other ports than the saved ones; which variables a child process gets | Not changed: the CLI always uses the saved ports; keys and tokens reach no child process this way |
| Parts of the checks that nobody calls with other values yet; repeated text in tests; how `report` builds its lines; long answers | Not changed: the interface of T-0015, readability, one common way for fact lines; answers come from the Deployment's own engine |

**Known limits, added.** Those about who listens and about services that change during the checks are the same for the other Inference
Engines (T-0012).

- Who listens is checked immediately before each request; checking and connecting are two steps, as T-0007 says. After the last answer
  who listens is not checked again.
- If the services change during the checks, the result of that run can be incomplete. Another `status` tells. The message can say that no
  request was sent although one was sent and got no answer; the same for every Inference Engine.
- An answer that ends before it is complete counts as no answer.
- Another program that uses the port number of the Inference Engine on another address counts as holding the port.
- RISU uses a Basalt that is already installed whatever its version is. The checks need `/props` with the name and the path of the model, not
  escaped. The public sources of v0.6.0, v0.6.1, v0.9.0, v0.10.0 and v0.11.0 have both fields and write them unescaped (read, not run). With a
  Basalt that differs in this, the operation exits 1 and leaves the services running.
- A model path that is not written tidily, two slashes for example, counts as another model if the file has been removed since it was
  loaded. The next command stays right.
- While a network disk that holds the model does not answer, `status` can wait for it, for every Inference Engine.
- `deploy` with equal settings stops an engine that is too busy to answer and loads it again, until T-0017.
- If it cannot be told who listens, `verify` gives the reason in other words than the other Inference Engines.
- Corrected record: for a key file that cannot be read, `risu restart` is refused also after T-0020. That ticket covers unusable contents.

### 2026-12-26 — stage 5, coverage report table

Measured on Linux at 40732fa, clean tree, with the 16 affected test files of the section "affected tests and end to end" below:
`cli.py` 97 % (not run: 109-110, 219, 227, 646, 785-786, 806, 812, 818, 825, 835, 843), `deploy.py` 98 % (92, 138, 142, 148, 157, 210,
616). None of these lines comes from this ticket. The remote script has no coverage number. In the third column, HS is
`test_honest_status.py`; its two Basalt tests are D
(`test_basalt_status_and_verify_ask_the_running_engine_…`) and E (`test_basalt_status_and_verify_say_which_part_of_the_key_check_failed_…`).

| # | Seam | Tests | Acceptance criterion | Uncovered, and why |
|---|---|---|---|---|
| 1 | CLI | `test_deployment.py`, Basalt | AC-34, AC-35, AC-37 | — |
| 2 | CLI, D | HS D | AC-34, AC-37 | A control character in the path: known limit |
| 3 | CLI, D | HS D | AC-34, AC-35, AC-37 | — |
| 4 | CLI and files on the host, D | HS D | one configuration file per start | — |
| 5 | CLI, D | HS D | AC-34 to AC-37, D2 | 502 and 504 of the Gateway: same condition as 503. No answer to the model list with the valid key, to a wrong key at the port of the engine and outside the API: same code as other requests without an answer |
| 6 | CLI, D | HS D; `test_shortened_limits.py` for a reply after the limit; `test_basalt.py` for an HTTP error | AC-37 | — |
| 7 | CLI, D | HS D; `test_own_processes.py` for a listener that is replaced or ends during the checks at the end of `restart`, the same function as `verify` | AC-34, AC-35, AC-37, AC-59 | `status` whose services end while it asks: only that it does not call this "no answer" (`test_shortened_limits.py`) |
| 8 | CLI, E | HS E | AC-35, AC-37 | — |
| 9 | CLI, E | HS E | AC-34, AC-37 | An engine that refuses a wrong key with 403: same condition as 401 |
| 10 | CLI | `test_key.py`, the two tests of Basalt's key file; the function of the CLI in `test_parse.py` | AC-34, AC-35, AC-37 | An empty key file with `status` and `verify`: same state as a missing one. The next command of `verify` for unusable contents, stopped services with a missing key file, and a missing key file with saved files that are not intact: only the function of the CLI, in `test_parse.py` |
| 11 | CLI, E | HS E | AC-34, AC-35 | `status` with another program on the port of the Gateway: same function as for the engine; during `restart` in `test_own_processes.py` |
| 12 | CLI | `test_a_basalt_restart_goes_on_without_the_operator_and_is_recorded` | AC-36 | — |
| 13 | CLI | `test_a_restart_in_progress_keeps_other_operations_out_until_it_is_ended` | AC-34, AC-36 | — |
| 14 | CLI | `test_the_commands_work_on_a_v010_deployment_and_keep_its_key`, Basalt | the last criterion | — |
| 15 | the action `limits` | `test_limits.py` | "No answer" | — |

Not tested on their own: who listens cannot be told in the middle of `status` or `verify`; another program that holds the port of the Gateway
when the checks begin (the check before each request is tested); a failed check at the end of `deploy` or `switch` (that of `restart` is tested). Real Inference Engines are not part of these tests.

**Corrections of the reviews**, each with its test first, or shown to turn red with a temporary change of the product code: the rows
marked "Corrected" above. Affected tests on Windows, no failure: `tests/test_parse.py` (27 passed), `tests/test_cli.py` (38),
`tests/test_basalt.py` (5), `tests/test_own_processes.py` (7), `tests/test_shortened_limits.py` (5), `tests/test_key.py` (12),
`tests/test_one_operation.py` (8), `tests/test_v010.py` (4), `tests/test_honest_status.py` (9, in two runs).

### 2026-12-26 — second review

One fresh read-only context, efef62c to 2fed412: nothing high, no security finding, 3 medium, 7 low. Decided by the master under the user's
advance acceptance of 2026-12-24; the user has not reviewed them. Changed: `src/risu/cli.py`, tests, comments and these records.

| Finding | Disposition |
|---|---|
| The line about `risu switch` named no Inference Engine, so that the command as typed was refused for Basalt (medium); it did not say that the running services stop | Corrected: the whole command, and what it does |
| `verify` named `risu restart` also while one service still ran, without a look at the saved files (medium) | Corrected: `risu status` in that case |
| The coverage report table has no numbers for `cli.py` and `deploy.py` (medium) | Added above the table |
| Stopped services: after the key file is restored, `status` names no next command | Not changed, decided in T-0012; one more assertion for saved files that are not intact |
| Comments and sentences here and in T-0020 that said more, or less, than the code does | Corrected above |

Besides the two differences named in part 4, Basalt also names its log file after a failed reply check. What part 4 calls tried by hand is
now tested at the end of `restart`. `tests/test_parse.py`: 27 passed on Windows; the tests with containers are in the next section.

### 2026-12-26 — affected tests and end to end

Commit 40732fa, clean tree, contains `main` at 21f1fd0. Later changes of the code: "review committee, round 1" below.

- **Affected tests**, one file after the other, each once, no failure: `uv run pytest <file>` on Windows, the same with `--cov=risu` on
  Linux (WSL). Passed on each of the two: `test_parse.py` 27, `test_cli.py` 38, `test_limits.py` 19, `test_deployment.py` 3,
  `test_honest_status.py` 9, `test_basalt.py` 5, `test_own_processes.py` 7, `test_shortened_limits.py` 5, `test_key.py` 12,
  `test_one_operation.py` 8, `test_v010.py` 4, `test_different_settings.py` 2, `test_downloads.py` 3, `test_secrets.py` 8,
  `test_own_scripts.py` 3, `test_right_deployment.py` 2; together 155. The full run is the final gate.
- **End to end**, the command line program, installed from the wheel of 40732fa in an environment of its own, on Windows, against
  throw-away containers with sshd, the stand-in for Basalt and the real Caddy; two scenarios, both passed:
  - A new Deployment: `deploy`, `status`, `verify`, `key`, `switch`, `restart` and `stop`. Seen: an ended engine, an error reply, a blank
    reply, another model and context than the saved ones, an engine that does not answer, a key file that is missing with running and
    with stopped services, a Gateway that does not check keys.
  - A Deployment that v0.1.0 had made: `status`, `verify`, `restart` and `stop`; its key was kept, and `status` says that the context
    of the engine that v0.1.0 started cannot be read.
  - Five next commands were run as printed (one `status`, one `stop`, three `restart`) and did what they say. `status` changed nothing on
    the host, `verify` left the services as they were, and only `risu key` printed a key.
  - The first run stopped at a check of the scenario itself, which expected log lines from the stand-in; the stand-in writes none. The
    check now looks at where the running engine writes, which is the file that the message names. Nothing in RISU changed, and both
    scenarios were run from the start.
  - A real Remote Host with the real Basalt was not used.
- **Security review**: [security-T-0013.md](../../.proj.specs/0001-trustworthy-deployments/review/security-T-0013.md).

### 2026-12-26 — review committee, round 1

Three reviewers on 11ce85a: two agree, one agrees after changes. The master checked the points and decided them under the user's advance
acceptance of 2026-12-24; the user has not reviewed them. Corrected, each with its test first:

- The configuration file of a start is now `run/engine-config/XXXXXX.json`, instead of the place in the plan above, in a directory of
  RISU's own that only root can open. The next start and `stop` delete only files there; everything else in `run/` stays. No release has
  used the earlier place. Test: two other files with similar names in `run/` are still there after `restart` and after `stop`
  (`tests/test_honest_status.py`, test D). A first correction, 0f4f124, only changed the name; one reviewer pointed out that a name chosen
  by the Operator could still match. After the second, f9a6dc6, the same reviewer asked for one more: if the directory is a link to another
  place, nothing is deleted there (same test). Every delete, overwrite and rename of this ticket was then compared with `main`; none
  deletes or overwrites a file outside this directory that `main` leaves alone.
- Stopped services, a missing key file and another program on a port: `status` first says that the other program has to be dealt with, as
  it does when partly running (`tests/test_parse.py`).

Affected tests on Linux (WSL), one file after the other, no failure: `tests/test_parse.py` 27 on 0f4f124;
`tests/test_key.py` 12 on f9a6dc6; `tests/test_honest_status.py` 9 after the last correction. The other affected files, Windows and the
end-to-end scenarios were not run again after these corrections; the final gate runs every test on Linux.

**Known limits, added.**

- If the configuration file of the running engine cannot be read, because it was moved away for example, the context is not compared.
  `status` says so, `verify` does not. The saved context can then differ from the running one, because the settings were put back by hand,
  or because a `switch` was interrupted after it had saved the new settings and before it stopped the old services.
- A reply of nothing but white space outside ASCII, such as the full-width space, counts as an answer. Of several contents in a reply the
  first one counts.
- If the engine has ended, the key file is missing and the Gateway ends during the same `verify`, the `risu restart` that `verify` names
  comes without the sentence about the new key. `status` has it.
- With a missing key file and a model file that is damaged, the second line of `verify` still names `risu restart`; the first line points
  to `risu status`, which looks at the saved files. Noted for T-0015, which delivers AC-59 for the `restart` of Basalt.
- The Basalt script needs Bash 4.4 or later (`mapfile -d`). Ubuntu 18.04 has 4.4.

### 2026-12-26 — real Remote Host

Run and reported by the master, on a rented host that has been deleted since: Ubuntu 22.04, RTX 5090, Basalt v0.10.0, a Basalt model of
Gemma 4 12B, RISU at 11ce85a. The master had put one Ubuntu package into the cache of the host before, because the address that RISU
pins no longer has it; this has nothing to do with this ticket. The corrections after 11ce85a were not run on a real host.

- A Deployment of v0.1.0, then upgraded: 80 checks passed. A first `deploy`: 76 passed. Among them: `status` and `verify` change no file,
  20 conversations at the same time, a look during a `restart`, the Gateway ended, a saved context that had been changed, a key file that
  was missing and then restored, `stop`, a `restart` after `stop`, no key in any output.
- Three checks of each run did not pass, because the script of the test named the wrong process and ended no engine: the process ids were
  the same before and after, so "running" was the right answer. They were replaced by the checks below: 25 passed, one did not.
- The real Basalt has two processes. When the child process (`bin/basalt`) ends, `/props` answers 503: `status` says that the state cannot be
  determined, with HTTP 503 and the commands to look again or to restart, and exits 1; `verify` names the model check, without a next
  command. When the listening process (`serve.server`) ends, `status` says partly running and names `risu restart`; `verify` names the process
  check and `risu status`. `restart` repaired both. After `stop` no process was left and the memory of the GPU was free.
- The one that did not pass: the script expected a next command from `verify` also after 503. RISU does not promise that, for no Inference
  Engine. No change.

### 2026-12-26 — final gate

Released by the master for d3367eac6a888c5fc1c1bdc32311faae8597be92, clean tree, contains `main` at 21f1fd0. Both parts on that commit, one
after the other, each once:

- Linux (WSL), all tests: `uv run pytest -n 1 --cov=risu --cov-report=term-missing`: 294 passed, exit 0. Coverage: `cli.py` 98 % (not run:
  109-110, 219, 227, 646, 818, 835, 843), `deploy.py` 98 % (92, 138, 142, 148, 157, 210, 616), `transport.py` 98 %, `preflight.py` and
  `terminal.py` 100 %, total 98 %.
- Windows, the Operator's side: `uv run pytest -n 1 tests/test_cli.py tests/test_core.py tests/test_parse.py tests/test_remote_text.py
  tests/test_terminal.py`: 188 passed, exit 0.

The review committee does not agree on two rare cases, both about the directory of the configuration files when it, or the directory above
it, is a link to another place: one reviewer asks for changes, two agree to merge. The user decides. Until then nothing is merged, and a
change of the code needs a new gate.

### 2026-12-26 — merged

The user decided to merge the present version and to keep the two remaining cases as known limits:

- RISU cleans the directory of its configuration files (`run/engine-config/`) only if that directory is not a link. If the directory above it has been
  replaced by a link to another place, files there that look like those of RISU can be removed.
- RISU expects that no other account can write to its directories below `/workspace/basalt-llm`. If one of them has been replaced by a link to a
  place where another account can write, the content of a file there is not protected.

Both need somebody with root rights who replaces a directory of RISU by a link. RISU never does that.

Merged into the local `main` at 4908f05 with `--no-ff`; not pushed. The user authorised local merges for T-0010 to T-0019 on the condition of a review
against the global context, a committee of several models and a complete test run. Two of three members agreed; the user decided the open point. The code
and tests on `main` equal the gated commit d3367ea (294 tests on Linux, 188 on Windows), so the suite was not run again.
