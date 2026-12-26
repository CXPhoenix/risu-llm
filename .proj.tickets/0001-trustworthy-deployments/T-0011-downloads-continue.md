---
id: T-0011
title: "Downloads continue, and revisions live side by side"
epic: 0001-trustworthy-deployments
status: done
blocked_by: [T-0009]
---

## Context

Models are large, and the file in use must not change under a running service.

Terms and criteria: [spec](../../.proj.specs/0001-trustworthy-deployments/spec.en.md),
[matrix](../../.proj.specs/0001-trustworthy-deployments/traceability.md).

## Deliverable

A partly downloaded model file is continued, and a complete one is not fetched again. Another revision of
the same file leaves the file in use unchanged on disk.

## Acceptance criteria

Brackets name the part of a criterion that this ticket delivers; other tickets deliver the rest.

- [ ] AC-12
- [ ] AC-28 (partly downloaded file present)
- [ ] A healthy v0.1.0 Deployment of each Inference Engine keeps working.

Matrix rows (counted from the top of each section, header excluded): section 1: 27; section 3: 23; section
5: 9.

### Settled in this ticket

These fill gaps of the spec.

- Supplementary evidence, not a gate: one continuation against the real hub with a file large enough to be
  interrupted.
- The whole of AC-28 after a real disconnect belongs to T-0021, and after a killed installation to T-0025.
- The hub stand-in gains range requests and a slow download.
- For every Inference Engine a refused look-up or download ends with exit status 1; a file already on the Remote Host
  from another commit is not used instead.

### Approved differences from the spec

Where they differ from the spec, these apply.

- **D3** A download whose missing part does not fit on the disk is refused before it starts. If the hub
  gives no size, the download goes ahead.

## 給使用者（zh-TW）

**這張票做什麼：** 讓模型下載到一半可以接續，同一個檔案的新舊版本可以同時保留。

**做完之後：** 重跑時從中斷的地方繼續下載；下載新版本不會動到正在使用的檔案。

**和 spec 不同、你已同意的地方：**

- 磁碟放不下還沒下載的部分時，先拒絕，不開始下載。

## Comments

### 2026-12-22 — breakdown approved

The user approved the breakdown of the epic into 28 tickets and the differences D1 to D6 in the master
session, after two rounds of review by an independent challenger and Codex. The corrections of the second
round were applied without a third review.

Merges before the Basalt tickets T-0013, T-0015 and T-0017.

### 2026-12-23 — additions after T-0001

Decided by the master under the user's advance acceptance of 2026-12-22, from the reviews of T-0001: the
last item under "Settled in this ticket". No criterion and no dependency changed.

### 2026-12-23 — additions after T-0003

Decided by the master under the user's advance acceptance of 2026-12-22, from the reviews of T-0003: the last
item under "Settled in this ticket". No criterion and no dependency changed.

### 2026-12-24 — design and test plan table

Decided by the master under the user's advance acceptance of 2026-12-24, after a review by a fresh challenger. The user has
not reviewed this table and can overrule it. No code is written until T-0010 and T-0012 are merged, this plan has been
compared with `main` as it is then, and the master has judged the result.

**Evidence.** Read in the packages that the tests use, `huggingface_hub` 1.33.0 and 2.8.0: every download starts a new temporary
file, so a later run cannot continue it. Measured on 2026-12-24 against the real hub, without a token, reading about 2.8 MB: a
range request is honoured after the redirect to another server (206), also for a single file of 65.4 GB; a range that starts at
the end of the file gets 416; in two repositories every model file had a size and a SHA-256.

**Design.** A new file, `src/risu/remote/hub_download.py`, serves all three engines. It runs on Python 3.8 and on
`huggingface_hub` from 0.34 on.

1. Look up the revision: commit, and size and SHA-256 of each file. A refused look-up ends the command. For a whole
   repository the files that `main` leaves out today are left out of every later step. A file name that is absolute or
   contains `..` is refused.
2. A file at its final place with the expected size is complete. The final name means that RISU compared the content, or that
   the hub library had completed the file.
3. A file of the same repository, name and size in another folder of that repository is reused through a hard link when its
   SHA-256 is equal. This includes the place where v0.1.0 put Basalt models. A symbolic link is not reused. If this does not
   work, the file is downloaded. The checks before loading stay as they are.
4. D3: the missing part is the sum of size minus partial file over the incomplete files. If it does not fit, the command
   exits 1 before any file request. If the hub gives no size for a file, there is no such check.
