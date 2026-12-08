# ADR 0061：排程與自動化的總表（agenda）＋工具宣告的排程與事件觸發

- 日期：2026-12-08
- 狀態：已實作（分支 `claude/exciting-hawking-d1ik9u`；網頁畫面是暫時的，之後會重新設計；真機待測見最後一節）
- 修訂：[0001](0001-runtime-loop-heartbeat-mother-session.md)（loop 多一個 `unregister`；pack 的排程是 loop 的任務）、
  [0004](0004-activator-event-driven-rules.md)（pack 的 `on` 是連動規則，防護全部照舊）
- 號碼：0060 已經給平行分支（工具的摘要卡）；這一份用 0061
- 程式：`src/synox/packs/automation.py`（宣告的檢查）、`src/synox/packs/manifest.py`（`Manifest.automation`）、
  `src/synox/runtime/automation.py`（排上 loop／activator、到點怎麼跑、`data/runtime/automation.json`）、
  `src/synox/runtime/agenda.py`（總表）、`src/synox/runtime/agenda_api.py`（`/api/agenda`）、`src/synox/runtime/__init__.py`、
  `src/synox/runtime/loop.py`、`src/synox/packs/loader.py`、`src/synox/notify/hub.py`（通知分類 `automation`）、
  `src/synox/web/server.py`、`src/synox/web/static/agenda.js`、`control.js`、`control.css`、`app.html`、
  `src/synox/sdk/author.py`（SDK 0.2.6：`schedule()`／`on_event()`）、`src/synox/sdk/__init__.py`（check、`init --schedule`、`init --from`）
- 測試：`tests/test_agenda.py`、`tests/test_agenda_pack_automation.py`、`tests/test_agenda_ui.py`、`tests/js/test_agenda.js`

## 背景

擁有者要**一個地方**清楚看到所有「時間到了、或某件事做完了會自動發生」的事：排程與週期任務、等他處理的、接下來什麼時候會觸發什麼。
這一版先把**介面合約**（後端 API、工具 SDK）做對；畫面之後會重新設計。

這些事現在散在五個地方（**已查證**，這一版的程式）：

| 來源 | 在哪 | 誰的 |
|---|---|---|
| ⏰ 提醒（v2 契約，ADR 0029） | `schedule/store`（`kind: remind`），`notify/alarms.next_at` 算下一次 | 每個人自己的 |
| 排程指令 `/schedule_add` | 同一份清單（`kind: command`），`ScheduleRunner._fire` 以 ROUTINE 跑 | 每個人自己的 |
| AI 恢復後重跑那一句（ADR 0053） | `agent/deferred.DeferredStore` | 每個人自己的 |
| 心跳、背景任務（ADR 0001） | `runtime/loop.RuntimeLoop`、`runtime/heartbeat` | 擁有者（`/api/runtime/` 只給 `is_owner`） |
| 連動規則、留給心跳的待處理（ADR 0004） | `runtime/activator` | 擁有者 |

工具（pack）要定時做事，現在只能自己在 `install` 裡開執行緒，或請使用者打 `/schedule_add`；要「某件事做完就做下一件」只有 kind=python 的
`pack.on_event`（程式）。cli 工具完全沒有。

## 決定

### 1. 不新增排程器、不新增權限系統

- 工具的時間觸發＝**RuntimeLoop 的任務**；事件觸發＝**activator 的連動規則**。沒有第三個排程器。
- 到點時一律以**擁有者**的身分經 `policy.decide`（唯一的權限判斷）＋第 4 關（`agent/validate.check_call`、`kit.parse_args`）——跟 AI 叫工具同一套。
- 總表只讀；按鈕一律**轉交那個來源本來的 API／函式**，權限、CSRF、Origin、手機解鎖（K5）都跟直接打原本的 API 一樣。

### 2. agenda 模型（`{"agenda": 1, "items": [...]}`）

