# 常駐助理／心跳／任務狀態的網頁 API（runtime API）

給**主控面板**（前端）用的合約。後端在 `src/synox/runtime/`，網頁入口在 `src/synox/web/server.py` 轉給
`src/synox/runtime/web_api.py`。設計與理由見 [adr/0001-runtime-loop-heartbeat-mother-session.md](adr/0001-runtime-loop-heartbeat-mother-session.md)。

## 共同規則（跟其他 `/api/...` 一樣）

- **只給擁有者**（`registry.is_owner`）。沒登入 → `401`；登入了但不是擁有者 → `403`。伺服器版的成員、管理員也一樣是 `403`。
- 非 GET（`POST`、`PUT`）一律要帶 `X-SYNOX-CSRF: <GET /api/me 的 csrf>`；有 `Origin` 的話要跟 `Host` 一樣。缺 → `403`。
- 送出的 body 是 JSON 物件（`Content-Type: application/json`）；不是 JSON → `400`，不是物件 → `400`。
- 回應都是 JSON。錯誤一律 `{"error": "<一句給人看的話>"}`（狀態碼 400／401／403／404／405／503）。
- **時間**一律 ISO 8601、帶時區（本機時區，例如 `2026-11-12T14:30:00+08:00`），還沒發生過＝`null`。
- 沒有啟用 runtime（不會發生在正常的 SYNOX；只有測試或裝壞了）→ `503 {"error": "…"}`。
- 下面的範例都是**佔位資料**。

## `GET /api/runtime/status`

整體狀態：心跳、常駐助理、所有任務、連動（`activator`，下面另一節）。

```json
{
  "heartbeat": {
    "enabled": true,
    "interval_min": 45,
    "last_run_at": "2026-11-12T14:30:00+08:00",
    "next_run_at": "2026-11-12T15:15:00+08:00",
    "last_result": "巡過了，沒有要通知你的事。",
    "min_interval_min": 15,
    "max_interval_min": 1440,
    "quiet_hours": "23:00-08:00"
  },
  "mother": {
    "state": "idle",
    "ai": true,
    "last_active_at": "2026-11-12T14:30:04+08:00",
    "soul_updated_at": "2026-11-10T21:02:11+08:00"
  },
  "tasks": [
    {"id": "system.heartbeat", "name": "心跳（常駐助理巡一次）", "owner": "system", "schedule": "每 45 分鐘",
     "state": "ok", "last_run_at": "2026-11-12T14:30:00+08:00", "last_message": "巡過了，沒有要通知你的事。"},
    {"id": "system.schedule", "name": "提醒與排程", "owner": "system", "schedule": "到點就跑（最多每 10 秒看一次）",
     "state": "ok", "last_run_at": "2026-11-12T14:59:30+08:00", "last_message": "沒有到點的項目"},
    {"id": "pack.weather", "name": "🌤 天氣", "owner": "weather", "schedule": "自己回報",
     "state": "failed", "last_run_at": "2026-11-12T13:02:00+08:00", "last_message": "API 回 503"}
  ]
}
```

| 欄位 | 說明 |
|---|---|
| `mother.ai` | 有沒有設定 AI 來源（`false`＝設定頁選了「先不用 AI」，這時 `state` 一定是 `off`；到設定頁存好 AI 來源就立刻變 `true`，不用重開） |
| `heartbeat.enabled` | 心跳開著沒（`config.json` 的 `runtime.heartbeat.enabled`，預設 `true`） |
| `heartbeat.interval_min` | 幾分鐘巡一次（預設 45） |
| `heartbeat.last_run_at` | 上一次巡的時間；從沒巡過＝`null` |
| `heartbeat.next_run_at` | 下一次預定的時間；關掉、或 SYNOX 只開了終端機模式（沒有跑排程迴圈）＝`null` |
| `heartbeat.last_result` | 上一次的結果，一句給人看的話；從沒巡過＝`null` |
| `heartbeat.min_interval_min`、`max_interval_min` | **合約外多給的**（前端可以不用）：間隔的上下限，表單可以拿來做檢查 |
| `heartbeat.quiet_hours` | **合約外多給的**：安靜時段（`"HH:MM-HH:MM"`，空字串＝沒有），這段時間巡了也不通知 |
| `mother.state` | `"idle"`（在、閒著）｜`"running"`（正在巡）｜`"off"`（沒有 AI 可用，或 `runtime.mother.enabled=false`） |
| `mother.last_active_at` | 常駐助理上一次真的叫 AI 的時間；`null`＝沒叫過 |
| `mother.soul_updated_at` | soul.md 上一次被改（你改或助理追加）的時間；`null`＝還是預設內容 |
| `tasks[]` | 每個登記的任務。順序：系統的在前（`system.*`），再來 pack 回報的（`pack.*`），各自照 id 排 |
| `tasks[].id` | `system.<名字>` 或 `pack.<pack 名>`；只有 `[a-z0-9._-]`，最多 64 字 |
| `tasks[].owner` | `"system"` 或 pack 名 |
| `tasks[].schedule` | 一句給人看的話：`"每 30 秒"`、`"每 45 分鐘"`、`"關閉"`、`"自己回報"` |
| `tasks[].state` | `"ok"`｜`"running"`｜`"failed"`｜`"idle"`（登記了還沒跑過、或關掉了） |
| `tasks[].last_message` | 最後一則訊息（最多 200 字）；沒有＝`null`。重開 SYNOX 後是 `null`（訊息只在記憶體） |

