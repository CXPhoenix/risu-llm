---
id: T-0010
title: "`deploy` refuses different settings and prints the `switch` command"
epic: 0001-trustworthy-deployments
status: done
blocked_by: [T-0009]
---

## Context

The Operator should never replace a model by accident.

Terms and criteria: [spec](../../.proj.specs/0001-trustworthy-deployments/spec.en.md),
[matrix](../../.proj.specs/0001-trustworthy-deployments/traceability.md).

## Deliverable

`deploy` with settings that differ from the saved ones exits 1, changes nothing, lists each difference and
prints a `risu switch` command that is ready to paste. The API model name is kept unless a new one is given.

## Acceptance criteria

Brackets name the part of a criterion that this ticket delivers; other tickets deliver the rest.

- [ ] AC-01 (no model named)
- [ ] AC-02
- [ ] AC-06
- [ ] AC-09 (kept values and local rejection)
- [ ] AC-64 (the printed `risu switch` command)
- [ ] AC-67 (complete order)
- [ ] A healthy v0.1.0 Deployment of each Inference Engine keeps working.

Matrix rows (counted from the top of each section, header excluded): section 1: 2, 10, 13, 15, 21; section
3: 3, 4, 6, 7, 8, 10, 14, 17, 18, 19, 20, 21, 24, 25; section 7: 5.

### Settled in this ticket

These fill gaps of the spec.

- Only options sent with the command count, never variables of the Remote Host's own environment.
- `switch` without a model is rejected locally, as in v0.1.0.
- `HF_ENDPOINT` and the inputs `RISU_*_SECONDS` are not options of a Deployment. The variables that are
  options are excluded by name; the rest of the environment stays.
- A refused `deploy` leaves the records of the last operation as they were.
- The commands that messages suggest can be pasted into PowerShell; for `cmd.exe` a sentence says how to change the quotes
  (T-0009).
- The comparison that tells whether model and executable are intact is written here, by the rule in the design of T-0009.
- `model_files` holds file names only, and the `switch` of v0.1.0 carries it over to the settings of another model. The record gets the path it
  belongs to; a record without that path, or with another one, counts as no record. The format may change: no release has it yet.
- Size and time of a file do not prove that its content is the same. Messages do not claim more than that.
- In the settings of Basalt the value of `LOCATION` can take two lines when the target of a link has a line break in its name.

## 給使用者（zh-TW）

**這張票做什麼：** 避免不小心換掉模型：設定不同時，`deploy` 拒絕並告訴你該用哪個 `switch` 指令。

**做完之後：** 會列出每一項差異，並印出可以直接貼上的指令；沒有指定名稱時，API 模型名稱保持不變。

## Comments

### 2026-12-22 — breakdown approved

The user approved the breakdown of the epic into 28 tickets and the differences D1 to D6 in the master
session, after two rounds of review by an independent challenger and Codex. The corrections of the second
round were applied without a third review.

Merges one after another with T-0011 and T-0012, which touch the same code.

### 2026-12-23 — additions after T-0001

Decided by the master under the user's advance acceptance of 2026-12-22, from the reviews of T-0001: the
last item under "Settled in this ticket". No criterion and no dependency changed.

### 2026-12-23 — additions after T-0005

Decided by the master under the user's advance acceptance of 2026-12-22, from the reviews of T-0005: the last 2 items
under "Settled in this ticket". No criterion and no dependency changed.

### 2026-12-23 — additions after T-0006 and the plans of T-0007 and T-0009

Decided by the master under the user's advance acceptance of 2026-12-22: the last item under "Settled in this ticket". No
criterion and no dependency changed.

### 2026-12-24 — additions after T-0009

Decided by the master under the user's advance acceptance of 2026-12-22: the last 3 items under "Settled in this ticket". No
criterion and no dependency changed.

### 2026-12-24 — test plan table and decisions (stage 5)

Decided by the master under the user's advance acceptance of 2026-12-24, after an independent challenge of the plan. Scope,
criteria and order do not change.

**Decisions.**

