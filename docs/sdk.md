# synox_sdk：寫一個函式，就是一個工具

**十行接一個工具。** 寫 Python 函式、標上型別、加 `@tool`，同一個檔就同時是：

- SYNOX 的 `kind: cli` pack（Telegram 指令＋AI 工具＋網頁工具頁），
- 一個 MCP stdio server（給其他支援 MCP 的 AI 用戶端）。

```python
from typing import Literal
from synox_sdk import tool, serve

@tool("READ")
def greet(name: str, style: Literal["casual", "formal"] = "casual"):
    """跟某人打招呼。"""
    return f"{name}，您好。" if style == "formal" else f"嗨 {name}！"

if __name__ == "__main__":
    serve()
```

```
synox-sdk init --from tool.py --name hello --title "👋 打招呼"   產生 pack.json＋SKILL.md
synox-sdk run greet Amy style=formal                            本機試跑（不用開 SYNOX）
synox-sdk zip .                                                 → dist/hello-0.1.0.synoxpack
```

完整的小範例：[`examples/hello/`](../examples/hello/)（`tool.py`＋產生出來的 `pack.json`、`SKILL.md`）。

## 拿到 SDK

兩種都可以，內容一樣：

- **單檔**：把 [`sdk/synox_sdk.py`](../sdk/synox_sdk.py) 複製到你的工具旁邊，`from synox_sdk import tool, serve`。只用標準函式庫，零相依；
  `synox-sdk init --from` 看到你 import `synox_sdk` 而旁邊沒有這個檔，會自動放一份。
- **裝了 SYNOX**：`from synox.sdk import tool, serve`。

單檔版是從正本 `src/synox/sdk/author.py` 用 `scripts/build_synox_sdk.py` 產生的；改 SDK 改正本，再重產（測試會比對兩份一樣）。
- **pip 裝**：`sdk/` 本身是一個可以單獨安裝的套件（`synox-sdk`，[sdk/pyproject.toml](../sdk/pyproject.toml)）：`pip install <SYNOX 資料夾>/sdk`。

## SDK 版本（`requires.sdk`）

SDK＝SYNOX 給工具的**介面合約**，有自己的版本號 `SDK_VERSION`（現在 `0.2.11`，寫在 `src/synox/sdk/author.py`，單檔版、`pip` 套件都讀它）。
0.2.11 加了：**私人輸出**：`@tool("READ", ..., private=True)`（pack.json 的 `commands[].private`；只在隱私瀏覽模式跑、結果不給 AI，見 [privacy-mode.md](privacy-mode.md)）與 `caller().private`（`SYNOX_CALLER_PRIVATE=1`；舊版 SYNOX 沒給＝False）。只加不改。
0.2.10 加了：聊天裡的摘要卡 `card()`／`card_button()`、`Ok(..., card=)`／`result(..., card=)`、`@tool(..., card=True)`（見下面「摘要卡（聊天）」；只加不改）。
0.2.9 加了：命令列工具**回傳檔案與圖片**：`out_file(name)`／`out_dir()`、`Ok(..., files=)`／`result(..., files=)`、`@tool(..., files=True)`（見下面「回傳檔案與圖片」；只加不改）。
0.2.8 加了：跨程序的小幫手 `progress()`／`heartbeat()`／`cancelled()`／`result()`／`failure()`／`inbox_root()`（見下面「跨程序」）；還有 `caller().local`：是不是這台電腦送來的（見下面「誰叫的」）。都只加不改。
0.2.7 加了：kind=python 工具可以提供**額度查詢**：pack.json `quota`＋`pack.quota_oracle(fn)`（見下面「額度查詢」；只加不改）。
0.2.6 加了：pack.json 的 `schedule`（時間觸發）與 `on`（事件觸發）、`schedule()`／`on_event()`、`synox-sdk init --schedule`（見下面「排程與自動化」；只加不改）。
0.2.5 加了：kind=python 工具的回覆可以帶圖：`kit.send_image`／`kit.edit_image`／`kit.can_show_images`（見下面「回覆帶圖」；只加不改）。
0.2.4 加了：`Ok(message, data, ai=…)`／`reply_ok(..., ai=…)`，信封多一個選填的 `"ai"`（只給 AI 的結構化結果，見下面「給 AI 的結構化結果」；只加不改）。
0.2.3 加了：`caller()`／`require_human()`（誰叫的）、工具服務的 `pack.app_read`／`app_action`／`app_export`、`kit.check_values`／`AppError`／`Download`／`csv_bytes`、`synox-sdk init --kind python --app`（只加不改；見 [tool-apps.md](tool-apps.md)）。
合約包含：pack.json 的格式、子程序工具拿到的環境變數與 JSON 信封（`synox_sdk.py`）、kind=python 工具的 `install(app, pack)` 介面
（`pack.store`／`store.of(user)`／`path_of`／`secret`／`web_route`、`synox.packs.kit`、`isdtelekit.core.registry` 的 `Field`／`READ`／`WRITE`／`DANGER`）。

每個工具在 pack.json 宣告它照哪一版寫：

```json
"requires": { "synox": ">=0.2", "sdk": ">=0.2,<0.3" }
```

SYNOX 安裝時（第 1、2 關）、載入時、doctor 都會對這台的 `SDK_VERSION`：不在範圍內＝不裝、不載入，並說要哪一版。
`synox-sdk init`／`init --from` 會自動寫（`synox_sdk.SDK_REQUIRES`）。合約有不相容的改動時 `SDK_VERSION` 升 MINOR（0.x）或 MAJOR（1.x 以後）。
只**加**新 API、舊的照舊能用（例如 0.2.1 的 `fail()`）：0.x 升最後一段（PATCH），`requires.sdk` 的範圍不變（`>=0.2,<0.3` 的工具照樣裝得上）；
1.x 以後升 MINOR。用了新 API 的工具帶著自己那一份 `synox_sdk.py`（單檔版），所以不用另外要求這台的 SDK 版本。
工具庫（SYNOX_Libs）打包前也檢查每個工具都寫了、而且跟打包用的 SYNOX 相容（設計見 SYNOX_Libs 的 `docs/adr/0001-tool-library-and-sdk-dependency.md`）。

## 跨程序：進度、取消、結果、紙條（0.2.8 起；任何腳本都能用）

協定本身在 [tool-protocol.md](tool-protocol.md)（不用 SDK 也能照格式印）；這幾個函式只是省打字，不需要 `@tool`／`serve()`：

```python
import sys
from synox_sdk import progress, heartbeat, result, failure, Cancelled

for i in range(1, 11):
    do_part(i)
    progress(i, 10, f"第 {i} 段")      # 一行 {"synox": "progress", …}，印完就 flush
sys.exit(result({"parts": 10}, "做好了"))   # 最後一行的結果信封，回結束碼 0（failure(code, reason) 回 1）
```

| 函式 | 做什麼 |
|---|---|
| `progress(n, total=None, message="")` | 印一行進度事件（欄位照 MCP；`n` 要一次比一次大）；pack.json 那個指令要寫 `"events": true` SYNOX 才看 |
| `heartbeat()` | 印 `{"synox": "heartbeat"}`＝還活著（沒有進度可說時） |
| `cancelled()`／`Cancelled` | SYNOX 要你停了嗎（`SYNOX_CANCEL_FILE` 指的檔出現）；`progress()`／`heartbeat()` 看到就丟 `Cancelled`（`ToolError` 的子類別，在 `@tool` 裡沒接＝失敗信封 `cancelled`） |
| `result(data, message, ai=…)`／`failure(code, reason, …)` | 印最後一行結果信封、回結束碼（不用 `@tool` 的腳本） |
| `inbox_root()` | 這台電腦的 SYNOX 收件夾在哪（`SYNOX_INBOX_DIR`，沒有＝Windows `%LOCALAPPDATA%\SYNOX\inbox`） |

丟紙條（[tool-protocol.md](tool-protocol.md)「紙條」）：`synox-sdk notify --to <名字> "文字"`，或在裝了 SYNOX 的 Python 裡 `from synox.sdk import notify`；`notify(text, to=…, level="info")` 先寫 tmp/ 再改名進 new/，回 False＝擁有者還沒開這個名字（`python -m synox inbox allow <名字>`）。**它不在單檔版 `synox_sdk.py` 裡**：那個檔會被複製進 pack、過第 2 關的靜態掃描，寫檔的程式碼會讓每個用它的工具都要宣告 filesystem 能力。不用 SYNOX 的程式照 tool-protocol.md 的兩步自己寫（十行）。

`--mcp` 模式下 `progress()`／`heartbeat()` 什麼都不印（stdout 是 JSON-RPC）。看自己的程式做到哪一級：`synox-sdk check --exec -- python tool.py note --json`。

## 回傳檔案與圖片（命令列工具，0.2.9 起；[ADR 0074](adr/0074-tool-return-files.md)）

台股圖、截圖、報告、清單檔……命令列工具（`kind: cli`：連接的本機服務、工具庫的工具）也能把檔送回對話。三步：

1. pack.json 那個指令寫 `"files": true`（`@tool("READ", files=True)` 的話 `synox-sdk init` 會幫你寫）。沒寫＝SYNOX 不給輸出資料夾。
2. 檔寫到 `out_file("名字")` 回的路徑（SYNOX 這一次給的輸出資料夾，環境變數 `SYNOX_OUT_DIR`）。`out_file` 只算路徑、不寫檔。
3. 結果帶 `files`：

