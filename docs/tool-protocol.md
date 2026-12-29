# 工具協定：任何程式怎麼接上 SYNOX（L0–L3＋紙條）

給**工具作者**看（任何語言）。決定與理由在 [ADR 0068](adr/0068-tool-protocol-and-inbox.md)；機器讀得懂的格式在
[schema/tool-protocol-v1.json](schema/tool-protocol-v1.json)。Python 的小幫手在 [sdk.md](sdk.md)「跨程序」，但**不用 SDK 也能接**：照下面的格式印 JSON 就好。

## 一條規則

> **工具＝一支程式。最後一個 JSON 行（不含 `"synox"` 鍵）是結果；跑得久就先印進度行（每行印完 flush）；
> 想主動找 SYNOX 就丟一張紙條到收件夾。三件事都可以不做，做了更好。
> 進度行與紙條只會被顯示成純文字、只會讓「多久沒動靜」重新計時，永遠不會讓 SYNOX 做任何事。**

| 等級 | 程式要做的 | SYNOX 給的 | 例子 |
|---|---|---|---|
| **L0** 什麼都不改 | 正常結束、印文字 | 結束碼判成敗（0＝成功）、輸出的尾巴當純文字；逾時＝宣告的上限（連接的本機服務：擁有者可以在設定裡逐個打開「有在印東西就算活著」，**暫定**，見 [pack-format.md](pack-format.md)「長工作」） | 舊的 `.bat`、別人的 EXE |
| **L1** 印結果 | 最後印一行 JSON 結果信封；失敗用失敗信封 v1 | 結構化的結果、給 AI 的 `ai` 欄、看得懂的失敗原因 | 現有的 `kind: cli` 工具 |
| **L2** 跑得久 | 結果之前多印進度事件行；pack.json 那個指令寫 `"events": true` | 進度、「還在跑」、閒置計時歸零（硬上限不變） | 影片筆記、大檔下載 |
| **L3** 很久、要活過 SYNOX 重開 | **已經另外在跑的服務**提供秒回的 `start`（回 `job_id`）、`status --job=<id>`、（選）`cancel --job=<id>` | 之後的版本：存工作單號、定時問、重開後接著問 | 自己有背景程序的服務 |
| **紙條**（跟等級無關） | 寫一個 JSON 檔到收件夾（或叫 `synox-sdk notify`） | 網頁 🔔 一則「來源未驗證：自稱是 X」的純文字 | 「下載好了」 |

看自己做到哪一級：`synox-sdk check --exec -- <你的程式…>`（或錄好的輸出：`synox-sdk check --output out.txt --exit-code 0`）。

## L1：結果信封

最後一個「不是事件」的 JSON 物件行＝結果。stdout 與 stderr 會併成同一份給 SYNOX 看，所以結果放在**最後一行**最不會出錯。

```json
{"ok": true, "message": "筆記好了", "data": {"path": "notes/a.md"}}
{"ok": false, "error": "找不到這個檔", "code": "not_found", "failure": {"v": 1}}
```

- `ok` 與結束碼要一致：成功 0、失敗非 0（通常 1）。沒寫 `ok` 也行，SYNOX 看結束碼。
- `message` 原樣給人看；`data` 由 SYNOX 攤平；`ai` 是只給 AI 的精簡結果。
- `card`（選填，指令要宣告 `"card": true`）：聊天裡的一張摘要卡，同一個 `key` 之後再回就改那一張（[sdk.md「摘要卡（聊天）」](sdk.md)、[ADR 0077](adr/0077-summary-cards.md)）。
- 失敗信封 v1 的 `code` 用固定的類別碼（[tool-health.md](tool-health.md)），SYNOX 才分得出能不能重試。
- **結果不要有 `"synox"` 鍵**（那是事件的鍵）。
- `files`（選填，[ADR 0074](adr/0074-tool-return-files.md)）：要回傳的檔，`["chart.png", {"name": "r.pdf", "caption": "…"}]`；檔要寫在 SYNOX 給的 `SYNOX_OUT_DIR` 正下方，指令要宣告 `"files": true`。規則見 [sdk.md](sdk.md)「回傳檔案與圖片」。

## L2：進度事件