1. `deploy` compares engine, model, name, context and, for llama.cpp and vLLM, parallel slots, right after the check of the
   ports and before the key file, the record, any installation and any download. Basalt compares in Bash without Python.
2. A `deploy` with equal settings starts from the saved settings. llama.cpp and vLLM keep the saved executable and its extra
   arguments; Basalt uses the saved model file without a look-up and without a download.
3. When such a `deploy` has to start the Inference Engine, the saved model and executable have to be intact. Otherwise it exits
   1, stops no service and names the way forward. Until T-0017 this holds for every equal Basalt `deploy`, which restarts.
4. The states of the saved model are *missing* (the path that would be loaded cannot be read), *moved* (only for a model on the
   Remote Host with a recorded location: the path can be read but leads elsewhere), *changed* (other size or time) and *intact*;
   those of the executable *missing* and *intact*. A local Basalt file that was moved and linked back is *moved*, as for llama.cpp
   and vLLM, and asks for a `switch`. (Amended at stage 6.)
5. When the saved path cannot be read and the command names that path, the message says that the file has to come back before the
   same command is given again, that a running service should not be stopped before then, and how to name another model. For a
   downloaded model it says that `switch` downloads it again. (Amended at stage 6.)
6. When it cannot be told whether a service runs, `risu stop` is named as if one ran.
7. A v0.1.0 Basalt record without a source: a path that leads to the saved model, or the repository and file that its path
   gives, both count as the same model.
8. Options of a Deployment that are not read from the Remote Host's environment any more, by `deploy`, `switch`, `status`,
   `verify`, `restart` and `stop`: `MODEL_SOURCE`, `MODEL_REPO`, `MODEL_FILE`, `MODEL_NAME`, `HF_REVISION`, `LOCAL_MODEL_PATH`,
   `VAULT_MODEL_PATH`, `INFERENCE_ENGINE`, `CTX_SIZE`, `PARALLEL`, `PUBLIC_PORT`, `PRIVATE_PORT`, `GATEWAY_KIND`, `GATEWAY_BIND`,
   `OPENAI_BASE_URL`, `CLASS_LLM_BASE_URL`, `N_GPU_LAYERS`, `VLLM_KV_CACHE_GIB`, `VLLM_GPU_MEMORY_UTILIZATION`,
   `BODY_LIMIT_BYTES`, `CONNECT_TIMEOUT_SECONDS`, `RESPONSE_TIMEOUT_SECONDS`, `SHUTDOWN_GRACE_SECONDS`, `SPEC_MODE`,
   `DRAFT_MODEL_PATH`, `DRAFT_LENGTH`, `MMPROJ_PATH`. Saved values stay in use. An Operator can no longer set other ports, the
   kind, address and limits of the Gateway, a public URL, GPU layers, vLLM memory limits, speculative decoding or mmproj; the
   user has been told. These stay: `LLAMA_SERVER_BIN`, `VLLM_BIN`, `BASALT_HOME`, `EXPECTED_CPU_ARCH`, `CADDY_VERSION` and its
   checksums, `CLASSROOM_TEST_MAX_TOKENS`, `HF_ENDPOINT` and `RISU_*_SECONDS`. Exception to "saved values stay": `switch` does not
   keep speculative decoding and mmproj, which only variables of the Remote Host could set; T-0018 has decided not to change that.
9. A line break in `LOCATION` is written and compared as a space.
10. The message of a full disk stays a known limit (T-0004).

**Known limits.**

- Until T-0015, a first Basalt `deploy` that fails after it saved its settings leaves them in place, and a later `deploy` with
  other settings follows AC-06. After a failed Basalt `switch` the comparison uses the settings of that `switch`.
- A given value that is itself invalid is listed as a difference; the `switch` command then says what is wrong with it.
- Two values that differ only in a tab or a line break look the same in the list.
- Files for speculative decoding and mmproj are not part of the comparison for *intact*.
- Text that the login shell of the Remote Host prints could be read as a result if it is exactly such a line.
- A `BASALT_HOME` of the Remote Host still comes before the saved folder.
- A path that was linked to an unusable file is *moved*: after `stop`, the printed `switch` is refused until the path is right.
- The specification does not cover a v0.1.0 Basalt model that was requested by repository: no commit is saved, so the printed
  `switch` names the path. After it, the earlier `deploy --repo` counts as another source, and the `switch` printed then has no
  revision and loads the current `main`.