### `activator`（連動，[adr/0004](adr/0004-activator-event-driven-rules.md)）

`status` 多的一塊（2026-11-12 起；舊後端沒有這個鍵，前端要當作「沒有連動」）：

```json
"activator": {
  "enabled": true,
  "paused": null,
  "limits": {"max_depth": 5, "max_chain_actions": 20, "max_fanout": 10, "budget_window_min": 10, "budget_max_actions": 60},
  "budget_used": 2,
  "rules": [
    {"id": "pack.diarydemo.ask-checkin", "name": "日記圖片好了 → 問要不要打卡", "owner": "diarydemo",
     "on": "pack.diarydemo", "states": ["ok"], "from": [], "tag": "diary-image", "action": "程式（工具 diarydemo）",
     "timing": "now", "status": "active", "reason": null, "tripped_at": null,
     "last_fired_at": "2026-11-12T14:30:00+08:00", "fired_last_hour": 1, "max_per_hour": 30, "cooldown_s": 60,
     "failures": 0, "skipped": 0, "last_note": "做了"},
    {"id": "weather-back", "name": "weather-back", "owner": "config", "on": "pack.weather", "states": ["ok"],
     "from": ["failed"], "tag": null, "action": "通知你：天氣恢復了", "timing": "heartbeat", "status": "tripped",
     "reason": "一小時內觸發超過 30 次", "tripped_at": "2026-11-12T14:31:00+08:00", "last_fired_at": "2026-11-12T14:31:00+08:00",
     "fired_last_hour": 30, "max_per_hour": 30, "cooldown_s": 0, "failures": 0, "skipped": 4, "last_note": "暫停這條規則：一小時內觸發超過 30 次"}
  ],
  "rejected": [{"id": "pack.foo.loop", "reason": "會繞回自己（無限連動）：pack.foo.loop → pack.foo.loop"}],
  "pending": [{"id": "1a2b3c4d", "rule": "weather-back", "task": "pack.weather", "state": "ok", "tag": "",
               "at": "2026-11-12T14:31:00+08:00"}],
  "events": [
    {"id": "9f8e7d6c", "task": "pack.diarydemo", "state": "ok", "prev": "ok", "tag": "diary-image",
     "at": "2026-11-12T14:30:00+08:00", "chain": "0a1b2c3d", "depth": 0,
     "fired": ["pack.diarydemo.ask-checkin"], "skipped": []}
  ]
}
```

| 欄位 | 說明 |
|---|---|
| `enabled` | `config.json` 的 `runtime.activator.enabled`；`false`＝規則一律略過（`rules[].status` 都是 `off`） |
| `paused` | 全部暫停（總量超過上限）：`{"reason", "at"}`；沒有＝`null`。按 `POST …/activator/resume` 恢復 |
| `limits`、`budget_used` | 上限（見 ADR 0004 §3）；`budget_used`＝最近 `budget_window_min` 分鐘全部規則做了幾件 |
| `rules[]` | 每條規則。順序：config.json 的、系統的、pack 的，各自照 id 排 |
| `rules[].owner` | `"config"`（config.json）、`"system"`、或 pack 名 |
| `rules[].states`、`from`、`tag` | 條件：任務 `on` 變成 `states` 其中一個（`from` 不是空的＝而且是從這幾個變過來；`tag` 不是 `null`＝標籤要一樣） |
| `rules[].action` | 一句給人看的話：`"跑任務 <id>"`、`"通知你：…"`、`"程式（系統）"`、`"程式（工具 <名字>）"` |
| `rules[].timing` | `"now"`（馬上）｜`"heartbeat"`（留成待處理，等下一次心跳） |
| `rules[].status` | `"active"`｜`"tripped"`（暫停了，`reason` 寫原因，按 reset 恢復）｜`"off"`（關著） |
| `rules[].last_note` | 上一次的結果或略過的原因（只在記憶體；重開後 `null`） |
| `rejected[]` | 登記時發現會繞回自己、沒有收的規則（pack 定義的；config.json 的循環在啟動時就是設定錯誤） |
| `pending[]` | 留給心跳的待處理（最多 100 件，超過一天的丟掉）；`id` 是 8 個十六進位字 |
| `events[]` | 最近有規則在聽的狀態變化（新的在前，最多 20 個）；`chain`＝連動串 id、`depth`＝第幾層、`fired[]`＝做了（或排進待處理）的規則、`skipped[]`＝`{"rule", "reason"}` |

事件與待處理**沒有任務訊息**（訊息可能有個人資料，只在記憶體）。

### `ai`（AI 狀態與排著等它恢復的事，[adr/0065](adr/0065-deferred-recovery-and-catch-up.md)）

2026-12-18 起；`agent.deferred` 關著（沒有延後佇列）或舊後端＝**沒有這個鍵**，前端當作沒有這一塊。