結果之前，一行一個 JSON（NDJSON、UTF-8），欄位名照 MCP 的 `notifications/progress`：

```
{"synox": "progress", "progress": 3, "total": 10, "message": "轉第 3 段"}
{"synox": "heartbeat"}
{"ok": true, "message": "筆記好了"}
```

| 規則 | 為什麼 |
|---|---|
| **每行印完要 flush**（Python：`print(..., flush=True)`；C：`fflush(stdout)`） | stdout 導到檔案時是區塊緩衝，不 flush 的話 SYNOX 要等到程式結束才看得到 |
| `progress` 要一次比一次大；`total`、`message` 選填 | MCP 的規則；一樣或倒退的不算有進度（卡住的程式不能靠重印同一行拖時間）。沒進度可說就印 `heartbeat` |
| 一行最多 4096 字元；`message` 只顯示前 200 字、拿掉控制字元、**不給 AI** | 進度文字是資料，不是指令 |
| MCP 的寫法 `{"jsonrpc": "2.0", "method": "notifications/progress", "params": {…}}` 也收 | 已經會講 MCP 的程式不用改 |
| 不認得的種類（`"synox": "別的"`）與欄位一律忽略；自己的欄位用 `x_` 開頭 | 協定可以慢慢長，舊工具不會壞（systemd `sd_notify` 的規則） |
| 事件永遠不會被當成結果：帶 `"synox"` 鍵的行（認不認得那個種類都一樣）與 JSON-RPC 通知（有 `method`、沒有 `id`）一律是事件 | 被停掉的長工作最後一行常是進度 |
| 只有宣告了 `"events": true` 的指令才看事件 | 舊程式剛好印出長得像的行也不受影響 |

**兩個逾時**：`idle_timeout`（多久沒有新進度就停；每個事件都讓它重新計時）＋`max_runtime`（硬上限；**程式印什麼都延不了**，
SYNOX 還有全域的天花板）。欄位與上限見 [pack-format.md](pack-format.md)「長工作」（目前只給連接的本機服務，[ADR 0067](adr/0067-local-service-bridge.md)；跟它同一批進來）。

**取消**：長工作開始時 SYNOX 在環境變數 `SYNOX_CANCEL_FILE` 給一個檔名，要你停的時候建立這個檔；你每次印心跳或進度時看一下它在不在，
在就收尾、印結果、結束（SDK 的 `progress()`／`heartbeat()` 會自動看，看到就丟 `Cancelled`）。批次檔：`if exist "%SYNOX_CANCEL_FILE%" exit /b 130`。
指令宣告了 `"cancel": "file"` 的，SYNOX 建了檔之後等 `grace` 秒（預設 10、最多 60）讓你收尾；沒宣告＝建完檔馬上收。閒置到、硬上限到、
SYNOX 關掉時不等。不管哪一種，最後一律連同你開的子程序整棵收掉。**不用 stdin**（stdin 預設接 DEVNULL，`pause`、`input()` 不會卡住）。

## L3：很久、要活過 SYNOX 重開

SYNOX 開的程序（連同它開的孫程序）在結束時一律被收掉（[ADR 0064](adr/0064-child-process-lifecycle.md)）。所以 **`start` 不能自己開背景程序**——
它一結束，背景程序就被收了。L3 只給**已經另外在跑**的服務（自己的 Windows 服務、常駐程式）：`start` 只是把工作交給它、馬上回：

```json
{"ok": true, "job_id": "job-42", "status": "working"}
```

`status` 的值用 MCP Tasks 的名字：`working`／`input_required`／`completed`／`failed`／`cancelled`。SYNOX 存工作單號、定時叫 `status` 的部分是之後的版本
（現在可以先做成一個 `READ` 的查狀態指令＋工具自己的排程）。

## 紙條：想主動告訴擁有者一件事

```
<收件夾>/<名字>/tmp/<檔>.json      先寫這裡（寫完、flush、關檔）
<收件夾>/<名字>/new/<檔>.json      再改名進來（同一個磁碟裡的改名）
```

- `<收件夾>`：環境變數 `SYNOX_INBOX_DIR`；沒有＝Windows `%LOCALAPPDATA%\SYNOX\inbox`、macOS `~/Library/Application Support/SYNOX/inbox`、
  其他 `$XDG_STATE_HOME`（或 `~/.local/state`）`/synox/inbox`。