5. RISU says how much is missing, that it can take long and that a rerun continues, and reports progress every 60 seconds.
6. A file with a SHA-256 is written to the fixed name `<file>.part` with `http_get` of the library, which continues at its size.
   While the partial file grows, a broken connection is followed by another request; three attempts without progress, or a
   refusal by the hub, end the command. 408 and 429 are left to the library. The file gets its final name only after RISU
   compared its SHA-256. If that differs, the file is downloaded once more from the start; if it differs again, the command
   exits 1.
7. Other files are fetched one by one with `hf_hub_download`. At the end every file must exist with the expected size.

Requests ask for uncompressed content. Messages show addresses without their query part.

Basalt models go to `models/<owner>--<repo>/<12 characters>/`, computed from the commit as for llama.cpp and vLLM. The commit on
record comes from the look-up.

**Library versions.** Basalt uses `huggingface-hub==2.8.0` with Python 3.10 or later, chosen by uv. llama.cpp and vLLM keep
`>=0.34,<2`; the tests install 1.33.0 there, so both generations are tested.

**Interface for other tickets.**

- `hub_download.fetch(root, repo, revision, token, file=None)` returns `(commit, path)`; without `file` it fetches the whole
  repository. It raises on failure. It is called only for a first `deploy` and for `switch`.
- T-0018 adds the parameter `recheck`: it compares the SHA-256 of a complete file and downloads it again only if that differs. The
  old file is replaced only after the new one has been compared. No command of this ticket can reach it, so it is not written
  here.
- Basalt: the Bash function `fetch_model` hands the token over through stdin. Its stdout is one line, commit, tab and path;
  everything else goes to stderr through `hide_keys`.
- T-0021 can wrap `fetch_model` in `while_connected`. For llama.cpp and vLLM the download is part of `manager.py`; the new file can
  also run on its own, so that T-0021 can make it a step of its own.
- For T-0028: the library that downloads Basalt models is updated with releases of RISU.

**Decisions.**

- Large files use one plain HTTP connection, one file after the other, instead of the faster transfer of the library (Xet). A
  continued download is a criterion, speed is not. The master measures the speed on a real host.
- Reuse by content instead of a second copy, for all engines.
- The Basalt token stays in the memory of the download process and is in no environment.
- Single files above 50 GB need no exception; the measurement showed that they can be continued.

**Table.** The seam is always the installed `risu` command against an sshd container. "Green" means that `main` already passes;
such a row is proved by putting the mistake in.

| # | Acceptance criterion | Engines | Test intent | Expected result | Must turn it red |
|---|---|---|---|---|---|
| 1 | AC-28; section 5: 9 | 3 | end the download process of a first `deploy` half-way, then the same command | exit 1, then 0; the second request starts at the size of the partial file, also after the redirect; the loaded content equals that of the hub | starting over; a wrong start |
| 2 | refused look-up | 3 (llama.cpp, vLLM green) | the hub refuses the look-up of a `switch` to the other revision | exit 1; the engine keeps its model | an existing file used instead |
| 3 | refused download | 3 (llama.cpp, vLLM green) | the hub refuses only the file | as row 2 | an ignored error; a file of another commit |
| 4 | AC-12; section 1: 27, section 3: 23 | 3 (llama.cpp, vLLM green) | `switch` to the other revision, whose file has the same size | content, size and time of the old file are unchanged during and after the download; the other revision is loaded | a shared path; reuse by size alone |
| 5 | AC-28 | 3 (llama.cpp, vLLM green) | `switch` back | exit 0; no file request | a complete file fetched again |
| 6 | files left out | vLLM | the repository of row 1 also has a very large `.bin` file | exit 0; that file is neither requested nor stored | it is downloaded or counted |
| 7 | D3 | llama.cpp | the hub states a very large size | exit 1 with the reason; no file request; same service processes | no check; a check that comes too late |
| 8 | D3 | llama.cpp | the file is larger than the free space, its missing part is not | a file request that starts at the size of the partial file | the whole size compared |
| 9 | D3 | llama.cpp (green) | the hub gives no size | exit 0 | refused without a size |
| 10 | AC-28 | llama.cpp | the partial file is already complete and the hub refuses files | exit 0; no file request | a request beyond the end |
| 11 | content compared | llama.cpp | a partial file of full size with other content: (a) the hub refuses files; (b) it serves them | (a) exit 1, not loaded; (b) exit 0, content equals that of the hub (green) | the final name given before the comparison |
| 12 | AC-28 | llama.cpp | the connection is reset once half-way | the same command exits 0; its second request continues | only the retries of the library |
| 13 | reuse | llama.cpp | a new commit changes only the README; `switch` to it | exit 0; no request for the model file; same content | every commit fetched in full |
| 14 | AC-49; section 9: 1 to 4 | 3, existing token test (green) | files are served by a second server after a redirect | it receives no `Authorization` | the token sent along |
| 15 | AC-49 | 3, existing token tests | new expectation for Basalt: no process has the token in its environment | private repositories still download; for llama.cpp and vLLM only the download process has it; the checks of arguments, output and files stay | the token in another process |
| 16 | v0.1.0 | 3, existing v0.1.0 test (green, Basalt after T-0010) | `deploy` with equal settings after `main` has moved | same model file; no file request | a look-up that loads the newer revision |
| 17 | v0.1.0 | Basalt, same test | `switch` to the commit of the existing file, with another name | exit 0; no file request; the old file is unchanged | the earlier place not known |