- The location of a v0.1.0 Basalt model is not recorded; `deploy` says that it could not compare it.
- The list of differences hides the key that the key file holds now and every key in the format of RISU, no others. The check for
  the Hugging Face token covers the options of the run, not values that were saved earlier.
- For Basalt, that a requested path is not given to another program covers the comparison of `deploy`. The step that saves the
  settings is as on `main`.
- When the saved executable is there but cannot run, `deploy` stops no service and gives the reason, but does not name `prepare`
  and `switch`. (Changed on 2026-12-27 in T-0014: the message of both `deploy` and `restart` names them.)
- When neither the saved nor the newly named model file can be read, the printed `stop` succeeds and the `switch` after it is
  refused. The message says that the service is gone until a `switch` completes.
- llama.cpp and vLLM: when the saved path leads elsewhere now, and `deploy` names the file that it led to before, the printed
  `switch` names the saved path. The message says that it loads what this path leads to now. Basalt lists the model as different.
- The saved files are checked once. An Inference Engine that ends between this check and the start loads the file that is there.
- When the files are not intact and the engine ends or hangs during a `deploy` with equal settings, recovery starts it again or
  waits for it again. Only an engine that runs is certain to be left alone.
- A v0.1.0 Basalt record says nothing about its source. When the model was given as a path inside the download folder of RISU,
  the first equal `deploy` or `restart` records it as a download; a later `deploy` with that path is then listed as different,
  and the printed `switch` accepts it.

**Test plan table.** "Unchanged" means files, folders and permissions below `/workspace` and the ids of the service processes.
Two new containers: one for rows 4 to 8 and 11, one for rows 9 to 11. `tests/ssh_host/` does not change.

| # | Criterion (matrix) | Seam | Test | Expected result | Must turn it red |
|---|---|---|---|---|---|
| 1 | AC-09 (3: 17) | CLI, local | `--revision` without `--repo`, `deploy` and `switch` | exit 2, no connection | the option ignored |
| 2 | AC-06, AC-64 (3: 3, 6, 7, 8, 19) | output of the CLI, local | the message for each kind of difference; commit or path; running or stopped; each state of model and executable; engine differs without a model; values that cannot go into a command; lines that are not complete results | the command is exact and ends its line, or words take its place; other lines are shown as text | values of the Remote Host quoted; `stop` left out |
| 3 | AC-64 | shell, local | the existing paste test, with a `switch` command | PowerShell and sh receive the same arguments | other quoting rules |
| 4 | AC-01, AC-02, AC-67 (1: 2; 3: 24; 7: 5) | CLI, llama.cpp | options in the Remote Host's environment; no model named, with and without a foreign process; then a first `deploy` | the port first, then the missing model, unchanged; `class-llm`, 8192, 18081 | the environment read; refusals 6 and 7 exchanged; a folder before the refusal |
| 5 | AC-06, AC-67 (1: 10, 13, 15; 3: 3, 14) | CLI, llama.cpp | each setting different, the other source, an unusable key file at the same time; services healthy, stopped, only one running; the running model equals the requested one but not the saved one | exit 1, differences listed, unchanged | the key file checked first; the running state decides |
| 6 | AC-06, AC-09 (3: 6, 18, 20, 21) | CLI, llama.cpp | deployed with an older revision while `main` is newer: `deploy` without and with it, the printed `switch`, `switch --name`; saved `main` and the commit given | the same process and no request to the hub; the older revision, name and parallel slots stay; `main` stays saved | a missing revision taken as `main`; the commit replaces the saved name |
| 7 | decision 2 | file on the host, llama.cpp | another `llama-server` prepared, `deploy` again | exit 0, saved executable unchanged | a program recorded that did not load the model |
| 8 | AC-06 (1: 21; 3: 4, 7, 8, 10) | CLI, llama.cpp and vLLM | other engine with and without a model; local file replaced, link moved; a recorded file of a vLLM folder replaced, one added; an open Gateway | refused, unchanged; `stop` first where needed, and the printed commands work; an added file changes nothing; the Gateway still runs | only the path compared; the open Gateway stopped first |
| 9 | AC-01, AC-06, AC-67 (1: 2, 10, 13; 3: 3, 10, 14) | CLI, Basalt, no system-wide Python | the cases of rows 4, 5 and 8; other `--parallel`; a requested path that contains the key; a link target with a line break | the same; `--parallel` is no difference; no key and no command in the output; an equal `deploy` exits 0 | Python needed; the model replaced |
| 10 | AC-09, decision 2 (3: 6, 18, 20) | CLI, Basalt | the cases of row 6 | no request to the hub, the same file loaded | `main` fetched again |
| 11 | decision 3 | CLI, llama.cpp and Basalt | equal settings, but the saved file replaced or the executable gone; engine running or stopped; key file changed | llama.cpp without a restart exits 0; otherwise exit 1, services go on, `stop` (when running) and `switch` named | a service stopped before the refusal; another executable used |
| 12 | last criterion, AC-06 (3: 25) | CLI, existing v0.1.0 test, 3 engines | the same `deploy` after `main` has moved | the older file is still loaded; what could not be compared is named | a missing fact taken as a difference |
| 13 | "Settled": `model_files` | file on the host, existing test | a record that belongs to another path, the same `deploy` | equal, exit 0 | size and time of another model compared |

