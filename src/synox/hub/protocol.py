"""
外部入口（hub，ADR 0071）的線上格式：版本、op、狀態名、錯誤碼、exit code、上限、信封。

請求（命令列 → SYNOX，收發資料夾的 in/new/<id>.json）：

    {"synox_hub": 1, "id": "<32 個十六進位字>", "op": "call", "client": "cli", "at": <epoch 秒>, "args": {…}}

回覆（SYNOX → 命令列，out/<id>.json）＝信封：

    {"synox_hub": 1, "id": "…", "ok": true, "status": "completed", …每個 op 自己的欄位…, "error": null}

狀態名照 MCP Tasks（working／input_required／completed／failed／cancelled）。錯誤碼是固定的英文代號（給程式比），
message 是給人看的一句中文。這個檔不 import synox 的其他模組（命令列、MCP 伺服器、SYNOX 本體共用）。
"""

from __future__ import annotations

import re
from typing import Any, Dict, Optional

VERSION = 1
KEY = "synox_hub"

# ── op ──────────────────────────────────────────────────────────────
PING, TOOLS, CALL = "ping", "tools", "call"
TASK_START, TASK_GET, TASK_LIST, TASK_CANCEL = "task.start", "task.get", "task.list", "task.cancel"
OPS = (PING, TOOLS, CALL, TASK_START, TASK_GET, TASK_LIST, TASK_CANCEL)

# ── 狀態（MCP Tasks 的名字）───────────────────────────────────────────
WORKING, INPUT_REQUIRED, COMPLETED, FAILED, CANCELLED = (
    "working", "input_required", "completed", "failed", "cancelled")
STATES = (WORKING, INPUT_REQUIRED, COMPLETED, FAILED, CANCELLED)
FINAL = (COMPLETED, FAILED, CANCELLED)
STATE_TEXT = {WORKING: "⏳ 在做", INPUT_REQUIRED: "🙋 等你（核准卡或回答問題）", COMPLETED: "✅ 做完了",
              FAILED: "❌ 失敗", CANCELLED: "🛑 取消了"}

# ── 錯誤碼 → exit code（設計稿 7.1）────────────────────────────────────
EXIT_OK, EXIT_FAILED, EXIT_USAGE, EXIT_UNAVAILABLE, EXIT_DENIED, EXIT_WAITING, EXIT_WORKING, EXIT_CANCELLED = \
    0, 1, 2, 3, 4, 5, 6, 7

UNAVAILABLE = ("not_running", "hub_off", "elevated", "busy", "rate_limited", "no_response", "spool_unsafe")
DENIED = ("denied", "unknown_tool", "private_tool", "gate4", "needs_web", "no_ai", "not_found", "bad_request",
          "too_large")
FAILED_CODES = ("tool_failed", "internal")

ERROR_TEXT = {
    "not_running": "SYNOX 沒在跑。先打開它（synox open），或在指令後面加 --start。",
    "hub_off": "外部入口沒有開：到這台電腦的 SYNOX 網頁 →「⚙ 設定」→「🔐 安全」→「命令列與外部 AI」打開。",
    "elevated": "SYNOX 現在以系統管理員身分在跑，外部入口不收任何請求（避免一般權限的程式借它提權）。用一般權限重開 SYNOX。",
    "busy": "SYNOX 現在同時在做太多件外部呼叫了，等一下再試。",
    "rate_limited": "這一分鐘的外部請求太多了，等一下再試。",
    "no_response": "SYNOX 沒有回應（請求沒有被拿走）。看一下 SYNOX 視窗，或重開 SYNOX。",
    "spool_unsafe": "收發資料夾的位置不安全（是連結、或不是這個帳號的），外部入口不使用它。",
    "denied": "這個工具外部呼叫不能用（或你沒有權限）。",
    "unknown_tool": "沒有這個工具（或外部呼叫看不到）。打 synox call 看有哪些。",
    "private_tool": "這是私人工具（資料不給外部 AI），外部呼叫不能用。",
    "gate4": "參數不對。",
    "needs_web": "這件事要用到網頁（任務對話、核准卡），但 SYNOX 的網頁介面沒有開。",
    "no_ai": "SYNOX 沒有設定 AI，不能交辦任務（直接執行工具用 synox call）。",
    "not_found": "沒有這件任務（或已經過期清掉了）。",
    "bad_request": "請求的格式不對。",
    "too_large": "請求太大了。",
    "tool_failed": "工具執行失敗。",
    "internal": "SYNOX 處理這個請求時出錯了（看 SYNOX 的紀錄）。",
    "timeout": "等到時間了，還沒做完。",
}