New: 3 containers, one per engine; rows 7 to 13 go on in that of llama.cpp. `tests/ssh_host/` does not change. The stand-in for the
hub gains range requests, a transfer that stops or is reset, refused files, a stated size or none, sizes and SHA-256 in the
look-up, and a second server that large files are redirected to. The progress report has no automated test.

**Known limits.**

- Ending a download by force loses up to its last 10 MB. A connection that never carries 10 MB makes no progress.
- Files without a SHA-256 are not continued; only their size is checked.
- If the branch moved to other content after an interruption, the new file starts from the beginning and the old partial file
  stays on the disk. Temporary files that the library left earlier are not removed either.
- A server without range requests cannot continue a download.
- Until T-0018 and T-0019, `switch` does not compare the content of a complete file again when its size is unchanged.

### 2026-12-26 — comparison with `main` after T-0010 and T-0012

Compared by reading, on the merge of `main` at `b48de9f` into this branch. No test was run and no code was written. The proposals wait for the
decision of the master.

**Unchanged.** The goal, the acceptance criteria, D3 and the scope of the ticket. Neither ticket changed `download()` in `manager.py`, the
installation of the library, the hub stand-in or the token tests. The merge had no conflict.

**Already on `main`.** Row 16: since T-0010, the v0.1.0 test of all three engines moves `main`, repeats the same `deploy` and checks that
the older content is loaded without a file request. The row is dropped.

**A premise that no longer holds.** The plan left the comparison of a complete file to T-0018, because no command of this ticket could reach
it. Since T-0010 and T-0012, `deploy` and `status` name `switch` as the next step when the engine has to be started and the saved model file
has another size or time than when it was loaded. The library that `main` uses compares the content of a file that was modified after its download. With step 2 of the design,
`switch` would accept such a file by its size alone. That would be a step back.

**Proposed adjustments.**

1. `recheck` moves from T-0018 to this ticket. `switch` uses it when the saved model is not intact and the same repository is requested. A
   file with a SHA-256 is compared and downloaded again only if it differs; other files are fetched again. The old file is replaced only
   after the new one has been compared. If the new file does not fit beside the old one, the message names the old file. T-0018 and
   T-0019 then only call it. If this is not accepted, the last known limit of 2026-12-24 stays.
2. Repository, file, revision and token all reach the download process of Basalt through stdin. Its arguments hold only the program of RISU.
3. The commit from the look-up must be 40 hexadecimal digits, for all engines. It becomes part of a line and of the saved settings.
4. A write error because the disk is full ends the download at once instead of counting as a broken connection. The partial file stays,
   the services keep running, and the message says that the same command continues once there is space.
5. The messages about space ask not to delete the model in use, which `risu status` names.
6. `fetch` gets the function that prints messages as a parameter, so that each caller hides secrets in its own way. The library is imported
   only inside `fetch`, because `manager.py` also runs where it is not installed. The program text for Basalt is pure ASCII.
7. `fetch_model` uses file descriptor 9. Descriptors 3 to 7 belong to `operation.sh`.

**Lessons of the two tickets, checked against this plan.**

- Facts: this ticket adds none. Text from the hub (errors, file names, commit) is printed only through `say` of `manager.py` or `hide_keys`
  of the Basalt script.
