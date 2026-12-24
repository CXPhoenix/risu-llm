---
id: T-0010
title: "`deploy` refuses different settings and prints the `switch` command"
epic: 0001-trustworthy-deployments
status: processing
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
4. The states of the saved model are *missing* (the saved location cannot be read), *moved* (a requested path on the Remote Host
   leads elsewhere or is gone), *changed* (other size or time) and *intact*; those of the executable *missing* and *intact*.
5. When the saved model cannot be read and is known only by its path, the message says first that nothing was changed, that the
   file has to come back, and that a service stopped before then cannot be started again.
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
   checksums, `CLASSROOM_TEST_MAX_TOKENS`, `HF_ENDPOINT` and `RISU_*_SECONDS`.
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
- *Missing* also covers an executable that was tried and cannot run; this ticket does not try it for the comparison.
- The commands of AC-59 (`prepare`, `stop`, `switch`) come from one function of the CLI, for T-0012, T-0014 and T-0018.
- Difference from `main`, on purpose: a `deploy` with equal settings that has nothing to start no longer checks the saved
  executable. `main` checked it every time and exited 1 when the check failed; in both cases no service is stopped.
- Basalt reads the Hugging Face token of the run before the comparison, so that the list hides it as it hides the key.
- For a downloaded Basalt model the file that will be loaded is checked, also after it was moved and linked back.
