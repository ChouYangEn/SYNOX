# ADR 0060：工具摘要卡（`web.glance`）：不用打開工具自己的面板，🔔 裡就看得到今天的東西

- 日期：2026-12-08
- 狀態：已實作（分支 `claude/exciting-hawking-d1ik9u`；真的瀏覽器只用 Playwright 看過版面，見「真機待測」）
- 相關：[0028](0028-pack-signatures-official-badge.md) §5（面板隔開；這份**不**改它）、[0041](0041-pack-warnings.md)（列出工具的地方要帶警告）、
  [0044](0044-data-versions-and-migrations.md)（核心不存任何新資料，見 §7）、[0029](0029-reminder-delivery-on-notify-hub.md)（🔔 面板與鬧鐘分頁）
- 程式：`src/synox/packs/glance.py`（新：宣告與格式的規則、截斷，純函式）、`src/synox/web/glance.py`（新：讀、逾時、動作）、
  `src/synox/packs/manifest.py`（`parse_web` 的 `web.glance`）、`src/synox/packs/loader.py`（cli 的 route 收 `timeout`）、
  `src/synox/web/server.py`（`GET /api/glances`、`POST /api/glances/<pack>/do`）、`src/synox/web/static/glance.js`（新）、
  `src/synox/web/static/notify.js`／`notify.css`（🔔 的第三個分頁「工具」）、`src/synox/sdk/author.py`（`glance()` 等小幫手）
- 測試：`tests/test_glance.py`、`tests/js/test_glance.js`

## 背景

擁有者：「🔔 的鬧鐘分頁就在上面直接看得到下一個鬧鐘、可以刪、可以試響。裝的工具也要能這樣：待辦工具給今天的幾件、記帳工具給今天花了多少，
不要每次都要點進那個工具自己的面板。」

查過現有的東西（**已查證**，這一版的程式）：

- `web.api`＋`pack.web_route(route, fn)`：`fn(user)` 回可以轉 JSON 的東西；cli pack 由同名（或 `web.routes` 指定）、`READ`、沒有必填欄位的
  command 回答（`manifest._cli_routes`、`loader.panel_route`）。主頁用 `GET /api/packs/<name>/<route>`（cookie），隔開的面板用票。
  **權限只看群組看不看得到**（`WebUI._pack_visible`），cli 的那一次呼叫**沒有逾時參數**（用 `cli.timeout`，最長可以很久）。
- 面板（`web.panel`）是作者的 HTML＋JS，一律隔開在 `<iframe sandbox="allow-scripts">`（ADR 0028 §5）。要看到內容得先到工具頁、拿票、開框。
- 🔔 面板（`static/notify.js`）有「通知」「鬧鐘」兩個分頁；鬧鐘分頁是**打開才讀**（`GET /api/alarms`），不輪詢。
- 工具頁執行指令一律送進固定的「🧰 工具頁」那段對話（`POST /api/chat/tools/send` → `dispatcher.handle`）；結果、確認卡都在那段對話裡，
  工具頁用 `renderMessage` 就地畫出來（`static/tools.js`）。

## 決定

### 1. 宣告：`"web": {"glance": "<route>"}`，只有資料

```json
"web": {"glance": "today"}
```

- `glance` 是一個 **route 名字**（跟 `web.api` 同樣的規則：小寫英數字、`-`、`_`，32 字內）。寫了就等於也宣告了 `GET /<route>`（不用再寫進 `web.api`，
  寫了也沒關係）——所以**完全沿用 `web.api` 的管線**：
  - kind=cli：由同名（或 `web.routes` 指定）的 command 回答，**一定要是 `READ`、沒有必填欄位**（`_cli_routes` 本來就擋）；
  - kind=python：`install` 裡 `pack.web_route("<route>", fn)`；`fn(user)` 只回這個人自己的（`pack.store.of(user)`）。
- 只有 kind=cli、kind=python 能寫（mcp、theme 沒有 route）。
- 寫錯（不是字串、名字不合、kind 不對、cli 對不到 READ 的 command）：**安裝時（strict）拒**，訊息講清楚怎麼改；
  已經裝好的舊工具載入時（不 strict）只丟掉 `glance`、記 log，工具照樣載入（跟 `agent` 區塊同一種處理）。
- **作者的 HTML／JS 從來不進主頁**：摘要卡是 SYNOX 自己畫的，作者只給資料。