- v0.1.0 without a record of its files: the state is intact, so nothing is compared again. A Basalt file at the earlier place is reused only
  if its SHA-256 is equal. A link whose target is gone counts as a missing file, and a folder with only some of its files gets the
  others. `transformers_directory` still judges the folder of vLLM after the download.
- Commands in messages: the only one is to run the same command again. The download comes before anything is stopped, so a failure leaves the
  services as they were.
- Full disk: before the first file request if the sizes are known (D3), otherwise during the download as in adjustment 4. Both are before
  services stop.

**Places in the code now.** `manager.py`: `download()` 1078–1106, its call 1953–1958, `model_state()` 635. `deploy_basalt.sh`: `HUB_LAUNCHER`
491–495, the download 511–541, `saved_states` 244. `deploy.py`: `_MODULES` 51, `_script()` 61. `tests/test_secrets.py`: `_is_download` 193, the
environment of the download 286–289 and 404–409.

**Changes to the table.**

| # | Acceptance criterion | Engines | Test intent | Expected result | Must turn it red |
|---|---|---|---|---|---|
| 15 | AC-49 | 3, existing token tests | as before; also the arguments of the Basalt download process | they hold neither the token nor the requested revision | a value handed over as an argument |
| 16 | v0.1.0 | – | dropped | on `main` since T-0010 | – |
| 18 | full disk | llama.cpp | something else fills the disk while a `switch` downloads; then space is made and the same command runs again | exit 1 with the reason, one file request, same service processes, the partial file stays; then exit 0, continued | a full disk treated as a broken connection |
| 19 | a changed model file | 3 (green on `main`) | after `stop` the saved model file gets other content of the same size; `deploy` refuses, then the `switch` that it prints; vLLM: also a file without a SHA-256 | exit 0; the content equals that of the hub | a file accepted by its size alone |

Rows 1 to 14 and 17 stay. Row 19 depends on adjustment 1. Still 3 new containers; that of llama.cpp gets a small file system in memory for the
models, for row 18.

**Parts.** Each part ends with its affected tests and a commit.

1. llama.cpp and the hub stand-in: rows 1 to 5, 7 to 14, 18 and 19.
2. vLLM: rows 1 to 6, 14, 15 and 19.
3. Basalt: rows 1 to 5, 14, 15, 17 and 19.

Affected test files: the new one for downloads, `test_secrets.py`, `test_v010.py`, `test_deployment.py`, `test_different_settings.py`,
`test_basalt.py` and `test_own_scripts.py`.

**Speed.** Measured by the master on a rented host with a plan of 100 Mbps: one connection carried 76 MB/s for the first 400 MB and 20 MB/s
for the next 400 MB; four connections together about 12 MB/s. Large files stay one after the other.

**Known limits, added.** Faster lines and the transfer of the library (Xet) were not compared. A download may fill the disk to its last byte;
there is no reserve.

### 2026-12-26 — comparison approved

Decided by the master under the user's advance acceptance of 2026-12-24. The user has been told the result and can overrule it.

- Adjustment 1 is accepted: `recheck` belongs to this ticket, T-0018 and T-0019 only call it. If the comparison or the download fails, the old
  file, the saved settings and the running services stay as they were.
- Adjustments 2 to 7, the dropped row 16, the new rows 18 and 19 and the three parts are accepted.
- The user has not agreed to a download from the real hub. Without that, the supplementary evidence is the measurement of 2026-12-24, and the
  ticket says what it does not show.

### 2026-12-26 — stage 5, coverage report table

Brought up to date after the corrections of the review. Commit a453669, clean tree, the 16 test files that this ticket affects:

- Windows, `uv run pytest -n 2 --cov=risu --cov-report=term-missing`: 149 passed, exit 0. Coverage: `cli.py` and
  `deploy.py` 98 %, `preflight.py` 100 %, `transport.py` 94 %, `terminal.py` 75 %, total 96 %.
- Linux (WSL), the same command and files: 148 passed, 1 failed, exit 1. The failure is
  `test_a_basalt_restart_goes_on_without_the_operator_and_is_recorded` in `test_one_operation.py`: the recorded start of the operation was one
  second before the time that the test had read earlier. The clock of WSL ran about 5.6 % too fast that day and was set back every 29 seconds or
  so, by about 1.6 seconds; its log shows such a step in the second of the failure. This ticket changed neither the test nor the code that
  records the time. The test was not relaxed. That file alone, once more on the same commit: 8 passed,
  exit 0. The clock was still wrong then.