```python
from synox_sdk import tool, serve, Ok, out_file

@tool("READ", files=True)
def chart(code: str):
    """畫一張日線圖。"""
    path = out_file(f"{code}.png")
    draw_chart(code, path)                     # 你自己的程式，寫 PNG 到 path
    return Ok(f"{code} 的日線", files=[{"name": path, "caption": f"{code} 日線"}])
```

不用 SDK 的程式：寫到 `$SYNOX_OUT_DIR/<名字>`，最後一行印 `{"ok": true, "message": "…", "files": ["chart.png", {"name": "report.pdf", "caption": "…"}]}`。

| 規則 | 內容 |
|---|---|
| 只收那個資料夾**正下方**的檔 | 給檔名就好（給 `SYNOX_OUT_DIR` 正下方的絕對路徑也行）；別的路徑、子資料夾、`..`、捷徑／連結、硬連結一律不送 |
| 類型（白名單） | `.png .jpg .jpeg .webp .gif .pdf .txt .md .csv .json .xlsx .docx .pptx`；**內容要對得上**（`.png` 要真的是 PNG、文字要是 UTF-8）。HTML、SVG、壓縮檔、執行檔不收 |
| 上限 | 一次 10 個、每個 10 MB、合計 25 MB；檔名 100 字內、不能 `.` 開頭 |
| 送給誰 | 只送給叫的人、同一個通道、**只在私訊**；網頁、Telegram、Discord 送得出去，其他通道說「到網頁對話再叫一次」 |
| AI | 檔案內容**不交給 AI**；經 AI 叫的時候，AI 只知道「傳了一個檔」和你寫的 caption |
| 用完 | SYNOX 送完（或失敗、逾時、取消）就把整個資料夾刪掉；不要把要留的東西放在那裡 |

失敗的結果（`ok: false`）帶的 `files` 不送。容器裡跑的工具這一版沒有輸出資料夾。看自己的程式合不合：
`synox-sdk check --exec -- python tool.py chart --code=2330 --json`（會給一個暫時的輸出資料夾，照 SYNOX 的規則看檔，看完刪掉）。

## 額度查詢（kind=python，0.2.7 起）

AI 叫不動（額度用完、限流…）時，SYNOX 把那句排起來、定時試 AI 恢復了沒（[adr/0053](adr/0053-deferred-ai-work.md)）。
知道「某個 AI 來源的額度幾點恢復」的工具可以告訴它，讓它不白試、恢復一到就接著做（[adr/0066](adr/0066-quota-oracle-hook.md)）：

```json
"quota": {"sources": ["claude_code"]}
```

```python
def install(app, pack):
    def oracle(user):                       # user＝擁有者；設定照常從 pack.store.of(user) 讀
        ...                                 # 要開外部程式：app.jobs.run(…, timeout=30)（argv 陣列、逾時殺整棵樹）
        return {"limited": True, "wait_s": 5400, "percent": 100}
    register = getattr(pack, "quota_oracle", None)   # 舊版 SYNOX 沒有：照舊能裝、只是不提供
    if register is not None:
        register(oracle)
```

- 回的 dict 只讀 `limited`（布林，必填）、`wait_s`（秒，0～8 天）或 `reset_at`（帶時區的 ISO 8601／epoch 秒）、`percent`（0～100）；
  其他鍵忽略，**字串不會顯示、不會給 AI**。不知道就回 `{"limited": false}` 或丟例外（＝SYNOX 照原本的方式試）。
- SYNOX 用系統的身分、在另一條執行緒叫，**45 秒**逾時（你自己開的程式逾時要更短）；逾時那一次還沒回來之前不會再叫。
- 說「用完了」只會讓 SYNOX 晚一點再試；說「還有」它仍會真的試一次才接著做；連續靠你跳過真的試最多 6 小時。
- 只有這次載入成功（擁有者經安裝頁裝的、啟用、檔案沒被改過）而且宣告了這個來源的工具會被問；pack.json 沒宣告就叫 `pack.quota_oracle` ＝ `ValueError`。

## 回覆帶圖（kind=python，0.2.5 起）

工具的回覆可以帶圖（例如吉他工具的和弦圖），使用者在網頁對話的泡泡裡直接看到，Telegram／Discord 收到照片：

```python
from synox.packs import kit

svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 140">…</svg>'
kit.send_image(api, chat_id, [{"svg": svg, "png": png_bytes, "alt": "D/F# 和弦圖"}], caption="D/F#：2 x 0 2 3 2",
               reply_markup=None)          # reply_markup：跟 send_message 一樣的 inline 按鈕（網頁畫在圖下面）
kit.edit_image(api, chat_id, message_id, [...], caption="2／3 簡易", reply_markup=...)   # 按鈕按了換圖（翻頁）
kit.can_show_images(api)                   # 這個 channel 能不能把圖跟按鈕放在同一則（網頁＝True）
```

- 每張圖是 PNG／JPEG／WebP／GIF 的 bytes，或 `{"svg": …, "png": …, "alt": …}`。網頁先用 SVG（清楚、檔小），不收就退回 PNG；
  Telegram／Discord 只送 PNG（照片）；照片上放不了按鈕，有 `reply_markup` 時照片不帶字、緊接著一則「caption＋按鈕」，
  `edit_image` 在那邊改送新的一張（Telegram 的改圖還沒接）。只有 SVG、沒有 PNG 的圖在 Telegram／Discord 送不出去：`send_image` 回 `{"ok": False}`，
  **你自己改送文字**（建議永遠同時送一行文字版，例如按法 `2 x 0 2 3 2`）。
- SYNOX 檢查（`src/synox/web/chatmedia.py`）：類型看檔頭（不信副檔名）、每張 ≤ 2 MB、每邊 ≤ 4096、一則 ≤ 8 張、alt ≤ 200 字；
  SVG 只收白名單的元素（svg、g、line、rect、circle、ellipse、path、polyline、polygon、text、tspan、title、desc）與屬性（座標、顏色、
  線寬、字型…），沒有 script、foreignObject、use、image、style、動畫、on* 事件、href、外部網址；有任何一樣不在白名單＝整張不收。
  存的是照白名單重寫的 SVG。用 presentation 屬性（`fill="#333"`），不要用 `style=`、`class` 配樣式表。
- 網頁：圖存在 `data/web_chats/media/<id>/`（有保管箱＝加密），跟著對話紀錄（重新整理還在；訊息被擠掉、清空、刪掉時一起刪）；
  畫面用 `<img src="/api/chat/<段>/image/<id>">`（同源、要登入、只給那個人），不 inline 進頁面；那個網址回
  `Content-Security-Policy: default-src 'none'; style-src 'unsafe-inline'; sandbox`。點圖放大。
- 經 AI 呼叫時：圖直接給使用者（不經過 AI），AI 拿到一行「〔已直接傳給使用者 N 張圖（使用者看得到）〕＋caption」，
  所以 AI 不會說「我不能畫圖」。工具的文字結果照樣交回 AI。
- 舊的 `api.send_photo(chat_id, 本機路徑, caption)` 照舊能用；網頁版以前只記一行「〔圖片〕」，現在也畫出來（同一套檢查）。
- 要在舊版 SYNOX 也能載入：`getattr(kit, "send_image", None)` 沒有就只送文字（`requires.sdk` 不用改）。

## @tool

```python
@tool(effect, summary="", *, default=False, ai=True, confirm=False, scenario="")
```

| 參數 | 說明 |
|---|---|
| `effect` | **一定要寫**：`"READ"`（只看）、`"WRITE"`（改東西）、`"DANGER"`（刪除、付錢…，AI 呼叫一律先送確認卡給人按）。沒寫 `init` 拒絕產生 |
| `summary` | 一句話說明；沒寫就用 docstring 第一段 |
| `default` | `True`＝打 `/<群組>` 就是這個指令（最多一個） |
| `ai` | `False`＝不給 AI 當工具（也不在 MCP 列出） |
| `confirm` | `True`＝AI 要呼叫時先送確認卡給人按（effect 照寫的算）；`DANGER` 本來就會 |
| `scenario` | （0.2.2 起）給 AI 的「什麼時候用」一句話（120 字內、一行），寫進 pack.json 的 `commands[].ai.scenario`；SYNOX 給 AI 的說明變成「用途。情境：…」（EasyTool 式，小模型比較會挑對工具）。沒寫＝照舊 |

**參數就是欄位**，型別註記決定格式（SYNOX 在叫你的程式**之前**就照這個檢查，不合回一句人話、不執行）：

| 型別註記 | 欄位 kind | 你拿到的 |
|---|---|---|
| `str`（或沒寫） | `text` | 字串 |
| `int` | `int`（可以有千分位逗號） | `int` |
| `float` | `number` | `float` |
| `bool` | `bool`（是／否、yes／no、true／false…） | `bool` |
| `Path` | `path`（一定要在使用者自己的資料夾裡） | `Path` |
| `Literal["a", "b"]` | `choice`（大小寫不拘） | 你寫的那個拼法 |

- 有預設值、或 `Optional[...]`＝選填；其他是必填。`*args`、`**kwargs`、`dict`、`list` 不支援。
- 欄位說明（`ask`）：docstring 的 `Args:` 段落（`name: 說明`），或 `Annotated[str, "說明"]`；都沒有就是參數名。
- 參數名用小寫英數字、`_`；`python`、`node`、`pack_dir`、`data_dir`、`user_data_dir`、`tg_id`、`json`、`mcp`、`help` 保留。

**回什麼：**

