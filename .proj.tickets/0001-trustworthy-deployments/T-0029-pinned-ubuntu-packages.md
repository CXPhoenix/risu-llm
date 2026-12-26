---
id: T-0029
title: "Pinned Ubuntu packages come from an archive that keeps them"
epic: 0001-trustworthy-deployments
status: review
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

**Approval.** The master approved the plan and the test plan table for `main`, under the user's order of 2026-12-26, including the shared message of a
failed download. v0.1.1 waits: the user first decides whether to go on, now that 0.1.0 is known to be yanked. No branch exists for it.

**Implementation:** 627fade. The two scripts changed as planned. The three rows of the plan are three test functions instead of one, so that each
failure is visible by itself; each runs once per script, six cases in the existing container `host_a`.

**Red, then green** (WSL, one process): unchanged scripts 4 failed, 2 passed (old address; exit 22 without a file name); addresses changed 2 failed,
4 passed; message added 6 passed.

**Coverage report table**

| # | Criterion | Test in `tests/test_remote_script.py` | Result | Seen red with |
|---|---|---|---|---|
| 1 | pinned versions over HTTPS, same SHA-256 | `test_the_pinned_ubuntu_packages_come_from_launchpad_and_are_checked` | passed, both scripts | the old address; one digit of a hash changed; the comparison after the download removed |
| 2 | cache | `test_ubuntu_packages_in_the_cache_are_not_downloaded_again` | passed, both scripts | the check of the cache removed |
| 3 | failed download names the file | `test_a_failed_ubuntu_package_download_names_the_file` | passed, both scripts | the script before the change |
| 3 | running services stay | none; read in the code: `prepare` stops no service, and every `fetch` in `deploy_basalt.sh` comes before `stop_server` | read only | - |
| 4 | no other download, version or check changes | none; read in the diff | read only | - |
| 5 | v0.1.1 | not started | open | - |

Affected tests at 627fade: `test_remote_script.py`, `test_core.py`, `test_prepare.py` and the two tests of `test_cli.py` about the record of the
scripts: 16 passed in 87.56 s, exit 0.

Still open: the review, the run on a real Ubuntu 22.04 and the final gate.