The full run is the final gate. Left out until then: `test_coverage.py`, `test_exec_record.py`, `test_own_processes.py`, `test_prepare.py`,
`test_remote_script.py`, `test_shortened_limits.py`, `test_terminal.py`, `test_transport.py`. The seam is always the installed `risu`
command against an sshd container. The new tests are in `test_downloads.py`: L is the test of llama.cpp, V that of vLLM (a whole repository), B
that of Basalt. The scripts that run on the Remote Host, `hub_download.py` among them, have no coverage number.

| # | Seam | Tests | Measured coverage | Acceptance criterion | Uncovered, and why |
|---|---|---|---|---|---|
| 1 | CLI | L, V, B; L also after `main` has moved to a commit with the same model file, V also with two weight files: with an older revision on the host, after a new commit with the same weights, and back to a commit after another one with one equal weight file was downloaded | remote scripts have no number | AC-28; section 5: 9 | An interruption by a real disconnect: T-0021. A first run that the hub refused at once: read only, the same path as the last case |
| 2 | CLI | L, V, B | as above | refused look-up | A look-up that gets no answer: its limit of 60 seconds has no test |
| 3 | CLI | L, V, B | as above | refused download | — |
| 4 | CLI | L, V, B | as above | AC-12; section 1: 27, section 3: 23 | — |
| 5 | CLI | L, V, B | as above | AC-28 | — |
| 6 | CLI | V | as above | files left out | The other excluded endings: one list |
| 7 | CLI | L; V for the sum of two files that fit one by one | as above | D3 | Basalt: same function |
| 8 | CLI | L | as above | D3 | — |
| 9 | CLI | L | as above | D3 | — |
| 10 | CLI | L | as above | AC-28 | — |
| 11 | CLI | L | as above | content compared | A second download that differs again: tried once with a made-up library |
| 12 | CLI | L | as above | AC-28 | A connection that ends early without an error: tried once with `huggingface_hub` 0.34.0 |
| 13 | CLI | L | as above | reuse | Links that cannot be used or made: tried once with a made-up library |
| 14, 15 | CLI, process list of the host | `test_the_token_reaches_only_the_download_step`, `test_the_hosts_own_token_reaches_only_the_download_step`, 3 Inference Engines | as above | AC-49; section 9: 1 to 4 | — |
| 17 | CLI | `test_the_commands_work_on_a_v010_deployment_and_keep_its_key`, Basalt | as above | v0.1.0 | — |
| 18 | CLI | L, with `/workspace` as one small file system | as above | full disk | A quota, and a file without a SHA-256: tried once. Basalt and vLLM: same function |
| 19 | CLI | L, V, B; L also when the new file does not fit, V also when the hub refuses the weights | as above | a changed model file | A file with a size but no SHA-256 that does not fit, which the message must not name: the stand-in cannot state that |
| – | CLI | V: a commit that is not 40 hexadecimal characters, a file name that leaves the repository | as above | design, step 1 and adjustment 3 | — |
| – | CLI | `test_deployment.py`, Basalt: `status` names the model file | as above | the messages about space | — |

Missed lines: `cli.py` 108-109, 630, 763-764, 796, 803, 813, 821 (on Linux also 218, 226); `deploy.py` 92, 138, 142, 148, 157, 210, 615;
`transport.py` 102, 107, 116, 164, 168; `terminal.py` 13 lines, tested by `test_terminal.py` in the full run. None was added by this ticket.

Not tested at all: the progress report of every 60 seconds (seen once with a shorter interval), a host without Python 3.10 or later, where uv
fetches one for Basalt, and two files of the same name and content in one repository, which do not share a partial file (tried once with a
made-up library). What was tried once was tried on the code of that time, not again on a453669.

Every slice was seen to fail before its code was written, except these, which passed at once. Each was proved with one temporary change of the
product code that made the test fail:

- llama.cpp: rows 4 and 9; the exit status of rows 2 and 3; in row 19 a file with only another time, and refused files.
- vLLM: rows 2 to 6; in row 19 a file with a SHA-256 and one without; the sum of two files in row 7, the commit and the file name from the hub.
- Basalt: rows 2 to 5, 14, 15 and 17.
- The Gateway as part of "same service processes".

### 2026-12-26 — different from the plan