### 2026-12-24 — adjustments during stage 5

Decided by the master under the user's advance acceptance of 2026-12-24, after all plans of the batch were compared.

- Only a refusal under AC-67 leaves no record of the operation. A `deploy` with equal settings that is refused because the saved
  model or executable is not intact writes one, before folders and any installation.
- Before such a `deploy` starts the Inference Engine of llama.cpp or vLLM, the saved executable passes the checks that a first
  `deploy` makes, before a service is stopped. When nothing has to start, the check is not made and the services stay.
- *Missing* does not cover an executable that is there but cannot run; this ticket does not try it for the comparison. (Corrected on
  2026-12-27 in T-0014.)
- The commands of AC-59 (`prepare`, `stop`, `switch`) come from one function of the CLI, for T-0012, T-0014 and T-0018.
- Difference from `main`, on purpose: a `deploy` with equal settings that has nothing to start no longer checks the saved model
  file and executable (AC-03). `main` checked them every time and exited 1 when the check failed. Such a `deploy` exits 0 without
  saying that a file is gone, and restarts only the Gateway. When it fails afterwards and the files are not intact, the Inference
  Engine that it did not restart keeps running.
- An option whose value contains the Hugging Face token of the run is refused before a connection, for `deploy` and `switch`. This
  covers the five text options: `--model-path`, `--repo`, `--file`, `--revision` and `--name`. When a value of another option is
  rejected, the message hides the token.
- For Basalt a requested path is the saved model when both are the same file and the saved model is intact. The requested path is
  not given to another program.
- For a downloaded Basalt model the file that will be loaded is checked, also after it was moved and linked back.

### 2026-12-24 — stage 5, coverage report table

Updated after stage 6. Commit 2c67aba, clean tree, Linux: `uv run pytest -n 0 --cov=risu --cov-report=term-missing` with the
18 test files that this ticket affects: 258 passed, exit 0 (248 at ec3308e, before the reviews). Windows, one process, 15 files at
b916eed, the same product code except for one comment: 119 passed. The full run is the final gate. Left out until then:
`test_prepare.py`, `test_transport.py`, `test_exec_record.py`, `test_coverage.py`. `classic` and `basalt` below are the two functions of `test_different_settings.py`.