為什麼是 route 而不是 command 名字：python pack 的資料函式不是指令節點；用 route 兩種 kind 一樣寫、一樣讀，而 cli 那邊「READ、沒有必填欄位」的檢查
本來就在 `_cli_routes`。對 cli 作者來說兩者一樣（route 預設就是同名的 command）。

### 2. 格式 `glance: 1`（固定、有版本）

```json
{"glance": 1,
 "title": "今天的待辦",
 "items": [{"text": "繳電話費", "sub": "今天 18:00 前", "badge": "急",
            "actions": [{"label": "完成", "command": "done", "args": {"id": "12"}}]}],
 "empty": "今天沒有待辦 🎉",
 "more": "還有 3 件"}
```

- 可以直接印這個物件，也可以包在 SDK 的信封裡（`{"ok": true, "data": {"glance": 1, …}}`）：SYNOX 兩種都認。
- `glance` 一定要有、一定是整數 1。比 1 大＝「這個工具比這版 SYNOX 新」，卡片顯示「需要較新的 SYNOX」、不猜著畫。沒有或不是數字＝格式不對。
- **SYNOX 截斷一切**（`packs/glance.py` 的常數，pack 放寬不了）：

  | 欄位 | 上限 |
  |---|---|
  | `title` | 40 字 |
  | `items` | 8 項（多的丟掉；有丟就在 `more` 補「還有 N 項」，作者自己寫的 `more` 優先） |
  | `items[].text` | 80 字（沒有 text 的項目丟掉） |
  | `items[].sub` | 120 字 |
  | `items[].badge` | 12 字 |
  | `items[].actions` | 每項 2 個 |
  | `actions[].label` | 12 字 |
  | `actions[].args` | 4 個鍵，值 100 字 |
  | `empty`、`more` | 80 字 |

  每段字先拿掉控制字元、雙向文字控制、零寬字元（防止看起來是 A、其實是 B），換行換成空白；不是字串的欄位當作沒寫。
- **沒有連結**：作者給的任何網址都不會變成連結（只是字）。卡片上唯一的連結是 SYNOX 自己畫的「打開工具」（到工具頁），不帶作者給的任何東西。
- 網頁一律 `textContent`（`static/glance.js`），不用 `innerHTML`。

### 3. 放在哪：🔔 面板的第三個分頁「工具」

- 跟「鬧鐘」一樣：**打開分頁才讀**、按「重新整理」再讀一次、**不輪詢**（不會每 10 秒叫一輪所有工具）。關著面板不叫任何工具。
- 一個工具一張卡（標題＝工具名稱＋警告標記，下面是作者的 `title` 與項目）。順序照工具名稱。
- 沒有任何工具宣告 `glance`＝分頁還在，只寫一行「裝的工具可以在這裡放摘要（例如今天的待辦）」。

為什麼不是主控台／首頁：主控台只有擁有者看得到（伺服器版的成員沒有）；🔔 每個人、每一頁都按得到，而且「打開才讀」的模式鬧鐘分頁已經證明可行。
擁有者的原話也是「像鬧鐘那樣」。

### 4. 讀：每張卡各自逾時、壞掉的只壞那一張

`GET /api/glances` → `{"cards": [...]}`。對這個人：

1. 只看**已經載入**的工具（`app.extras["synox_packs"]`）：沒有鎖、警告沒確認、被拒的工具根本沒載入，**什麼都不顯示**（ADR 0028 §4、0041）。
2. 群組這個人看不看得到（`registry.visible`，裡面就是 `policy.decide`）；cli 的那個 command 再問一次 `policy.decide(via=TYPED)`。
   伺服器版 third-party 的 python 工具只給擁有者（PERM-8）、沙盒不夠的 cli 工具只給擁有者（PERM-7）——都是群組可見性，自然成立。
3. 載入後檔案被改過（`pack.tampered_since_load()`）＝不叫，卡片「暫時讀不到」。
4. 每個工具在自己的工作執行緒（`app.tasks`）裡叫 `fn(user)`，**所有卡共用一個期限 4 秒**（`web/glance.py` 的 `TIMEOUT_S`）；cli 的子程序也帶同樣的
   逾時（`panel_route` 收 `timeout=`），到了就被 JobRunner 收掉。到期還沒回、丟例外、回的不是 `glance: 1`＝那一張「暫時讀不到」，其他照常。
5. **同一個人、同一個工具同時只跑一個**：上一次還沒回（卡住的 python 工具）就不再開新的，直接「暫時讀不到」——一直按重新整理也不會堆執行緒。
6. 作者回的錯誤訊息不顯示（只有 SYNOX 自己的「暫時讀不到」），也不寫進 log（log 只記工具名與例外型別）。

