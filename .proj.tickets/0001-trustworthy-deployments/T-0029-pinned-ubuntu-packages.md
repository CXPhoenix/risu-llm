---
id: T-0029
title: "Pinned Ubuntu packages come from an archive that keeps them"
epic: 0001-trustworthy-deployments
status: done
blocked_by: []
---

## Context

On a Remote Host with a glibc older than 2.38, such as Ubuntu 22.04, `prepare` for llama.cpp and the first `deploy` of Basalt download three
pinned packages of Ubuntu 24.04. `archive.ubuntu.com` keeps only the present version of a package. On 2026-12-25 it had removed the pinned `libc6`
(2.39-0ubuntu8.13), so `prepare` ends with HTTP 404 on a new host. This was seen on a rented Ubuntu 22.04 machine. v0.1.0 and `main` use the same
address. Hosts that already have the files are not affected.

Terms and criteria: [spec](../../.proj.specs/0001-trustworthy-deployments/spec.en.md),
[matrix](../../.proj.specs/0001-trustworthy-deployments/traceability.md).

## Deliverable

`prepare` for llama.cpp and the first `deploy` of Basalt work again on Ubuntu 22.04. The three packages come from Launchpad, which keeps the versions that
Ubuntu has published. Versions and SHA-256 values stay the same.

## Acceptance criteria

- [ ] Both scripts fetch the three packages from an address that still has the pinned versions, over HTTPS, and compare the same SHA-256 as before.
- [ ] A file that is already in the cache with the right SHA-256 is not fetched again.
- [ ] A failed download names the file and leaves running services as they are.
- [ ] No other download, version or check changes.
- [ ] The same correction, and nothing else, is prepared as v0.1.1 on top of the released v0.1.0, with its release note. It is not pushed, tagged on
      the remote or published before the user agrees.

### Settled in this ticket

- The user asked for this ticket and for the preparation of v0.1.1 on 2026-12-26, before the rest of the epic.
- It fits no criterion of the spec: the automated tests of the `prepare` scripts are deferred in OPEN-QUESTIONS.md. A small test of the address and the
  hashes, and one run on a real Ubuntu 22.04, are enough here.

## 給使用者（zh-TW）

**這張票做什麼：** 讓 Ubuntu 22.04 的主機可以重新安裝 llama.cpp，以及首次部署 Basalt。

**為什麼：** Ubuntu 移除了 RISU 固定下載的一個檔案。同一個檔案在 Ubuntu 的 Launchpad 還有，所以只改下載來源，版本與內容檢查都不變。

**做完之後：** `main` 先修好；另外準備只含這個修正的 v0.1.1，發佈前會再問你。

## Comments

### 2026-12-26: plan and test plan table, waiting for approval

Read only so far: no code written, no test run.

**Measured on 2026-12-26**

- `archive.ubuntu.com` answers 404 for the pinned `libc6`, and still 200 for `libgcc-s1` and `libstdc++6`. All three move, because the other two
  can disappear in the same way.
- `https://launchpad.net/ubuntu/+archive/primary/+files/<file name>` answers 303 to `https://launchpadlibrarian.net/...`, then 200, for all three.
  The SHA-256 of all three contents equals the pinned values. `fetch` in both scripts already follows redirects and allows HTTPS only.
- The address is written in two places: `src/risu/remote/prepare_llama_prebuilt.sh` and `src/risu/remote/deploy_basalt.sh`. README.md, SOURCES.md,
  `preflight.sh`, `cli.py`, `tests/test_core.py` and `tests/test_remote_script.py` do not contain it. README.md and SOURCES.md name the packages
  without an address and stay correct. `tests/v0_1_0/deploy_basalt.sh` contains it and is frozen.
- After a 404, `curl` prints only the status and the script ends. The file is not named, so the third criterion is not met today.

**Change on `main`** (two scripts, the same edit in both)

1. `SYSROOT_URL` becomes the Launchpad address. The three `*_DEB` values lose their `glibc/` or `gcc-14/` folder. One comment says why it is Launchpad.
2. In `fetch`, a failed `curl` ends with `fail` and the file name. `fetch` is shared, so the other files that it downloads get the same message when
   they fail. Their addresses, versions and checks do not change.

Running services: `prepare` stops none, and in `deploy_basalt.sh` every `fetch` comes before `stop_server`. This was read in the code, both on `main`
and in v0.1.0.

**Test plan table.** One new test in `tests/test_remote_script.py`, run once per script, in the existing container `host_a`. No new container and no
network. It takes the constants, `fetch` and the package loop out of the shipped script and runs them in Bash, with `curl`, `sha256sum` and `dpkg-deb`
replaced by functions that record their arguments.

