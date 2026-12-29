"""
啟動時自檢（docs/adr/0080）：每次開 SYNOX，對「發佈時簽好的檔案清單」比對程式檔有沒有被偷偷改過。

一句話：發版時 `scripts/release.py sign` 用**發佈鑰匙**（跟 Update.bat 驗新版的同一把，公鑰寫在
`update/signing.RELEASE_PUBLIC_KEYS`）多簽一份 `setup/signed-files.json`（每個程式檔的 sha256），放進發佈 ZIP；
`synox run` 一開頭（還沒載入工具、AI、網頁之前）重算一次、對清單。

- 清單：`{"kind": "synox-signed-files", "format": 1, "version", "files": {"src/synox/app.py": "<sha256>", …}}`，
  範圍＝`setup/files.txt` 列的每一個檔（ADR 0062：發佈帶的程式檔；不含 config.json、data/、packs/、.venv、runtime/、tools/）。
  `setup/signed-files.json.sig`＝對清單**原本的位元組**的 Ed25519 簽章（base64 一行），跟 release.json.sig 同一個格式。
- 比對：每個列出的檔重算 sha256（改了／少了）；`src/`、`vendor/` 底下多出來的程式檔（.py、.pth、.dll…）；
  `__pycache__` 裡「不檢查原始碼」的 .pyc（unchecked-hash：Python 會直接跑它、不看 .py）。
- 結果（`Report.state`）：
  | 狀態 | 什麼時候 | 怎麼辦 |
  |---|---|---|
  | ok | 清單簽章對、版本對、每個檔都一樣 | 照常開；記下「這一版有清單」（data/selfcheck.json） |
  | modified／bad_signature／list_gone／check_failed | 有檔被改、清單被改、這一版明明有清單卻不見了、對檔時出錯 | **紅燈：`synox run` 不開**（結束碼 EXIT_CODE）；登入時常駐、開機服務都不准開 |
  | unsigned／stale | 沒有清單（安裝程式裝的、舊版、沒簽的 ZIP）、清單是別的版本的 | 黃燈：照常開，說一次「這一份沒辦法自檢」 |
  | dev | 從 git clone 跑（有 .git、沒有清單） | 只記 log：開發者自己改檔是常態 |
- **擋不住的**（ADR 0080 第 4 節，不要寫成萬無一失）：能用你的帳號改檔的程式，也能改這支自檢、改公鑰、改 data/selfcheck.json；
  `.venv` 裡的套件、時間戳記對得上的 .pyc、退回到舊的簽過的版本都不在這裡擋。真正獨立的驗法是第 5 節的「外部對帳」：
  用 Windows 內建的 PowerShell 對 GitHub 發佈頁的 release.json（`signed_files.sha256`）。

這個模組只用標準函式庫＋`cryptography`（經 update/signing），import 時不碰其他 SYNOX 模組，所以可以在啟動最前面跑。
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Tuple

LIST_REL = "setup/signed-files.json"
SIG_REL = LIST_REL + ".sig"
FILES_REL = "setup/files.txt"
KIND = "synox-signed-files"
FORMAT = 1
SEEN_FILE = "selfcheck.json"                 # data/selfcheck.json：哪一版看過有效的清單（ADR 0044：datastore.core.SELFCHECK）
EXIT_CODE = 3                                # `synox run` 因為紅燈不開：監工看到這個碼就不重開（supervise.py）
CODE_DIRS = ("src", "vendor")                # Python 會從這裡 import：多出來的程式檔算紅燈
CODE_EXT = frozenset((".py", ".pyw", ".pyc", ".pyo", ".pyd", ".pth", ".dll", ".so", ".exe", ".bat", ".cmd",
                      ".ps1", ".psm1", ".vbs", ".js"))

OK, DEV, UNSIGNED, STALE = "ok", "dev", "unsigned", "stale"
MODIFIED, BAD_SIGNATURE, LIST_GONE, CHECK_FAILED = "modified", "bad_signature", "list_gone", "check_failed"
NO_LAYOUT = "no_layout"                      # 不是原始碼版面（pip 裝進 site-packages）：沒有東西可以對
RED = frozenset((MODIFIED, BAD_SIGNATURE, LIST_GONE, CHECK_FAILED))
YELLOW = frozenset((UNSIGNED, STALE))

TEXT = {
    OK: "✅ 程式檔自檢：{n} 個檔都跟 {v} 發佈時簽好的清單一樣",
    DEV: "ℹ️ 程式檔自檢：從原始碼（git clone）跑，沒有簽好的清單，不檢查（開發者自己改檔是常態）",
    UNSIGNED: "⚠️ 程式檔自檢：這一份 SYNOX 沒有簽好的檔案清單（安裝程式裝的、舊版或沒簽的 ZIP），沒辦法檢查有沒有被改過。"
              "下次用 Update.bat 更新到有簽章的版本就會有",
    STALE: "⚠️ 程式檔自檢：簽好的清單是 {lv} 的、裝著的是 {v}，對不起來，這次沒有檢查",
    NO_LAYOUT: "ℹ️ 程式檔自檢：這份 SYNOX 不是發佈的資料夾版面，不檢查",
    MODIFIED: "❌ 程式檔自檢：SYNOX 的程式檔跟 {v} 發佈時簽好的清單不一樣，為了安全這次不開",
    BAD_SIGNATURE: "❌ 程式檔自檢：簽好的檔案清單（setup/signed-files.json）簽章對不上＝清單被動過，為了安全這次不開",
    LIST_GONE: "❌ 程式檔自檢：這一版（{v}）之前有簽好的檔案清單，現在不見了，為了安全這次不開",
    CHECK_FAILED: "❌ 程式檔自檢：對檔的時候出錯（{why}），沒辦法確定沒被改過，為了安全這次不開",
    "fix": ("怎麼辦：\n"
            "  1. 不是你改的＝可能有程式動過這台電腦上的 SYNOX：先不要用，跑防毒，必要時換密碼。\n"
            "  2. 修好：到 GitHub 發佈頁下載同一版（或更新的）SYNOX-<版本>.zip，解壓到**新的資料夾**、雙擊 Setup.bat，"
            "再把舊資料夾的 config.json、data\\、packs\\ 搬過去（docs/selfcheck.md「修好」）。\n"
            "  3. 想自己對一次（不靠 SYNOX 的程式）：docs/selfcheck.md「外部對帳」。"),
    "refuse": "程式檔自檢是紅燈（synox selfcheck 看是哪些檔），先修好才能開這個開關。",
}
KINDS_TEXT = {"changed": "改過", "missing": "少了", "extra": "多出來的程式檔", "unchecked_pyc": "不檢查原始碼的 .pyc"}


class ListError(ValueError):
    pass


@dataclass
class Report:
    state: str
    version: str = ""                        # 裝著的 SYNOX 版本（__version__）
    list_version: str = ""                   # 清單上寫的版本
    files: int = 0                           # 清單有幾個檔
    changed: List[str] = field(default_factory=list)
    missing: List[str] = field(default_factory=list)
    extra: List[str] = field(default_factory=list)
    unchecked_pyc: List[str] = field(default_factory=list)
    list_sha256: str = ""                    # 清單本身的 sha256＝外部對帳用的「總指紋」
    why: str = ""

    @property
    def red(self) -> bool:
        return self.state in RED

    @property
    def yellow(self) -> bool:
        return self.state in YELLOW

    def headline(self) -> str:
        return TEXT[self.state].format(n=self.files, v=self.version or "?", lv=self.list_version or "?",
                                       why=self.why or "?")

    def lines(self, limit: int = 20) -> List[str]:
        out = [self.headline()]
        for kind in ("changed", "missing", "extra", "unchecked_pyc"):
            items = getattr(self, kind)
            if items:
                shown = "、".join(items[:limit]) + (f"…（共 {len(items)} 個）" if len(items) > limit else "")
                out.append(f"  • {KINDS_TEXT[kind]}：{shown}")
        if self.list_sha256:
            out.append(f"  總指紋（清單的 sha256，跟發佈頁 release.json 的 signed_files.sha256 對）：{self.list_sha256}")
        return out

    def as_dict(self) -> dict:
        return {"state": self.state, "red": self.red, "version": self.version, "list_version": self.list_version,
                "files": self.files, "changed": self.changed, "missing": self.missing, "extra": self.extra,
                "unchecked_pyc": self.unchecked_pyc, "list_sha256": self.list_sha256, "why": self.why}


# ── 清單：發版時做（scripts/release.py sign）、啟動時讀 ─────────────────────

def build_list(entries: Iterable[Tuple[str, bytes]], version: str) -> bytes:
    """[(相對路徑, 檔案內容)] → 清單的位元組（固定格式：排序、縮排 1、結尾換行；簽的就是這串）。"""
    files = {}
    for rel, blob in entries:
        rel = _clean_rel(rel)
        files[rel] = hashlib.sha256(blob).hexdigest()
    doc = {"kind": KIND, "format": FORMAT, "version": str(version), "files": dict(sorted(files.items()))}
    return (json.dumps(doc, ensure_ascii=False, indent=1) + "\n").encode("utf-8")


def parse_list(blob: bytes) -> dict:
    """清單的位元組 → dict；格式不對丟 ListError（簽章驗過之後才會叫，但還是不信任路徑）。"""
    try:
        doc = json.loads(blob.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise ListError("清單看不懂")
    if not isinstance(doc, dict) or doc.get("kind") != KIND or not isinstance(doc.get("version"), str):
        raise ListError("不是 SYNOX 的檔案清單")
    if doc.get("format") != FORMAT:
        raise ListError(f"清單格式 {doc.get('format')!r} 這一版看不懂")
    files = doc.get("files")
    if not isinstance(files, dict) or not files:
        raise ListError("清單沒有檔案")
    for rel, sha in files.items():
        _clean_rel(rel)
        if not (isinstance(sha, str) and len(sha) == 64 and all(c in "0123456789abcdef" for c in sha)):
            raise ListError(f"{rel} 的 sha256 格式不對")
    return doc


def _clean_rel(rel) -> str:
    """只收 SYNOX 資料夾裡面的相對路徑（/ 分隔、不能有 ..、不能是絕對路徑或磁碟機）。"""
    if not isinstance(rel, str) or not rel or "\\" in rel or rel.startswith("/") or ":" in rel:
        raise ListError(f"清單裡有不能用的路徑：{rel!r}")
    parts = rel.split("/")
    if any(p in ("", ".", "..") for p in parts):
        raise ListError(f"清單裡有不能用的路徑：{rel!r}")
    return rel


def listed_in_files_txt(text: str) -> List[str]:
    """setup/files.txt 的內容 → 檔名清單（跳過 # 註解與空行）。"""
    return [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]


