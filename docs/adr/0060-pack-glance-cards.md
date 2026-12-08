# ADR 0060：工具摘要卡（`web.glance`）：🔔 面板裡一個工具一個分頁，看得到今天的東西、按得到它的按鈕

- 日期：2026-12-08
- 狀態：已實作（分支 `claude/exciting-hawking-d1ik9u`；真的瀏覽器只用 Playwright 看過版面，見「真機待測」）
- 相關：[0028](0028-pack-signatures-official-badge.md) §5（面板隔開；這份**不**改它）、[0041](0041-pack-warnings.md)（列出工具的地方要帶警告）、
  [0044](0044-data-versions-and-migrations.md)（釘選有版本、有遷移，見 §8）、[0029](0029-reminder-delivery-on-notify-hub.md)（🔔 面板與鬧鐘分頁）、
  [0025](0025-guard-core-and-stepup.md) §5（DANGER、`stepup`）
- 程式：`src/synox/packs/glance.py`（新：合約——宣告、格式、輸入欄、截斷，純函式）、`src/synox/web/glance.py`（新：讀、逾時、動作的代號與重驗）、
  `src/synox/web/toolbar.py`（新：每人的釘選，有版本）、`src/synox/packs/manifest.py`（`parse_web` 的 `web.glance`）、
  `src/synox/packs/loader.py`（cli 的 route 收 `timeout`）、`src/synox/web/server.py`（`/api/glances`、`/api/glances/<pack>/do`、`/api/toolbar`）、
  `src/synox/web/static/glance.js`（新）、`static/notify.js`／`notify.css`（🔔 的工具分頁）、`src/synox/sdk/author.py`、`src/synox/sdk/__init__.py`