| # | Criterion | Seam | Test | Expected result | Must turn it red |
|---|---|---|---|---|---|
| 1 | addresses and hashes | shipped script text in Bash | empty cache | exactly three downloads, from the three Launchpad addresses, HTTPS only also after a redirect; each file compared with its pinned SHA-256; three packages unpacked | the old address; a changed version or hash; one script corrected, the other not |
| 2 | cache | same | the three files are in the cache and match | no download; three packages unpacked | a file is fetched again |
| 3 | failed download | same | `curl` ends with 22 | exit 1; the message names the file; nothing unpacked and no file under its final name | the message without the name |

Limits: the functions replace the real download and the real comparison, and the rest of each script does not run. The measurement above and the run
on a real Ubuntu 22.04 cover those. The order of `fetch` and `stop_server` has no test.

**Which commit v0.1.0 is: `6f55788032aec1a5b47bce82576f826f54ede6a0`**

- PyPI has `risu-llm` 0.1.0, uploaded on 2026-12-23 at 02:54 UTC. The SHA-256 of its wheel and sdist equal those of the build kept on the user's computer.
- `src/` in that build equals `6f55788` file by file, except the package name in `_version()` of `cli.py` and the full name of RISU in the docstring of
  `__init__.py`. The earlier commit `2a1cb26` also differs in `prepare_vllm.sh`; `dd50d6c`, the first merge after it, differs in the deployment scripts.
- `tests/v0_1_0/README.md` names the same commit. It is contained in `origin/main`. The repository on GitHub has no tag and no release.
- The package was built outside the repository. It also differs in `pyproject.toml` (name, second command `risu-llm`, project address, sdist contents)
  and has a short README of its own. No commit holds these differences.

**Preparing v0.1.1** (after the change on `main` is reviewed; everything stays local)

1. Branch `release/v0.1.1` from `6f55788`, in its own worktree. The name is a proposal: hard rule 1 covers ticket branches only.
2. First commit: the packaging of the published 0.1.0 (`pyproject.toml`, `uv.lock`, README, `_version()`, docstring). Check: `src/`, README, LICENSE and
   `pyproject.toml` of a build equal the published sdist.
3. Second commit: the change of the two scripts, the test above, and version 0.1.1. The change is made by hand where the older scripts differ.
4. Release note with the project's `tw-emoji-release-note`: one entry under Fixed, and what a user has to do (update RISU, run the same command again).
5. `uv build`. Check: against the published sdist, only the two scripts and the version differ (`pyproject.toml`, `PKG-INFO`).

**Confirming that it installs**

1. On this computer: install the built wheel in a separate tool folder with `uv`; `risu --version` and `risu-llm --version` say 0.1.1.
2. By the master, with that wheel, on a new Ubuntu 22.04 without the cached files: `risu prepare`, then `preflight` finds `llama-server`; the first
   `deploy` of Basalt, then `verify`. The same two steps with `main`. The hosts and their cost are the master's to propose.
3. After publication, if the user agrees to it: install `risu-llm==0.1.1` from PyPI and compare the SHA-256 with the tested wheel.

**Decisions for the user, before publication**

- 0.1.0 is yanked on PyPI ("Early preview. Please wait for 0.2.0."). If 0.1.1 is not yanked, a plain `uv tool install risu-llm` selects it.
- README.md on GitHub installs from the default branch, not from PyPI. That branch has the old address until `main` is pushed, so v0.1.1 alone does not
  help people who installed that way.

### 2026-12-26: approval, implementation and coverage report table

**Approval.** On 2026-12-26 the user ordered this ticket and this correction, in these words: 「都照建議　合併 T-0013、開 Ubuntu 修正票並準備 v0.1.1、下載模型測試；發佈前再問你」.
The plan and the test plan table, including the shared message of a failed download, were approved by the master, not by the user. The user's advance
acceptance of plans, review decisions and merges names T-0010 to T-0019 only. The master is asking the user whether it also covers this ticket; it is
not merged before the user agrees. v0.1.1 waits: the user first decides whether to go on, now that 0.1.0 is known to be yanked. No branch exists for it.

**Implementation:** 627fade. The two scripts changed as planned. The three rows of the plan are three test functions instead of one, so that each
failure is visible by itself; each runs once per script, six cases in the existing container `host_a`.

**Red, then green** (WSL, one process): unchanged scripts 4 failed, 2 passed (old address; exit 22 without a file name); addresses changed 2 failed,
4 passed; message added 6 passed.

**Coverage report table**

