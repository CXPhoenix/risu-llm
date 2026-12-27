---
id: T-0020
title: "A lost key file is replaced: all Inference Engines"
epic: 0001-trustworthy-deployments
status: todo
blocked_by: [T-0018, T-0019]
---

## Context

A lost or damaged key file should not end the lesson, and the Operator has to know that every key was
replaced.

Terms and criteria: [spec](../../.proj.specs/0001-trustworthy-deployments/spec.en.md),
[matrix](../../.proj.specs/0001-trustworthy-deployments/traceability.md).

## Deliverable

With an unusable key file, `deploy`, `switch` and `restart` create a new key, start the services with it,
and warn that every key handed out earlier is invalid. An unusable file that is not empty is kept under
another name.

## Acceptance criteria

Brackets name the part of a criterion that this ticket delivers; other tickets deliver the rest.

- [ ] AC-45
- [ ] A healthy v0.1.0 Deployment of each Inference Engine keeps working.

Matrix rows (counted from the top of each section, header excluded): section 8: 3, 4, 5, 6.

### Settled in this ticket

These fill gaps of the spec.

- An unusable internal key between Gateway and Inference Engine is replaced too, without a warning, because
  no Key Holder has it.
- A key file that cannot be read is not an unusable one: the operation ends and no key is replaced.
- The engine's own copy of the key is written again whenever the key is replaced.

## 給使用者（zh-TW）

**這張票做什麼：** Key 檔遺失或損壞時，自動補一把新的 Key（三種引擎）。

**做完之後：** 會清楚警告先前發出的 Key 全部失效，並提醒用 `risu key` 取得新的；原本的檔案會改名保留。

## Comments

### 2026-12-22 — breakdown approved

The user approved the breakdown of the epic into 28 tickets and the differences D1 to D6 in the master
session, after two rounds of review by an independent challenger and Codex. The corrections of the second
round were applied without a third review.

T-0020, T-0021, T-0023 and T-0025 touch the same code paths and merge one after another.

### 2026-12-23 — additions after T-0002

Decided by the master under the user's advance acceptance of 2026-12-22, from the reviews of T-0002: the last
2 items under "Settled in this ticket". No criterion and no dependency changed.

### 2026-12-26 — notes from T-0013

For the work on this ticket; scope and criteria do not change. From the reviews of T-0013, passed on by the master.

- `risu key` with a missing or unusable key file names only `risu restart` and does not say that a restart creates a new key and makes the
  keys handed out earlier invalid (`_key` in `src/risu/cli.py`, as on `main` before T-0013). `deploy.KeyFileError` does not tell a missing file
  from unusable contents. The two lines that `status` and `verify` print are in `_new_key_steps`.
- `status` and `verify` print these lines for the reason `key-missing`, which only Basalt reports so far. The CLI does not look at the engine:
  the others only have to report the reason. `status` alone then also prints the line with `risu switch` for saved files that are not intact;
  that line is true only for an engine whose `switch` creates a new key.
- Basalt writes the new key, and says that the earlier ones are invalid, before the old services stop (AC-45). If the start fails in between, the
  running services still accept the earlier key. If only the message were moved after the stop, a run that fails in between would never
  give it, because the next run finds a usable key file.
- While the services run, the Inference Engine's own copy of the key (`engine-api-key.txt` next to the key file) holds the key in use, and the key file
  could be restored from it. No message says so. `restart` replaces the copy and `stop` deletes it.
- A key file that cannot be read is refused by `restart` before and after this ticket, while `status` names `risu restart` for it.

### 2026-12-27 — from the review of T-0014

When `restart` finds a Gateway that does not check the key and the key file cannot be used either, it stops all services, as AC-19 asks. The copy of the key that
the engine reads is removed with them. Decide here whether RISU restores the key file from that copy before it stops the services. Until then the message names
`risu restart`, which refuses because of the key file.
