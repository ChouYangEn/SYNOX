# ADR 0068：工具協定（L0–L3）、輕量 SDK 與收件夾——任何程式都能用最小代價接上 SYNOX；修訂 0067 第 9 條

- 日期：2026-12-29
- 狀態：**已採用（2026-12-29），0.3.0-alpha.8 起**。
- 基準：分支 `dev`，commit `e922ed1`。
- 修訂：[0067](0067-local-service-bridge.md) 第 9 條「服務主動推送這一版不做」→ 主動推送**只限收件夾、只當通知**（不開埠、不新增 API）。
- 相關：[0064](0064-child-process-lifecycle.md)（SYNOX 開的程序結束時一律收）、[0067](0067-local-service-bridge.md) 決定 5（提權時不載入）與「長工作」
  （進度事件的計時與收程序，`packs/link_jobs.py`、`packs/cli_events.py`，跟這份同一批）、[0044](0044-data-versions-and-migrations.md)（`data/inbox.json` 的版本）、
  [0029](0029-reminder-delivery-on-notify-hub.md)（通知中心）、[0001](0001-runtime-loop.md)（背景工作是 runtime 任務）。
- 文件：[tool-protocol.md](../tool-protocol.md)（給作者的一頁）、[schema/tool-protocol-v1.json](../schema/tool-protocol-v1.json)、[sdk.md](../sdk.md)「跨程序」。
- 程式：`src/synox/sdk/author.py`（SDK 0.2.8 的小幫手）、`src/synox/sdk/notes.py`（`notify()`）、`src/synox/sdk/protocol.py`（`synox-sdk check --output／--exec`）、
  `src/synox/notify/inbox.py`（收件夾）、`src/synox/datastore/core.py`（`INBOX`）、`python -m synox inbox`。
- 標籤：**已查證**／**推測**／**待實測**。

## 背景

SYNOX 叫外部程式的契約原本只有「結束碼＋最後一行 JSON」（`kind: cli`）。要接更多東西時缺三件事：

| 缺的 | 後果 |
|---|---|
| 跑得久的程式沒辦法說「我還活著、做到哪了」 | 只能給固定的逾時；影片筆記、大檔下載不是被砍就是要給很長的逾時 |
| 別的程式沒辦法主動告訴擁有者一件事（「下載好了」） | 只能讓 SYNOX 定時去問；0067 第 9 條明說這一版不做主動推送 |
| 作者不知道自己的程式「合不合」 | 只能裝起來試；以前的 SDK 給人「被逼用很硬的架構」的感覺 |

## 決定