| # | Criterion | Test in `tests/test_remote_script.py` | Result | Seen red with |
|---|---|---|---|---|
| 1 | pinned versions over HTTPS, same SHA-256 | `test_the_pinned_ubuntu_packages_come_from_launchpad_and_are_checked` | passed, both scripts | the old address; one digit of a hash changed; the comparison after the download removed; `curl` without `-f` and `-L` (after the review) |
| 2 | cache | `test_ubuntu_packages_in_the_cache_are_not_downloaded_again` | passed, both scripts | every file treated as missing from the cache; a cached file used without comparing it (after the review) |
| 3 | failed download names the file | `test_a_failed_ubuntu_package_download_names_the_file` | passed, both scripts | the script before the change; the message without the file name; `curl` without `-f` and `-L` (after the review) |
| 3 | running services stay | none; read in the code: `prepare` stops no service, and every `fetch` in `deploy_basalt.sh` comes before `stop_server` | read only | - |
| 4 | no other download, version or check changes | none; read in the diff | read only | - |
| 5 | v0.1.1 | not started | open | - |

Affected tests at 627fade: `test_remote_script.py`, `test_core.py`, `test_prepare.py` and the two tests of `test_cli.py` about the record of the
scripts: 16 passed in 87.56 s, exit 0.

**Not covered by a test:** the real download, redirect and comparison (`curl`, `sha256sum` and `dpkg-deb` are replaced); the rest of both scripts on a
host with an older glibc, so `patchelf` and the start of the engines there; the order of `fetch` and `stop_server`; how the CLI prints the message.
The run on a real Ubuntu 22.04 covers the first two.

### 2026-12-26: review and decisions

One fresh read-only reviewer read 8bd2701 for project rules, requirements and security. No P0 or P1, one P2, eleven minor. The master decided on each.

| Finding | Grade | Decision |
|---|---|---|
| The tests stay green when a cached file is used without comparing it | P2 | corrected: the cache test compares every step |
| The replaced `curl` accepts a call without `-f` and `-L`, although the new source always redirects | minor | corrected |
| The coverage table lacks one red run and what is not covered | minor | corrected above |
| The basis of the approval is not stated | minor | corrected above |
| The three tests were written before the implementation | minor | kept: the master had agreed to a draft; the implementation went in two steps |
| `${1##*/}` equals `$1` in the package loops now | minor | kept, harmless |
| OPEN-QUESTIONS.md says that the older-glibc path has no test | minor | shared file, handled by the master |
| The message of a failed download gives no next step | minor | kept: the criterion asks for the file name |
| A `prepare` that fails at this step downloads llama.cpp again | minor | known limit, there before |
| The archive of Basalt itself is not downloaded by `fetch` | minor | known limit, there before |
| A download that stalls has no time limit | minor | known limit, there before |
| The pinned versions are not the newest | minor | kept, as the ticket says; whether to update them is decided separately |

**After the corrections** (tests only, the product is still 627fade): `test_remote_script.py` 9 passed, exit 0. A cached file used without comparing it: 2 failed.
`curl` without `-f` and `-L`: 4 failed. Before the corrections both gave 6 passed.

Still open: the user's answer about the approval, the run on a real Ubuntu 22.04 and the final gate.

### 2026-12-26: committee

All three members agree with ef5f47c; no change is required. After their remark, the comment above the address in both scripts says only what is
certain: `archive.ubuntu.com` removes replaced versions, and Launchpad still has these three files. Nothing else in the product changed, so the tests
were not run again; the final gate covers it.

The master checked two points that the reviewers could not:

- For these two scripts the CLI only distinguishes exit status 0 from any other, so 1 instead of 22 after a failed download has no effect.
- The old address is nowhere left in `src/`, README.md or `tests/`, except in the frozen files of v0.1.0.

Still open: the user's answer about the approval, the run on a real Ubuntu 22.04 and the final gate.

### 2026-12-27: the user's answers, and v0.1.1 prepared

**The user's answer** of 2026-12-27, given in the master session and passed on by the master: 「已同步，除了還是要做 v0.1.1 並且提供下載，但要特別註明為 early release ；其他都照建議」.
It means:

- The authorization of the second batch also covers this ticket: after the run on a real host and the final gate, it may be merged into the local `main`.
- The pinned versions stay as they are here. Newer ones are T-0030, before v0.2.0.
- v0.1.1 is made and offered for download, clearly marked as an early release. The user confirms the final content before anything is published.

**v0.1.1 is prepared locally** on the branch `release/v0.1.1`, HEAD 7fe37d38afbd6f443d797ae8dd12a2e4c553d607. Nothing is pushed, tagged or uploaded.

- 4abbbb2, on top of 6f55788, holds the packaging of the published 0.1.0. The wheel built from it equals the one on PyPI byte for byte, which confirms
  6f55788 as the source of v0.1.0.
