---
id: T-0011
title: "Downloads continue, and revisions live side by side"
epic: 0001-trustworthy-deployments
status: processing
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
