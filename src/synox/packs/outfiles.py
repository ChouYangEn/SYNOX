"""
命令列工具（kind: cli：連接的本機服務、工具庫的工具）把檔案與圖片回傳到對話（ADR 0074）。

宣告：pack.json 的那個指令寫

    "files": true                 這個指令可以回檔（沒寫＝不給輸出資料夾，結果裡的 files 不理）

每次呼叫：

1. SYNOX 開一個這一次專用的輸出資料夾 data/tool_out/<亂數>/，用環境變數 SYNOX_OUT_DIR 告訴工具
   （SDK：`out_file("chart.png")` 回可以寫的路徑）。沙盒（有的話）只多放行這個資料夾可寫。容器裡跑的這一版不給。
2. 工具在結果信封最上層寫 `"files": ["chart.png", {"name": "report.pdf", "caption": "…"}]`
   （名字，或 SYNOX_OUT_DIR 裡的絕對路徑；別的地方一律不收）。
3. 程式結束後 SYNOX **先搬、再檢查**（同收件夾，ADR 0068 決定 9）：把整個輸出資料夾改名成 SYNOX 自己取的名字
   （搬的是資料夾這個項目本身；它若被換成 junction，搬的是 junction）→ lstat 是真的資料夾 → 每個檔：
   lstat 一般檔、不是 reparse point／符號連結、`st_nlink == 1`（不是硬連結）、大小 → 打開後 fstat 跟 lstat 是同一個檔、
   仍然只有一個連結 → 讀進記憶體（最多上限＋1，不信 stat 的大小）→ 看內容（圖看檔頭、PDF 看 %PDF-、文字要是 UTF-8）。
   哪一個不合就那一個不送（說原因）；資料夾本身不對＝全部不送。
4. 只送給這一次的人、這一個通道、而且只在私訊（群組不送）；通道不能收檔（終端機、外部入口沒有網頁…）＝說
   「到網頁對話再叫一次」。檔案從來不交給 AI 讀（經 AI 呼叫時，AI 只知道「傳了 N 個檔」）。
5. 用完（成功、失敗、逾時、取消都一樣）整個資料夾刪掉（不跟連結）；SYNOX 當掉留下來的，下次載入那個工具時清（正在用的不碰）。

上限（白名單）：一次最多 MAX_FILES 個、每個 ≤ MAX_FILE_BYTES、一次合計 ≤ MAX_TOTAL_BYTES；類型只收 TYPES 裡的副檔名，
而且內容要對得上（.png 一定要是 PNG）。HTML、SVG、壓縮檔、執行檔一律不收（網頁下載也一律當附件、不在瀏覽器裡打開）。

紀錄：SYNOX 的 log 只記個數與原因代碼，不記檔名、不記內容（"log": false 的指令也一樣）；輸出資料夾不在 job_logs、備份不收。

測試：tests/test_outfiles.py（假的通道、假的工具，不連網）。
"""

from __future__ import annotations

import logging
import os
import re
import secrets
import stat
import tempfile
import threading
import unicodedata
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

FIELD = "files"                  # pack.json commands[].files: true；結果信封最上層的 "files"
OUT_ENV = "SYNOX_OUT_DIR"        # 這一次的輸出資料夾（沒宣告的指令一律明寫空字串）
OUT_DIR = "tool_out"             # data/tool_out/<亂數>/
CLAIMED = ".claimed"             # 程式結束後 SYNOX 改名成 <亂數>.claimed 再檢查
MAX_FILES = 10
MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_TOTAL_BYTES = 25 * 1024 * 1024
NAME_MAX = 100
CAPTION_MAX = 200
SUPPORTED_CHANNELS = ("web", "telegram", "discord")

