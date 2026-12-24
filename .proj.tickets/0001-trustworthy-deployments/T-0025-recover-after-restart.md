---
id: T-0025
title: "Recovery after a restart of the Remote Host"
epic: 0001-trustworthy-deployments
status: todo
blocked_by: [T-0018, T-0019]
---

## Context

A Remote Host can restart in the middle of an operation. The Operator should not have to delete files there
by hand.

Terms and criteria: [spec](../../.proj.specs/0001-trustworthy-deployments/spec.en.md),
[matrix](../../.proj.specs/0001-trustworthy-deployments/traceability.md).

## Deliverable

`status` reports an unfinished operation, and the next changing command tidies it up: it removes what the
operation started and restores what it had temporarily replaced. Healthy services are kept.

## Acceptance criteria

Brackets name the part of a criterion that this ticket delivers; other tickets deliver the rest.

- [ ] AC-27
- [ ] AC-28 (killed during tool installation)
- [ ] AC-32 (*unfinished operation*)
- [ ] AC-34 (*unfinished operation*)
- [ ] AC-35 (*unfinished operation*)
- [ ] AC-58 (*unfinished operation*)
- [ ] AC-62 (*unfinished operation*)
- [ ] A healthy v0.1.0 Deployment of each Inference Engine keeps working.

Matrix rows (counted from the top of each section, header excluded): section 1: 51, 59, 61, 62; section 5:
9, 18.

### Settled in this ticket

These fill gaps of the spec.

- An operation record that cannot be read counts as an unfinished operation. The plan states the earlier
  state in that case.
- Once the settings are saved, the operation no longer counts as unfinished.
- Design item 6 of T-0005 says when an operation counts as unfinished. The record gains what that rule needs: whether the
  settings were saved and whether a service was touched. An operation that replaces or continues an unfinished one, a
  `stop` included, carries over its name and its earlier state.
- The plan says whether a record has to survive a loss of power at the moment it is written.
- A system file is restored only while it still has RISU's temporary content; otherwise it is left alone and
  the Operator is told.
- Whether a recorded `stop` is still in progress is told by the lock file of `stop` (T-0008).
- The line in the lock file of `stop` stays after `stop` has ended. It counts only while the file is locked, or together with the start
  time in the record.

## 給使用者（zh-TW）

**這張票做什麼：** 主機在操作途中重新啟動或操作被強制終止後，RISU 能自己恢復。

**做完之後：** `status` 會說有未完成的操作；下一個指令會自動清理，不必手動刪檔。

## Comments

### 2026-12-22 — breakdown approved

The user approved the breakdown of the epic into 28 tickets and the differences D1 to D6 in the master
session, after two rounds of review by an independent challenger and Codex. The corrections of the second
round were applied without a third review.

### 2026-12-23 — additions after T-0005

Decided by the master under the user's advance acceptance of 2026-12-22, from the reviews of T-0005: 2 items
under "Settled in this ticket". No criterion and no dependency changed.

### 2026-12-24 — additions after T-0007 and the plan of T-0008

Decided by the master under the user's advance acceptance of 2026-12-22: the last item under "Settled in this ticket". No
criterion and no dependency changed.

### 2026-12-24 — additions after T-0008

Decided by the master under the user's advance acceptance of 2026-12-22: the last item under "Settled in this ticket". No
criterion and no dependency changed.
