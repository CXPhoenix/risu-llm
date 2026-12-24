---
id: T-0019
title: "`switch`: Basalt"
epic: 0001-trustworthy-deployments
status: todo
blocked_by: [T-0011, T-0017]
---

## Context

The same as T-0018 for Basalt.

Terms and criteria: [spec](../../.proj.specs/0001-trustworthy-deployments/spec.en.md),
[matrix](../../.proj.specs/0001-trustworthy-deployments/traceability.md).

## Deliverable

`switch` between Basalt models and settings meets the same criteria.

## Acceptance criteria

Brackets name the part of a criterion that this ticket delivers; other tickets deliver the rest.

- [ ] AC-07
- [ ] AC-09 (another name for the saved commit)
- [ ] AC-10
- [ ] AC-11
- [ ] AC-13 (`switch`)
- [ ] AC-15 (`switch`)
- [ ] AC-16 (`switch`)
- [ ] AC-17 (`switch`)
- [ ] AC-18 (`switch`)
- [ ] AC-19 (`switch`)
- [ ] AC-21 (`switch`)
- [ ] AC-23 (settings cannot be saved)
- [ ] AC-30 (`switch`)
- [ ] A healthy v0.1.0 Deployment of each Inference Engine keeps working.

Matrix rows (counted from the top of each section, header excluded): section 1: 24, 26, 27, 28, 29, 30, 31,
32, 33, 34, 35, 36, 37; section 2: 1, 6, 10; section 3: 11, 12, 15, 16, 21, 22, 23, 26; section 4: 1, 2, 3,
4, 5, 6; section 5: 6; section 7: 7.

### Settled in this ticket

These fill gaps of the spec.

- Before a service is stopped, the executable that will be used is known to exist and to run.
- The model file of the earlier revision is still there to return to (T-0011).

### Approved differences from the spec

Where they differ from the spec, these apply.

- **D2** On running services, a model-list request with the valid key that gets 502, 503 or 504 from the
  Gateway, or 503 from the Inference Engine's own port, while the engine's process listens, counts as no
  answer: a `switch` with equal settings leaves the services running and says so, as `deploy` does. Requests
  without a key or with a wrong key, the path outside the API, the reply check, and every check while an
  operation starts services follow the spec.
- **D4** The tests of a failing Gateway validation (AC-11, AC-59) may replace Caddy. All other tests keep
  the real one, except those the spec already lists.

## 給使用者（zh-TW）

**這張票做什麼：** 讓 Basalt 換模型做到和 T-0018 一樣的事。

**做完之後：** Basalt 換模型失敗時，也會退回原本的模型。

**和 spec 不同、你已同意的地方：**

- 服務執行中，帶正確 Key 查詢模型清單卻得到 502、503 或 504 時，算「忙碌」，設定相同的 `switch` 不重新啟動服務。
- 測試「Gateway 組態檔驗證失敗」時，可以用替身取代 Caddy。

## Comments

### 2026-12-22 — breakdown approved

The user approved the breakdown of the epic into 28 tickets and the differences D1 to D6 in the master
session, after two rounds of review by an independent challenger and Codex. The corrections of the second
round were applied without a third review.

### 2026-12-24 — D2 also applies to `switch`

Approved by the user in the master session on 2026-12-24 (「忙碌規則也用於 switch」). AC-10 makes a `switch` with equal
settings behave as `deploy` does; D2 named `deploy` only. No criterion and no dependency changed.