| 函式做的事 | 印出來的信封 | 結束碼 |
|---|---|---|
| `return "記了 120 元"` | `{"ok": true, "message": "記了 120 元"}` | 0 |
| `return {"count": 3}`（dict、list、數字） | `{"ok": true, "data": {"count": 3}}` | 0 |
| `return Ok("共 3 筆", {"count": 3})` | `{"ok": true, "message": "共 3 筆", "data": {...}}` | 0 |
| `return Ok("共 3 筆", rows, ai={"count": 3})`（0.2.4 起） | `{"ok": true, "message": "共 3 筆", "data": [...], "ai": {"count": 3}}` | 0 |
| `raise ToolError("not_found", "找不到這筆")` | `{"ok": false, "error": "找不到這筆", "code": "not_found"}` | 1 |
| `fail("upstream_changed", "格式變了", remedy="needs_update")` | `{"ok": false, "error": "格式變了", "code": "upstream_changed", "failure": {"v": 1, "remedy": {"kind": "needs_update"}}}`（下一節） | 1 |
| `raise Confirm("要刪 3 筆")`（或 return） | `{"ok": true, "needs_confirm": true, "summary": "要刪 3 筆", "confirm_token": "…"}` | 0 |
| 其他例外 | `{"ok": false, "code": "unclassified", "error": "RuntimeError: …", "failure": {"v": 1, "diag": {"exception": "RuntimeError"}}}`（traceback 印到 stderr；0.2.0 以前的 code 是 `internal`，SYNOX 兩個都認得） | 1 |

SYNOX 把 `message` 直接回給使用者；沒有就把 `data` 攤平成幾行。`print()` 的 log 沒關係：SYNOX 只看**最後一行**。

### 給 AI 的結構化結果（`ai`，0.2.4 起）

經 AI 呼叫時（對話助理替使用者按指令），SYNOX 交回 AI 的不是攤平的那幾行，而是 `message`＋一段精簡的 JSON：
信封有 `"ai"` 就用它，沒有就用 `"data"`（兩個都沒有＝只有 `message`）。人看到的照舊（`"ai"` 不會出現在給人看的字裡）。

- 上限照 SYNOX 設定的 `llm.tool_result_chars`（沒有上限時用預設 4000 字）。太長時**結構化地截**：清單留前幾項，最後一項換成
  `{"_more": <剩幾項>}`；太長的字串截短加「…」；太深的層換成一句摘要。結果一定是合法 JSON。
- 想讓 AI 拿到算好的數字、id、日期，又不想讓人看到一大串：把那些放 `ai`，`message` 寫給人看的一句。
- 跟其他工具結果一樣包在第 5 關的分隔符裡；使用者存的 secret 會先遮掉（`***`）。核准卡按 ✅ 執行之後，AI 也拿到同一份。

## fail()：失敗信封 v1（SDK 0.2.1 起）

```python
from synox_sdk import fail, tool

@tool("READ")
def price(item: str):
    """查價格。"""
    try:
        return fetch(item)["price"]
    except KeyError as e:
        fail("upstream_changed", "資料來源的回傳格式變了，解析不出價格。",
             remedy={"kind": "needs_update", "id": "upgrade", "summary": "要換成 1.3.0 以上的版本。"},
             diag={"tool_version": "1.2.0", "upstream": f"KeyError: {e}"})
```

`fail(code, reason, *, retry_after=None, remedy=None, scope=None, diag=None)` 丟 `ToolFailure`（`ToolError` 的子類別：舊的
`except ToolError` 照樣接得到）→ 印 v1 信封、結束碼 1。`--mcp` 模式＝`isError: true`，信封放在 `structuredContent`（**不帶 diag**，
diag 改印到 stderr）。舊的 `raise ToolError(code, message)` 照舊（信封只有 `code`，SYNOX 依類別碼補預設值）。

| 參數 | 說明 |
|---|---|
| `code` | 穩定的類別碼（`synox_sdk.FAILURE_CODES`）：`bad_input`、`not_found`、`needs_config`、`config_invalid`、`auth_missing`、`auth_expired`、`permission_denied`、`rate_limited`、`network_unreachable`、`upstream_unavailable`、`upstream_changed`、`dependency_missing`、`dependency_outdated`、`unsupported_platform`、`resource_exhausted`、`timeout`、`internal_bug`、`unclassified`。不在表上＝`unclassified`（你寫的碼留在 `diag.code`） |
| `reason` | 給人看的原因（300 字內；不要放密碼，SYNOX 也會再遮一次像密鑰的片段） |
| `retry_after` | 幾秒後可以再試（被限流時） |
| `remedy` | 補救建議：種類字串（`auto_fixable`｜`needs_update`｜`needs_config`｜`needs_owner`｜`none`）或 `{"kind", "id", "summary"}`。**只是建議**：SYNOX 這一版不執行任何補救；`summary` 看起來像指令（命令列、網址）會整段換成「請看工具說明」 |
| `scope` | `input`（參數錯）｜`user`（只跟這個人有關，例如他的憑證）｜`tool`｜`pack`｜`environment`；沒寫＝SYNOX 依類別碼補 |
| `diag` | 給擁有者與 log 的細節（例如 `tool_version`、`upstream`）；每個值 200 字、整包 1 KB，**不會給 AI** |

SYNOX 怎麼用它（同一個根因連續失敗就暫時把工具從 AI 的清單拿掉、冷卻、用 pack.json `health.check` 重新檢查）：[tool-health.md](tool-health.md)。
`needs_config`、`dependency_missing`、`auth_expired`、`remedy.kind=needs_update` 是「要人處理」：SYNOX 收到一次就先把工具停下來，
所以只在真的要人處理時才用。

## 確認來回：看了資料才知道危險

有些事要先看資料才知道要不要問人（「要刪 3 筆」）。寫法：

```python
from synox_sdk import Confirm, confirmed, tool

@tool("WRITE")
def purge(days: int):
    """刪掉 days 天前的紀錄。"""
    rows = old_rows(days)
    key = digest(rows)                       # 選用：把「看到的那份資料」綁進確認
    if not confirmed(key):
        raise Confirm(f"要刪 {len(rows)} 筆", token=key)
    delete(rows)
    return f"刪了 {len(rows)} 筆"
```

1. 第一次呼叫：工具回 needs_confirm → SYNOX **不顯示結果**，送核准卡給下令的那個人（`⚠️ 要你確認才會做：/demo_purge days=7`，下面是你的 `summary`，[✅ 執行] [❌ 取消]）。
   人自己打的指令、AI 呼叫的都一樣；AI 呼叫時這一輪就停在這裡（卡直接給人，不經 AI）。
2. 按 ✅：SYNOX 驗過一次性的確認憑證（綁 pack／指令／參數雜湊／使用者、跟卡片同樣幾分鐘過期、用一次就沒了），
   用**同一組參數、同一個 argv** 重跑一次，這一次子程序的環境有 `SYNOX_CONFIRMED=1`、`SYNOX_CONFIRM_TOKEN=<你給的 token>`，
   `confirmed()` 回 True、`context().confirmed`／`context().confirm_token` 也看得到。
3. 按 ❌、過期、參數對不上：不執行，回一句話。確認過的重跑又回 needs_confirm：SYNOX 不再出卡，回「工具又要求確認」。

**為什麼不能偽造：** 「已確認」只來自 SYNOX 驗過憑證之後明寫的環境變數；其他每一次 SYNOX 都明寫 `SYNOX_CONFIRMED=0`，
蓋過 pack.json 的 `cli.env` 和 SYNOX 自己的環境。重跑的 argv 跟第一次一樣，沒有 AI 能塞的 `--yes`。
`token` 只收英數字與 `. _ : -`（128 字內），其他的當作沒給；沒給＝隨機一個（那就用 `confirmed()` 不帶參數）。

**跟 `confirm=True` 的差別：** `@tool(confirm=True)`（pack.json `commands[].confirm`）是 AI 呼叫**之前**先送卡、不看資料；
`Confirm` 是工具執行**中**看了資料才問，人打字也會問。兩個可以同時用：AI 呼叫會先出「AI 想執行」的卡，按了之後工具再出自己的卡。

本機試：`synox-sdk run purge 7` 印出 SYNOX 會出的卡；`synox-sdk run purge 7 --confirmed` 當作按了 ✅（同一組參數帶 `SYNOX_CONFIRMED=1` 再跑）。

## serve()：同一組函式，兩種殼

```
python tool.py greet --name=Amy --style=formal --json    → {"ok": true, "message": "Amy，您好。"}
python tool.py greet Amy                                 → Amy，您好。（沒有 --json：給人看的字）
python tool.py --help                                    → 列出每個指令與參數
python tool.py --mcp                                     → MCP stdio server
```

- **命令列（SYNOX 用這條）**：`<指令> --欄位=值 … --json`，也收 `--欄位 值`、bool 的 `--旗標`、照順序的位置參數。
  `init --from` 產生的 argv 樣板一律是 `["指令", "--欄位={欄位}", …]`：沒填的選填欄位整段拿掉，函式就用自己的預設值。