- 7fe37d3 holds the change of the two scripts (the same lines as here), the tests, the version, and the early release marks in README, summary and
  classifier. Compared with 0.1.0, the wheel differs only in the two scripts and its metadata.
- SHA-256 of the wheel: `7285867427f80bf65d615f819877d7c18112a8a304be896711a8cd9d657f4000`; of the sdist:
  `e42b99d9557cb2b1cf93099855cda0ebad3aacad2e5d10335a38121d072b0f88`. A second build gave the same values. Installed in a separate folder, both commands say 0.1.1.
- The master has read the difference, README, release note and publishing steps, with nothing to change.

Still open: the run on a real Ubuntu 22.04 for both versions, the tests of `release/v0.1.1`, and the final gate.

### 2026-12-27: run on a real Ubuntu 22.04

Done and reported by the master on a rented host: new Ubuntu 22.04.5, glibc 2.35, RTX 5090. Before the first run there was no RISU folder and no `libc6`
2.39 file on it, and no file was put there in advance. Surface: the `risu` CLI over SSH.

| Step | c2183a1 (the change on `main`) | 0.1.1 wheel (SHA-256 `7285867427f8...`) |
|---|---|---|
| `prepare`, llama.cpp | exit 0, 51 s | exit 0, 50 s |
| SHA-256 of the three packages in the cache of llama.cpp | equal to the pinned values | equal |
| `preflight`, llama.cpp | exit 0 | exit 0 |
| first `deploy`, llama.cpp (Gemma 4 12B Q8_0) | exit 0, 58 s | exit 0, 19 s |
| `verify`, `stop` | exit 0 | exit 0 |
| first `deploy`, Basalt (Gemma 4 12B F8) | exit 0, 229 s | exit 0, 136 s |
| SHA-256 of the three packages in the cache of Basalt | equal | equal |
| `verify`, `stop` | exit 0 | exit 0 |

c2183a1 passed 13 checks and 0.1.1 passed 12, none failed; the one check fewer is the clean-up. Both runs used the same host, one after the other. What
RISU had created in `/workspace` was removed in between. Caches of tools outside `/workspace` may have stayed, which may be why the second run was
faster. The host is deleted.

The product and the tests in the present HEAD equal c2183a1, so the result holds for it.

**Not covered:** a download that really fails, vLLM, and a host that already has the packages from before.

Still open: the tests of `release/v0.1.1` and the final gate.

### 2026-12-27: final gate

Released by the master for 3a9b0dfc8962d7a214aff6b5c0e2489b8140d873, which contains `main` at ecdd1d7. Clean tree before and after.

| Part | Command | Result |
|---|---|---|
| Linux (WSL), everything | `uv run pytest -n 2 --cov=risu --cov-report=term-missing` | 300 passed in 1380.69 s, exit 0; coverage 98 % (968 statements, 17 missed) |
| Windows, the Operator's side | `uv run pytest -n 2 tests/test_cli.py tests/test_core.py tests/test_parse.py tests/test_remote_text.py tests/test_terminal.py` | 188 passed in 65.36 s, exit 0 |

Two processes instead of four, because less than 4 GB of memory was free. No failure and no second run. The clock of WSL was measured every second during
the Linux part: largest step 0.034 s. The coverage figure is for the Python code; the change itself is in two Bash scripts, for which the coverage report
table above holds unchanged.

The tests of `release/v0.1.1` are separate and do not affect this merge.

READY TO MERGE at 3a9b0dfc8962d7a214aff6b5c0e2489b8140d873

### 2026-12-27 — merged, and v0.1.1 prepared

Merged into the local `main` at 209f94b with `--no-ff`; not pushed. The user agreed on 2026-12-27 that this ticket is merged like T-0010 to T-0019. The code and tests on
`main` equal the gated commit 3a9b0df, so the suite was not run again.

v0.1.1 is prepared on `release/v0.1.1` at 7fe37d3 and marked as an early release. Its tests on that commit: 42 passed on Linux (the tests of v0.1.0 and the six new
cases), 25 passed on Windows (`test_cli`, `test_core`, `test_parse`). With the scripts of v0.1.0 four of the six new cases fail, as expected; the two for the cache pass
with both. The wheel (SHA-256 7285867427f8...) is the one that was run on the real host. Nothing of it is pushed, tagged on the remote or published; the user decides that.

### 2026-12-27 — v0.1.1 published

The user agreed to the publication the same day and uploaded the two files to PyPI. Their SHA-256 values there equal the tested files, neither is yanked, and an
installation from PyPI reports 0.1.1. The tag `v0.1.1` (7fe37d3) is on GitHub, with a pre-release that is marked as an early release. `main` was not pushed.
