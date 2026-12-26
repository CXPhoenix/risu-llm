---
id: T-0029
title: "Pinned Ubuntu packages come from an archive that keeps them"
epic: 0001-trustworthy-deployments
status: todo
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