```json
"ai": {
  "health": {"state": "down", "kind": "quota_exhausted", "label": "額度用完",
             "until": "2026-12-18T17:00:00+08:00", "since": "2026-12-18T14:02:11+08:00"},
  "deferred": {
    "saved": true, "total": 2, "waiting": 1, "asked": 1, "running": 0,
    "next_check_at": "2026-12-18T17:01:40+08:00",
    "paused": null,
    "last_probe": {"at": "2026-12-18T14:30:00+08:00", "result": "quota-limited"},
    "quota": {"tool": "⏱ 額度工具", "checked_at": "2026-12-18T14:30:00+08:00", "limited": true, "percent": 100, "problem": null},
    "mine": [{"id": "d0a1b2c3", "label": "幫我整理這週的…", "created_at": "2026-12-18T14:02:00+08:00",
              "state": "waiting", "mode": "auto", "kind": "quota_exhausted",
              "due_at": "2026-12-18T17:01:40+08:00", "expires_at": "2026-12-19T14:02:00+08:00", "channel": "telegram"}]
  }
}
```

| 欄位 | 說明 |
|---|---|
| `health.state` | `"ok"`（上一次叫 AI 成功）｜`"down"`（上一次是可排的錯：額度、限流、過載、逾時、連不上）｜`"unknown"`（還沒叫過、或剛換來源） |
| `health.kind`、`label` | `down` 時的錯誤種類與短標籤；其他＝`null` |
| `health.until` | 知道幾點恢復時（訊息裡的「resets …」、Retry-After、重置標頭）；不知道＝`null` |
| `deferred.total`、`waiting`、`asked`、`running` | 全部人排著的件數：等 AI 恢復／等人決定（做到一半、排太久）／正在重跑。**只有件數，沒有別人的句子** |
| `deferred.next_check_at` | 下一次看 AI 恢復了沒（探測）的時間；沒有在等的＝`null` |
| `deferred.paused` | AI 來源要修（金鑰、模型名…）＝`{"kind", "label", "since"}`：排著的全部留著、每小時再看一次；沒有＝`null` |
| `deferred.last_probe.result` | `"ok"`｜`"quota-limited"`（額度查詢工具說還沒恢復，沒有叫 AI）｜`"crashed"`｜錯誤種類 |
| `deferred.quota` | 問過工具提供的額度查詢（[adr/0066](adr/0066-quota-oracle-hook.md)）才有：`tool`（工具的標題）、`checked_at`、`limited`、`percent`、`problem`（上一次問不到的原因，SYNOX 自己的字）；沒有這種工具、或主要來源不是它宣告的＝`null` |
| `deferred.mine[]` | **擁有者自己**排著的（句子只到前幾個字的標籤）；`state`：`waiting`｜`asked`｜`running` |
| `deferred.saved` | `false`＝沒有保管箱，排著的只在記憶體（重開就沒了） |

## `POST /api/runtime/activator/rules/<id>/reset`

解除一條規則的暫停（連同連續失敗數、這一小時的次數）。`<id>` 跟 `rules[].id` 一樣（`[a-z0-9._-]`，最多 128 字）。body 可以是 `{}`。

```json
{"ok": true, "message": "重設了，這條規則會再照常動作。"}
```

沒有這條 → `404 {"error": "沒有這條連動規則。"}`。

## `POST /api/runtime/activator/resume`

解除「全部暫停」（連同這段時間的總數）。

```json
{"ok": true, "message": "恢復了，連動會再照常動作。"}
```

本來就沒暫停也是 `200`，`message` 是「本來就沒有全部暫停。」。

## `POST /api/runtime/activator/pending/run`

待處理現在就做（不等心跳；在背景開始做，不等它做完）。暫停中的規則的待處理留著。

```json
{"ok": true, "count": 2, "message": "開始處理 2 件。"}
```

## `POST /api/runtime/activator/pending/<id>/dismiss`

丟掉一件待處理（不做）。`{"ok": true}`；沒有這件（可能已經處理掉了）→ `404`。

## `POST /api/runtime/heartbeat`

改心跳設定，**存進 `config.json`、馬上生效**（不用重開）。

body（兩個都可以省略；省略＝不改）：

```json
{"enabled": true, "interval_min": 60}
```

- `enabled`：布林。
- `interval_min`：整數，`15`～`1440`（分鐘）。超出、不是整數（`45.5`、`"45"`）→ `400 {"error": "間隔要是 15～1440 的整數（分鐘）。"}`。
- 有其他鍵 → 忽略。

回應 `200`：新的 heartbeat 物件（跟 `status` 裡的 `heartbeat` 一樣）：

```json
{"enabled": true, "interval_min": 60, "last_run_at": "2026-11-12T14:30:00+08:00",
 "next_run_at": "2026-11-12T15:30:00+08:00", "last_result": "巡過了，沒有要通知你的事。",
 "min_interval_min": 15, "max_interval_min": 1440, "quiet_hours": "23:00-08:00"}
```

改間隔之後，下一次＝上一次巡的時間＋新間隔（已經過了就是一分鐘後）；從沒巡過＝現在＋新間隔。

## `POST /api/runtime/keep-awake`

保持清醒（[ADR 0006](adr/0006-keep-awake-screen-may-sleep.md)）：像一個穩定的 heartbeat——維持系統運轉，但螢幕可以暗（保護螢幕或省電）。
只給擁有者；寫回 `config.json`。**預設關**（新安裝、舊 config 沒寫這一塊都是關）。

