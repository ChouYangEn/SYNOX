# ADR 0072：MCP 用戶端新舊兩代都能連（2026-07-28 與 2025-11-25 以前）

- 日期：2026-12-29
- 狀態：**已採用（2026-12-29），0.3.0-alpha.8 起**（對真的新版伺服器待實測）。
- 範圍：只有 SYNOX **去連別人的 MCP 伺服器**那一側（`packs/mcp.py`、`packs/mcp_http.py`）。SYNOX 自己當 MCP 伺服器
  （`synox_sdk --mcp`、`mcp serve`）另案處理；兩邊可以共用 `packs/mcp_version.py`。
- 相關：[0064](0064-child-process-lifecycle.md)（子程序）、[0044](0044-data-versions-and-migrations.md)（資料格式；這次沒有新的持久化資料）。

## 背景

MCP 規格 2026-07-28 拿掉了 `initialize` 握手、協定層的 session（`Mcp-Session-Id`）與 `ping`；改成**每個請求在 `_meta` 自帶版本與能力**，
伺服器一定要有 `server/discover`。規格把 2026-07-28 以後叫「新版（modern）」、2025-11-25 以前（要先 initialize）叫「舊版（legacy）」。
SYNOX 的 MCP 用戶端原本只會舊版的握手：遇到只講新版的伺服器會連不上。但還有很多伺服器只講舊版，舊版握手不能拿掉。

規格（一手來源）：
[versioning](https://modelcontextprotocol.io/specification/2026-07-28/basic/versioning)、
[stdio 的 Backward Compatibility](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/stdio)、
[Streamable HTTP 的 Request Metadata 與 Backward Compatibility](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/streamable-http)、
[server/discover](https://modelcontextprotocol.io/specification/2026-07-28/server/discover)、
[base protocol（`_meta`、`resultType`、錯誤碼）](https://modelcontextprotocol.io/specification/2026-07-28/basic/index)。

## 決定

### §1 照規格的「兩代都講」用戶端（dual-era client）

每一條新連線先送 `server/discover`，`_meta` 帶我們最想講的新版（目前只有 `2026-07-28`）：

| 對方回 | 判定 | 接著 |
|---|---|---|
| `DiscoverResult`（有 `supportedVersions`） | 新版 | 從它的清單挑我們也會的新版；清單只有舊版＝退回 initialize；都不會＝清楚失敗 |
| `-32022` UnsupportedProtocolVersion | 新版 | 照 `data.supported` 挑（同上）；**不**盲目退回 initialize |
| `-32020`／`-32021`（其他新版規格的錯誤） | 新版 | 失敗、回一句人話（不退回 initialize） |
| 其他任何錯誤（`-32601`、`-32602`…）、或等到 `start_timeout` 都不回 | 舊版 | `initialize` → `notifications/initialized`（照舊提出 `2025-06-18`） |
| stdio：程序在探測時結束 | 舊版（推定） | 換一條新程序，直接 initialize 再試一次（只一次） |
| HTTP：4xx 而內容不是新版錯誤 | 舊版 | initialize（照舊的 session 規則） |

- **不看是哪個錯誤碼來退回**（規格 MUST NOT keyed to one specific error code）；只有規格定義的 `-32020`～`-32022` 算「新版」。
- 探測逾時**不收掉程序**（舊版伺服器可能不回不認得的請求）；晚到的回應丟掉。
- 判定結果是**伺服器的性質**：探到是舊版就記在那個工具的連法物件上（只在記憶體，SYNOX 重開就重探），下一條連線直接 initialize、
  不再等探測；記著舊版卻連不上（伺服器可能升級了）就忘掉，下次重探。**不寫檔**——規格允許（MAY）跨重開保留，但那是新的持久化格式，
  要照 0044 加遷移；等真的有需要再做。

### §2 新版連線的每個請求

- `params._meta` 蓋上 `io.modelcontextprotocol/protocolVersion`、`clientCapabilities: {}`、`clientInfo`；原本 `_meta` 裡的其他鍵
  （核准卡的 `synox/confirm_token`）保留，協定那三個鍵一律用我們的值。
- **`clientCapabilities` 一律是空的**：SYNOX 不提供 sampling、elicitation、roots，新版伺服器照規格不能要求（要的話回 `-32021`）。
- 結果的 `resultType`：沒寫或 `complete`＝正常；`input_required`（多輪請求，要 SYNOX 補資料）＝**不支援**，回一句人話；
  其他沒見過的值照規格當無效。
- 連線中途回 `-32022`（伺服器換版了）：收掉、重新探測、再試一次（跟舊版的「session 過期重試一次」走同一條路）。
- Streamable HTTP：標頭帶 `MCP-Protocol-Version`、`Mcp-Method`、`Mcp-Name`（`tools/call` 的工具名）；工具 `inputSchema` 用
  `x-mcp-header` 標的參數鏡射成 `Mcp-Param-{名字}`（值照規格：看得到的 ASCII 原樣，否則 `=?base64?…?=`，所以換行與非 ASCII
  進不了標頭）；`x-mcp-header` 標得不合規的工具照規格（MUST）**從工具清單拿掉**、記 log。沒有 session、不送 DELETE。
  仍然只 POST 到 pack.json 宣告的網址、不跟轉址、token 只在 Authorization 標頭（這些都沒變）。

### §3 不變的

工具→指令、effect 只看 pack.json 的 `mcp.effects`、`policy.decide`、第 4 關、DANGER 核准卡、`needs_confirm`、結果是資料不是指令、
遮掉 secret——全部是 `install()` 的共用部分，跟講哪一版無關，**這次一行都沒動**。新版伺服器自述的 `serverInfo`、`instructions`
只記著給人看，不拿來做任何判斷（規格也這樣要求）。

## 不做（這次）

- 新版的 `notifications/progress`、`notifications/cancelled`、Tasks 擴充（`io.modelcontextprotocol/tasks`）、`subscriptions/listen`、
  多輪請求（MRTR）：跟「結果怎麼拿回來」那批一起排。
- 舊的 HTTP+SSE 傳輸（2024-11-05，規格已淘汰）。
- 把判定結果寫進檔案（見 §1）。

## 為什麼不選別的

- **只講新版**：還有很多伺服器只講舊版；規格的相容表也寫明「新版用戶端接舊版伺服器＝失敗」。
- **先 initialize、失敗再試新版**：規格指定的是反過來（stdio 先 `server/discover`）；有些舊版伺服器不檢查順序，
  先送 `tools/call` 之類的會被它照舊版語意處理，探測才能確定地分辨。
- **改用官方 MCP SDK**：多一個相依與 Python 版本門檻；SYNOX 的用戶端只用到很小的子集，且權限、核准、隔離都在 `install()` 這一層，
  換 SDK 也省不掉。