| # | 題目 | 決定 |
|---|---|---|
| 1 | 一條規則 | **最後一個 JSON 行（不含 `"synox"` 鍵）是結果；跑得久就先印進度行（每行印完 flush）；想主動找 SYNOX 就丟一張紙條到收件夾。三件都可以不做。進度行與紙條只會被顯示成純文字、只會讓閒置計時重來，永遠不觸發任何動作** |
| 2 | 分級 | L0 什麼都不改（結束碼）／L1 結果信封／L2 進度事件（宣告 `events: true` 才看）／L3 已經在跑的服務的 `start`／`status`／`cancel`（SYNOX 端之後做）。每多做一級多拿一點好處，沒有門檻 |
| 3 | 事件行的格式 | NDJSON，欄位名照 MCP `notifications/progress`（`progress` 遞增、`total`、`message`）；`{"synox": "heartbeat"}` 是 SYNOX 自己加的；MCP 的 JSON-RPC 寫法也收；一行 ≤ 4096 字元；不認得的種類與欄位忽略、私人欄位 `x_`。認法在 `packs/cli_events.py`（0067 長工作那條線），SDK 與 `check` 照同一份規則 |
| 4 | 結果怎麼取 | 最後一個**不是事件**的 JSON 物件行（stdout＋stderr 併成一份）。帶 `synox` 鍵的行（認不認得都一樣）與 JSON-RPC 通知（有 `method`、沒有 `id`）一律是事件，永遠不是結果 |
| 5 | 取消 | 取消檔：SYNOX 在環境變數 `SYNOX_CANCEL_FILE` 給路徑，要停時建立它；SDK 的 `progress()`／`heartbeat()` 看到就丟 `Cancelled`。指令宣告 `"cancel": "file"` 才等 `grace` 秒（預設 10、最多 60）。**不用 stdin**（vendor 寫完 `input_text` 就關 stdin，而且常開 stdin 會讓 `pause` 卡住）。SYNOX 端（建檔、寬限、整棵收）在 0067 長工作那條線 |
| 6 | 兩個逾時 | 閒置（有事件就重來）＋硬上限（程式改不了，SYNOX 有全域天花板）。**比 systemd 嚴**：systemd 允許 `EXTEND_TIMEOUT_USEC=` 把執行時間延過 `RuntimeMaxSec=`，SYNOX 不允許。實作在 0067 長工作那條線 |
| 7 | L3 的限制 | `start` 不能自己開背景程序（Job Object 的 KILL_ON_JOB_CLOSE，`start` 一結束就被收）；只給已經另外在跑的服務 |
| 8 | 收件夾 | `<收件夾>/<名字>/tmp → new`（maildir 式先寫再改名）；`<收件夾>`＝`%LOCALAPPDATA%\SYNOX\inbox`（環境變數 `SYNOX_INBOX_DIR` 可換；不放 LocalLow）；**名字由擁有者在這台電腦開**（`python -m synox inbox allow`，存 `data/inbox.json`）；根目錄與處理區由 SYNOX 建、只給目前的使用者（Windows：受保護的 DACL，不繼承上層） |
| 9 | 收件夾的處理順序 | **先搬、再檢查**：rename 進 SYNOX 自己的 `inbox-work`（搬的是連結本身）→ lstat：一般檔、不是 reparse point、`st_nlink == 1`、檔名白名單、不超過一天 → 最多讀 16 KB＋1（不信 stat）→ 解析 → 刪（不跟連結）。每 15 秒一個 runtime 任務 `system.notify.inbox` |
| 10 | 紙條變成什麼 | 通知清單一則 `kind: "inbox"`、開頭「📮 來源未驗證：自稱是「名字」」、純文字（拿掉控制與方向字元、遮像密鑰的字、500 字）、**沒有按鈕、不經 `Hub.notify`（不轉 Telegram／Discord）、不交給 AI**。電腦提醒：原本不跳；**2026-12-29 擁有者決定「不轉手機，只在網頁通知中心＋電腦提醒」**——托盤開著時跳一則 Windows 桌面通知，只說「有一張來自「名字」（來源未驗證）的通知」（不帶內文、沒有按鈕、點了不做事；`tray/notices.py`，經 `data/tray_notices/` 小檔，跟托盤之間照 0070 只用 `data/`）。提醒視窗（0029）照舊只認提醒卡 |
| 11 | 上限 | 每名字每輪 50 張、每名字每分鐘顯示 3 張、全部每分鐘 10 張；多的合併成一則「還有 N 張略過了」（每名字每分鐘最多一則）；格式不對＝丟掉並記一行（只記名字與原因代碼） |
| 12 | 提權 | SYNOX 以系統管理員或系統服務身分在跑（查不出來也算）時，收件夾**整個不讀、不建、不能開新名字**；伺服器版不裝 |
| 13 | SDK | 協定先、SDK 後：任何語言照格式印 JSON 就接得上。Python 單檔版加 `progress()`／`heartbeat()`／`cancelled()`／`result()`／`failure()`／`inbox_root()`（SDK 0.2.8，只加不改）；寫紙條的 `notify()` 放在 `synox.sdk`（`notes.py`），**不進單檔版**——單檔版會被複製進 pack、過第 2 關的靜態掃描，寫檔的程式碼會讓每個用它的工具都要宣告 filesystem 能力（不放寬掃描）；`synox-sdk check --output／--exec` 告訴作者做到哪一級、哪裡不合；`synox-sdk notify --to` 不寫程式也能丟紙條 |

## 為什麼

- **照抄現成的規則，不裝現成的套殼**：MCP（欄位名、狀態名、「有進度可重設逾時，但永遠要有最大逾時」）、systemd `sd_notify`
  （主管程序開的子程序報狀態最安全、不認得就忽略）、Temporal（心跳逾時＋總上限、取消經由心跳送到）都是成熟的做法（**已查證**，來源在私有研究稿）。
- **收件夾勝過其他通道**：SYNOX 沒開也不會掉（開了再撿）、任何語言寫得出來、不開埠、全平台一樣、改動小（一個模組＋一個定時任務）。
- **紙條＝資料**：同帳號的任何程式都能寫收件夾，所以認不出寄件人；只能顯示、標「未驗證」、不給 AI、不帶按鈕、不轉手機，
  最壞的情況是擁有者在網頁看到一則假的文字。轉手機＝任何同帳號程式都能借 SYNOX 機器人的名義傳訊息，所以不轉。
- **事件行只能歸零閒置計時與顯示文字**：GitHub Actions 讓程式在 stdout 印特殊行改環境變數（`set-env`），結果被不可信的輸出夾帶指令
  （CVE-2020-15228），2020-11 整個拿掉（**已查證**）。之後要加會改狀態的事件，改走環境變數指定的檔，不走 stdout。

## 為什麼不選別的