- Files without a SHA-256 are fetched with the same function as the large ones, through a partial file, not with `hf_hub_download`: 1.33.0
  deletes the old file before it fetches the new one. Accepted by the master.
- The signature is `fetch(root, repo, revision, token, say, file=None, recheck=False)`. `fetch_model` of Basalt always takes four values;
  the fourth is empty or not.
- The partial file of a file with a SHA-256 is in the folder of the repository, named after the file and the first 12 characters of the SHA-256.
  A new commit with the same model file continues it. This replaces the known limit of 2026-12-24 about a branch that moved.
- Files that were there before are replaced together, after every file of the request has been downloaded and compared.
- When the disk is full, the download gives back up to 64 MiB of its partial file, so that `risu restart` works before space is made. This
  replaces "there is no reserve" of the comparison above.
- A file that has a partial file is continued at once. Only a file without one is looked for in other revisions.

### 2026-12-26 — stages 6 and 7, findings and dispositions

Reviewed: b48de9f against 9b38fe2, by five fresh read-only contexts: Standards, Spec, old against new behaviour, security candidates, and an
independent check of the candidates. No confirmed finding of severity high. Decided by the master under the user's advance acceptance of 2026-12-24. The user has
not reviewed them. Security report:
[security-T-0011.md](../../.proj.specs/0001-trustworthy-deployments/review/security-T-0011.md).

| Finding | Disposition |
|---|---|
| The messages about space say that `risu status` names the model file; for Basalt it did not (medium) | Corrected: a line of its own |
| After a full disk `risu restart` was refused, because not even the record of the operation could be written (medium; confirmed by a test) | Corrected: up to 64 MiB are given back |
| When a changed vLLM model was fetched again and the weights were refused, small files had already been replaced (medium) | Corrected: replaced together at the end |
| No total before a whole repository, no file name in the progress (medium) | Corrected: total, repository and commit once, file name in the progress |
| A new commit with the same model file started from the beginning | Corrected: see "different from the plan" |
| A rerun compared older revisions again before it continued | Corrected for files that are complete or have a partial file, see "review committee, round 1" |
| With `huggingface_hub` 0.x one kind of connection error still showed the query part of an address | Corrected; tried once with 0.34.0 |
| A message said that a rerun continues when it would not, or did not say so when it would | Corrected: only when received data is there and the hub did not refuse |
| The message about space named an old file although nobody knew whether it differed | Corrected: only files that are known to differ |
| No reason was given when a changed file was fetched again | Corrected |
| The look-up had no time limit, and its error did not say what had failed | Corrected: 60 seconds, "look-up failed" |
| Tests that could not turn red: the sum over several files, values from the hub, the Gateway | Corrected |
| Comments and documents that said more than the code does | Corrected |
| Files above 50 GB might be refused without a range (rated high) | Refuted by the measurement of 2026-12-24: 65.4 GB, a request without a range got 200 and the full length; about 1 MB was read |
| Commits of 64 characters; old files that share their content with another revision; the older transfer switch of the library | Not changed |

**Second review**, one fresh read-only context, 9b38fe2 to 556c1a0: one medium, four low. Decided by the master in the same way.

| Finding | Disposition |
|---|---|
| Two corrections together: with a new commit after an interruption, the weight files that were already complete were fetched again (medium; confirmed by a test) | Corrected in a453669, and more simply after the committee, see below |
| The stand-in also held files shorter than the point where it stops, which cost a minute | Corrected |
| A comment about refusals by the hub was wrong for 429 | Corrected; the message does not say that a rerun continues, although it does |
| A new vLLM revision with only other settings says "0.00 GB" and that it can take long | Not changed |
| No test turns red if an old file without a SHA-256 is named again when space is short | In the coverage table |

**Known limits, added.**

- When an interrupted download of vLLM weights is continued, the files that had not been started are compared again with files of the same
  size in the other revisions on the host. That takes time; RISU says that it is comparing.
- If the saved model is intact, `switch` to another revision that is on the host compares only the size. A file that somebody changed there
  without changing its size is loaded, also when two revisions share it. This is weaker than `main`, which noticed the changed time. The
  same holds after a failed download, when the Operator switches to another revision and back.
- A partial file whose content is no longer requested stays on the disk. So does a complete older revision.
- If the hub gives no size, the file is downloaded each time, and neither its length nor its content is checked.
- A download that just fits may use the whole disk. Later operations can then be refused because their record cannot be written.
- The space that is given back is no guarantee: a partial file below 64 MiB gives only what it has, and other commands may need more. What
  `restart` needs with vLLM was not measured. A `restart` that fails for lack of space leaves a temporary copy of Caddy behind.