- `<名字>`：擁有者在 SYNOX 那台電腦開的（`python -m synox inbox allow <名字>`；小寫英數字與 `_ -`，40 字內）。**資料夾由 SYNOX 建**
  （只給目前的使用者）；不存在＝沒開，你不要自己建。
- 檔名：英數字與 `. _ -`、`.json` 結尾、80 字內（例：`20260101T083000-1a2b3c.json`）。一個檔最多 16 KB。
- 內容：`{"v": 1, "text": "下載好了：lecture-03.mp4", "level": "info", "at": "2026-01-01T08:30:00+08:00"}`；`level` 只有 `info`／`warn`；
  只認這幾欄，`text` 顯示前 500 字。

SYNOX 每 15 秒看一次。紙條變成網頁 🔔 通知清單裡的一則「📮 來源未驗證：自稱是「名字」」純文字：**不給 AI、沒有按鈕、不轉 Telegram／Discord**、
不會讓 SYNOX 做任何事。每個名字每分鐘最多顯示 3 張（全部 10 張），多的合併成一則「還有 N 張略過了」；放超過一天、格式不對、太大、
是連結或硬連結的直接丟掉。**送出不代表已讀**：SYNOX 沒開著就等它開；SYNOX 以系統管理員身分在跑時整個不讀。

最省事的寫法：

```
synox-sdk notify --to downloader "下載好了：lecture-03.mp4"
```

```python
from synox.sdk import notify                             # 裝了 SYNOX 的 Python（單檔版 synox_sdk.py 沒有這個，見 sdk.md）
notify("下載好了：lecture-03.mp4", to="downloader")      # 回 False＝收件夾沒開
```

不用任何 SDK，自己寫（Python；別的語言同樣兩步）：

```python
import json, os, time, uuid
box = os.path.join(os.environ.get("SYNOX_INBOX_DIR") or os.path.join(os.environ["LOCALAPPDATA"], "SYNOX", "inbox"), "downloader")
if os.path.isdir(os.path.join(box, "new")):              # 沒有＝擁有者沒開，不要自己建
    name = f"{time.strftime('%Y%m%dT%H%M%S')}-{uuid.uuid4().hex[:12]}.json"
    tmp = os.path.join(box, "tmp", name)
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"v": 1, "text": "下載好了：lecture-03.mp4", "level": "info"}, f, ensure_ascii=False)
        f.flush(); os.fsync(f.fileno())
    os.replace(tmp, os.path.join(box, "new", name))      # 寫完才改名進 new/
```

## 最小的例子

批次檔（L1）：

```bat
@echo off
echo {"ok": true, "message": "備份好了"}
exit /b 0
```

PowerShell（L2）：

```powershell
foreach ($i in 1..3) {
  [Console]::Out.WriteLine((@{synox='progress'; progress=$i; total=3; message="第 $i 段"} | ConvertTo-Json -Compress))
  [Console]::Out.Flush()
  if ($env:SYNOX_CANCEL_FILE -and (Test-Path $env:SYNOX_CANCEL_FILE)) { exit 130 }
  Start-Sleep -Seconds 5
}
[Console]::Out.WriteLine('{"ok": true, "message": "做好了"}')
```

Python（L2，用單檔版 `synox_sdk.py`；不想用就照上面的格式 `print(json.dumps(...), flush=True)`）：

```python
import sys
from synox_sdk import progress, result

for i in range(1, 11):
    do_part(i)
    progress(i, 10, f"第 {i} 段")           # 印完就 flush；SYNOX 要停就丟 Cancelled
sys.exit(result({"parts": 10}, "做好了"))
```

## 為什麼不要求工具變成 MCP 伺服器

已經是 MCP 伺服器的照舊直接接（`kind: mcp`）。但現成的「把 CLI 包成 MCP」都是小專案、沒有 SYNOX 的 effect／核准／綁定指紋，
有的還要開 HTTP 埠；MCP 的長工作（Tasks）也還是選配擴充。所以 SYNOX **抄 MCP 的欄位名與狀態名**，但不要求工具講 MCP。詳見 ADR 0068。
