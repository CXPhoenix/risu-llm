---
id: T-0030
title: "The pinned Ubuntu glibc is the current one"
epic: 0001-trustworthy-deployments
status: todo
blocked_by: [T-0029]
---

## Context

On a Remote Host with a glibc older than 2.38, such as Ubuntu 22.04, RISU puts the glibc of Ubuntu 24.04 into its own directory for llama.cpp and Basalt.
The pinned `libc6` 2.39-0ubuntu8.13 has been replaced by 2.39-0ubuntu8.14. T-0029 repaired the download and kept the version, so that installing worked again
as soon as possible.

Terms and criteria: [spec](../../.proj.specs/0001-trustworthy-deployments/spec.en.md),
[matrix](../../.proj.specs/0001-trustworthy-deployments/traceability.md).

## Deliverable

RISU installs the `libc6` that Ubuntu 24.04 publishes when this ticket is done, and the two libraries of GCC if they have a newer version too.

## Acceptance criteria

- [ ] Both scripts pin the same current versions with their SHA-256; the values were computed from the downloaded files and compared with the package index
      of Ubuntu.
- [ ] A new Remote Host with Ubuntu 22.04 installs them: `prepare` and a first `deploy` with llama.cpp, a first `deploy` with Basalt, `verify` with both.
- [ ] The ticket says, for each way there is, what a Remote Host that already has the older version gets and what the Operator has to do. A running
      Deployment is not interrupted by it.
- [ ] No other download changes.

### Settled in this ticket

- The user decided on 2026-12-27 that this is a ticket of its own and is done before v0.2.0 is released.

## 給使用者（zh-TW）

**這張票做什麼：** 把 RISU 在 Ubuntu 22.04 主機上使用的 glibc，更新到 Ubuntu 目前提供的版本。

**為什麼另外做：** T-0029 先恢復安裝，版本維持不變。更新版本要換內容檢查碼，並在真的主機上重新測試。

**做完之後：** 新安裝的主機使用目前的版本；已經安裝過的主機要做什麼，會寫清楚。

## Comments