- Basalt no longer uses the cache of the Hugging Face library on the host. `--model-path` uses a file that is there.
- To go back to a Basalt revision on the host, the hub must answer. Without the hub, `risu switch --model-path` with the path of that
  file works.
- Errors 5xx of the hub are retried for about two seconds.
- Space that the file system keeps for root counts as not available.
- A mirror that sends private models back to huggingface.co gets no token there, so the download is refused.
- With a model path that is a folder instead of a file, the error comes only after the download.
- If the hub states a larger size than the file has, every rerun is refused. If it states a smaller one, the SHA-256 still guarantees the content,
  but the space that is needed is underestimated, and the next run downloads the file again. That run can also be refused because of the space.
- A file system that does not report its capacity (a total of 0) counts as full, so the download is refused. `--model-path` works.
- If the folder of a commit has been replaced by a symbolic link to another disk, downloading into it fails. The old file and the
  services stay as they were. The free space is measured on that other disk, so the command can also be refused because of it.
- A file of the repository whose own name ends in `.part` can be taken for a partial file.

**What the evidence does not show.** No download from the real hub was interrupted and continued. Measured there on 2026-12-24: ranges after the
redirect, the end of a file, and a file of 65.4 GB without a range. Tried once, on Python 3.8.10 with the real `huggingface_hub` 0.34.0
(urllib3 2.2.3 and 1.26.20) against the stand-in: a killed, a reset and an early ended download were continued, a whole repository was complete, every
SHA-256 was equal, and the second server got no `Authorization`. No real Remote Host was used.

### 2026-12-26 — end to end

The command line program, installed from the wheel of a453669 in an environment of its own, on Windows, against six throw-away containers with
sshd and stand-ins for the hub and the Inference Engines. All commands ended as expected; their output was read.

- With each Inference Engine: a first `deploy` whose download was ended half-way, the same command again, `status`, `verify`, `switch` to the
  other revision, `switch` back, `restart`, `status`, `stop`. Seen: the second `deploy` asked for the model file from the size of the partial
  file; `status` during the download named the operation, and the services kept their processes; the way back made no file request; at the end both
  revisions were on the host, without a partial file. vLLM had two weight files; the first was not fetched again.
- On a Deployment that v0.1.0 had made, with each Inference Engine: `status`, `switch` to the newer revision, `verify`, `switch` back, `status`,
  `stop`. The key stayed the same.
- No output contained a key.

Not used: the real hub, a real Remote Host, a real Inference Engine.

### 2026-12-26 — review committee, round 1

Three reviewers on 00d7feb: two agree, one agrees after changes. The master checked the points and decided them under the user's advance
acceptance of 2026-12-24. Four known limits above and two sentences of the security report are more precise (e947316).
One point was judged again and corrected, with its test first: commits A and B with one equal weight file, A interrupted, B downloaded, then A
again. The equal file was fetched once more, or the command was refused for lack of space, against AC-28. The cause was a decision for the
whole request: if one file had a partial file, no file was looked for in other revisions. That condition, from the review and corrected once in
a453669, is replaced by a decision for each file: a file with a partial file is continued, any other is looked for. It needs less code, and it
is also right when a run was interrupted while it compared, or was refused at once. The price is the first known limit above. The assertions
that were there before did not change.

Windows, on the content of the commit that records this: `uv run pytest tests/test_downloads.py`, 3 passed, exit 0; `uv run pytest -n 2` with
`test_v010.py`, `test_basalt.py`, `test_different_settings.py` and `test_secrets.py`, 19 passed, exit 0.
The end-to-end run and the runs of 16 files above were on a453669 and were not repeated; the final gate runs all tests.

The committee then agreed on a2b1d06, all three.

### 2026-12-26 — final gate

Clean tree, commit a2b1d067c63664cbc0a38ffba17a5d2b43bb15f5, two processes on each side because of the free memory, one after the other:

- Linux (WSL), all tests: `uv run pytest -n 2 --cov=risu --cov-report=term-missing`: 292 passed, exit 0. Coverage: `cli.py`, `deploy.py` and
  `transport.py` 98 %, `preflight.py` and `terminal.py` 100 %, total 98 %.