PHOTO, DOCUMENT = "photo", "document"
# 副檔名 → (送法, 內容要像什麼, 下載時的類型)
TYPES: Dict[str, Tuple[str, str, str]] = {
    ".png": (PHOTO, "image/png", "image/png"),
    ".jpg": (PHOTO, "image/jpeg", "image/jpeg"),
    ".jpeg": (PHOTO, "image/jpeg", "image/jpeg"),
    ".webp": (PHOTO, "image/webp", "image/webp"),
    ".gif": (PHOTO, "image/gif", "image/gif"),
    ".pdf": (DOCUMENT, "pdf", "application/pdf"),
    ".txt": (DOCUMENT, "text", "text/plain"),
    ".md": (DOCUMENT, "text", "text/markdown"),
    ".csv": (DOCUMENT, "text", "text/csv"),
    ".json": (DOCUMENT, "text", "application/json"),
    ".xlsx": (DOCUMENT, "zip", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    ".docx": (DOCUMENT, "zip", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    ".pptx": (DOCUMENT, "zip", "application/vnd.openxmlformats-officedocument.presentationml.presentation"),
}

_FILE_ATTRIBUTE_REPARSE_POINT = 0x400
_RESERVED_NAMES = frozenset(["CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"]
                            + [f"COM{i}" for i in range(1, 10)] + [f"LPT{i}" for i in range(1, 10)])
_BAD_CHARS = set('\\/:*?"<>|')
_ACTIVE: Set[str] = set()        # 正在用的輸出資料夾（purge 不碰）
_MU = threading.Lock()


class Refused(Exception):
    """這個檔不送；code 是記 log 用的原因代碼，str 是給人看的一句話。"""

    def __init__(self, code: str, text: str):
        super().__init__(text)
        self.code = code


@dataclass
class OutFile:
    name: str
    kind: str                    # photo｜document
    mime: str                    # 下載時的類型
    data: bytes
    caption: str = ""


# ── 宣告 ────────────────────────────────────────────────────────────────

def field_problems(c: dict, where: str) -> List[str]:
    """commands[].files 的形狀（[]＝對）。"""
    if FIELD in c and not isinstance(c[FIELD], bool):
        return [f"{where} 的 files 要是 true 或 false（true＝這個指令可以把檔案回傳到對話；ADR 0074）"]
    return []


def wants_files(c) -> bool:
    return isinstance(c, dict) and c.get(FIELD) is True


# ── 名字與內容 ──────────────────────────────────────────────────────────

def name_problem(name: Any) -> str:
    """檔名合不合（""＝合）：一段（沒有路徑）、≤ NAME_MAX 字、沒有控制／方向／路徑字元、不是 . 開頭、
    不是 Windows 的保留名、副檔名在白名單。SDK 的 out_file() 用同一份規則（author.OUT_NAME_*）。"""
    if not isinstance(name, str) or not name:
        return "檔名要是不空的字串"
    if len(name) > NAME_MAX:
        return f"檔名太長（最多 {NAME_MAX} 字）"
    if name.startswith(".") or name.endswith((".", " ")) or name != name.strip():
        return "檔名不能用 . 開頭、不能用 . 或空白結尾"
    if ".." in name:
        return "檔名不能有 .."
    for ch in name:
        if ch in _BAD_CHARS or unicodedata.category(ch) in ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"):
            return "檔名不能有路徑、控制或方向字元"
    stem = name.split(".", 1)[0].upper()
    if stem in _RESERVED_NAMES:
        return "檔名不能是 Windows 的保留名（CON、NUL、COM1…）"
    ext = os.path.splitext(name)[1].lower()
    if ext not in TYPES:
        return f"不收 {ext or '沒有副檔名'} 的檔（只收 {'、'.join(sorted(TYPES))}）"
    return ""


def content_problem(name: str, data: bytes) -> str:
    """內容對不對得上副檔名（""＝對）。不信副檔名、不信工具說的類型。"""
    ext = os.path.splitext(name)[1].lower()
    _kind, want, _mime = TYPES[ext]
    if want.startswith("image/"):
        from synox.llm import vision
        got = vision.sniff(data)
        if got != want:
            return f"內容不是 {ext[1:].upper()} 圖"
        return ""
    if want == "pdf":
        return "" if data[:5] == b"%PDF-" else "內容不是 PDF"
    if want == "zip":
        return "" if data[:4] == b"PK\x03\x04" else f"內容不是 {ext[1:]}（Office 檔）"
    if b"\x00" in data:
        return "文字檔裡有 NUL（不像文字）"
    try:
        data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return "文字檔要是 UTF-8"
    return ""


def check_bytes(name: str, data: bytes) -> Optional[OutFile]:
    """名字＋內容都合 → OutFile；不合 → None（網頁通道收 Python 工具的 send_document 時用同一份白名單）。"""
    if name_problem(name) or len(data) > MAX_FILE_BYTES or content_problem(name, data):
        return None
    kind, _want, mime = TYPES[os.path.splitext(name)[1].lower()]
    return OutFile(name, kind, mime, bytes(data))


def clean_caption(value: Any) -> str:
    text = "".join(" " if unicodedata.category(ch) in ("Cc", "Cf", "Zl", "Zp") else ch for ch in str(value or ""))
    return " ".join(text.split())[:CAPTION_MAX]


# ── 資料夾 ──────────────────────────────────────────────────────────────

def root(data_dir: str) -> str:
    return os.path.join(str(data_dir or "."), OUT_DIR)


def new_dir(data_dir: str) -> str:
    """這一次的輸出資料夾：data/tool_out/<亂數>/（先建好、空的）。"""
    base = root(data_dir)
    os.makedirs(base, exist_ok=True)
    path = os.path.join(base, secrets.token_hex(12))
    os.mkdir(path)
    with _MU:
        _ACTIVE.add(_key(path))
    return path


def _key(path: str) -> str:
    return os.path.normcase(os.path.abspath(path))


def _is_link(st) -> bool:
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & _FILE_ATTRIBUTE_REPARSE_POINT)


def _rm_tree(path: str) -> None:
    """刪掉 path（不跟任何連結：連結／junction 只刪連結本身，不碰它指的東西）。"""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return
    if _is_link(st):
        try:
            os.unlink(path)
        except OSError:
            os.rmdir(path)            # 資料夾型的 junction／符號連結：rmdir 刪的是連結本身
        return
    if stat.S_ISDIR(st.st_mode):
        for entry in os.scandir(path):
            _rm_tree(entry.path)
        os.rmdir(path)
        return
    os.unlink(path)


def remove(path: str) -> None:
    """用完就刪（成功、失敗、逾時、取消都叫；叫兩次沒事）。改名過的（.claimed）也一起刪。"""
    if not path:
        return
    with _MU:
        _ACTIVE.discard(_key(path))
    for p in (path, path + CLAIMED):
        try:
            _rm_tree(p)
        except OSError:
            logging.warning("[OUTFILES] could not remove an output folder yet; it will be purged later")


def purge(data_dir: str) -> int:
    """刪掉 data/tool_out/ 裡不是正在用的（SYNOX 當掉、或上次刪不掉留下來的）。回刪了幾個。"""
    base = root(data_dir)
    try:
        names = os.listdir(base)
    except OSError:
        return 0
    with _MU:
        active = set(_ACTIVE)
    gone = 0
    for name in names:
        path = os.path.join(base, name)
        plain = path[:-len(CLAIMED)] if name.endswith(CLAIMED) else path
        if _key(plain) in active:
            continue
        try:
            _rm_tree(path)
            gone += 1
        except OSError:
            pass
    return gone


def _claim(out_dir: str) -> str:
    """先搬：整個輸出資料夾改名成 SYNOX 取的 <亂數>.claimed（搬的是資料夾這個項目本身），再確認它是真的資料夾。"""
    claimed = out_dir + CLAIMED
    try:
        os.rename(out_dir, claimed)
    except OSError:
        raise Refused("busy", "輸出資料夾還在被用（工具開的程式還沒結束？）")
    st = os.lstat(claimed)
    if _is_link(st) or not stat.S_ISDIR(st.st_mode):
        raise Refused("dir_link", "輸出資料夾被換成連結或不是資料夾")
    return claimed


def _entries(spec: Any) -> Tuple[List[Tuple[Any, str]], List[str]]:
    """信封的 files → [(名字或路徑, caption)]、問題。"""
    if spec is None:
        return [], []
    if not isinstance(spec, list):
        return [], ["files 要是清單"]
    out, problems = [], []
    for item in spec:
        if len(out) >= MAX_FILES:
            problems.append(f"一次最多 {MAX_FILES} 個檔，後面的不送")
            break
        if isinstance(item, str):
            out.append((item, ""))
        elif isinstance(item, dict) and isinstance(item.get("name", item.get("path")), str):
            out.append((item.get("name", item.get("path")), clean_caption(item.get("caption"))))
        else:
            problems.append("files 的每一項要是檔名，或 {\"name\": 檔名, \"caption\": 說明}")
    return out, problems


def _name_in(out_dir: str, given: str) -> str:
    """工具給的名字或絕對路徑 → 輸出資料夾裡的檔名；不在輸出資料夾**正下方**＝Refused。"""
    if os.path.isabs(given):
        parent, name = os.path.split(os.path.normpath(given))
        if ".." in re.split(r"[\\/]", given) or _key(parent) != _key(out_dir):
            raise Refused("outside", "只能送 SYNOX_OUT_DIR 裡（正下方）的檔")
        given = name
    elif "/" in given or "\\" in given:
        raise Refused("outside", "只能送 SYNOX_OUT_DIR 裡（正下方）的檔（給檔名就好）")
    problem = name_problem(given)
    if problem:
        raise Refused("name", problem)
    return given


def _read_one(folder: str, name: str, budget: int) -> bytes:
    path = os.path.join(folder, name)
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        raise Refused("missing", "找不到這個檔（要寫在 SYNOX_OUT_DIR 裡）")
    if _is_link(st):
        raise Refused("link", "是捷徑／連結，不送")
    if not stat.S_ISREG(st.st_mode):
        raise Refused("not_file", "不是一般的檔")
    if st.st_nlink != 1:
        raise Refused("hardlink", "是硬連結，不送")
    limit = min(MAX_FILE_BYTES, budget)
    if st.st_size > limit:
        raise Refused("too_big", f"太大（每個最多 {MAX_FILE_BYTES // (1024 * 1024)} MB、一次合計 "
                                 f"{MAX_TOTAL_BYTES // (1024 * 1024)} MB）")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        raise Refused("open", "打不開")
    try:
        fst = os.fstat(fd)
        if (fst.st_ino, fst.st_dev) != (st.st_ino, st.st_dev) or fst.st_nlink != 1 or not stat.S_ISREG(fst.st_mode):
            raise Refused("swapped", "檢查之後被換掉了，不送")
        chunks, got = [], 0
        while got <= limit:
            chunk = os.read(fd, min(1024 * 1024, limit + 1 - got))
            if not chunk:
                break
            chunks.append(chunk)
            got += len(chunk)
    finally:
        os.close(fd)
    data = b"".join(chunks)
    if len(data) > limit:
        raise Refused("too_big", "太大")
    return data


def collect(out_dir: str, spec: Any) -> Tuple[List[OutFile], List[str], List[str]]:
    """程式結束後：信封的 files → (要送的檔, 給人看的問題, 記 log 的原因代碼)。輸出資料夾會被改名（之後用 remove 刪）。"""
    entries, problems = _entries(spec)
    codes: List[str] = ["shape"] if problems else []
    if not entries:
        return [], problems, codes
    try:
        folder = _claim(out_dir)
    except Refused as e:
        return [], problems + [f"檔案都沒送：{e}"], codes + [e.code]
    out: List[OutFile] = []
    seen: Set[str] = set()
    budget = MAX_TOTAL_BYTES
    for i, (given, caption) in enumerate(entries, 1):
        label = f"第 {i} 個檔"
        try:
            name = _name_in(out_dir, str(given))
            label = f"「{name}」"
            if name.lower() in seen:
                raise Refused("dup", "重複了")
            data = _read_one(folder, name, budget)
            problem = content_problem(name, data)
            if problem:
                raise Refused("content", problem)
        except Refused as e:
            problems.append(f"{label}沒送：{e}")
            codes.append(e.code)
            continue
        seen.add(name.lower())
        budget -= len(data)
        kind, _want, mime = TYPES[os.path.splitext(name)[1].lower()]
        out.append(OutFile(name, kind, mime, data, caption))
    return out, problems, codes


# ── 送 ─────────────────────────────────────────────────────────────────

def _private(chat_id, user) -> bool:
    uid = getattr(user, "tg_id", None)
    try:
        return uid is not None and int(chat_id) == int(uid)
    except (TypeError, ValueError):
        return False


def channel_of(api) -> str:
    return str(getattr(api, "channel_name", "") or "")


def deliver(api, chat_id, user, files: Sequence[OutFile]) -> Tuple[int, List[str]]:
    """送給這一次的人（同一個 api、同一個 chat_id，只在私訊）。回 (送出幾個, 給人看的問題)。
    先寫進 SYNOX 自己的暫存資料夾（檔名是檢查過的名字），用通道的 send_photo／send_document 送，送完刪掉。"""
    files = list(files or [])
    if not files:
        return 0, []
    if not _private(chat_id, user):
        return 0, [f"📎 這個工具回了 {len(files)} 個檔；檔案只在私訊裡傳（這裡不是私訊），沒有送出。"]
    if channel_of(api) not in SUPPORTED_CHANNELS or not callable(getattr(api, "send_document", None)):
        return 0, [f"📎 這個工具回了 {len(files)} 個檔，但這裡不能收檔；檔案在網頁上看：到網頁對話（/web）再叫一次同一個指令。"]
    import shutil
    folder = tempfile.mkdtemp(prefix="synox-send-")
    sent, problems = 0, []
    try:
        for f in files:
            sub = tempfile.mkdtemp(dir=folder)              # 每個檔一個資料夾：同名（大小寫）也不會互蓋
            path = os.path.join(sub, f.name)
            with open(path, "wb") as fh:
                fh.write(f.data)
            out: Any = None
            try:
                if f.kind == PHOTO and callable(getattr(api, "send_photo", None)):
                    out = api.send_photo(chat_id, path, caption=f.caption)
                if not (out or {}).get("ok"):
                    out = api.send_document(chat_id, path, caption=f.caption)
            except Exception:
                logging.exception("[OUTFILES] sending a file failed")
                out = {"ok": False}
            if (out or {}).get("ok"):
                sent += 1
            else:
                problems.append(f"「{f.name}」沒送出去（通道拒收或連線失敗）。")
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    return sent, problems


def handle(api, chat_id, user, out_dir: str, spec: Any, *, tool: str = "") -> List[str]:
    """finish 用：收、檢查、送。回要跟人說的話（沒有＝[]）。log 只記個數與原因代碼。"""
    files, problems, codes = collect(out_dir, spec)
    sent, more = deliver(api, chat_id, user, files)
    problems += more
    if codes or more:
        logging.info("[OUTFILES] %s: %d sent, %d refused (%s)", tool or "tool", sent, len(codes) + len(more),
                     ",".join(sorted(set(codes))) or "channel")
    return problems


def split(envelope: Any) -> Tuple[Any, Any]:
    """結果信封 → (拿掉 files 的信封, files)。files 永遠不進給人看的字、不進給 AI 的結果（裡面可能有本機路徑）。"""
    if isinstance(envelope, dict) and FIELD in envelope:
        return {k: v for k, v in envelope.items() if k != FIELD}, envelope[FIELD]
    return envelope, None


__all__ = ["CAPTION_MAX", "DOCUMENT", "FIELD", "MAX_FILES", "MAX_FILE_BYTES", "MAX_TOTAL_BYTES", "NAME_MAX", "OUT_DIR",
           "OUT_ENV", "OutFile", "PHOTO", "Refused", "SUPPORTED_CHANNELS", "TYPES", "check_bytes", "clean_caption",
           "collect", "content_problem", "deliver", "field_problems", "handle", "name_problem", "new_dir", "purge",
           "remove", "root", "split", "wants_files"]