**資料，不是指令；永遠不給 AI**：摘要卡只走這個網頁 API，不進任何對話、不進 AI 的記憶或提示、不進通知中心。

### 5. 動作：點了＝你自己下的那個指令

- `actions[].command` 只能是**這個工具自己的**指令名（`^[a-z][a-z0-9_]{0,31}$`，沒有點、沒有斜線）；SYNOX 拿工具自己的群組接成節點路徑，
  所以**指不到別的工具或系統指令**。對不到節點、是群組、要驗證碼、`interactive`、包別的指令（`wraps`）、`DANGER`＝這個動作不顯示。
- `args` 的鍵一定要是那個指令宣告的欄位；值不能有換行、不能以 `/` 或 `-` 開頭、不能含「別的欄位名=」（不然塞得進別的參數）。不合＝這個動作不顯示。
- 列出來之前先問 `policy.decide(via=TYPED)`：這個人不能用的指令不顯示按鈕。
- 按下去：網頁 `POST /api/glances/<pack>/do {"command", "args"}`（CSRF 照舊）。伺服器**重新驗一次**上面全部的規則（不信網頁送來的），
  組出 `/<指令> 欄位=值 …`，**跟工具頁一模一樣**送進「🧰 工具頁」那段對話（`WebUI.send` → `dispatcher.handle`）：同一個 `authorize`（＝`policy.decide`）、
  工具回 `needs_confirm` 就出同一張確認卡；結果畫在卡片下面（`renderMessage`，跟工具頁一樣），也留在「🧰 工具頁」對話裡。
- **永遠不自己跑**：一定要人按。`WRITE` 的動作按下去先出 SYNOX 畫的確認（「要執行 `/todo_done id=12`（會改資料）嗎？」），寫的是**真正會送出去的指令**，
  不是作者寫的按鈕字；`READ` 的直接送。
- **`DANGER` 這一版不給**：按鈕字是作者寫的，危險的事應該在工具頁或對話裡、看得到指令全文的地方做。之後要開再另外決定。

### 6. SDK

- `synox.sdk.author`（單檔版 `synox_sdk.py` 一起）：`glance(items, title=, empty=, more=)`、`glance_item(text, sub=, badge=, actions=)`、
  `glance_action(label, command, **args)`。幫作者組 `glance: 1` 的物件、先截一次（SYNOX 還是會再截）。`SDK_VERSION` 不動（只是多幾個小函式，
  舊 SYNOX 不認得 `web.glance` 就當作沒寫）。
- `synox-sdk init` 範本**不改**（摘要卡是選用的；`docs/sdk.md` 有最小範例）。

### 7. 資料與版本（ADR 0044）

核心**不存任何新東西**：沒有快取、沒有偏好、沒有檔案。摘要的資料是工具自己的（`pack.store`／工具自己的檔），版本照工具自己的 `data_schema`。
格式本身有版本（`glance: 1`），之後加欄位＝新版本號；SYNOX 看到比自己新的就說「需要較新的 SYNOX」。

## 想過、沒採用的

- **讓作者的面板直接嵌進 🔔**：就是把 ADR 0028 §5 隔開的東西搬到主頁旁邊，還要開 iframe；不要。
- **輪詢每個工具**：每 10 秒叫一輪所有工具的 cli 子程序太重，而且慢的工具會拖累通知的輪詢。
- **SYNOX 快取摘要**：要處理每人一份、過期、版本，換來的只是少等 1 秒；先不做。
- **動作走 AI 的核准卡**：核准卡是給 AI 發起的事；這裡是人按的，走人打字的同一條路才對（工具的 `needs_confirm` 照樣出卡）。

## 誠實清單（擋不了的）

- 作者可以在 `text` 裡寫誤導的字（例如「SYNOX 提醒你…」）。卡片標題一定是 SYNOX 畫的工具名稱＋警告標記，作者蓋不掉；但內容是作者的。
- 作者可以把按鈕字寫得跟實際做的事不一樣：`READ` 的照樣直接跑（反正唯讀）；`WRITE` 會先看到真正的指令；`DANGER` 不給。
- python 工具卡住的那個執行緒停不掉（Python 沒辦法殺執行緒）；只保證它不拖住面板、不一直堆。

## 真機待測

- 真的瀏覽器：分頁切換、手機寬度（360px）下卡片與按鈕的排版、深淺色（Playwright 在這台看過一次，見 PR 說明）。
- 真的 cli 工具在 Windows 上逾時被收掉（JobRunner 的 Job Object）。