- 測試：`tests/test_glance.py`、`tests/js/test_glance.js`
- 規格表（作者看的）：[docs/sdk.md「摘要卡」](../sdk.md#摘要卡webglance讓你的工具出現在--面板)

## 背景

擁有者：「🔔 的鬧鐘分頁就在上面直接看得到下一個鬧鐘、可以刪、可以試響。裝的工具也要能這樣：待辦工具給今天的幾件、記帳工具給今天花了多少，
**而且要能直接按**——打卡一下、記一筆（金額＋備註）、加一行筆記——不要每次都要點進那個工具自己的面板。這個介面合約是重點，要穩、要寫清楚。」

查過現有的東西（**已查證**，這一版的程式）：

- `web.api`＋`pack.web_route(route, fn)`：`fn(user)` 回可以轉 JSON 的東西；cli pack 由同名（或 `web.routes` 指定）、`READ`、沒有必填欄位的
  command 回答（`manifest._cli_routes`、`loader.panel_route`）。權限只看群組看不看得到，cli 那一次呼叫**沒有逾時參數**。
- 面板（`web.panel`）是作者的 HTML＋JS，一律隔開在 `<iframe sandbox="allow-scripts">`（ADR 0028 §5）。
- 🔔 面板（`static/notify.js`）有「通知」「鬧鐘」兩個分頁；鬧鐘分頁**打開才讀**、不輪詢，版面是一行標題、一排按鈕、一列一列的卡、最下面一行小字。
- 工具頁執行指令一律送進固定的「🧰 工具頁」那段對話（`WebUI.send` → `dispatcher.handle`）；確認卡也在那段對話裡，用 `renderMessage` 畫。
- 第 4 關（`agent/validate.check_call`）是 AI 呼叫工具前的欄位檢查（欄位名、長度、控制字元、`欄位=` 夾帶、像金鑰的檔名、保管箱的 secret）。

## 決定

### 1. 宣告（pack.json，第 1 關）

```json
"web": {"glance": {"route": "today", "actions": ["checkin", "spend"]}}
"web": {"glance": "today"}                 ← 只有摘要、沒有按鈕（等於 actions: []）
```

- `route`：跟 `web.api` 同樣的名字規則；寫了等於也宣告了 `GET /<route>`，**完全沿用 `web.api` 的管線**：
  kind=cli 由同名（或 `web.routes` 指定）、**`READ`、沒有必填欄位**的 command 回答；kind=python 由 `pack.web_route("<route>", fn)` 回答。
- `actions`：卡片上**可以按的指令的白名單**——這個工具自己的指令名（`^[a-z][a-z0-9_]{0,31}$`，不重複，最多 8 個）；kind=cli 要每個都是
  `cli.commands` 裡的。**沒列的指令，工具回的按鈕再多也不出現。**
- 只有 kind=cli、kind=python 能寫。寫錯：**安裝時（strict）拒**、訊息講清楚；已經裝好的舊工具載入時只丟掉 `glance`、記 log，工具照樣載入。
- pack.json 在鎖裡（ADR 0028）：裝好之後才多列一個指令＝檔案對不上鎖，整個工具不載入，要重新核准。

為什麼要白名單：摘要的**內容**每次都是工具即時回的（可能被資料影響），但「卡片上能按哪些指令」是**安裝時就看得到、被鎖住的**決定。

### 2. 格式 `glance: 1`（固定、有版本）

```json
{"glance": 1, "title": "今天花了 205 元", "badge": "今天 205",
 "actions": [{"label": "記一筆", "command": "spend",
              "input": [{"field": "amount", "kind": "number", "label": "金額", "min": 0, "max": 100000, "step": 1},
                        {"field": "note", "kind": "text", "label": "備註", "placeholder": "午餐", "maxlen": 40}]}],
 "items": [{"text": "午餐 120", "sub": "12:10", "badge": "餐",
            "actions": [{"label": "刪掉", "command": "undo", "args": {"id": "31"}}]}],
 "empty": "今天還沒記帳", "more": "還有 3 筆"}
```

- 可以直接印，也可以包在 SDK 信封的 `data` 裡。`glance` 一定要是整數 1；比 1 大＝「要較新的 SYNOX」，不猜著畫。
- **SYNOX 截斷一切**（`packs/glance.py` 的常數，pack 放寬不了；完整的表在 docs/sdk.md）：`title` 40、`badge` 8（分頁與小標籤上的字）、
  `items` 8 項（多的丟掉並補「還有 N 項」）、`text` 80、`sub` 120、`items[].badge` 12、`empty`／`more` 80、`label` 12、`placeholder` 40；
  卡片上的按鈕最多 **3**、每一項最多 **2**；`args` 4 個鍵、值 100 字。每段字拿掉控制字元、雙向控制、零寬字元，換行換成空白。
- **沒有連結**：作者給的網址都只是字。唯一的連結是 SYNOX 畫的「打開工具」（到工具頁）。網頁一律 `textContent`。

### 3. 動作與輸入欄

一個動作：`{"label", "command": "<自己的指令名>", "args": {固定的值}, "input": {…} | [{…}, {…}]}`。

| 輸入欄 `kind` | 網頁畫成 | 額外的鍵 | 合得來的欄位種類（`fields[].kind`） |
|---|---|---|---|
| `text` | 一行字 | `maxlen`（1–200，預設 200） | `text` |
| `number` | 數字 | `min`、`max`、`step`（都不能是負的；`step` > 0） | `int`、`number`、`text` |
| `choice` | 下拉選單 | `options`（1–6 個、不重複、20 字內、原樣就是乾淨的字） | `choice`（每個選項都要在欄位的 `choices` 裡）、`text`、`bool` |
| `date` | 日期 | — | `text`（值是 `YYYY-MM-DD`） |
| `time` | 時間 | — | `text`（值是 `HH:MM`） |

- 每個動作最多 2 格；每格有 `field`（**那個指令的欄位名**）、`label`、`placeholder`。同一個欄位不能又寫在 `args`、又要人填。
- **那個指令的必填欄位都要有**（`args` 或輸入格）。少了＝那顆按鈕不出現（不會送出殘缺的指令、也不會跳去追問）。
- 輸入欄的形狀不合、指令對不到、種類合不來、選項不在欄位的 `choices` 裡＝**那一顆按鈕不出現**，卡片照畫（`synox-sdk check`／`run` 會說為什麼）。

### 4. 放在哪：🔔 面板裡，「通知」「鬧鐘」後面

- **釘上去的工具各一個分頁**（最多 4 個，`toolbar.MAX_TABS`；標籤是圖示＋短名字＋`badge`，例如「💰 記帳 今天 205」）。
  第 5 個以後、以及沒釘的工具，在最後一個分頁「⋯」：每個工具一列，可以〔看〕（就地打開那張卡）、〔放到面板〕／〔拿掉〕、↑↓ 排順序。
  沒有任何工具宣告 `glance`＝沒有「⋯」，面板跟以前一樣。
- 分頁的版面**跟「鬧鐘」一樣**、用同一組樣式（`ntf-where` 標題、`ntf-acts` 按鈕列、`ntf-list` 一列一張、`ntf-note` 小字）：
  最上面是作者的 `title`（沒寫就是工具名稱）＋警告標記；卡片上的按鈕（第一顆是主要的那種顏色）；帶輸入格的按鈕是一排小表單（Enter 也送）；
  項目；`more`；最下面〔打開工具〕〔從面板拿掉〕和一行小字「這一頁的內容是「工具名」給的，不是 SYNOX 的；按鈕＝你自己下這個工具的指令。」
- **打開那一頁才讀**、按 ⟳ 再讀、按了按鈕之後再讀；**不輪詢**。
- **側欄 ⏰ 旁邊的小標籤**（選用，保留）：釘上去的工具一個（圖示＋`badge`，例如「✅ 3」），最多 6 個；點了＝打開面板的那一頁（排在第 5 個以後的打開「⋯」
  並展開那一張）；〔＋〕、「⋯」打開「⋯」分頁。小標籤的字只在載入頁面、分頁回到前景（超過 5 分鐘）、按了按鈕、改了釘選時讀（只讀釘上去的）。
- **不會自己釘**：新裝的工具在安裝完成頁、工具頁的卡上出**一次**「這個工具可以放到 🔔 面板」〔放到面板〕〔不用〕，按了哪個都不再出。

為什麼在 🔔 不在主控台：主控台只有擁有者看得到；🔔 每個人、每一頁都按得到；擁有者的原話是「像鬧鐘那樣」。

### 5. 讀：每張卡各自逾時、壞掉的只壞那一張

`GET /api/glances[?only=pinned|<pack>]` → `{"cards": [...]}`。對這個人：

1. 只看**已經載入**的工具：沒有鎖、警告沒確認、被拒的根本沒載入，**什麼都不顯示**（ADR 0028 §4、0041）。
2. 群組這個人看得到（`registry.visible`＝`policy.decide`）；cli 的那個 command 再問一次 `policy.decide(via=TYPED)`。
3. 載入後檔案被改過（`tampered_since_load`）＝不叫、「暫時讀不到」；按鈕也不送（409）。
4. 每個工具在自己的工作執行緒裡叫 `fn(user)`，**所有卡共用一個期限 4 秒**（`TIMEOUT_S`）；cli 子程序也帶同樣的逾時。到期、丟例外、格式不對＝那一張
   「暫時讀不到」，其他照常。**同一個人、同一個工具同時只跑一個**，一直按也不會堆執行緒。
5. 作者回的錯誤訊息不顯示、不寫 log（只記工具名與例外型別）。`fn(user)` 只回這個人自己的（`pack.store.of(user)`）；SYNOX 不快取、不混。

**資料，不是指令；永遠不給 AI**：摘要只走這個網頁 API，不進任何對話、不進 AI 的提示或記憶、不進通知中心。按了按鈕也只是這個人自己下指令，AI 不參與。

### 6. 動作的安全規則（按下去發生什麼）

1. **畫卡片時**每一顆按鈕都過 `Glances.action_problem`：指令在**現在的** `web.glance.actions` 裡；是這個工具群組底下的節點（指不到別的工具或系統指令）；
   不是群組、不是 `interactive`、不包別的指令（`wraps`）、不要 `/sudo`（`policy.elevated`）、沒有驗證碼欄位；`args` 的鍵是那個指令的欄位、
   值過 `arg_problem`（不能空、換行、看不見的字元、以 `/` 或 `-` 開頭、含「欄位名=」）與欄位自己的檢查；輸入欄合得來（§3）；必填都有；
   `policy.decide(via=TYPED)` 放行。過不了的那一顆不出現。
2. 過了的按鈕換成一個**代號**（`secrets.token_urlsafe`，記在伺服器記憶體）：綁**這個人、這個工具、這個指令、固定的值、輸入欄的規則**，30 分鐘失效，
   全部最多 4000 個（舊的先丟）。網頁拿到的只有代號、指令名、輸入欄的形狀——**固定的值不在網頁上**，改不了。
3. 按下去：`POST /api/glances/<pack>/do {"action": 代號, "command": 指令名, "values": {欄位: 值}, "confirm": bool}`（登入、CSRF、Origin 照舊）。伺服器：
   - 每人每 60 秒最多 20 次（`PRESS_LIMIT`），超過 429「按太快了」；
   - 工具這個人看得到（404）；代號存在、是這個人的、是這個工具的、沒過期（409，網頁重新讀卡片）；指令名對得上代號（400）；
   - **再跑一次第 1 步的全部規則**（宣告、權限、欄位改了就不行；權限不夠 403 並說原因）；
   - `values` 的鍵剛好是輸入欄（400）；每個值過輸入欄的規則（`input_problem`：長度、數字範圍與倍數、選項、日期、時間）、`arg_problem`、
     欄位自己的檢查（`Field.check`，cli 的就是 `typed_check`）；
   - **第 4 關** `check_call(app, node, 全部的值, user)`：跟 AI 呼叫同一套；
   - 檔案被改過（409）；
   - DANGER 或工具要求確認（`commands[].confirm`、pack.json 的 `stepup`）而且沒帶 `confirm: true`＝**不執行**，回 `{"confirm": "確定要執行「…」嗎？…", "text": 指令}`，
     網頁畫 **SYNOX 自己的確認框**（寫出真正會送出的那一行指令，不是作者的按鈕字），人按「確定」才帶 `confirm: true` 再送一次（再全部驗一次）；
   - 組出 `/<指令> 欄位=值 …`，**跟工具頁一模一樣**送進「🧰 工具頁」那段對話：同一個 `authorize`（＝`policy.decide`，所以 DANGER 的
     「危險動作要解鎖」照樣生效）、工具自己回 `needs_confirm` 就出同一張確認卡（網頁畫在那一頁裡，按 ✅ 才真的做）。
4. 結果：第一句回覆用短 toast 顯示（`textContent`，80 字內），卡片重新讀，小標籤的 badge 也更新。結果也留在「🧰 工具頁」對話裡。
5. **永遠不自己跑**：一定要人按。WRITE 不另外問（打卡要一下就好；按鈕是 pack.json 白名單裡、你看得到的指令）；DANGER 一定先問。

### 7. SDK 與檢查

- `synox.sdk.author`（單檔版 `synox_sdk.py` 一起）：`glance(items, title=, badge=, actions=, empty=, more=)`、`glance_item(...)`、
  `glance_action(label, command, input=, **args)`、`glance_input(field, kind, label=, placeholder=, maxlen=, min=, max=, step=, options=)`：
  組 `glance: 1` 的物件，**照同一份上限先擋**（超過的直接 `ValueError`，作者在自己的電腦就知道）。`SDK_VERSION` 這次沒動（見「待決定」）。
- `synox-sdk init --glance`：python 範本多一個 `today` route 與一顆帶輸入格的〔記一筆〕；cli 範本多一個 `today` command 與一顆〔說一句〕。
- `synox-sdk check`：看宣告（route、可以按的指令），**不執行任何程式**（check 也拿來看別人給的工具）；`--run-glance` 才跑一次 cli 的摘要並照規則檢查。
- `synox-sdk run <route>`：照 `packs/glance.problems`（跟 SYNOX 同一份規則，包含「按鈕的指令沒列在 web.glance.actions」）列問題，
  再印文字預覽：分頁、側欄小標籤、標題、按鈕（含輸入格）、項目。

### 8. 資料與版本（ADR 0044）

- 摘要的資料是工具自己的（版本照工具的 `data_schema`）；SYNOX 不快取。動作代號只在記憶體（重開＝重新整理卡片，不用遷移）。
- **釘選**是新的持久化資料：每人一份，存在網頁偏好（`web/toolpage.UserPrefs`，有保管箱＝那個人的金鑰）的 `toolbar` 鍵：
  `{"schema_version": 1, "pins": [...], "hinted": [...]}`。讀寫都過 `web/toolbar.TOOLBAR`（`datastore.migrate.Chain`）：
  沒有版本號＝0 版、有 0→1 的步驟；比這版新＝只讀、不覆蓋（存的時候 409）。測試用舊格式的假資料。
- 合約本身有版本（`glance: 1`）。之後加欄位＝新版本號；SYNOX 看到比自己新的就說「要較新的 SYNOX」。

## 想過、沒採用的

- **讓作者的面板直接嵌進 🔔**：就是把 ADR 0028 §5 隔開的東西搬到主頁旁邊；不要。
- **網頁送指令名＋全部參數**：網頁可以被改，固定的值（例如「刪掉第 31 筆」）一定要留在伺服器；代號＋重驗才擋得住。
- **每次按都重新叫一次工具拿動作**：慢、而且按的那一刻內容可能已經變了（按到別的項目）。代號綁的是**你看到的那一顆**。
- **輪詢每個工具**：太重，慢的工具會拖累通知的輪詢。
- **WRITE 也一律先問**：打卡、記一筆變成兩下；白名單＋第 4 關＋工具自己的 `confirm`／`needs_confirm` 已經夠，危險的一定問。
- **動作走 AI 的核准卡**：核准卡是給 AI 發起的事；這裡是人按的，走人打字的同一條路才對。
- **放在側欄的一排小標籤裡展開**：擁有者看過後改成 🔔 面板的分頁（跟鬧鐘同一個地方、同一種樣子）；小標籤留著當捷徑。

## 誠實清單（擋不了的）

- 作者可以在字裡寫誤導的話（例如「SYNOX 提醒你…」）。分頁標籤、工具名稱、警告標記、最下面那行小字是 SYNOX 的，作者蓋不掉；內容是作者的。
- 按鈕字可以跟實際做的事不一樣：能按的指令是 pack.json 白名單裡的（安裝時看得到）；DANGER 與要求確認的會先看到真正的指令。
- python 工具卡住的那個執行緒停不掉；只保證它不拖住面板、不一直堆。
- 沒有 command 的 python 工具沒有群組，摘要也就不會出現（工具至少要有一個指令）。

## 待決定

- `SDK_VERSION` 要不要升一個 MINOR（多了 `glance_input`、`glance(badge=, actions=)`）：升了，產生的 `requires.sdk` 範圍會跟著變；這次先不動，留給擁有者。

## 真機待測

- 真的瀏覽器：分頁多一排時的排版、手機寬度（360px）下的小表單、數字鍵盤、日期／時間選擇器、深淺色（Playwright 在這台看過，見 PR 說明）。
- 真的 cli 工具在 Windows 上逾時被收掉（JobRunner 的 Job Object）。
- 開了「危險動作要解鎖」的人按 DANGER 的按鈕：解鎖提示（`SynoxStepUp`）在 🔔 面板裡的樣子。
