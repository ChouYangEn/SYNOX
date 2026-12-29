# 排程指令（`/schedule_*`）

給使用者與維護者。決定與理由在 [ADR 0076](adr/0076-schedule-days-and-auto-pause.md)；網頁的總表在 [runtime-api.md](runtime-api.md)「排程與自動化」（[ADR 0061](adr/0061-agenda-and-pack-automation.md)）。
提醒（`/remind_*`）是另一組，見 [notifications.md](notifications.md)。

## 怎麼用

| 指令 | 做什麼 |
|---|---|
| `/schedule_add 21:00 /money_month` | 每天 21:00 替你打一次 `/money_month` |
| `/schedule_add 08:00 /wx days=平日` | 只在週一到週五 08:00 |
| `/schedule_add 09:00 /news days=mon,wed,fri` | 只在週一、三、五（也可以寫 `一,三,五`、`週六`、`週末`） |
| `/schedule_add 15:30 /x date=2027-01-05` | 只在那一天跑一次（`date=` 跟 `days=` 只能選一個） |
| `/schedule_list` | 列出來（編號從 1 開始；暫停中的會標 ⏸） |
| `/schedule_rm <編號>` | 刪掉 |
| `/schedule_resume <編號>` | 恢復一個自動暫停的 |

- 排的時候會用**你的身分**先檢查一次裡面那個指令能不能排；到點時再檢查一次（跟你自己打一樣）。危險的指令要先過核准卡。
- 只有 SYNOX 開著時才會跑。晚了 60 分鐘以內照跑；晚更多不自動補，會跟你說一聲（[ADR 0065](adr/0065-deferred-recovery-and-catch-up.md) §3）。

## 連續失敗自動暫停

| 項目 | 值 |
|---|---|
| 什麼算一次失敗 | 權限擋下、指令不存在（例如工具被移除了）、執行時出錯。指令自己回「失敗」的字不算 |
| 幾次暫停 | **連續 3 次**（`schedule/days.py` 的 `PAUSE_AFTER`）；中間成功一次就歸零 |
| 暫停之後 | 不再到點跑、也不算「錯過」；通知你一次，附〔▶ 恢復〕按鈕 |
| 怎麼恢復 | 按〔▶ 恢復〕、打 `/schedule_resume <編號>`，或網頁「主控 → 排程與自動化」那一列的「恢復」 |

工具在 `pack.json` 宣告的排程（每 N 分鐘、最短 15 分鐘）不在這裡，規則見 [ADR 0061](adr/0061-agenda-and-pack-automation.md)。

## 資料

`data/schedule.json.enc`（沒有保管箱時 `data/schedule.json`；伺服器版每人一份 `data/users/<id>/`），提醒與排程指令同一份。
資料版本 1（[data-migrations.md](data-migrations.md)）：

```json
{"schema_version": 1,
 "items": [{"id": 3, "kind": "command", "time": "08:00", "date": "", "command": "/wx", "owner": 1,
            "last_run": "2027-01-04", "created": 1798000000,
            "days": [0, 1, 2, 3, 4], "fails": 0, "paused": "", "paused_at": 0}]}
```

`days`（0＝週一…6＝週日；沒有或空＝每天）、`fails`、`paused`（暫停的原因；空＝沒暫停）、`paused_at` 都是選填。