# ── 啟動時：對檔 ──────────────────────────────────────────────────────

def program_root(package_file: Optional[str] = None) -> Optional[str]:
    """SYNOX 程式資料夾（<root>/src/synox/selfcheck.py → <root>）；不是原始碼版面＝None。
    故意不看 SYNOX_HOME：那只搬資料的位置，程式檔永遠在 src/ 的上一層。"""
    package = os.path.dirname(os.path.abspath(package_file or __file__))
    src = os.path.dirname(package)
    if os.path.basename(package) == "synox" and os.path.basename(src).lower() == "src":
        return os.path.dirname(src)
    return None


def _sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _unchecked_pyc(path: str) -> bool:
    """__pycache__ 的 .pyc 是不是 unchecked-hash（PEP 552：flags 的 bit 0＝以雜湊為準、bit 1＝要對原始碼）。
    那種 .pyc Python 直接跑、不看 .py——等於繞過上面對 .py 的比對。讀不到當作是（不能說它沒問題）。"""
    try:
        with open(path, "rb") as f:
            head = f.read(16)
    except OSError:
        return True
    if len(head) < 8:
        return False                         # 壞掉的 .pyc：Python 會重新編譯，不會跑它
    flags = int.from_bytes(head[4:8], "little")
    return bool(flags & 0b01) and not flags & 0b10


