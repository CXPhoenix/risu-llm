---
id: T-0026
title: "`status` shows the last operation"
epic: 0001-trustworthy-deployments
status: todo
blocked_by: [T-0020, T-0024, T-0025]
---

## Context

After a lost connection the Operator needs to learn how the operation ended.

Terms and criteria: [spec](../../.proj.specs/0001-trustworthy-deployments/spec.en.md),
[matrix](../../.proj.specs/0001-trustworthy-deployments/traceability.md).

## Deliverable

`status` shows the last `deploy`, `switch` or `restart`, and a `stop` after it: the model, the end, the
outcome, the reason of a failure, and whether the API Key was replaced.

## Acceptance criteria

Brackets name the part of a criterion that this ticket delivers; other tickets deliver the rest.

- [ ] AC-63
- [ ] A healthy v0.1.0 Deployment of each Inference Engine keeps working.

Matrix rows (counted from the top of each section, header excluded): section 1: 54; section 8: 7.

### Settled in this ticket

These fill gaps of the spec.

- An operation without a known end shows its start time and that the end is unknown.
- While an operation runs, `status` still shows the one that ended before it.
- The tests of T-0005 that read the record itself go through `status` instead.
- Besides what AC-63 asks, `status` shows when the current key replaced an earlier one, so that a rerun does
  not hide it.
- Whether a recorded `stop` is still in progress is told by the lock file of `stop` (T-0008).
- A `deploy`, `restart` or `switch` that is refused because the saved model or executable is not intact has a record (T-0010, T-0014,
  T-0015). The CLI says that nothing was changed, and `status` shows this command as the last operation.

## 給使用者（zh-TW）

**這張票做什麼：** 讓 `status` 顯示上一次操作的結果。

**做完之後：** 斷線後執行 `risu status`，就知道上次是成功、已退回還是失敗，以及 Key 有沒有換過。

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

### 2026-12-25 — additions after T-0010

Decided by the master under the user's advance acceptance of 2026-12-24: the last item under "Settled in this ticket". No
criterion and no dependency changed.