`GET /api/agenda` → `{"agenda": 1, "generated_at", "next", "items"}`。每一項：

| 欄位 | 意思 |
|---|---|
| `id` | `alarm:<n>`、`command:<n>`、`retry:<d…>`、`heartbeat`、`task:<任務 id>`、`rule:<規則 id>`、`activator`、`pending:<8hex>`、`sched:<pack>.<id>`、`auto:<8hex>`、`decl:<pack>.<id>` |
| `kind` | `alarm`｜`task`｜`heartbeat`｜`rule`｜`pending`｜`retry`｜`pack_schedule` |
| `source` | `core` 或 `pack:<名字>` |
| `title` | 一行（80 字內） |
| `next_at` | 下一次（ISO，帶時區）或 `null` |
| `every` | 白話的週期（「每天 08:00」「每 45 分鐘」）或 `null` |
| `trigger` | `{"type": "time"｜"interval"｜"event", "event": "pack.diary#diary-image 變成 ok → …"｜null}` |
| `state` | `active`｜`paused`｜`blocked`（不會跑，`detail` 說為什麼）｜`waiting`（等你處理）｜`done` |
| `last_at`、`last_result` | 上一次；結果是 `ok`｜`failed`｜`pending`｜`blocked`｜`skipped`｜`null` |
| `owner` | 這個人的 id（提醒、排程指令、重跑）；系統的是 `null` |
| `actions` | `run_now`、`pause`、`resume`、`delete`、`dismiss`、`reset` 的子集合——**只有那個來源本來就做得到的** |
| `detail` | 一行說明（可以是 `""`） |

`next`＝最早的那一個提醒／排程指令／工具排程（不算心跳與系統任務，那些每幾十秒就一次）。版本：只加欄位不改意思；改意思＝`agenda` 升號。

誰看得到什麼（照各來源本來的規則，不是另一套）：提醒、排程指令、重跑只有自己的（伺服器版每人一份）；心跳、背景任務、連動、工具的排程只有擁有者
（`ui.is_owner`，跟 `/api/runtime/` 一樣；**管理員也看不到**，見「待決定」）。一個來源壞了只略過那一個來源（記 log），其他照出。

### 3. 動作：`POST /api/agenda/<id>/<action>`

| id | 動作 | 轉交給 |
|---|---|---|
| `alarm:<n>` | `delete`、`dismiss`（正在響的） | `POST /api/alarms/<n>/delete`；提醒引擎的「我知道了」（`can_alarm`） |
| `command:<n>` | `delete` | 排程清單 `remove_id`（`policy.decide` 這個人能不能用 `/schedule_rm`） |
| `retry:<d…>` | `delete` | `DeferredStore.cancel`（只拿得到自己的） |
| `heartbeat` | `run_now`、`pause`、`resume` | `/api/runtime/heartbeat/run-now`、`/api/runtime/heartbeat {"enabled"}` |
| `rule:<id>` | `reset` | `/api/runtime/activator/rules/<id>/reset` |
| `activator` | `resume` | `/api/runtime/activator/resume` |
| `pending:<8hex>` | `run_now`（全部做掉）、`dismiss` | `/api/runtime/activator/pending/run`、`…/<id>/dismiss` |
| `sched:<pack>.<id>` | `run_now`、`pause`、`resume` | `rt.automations`（擁有者；解鎖照 `/api/runtime/automation/schedules/…`） |
| `auto:<8hex>` | `run_now`、`dismiss` | `rt.automations`（擁有者；`run_now` 以**按的人**、BUTTON 跑） |

轉交到 `/api/runtime/` 的，先照**那個路徑**過手機解鎖（`stepup.sensitive_action`＋`gate`）。不支援的動作＝400；認不得的 id＝404；
不是擁有者動擁有者的項目＝403。

### 4. 工具宣告：pack.json 的 `schedule`、`on`

只給 kind=cli、kind=python；各最多 10 條；`id` 在兩邊不能重複（小寫英數字、`_`、`-`，24 字內）。