def _scan_code(root: str, listed: set) -> Tuple[List[str], List[str]]:
    """src/、vendor/ 底下：(清單上沒有的程式檔, 不檢查原始碼的 .pyc)。"""
    extra, unchecked = [], []
    for top in CODE_DIRS:
        base = os.path.join(root, top)
        if not os.path.isdir(base):
            continue
        for folder, dirs, files in os.walk(base):
            dirs[:] = [d for d in dirs if not d.endswith(".egg-info")]      # pip install -e 留的資料夾
            in_cache = os.path.basename(folder) == "__pycache__"
            for name in files:
                rel = os.path.relpath(os.path.join(folder, name), root).replace(os.sep, "/")
                ext = os.path.splitext(name)[1].lower()
                if in_cache:
                    if ext == ".pyc" and _unchecked_pyc(os.path.join(folder, name)):
                        unchecked.append(rel)
                    continue
                if ext in CODE_EXT and rel not in listed:
                    extra.append(rel)
    return sorted(extra), sorted(unchecked)


def _is_dev(root: str) -> bool:
    return os.path.exists(os.path.join(root, ".git"))


def check(root: Optional[str] = None, data_dir: Optional[str] = None, *, keys: Optional[Sequence[str]] = None,
          version: Optional[str] = None) -> Report:
    """對一次。keys＝None 用程式內建的發佈公鑰（測試才傳拋棄式的）；version＝None 用 synox.__version__。
    不寫任何檔（記「看過有效清單」是 remember() 的事）。"""
    if version is None:
        from synox import __version__ as version
    root = root if root is not None else program_root()
    if root is None:
        return Report(NO_LAYOUT, version=version)
    list_path, sig_path = os.path.join(root, *LIST_REL.split("/")), os.path.join(root, *SIG_REL.split("/"))
    seen = read_seen(data_dir) if data_dir else {}
    had_list = seen.get("version") == version

    if not os.path.exists(list_path) and not os.path.exists(sig_path):
        if had_list:
            return Report(LIST_GONE, version=version)
        return Report(DEV if _is_dev(root) else UNSIGNED, version=version)
    try:
        with open(list_path, "rb") as f:
            blob = f.read()
        with open(sig_path, "rb") as f:
            sig = f.read()
    except OSError:                          # 只剩一半（清單或簽章少一個）＝清單被動過
        return Report(BAD_SIGNATURE, version=version)
    from synox.update import signing
    if not signing.verify(blob, sig, keys):
        return Report(BAD_SIGNATURE, version=version, list_sha256=hashlib.sha256(blob).hexdigest())
    try:
        doc = parse_list(blob)
    except ListError as e:
        return Report(BAD_SIGNATURE, version=version, why=str(e))
    report = Report(OK, version=version, list_version=doc["version"], files=len(doc["files"]),
                    list_sha256=hashlib.sha256(blob).hexdigest())
    if doc["version"] != version:
        report.state = LIST_GONE if had_list else STALE
        return report
    try:
        for rel, want in doc["files"].items():
            path = os.path.join(root, *rel.split("/"))
            if not os.path.isfile(path):
                report.missing.append(rel)
            elif _sha256(path) != want:
                report.changed.append(rel)
        report.extra, report.unchecked_pyc = _scan_code(root, set(doc["files"]))
    except OSError as e:
        report.state, report.why = CHECK_FAILED, type(e).__name__
        return report
    if report.changed or report.missing or report.extra or report.unchecked_pyc:
        report.state = MODIFIED
    return report