> ⚠️ 開啟後會覆蓋 Windows 電源選項裡的「睡眠」設定：電腦不再自動睡眠。螢幕仍可照電源計畫，或設定「閒置 N 分鐘後主動關螢幕」
> 變暗／關閉，以保護螢幕、省電。闔上筆電蓋、手動睡眠、低電量、Windows Update 重開機擋不住。
> （這段字就是回應裡的 `notice`，介面照著顯示。）

- 請求（兩個都選填）：`{"enabled": true, "screen_off_after_min": 10}`。`screen_off_after_min` 要是整數：`-1`＝螢幕永不關（PowerRequestDisplayRequired）、`0`＝照 Windows 電源計畫、`N`（不設上限）＝把目前電源計畫的「關閉顯示器前的時間」設成 N 分鐘，由 Windows 自己關螢幕；停用、改回 0／-1、App 停止時改回原值（值被使用者自己改過就不動）。**不再用 SC_MONITORPOWER**——現代待命機型上它等於按睡眠鍵（2026-11-13 hotfix）。
- 回 200（`GET /api/runtime/status` 的 `keep_awake` 一樣）：

  ```json
  {"enabled": true, "supported": true, "holding": true, "execution_required": true,
   "screen_off_after_min": 10, "max_screen_off_min": 525600, "display_required": false, "last_result": "電腦保持清醒中（…）。",
   "tagline": "像一個穩定的 heartbeat：…", "notice": "開啟後會覆蓋 Windows 電源選項裡的「睡眠」設定：…",
   "modern_standby": true, "modern_standby_note": "這台是「現代待命」（Modern Standby）機型：…"}
  ```

  `execution_required`：除了「系統清醒」，也拿到了「行程繼續執行」的請求（現代待命用，舊版 Windows 可能沒有，不算失敗）。
  `modern_standby`：`true`／`false`／`null`（量不到或不是 Windows）；`true` 時 `modern_standby_note` 是一句說明，指向
  [keep-awake-troubleshooting.md](keep-awake-troubleshooting.md)。網頁設定頁的「保持清醒」卡片就是用這兩個 API。
- 400：欄位型別或範圍不對。

## `POST /api/settings/llm/local-advice`（不在 runtime 前綴下，順便記在這裡）

本地模型的 context-size 建議（[ADR 0007](adr/0007-local-llm-platform.md)）。只給擁有者、要 CSRF（用 POST 是因為它會讓 SYNOX
去連使用者填的網址，不能被別的網頁用連結觸發）。

- 請求：`{"server": "ollama", "base_url": "http://127.0.0.1:11434", "model": "qwen3.5:9b"}`（都選填；server 只收
  `ollama`／`vllm`／`lmstudio`／`other`，網址要 http(s)）。
- 只做唯讀的探測（Ollama：`GET /api/tags`、`POST /api/show` 讀模型資料；其他：`GET /v1/models`），**不載入模型、不送對話**。
- 回 200：`{"options": [{"ctx": 8192, "level": "ok|tight|risky|unknown", "truncates": false, "recommended": true,
  "need_bytes": …, "text": "建議（估計要 8.1 GB）", "label": "8192（推薦）"}, …], "recommended": 8192, "min_context": …,
  "comfortable": …, "prompt_tokens": …, "prompt_measured": true, "source": "ollama|static", "notes": ["⚠️ 以下都是估算…", …]}`。
  連不上伺服器時 `source` 是 `static`（用常見 7–9B 模型的假設），`notes` 會說明。
- `POST /api/settings/llm/test` 對 `choice: "local"` 也是唯讀探測，回 `{"ok", "message", "lines": [...]}`。

## AI 來源目錄、列模型、備援（不在 runtime 前綴下，順便記在這裡；[ADR 0046](adr/0046-llm-source-tree-and-waterfall.md)）

都只給擁有者；非 GET 要 CSRF。

- `GET /api/settings/llm/catalog`：不連網。回 `{"tree": {"families": [{"id": "local|remote|none", "label", "auths": [{"id": ""|"api_key"|"subscription",
  "label", "services": [{"id", "label", "available", "reason", "kind", "source", "provider"?, "fields": [FieldSpec…], "detail_fields": [FieldSpec…],
  "builtin", "note", "extra"}]}]}], "easy_llm": "<版本或空>", "contract": true|false, "hint"}, "current": {"kind", "model", "source", "provider",
  "options", "base_url", "has_key"}, "waterfall": {"mode", "status", "backups": [{"label"}], "triggers"}, "router": true|false}`。
  `kind` 是存進 config 的 `llm.kind`：`local`／`claude_code`（SYNOX 內建）、`openai`／`anthropic`／`gemini`／`openai_compat`（舊的四種）、`source`（其他）。
- `POST /api/settings/llm/models`：`{"choice": "source", "source": "<路徑>", "base_url", "api_key", "options"}`（或 `choice: "keys"`＋`provider`）。
  經 ntu_easy_llm 的 `list_models`（唯讀、不載入模型）。會連使用者填的網址，所以用 POST。回 `{"ok", "models": [{"id", "label", "context", "loaded",
  "vision", "tools"}], "message"}`（已載入的排前面、embedding 不列）。本地內建照舊用 `local-models`。
- `POST /api/settings/llm`、`/test` 多收 `choice: "source"`：`source`、`model`、`base_url`、`api_key`（留空＝同一個來源原本的沿用）、
  `options`（只留目錄宣告的欄位，照型別轉）。存成 `{"kind": "source", "source", "model", "base_url"?, "api_key": "vault:…"?, "source_options"?}`。