- **MCP（`--mcp`）**：JSON-RPC 2.0、一行一個訊息（stdin 進、stdout 出）。只做 `initialize`、`ping`、`tools/list`、`tools/call`。
  `inputSchema` 由型別註記產生（`integer`／`number`／`boolean`／`string`／`enum`，必填列在 `required`）。
  工具裡 `print()` 的字會改送到 stderr，不會弄壞 JSON-RPC。`ai=False` 的工具不列出、叫不到。
  **effect 不由工具自述**：MCP 的回應裡沒有「這個工具安不安全」的標記；要在 SYNOX 裡用 MCP 工具，危險程度由裝的那一方在
  pack.json 的 `mcp.effects` 宣告（見 [pack-format.md](pack-format.md)）。
  **Confirm 在 MCP**：`tools/call` 的 result 是 `isError: false`、`content` 一句「還沒做：要使用者確認才會做：…」，
  另附 `structuredContent: {"needs_confirm": true, "summary": "…", "confirm_token": "…"}`。用戶端讓**人**確認之後，
  用同一組 `arguments` 再叫一次，並帶 `params._meta["synox/confirm_token"]`＝那個 token，這一次 `confirmed()` 才是 True。
  MCP 模式**不看** `SYNOX_CONFIRMED` 環境變數（server 長駐，環境變數不是「這一次」）。AI 只決定 `arguments`、碰不到 `_meta`；
  一般的 MCP 用戶端不會帶 `_meta`，所以 Confirm 的工具在那裡只會停在「還沒做」（安全的預設）。
- **在 SYNOX 裡用 `--mcp`**：pack.json 寫 `"kind": "mcp"`、`"capabilities": ["subprocess"]`、
  `"mcp": {"transport": "stdio", "argv": ["{python}", "./tool.py", "--mcp"], "tools_allow": [...], "effects": {...}}`
  （把 `synox_sdk.py` 放在 tool.py 旁邊）。SYNOX 每個使用者開一個長駐的 server（第一次呼叫才開、閒置 10 分鐘收），
  所以 `context()` 的 `tg_id`／`user_data_dir`、`secret()` 在 MCP 模式一樣是那個人的（程序啟動時的環境變數）。
  `Confirm` 的確認來回 SYNOX 會帶 `_meta` 完成。細節見 [pack-format.md](pack-format.md)「`mcp`（stdio）」。
  跟 kind=cli 比：cli 每次呼叫開一次程序（簡單、互不影響）；mcp 長駐（啟動慢的工具、要保持連線的工具比較快），但你的程式要能連續處理很多次呼叫。
- **接別人架好的遠端 MCP**：不用寫程式，只寫 pack.json：`"capabilities": ["network"]`、
  `"mcp": {"transport": "http", "url": "https://…", "tools_allow": [...], "effects": {...}}`，token 用 `auth.fields`（送成
  `Authorization: Bearer`）或 `auth.type=oauth`（貼回網址的登入）。你的 SDK 工具本身這一版不提供 HTTP server
  （`serve()` 只有 stdio）。細節見 [pack-format.md](pack-format.md)「`mcp`（http）」，範例在 `examples/mcp-remote-*`。
- **巢狀參數（schema 模式）**：MCP 工具的 `inputSchema` 有陣列、物件（例如一次加好幾個待辦），在 pack.json 寫
  `"mcp": {…, "schema_tools": ["add-tasks"]}`，這些工具的參數照 schema 給 **AI**（保留整數、布林、陣列、物件），原型別送進 `arguments`。
  人在聊天裡打不出巢狀：打字照舊只有平面欄位。schema 只能用簡單的子集（`type`、`properties`、`required`、`items`、`enum`、
  長度與範圍、`pattern`）；用了 `$ref`、`oneOf`／`anyOf`、開放的 `additionalProperties`、路徑型 `format` 的工具不給 AI，`doctor` 寫原因。
  硬上限：3 層、每個物件 20 鍵、字串 2000 字、陣列 50 項、整包 16 KB（schema 寫得再寬也一樣）。細節見 [pack-format.md](pack-format.md)「schema 模式」。

## caller() 與 require_human()：誰叫的（SDK 0.2.3 起）

```python
from synox_sdk import caller, require_human

c = caller()                     # Caller(kind="telegram", human=True)；kind：telegram／discord／web／console／remote／ai／schedule／system／unknown
require_human()                  # 不是人（AI、排程、手機入口、背景工作、不明）→ ToolError("not_human", "這個動作要你本人在 Telegram 或 SYNOX 網頁做")
```

**`caller().local`：是不是這台電腦送來的**（SDK 0.2.8 起；[ADR 0067](adr/0067-local-service-bridge.md)「本機的請求」）。

```python
c = caller()
if not c.local:                  # 只收這台電腦的請求（例如會打開本機檔案、跑很久的工具）
    raise ToolError("not_here", "這個動作只能在跑 SYNOX 的那台電腦上做（終端機或這台電腦的瀏覽器）")
```

| 誰叫的 | `kind` | `local` |
|---|---|---|
| 這台電腦的終端機 | `console` | `True` |
| 這台電腦的瀏覽器（SYNOX 網頁） | `web` | `True` |
| 經對外網址（`public_url`／反向代理）、中繼、隧道打開的網頁 | `web` | `False` |
| 手機入口、Telegram／Discord、AI 代叫、排程、背景工作、不明 | 各自的種類 | `False` |

SYNOX 放環境變數 `SYNOX_CALLER_LOCAL`（`1`／`0`）；判斷沿用網頁驗證器那一套（對方是 loopback、Host 對、沒有代理標頭、沒設對外網址、不在容器），
**不是**「來源是 127.0.0.1」（經中繼進來的到本機時來源也是 127.0.0.1）。舊版 SYNOX 沒給＝`False`（不確定就當作不是）。
`caller()` 照舊是 `(kind, human)` 二元組（`== ("web", True)`、`kind, human = caller()` 照舊能用），`local` 是另外的屬性。
python 工具用 `kit.caller().local`。

SYNOX 每次呼叫都放環境變數 `SYNOX_CALLER`（只有種類）；舊版 SYNOX 沒給＝`unknown`。這是「自己再檢查一次」用的，
真正的邊界是 `pack.json` 的 `callers`（SYNOX 在執行時擋，AI 的工具清單也看不到；docs/pack-format.md「範圍」）。
kind=python 的工具用 `synox.packs.kit` 的同名函式：`kit.caller()`、`kit.require_human()`（丟 `kit.Refused`，`kit.command` 會接住、回使用者那句話，不算工具壞掉）。

欄位檢查：`Field(check=kit.checks.amount)`。現成的有 `number`、`positive_int`、`amount`（大於 0、最多兩位小數）、`iso_date`（YYYY-MM-DD）、
`hhmm`、`one_line`、`max_len(n)`。基本檢查（太長、空字元、控制字元、騙人的排版字元）SYNOX 在這之前已經做完（`guard/inputs.py`），
人打字、AI、工具畫面、手機入口四條路都是同一份；你的 `check` 只管「這個值對不對」。

## secret() 與 context()

```python
from synox_sdk import secret, context

key = secret("api_key")          # 使用者在 SYNOX 工具頁「🔌 連接」填的；沒填回 None。不要印出來、不要放進回覆
ctx = context()                  # 這一次是誰
ctx.user_data_dir                # 這個人的資料夾（伺服器版每人一個）；你的檔放 <user_data_dir>/<pack_name>/
ctx.tg_id, ctx.mode              # 下令的人的 Telegram id（字串）、personal｜server
ctx.pack_dir, ctx.pack_name      # pack 資料夾、pack 名
ctx.confirmed, ctx.confirm_token # 是不是人按過 ✅ 的重跑、當時 Confirm 給的 token（見「確認來回」）
```

`secret` 要在 pack.json 宣告（使用者填、SYNOX 存進保管箱、叫你的工具時放進那個環境變數，**不會放進 argv**）：

```json
"auth": {"type": "token", "fields": [{"name": "api_key", "label": "Weather API key", "secret": true, "env": "WEATHER_API_KEY"}]}
```

`secret("api_key")` 和 `secret("WEATHER_API_KEY")` 都可以。SYNOX 叫工具時放這幾個環境變數：
`SYNOX_USER_DATA_DIR`、`SYNOX_TG_ID`、`SYNOX_MODE`、`SYNOX_PACK_DIR`、`SYNOX_PACK_NAME`、`SYNOX_SECRET_ENV`（「欄位名=環境變數名」，只有名字）、
`SYNOX_CONFIRMED`（`1`＝按過 ✅ 的重跑，其他一律 `0`）、`SYNOX_CONFIRM_TOKEN`、`SYNOX_PEER_STATUS`（別人的狀態，見下一節）。
不是從 SYNOX 叫的（自己在終端機跑）就都是空的——用 `synox-sdk run` 試跑會模擬。

## report_status() 與 peer_status()：回報狀態、看別人的狀態

```python
from synox_sdk import tool, report_status, peer_status

@tool("READ")
def sync():
    """同步一次。"""
    if peer_status("pack.vpn").get("state") == "failed":
        report_status("idle", "VPN 斷了，先不同步")
        return "VPN 斷了，先不同步"
    n = pull()
    report_status("ok", f"同步了 {n} 筆")
    return f"同步了 {n} 筆"
```

- `report_status(state, message="")`：`state` 是 `ok`／`running`／`failed`／`idle`（其他的丟 `ValueError`）。這一次的 JSON 信封多一個
  `"status": {"state": "...", "message": "..."}`，SYNOX 收到就更新任務 `pack.<你的 pack 名>`：網頁主控面板看得到、常駐助理巡的時候會看。
  `message` 最多 200 字，SYNOX 再遮掉像密鑰的片段；**不要放個人資料**（主控面板會顯示、會送給 AI）。
- `peer_status(task_id="")`：別的任務／工具現在的狀態 `{"pack.weather": {"state": "failed", "at": "<ISO 時間>"}, "system.schedule": {…}}`，
  **只有狀態與時間、沒有訊息**（別的 pack 的訊息可能有個人資料）。SYNOX 叫你時放在環境變數 `SYNOX_PEER_STATUS`（JSON）。