| 選項 | 不選的理由 |
|---|---|
| 要求工具變成 MCP 伺服器、或裝現成的「CLI 包成 MCP」套殼（cli2mcp、any-cli-mcp-server、wrapmcp…） | 都是個人小專案、靠解析 `--help` 猜參數，沒有 effect／核准／綁定指紋；MCP 的長工作（Tasks）是選配擴充、各用戶端支援不一。已經是 MCP 的照舊用 `kind: mcp` 接 |
| 傳輸轉接器（mcp-proxy、supergateway：stdio ⇄ HTTP） | 用途是開 HTTP 埠給遠端用；本機不開對外的埠 |
| MCPB（MCP Bundles） | 是**打包**格式（對應 `.synoxpack`），不是跨程序協定；也沒有 effect／核准 |
| Windows 具名管道 | 查得到寄件的 pid，但同帳號的程式照樣能冒充；SYNOX 沒開就收不到；Windows 專用、要自己設 ACL 與防名字被先佔 |
| 本機 HTTP＋權杖 | 新的入站面；權杖要發、存、換；瀏覽器頁面也打得到 127.0.0.1 |
| Unix socket | Windows 上的 CPython 沒有 `AF_UNIX`（本機 3.11：沒有，**已查證**） |
| 只靠 SYNOX 定時去問 | 保留當預設（工具宣告的排程）；但即時性差，而且要服務多寫一個查詢指令 |
| stdin 送取消 | 不改 vendor 做不到；常開 stdin 會讓舊的 `.bat` 卡在 `pause` |
| Windows 11 的 MCP 登錄與隔離（ODR／containment） | 要 MSIX 套件身分＋簽章、新版 Windows；Windows 10 用不到 |

## 已知代價與不做

- 收件夾認不出寄件人（同帳號的程式都能寫）；只能靠「未驗證」標示與只顯示純文字擋。
- 改名的原子性：微軟文件沒有明文保證 `MoveFileEx` 原子；同一個磁碟的改名實務上是一次中繼資料更新（**推測**，夠用：寄件程式還開著檔時改名會失敗、讀的時候有大小上限、解不開就丟）。
- 紙條的內文只在網頁 🔔 看得到；電腦上只有托盤跳「有一張來自…（來源未驗證）的通知」（托盤沒開就沒有）。提醒視窗（0029）不跳紙條。
- 紙條不能帶按鈕（之後若要，只能指向那個名字宣告過的 READ 指令，另開 ADR）。
- SYNOX 端的 L3（存工作單號、定時問、重開後接著問）是之後的版本。
- 2026-12-29 擁有者決定：跨過 SYNOX 重開的超長工作允許，但只能由服務自己的背景程序做，SYNOX 只叫秒回的 `start`／`status`／`cancel`；
  SYNOX 收掉自己開的整棵程序樹（0064、0067 L8）不改。建議做法與最小範例在 [tool-protocol.md](../tool-protocol.md)「L3」（只有文件，SDK 沒有加東西）。
- 提權判斷跟 `packs/link.py` 的寫法一樣，兩條線合併後可以共用一份。

## 資料格式（[0044](0044-data-versions-and-migrations.md)）

- 新檔 `data/inbox.json`：`{"schema_version": 1, "senders": {"<名字>": {"since": "<時間>"}}}`；`datastore.core.INBOX`（0→1 補上 `senders`），
  登記在 `DATA_FILES`（啟動時升級、`data status` 看得到）。比較新的版本寫的＝不讀、不寫。
- 紙條本身是傳遞用的暫存檔，處理完就刪，帶 `"v": 1`；不認得的版本＝丟掉。

## 沒有驗證的事

- 真的 Windows 帳號下，別的使用者帳號寫不進收件夾（DACL 只給目前使用者）——**待實測**（本機測試只確認了權限有設上、自己讀寫得了）。
- 低完整性程序（瀏覽器沙箱）寫不進 `%LOCALAPPDATA%`——依 Windows 強制完整性控制的預設（NO_WRITE_UP）**已查證**，沒有在這台實測。
- 符號連結的拒收在這台沒有測到（建符號連結要開發人員模式；測試會略過）；junction 與硬連結有測。

## 測試怎麼守

`tests/test_tool_protocol.py`（SDK 的 flush、取消檔、原子改名、`check` 判對判錯、`--exec` 跑假程式與逾時、schema 跟常數一致）、
`tests/test_inbox.py`（只收開了的名字、junction／硬連結／符號連結被拒且目標沒被動、太大、壞檔名、太舊、格式錯丟棄且 log 不含內容、
每名字與全部的頻率上限、提權不讀不建、根目錄是連結就不用、只進通知清單不經 `Hub.notify`、沒有按鈕、`inbox.json` 的版本與遷移）。