| Seam | Tests | Measured coverage | Acceptance criterion | Uncovered, and why |
|---|---|---|---|---|
| CLI before a connection (row 1; token, added at stage 6) | `test_a_revision_without_a_repository_is_rejected_before_connecting`, 2 commands; `test_a_value_holding_the_hugging_face_token_is_rejected_before_connecting`, 2 commands with 5 options; `test_a_rejected_value_holding_the_hugging_face_token_is_not_shown`, 3 options | `cli.py` 97 %, `deploy.py` 97 % | AC-09; AC-49 for the output | none |
| Messages of the CLI (rows 2, 3) | the 8 new tests of `test_parse.py`; `test_the_commands_in_messages_can_be_pasted_into_a_shell` | as above | AC-06, AC-59, AC-64 | cmd.exe runs only on Windows, not in the Linux part of the gate |
| First `deploy` (row 4) | `classic`; `basalt`; `test_deployment.py`, 3 engines | remote scripts have no number | AC-01, AC-02, AC-67 | The host's variables are proved with the name, model, context, port and parallel slots, not with all 27 |
| Different settings, llama.cpp and vLLM (rows 5, 8) | `classic` | as above | AC-06, AC-67 | It cannot be told whether a service runs: only the message has a test |
| Equal settings and kept values, llama.cpp and vLLM (rows 6, 7) | `classic` | as above | AC-06, AC-09; decision 2 | The real Hugging Face Hub |
| Basalt without a system-wide Python (row 9) | `basalt` | as above | AC-01, AC-06, AC-67; AC-46 for the arguments of processes | **Less than the approved plan:** the running model equals the requested one but not the saved one: the comparison does not look at processes; an open Gateway of its own while the settings differ: T-0017 |
| Equal settings and kept values, Basalt (row 10) | `basalt` | as above | AC-09; decision 2 | The real Hugging Face Hub |
| Saved files not intact (row 11) | `classic`; `basalt` | as above | AC-59; decision 3 | An executable that is there but cannot run, for Basalt: T-0017. The incomplete vLLM folder was added after the committee |
| v0.1.0 (row 12) | `test_the_commands_work_on_a_v010_deployment_and_keep_its_key`, 3 engines | as above | AC-06; last criterion | A v0.1.0 Deployment of a model on the Remote Host |
| Record of the model files (row 13) | `classic` | as above | "Settled" | none |

Missed lines: `cli.py` 61-62, 164, 172, 417, 535-536, 568, 575, 585, 593; `deploy.py` 88, 124, 128, 134, 143, 196, 434;
`transport.py` 102, 107, 116, 164, 168. None was added by this ticket.

Slices were seen to fail before their code was written. These assertions passed at once, because earlier slices or `main` had
already made them true:

- Row 3, the paste test: proved with a temporary change that breaks the quoting.
- Row 12 for Basalt, the older file is still loaded: proved afterwards with the older script.
- Row 6 (`main` stays saved when the commit is given, and another revision is a difference; also for Basalt, row 10), row 7 and
  row 13: proved at stage 6, each with one temporary change of the script; all six changes made the test fail.
- Not proved by a failure: for llama.cpp and vLLM, the open Gateway and the other engine of row 8, the saved vLLM executable of
  row 11, a download named by its path, the host's `PARALLEL`; for Basalt, the missing model, the port before the missing model, an
  unusable key file, only the Gateway running, the path with the key, the stopped services and `--parallel` of row 9.
- The engine that recovery leaves alone (stage 6) has a test for llama.cpp, not for vLLM; both use the same code.

### 2026-12-24 — stages 6 and 7, findings and dispositions

Reviewed: 32790c0 against d239a5a, by five fresh read-only contexts: Standards (23 findings), Spec (12), old against new behaviour
(16), security candidates (13) and an independent check of the candidates (4 more). Nothing high. Decided by the master under the
user's advance acceptance of 2026-12-24, after two independent challengers had looked at every proposal. The user has not reviewed
them. Security report: [security-T-0010.md](../../.proj.specs/0001-trustworthy-deployments/review/security-T-0010.md).