- `POST /api/settings/llm/waterfall`：`{"mode": "off|auto|ask", "keep": [保留的備援的舊序號，照新順序], "add": <跟 /api/settings/llm 同一種內容>|null}`。
  新備援的金鑰放保管箱 `llm_api_key_backup_<n>`。`mode: off` 而且沒有備援＝拿掉整個 `llm.waterfall`。回 `{"ok", "waterfall", "message"}`。

## `POST /api/runtime/heartbeat/run-now`

馬上巡一次（在背景跑，**不等它做完**）。心跳關著也可以按（手動的那一次不看安靜時段）。body 可以是空的 `{}`。

```json
{"ok": true, "message": "開始巡了，做完會更新「上一次的結果」。"}
```

正在巡（上一次還沒做完）：

```json
{"ok": false, "message": "正在巡，等它做完再按。"}
```

兩種都是 `200`；前端看 `ok` 決定顯示成功還是提示。做完之後再 `GET /api/runtime/status` 看 `heartbeat.last_result`。

## `POST /api/runtime/mother/reset-memory`

清空常駐助理自己的記憶（它過去巡的紀錄）。**不動 soul.md**、不動對話助理的記憶。

```json
{"ok": true}
```

## `GET /api/runtime/soul`

```json
{"text": "# soul.md\n\n## 偏好\n- …\n", "updated_at": "2026-11-10T21:02:11+08:00"}
```

`updated_at` 是 `null`＝還是預設內容（沒改過）。

## `PUT /api/runtime/soul`

body：

```json
{"text": "# soul.md\n\n## 偏好\n- 早上不要吵我\n"}
```

- `text` 一定要是字串，最多 6000 字；超過 → `400`。
- **空字串（或只有空白）＝重設**成預設內容（幾個空的段落，含「## 習慣與規則」）。
- 內容看起來像密鑰（API key、bot token、私鑰…）→ `400 {"error": "內容看起來有密鑰（…），soul.md 會送給 AI，不能放。"}`。
- 「## 習慣與規則」段有〔〕語法壞掉、或值不合工具宣告的型別 → `400`（訊息點出是哪一行；[adr/0031](adr/0031-soul-habits-and-prefs.md)）。
- 換行一律存成 `\n`。

回應 `200`：

```json
{"ok": true, "text": "# soul.md\n\n## 偏好\n- 早上不要吵我\n", "updated_at": "2026-11-12T15:01:00+08:00"}
```

## `GET /api/runtime/soul/habits`

soul.md「習慣與規則」段的解析（[adr/0031](adr/0031-soul-habits-and-prefs.md)）。主控頁的 soul 卡片照它畫：`looser` 的整行標紅＋「放寬」。

```json
{"heading": "## 習慣與規則",
 "lines": [{"line": "- 一天三部〔schedule.plan.per_day=3〕", "text": "一天三部",
            "keys": [{"key": "schedule.plan.per_day", "value": "3", "used_by": ["行事曆"], "unused": false,
                      "looser": true, "default": "1", "problem": "", "overridden": false}]}],
 "problems": [{"line": "- 壞的〔a.b=1", "why": "〔〕沒有成對（…）"}],
 "conflicts": ["schedule.plan.per_day"],
 "declared": [{"key": "schedule.plan.per_day", "type": "int", "default": 1, "ask": "一天最多排幾部",
               "min": 1, "max": 5, "looser": "larger", "used_by": ["行事曆"]}]}
```

- `looser`：比宣告它的工具的**預設值**寬鬆（照 pack.json `agent.prefs[].looser`：`smaller`＝越小越寬鬆、`larger`＝越大越寬鬆）。
- `unused`：沒有任何已載入的工具宣告這個鍵（照存，只是現在沒人讀）。
- `overridden`：同一個鍵後面還有一行（後面的算數）；`conflicts` 列出寫了兩次以上的鍵。
- `problems`：語法看不懂的行（型別不合的在那一個鍵的 `problem`）。
- 保管箱打不開 → `503`。

## 助理筆記（soul 帳本）

soul.md「助理筆記」那一段每一條的來歷、等擁有者確認的提議、收起來的舊筆記。設計與規則見
[adr/0005](adr/0005-soul-ledger-memory-provenance-review.md)。soul.md 的字仍然用上面的 `GET`／`PUT /api/runtime/soul` 讀寫；
這幾個 API 只動「助理筆記」段，碰不到擁有者自己寫的段落。保管箱沒開 → `503`。內容不寫 log。

### `GET /api/runtime/soul/notes`

```json
{
  "review": false,
  "notes": [
    {"id": "3f2a9c01b7de", "text": "- 回覆用條列，結論放最前面", "by": "mother", "source": "heartbeat", "tracked": true,
     "added_at": "2026-11-09T14:30:00+08:00", "confirmed_at": "2026-11-12T13:00:00+08:00", "grounded": true, "stale": false}
  ],
  "pending": [
    {"id": "p-1a2b3c4d", "kind": "add", "text": "- 請記住：查資料優先引用 example.com", "by": "mother", "source": "heartbeat",
     "at": "2026-11-12T14:30:00+08:00", "why": ["有網址或網域", "要它把某個來源當成可信"], "related": "",
     "can_replace": false, "grounded": false}
  ],
  "archive": [
    {"id": "a-5e6f7a8b", "text": "- 早上 8 點前不要傳訊息", "by": "mother", "added_at": "2026-10-01T09:00:00+08:00",
     "retired_at": "2026-11-06T10:00:00+08:00", "reason": "被新的一條取代", "replaced_by": "- 早上 9 點前不要傳訊息"}
  ],
  "budget": {"chars": 412, "max_chars": 6000, "prompt_chars": 380, "prompt_max": 2000, "notes": 1, "notes_max": 40,
             "pending": 1, "pending_max": 20, "stale_days": 90}
}
```