- 不用 SDK 的工具也一樣：信封最後一行多帶 `"status"`、讀 `SYNOX_PEER_STATUS`。舊版 SYNOX 不認得 `"status"`，直接忽略。
- `report_status(state, message="", tag="")`：`tag` 選填，短標籤（小寫英數字與 `. _ -`，32 字內，例如 `"diary-image"`；格式不對丟 `ValueError`），
  信封變成 `"status": {"state", "message", "tag"}`。SYNOX 的**連動規則**可以只聽某個標籤：「這件事做完了 → 馬上做下一件」
  （[adr/0004](adr/0004-activator-event-driven-rules.md)）。一個 pack 只有一個任務，標籤就是用來分「哪一件事」做完了。
- kind=python 的 pack：`pack.report_status(state, message, tag="")`、`pack.peer_status()`；還可以定義連動規則
  `pack.on_event(on, rule_id, do, state="ok", tag=…, emits=[…])`（見 adr/0004 §2）。kind=mcp（`--mcp`）這一版不送狀態。
- 設計與規則：[adr/0001](adr/0001-runtime-loop-heartbeat-mother-session.md) §2、[adr/0004](adr/0004-activator-event-driven-rules.md)。

## 摘要卡（`web.glance`）：讓你的工具出現在 🔔 面板

使用者把你的工具「放到面板」之後，SYNOX 網頁的 🔔 面板在「通知」「鬧鐘」後面多一個分頁，就是你的工具：
看得到今天的東西、按得到你的按鈕（打卡、記一筆、加一行），不用打開你的工具。側欄 ⏰ 旁邊也會多一個小標籤（圖示＋你給的 `badge`）。

- **你只給資料**（一個 JSON 物件，格式 `glance: 1`），SYNOX 自己畫（純文字、沒有連結、照下面的上限截斷）。你的 HTML／JS 不會進主頁。
- **按鈕＝使用者自己下你這個工具的指令**：只能是你自己的、**而且列在 pack.json `web.glance.actions` 的**指令。SYNOX 驗過權限、欄位、第 4 關才送，
  結果跟在工具頁打指令一模一樣（`needs_confirm` 也照樣出確認卡）。
- **不會自己釘**：裝好後使用者會看到一次「這個工具可以放到 🔔 面板」。內容只有那個人自己的（`pack.store.of(user)`），不給 AI。
- 規則與為什麼：[adr/0060](adr/0060-pack-glance-cards.md)。最快的開始：`synox-sdk init <資料夾> --kind python --name x --glance`。

### 1. 在 pack.json 宣告

```json
"web": {"glance": {"route": "today", "actions": ["checkin", "spend"]}}
```

| 鍵 | 規則 |
|---|---|
| `web.glance` | 字串（只有 route，沒有按鈕）或物件 `{"route", "actions"}`；只有 kind=cli、kind=python 能寫 |
| `route` | 小寫英數字、`-`、`_`，32 字內。寫了等於也宣告了 `GET /<route>`。kind=cli：由**同名**（或 `web.routes` 指定）、**`READ`、沒有必填欄位**的 command 回答；kind=python：`install` 裡 `pack.web_route("<route>", fn)`，`fn(user)` 回下面的物件 |
| `actions` | 卡片上可以按的指令（白名單）：你自己的指令名（`^[a-z][a-z0-9_]{0,31}$`），不重複，最多 8 個；kind=cli 要每個都在 `cli.commands` 裡。沒寫＝沒有按鈕 |

寫錯：安裝時拒（訊息講清楚）；已經裝好的舊版載入時只當作沒寫。pack.json 在鎖裡：裝好之後才多列一個指令＝要重新核准。

### 2. 工具回的東西：`glance: 1`

可以直接印這個物件，也可以 `return` 它（`@tool` 會包成信封 `{"ok": true, "data": …}`，SYNOX 兩種都認）。

| 鍵 | 型別 | 上限 | 說明 |
|---|---|---|---|
| `glance` | 整數 | 一定是 `1` | 比 1 大＝SYNOX 顯示「要較新的 SYNOX」；沒有或不是整數＝「暫時讀不到」 |
| `title` | 字串 | 40 字 | 分頁最上面那一行（沒寫＝工具名稱） |
| `badge` | 字串 | **8 字** | 分頁標籤與側欄小標籤上的字，例如 `"3"`、`"今天 420"` |
| `actions` | 清單 | **3 個** | 卡片上的按鈕（第一顆是主要的顏色）；格式見下面「動作」 |
| `items` | 清單 | **8 項** | 多的丟掉，`more` 沒寫就補「還有 N 項」 |
| `items[].text` | 字串 | 80 字 | 一定要有（沒有的那一項丟掉） |
| `items[].sub` | 字串 | 120 字 | 下面那行小字 |
| `items[].badge` | 字串 | 12 字 | 右邊的小標籤 |
| `items[].actions` | 清單 | **每項 2 個** | 這一項的按鈕（例如「完成」「刪掉」） |
| `empty` | 字串 | 80 字 | 沒有項目時那一行 |
| `more` | 字串 | 80 字 | 最後一行（例如「還有 3 件」） |

- 超過上限的 SYNOX 截斷（最後一個字換成「…」）；換行換成空白；控制字元、雙向文字控制、零寬字元拿掉。不認得的鍵不看。
- **沒有連結**：網址只是字。唯一的連結是 SYNOX 畫的「打開工具」。
- 整個 route 要在 **4 秒**內回（所有工具共用這 4 秒）；太慢、丟例外、格式不對＝你那一頁寫「暫時讀不到」，別人的照常。錯誤訊息不會給使用者看。

### 3. 動作（按鈕）

```json
{"label": "記一筆", "command": "spend", "args": {"cat": "餐"},
 "input": [{"field": "amount", "kind": "number", "label": "金額", "min": 0, "max": 100000, "step": 1},
           {"field": "note", "kind": "text", "label": "備註", "placeholder": "午餐", "maxlen": 40}]}
```

| 鍵 | 上限 | 說明 |
|---|---|---|
| `label` | 12 字 | 按鈕上的字（一定要有） |
| `command` | — | 你自己的指令名（沒有點、斜線），**而且列在 `web.glance.actions`** |
| `args` | 4 個鍵，值 100 字 | 固定的欄位值。鍵要是那個指令的欄位；值不能空、不能有換行、不能以 `/` 或 `-` 開頭、不能含「欄位名=」，還要過那個欄位自己的檢查。**SYNOX 記在伺服器，網頁改不了** |
| `input` | **2 格** | 要使用者填的格子：一個物件或兩個的清單（下表）。同一個欄位不能又在 `args`、又要人填 |

**那個指令的必填欄位都要有**（`args` 或 `input`）。

| `input` 的鍵 | 說明 |
|---|---|
| `field` | 那個指令的欄位名（一定要有） |
| `kind` | `text`（預設）、`number`、`choice`、`date`、`time` |
| `label` | 12 字；格子上面那個字（沒寫＝欄位名） |
| `placeholder` | 40 字；格子裡的灰字 |
| `maxlen` | `text` 才有：1–200（預設 200） |
| `min`、`max`、`step` | `number` 才有：不能是負的，`step` 要大於 0；值不收負號、不收科學記號 |
| `options` | `choice` 才有：1–6 個、不重複、每個 20 字內、前後沒有空白 |

| `kind` | 網頁畫成 | 送給你的值 | 那個欄位（pack.json `fields[].kind`）要是 |
|---|---|---|---|
| `text` | 一行字 | 前後空白拿掉 | `text` |
| `number` | 數字（手機是數字鍵盤） | `120`、`12.5` | `int`、`number`、`text` |
| `choice` | 下拉選單 | 選到的那個字 | `choice`（每個選項都要在欄位的 `choices` 裡）、`text`、`bool` |
| `date` | 日期 | `2026-12-08` | `text` |
| `time` | 時間 | `08:30` | `text` |

不合（指令沒列、對不到欄位、種類合不來、必填沒有、這個人沒權限）＝**那一顆按鈕不出現**，其他照畫。`synox-sdk run` 會告訴你為什麼。