# ── data/selfcheck.json：這一版看過有效的清單（ADR 0044 版本 1）──────────────

def seen_path(data_dir: str) -> str:
    return os.path.join(data_dir, SEEN_FILE)


def read_seen(data_dir: str) -> dict:
    """讀不到、看不懂、比這版新＝{}（只是少了「清單不見了」那一道，不會讓沒問題的變紅燈）。"""
    try:
        with open(seen_path(data_dir), "rb") as f:
            data = json.loads(f.read().decode("utf-8"))
        from synox.datastore import core
        data = core.SELFCHECK.upgrade_data(data, SEEN_FILE)
    except Exception:                        # noqa: BLE001
        return {}
    return data if isinstance(data, dict) else {}


def remember(data_dir: str, report: Report, *, clock: Callable[[], float] = time.time) -> None:
    """綠燈之後記下「這一版有清單」（只在內容變了才寫）。黃燈也記「說過了」（同一版只說一次）。"""
    if not data_dir:
        return
    old = read_seen(data_dir)
    new = dict(old)
    if report.state == OK:
        new.update(version=report.version, list_sha256=report.list_sha256)
    elif report.state in YELLOW:
        new["told"] = f"{report.state}:{report.version}"
    else:
        return
    if new == old:
        return
    from synox.datastore import core
    from synox.datastore.versioned import atomic_write_bytes
    new["at"] = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(clock()))
    data = core.SELFCHECK.upgrade_data({**new, core.SELFCHECK.version_key: core.SELFCHECK.current}, SEEN_FILE)
    try:
        os.makedirs(data_dir, exist_ok=True)
        atomic_write_bytes(seen_path(data_dir), (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    except OSError as e:
        logging.warning("[SELFCHECK] data/%s not saved: %s", SEEN_FILE, type(e).__name__)


def should_tell(data_dir: str, report: Report) -> bool:
    """黃燈同一版只通知一次。"""
    return report.yellow and read_seen(data_dir).get("told") != f"{report.state}:{report.version}"


# ── 接在 SYNOX 的各個地方 ───────────────────────────────────────────────

def _audit(data_dir: str, report: Report) -> None:
    try:
        from synox.guard.audit import FILE, Audit
        Audit(os.path.join(data_dir, FILE)).write("selfcheck", origin="system", ok=not report.red, code=report.state,
                                                  changed=len(report.changed), missing=len(report.missing),
                                                  extra=len(report.extra) + len(report.unchecked_pyc))
    except Exception:                        # noqa: BLE001 — 紀錄失敗不改變結果
        logging.warning("[SELFCHECK] audit write failed", exc_info=True)


def gate_at_start(data_dir: str, *, out: Callable[[str], None] = print, root: Optional[str] = None,
                  keys: Optional[Sequence[str]] = None, version: Optional[str] = None) -> Tuple[Optional[int], Report]:
    """`synox run` 最前面叫：(結束碼或 None, 報告)。紅燈＝印原因、寫安全紀錄、回 EXIT_CODE（呼叫的人不要開）。
    對檔本身丟了沒料到的例外：有清單＝紅燈（check_failed），沒有清單＝照常開。"""
    try:
        report = check(root, data_dir, keys=keys, version=version)
    except Exception as e:                   # noqa: BLE001
        logging.exception("[SELFCHECK] check crashed")
        r = root if root is not None else program_root()
        has_list = bool(r) and os.path.exists(os.path.join(r, *LIST_REL.split("/")))
        report = Report(CHECK_FAILED if has_list else UNSIGNED, why=type(e).__name__)
    if report.red:
        for line in report.lines():
            out(line)
        out(TEXT["fix"])
        _audit(data_dir, report)
        logging.error("[SELFCHECK] %s: changed=%d missing=%d extra=%d pyc=%d", report.state, len(report.changed),
                      len(report.missing), len(report.extra), len(report.unchecked_pyc))
        return EXIT_CODE, report
    if report.state == OK:
        logging.info("[SELFCHECK] ok: %d files match %s", report.files, report.version)
        remember(data_dir, report)
    elif report.yellow:
        out(report.headline())
        logging.warning("[SELFCHECK] %s", report.state)
    else:
        logging.info("[SELFCHECK] %s", report.state)
    return None, report


def announce(app, data_dir: str, report: Report) -> None:
    """SYNOX 開起來之後：黃燈（不是開發版）通知擁有者一次（安全警告，一定進網頁通知中心）。"""
    if report is None or not should_tell(data_dir, report):
        return
    try:
        from synox import notify
        notify.owner(app, report.headline() + "（docs/selfcheck.md）", kind="safety", level="warn")
        remember(data_dir, report)
    except Exception:                        # noqa: BLE001 — 通知失敗不擋啟動
        logging.exception("[SELFCHECK] could not announce")


def refuse_reason(data_dir: str, *, root: Optional[str] = None, keys: Optional[Sequence[str]] = None,
                  version: Optional[str] = None) -> Optional[str]:
    """登入時常駐（autostart on）與開機服務（service install）之前：紅燈＝回一句原因（呼叫的人丟 Refused）。"""
    try:
        report = check(root, data_dir, keys=keys, version=version)
    except Exception as e:                   # noqa: BLE001 — 對不了就不能說沒被改
        return TEXT["refuse"] + f"（{type(e).__name__}）"
    if report.red:
        return report.headline() + "\n" + TEXT["refuse"]
    return None


def doctor_line(data_dir: str, *, root: Optional[str] = None) -> Tuple[List[str], int]:
    """synox doctor 的一段：(行, 算幾個問題)。"""
    try:
        report = check(root, data_dir)
    except Exception as e:                   # noqa: BLE001
        return [f"• 程式檔自檢：❌ 對不了（{type(e).__name__}）"], 1
    lines = report.lines(limit=6)
    lines[0] = "• " + lines[0]
    return lines, 1 if report.red else 0


__all__ = ["BAD_SIGNATURE", "CHECK_FAILED", "CODE_DIRS", "CODE_EXT", "DEV", "EXIT_CODE", "FILES_REL", "KIND",
           "LIST_GONE", "LIST_REL", "ListError", "MODIFIED", "NO_LAYOUT", "OK", "RED", "Report", "SEEN_FILE", "SIG_REL",
           "STALE", "TEXT", "UNSIGNED", "YELLOW", "announce", "build_list", "check", "doctor_line", "gate_at_start",
           "listed_in_files_txt", "parse_list", "program_root", "read_seen", "refuse_reason", "remember",
           "should_tell"]