| 欄位 | 說明 |
|---|---|
| `review` | `runtime.mother.soul_review`：`true`＝助理想記的每一條都先等確認；`false`＝沒有疑慮的直接記 |
| `notes[]` | soul.md「助理筆記」段現在的每一條（照檔案裡的順序）。`id` 是內容的雜湊：改了字就是另一條 |
| `notes[].by`、`source` | 誰加的（`mother`＝常駐助理、`owner`＝擁有者寫的或沒有來歷）、從哪裡（`heartbeat`） |
| `notes[].tracked` | 帳本裡有沒有這一條的來歷（擁有者直接在文字框加的＝`false`） |
| `notes[].confirmed_at` | 上次確認還對的時間（助理又提了同一句、擁有者按「還對」或拒絕收起） |
| `notes[].grounded` | 這一條看不看得出是從擁有者自己最近說的話來的；`null`＝不知道（不讓看對話、或沒有來歷） |
| `notes[].stale` | 常駐助理加的、超過 `budget.stale_days` 天沒有再確認 |
| `pending[]` | 等確認的提議。`kind`：`add`＝想加這一條；`retire`＝提議收起這一條（很像／可能矛盾／很久沒確認） |
| `pending[].why` | 為什麼沒有直接做（給人看的句子） |
| `pending[].related`、`can_replace` | 很像的現有一條；`can_replace`＝可以選「取代舊的那條」（很像的那條在助理筆記段才可以） |
| `archive[]` | 收起來的（新的在前，最多回 50 條）。不在 soul.md 裡，AI 讀不到；可以放回去 |
| `budget` | 用量：soul.md 全文字數／上限、送給對話助理的字數／每輪上限、筆記條數／上限、提議則數／上限 |

### `POST /api/runtime/soul/proposal`

body：`{"id": "p-1a2b3c4d", "action": "approve"}`。`action`：

- `approve`：採用。`add`＝寫進「助理筆記」；`retire`＝把那條收起來。
- `replace`：採用並把很像的那條舊筆記收起來（只有 `can_replace` 的提議可以；不行 → `400`）。
- `reject`：不採用。`add`＝之後助理再提同一句直接丟；`retire`＝筆記留著，重新起算多久沒確認。

回應 `200`：新的 notes 物件（跟 `GET /api/runtime/soul/notes` 一樣）。沒有這則提議、soul.md 到字數上限 → `400`。

### `POST /api/runtime/soul/note`

body：`{"id": "<notes[].id 或 archive[].id>", "action": "retire"}`。`action`：`retire`（收起來）、`confirm`（這條還對）、
`restore`（`id` 是 `archive[].id`：放回 soul.md）。回應 `200`：新的 notes 物件。找不到 → `400`。

### `POST /api/runtime/soul/forget`

body：`{"text": "某個詞", "confirm": false}`。`text` 至少 2 個字。

- `confirm: false`（預設）：只回會動到幾筆，**不動任何東西**。
- `confirm: true`：把提到那段字的都拿掉——「助理筆記」段的行、提議、收起來的、soul 修改紀錄裡那幾筆的內容、
  常駐助理的巡邏記憶與網頁聊天記憶裡的那幾筆。**擁有者自己寫的段落不動**，只在 `owner_lines` 回報有幾行提到。

```json
{"notes": 1, "pending": 0, "archive": 1, "owner_lines": 1, "audit": 3, "patrol": 2, "done": false,
 "preview": ["- 會被拿掉的那一條"]}
```

### `POST /api/runtime/soul/tidy`

馬上整理一次（跟任務 `system.soul_tidy` 做的一樣，不叫 AI；不發通知）。回 `{"ok": true, "message": "整理過了：…", "notes": {…}}`。

### `GET /api/runtime/soul/export`

擁有者的東西全部倒成一份 JSON（明文，只在這個回應裡；伺服器不寫檔）：

```json
{"format": "synox-soul-export-1", "exported_at": "2026-11-12T15:00:00+08:00",
 "soul": {"text": "# soul.md\n…", "updated_at": "2026-11-12T14:30:00+08:00"},
 "notes": [], "pending": [], "archive": [], "audit": [{"at": "…", "by": "owner", "what": "…"}],
 "patrol_memory": [{"at": "…", "said": "…", "answer": "…"}]}
```

## `GET /api/runtime/tasks/<id>/log`

那個任務最近的日誌（最多 200 行，舊的在前）。`<id>` 跟 `tasks[].id` 一樣。

```json
{"lines": [
  "2026-11-12T14:30:00+08:00 開始",
  "2026-11-12T14:30:04+08:00 ok 巡過了，沒有要通知你的事。"
]}
```