**按下去會發生什麼**（全部在伺服器）：每人每分鐘最多 20 次 → 找回你那一顆的固定值 → 照**現在的** pack.json 與指令再驗一次 →
每個值照上表、`arg_problem`、欄位自己的檢查、第 4 關驗 → DANGER 或 `confirm: true` 的指令先跳 SYNOX 的確認框 →
`/<指令> 欄位=值 …` 送進「🧰 工具頁」（跟使用者自己打的一樣）→ 你的第一句回覆變成一個小提示、卡片重新讀。
你回 `needs_confirm`（[確認來回](#確認來回看了資料才知道危險)）就出同一張確認卡，按 ✅ 才真的做。

### 4. 三個例子

**打卡**（一下就好；kind=python）：

```python
import time
from isdtelekit.core.registry import WRITE
from synox.packs import kit
from synox.sdk.author import glance, glance_action, glance_item


def install(app, pack):
    def checkin(api, chat_id, user, values):
        pack.store.of(user).update(lambda d: d.setdefault("days", []).append(time.strftime("%m/%d %H:%M")), {"days": []})
        api.send_message(chat_id, "打卡了 ✅")

    def today(user):
        days = pack.store.of(user).load({"days": []})["days"]
        return glance([glance_item(d) for d in days[-5:][::-1]], title=f"連續 {len(days)} 天", badge=str(len(days)),
                      actions=[glance_action("打卡", "checkin")], empty="今天還沒打卡")

    kit.command(pack.group, "checkin", checkin, "打卡", effect=WRITE)
    pack.web_route("today", today)
```

```json
"web": {"glance": {"route": "today", "actions": ["checkin"]}}
```

**記一筆**（金額＋備註；kind=cli，任何語言）——pack.json：

```json
"cli": {"commands": [
  {"name": "today", "effect": "READ", "argv": ["today"], "ai": false, "summary": "今天的摘要"},
  {"name": "spend", "effect": "WRITE", "argv": ["spend", "--amount={amount}", "--note={note}"], "summary": "記一筆",
   "fields": [{"name": "amount", "ask": "金額", "required": true, "kind": "number"},
              {"name": "note", "ask": "備註"}]}]},
"web": {"glance": {"route": "today", "actions": ["spend"]}}
```

`today` 印：

```json
{"glance": 1, "title": "今天花了 205 元", "badge": "今天 205",
 "actions": [{"label": "記一筆", "command": "spend", "input": [
   {"field": "amount", "kind": "number", "label": "金額", "placeholder": "120", "min": 0, "max": 100000, "step": 1},
   {"field": "note", "kind": "text", "label": "備註", "placeholder": "午餐", "maxlen": 40}]}],
 "items": [{"text": "120 元", "sub": "午餐"}, {"text": "85 元", "sub": "早餐"}],
 "empty": "今天還沒記帳"}
```

**加一行筆記**（一格字）：

```python
glance([glance_item(t) for t in lines[-8:]], title="隨手記", badge=str(len(lines)),
       actions=[glance_action("加一行", "add",
                              input=glance_input("line", "text", label="內容", placeholder="想到什麼", maxlen=200))],
       empty="還沒有筆記")
```

`glance`、`glance_item`、`glance_action`、`glance_input` 在 `synox.sdk.author`（單檔版 `synox_sdk.py` 也有）：照同一份上限先檢查，
超過的直接丟 `ValueError`，你在自己的電腦就知道。

### 5. 試

- `synox-sdk check <資料夾>`：看宣告（route 由誰回答、可以按哪些指令）。**不執行任何程式**。
- `synox-sdk check <資料夾> --run-glance`：kind=cli 跑一次 `today`，照上面的規則檢查（有問題結束碼 1）。
- `synox-sdk run today --pack <資料夾>`：列出格式問題（會被截斷的、按鈕的指令沒列在 `actions` 的、輸入格不對的），再印文字預覽：

```
✅ 摘要卡的格式沒問題（glance: 1）
SYNOX 會畫成（…）：
  分頁：〔💰 記帳 今天 205〕　側欄小標籤：〔💰 今天 205〕
  ┌ 💰 記帳
  │ 今天花了 205 元
  │ [金額：number（120）] [備註：text（午餐）] 〔記一筆〕→ spend
  │ • 120 元
  │   午餐
  └ 〔打開工具〕
```

- kind=python 的 `today` 在 SYNOX 裡跑：裝起來、〔放到面板〕、打開 🔔 看那一頁；格式可以先用 `synox.packs.glance.problems(物件, 指令名, actions)` 檢查。

## 摘要卡（聊天）：一件事一張卡，狀態變了就改那張（SDK 0.2.10 起；[ADR 0077](adr/0077-summary-cards.md)）

🔔 面板的摘要卡（上一節）是網頁打開才讀；這一節是**工具回一張卡到聊天裡**（網頁對話、Telegram、Discord），
例如「午餐記了嗎？〔記 100〕〔沒吃〕」。同一件事用同一個 `key`，之後再回就**改那一張**，不會一直發新訊息。只給命令列工具（`kind: cli`，含連接的本機服務）。

### 1. 在 pack.json 宣告

```json
"cards": {"actions": ["lunch_log", "lunch_skip"]},
"cli": {"commands": [
  {"name": "lunch", "effect": "read", "card": true, "argv": ["lunch"]},
  {"name": "lunch_log", "effect": "write", "card": true, "argv": ["log", "--amount={amount}"],
   "fields": [{"name": "amount", "ask": "金額", "required": true}]},
  {"name": "lunch_skip", "effect": "write", "card": true, "argv": ["skip"]}]}
```

- `commands[].card: true`：這個指令的結果可以帶一張卡。**沒寫的指令，結果裡的 `card` 照舊當一般資料**（SYNOX 不畫）。
- `cards.actions`：卡上**可以按的指令的白名單**（這個工具自己的指令名，最多 8 個）。沒列的，工具回再多按鈕也不畫。

### 2. 工具回的東西：結果信封最上層的 `card`

```json
{"ok": true, "message": "（選填）", "card": {"card": 1, "key": "lunch-2026-12-29", "title": "午餐記了嗎？",
  "lines": ["今天還沒記"], "buttons": [{"label": "記 100", "command": "lunch_log", "args": {"amount": "100"}},
                                    {"label": "沒吃", "command": "lunch_skip"}], "done": false}}
```

| 欄位 | 上限（SYNOX 截斷，pack 放寬不了） | 說明 |
|---|---|---|
| `card` | 整數 `1` | 格式版本；比 1 大＝SYNOX 說「要較新的 SYNOX」 |
| `key` | 1–64 字的英數字與 `. _ : -` | **這是哪一件事**：同一個人、同一個工具、同一個 key＝同一張卡 |
| `title` | 40 字 | 卡的第一行（`title` 與 `lines` 至少要有一個） |
| `lines` | 6 行、每行 80 字 | 狀態；換行、看不見的字元會拿掉 |
| `buttons` | 4 顆；`label` 16 字；`args` 4 個欄位、值 100 字 | 按了＝使用者自己下 `command`（要在 `cards.actions`），`args` 是固定的值；那個指令的**必填欄位都要在 args 裡**，不然那一顆不畫。沒有要人填的格子 |
| `done` | true／false | true＝這件事結束了：卡標「✔」、按鈕拿掉 |

- SYNOX 自己畫（純文字、沒有連結）；最下面一行「— 「工具名」的摘要卡」是 SYNOX 的。
- 只畫在**私訊**；群組、頻道不畫。外部入口、只記 log 的地方不畫。
- **卡的內容不交給 AI**：經 AI 呼叫時，AI 只知道「已經給使用者一張摘要卡」。SYNOX 不存卡的內容，只記這張卡放在哪一則訊息。

### 3. 按下去發生什麼

1. 通道上的按鈕只是一個隨機代號（固定的值留在 SYNOX）；12 小時、卡換新、或 SYNOX 重開就失效（按了說「過期，重新叫出那張卡」）。
2. SYNOX 用**現在的** pack.json 再驗一次（白名單、指令、欄位、權限）＋第 4 關；檔案被改過就不做。
3. DANGER 或要確認的指令：先出 SYNOX 自己的確認（寫出真正會送出的那一行），按 ✅ 才送。
4. 送出＝**跟使用者自己打 `/<群組>_lunch_log amount=100` 一模一樣**：寫入權開關、驗證器、危險動作要解鎖照樣生效；
   工具自己回 `needs_confirm` 照樣出確認卡。
5. 那個指令回同一個 `key` 的卡＝原本那張被改掉（不另發）。

### 4. Python 小幫手

```python
from synox_sdk import Ok, card, card_button, tool

@tool("READ", "午餐記了沒", card=True)
def lunch() -> Ok:
    return Ok("", card=card("lunch-2026-12-29", "午餐記了嗎？", lines=["今天還沒記"],
                            buttons=[card_button("記 100", "lunch_log", amount=100), card_button("沒吃", "lunch_skip")]))
```

不用 `@tool` 的腳本：`sys.exit(result(message="", card=card(...)))`。`card()`／`card_button()` 照同一份上限先擋（超過直接 `ValueError`）；
`cards.actions` 要自己寫進 pack.json。

### 5. 試

- `synox-sdk check <資料夾>`：列出哪些指令可以回卡、卡上可以按哪些。
- `synox-sdk run lunch --pack <資料夾>`：真的跑一次，照 SYNOX 的規則列問題、印卡長怎樣（只畫白名單裡的按鈕）。
- `synox-sdk check --output '<一行結果>'` 或 `--exec`：看信封裡的 `card` 形狀。

## 排程與自動化：`schedule` 與 `on`（SDK 0.2.6 起）

工具可以在 pack.json **宣告**「每天幾點跑哪個指令」（`schedule`）與「某件事做完就跑哪個指令」（`on`），不用自己開執行緒。
SYNOX 把它們排上常駐的排程迴圈與連動規則（[adr/0061](adr/0061-agenda-and-pack-automation.md)、[adr/0004](adr/0004-activator-event-driven-rules.md)），
擁有者在網頁「主控 → 排程與自動化」看得到每一條、下一次幾點、上一次怎樣，可以按「現在執行」「暫停」。只給 kind=cli、kind=python。

**安全的規則**（安裝時檢查；`synox-sdk check` 先幫你看）：

- 只能跑**這個工具自己的**指令，而且只能是 READ 或 WRITE；DANGER 不能排程、不能自動觸發。
- 到點時以**擁有者**的身分跑，跟他自己按一樣經過 SYNOX 的權限判斷與第 4 關（參數檢查）。
- **要確認卡的指令不會自己跑**（`confirm: true`、`stepup` 列了、要 `/sudo`、要驗證碼）：到點時排進「等你處理」，通知擁有者一次，他按了才跑。
  `"mode": "pending"`＝不管什麼指令都先等人按。
- 工具停用、還沒經過安裝頁核准、檔案被改過＝不跑（總表看得到原因）。最短間隔 15 分鐘。電腦沒開的那幾次不補跑。
- `on` 是連動規則：防無限連動的保護全部照舊（同一串只走一次、最多 5 層、冷卻、每小時上限、連續失敗 5 次暫停）。

### `schedule` 的一條

| 欄位 | 必填 | 說明 |
|---|---|---|
| `id` | ✅ | 小寫英數字、`_`、`-`，24 字內；`schedule` 與 `on` 裡不能重複 |
| `command` | ✅ | 這個工具自己的指令名（cli：`cli.commands[].name`；python：`pack.group` 底下的指令） |
| `every` | ✅ | `day`｜`weekday`（一到五）｜`weekend`｜`mon`…`sun`（這幾個要配 `at`）；`"N min"`（N ≥ 15）；`"N h"`（1～168，不配 `at`） |
| `at` | 配 day／weekday／… | `"HH:MM"`，24 小時制，**這台電腦的本機時間** |
| `args` | | `{欄位: 值}`；值是字串、數字或 true／false，一行、200 字內、不能 `-` 開頭。cli：必填（沒有預設值）的欄位一定要給、沒宣告的欄位不收。python 沒有欄位的指令：`{"args": "…"}` |
| `title` | | 總表上顯示的名字（40 字內）；沒寫＝「工具名：指令名」 |
| `jitter_min` | | 0～30：到點時間往後隨機挪幾分鐘（很多人同時裝同一個工具時，不要全部同一秒去打同一個服務） |
| `mode` | | `now`（預設）｜`pending`（到點不跑，排進「等你處理」） |

### `on` 的一條

| 欄位 | 必填 | 說明 |
|---|---|---|
| `id`、`command`、`args`、`title`、`mode` | | 同上（`id`、`command` 必填） |
| `when.task` | ✅ | 聽哪個任務：`pack.<工具名>`（工具用 `report_status` 回報的）、`system.heartbeat`… |
| `when.state` | | 變成哪個狀態才算：`ok`（預設）｜`failed`｜`running`｜`idle`，或清單 |
| `when.from`、`when.tag` | | 從哪個狀態變過來；只聽某個標籤（`report_status(…, tag=)`） |
| `emits` | 聽自己時必寫 | 這個指令跑完可能回報的標籤。沒寫＝什麼標籤都可能；聽自己的任務又沒寫＝一定被當成會繞回自己，拒裝 |
| `cooldown_s` | | 0～86400：做過之後幾秒內不再做（預設 0） |
| `max_per_hour` | | 1～600：一小時超過就暫停這條（預設 30） |

### 例子

**每天早上 8 點的摘要**（cli，READ 指令）：

```json
"schedule": [
  {"id": "morning", "command": "summary", "every": "day", "at": "08:00", "args": {"days": 1},
   "title": "每天早上的摘要", "jitter_min": 5}
]
```

**日記圖片做好了 → 問要不要打卡**（先排進「等你處理」，不自己打卡）：

```json
"on": [
  {"id": "ask-checkin", "when": {"task": "pack.diary", "state": "ok", "tag": "diary-image"},
   "command": "checkin", "mode": "pending", "title": "日記圖好了：要打卡嗎？", "cooldown_s": 60}
]
```

工具做完圖片時回報 `report_status("ok", "圖片好了", tag="diary-image")`，這一條就會觸發。如果 `checkin` 自己也會
`report_status(..., tag="checked-in")`，加上 `"emits": ["checked-in"]`（跟 `when.tag` 不一樣），SYNOX 登記時就知道它不會繞回自己。

**每週日晚上整理一次**（WRITE 指令；如果這個指令寫了 `"confirm": true`，到點時會變成「等你處理」）：

```json
"schedule": [
  {"id": "weekly-tidy", "command": "tidy", "every": "sun", "at": "21:00", "title": "每週整理"}
]
```

用 Python 寫的（`init --from tool.py` 會把它們寫進 pack.json）：

```python
from synox_sdk import tool, serve, schedule, on_event

@tool("READ")
def summary(days: int = 1):
    """看最近幾天的摘要。"""
    ...

SCHEDULE = [schedule("morning", "summary", every="day", at="08:00", args={"days": 1}, jitter_min=5)]
ON = [on_event("after-sync", "summary", task="pack.mysync", tag="synced")]
```

`synox-sdk check` 會多印一段「⏰ 排程與自動化」：排了什麼、什麼時候、聽什麼事件。舊版 SYNOX 不認得這兩個鍵，直接忽略（不會跑，也不會壞）。

## synox-sdk 指令

```
synox-sdk init --from tool.py --name x --title "…" [資料夾]   從 @tool 函式產生 pack.json＋SKILL.md（資料夾預設＝tool.py 旁邊）
synox-sdk run <指令> [參數…] [--pack 資料夾] [--data 資料夾]   本機試跑：跟在 Telegram 打的一樣（照位置填、key=value）
synox-sdk check <資料夾>                                       SYNOX 安裝時的宣告檢查（第 1 關）＋靜態掃描（第 2 關）
synox-sdk check <資料夾> --run-glance                          再跑一次摘要卡（kind=cli）照 glance: 1 檢查（平常 check 不執行程式）
synox-sdk check --exec -- <程式…>                              跑一次你的程式，說它做到工具協定 L0–L3 哪一級、哪裡不合（tool-protocol.md）
synox-sdk check --output <檔> [--exit-code N]                  同上，檢查錄好的輸出（stdout＋stderr）
synox-sdk notify --to <名字> "文字" [--level warn]             丟一張紙條到這台電腦的 SYNOX 收件夾
synox-sdk zip <資料夾>                                         → dist/<name>-<version>.synoxpack（算好 integrity.sha256）
synox-sdk init <資料夾> --kind cli|python --name x [--panel]   不用 @tool 的範本（任何語言的命令列工具、python pack）；--panel 才多一個面板
                                                               --glance 多一個摘要卡（🔔 面板的分頁＋一顆帶輸入格的按鈕）
                                                               --schedule 多一條排程範例（pack.json 的 schedule）
synox-sdk keygen --out <路徑>.pem                              產生你自己的簽章鑰匙（下面「簽章」）
synox-sdk sign <檔>.synoxpack --key <私鑰>.pem [--out <檔>]     在 .synoxpack 裡加上簽章（先 zip 再 sign）
synox-sdk verify <檔>.synoxpack                                 看安裝時會顯示什麼標章
```

（還沒有 `synox-sdk` 指令時：`python -m synox.sdk …`。）

**init --from** 會：

- import 你的 tool.py（不跑 `if __name__ == "__main__"` 那段），找出每個 `@tool` 函式；有任何一個不合（沒寫 effect、不支援的型別…）就全部列出、**什麼都不寫**。
- 寫 `pack.json`：`kind: cli`、`cli.argv: ["{python}", "./tool.py"]`、`cli.commands`（effect、summary、argv、fields）、
  `requires.synox`。`capabilities` 先空著——掃描看到你用了網路、子程序、讀寫檔案時會提示你補上（沒補會拒裝）。`publisher` 也記得填。
- 寫 `SKILL.md` 骨架（給 AI 看：什麼時候用哪個指令）；已經有就不蓋。
- 已經有 pack.json：**只重產 `cli.commands`**，其他欄位照舊；你在指令上手動加的 `stdin`、`background`、`positional`、`timeout` 會留著。
- tool.py 裡有 `SCHEDULE = [...]`／`ON = [...]`（`schedule()`／`on_event()` 寫的）：寫進 pack.json 的 `"schedule"`／`"on"`（每次重產）。

**run** 照 SYNOX 的路走一次：欄位格式檢查 → 第 4 關（值以 `-` 開頭、換行、像密鑰的檔名、`path` 不在使用者資料夾裡、把 secret 當參數，都擋）
→ `{python}`／`{pack_dir}`／`{user_data_dir}`… 代換 → 子程序（環境變數照 SYNOX 拿掉像密鑰的、只留宣告的）→ 印出 SYNOX 會回什麼。
secret 用你在終端機設好的環境變數（例如 `set WEATHER_API_KEY=…`）。`--typed`＝當作人自己打字（不跑第 4 關）。
`--confirmed`＝工具回 needs_confirm 時當作按了 ✅（同一組參數帶 `SYNOX_CONFIRMED=1` 再跑一次）。
結束碼：0＝工具回 ok、1＝工具回失敗、2＝SYNOX 不會讓它執行。

## 不用 Python 也可以

SDK 只是幫你產生 pack.json、印信封。SYNOX 跟工具的接口只有 CLI：工具可以是 exe、Node、Go……
只要「子指令＋`--json`，最後一行印一個 JSON 物件，結束碼 0＝成功」。自己寫 pack.json：

```json
{
  "name": "weather", "title": "🌤 天氣", "summary": "看今天的天氣", "version": "0.1.0", "kind": "cli",
  "skill": "SKILL.md", "capabilities": [], "publisher": "你的名字",
  "cli": {"argv": ["{pack_dir}/weather.exe"], "json_flag": "--json", "timeout": 30,
          "commands": [{"name": "today", "effect": "READ", "default": true, "summary": "今天天氣",
                        "argv": ["today", "--city={city}"],
                        "fields": [{"name": "city", "ask": "哪個城市", "default": "台北"}]}]}
}
```

規則（安裝時第 2 關會檢查；細節見 [pack-format.md](pack-format.md)）：

- argv 樣板只能有字面字、**單獨一段**的 `{欄位}`、或 `--旗標={欄位}`（一段）。`["--city", "{city}"]` 會被拒。
- 每個 command 一定要寫 `effect`。可選：`"ai": false`（不給 AI）、`"confirm": true`（AI 呼叫前先送確認卡）。
- 欄位 `"kind"`：`int`、`number`、`bool`、`choice`（配 `"choices"`）、`path`、`text`（預設）。`bool` 一律傳 `true`／`false`。
- 系統代換：`{python}`、`{node}`、`{pack_dir}`、`{data_dir}`、`{user_data_dir}`、`{tg_id}`。
- 機器本身的環境變數寫進 `"requires": {"env": [...]}`：SYNOX 叫工具時拿掉所有像密鑰的環境變數，只放行 `requires.env` 與 `auth.fields[].env`。
- 要第三方套件：`"runtime": {"python": "auto"}`＋`"requires": {"pip": ["名字==版本", …]}`（安裝時自動建 venv）。
- 很久的工作標 `"background": true`；一般指令要在 `timeout` 內做完（AI 會等結果）。
- 有網頁面板：`"web": {"panel": "panel.html", "api": ["GET /summary"]}`，`GET /summary` 由同名、`READ`、沒有必填欄位的 command 回答。
  面板是**隔開的**（[adr/0028](adr/0028-pack-signatures-official-badge.md) §5）：碰不到 SYNOX 的登入、打不到 `/api/`，
  只能用**相對網址**讀自己宣告的資料：`fetch("api/summary")`（前面不加 `/`、不帶 `credentials`）。
  舊的寫法 `fetch("/api/packs/<name>/summary", {credentials: "same-origin"})` 在隔開的面板裡會 401，要改這一行。
  `synox-sdk init` 預設**不**產生面板；要的話加 `--panel`（範本已經是新的寫法）。

## kind=python 的 pack：每個人的檔案

`init --kind python` 的範本在 SYNOX 程序裡跑，拿到 `pack`。每個人自己的資料：

- JSON 資料：`pack.store.of(user)`（伺服器版每人一份）。
- 檔案：`pack.path_of(user, "x.txt")` → 伺服器版 `data/users/<id>/<pack>/files/x.txt`、個人版 `data/<pack>/files/x.txt`
  （資料夾先建好；絕對路徑、`..` 跑出去丟 `PackPathError`）。
- `pack.path("x.txt")`（`data/packs/<pack>/`）是**全部人共用**的：`"data": "user"` 的 pack 用它，`synox-sdk check`（第 2 關）會拒、
  伺服器版呼叫也會丟錯——改用 `path_of`。

## 給別人裝

把 `.synoxpack` 給對方。對方在 SYNOX 的網頁設定頁上傳，或點兩下檔案：SYNOX 跑宣告檢查與靜態掃描、把報告給他看，
他按「確認安裝」才裝，並把每個檔的雜湊寫進 `data/packs.lock`；之後檔案被改過就不會載入。細節：[security.md](security.md) 的「五關」。
安裝報告上對方選信任：伺服器版選 `third-party`（預設）的 kind=python pack 只有擁有者看得到（沒有沙盒）；
要給成員用，對方得選 `core`，或者把 pack 寫成 kind=cli（之後有沙盒可以包）。

**附了執行檔或外部相依＝T2**（[pack-format.md](pack-format.md)「信任層級」）：pack 裡有 `.exe`／`.dll`／`.bat`／`.sh`／`.so`／`.pyc`、
別的語言的原始碼（`.js`／`.ts`／`.rb`／`.php`／`.go`…）、`node_modules/`、檔頭是執行檔的檔，或 `cli.argv`／`mcp.argv` 叫 `{node}`／`npx`／`git`
這類 pack 外的程式，或 `runtime` 寫 `auto` 會裝套件。
這種 pack：`capabilities` 要宣告 `exec`（資料夾裡有掃不到內容的檔時）、`pack.json` **一定要寫 `publisher`**，
對方安裝時要一字不差地輸入你的 publisher（`--trust-publisher "<publisher>"` 或網頁勾選＋輸入）。之後換 publisher、
新增 exec、多附執行檔，對方升級時都會看到紅字、要重新輸入。伺服器版的 T2 pack 沒有真沙盒＝只有擁有者看得到。
能用純 `.py` 寫完就別附執行檔：T1 的 pack 對方看得到你做什麼，T2 只能「信你」。`synox-sdk check` 會印出信任層級、掃不到內容的檔、pack 外的程式、MCP 工具與 effect、`requires.pip` 有沒有釘死；
T2 沒寫 `publisher` 會警告，而且結束碼不是 0（安裝時一定會被擋）。

## 簽章：keygen、sign、verify

對方裝你的工具時，報告最上面有一個 SYNOX 自己畫的標章（[adr/0028](adr/0028-pack-signatures-official-badge.md)）：
**✅ 官方**（SYNOX 擁有者的鑰匙簽的）、**✍️ 作者簽章**（你的鑰匙簽的，不是官方）、**⚠️ 不是官方**（沒有簽章）、
**⛔ 被改過**（有簽章但檔案對不上：SYNOX 拒裝，沒有確認鈕）。標章只看簽章，`title`、`summary` 寫什麼都影響不了它；
你自己寫「官方」「official」「SYNOX」「✅」的話，報告上會用紅字標出來。
照做的清單（作者一節、擁有者的官方鑰匙與發佈）在 [signing.md](signing.md)。

簽章讓對方知道「這個檔跟你簽的時候一模一樣」，而且你之後的每一版都是同一把鑰匙簽的（換了鑰匙，對方升級時會看到紅字）。
它**證明不了你是誰**——對方第一次裝的時候信的還是你這個人。

```
synox-sdk keygen --out D:\keys\my-pack-key.pem          一次：產生鑰匙
synox-sdk zip .                                         打包（寫好 integrity）
synox-sdk sign dist\hello-0.1.0.synoxpack --key D:\keys\my-pack-key.pem
synox-sdk verify dist\hello-0.1.0.synoxpack             看對方會看到什麼標章
```

- **keygen** 問兩次密語（不是在終端機上跑時讀環境變數 `SYNOX_PACK_KEY_PASSWORD`；真的不要密語才加 `--no-passphrase`），
  把私鑰寫成用密語加密的 PEM（只有你讀得到，0600），印出：

  ```
  public_key: <base64 一行，44 字>
  key_id: <16 個字>
  ✅ 私鑰寫在 …（離線保存；…）
    下一步：synox-sdk sign <檔>.synoxpack --key …
  ```

  私鑰檔不能放在 SYNOX 的資料夾、也不能放在任何 git 資料夾裡（會拒絕）——一不小心就 commit 出去了。
  已經有檔案的路徑不會蓋掉。私鑰掉了就只能換一把：對方升級時會看到「簽章的鑰匙跟第一次裝的不一樣」。
- **sign** 讀私鑰時問密語（或用 `SYNOX_PACK_KEY_PASSWORD`／`SYNOX_RELEASE_KEY_PASSWORD`），在 zip 裡加一個 `pack.sig.json`
  （其他每個檔的路徑＋sha256，再用 Ed25519 簽）。預設覆寫原檔，`--out` 另存。印 `✅ 簽好了：<檔>（✍️ 作者簽章）` 與 `key_id: …`。
  **先 zip 再 sign**：簽完再改任何一個檔（包括重新 zip）都要重簽。`synox-sdk zip` 不會把舊的 `pack.sig.json` 打包進去。
- **verify** 照 SYNOX 安裝時的方法驗，第一行印標章與狀態（`✅ 官方（official）`、`✍️ 作者簽章（author）`、
  `⚠️ 不是官方（none）`、`⛔ 被改過（invalid）`），下一行是原因（被改過的會列出哪個檔對不上）。
  結束碼：0＝有效簽章（official 或 author）、1＝沒有簽章、2＝被改過或檔不對。
- 公鑰不用給任何人：它就寫在 `pack.sig.json` 裡。只有 SYNOX 擁有者的官方鑰匙會寫進 SYNOX
  （`src/synox/packs/signing.py` 的 `OFFICIAL_PACK_PUBLIC_KEYS`）；那一把的 `public_key` 那一行貼進去、隨下一版發出去之前，
  所有工具都顯示「⚠️ 不是官方」。
- 這三個子指令要 `cryptography`（SYNOX 本來就裝）。**單檔版 `sdk/synox_sdk.py` 沒有簽章功能**：請用 SYNOX 資料夾裡的 `synox-sdk`。

## 還沒做的

- 工具庫目錄（`index.json`）的簽章與撤銷清單（[adr/0028](adr/0028-pack-signatures-official-badge.md) §6）：每個 `.synoxpack` 已經自帶簽章，目錄本身還沒簽。

- SYNOX 端連 MCP server：已支援 stdio 與遠端 MCP（http，token 或 OAuth 貼回網址）；OAuth 的 loopback 收碼
  （暫時開 127.0.0.1 埠）、動態註冊、伺服器主動推播（GET 長連線）、
  schema 模式不支援的構造（`$ref`、`oneOf`／`anyOf`／`allOf`）、全部人共用一個 server 程序（`SharedScope`，只有介面）還沒做。
- 確認憑證放在記憶體：SYNOX 重開之後舊的卡按不動（要重新下指令）。
- `synox-sdk` 這個指令要 `pip install -e .` 才會出現；`python -m synox.sdk` 一樣能用。