```json
"schedule": [{"id": "morning", "command": "summary", "at": "08:00", "every": "weekday",
              "args": {"days": 1}, "title": "平日早上的摘要", "jitter_min": 5, "mode": "now"}],
"on": [{"id": "ask-checkin", "when": {"task": "pack.diary", "state": "ok", "tag": "diary-image"},
        "command": "checkin_ask", "mode": "pending", "emits": ["checkin-asked"], "cooldown_s": 60}]
```

- `command` 一定是**這個工具自己的**指令，只能 READ 或 WRITE（DANGER 拒）。kind=cli 照 `cli.commands` 對：沒有、DANGER、`callers` 列了這個指令卻不含
  `schedule`、必填欄位（沒有預設值）沒在 `args` 給、`args` 給了沒宣告的欄位＝拒。kind=python 的指令寫在程式裡：載入後才對，對不到、DANGER、
  一問一答（interactive）的那一條不排（總表看得到原因）。`args` 的值：字串／數字／布林，一行、200 字內、不能 `-` 開頭。
- `every`：`day`｜`weekday`｜`weekend`｜`mon`…`sun`（配 `at` "HH:MM"，本機時間）；`"N min"`（**N ≥ 15**）；`"N h"`（1～168，不配 `at`）。
  `jitter_min` 0～30（到點時間往後隨機挪）。
- `mode`：`now`（預設）｜`pending`（到點不跑，排進「等你處理」等人按）。
- `on.when`：`task`（任務 id）、`state`（預設 ok；字串或清單）、`from`、`tag`；`emits`＝這個指令跑完可能回報的標籤（`pack.<自己>#標籤`），
  沒寫＝什麼標籤都可能；`cooldown_s`（0～86400，預設 0）、`max_per_hour`（1～600，預設 30）。
- 安裝時（`manifest.validate(strict=True)`、`synox-sdk check`）壞了＝拒裝；載入時（已裝的舊工具）壞的那一條不排、記 log。
- 舊版 SYNOX 不認得這兩個鍵＝忽略（不會跑，也不會壞）。SDK 版本 0.2.6（只加不改，`requires.sdk` 的範圍不變）。

### 5. 到點／事件來了怎麼跑（`runtime/automation.Automations.fire`）

時間觸發＝loop 任務 `pack.<名字>.<id>`（owner＝工具名字）：下一次自己算（本機時間＋jitter），交給 loop 的 `first_delay`／`next_hint`。
**失敗不照 loop 的退避重試**（listener 把下一次改回下一個時段）；連續失敗 5 次照 loop 原本的規則通知擁有者一次。電腦沒開的那幾次不補跑。
事件觸發＝連動規則 `pack.<名字>.<id>`（owner＝工具名字、`do`＝fire）：ADR 0004 的防護**全部**照舊（登記時靜態找循環、同一串連動、層數、
一串的件數、扇出、冷卻、每小時上限、動作連續失敗 5 次暫停、全部的預算）；fire 沒跑成（blocked／failed）＝丟例外，activator 記成失敗。

fire 一關一關（任何一關不過＝這一次不跑，結果 `blocked`，`detail` 說為什麼）：

1. 工具有載入、`config.pack_enabled`、檔案在載入之後沒被改過（`tampered_since_load`）。
2. 指令在、不是 DANGER（含 `effect_of(argv)`）、不是一問一答、不在工具隔離清單（`health.hidden`）。
3. `policy.decide(擁有者, 節點, via=ROUTINE)`（人按「現在執行」等你處理的那一件＝`BUTTON`，以按的人的來源判斷，要解鎖的照樣要解鎖）。
4. 第 4 關：`check_call`（欄位、值、路徑、像密鑰的值）、`parse_args`（必填）。
5. **要確認卡的不自己跑**：`mode: pending`、要當場驗證碼、要 `/sudo`（`policy.elevated`）、`needs_card`（DANGER／elevated／驗證碼）、
   `wants_confirm`（`confirm: true` 或 `stepup` 列了）＝排進「等你處理」（同一條只留一件、更新時間），通知擁有者一次（通知分類 `automation`）。
   人按「現在執行」才以 BUTTON 跑；要驗證碼的那種一律請他自己在對話裡打。