# ── 上限（設計稿 5.3）──────────────────────────────────────────────────
MAX_REQUEST_BYTES = 64 * 1024
MAX_TEXT = 32000                    # 回覆裡給人看的字
MAX_DATA_CHARS = 16000              # 結構化資料（structured.compact 截成合法 JSON）
MAX_TASK_TEXT = 4000                # 交辦的一件事最多幾字（跟網頁對話的上限同一級）
MAX_ARGS = 32
MAX_ARG_CHARS = 4000
PICKUP_S = 120.0                    # 請求寫好之後多久沒被拿走就丟掉（SYNOX 關著時寫的請求不會晚好幾分鐘才被執行）
OUT_KEEP_S = 15 * 60                # 回覆多久沒人拿就刪
TMP_KEEP_S = 5 * 60
NO_PICKUP_S = 8.0                   # 命令列：請求多久沒被拿走就說「沒有回應」
CALL_WAIT_DEFAULT, CALL_WAIT_MAX = 300.0, 3600.0
PER_MINUTE = 120
INFLIGHT = 4

ID_RE = re.compile(r"^[0-9a-f]{32}$")
TASK_ID_RE = re.compile(r"^t-[0-9a-f]{8}$")
CLIENT_RE = re.compile(r"^[a-z0-9][a-z0-9._:-]{0,39}$")
TOOL_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


def clean_client(name: Any, default: str = "cli") -> str:
    """自稱的名字：小寫、只留 [a-z0-9._:-]、最多 40 字；不合格＝default。只進紀錄，不拿來判斷權限。"""
    text = str(name or "").strip().lower().replace(" ", "-")
    text = re.sub(r"[^a-z0-9._:-]", "", text)[:40]
    return text if text and CLIENT_RE.match(text) else default


def exit_code(envelope: Dict[str, Any]) -> int:
    """信封 → 命令列的 exit code（設計稿 7.1）。"""
    if not isinstance(envelope, dict):
        return EXIT_FAILED
    err = envelope.get("error") or {}
    code = err.get("code") if isinstance(err, dict) else None
    if code in UNAVAILABLE:
        return EXIT_UNAVAILABLE
    if code in DENIED:
        return EXIT_DENIED
    if code == "timeout":
        return EXIT_WORKING
    status = envelope.get("status")
    if status == INPUT_REQUIRED:
        return EXIT_WAITING
    if status == CANCELLED:
        return EXIT_CANCELLED
    if status == FAILED or envelope.get("ok") is False:
        return EXIT_FAILED
    return EXIT_OK


def error(code: str, message: str = "", **extra) -> Dict[str, Any]:
    """失敗的信封。message 沒給用固定的那一句。"""
    out = {KEY: VERSION, "ok": False, "status": FAILED,
           "error": {"code": code, "message": message or ERROR_TEXT.get(code, code)}}
    if extra:
        out["error"].update(extra)
    return out


def ok(**fields) -> Dict[str, Any]:
    out: Dict[str, Any] = {KEY: VERSION, "ok": True, "status": COMPLETED, "error": None}
    out.update(fields)
    return out


def clip(text: Any, limit: int = MAX_TEXT) -> str:
    text = "" if text is None else str(text)
    return text if len(text) <= limit else text[:limit - 1] + "…"


def request_problem(req: Any) -> Optional[str]:
    """請求的形狀（None＝對）。args 的內容由各 op 自己檢查。"""
    if not isinstance(req, dict):
        return "不是 JSON 物件"
    if req.get(KEY) != VERSION:
        return f"{KEY} 要是 {VERSION}"
    if not isinstance(req.get("id"), str) or not ID_RE.match(req["id"]):
        return "id 不對"
    if req.get("op") not in OPS:
        return "op 不認得"
    if not isinstance(req.get("args", {}), dict):
        return "args 要是物件"
    at = req.get("at")
    if isinstance(at, bool) or not isinstance(at, (int, float)):
        return "at 要是時間（epoch 秒）"
    return None