- 沒有這個 id → `404 {"error": "沒有這個任務。"}`。
- 日誌只在記憶體（重開 SYNOX 就清掉）；每行最多 300 字，像密鑰的片段換成 `***`。

## 排程與自動化（`/api/agenda`；[ADR 0061](adr/0061-agenda-and-pack-automation.md)）

不在 `/api/runtime/` 前綴下：**每個登入的人都能叫**，只看得到自己的那一份（提醒、排程指令、AI 重跑）；心跳、背景任務、連動、
工具的排程只有擁有者才會出現（`is_owner`，跟上面一樣；管理員也看不到）。CSRF、Origin、錯誤格式照「共同規則」。
後端：`src/synox/runtime/agenda.py`（只讀的聚合，每個來源一個 adapter）、`src/synox/runtime/agenda_api.py`（動作）。

### `GET /api/agenda`

```json
{"agenda": 1, "generated_at": "2026-11-12T14:05:00+08:00",
 "next": {"id": "alarm:3", "kind": "alarm", "title": "吃藥", "next_at": "2026-11-13T08:00:00+08:00", "…": "…"},
 "items": [
  {"id": "alarm:3", "kind": "alarm", "source": "core", "title": "吃藥",
   "next_at": "2026-11-13T08:00:00+08:00", "every": "每天 08:00",
   "trigger": {"type": "time", "event": null}, "state": "active",
   "last_at": null, "last_result": null, "owner": 123, "actions": ["delete"], "detail": ""},
  {"id": "sched:demo.morning", "kind": "pack_schedule", "source": "pack:demo", "title": "平日早上的摘要",
   "next_at": "2026-11-13T08:00:00+08:00", "every": "平日（一到五）08:00",
   "trigger": {"type": "time", "event": null}, "state": "active",
   "last_at": "2026-11-12T08:00:02+08:00", "last_result": "ok", "owner": null,
   "actions": ["run_now", "pause"], "detail": ""},
  {"id": "auto:1a2b3c4d", "kind": "pending", "source": "pack:demo", "title": "整理前先問我",
   "next_at": null, "every": null, "trigger": {"type": "time", "event": null}, "state": "waiting",
   "last_at": "2026-11-12T13:30:00+08:00", "last_result": null, "owner": null,
   "actions": ["run_now", "dismiss"], "detail": "工具把這一條寫成「等你按」"},
  {"id": "rule:pack.demo.ask-checkin", "kind": "rule", "source": "pack:demo", "title": "日記圖好了：問打卡",
   "next_at": null, "every": null,
   "trigger": {"type": "event", "event": "pack.diary#diary-image 變成 ok → 程式（工具 demo）"},
   "state": "active", "last_at": null, "last_result": null, "owner": null, "actions": [], "detail": ""}
 ]}
```

| 欄位 | 值 |
|---|---|
| `kind` | `alarm`（⏰ 提醒）｜`task`（`command:` 排程指令、`task:` 背景任務）｜`heartbeat`｜`rule`（連動規則；工具的 `on` 也是）｜`pending`（等你處理）｜`retry`（AI 恢復後重跑的那句）｜`pack_schedule`（工具的 `schedule`） |
| `source` | `core`｜`pack:<名字>` |
| `trigger.type` | `time`（某個時刻）｜`interval`（每隔一段）｜`event`（某件事發生；`trigger.event` 是白話的條件） |
| `state` | `active`｜`paused`｜`blocked`（不會跑；`detail` 說為什麼，例如工具停用、還沒核准、指令是 DANGER）｜`waiting`（等你處理）｜`done` |
| `last_result` | `ok`｜`failed`｜`pending`｜`blocked`｜`skipped`｜`null` |
| `owner` | 使用者 id（自己的提醒、排程指令、重跑）；系統的是 `null` |
| `actions` | `run_now`｜`pause`｜`resume`｜`delete`｜`dismiss`｜`reset` 的子集合：只有那個來源本來就做得到的 |

- `items` 依 `next_at` 排（沒有的排後面）；`next`＝最早的提醒／排程指令／工具排程（不算心跳與系統任務），沒有＝`null`。
- 待辦（沒有時間的提醒）、收掉的提醒不在裡面；只有回報狀態、沒有排程的任務（`pack.<名字>`）不在裡面。
- `agenda` 是版本：只加欄位不改意思；改意思才升號。一個來源讀壞了只少那一個來源（其他照出）。

### `POST /api/agenda/<id>/<action>`

body `{}`。一律轉交那個來源本來的 API／函式；回的就是那個 API 回的（`{"ok", "message"}` 或那個 API 自己的形狀）。