| Finding | Disposition |
|---|---|
| When a `deploy` with equal settings fails after its checks and the saved files are not intact, recovery ended an engine that it could not start again (medium) | Corrected: that engine keeps running, and it is not verified a second time |
| A changed key together with files that are not intact gave a fixed sentence without the commands (medium) | Corrected: refused earlier, with the same report as every other case |
| The words for *moved* and *missing* did not fit a removed or a replaced link (medium) | Corrected: decision 4 |
| The advice to keep the service and the command `risu stop` stood next to each other (medium) | Corrected: decision 5 |
| A value that contains the Hugging Face token was listed for some engines (medium) | Corrected: refused before a connection, all engines |
| No test ran `deploy` with another recorded revision, or with the saved commit while the saved name is `main` (medium) | Tests added, both engine families |
| Row 9 of the test plan was not complete for Basalt, and the coverage table did not say so (medium) | Three cases added; the other two are named in the coverage table |
| Messages claimed that a file was replaced, although only size and time are compared | Corrected |
| "Not deployed yet" stood next to "there is another Deployment" | Corrected |
| `--parallel` has no effect on Basalt, and the help did not say so | Corrected in the help and README |
| The coverage table named `PARALLEL` without a test, and no test for cmd.exe | Test extended, table corrected |
| `--repo` with a blank around it was refused the second time | Corrected |
| Wording of `SOURCES.md`, help of `switch`, two dead branches, one repeated test step, outdated comments, `tests/README.md` | Corrected |
| `switch` drops speculative decoding and mmproj; the limits of v0.1.0 Basalt records; keys of another format | Known limits, or decision 8 |
| An open Gateway of its own while the settings differ, for Basalt | T-0017 |
| The refusal for files that are not intact says that nothing changed, although it writes the record of the operation | Kept; T-0026 shows that record |
| A result line that the scripts never send for other commands ends them with an error | Kept: known limit on the text of the login shell; T-0014 has been told |
| Values of the Remote Host in explanations; an engine name of the Remote Host in a sentence | Kept: AC-64 describes the change in words |
| Size and time as the only comparison; reads that wait for the storage; `main` stays saved when the commit is given | Kept: "Settled" and AC-09 |
| Empty values count as not given; long file names that look like a key are hidden; settings without context or parallel slots | Kept: as on `main`, or not written by any version |
| Notes on names, parameter lists and repeated lines; one sentence in the message of commit 37f7168 | Kept |

### 2026-12-25 — second review of the corrections

One fresh read-only reviewer read 32790c0..b916eed: nothing high; one medium finding, that the coverage table was not updated yet.

| Finding | Disposition |
|---|---|
| The coverage table did not name what this section and stage 6 say about it (medium) | Corrected above |
| The test of an engine that recovery leaves alone did not show that recovery ran | Assertion added |
| Two sentences of the security report did not match its content | Corrected |
| An engine that ends or hangs during such a recovery; both model files unreadable; a saved link that leads elsewhere; one check of the files | Known limits |
| The word "changed" in the line that names `stop` after the file came back | Kept: approved text, and the first line sends the Operator to the new message |
| Known limits that described more than guaranteed behaviour | Reworded |

### 2026-12-25 — stage 8, end-to-end

Surface: the installed `risu` command on Windows, at 2c67aba, against one local sshd container for each Inference Engine. The engines
and the model hub are stand-ins; no real Remote Host and no real engine was used here. A temporary script outside the repository
drove it: 3 passed, exit 0.

| Step | llama.cpp | vLLM | Basalt |
|---|---|---|---|
| `deploy` without a model on an empty host | exit 1, asks for a model | the same | the same |
| First `deploy --name course`, then the same `deploy` without the name | exit 0 both times; the engine process stays | the same | exit 0 both times; the services restart (until T-0017) |
| `deploy --context 4096` | exit 1; files, permissions and processes unchanged; one difference listed | the same | the same |
| The printed `switch`, pasted into PowerShell as it is | exit 0; key and name stay | the same | the same |
| The refused `deploy` again, `status`, `verify` | exit 0 | exit 0 | exit 0 |
| `deploy` with a local model file, then the printed `switch` pasted | exit 1, then exit 0 and the local file is loaded | not run | as for llama.cpp |
| The same `deploy` while that file is gone, and after it came back | exit 1, says to bring the file back first; then exit 0 | not run | as for llama.cpp |

