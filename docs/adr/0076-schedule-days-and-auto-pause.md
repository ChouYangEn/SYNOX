# ADR 0076：排程指令限定星期、連續失敗自動暫停，`schedule.json` 有資料版本

- 日期：2026-12-29
- 狀態：**已採用（2026-12-30），0.3.0-alpha.9 起**；真機行為待實測，見「待實測」。
- 修訂：[0044](0044-data-versions-and-migrations.md)（`schedule.json(.enc)` 從「待接」變成接上了）、
  [0061](0061-agenda-and-pack-automation.md)（總表的 `command:<n>` 多一個 `resume` 動作）、[0065](0065-deferred-recovery-and-catch-up.md) §3（錯過太久照舊明說；暫停中的不算錯過）
- 相關：[0075](0075-waiting-board-and-process-list.md)（「在等你的」總表把自動暫停的排程列進去）
- 程式：`src/synox/schedule/days.py`（解析、顯示、下一次的時刻）、`src/synox/schedule/store.py`（`SCHEDULE` 鏈、`record_outcome`、`resume`）、
  `src/synox/schedule/runner.py`（到點判斷、記成敗、暫停時通知）、`src/synox/schedule/commands.py`（`days=`、`/schedule_resume`、〔▶ 恢復〕按鈕）、
  `src/synox/runtime/agenda.py`、`src/synox/runtime/agenda_api.py`
- 測試：`tests/test_schedule_days_pause.py`（舊格式的假資料、假時鐘、假通道）
- 標籤：**已查證**／**推測**／**待實測**。

## 背景

要讓舊的 Telegram bot 的「排程」那一組可以退役，SYNOX 的 `/schedule_*` 少兩件事（**已查證**：兩邊的程式）：

| 舊 bot 有、SYNOX 沒有 | 後果 |
|---|---|
| 限定星期（`sat`、`mon,wed,fri`、`平日`） | 只想平日跑的事，週末也會跑 |
| 連續「不可能成功」的排程自動暫停、要人恢復 | 指令被拿掉、權限變了的排程每天失敗一次、每天吵一次，沒有收尾 |

工具在 `pack.json` 宣告的排程（ADR 0061）是另一回事（每 N 分鐘、最短 15 分鐘、可以暫停），**這份不改它**。

## 決定

| # | 題目 | 決定 |
|---|---|---|
| 1 | 限定星期 | `/schedule_add HH:MM /指令 days=平日｜週末｜mon,wed,fri｜一,三,五`（不填＝每天）。存成 `days: [0..6]`（0＝週一；空＝每天）。`days=` 跟 `date=` 只能選一個。不是那幾天＝那天**不算到點、也不算錯過**；下一次的時刻跳到下一個對的那天 |
| 2 | 什麼算失敗 | 以排程擁有者的身分經 dispatcher 跑（ROUTINE），結果是 `denied`（權限擋下）、`unknown_command`（指令不存在），或執行時丟出例外。指令自己回的「失敗」字樣**不算**（那是指令的結果，不是排程跑不成）。成功一次就歸零 |
| 3 | 幾次暫停 | **連續 3 次**（`days.PAUSE_AFTER`，跟舊 bot 一樣）。暫停＝不到點跑、不算錯過、總表顯示「暫停中」；只在剛暫停那一次通知擁有者 |
| 4 | 怎麼恢復 | 通知附〔▶ 恢復〕按鈕（`sched_resume:<id>`，**綁 `schedule.resume` 節點**：dispatcher 先用按的人 authorize，只恢復按的人自己的那一筆）、`/schedule_resume <n>`、網頁總表 `command:<n>` 的 `resume`（`_authorized(schedule.resume)`）。三條都走同一個 `store.resume`，失敗次數歸零 |
| 5 | 一次性的（`date=`） | 不算成敗（跑過就刪，跟以前一樣） |
| 6 | 資料版本 | `schedule.json(.enc)` 接上 ADR 0044：0 版＝最外層清單（以前）；1 版＝`{"schema_version": 1, "items": [...]}`。排程指令的新欄位 `days`、`fails`、`paused`、`paused_at` **都是選填**（沒有＝預設），所以 0→1 只把清單包成物件、把有寫但壞掉的這幾欄清成預設；舊的項目一個字都不改（提醒照舊由 `reminder.upgrade_item` 另外轉 v2） |
| 7 | 什麼時候升 | 每個程序第一次讀那一份檔時，用 `upgrade_file`（升級前備份到 `_migration_backups/`、檔案鎖、寫回後重讀驗證）；鎖忙或步驟出錯＝這次在記憶體裡升著讀、下次再試。**不放進啟動時的 `DATA_FILES`**：檔案在保管箱裡、伺服器版每人一把金鑰，啟動的整批升級拿不到（跟 `agent_memory`、`agent_deferred` 一樣） |
| 8 | 比程式新的檔 | 不讀成舊格式、不寫（讀與寫都丟 `TooNewError`）；排程器那一輪記成失敗（提醒引擎連續失敗會通知） |
| 9 | 工具宣告的排程 | 不變：最短 15 分鐘（`packs/automation.MIN_INTERVAL_MIN`），有自己的暫停／恢復 |

## 為什麼這樣

- **選填欄位＋只包一層**：舊的項目原封不動，提醒引擎、哨兵、網頁讀的都是同一份；新欄位沒有＝跟以前一樣（每天、沒暫停）。
- **按鈕綁節點**：callback_data 是客戶端送來、可以偽造的；綁在 `schedule.resume` 上，dispatcher 先用按的人檢查權限（跟核准卡、AI 停止鈕同一個做法），
  handler 只找按的人自己的清單。
- **3 次**：跟舊 bot 一樣，擁有者已經習慣；太少會因為一次電腦睡著就停，太多會連吵好幾天。

## 退回舊版的風險（**推測**，沒有在真的舊版上跑過）

退回沒有這個改變的舊版 SYNOX（0.3.0-alpha.8 與更早）：舊程式讀到 1 版（物件）會當成空的清單——排程與提醒**看起來不見了**；這時候在舊版新增一筆，舊程式會寫回只有那一筆的清單，
蓋掉原本的。升級前的備份在 `data/_migration_backups/schedule.json(.enc).v0.<時間>.bak`（每份最多留 3 個）。
這是 ADR 0044「不服務降級」的既有取捨；要退回就先把備份複製回去。

## 真機待測

- 真的 Telegram：暫停通知上的〔▶ 恢復〕按得動、按了之後按鈕消失（`HumanTestList.md`）。
- 從 alpha.8 升上來：保管箱裡的舊排程第一次讀時升級、`_migration_backups/` 有一份備份、提醒照常響。