6. 執行：來源 `Origin("schedule", 擁有者, surface="automation:<pack>")`；Channel 用核准卡按 ✅ 之後那一種（`CardRunApi`：輸出照常送到擁有者的對話、
   `sync_result`＝cli 同步跑完）。工具執行中自己要確認（needs_confirm）＝卡照常送到對話，結果記成 `pending`。

暫停中的工具（停用、還沒核准、標記警告還沒確認、被改過）不載入＝沒有任務、沒有規則；總表照 `pack.json` 列出宣告的那幾條，`state: blocked`，說為什麼。
重新載入工具（`loader.load_all` 結尾 `runtime.sync_automations`）：新的登記、改了的換掉、不見的拿掉（`RuntimeLoop.unregister`、`Activator.remove`）。

### 6. 存檔 `data/runtime/automation.json`（ADR 0044）

```json
{"schema_version": 1,
 "schedules": {"<pack>/<id>": {"paused": false, "last_at": 1763000000.0, "last_result": "ok"}},
 "on": {"<pack>/<id>": {"paused": false, "last_at": …, "last_result": "pending"}},
 "pending": [{"id": "1a2b3c4d", "pack": "<pack>", "kind": "schedule", "ref": "<id>", "at": …, "why": "confirm", "event": "pack.x#tag"}]}
```

`Chain("runtime_automation", current=1)`，0→1 有步驟；讀時 `upgrade_file`；壞檔改名 `.corrupt-<時間>`；比較新的版本寫的＝不讀不寫。
**沒有工具的輸出**（可能有個人資料，只在記憶體）；等你處理最多 50 件、留 24 小時。

### 7. 畫面（暫時的）

「主控」頁最上面一張卡「排程與自動化」：分三組——**等你處理**（`state: waiting`）、**即將發生**（有下一次的提醒、排程、工具排程）、
**規則與週期任務**（其他）；每一列照 `actions` 畫按鈕；全部 `textContent`。放在主控頁而不是新分頁：主控本來就是擁有者的控制室
（心跳、任務、連動都在那裡），不用動左邊的分頁列，也不碰 🔔 面板（notify.js／notify.css 另一個分支在改）。成員看不到主控頁，
他們的提醒照舊在 🔔 鬧鐘；API 已經是每人一份，之後要給成員一個畫面直接用同一個 API。

## 不做的事

- 不讓工具排別的工具的指令、不排 DANGER、不讓排程繞過確認卡。
- 不補跑電腦關著時錯過的時段（跟 `/schedule_add` 一樣）。
- 不把工具的輸出寫進 `automation.json`。
- 不改 🔔 面板；不加新的權限、角色或設定開關。

## 待決定

- 總表的 runtime 部分只給擁有者（跟 `/api/runtime/` 一樣）。擁有者說過「owner／admin」：要讓伺服器版的管理員也看到（但不能按？），要另外決定，
  因為那等於放寬 `/api/runtime/` 的規則。
- 畫面要不要另開一個分頁（給成員也看得到自己的提醒與排程），等重新設計時一起決定。

## 真機待測

- Windows 本機時間與夏令時間（台灣沒有，但別的時區有）：每天 08:00 的工具排程是否準時；`jitter_min` 的實際分布。
- 真的 cli 工具到點跑（子程序、沙盒、容器）：輸出送到 Telegram／Discord／網頁的樣子；needs_confirm 的卡。
- 「等你處理」的通知在 Telegram／Discord 的樣子（分類「🗓 排程與自動化」可以在 🔔 設定裡關）。