### 2026-12-25 — review committee, round 1

Three reviewers read 8369b25: two agreed, one agreed after changes. The master checked every point and decided under the user's
advance acceptance of 2026-12-24.

| Finding | Disposition |
|---|---|
| The comparison of a requested Basalt path (AC-46) | Corrected, at the root after the second look: the path is not an argument of any process, whether the file exists or not; the record of processes in `basalt` proves it. Red first |
| A saved vLLM model folder without a record of its files counted as intact when it was empty, and the Gateway was stopped before the start failed | Corrected, at the root after the second look: a folder without a record of its files gets the check of a first `deploy`, and is *missing* when it fails. The refusal comes before a service is stopped, and recovery leaves a running engine alone. `classic` proves both. Red first |
| A `deploy` that starts no engine said that the model had been checked | Corrected: it names only the Gateway |
| The advice for a missing Basalt program did not say that `switch` downloads it | Corrected |
| The refusal without a model could treat "cannot be told" about the other Deployment as "none" | No change: it cannot be reached. `risu_select` calls `risu_refuse_other_running` first (`settings.sh`, lines 115 and 55), which ends the command in that case |
| The message about a wrong value of `--context`, `--parallel` or `--engine` | Corrected after the second look: it hides the token of the run. Red first |
| An executable that is there but cannot run | Known limit |
| A `BASALT_HOME` of the Remote Host that is wrong, with no other installation | Kept: `switch` fails and gives the reason |
| The security report claimed more about keys in the environment than is true; README on another engine without a model | Corrected |

After these changes, Windows, two processes: `test_different_settings`, `test_parse`, `test_right_deployment`, `test_v010`,
`test_cli`, `test_basalt`, `test_deployment` and `test_key`: 85 passed, exit 0; after the last change of the
check of a vLLM folder, `test_different_settings` and `test_v010` again: 6 passed, exit 0. The line numbers of the coverage table are those of
2c67aba. Linux and the full run follow in the final gate.

### 2026-12-25 — final gate

Clean tree, commit ed9fd05c1977af8b0d29a9853eafb4e728814b4d, two processes on each side because of the free memory:

- Linux, all tests: `uv run pytest -n 2 --cov=risu --cov-report=term-missing`: 274 passed, exit 0. Coverage: `cli.py` 98 %,
  `deploy.py` 97 %, `transport.py` 98 %, `preflight.py` and `terminal.py` 100 %, total 98 %.
- Windows, the Operator's side: `uv run pytest -n 2` with `test_cli.py`, `test_core.py`, `test_parse.py`, `test_remote_text.py` and
  `test_terminal.py`: 180 passed, exit 0.

A short test on a rented machine, run by the master at 8369b25 (Ubuntu 22.04, RTX 5090): llama.cpp and Basalt updated from v0.1.0,
and a first `deploy` of vLLM, all passed. The changes made after 8369b25 were not run on a real machine.

READY TO MERGE at ed9fd05c1977af8b0d29a9853eafb4e728814b4d

### 2026-12-25 — merged

Checked on a rented machine with an RTX 5090 (Ubuntu 22.04) with the product of 8369b25: Basalt v0.10.0 and llama.cpp as Deployments of
v0.1.0 from PyPI that were then upgraded, and vLLM 0.24.0 as a first `deploy`, each with a Gemma 4 model. Seen with each engine: no
model named; equal settings again; other settings refused with the host unchanged; the printed `switch` run as printed;
the token of a run inside an option; a model behind a link that disappears and comes back; `deploy` after `stop`; the key
unchanged; nothing left after `stop`. 148 checks passed. One counted as failed because the check itself gave a path without the
ending that llama.cpp needs; it was repeated and passed. The corrections after 8369b25 were checked in containers only.

Merged into the local `main` at 4a902a3 with `--no-ff`; not pushed. The user authorised local merges for T-0010 to T-0019 on the condition of a
review against the global context, a committee of several models and a complete test run. All three members agreed, one after
corrections of the code. The code and tests on `main` equal the gated commit ed9fd05 (274 tests on Linux, 180 on Windows), so the suite was not run again.