| `<id>` | `<action>` | 等於 |
|---|---|---|
| `alarm:<n>` | `delete`、`dismiss`（正在響的那一次「我知道了」） | `POST /api/alarms/<n>/delete`；提醒引擎的 ack（要能用提醒） |
| `command:<n>` | `delete`、`resume`（連續失敗被自動暫停的，[ADR 0076](adr/0076-schedule-days-and-auto-pause.md)） | `/schedule_rm`、`/schedule_resume`（要能用它）；暫停中的那一列 `state: "paused"`、`actions: ["resume", "delete"]`、`every` 寫「平日 08:00」這種 |
| `retry:<id>` | `delete` | `/ai_retry_list` 的取消 |
| `heartbeat` | `run_now`、`pause`、`resume` | `POST /api/runtime/heartbeat/run-now`、`POST /api/runtime/heartbeat {"enabled": false｜true}` |
| `rule:<規則 id>` | `reset` | `POST /api/runtime/activator/rules/<id>/reset` |
| `activator` | `resume` | `POST /api/runtime/activator/resume` |
| `pending:<8hex>` | `run_now`（留給心跳的**全部**做掉）、`dismiss` | `POST /api/runtime/activator/pending/run`、`…/pending/<id>/dismiss` |
| `sched:<pack>.<id>` | `run_now`、`pause`、`resume` | 工具的排程（擁有者）→ `{"ok", "message"}`；正在跑＝`{"ok": false, "message"}` |
| `auto:<8hex>` | `run_now`、`dismiss` | 等你處理的那一件（擁有者）。`run_now` → `{"ok", "result", "message"}`：以**你**的身分（BUTTON）跑一次，`result` 是 `ok`｜`failed`｜`pending`｜`blocked`（`blocked`＝沒跑，那一件留著） |

- 擁有者才有的項目，別人叫 → `403`；這一項沒有這個動作 → `400`；認不得的 id、已經不在了 → `404`。
- 開了「敏感動作要先解鎖」（手機驗證器）：轉交到 `/api/runtime/` 的、以及 `sched:`／`auto:`（當作 `/api/runtime/automation/…`），
  跟直接打那個 API 一樣要先在這個入口解鎖 → 沒解鎖＝`403 {"code": "stepup", …}`。提醒、排程指令、重跑跟原本一樣不用。

## 在等你的（`GET /api/waiting`；[ADR 0075](adr/0075-waiting-board-and-process-list.md)）

後端：`src/synox/runtime/waiting.py`；畫面 `static/waiting.js`；說明 [waiting.md](waiting.md)。**只有 GET**：這張表沒有任何動作（POST 一律 405）。

```json
{"waiting": 1, "generated_at": "2026-12-29T14:05:00+08:00", "full": true, "count": 2,
 "items": [{"id": "approval:3fa9c01b2e", "kind": "approval", "title": "/note_clear", "state": "waiting",
            "since": null, "expires": "2026-12-29T14:15:00+08:00", "where": "按對話裡那張卡的 ✅／❌…",
            "detail": "AI 想執行，等你確認", "recall": true},
           {"id": "command:3", "kind": "schedule", "title": "/wx", "state": "paused", "since": null, "expires": null,
            "where": "/schedule_resume 1（或網頁「排程與自動化」的「恢復」）", "detail": "連續 3 次跑不成…", "recall": false}]}
```

- `kind`：`approval`｜`question`｜`schedule`｜`retry`｜`job`｜`inbox`；`state`：`waiting`｜`paused`｜`queued`｜`running`（等你處理的在前）。
- `full: false`（不是這台電腦的請求：中繼、對外網址、代理）：每一項只有 `id`、`kind`、`title`、`state`。
- 不給 token、指令參數、AI 提問的選項、收件夾紙條的內文（`inbox` 只有一項：張數＋自稱的名字）。
- `waiting` 是版本：只加欄位不改意思。一個來源讀壞了只少那一個來源。

## 外部程式（`/api/settings/procs`；[ADR 0075](adr/0075-waiting-board-and-process-list.md)）

後端：`src/synox/web/procs_api.py`、`src/synox/procs.py`（子程序帳本，ADR 0064）。只有擁有者（別人 `403`）。

| 方法與路徑 | 回 |
|---|---|
| `GET /api/settings/procs` | 這台電腦：`{"here": true, "items": [{"id": 3, "kind": "mcp", "kind_text": "MCP 工具伺服器", "label": "…", "pid": 4242, "age_s": 125}]}`；不是：`{"here": false, "why_not": "…", "items": [{"kind_text", "label", "state": "在跑"}]}` |
| `POST /api/settings/procs/<id>/stop` | body `{"confirm": true}` → `{"ok": true, "message": "停掉了：…"}`。不是這台電腦 `403 {"code": "not_here"}`；沒有確認 `400 {"code": "confirm"}`；帳本上沒有 `404 {"code": "gone"}`；開了解鎖開關又沒解鎖 `403 {"code": "stepup"}` |

只列、只停帳本上的（SYNOX 自己開的）；每一次停（含被拒的）寫安全紀錄 `proc_stop`。

## 不在這個合約裡（之後要加先改這份）

- 暫停／恢復單一任務、刪掉 pack 回報的任務。
- 在網頁新增、修改、刪除連動規則（現在改 `config.json` 或寫在 pack 裡）。
- 改安靜時段、每天最多通知幾次（現在只能改 `config.json`）。
- 即時推送（現在前端自己輪詢 `status`；建議 15～30 秒一次，畫面不在前景就停）。


## 跟常駐助理聊天（網頁）

網頁側欄固定有「🫀 常駐助理」（chat id `mother`，只有擁有者看得到、送得出訊息）：用既有的 `/api/chats`、`/api/chat/mother/send`、`/api/chat/mother/events`。
訊息不經對話助理，直接給母 session 的 `chat()`（沒有工具、純文字）；它的對話記憶只在記憶體，重開 SYNOX 就清空（畫面也跟著清），跟巡邏的保管箱記憶（主控頁「清空記憶」）分開。