- Windows, the Operator's side: `uv run pytest -n 2` with `test_cli.py`, `test_core.py`, `test_parse.py`, `test_remote_text.py` and
  `test_terminal.py`: 188 passed, exit 0.

The clock of WSL was still wrong during the gate: the tick of the kernel was 10600 at the start, 10605 after the Linux part and 10620 at the end;
10000 is normal. The master released the gate in this state on the condition that every test passes in one run. It did: no test was run
again or relaxed.

`main` is b48de9f and is contained in this branch. The commit that records this changes only this ticket.

READY TO MERGE at a2b1d067c63664cbc0a38ffba17a5d2b43bb15f5

### 2026-12-26 — merged

Merged into the local `main` at c34b786 with `--no-ff`; not pushed. The user authorised local merges for T-0010 to T-0019 on the condition of a
review against the global context, a committee of several models and a complete test run. All three members agreed, one after a correction of the
code. The code and tests on `main` equal the gated commit a2b1d06 (292 tests on Linux, 188 on Windows), so the suite was not run again.

Not done: the supplementary continuation against the real hub, because its download was not approved, and a run on a rented machine, where only
models that are already there are approved, so that a download cannot be tested. The README is left to T-0028.

### 2026-12-26 — continuation against the real hub

The supplementary evidence that was missing above. The master relayed the user's consent to download this public file, without a token:
`qwen2.5-1.5b-instruct-q4_k_m.gguf` of `Qwen/Qwen2.5-1.5B-Instruct-GGUF`, 1,117,320,736 bytes, commit
91cad51170dc346986eccefdc2dd33a9da36ead9. The limit for all downloads together was 2.5 GB.

Surface: the unchanged `hub_download.py` of `main` at e725c44 (equal to a2b1d06), started the way the deployment scripts start their Python, as
root in one throw-away Ubuntu 24.04 container with 768 MB of memory. It was not a complete `risu deploy`: the file was compared, never loaded.
Each round is three runs of the same command. The first is ended with SIGKILL, the second continues, the third finds the file complete.

| | llama.cpp's library, `huggingface_hub` 1.33.0 | Basalt's library, 2.8.0 through `uv tool run` |
|---|---|---|
| Run 1: partial file at the start | 0 | 893,856,588 (see below) |
| Run 1: partial file after SIGKILL | 566,231,040, after 45.6 s | 1,009,199,948, after 10.6 s |
| Run 2: started at | 566,231,040 | 1,009,199,948 |
| Run 2: smallest size of the partial file | 566,231,040 | 1,009,199,948 |
| Run 2: rest of the file / received (estimate) | 551,089,696 / 614,912,098 | 108,120,788 / 121,226,913 |
| Run 2: result | exit 0, 47.3 s, size and SHA-256 of the whole file correct | exit 0, 12.0 s, size and SHA-256 of the whole file correct |
| Run 3 | exit 0, 0.5 s, about 12 kB received, file unchanged | exit 0, 0.5 s, about 12 kB received, file unchanged |

The size and the SHA-256 to compare with were read from the headers of the hub on 2026-12-24 by another program. In both rounds the final file is
the partial file itself (same inode). To save traffic, the second round did not start from nothing: its partial file was the file of the first
round cut to 80 %.

A first attempt the same day was stopped by the limit and does not count as a result. It showed only that the partial file (566,231,040 bytes)
was kept after SIGKILL; its second run was ended by the limit before it finished. The cause was the measurement, not the product: the counter
of the container's network card had reached 2.5 GB. A transfer of 300 MB from the same computer, without the internet, showed 3.5 to 4.3 times
its size on that counter, because segments arrive in the container more than once. The measurement now leaves out the repeated segments; checked with the
same kind of transfer, it is 11 to 12 % above the content. The master then allowed one more attempt with a limit of 1.8 GB, and a second limit
of 1.7 GB on the growth of the partial files.

Traffic, as estimates because what left the computer cannot be measured directly: about 0.7 GB for the first attempt and 1.54 GB for the second
(1.34 GB of it the model file), about 2.2 GB together, packages included.

The containers and the downloaded files are deleted, and the list of Docker volumes is the same as before. No disk or Docker I/O error was seen.

Still not shown: a complete `risu deploy` against the real hub, a connection that breaks by itself instead of a process that is ended, a
gated repository with a token, a repository in several files (vLLM), a real Remote Host and a real Inference Engine. The code did not change, so
no test was run again.
