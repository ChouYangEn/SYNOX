"""
連接的本機服務（ADR 0039「本機專案直接接」＋ADR 0067「本機服務接頭」第一階段 S1）：不打包、不複製，把這台電腦上
已經有的命令列程式接進 SYNOX。宣告（pack.json＋SKILL.md＋選用的啟動檔）放在服務自己的資料夾裡；SYNOX 只鎖那個宣告資料夾。

    find_packs(folder)                    給的資料夾裡找宣告資料夾（照 0039 §2 的順序）
    path_problem(folder, …)               路徑規則（UNC、網路磁碟機、捷徑、SYNOX 自己的資料夾、太長、控制字元）
    tighten_problems(m)                   0067 的收緊表（只收 kind=cli、access owner、surfaces ["dm"]、publisher 必填…）
    binding_of(m, root)                   綁定：解析後的直譯器與外部程式、宣告資料夾與來源資料夾的真實路徑
    stage_link(folder, …)                 第 1、2 關＋收緊＋綁定 → 報告（不寫任何檔）
    confirm_link(folder, …)               在這台電腦上確認：寫鎖（linked＋link）、存核准當時的 pack.json、加進 packs.dirs
    changed_report(name, …)               狀態 changed：改了哪些檔、pack.json 改了什麼（紅字）、綁定改了什麼
    reapprove(name, …)                    重新核准（寫入權退回關）
    unlink(name, …)                       取消連接（不碰服務的任何檔）
    links(data_dir, …)                    每個連接的服務的狀態
    set_writer(data_dir, name, on, …)     寫入權開關（預設關；只在這台電腦）
    writer_on(data_dir, name)             policy.decide 問的：寫入權現在開著嗎（每次讀鎖，不靠記憶體）
    set_output_alive(data_dir, name, on, …)  「舊程式有在印東西就算活著」開關（預設關；只在這台電腦；**暫定**，擁有者 2026-12-29）
    output_alive_on(data_dir, name)       長工作開始時問的：這個服務的輸出要不要當心跳（每次讀鎖）
    elevated()                            SYNOX 的程序是不是拿著系統管理員權杖（或在系統服務的工作階段）
    load_gate(app, config, m, …)          loader 載入前的關：提權、收緊、changed（宣告資料夾或綁定變了）

規則（每一條都有測試，tests/test_pack_link.py）：
- **只在這台電腦**：連接、重新核准、取消、開關寫入權只收 via="console"（這台電腦的終端機）或 "web-local"
  （網頁那條路先過 guard.web_api.is_local 才能用這個值）；聊天、手機入口、AI、排程、背景工作的來源一律拒。
- **先解鎖**：開著「危險的動作要先解鎖」時要先用手機驗證器驗過（Unlock）；宣告裡有 DANGER 指令的服務沒設定驗證器不能連接
  （設計稿 Q6 的建議）；開寫入權一定要驗過碼（有設定驗證器時）。
- **發行者**：每次連接與重新核准都要一字不差輸入 pack.json 的 publisher（不管信任層級）。
- **核准指紋**＝宣告資料夾的每個檔（packs.lock 的 files）＋綁定（link.binding）。任何一樣變了＝changed：不載入、
  已經載入的下一次呼叫不執行；只有在這台電腦重新核准才恢復。寫入權不在指紋裡，但重新核准之後退回關。
- **寫入權關著**（預設）：WRITE／DANGER 在 policy.decide 被擋（人打了回固定的一句、AI 的工具清單沒有、排程不跑）。
- **DANGER 預設不排程**：pack.json 的 callers 沒有明寫 "schedule" 的 DANGER 指令，排程（建立與到點）一律拒。
- **提權不載入**：SYNOX 拿著系統管理員權杖或在系統服務的工作階段跑 → blocked-elevated、doctor 與安全紀錄說原因。
- 每一次連接、重新核准、取消、開關寫入權、被擋都記進 data/security_audit.jsonl（沒有自由文字、沒有路徑）。
- 資料：packs.lock 那一筆的 linked／link（2 版，synox/datastore/core.py 的遷移步驟）；data/links/<名字>/pack.json 是核准當時的宣告。
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import stat
import sys
import threading
import time
from dataclasses import dataclass
from typing import Callable, Dict, Iterable, List, Optional, Tuple

from synox.packs import lock as pack_lock

LINKS_DIR = "links"
SNAPSHOT = "pack.json"
MAX_PATH = 1024
MAX_TIMEOUT_S = 600                  # 設計稿 4.6：連接的服務宣告的逾時上限（要更久＝服務自己的背景工作＋查狀態的 READ 指令）
HERE = ("console", "web-local")      # 「這台電腦」的兩條路
NOT_HERE_KINDS = ("telegram", "discord", "remote", "ai", "schedule", "system")
OK, CHANGED, MISSING, INVALID, ELEVATED = "ok", "changed", "missing", "invalid", "blocked-elevated"
STATUS_TEXT = {OK: "✅ 核准有效", CHANGED: "⚠️ 改過了，要重新核准", MISSING: "❓ 資料夾不見了",
               INVALID: "❌ 宣告不合", ELEVATED: "⛔ SYNOX 以系統管理員身分在跑，不載入"}
WRITER_TEXT = {True: "開（可以寫）", False: "關（只能讀）"}
OUTPUT_ALIVE_TEXT = {True: "開（有在印東西就算活著）", False: "關（只看進度事件）"}

TEXT = {
    "not_here": "這件事只能在這台電腦上做（終端機的 python -m synox link／links，或這台電腦上的網頁）。",
    "writer_off": "🔒 這個連接的服務現在只能讀：寫入權還沒開給 SYNOX。要開，在這台電腦上打開 SYNOX 網頁"
                  "「設定 → 功能與安裝 → 🔗 接本機服務」按「打開寫入權」，或跑 python -m synox links writer {name} on。",
    "danger_schedule": "🔒 這是連接的服務的危險指令，不能排程或自動跑（pack.json 的 callers 沒有明寫 schedule）。",
    "changed": "⚠️ {title} 是連接的本機服務，它的宣告或要跑的程式跟核准時不一樣了，為了安全這次不執行；已經通知擁有者。"
               "要在這台電腦上重新核准（SYNOX 網頁「設定 → 功能與安裝 → 🔗 接本機服務」，"
               "或 python -m synox links reapprove {name}）。",
    "notice": "🔗「{title}」（{name}）連接的本機服務改過了，先不載入：\n{listing}\n"
              "看改了什麼、重新核准：在這台電腦上打開 SYNOX 網頁「設定 → 功能與安裝 → 🔗 接本機服務」，"
              "或跑 python -m synox links show {name}、python -m synox links reapprove {name}。",
    "elevated": "SYNOX 現在以系統管理員身分（或系統服務）在跑：連接的本機服務沒掃、沒鎖，會繼承整台電腦的權限，"
                "所以不載入。用一般權限重新開 SYNOX 就會載入。",
    "unreadable": "讀不到手機驗證器的設定（保管箱打不開或資料讀不出來）：為了安全先不做。",
    "need_enroll": "宣告裡有危險的指令（DANGER）：要先設定手機驗證器才能連接或開寫入權"
                   "（python -m synox stepup setup，或網頁「設定 → 安全」）。",
    "need_unlock": "要先用手機驗證器解鎖（輸入 App 上的 6 位數）。",
}


class LinkError(ValueError):
    """連接被拒、做不了。訊息是給人看的一句話。"""


@dataclass
class Unlock:
    """手機驗證器的狀態（呼叫的人——終端機或網頁——算好、驗過碼再交進來）。"""
    readable: bool = True          # 保管箱打得開、驗證器的資料讀得出來
    enrolled: bool = False         # 擁有者設定了手機驗證器
    protects: bool = False         # 開著「危險的動作要先解鎖」
    unlocked: bool = False         # 這一次已經驗過碼


# ── 這台電腦、解鎖、安全紀錄 ──────────────────────────────────────────────

def here_problem(via: str) -> str:
    """""＝可以（這台電腦的終端機或本機網頁，而且現在的來源不是聊天／手機入口／AI／排程／背景工作）；否則一句話。"""
    from synox.guard import origin as guard_origin
    if via not in HERE:
        return TEXT["not_here"]
    if guard_origin.current().kind in NOT_HERE_KINDS:
        return TEXT["not_here"]
    return ""


def _require_here(via: str) -> None:
    problem = here_problem(via)
    if problem:
        raise LinkError(problem)


def unlock_problem(u: Optional[Unlock], *, has_danger: bool = False, writer: bool = False) -> str:
    """""＝可以。has_danger：宣告裡有 DANGER 指令（沒設定驗證器不能做）；writer：要開寫入權（有設定驗證器就一定要驗過碼）。"""
    u = u if u is not None else Unlock(readable=False)
    if not u.readable:
        return TEXT["unreadable"]
    if has_danger and not u.enrolled:
        return TEXT["need_enroll"]
    if u.enrolled and (u.protects or writer) and not u.unlocked:
        return TEXT["need_unlock"]
    return ""


def needs_code(u: Optional[Unlock], *, has_danger: bool = False, writer: bool = False) -> bool:
    """終端機要不要問 6 位數（驗過再把 unlocked 設成 True）。"""
    return bool(u is not None and u.readable and u.enrolled and (u.protects or writer) and not u.unlocked)


def _who(value) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def audit(data_dir: str, event: str, *, by=0, via: str = "", target: str = "", ok: bool = True, code: str = "") -> None:
    """安全紀錄（data/security_audit.jsonl）：只有識別字，沒有路徑、沒有自由文字。"""
    from synox.guard.audit import FILE, Audit
    try:
        Audit(os.path.join(data_dir, FILE)).write(event, by=_who(by), origin=via, target=target, ok=ok, code=code)
    except Exception:
        logging.exception("[LINK] audit %s failed", event)


def _now(now: Optional[float] = None) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(now))


# ── 提權（ADR 0067 決定 5） ───────────────────────────────────────────

def _probe_elevated() -> str:
    """""＝一般權限；否則原因代碼（admin｜service｜root｜unknown）。只問作業系統，不開任何東西。
    判斷只有一份：`osident.elevated_reason`（收件夾、登入時常駐共用；取最嚴，查不出來＝unknown）。"""
    from synox import osident
    return osident.elevated_reason()


_probe: Callable[[], str] = _probe_elevated        # 測試換成假的


def elevated() -> str:
    """""＝一般權限；否則原因代碼。查不出來當作提權（fail closed）。"""
    try:
        return str(_probe() or "")
    except Exception:
        return "unknown"


# ── 找宣告資料夾、路徑規則 ────────────────────────────────────────────

def find_packs(folder: str) -> List[str]:
    """宣告資料夾（絕對路徑）。順序（前面的找到了就不看後面的；不往更深找）：
    1 <資料夾>/pack.json；2 <資料夾>/skills/*/pack.json（每個都算）；3 <資料夾>/synox-agent/；4 <資料夾>/synox-pack/。"""
    folder = os.path.abspath(str(folder))
    if os.path.isfile(os.path.join(folder, "pack.json")):
        return [folder]
    skills = os.path.join(folder, "skills")
    if os.path.isdir(skills):
        found = [os.path.join(skills, n) for n in sorted(os.listdir(skills))
                 if os.path.isfile(os.path.join(skills, n, "pack.json"))]
        if found:
            return found
    for sub in ("synox-agent", "synox-pack"):
        if os.path.isfile(os.path.join(folder, sub, "pack.json")):
            return [os.path.join(folder, sub)]
    return []


def _is_link(path: str) -> bool:
    """符號連結或連接點（Windows 的 junction）。"""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode):
        return True
    tag = getattr(st, "st_reparse_tag", 0)
    return bool(tag) and tag in (getattr(stat, "IO_REPARSE_TAG_SYMLINK", 0xA000000C),
                                 getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003))


def _link_on_path(path: str) -> str:
    """路徑上（從磁碟機根目錄到它自己）第一個是捷徑的那一段；沒有回 ""。"""
    path = os.path.abspath(path)
    parts = []
    head = path
    while True:
        parent, tail = os.path.split(head)
        if not tail:
            break
        parts.append(head)
        if parent == head:
            break
        head = parent
    for p in reversed(parts):
        if _is_link(p):
            return p
    return ""


def _links_inside(folder: str) -> List[str]:
    """宣告資料夾裡的捷徑（相對路徑）；os.walk 不跟進去。"""
    out = []
    for base, dirs, files in os.walk(folder, followlinks=False):
        for name in list(dirs) + list(files):
            full = os.path.join(base, name)
            if _is_link(full):
                out.append(os.path.relpath(full, folder).replace("\\", "/"))
        dirs[:] = [d for d in dirs if not _is_link(os.path.join(base, d))]
    return sorted(out)


def _network_drive(path: str) -> bool:
    if os.name != "nt":
        return False
    drive = os.path.splitdrive(os.path.abspath(path))[0]
    if not drive or not drive.endswith(":"):
        return False
    try:
        import ctypes
        return ctypes.windll.kernel32.GetDriveTypeW(drive + "\\") == 4      # DRIVE_REMOTE
    except Exception:
        return False


def _key(path: str) -> str:
    return os.path.normcase(os.path.abspath(path))


def _inside_or_same(path: str, base: str) -> bool:
    if not base:
        return False
    a, b = _key(path), _key(base)
    try:
        return a == b or os.path.commonpath([a, b]) == b
    except ValueError:                       # 不同磁碟機
        return False


def text_problem(text) -> str:
    """路徑字串本身（網頁那條路先在這裡擋）：""＝可以。"""
    if not isinstance(text, str) or not text.strip():
        return "要給一個資料夾的完整路徑"
    if len(text) > MAX_PATH:
        return f"路徑太長（最多 {MAX_PATH} 字）"
    if any(ord(c) < 32 or ord(c) == 127 for c in text):
        return "路徑裡有控制字元"
    return ""


def path_problem(folder, *, synox_root: str = "", data_dir: str = "", inside: bool = True) -> str:
    """""＝可以；否則一句原因（0039 §2）。inside=True 另外查資料夾裡面有沒有捷徑（宣告資料夾要查）。"""
    from synox.packs.manifest import unc_like
    bad = text_problem(folder)
    if bad:
        return bad
    text = str(folder)
    if unc_like(text, strict=True) or text.replace("\\", "/").startswith("//"):
        return "不收網路路徑或裝置路徑（\\\\ 或 // 開頭）"
    if not os.path.isabs(text):
        return "要給完整路徑（例如 C:\\…\\我的服務）"
    if not os.path.exists(text):
        return "資料夾不存在"
    if not os.path.isdir(text):
        return "這不是資料夾"
    if _network_drive(text):
        return "不收網路磁碟機上的資料夾"
    if _link_on_path(text):
        return "路徑上有捷徑（符號連結或連接點）：請給真正的資料夾"
    for base, what in ((synox_root, "SYNOX 自己的資料夾"), (data_dir, "SYNOX 的 data 資料夾")):
        if base and (_inside_or_same(text, base) or _inside_or_same(base, text)):
            return f"不能接{what}（或包著它的資料夾）；要裝工具請用安裝頁"
    if inside:
        found = _links_inside(text)
        if found:
            return "資料夾裡有捷徑（符號連結或連接點）：" + "、".join(found[:5])
    return ""


# ── 0067 的收緊表 ────────────────────────────────────────────────────

def danger_commands(m) -> List[str]:
    from synox.packs.manifest import norm_effect
    return [c.get("name", "") for c in getattr(m, "commands", []) or [] if norm_effect(c.get("effect")) == "DANGER"]


def tighten_problems(m) -> List[str]:
    """連接的服務比裝進來的工具多守的規則（設計稿 4.2；第 1 關就查，載入時再查一次）。[]＝合格。"""
    out: List[str] = []
    if getattr(m, "kind", "") != "cli":
        out.append(f"連接的本機服務這一版只收 kind=cli（現在是 {getattr(m, 'kind', '')}）")
    if getattr(m, "access", "owner") != "owner":
        out.append("連接的服務 access 只能是 owner")
    if list(getattr(m, "surfaces", ["dm"]) or []) != ["dm"]:
        out.append('連接的服務 surfaces 只能是 ["dm"]（不進頻道）')
    if not str(getattr(m, "publisher", "") or "").strip():
        out.append("連接的服務一定要寫 publisher（連接與每次重新核准都要一字不差輸入）")
    runtime = getattr(m, "runtime", {}) or {}
    for key in ("python", "python_posix", "node"):
        if runtime.get(key) == "auto":
            out.append(f'連接的服務不准 runtime.{key}: "auto"（SYNOX 不替它建環境、裝套件；請用服務自己的環境）')
    if "container" in runtime:
        out.append("連接的服務不准 runtime.container（服務在這台電腦上原地跑）")
    if ((getattr(m, "web", {}) or {}).get("app")):
        out.append("連接的服務不准 web.app（不給手機入口）")
    cli = getattr(m, "cli", {}) or {}
    timeouts = [("cli.timeout", cli.get("timeout"))] + [(f"commands.{c.get('name')}.timeout", c.get("timeout"))
                                                       for c in getattr(m, "commands", []) or []]
    for where, value in timeouts:
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value > MAX_TIMEOUT_S:
            out.append(f"{where} 最多 {MAX_TIMEOUT_S} 秒（跑得久的寫入指令請宣告 \"events\": true 當長工作，"
                       f"或做成服務自己的背景工作＋一個查狀態的 READ 指令）")
    out += long_problems(m)
    return out


def long_problems(m) -> List[str]:
    """長工作（packs/link_jobs.py；ADR 0067「長工作」）多守的：只放在寫入類指令；
    有長工作的服務不能有叫 jobs／cancel_job 的指令（那兩個名字留給看狀態與取消）。欄位形狀在 manifest 第 1 關查。"""
    from synox.packs import link_jobs
    from synox.packs.manifest import norm_effect
    out: List[str] = []
    commands = [c for c in getattr(m, "commands", []) or [] if isinstance(c, dict)]
    for c in commands:
        name = c.get("name")
        if link_jobs.is_long(c) and norm_effect(c.get("effect")) not in ("WRITE", "DANGER"):
            out.append(f"commands.{name}：長工作（events: true）只能放在寫入類的指令（effect WRITE 或 DANGER）")
    if any(link_jobs.is_long(c) for c in commands):
        clash = [c.get("name") for c in commands if c.get("name") in link_jobs.RESERVED]
        if clash:
            out.append(f"有長工作的服務不能有叫 {'、'.join(clash)} 的指令（留給看長工作與取消）")
    return out


# ── 綁定（ADR 0067 決定 3） ───────────────────────────────────────────

def _real(path: str) -> str:
    return os.path.normcase(os.path.realpath(path))


def _where(path: str) -> str:
    return _real(path) if os.path.exists(path) else "missing:" + os.path.normcase(os.path.abspath(path))


def binding_of(m, root: Optional[str] = None) -> dict:
    """這一份宣告現在會跑什麼：{"folder", "root", "python"?, "programs": {樣板原文: 解析後}}。只查路徑，不執行。"""
    from synox.packs import envs
    from synox.packs import scan as pack_scan
    out: dict = {"folder": _real(m.folder), "root": _real(root or m.folder)}
    if pack_scan._uses_python(m):
        out["python"] = _where(envs.python_target(m)[0])
    programs = {}
    for token in pack_scan.external_programs(m):
        if token.startswith("-m "):            # 模組在 {python} 的環境裡：綁定的是那支直譯器
            continue
        resolved = pack_scan.resolve_program(token, m)
        programs[token] = _real(resolved) if os.path.isabs(resolved) and os.path.exists(resolved) else resolved
    out["programs"] = dict(sorted(programs.items()))
    return out


BINDING_WORDS = {"folder": "宣告資料夾", "root": "來源資料夾", "python": "{python} 直譯器"}


def binding_diff(expected: Optional[dict], actual: dict) -> List[str]:
    """兩份綁定差在哪（給人看的；含路徑，只用在這台電腦的終端機與通知）。expected 沒有＝舊版的核准。"""
    if not isinstance(expected, dict) or not expected:
        return ["核准時沒有記下要跑的程式（舊版的核准）：要重新核准一次"]
    out = []
    for key in ("folder", "root", "python"):
        if expected.get(key) != actual.get(key):
            out.append(f"{BINDING_WORDS[key]}：{expected.get(key) or '（沒有）'} → {actual.get(key) or '（沒有）'}")
    old_p, new_p = expected.get("programs") or {}, actual.get("programs") or {}
    for token in sorted(set(old_p) | set(new_p)):
        if old_p.get(token) != new_p.get(token):
            out.append(f"外部程式 {token}：{old_p.get(token) or '（沒有）'} → {new_p.get(token) or '（沒有）'}")
    return out


def binding_changes(record: Optional[dict], m) -> List[str]:
    """鎖裡的綁定跟現在解析的一樣嗎（每次呼叫前問）：[]＝一樣。"""
    link = (record or {}).get("link") if isinstance(record, dict) else None
    link = link if isinstance(link, dict) else {}
    try:
        actual = binding_of(m, link.get("root") or None)
    except Exception as e:                      # 算不出來就不能說它沒變
        return [f"檢查要跑的程式失敗：{type(e).__name__}"]
    return binding_diff(link.get("binding"), actual)


# ── 寫入權（ADR 0067 決定 4） ─────────────────────────────────────────

_CACHE: Dict[str, tuple] = {}
_CACHE_MU = threading.Lock()


def _lock_now(data_dir: str) -> dict:
    """packs.lock（照檔案的 mtime／大小／inode 快取；換了就重讀）。讀不了＝空的（寫入權當作關）。"""
    path = pack_lock.lock_path(data_dir)
    try:
        st = os.stat(path)
    except OSError:
        return {"packs": {}}
    sig = (st.st_mtime_ns, st.st_size, getattr(st, "st_ino", 0))
    with _CACHE_MU:
        hit = _CACHE.get(path)
        if hit is not None and hit[0] == sig:
            return hit[1]
    data = pack_lock.load(data_dir)
    with _CACHE_MU:
        _CACHE[path] = (sig, data)
    return data


def writer_on(data_dir: str, name: str) -> bool:
    """寫入權現在開著嗎（每次問都對一次檔案；關了馬上生效）。不是連接的、沒寫、寫壞了＝False。"""
    record = (_lock_now(data_dir).get("packs") or {}).get(name)
    if not pack_lock.is_linked(record):
        return False
    writer = record["link"].get("writer")
    return isinstance(writer, dict) and writer.get("on") is True


def writer_block(on: bool, by, via: str, now: Optional[float] = None) -> dict:
    return {"on": bool(on), "changed_at": _now(now), "changed_by": _who(by), "via": str(via)}


def output_alive_on(data_dir: str, name: str) -> bool:
    """「舊程式有在印東西就算活著」現在開著嗎（ADR 0067「舊程式的輸出當心跳（暫定）」；長工作開始時讀一次鎖）。
    不是連接的、沒寫、寫壞了＝False。開著只讓輸出動**閒置**計時，硬上限照舊（packs/link_jobs.py）。"""
    record = (_lock_now(data_dir).get("packs") or {}).get(name)
    if not pack_lock.is_linked(record):
        return False
    block = record["link"].get("output_alive")
    return isinstance(block, dict) and block.get("on") is True


# ── 報告、連接 ───────────────────────────────────────────────────────

def _no_signature():
    from synox.packs import signing
    return signing.SignatureResult(status=signing.NONE, reason="連接的本機服務沒有簽章", label=signing.LABELS[signing.NONE],
                                   text="連接的本機服務：沒有簽章，永遠不是官方。它是這台電腦上的程式，做什麼由你自己負責；"
                                        "SYNOX 只管得到它宣告的指令與寫入權。")


def taken_names(dirs: Iterable[str], exclude: str = "") -> Dict[str, str]:
    """其他工具已經用掉的名字與群組：{名字或群組: 資料夾}（exclude＝這一次要接的宣告資料夾）。"""
    from synox.packs.loader import discover
    from synox.packs.manifest import ManifestError, read
    out: Dict[str, str] = {}
    for folder in discover(tuple(dirs or ())):
        if exclude and _key(folder) == _key(exclude):
            continue
        try:
            m = read(folder)
        except (ManifestError, OSError):
            continue
        out.setdefault(m.name, folder)
        out.setdefault(m.group.split(".")[0], folder)
    return out


def _gates(folder: str):
    """第 1、2 關（admin.run_gates）＋收緊表。pack.json 壞了丟 LinkError。"""
    from synox.packs import admin
    try:
        m, report, hashes, problems = admin.run_gates(folder)
    except admin.PackAdminError as e:
        raise LinkError(str(e))
    return m, report, hashes, list(problems) + tighten_problems(m)


def _collision(m, taken: Optional[Dict[str, str]], data_dir: str, *, self_name: str = "") -> List[str]:
    out = []
    taken = taken or {}
    if m.name in taken:
        out.append(f"名字 {m.name} 已經被別的工具用了（{os.path.basename(taken[m.name])}）")
    group = m.group.split(".")[0]
    if group != m.name and group in taken:
        out.append(f"指令群組 {group} 已經被別的工具用了")
    if m.name != self_name and pack_lock.entry(data_dir, m.name) is not None:
        out.append(f"已經有叫 {m.name} 的工具或連接的服務（先移除或取消連接，或換一個名字）")
    return out


def stage_link(folder: str, data_dir: str, *, root: Optional[str] = None, config=None,
               taken: Optional[Dict[str, str]] = None, synox_root: str = "") -> dict:
    """跑第 1、2 關、收緊表、算綁定 → 報告（安裝報告同一個格式，多一塊 "link"）。不寫任何檔。"""
    from synox.packs import admin
    folder = os.path.abspath(folder)
    root = os.path.abspath(root or folder)
    for path in {root, folder}:
        bad = path_problem(path, synox_root=synox_root, data_dir=data_dir, inside=(path == folder))
        if bad:
            raise LinkError(bad)
    m, report, hashes, problems = _gates(folder)
    problems += _collision(m, taken, data_dir)
    summary = admin.summary_of(m, report, hashes, problems, signature=_no_signature(), config=config)
    summary["link"] = link_block_for_report(m, folder, root, hashes)
    summary["hashes"] = dict(hashes)
    return summary


def link_block_for_report(m, folder: str, root: str, hashes: Dict[str, str]) -> dict:
    from synox.packs.manifest import norm_effect
    binding = binding_of(m, root)
    commands = [{"name": c.get("name", ""), "effect": norm_effect(c.get("effect")) or "READ",
                 "confirm": c.get("confirm") is True, "ai": c.get("ai") is not False,
                 "schedule": "schedule" in (m.callers.get(c.get("name", "")) or [])}
                for c in m.commands]
    return {"source": folder, "root": root, "files": len(hashes), "binding": binding, "commands": commands,
            "danger": danger_commands(m), "writer": False}


def format_link(summary: dict) -> List[str]:
    """終端機的「🔗 連接本機服務」那一塊（放在報告最上面）。"""
    link = summary.get("link") or {}
    if not link:
        return []
    b = link.get("binding") or {}
    lines = ["🔗 連接本機服務（不複製檔案）",
             f"   宣告資料夾：{link.get('source')}",
             f"   SYNOX 只鎖這個資料夾裡的 {link.get('files')} 個檔。服務本體不在鎖裡：它被改了，SYNOX 不會發現。"]
    if b.get("python"):
        lines.append(f"   {{python}} → {b['python']}")
    for token, resolved in (b.get("programs") or {}).items():
        lines.append(f"   外部程式 {token} → {resolved}")
    for c in link.get("commands") or []:
        marks = [c["effect"]]
        if c.get("confirm"):
            marks.append("要按確認")
        if not c.get("ai"):
            marks.append("AI 用不到")
        if c["effect"] == "DANGER" and not c.get("schedule"):
            marks.append("不能排程")
        lines.append(f"   · {c['name']}：{'、'.join(marks)}")
    lines.append("   寫入權：連接之後是「關」（只能讀）；WRITE／DANGER 要等你在這台電腦上打開才能用。")
    if link.get("danger"):
        lines.append("   宣告裡有危險的指令：要先設定手機驗證器才能連接。")
    return lines


def _snapshot_dir(data_dir: str, name: str) -> str:
    return os.path.join(data_dir, LINKS_DIR, name)


def _save_snapshot(data_dir: str, m) -> None:
    folder = _snapshot_dir(data_dir, m.name)
    os.makedirs(folder, exist_ok=True)
    from synox.datastore.versioned import atomic_write_bytes
    with open(os.path.join(m.folder, "pack.json"), "rb") as f:
        atomic_write_bytes(os.path.join(folder, SNAPSHOT), f.read())


def _read_config(config_path: str) -> dict:
    if not config_path or not os.path.isfile(config_path):
        raise LinkError("找不到 config.json（先跑安裝精靈）")
    try:
        with open(config_path, "r", encoding="utf-8-sig") as f:
            raw = json.load(f)
    except (OSError, ValueError) as e:
        raise LinkError(f"config.json 讀不了（{type(e).__name__}），為了不弄壞它，先不改")
    if not isinstance(raw, dict):
        raise LinkError("config.json 最外層不是物件，先不改")
    return raw


def _dir_key(config_path: str, item: str) -> str:
    base = os.path.dirname(os.path.abspath(config_path))
    return _key(item if os.path.isabs(item) else os.path.join(base, item))


def _edit_dirs(config_path: str, folder: str, add: bool) -> bool:
    """config.json 的 packs.dirs 加上／拿掉 folder（其他欄位不動、原子寫入）。回有沒有改。"""
    from synox.wizard import logic
    raw = _read_config(config_path)
    packs = raw.get("packs")
    if not isinstance(packs, dict):
        packs = {}
    dirs = [d for d in (packs.get("dirs") or []) if isinstance(d, str)]
    want = _key(folder)
    have = [d for d in dirs if _dir_key(config_path, d) == want]
    if add and have:
        return False
    if not add and not have:
        return False
    packs = dict(packs)
    packs["dirs"] = dirs + [os.path.abspath(folder)] if add else [d for d in dirs if d not in have]
    raw["packs"] = packs
    logic.write_config(config_path, raw)
    return True


def confirm_link(folder: str, data_dir: str, config_path: str, *, approved_by, via: str, publisher: Optional[str],
                 root: Optional[str] = None, reviewed: Optional[Dict[str, str]] = None, trust: Optional[str] = None,
                 unlock: Optional[Unlock] = None, accept_warnings=None, config=None,
                 taken: Optional[Dict[str, str]] = None, synox_root: str = "", now: Optional[float] = None) -> dict:
    """在這台電腦上確認連接。順序固定；任何一步失敗就把前面的還原（不留半套）：
    寫鎖（linked＋link：綁定、寫入權關）→ 存核准當時的 pack.json（data/links/<名字>/）→ 宣告資料夾加進 config.json 的 packs.dirs。
    reviewed：人看報告時的 {檔: sha256}（看完之後被改過＝拒）。回 {"name", "folder", "record"}。"""
    from synox.packs import admin
    from synox.packs import tier as pack_tier
    from synox.packs.manifest import agent_trust_problem
    folder = os.path.abspath(folder)
    root = os.path.abspath(root or folder)
    target = ""
    try:
        _require_here(via)
        for path in {root, folder}:
            bad = path_problem(path, synox_root=synox_root, data_dir=data_dir, inside=(path == folder))
            if bad:
                raise LinkError(bad)
        m, report, hashes, problems = _gates(folder)
        target = m.name
        problems += _collision(m, taken, data_dir)
        if problems:
            raise LinkError("不連接（安全檢查沒過）：" + "；".join(problems[:12]))
        if reviewed is not None and dict(reviewed) != hashes:
            raise LinkError("宣告資料夾在你看報告之後被改過了，不連接（重新跑一次看新的報告）："
                            + "、".join(pack_lock.diff(dict(reviewed), hashes)[:10]))
        _publisher_check(m, publisher)
        refused = unlock_problem(unlock, has_danger=bool(danger_commands(m)))
        if refused:
            raise LinkError(refused)
        trust = pack_lock.check_trust(trust)
        refused = agent_trust_problem(m, trust, "none")
        if refused:
            raise LinkError("不連接：" + refused)
        try:
            accepted = admin.warnings_gate(m, "none", accept_warnings, "web" if via == "web-local" else "cli")
        except admin.PackAdminError as e:
            raise LinkError(str(e))
    except LinkError as e:
        audit(data_dir, "link_confirm", by=approved_by, via=via, target=target, ok=False, code="refused")
        raise LinkError(str(e))
    info = pack_tier.assess(m, report)
    fields = _tier_fields(info, publisher, now)
    block = {"source": folder, "root": root, "linked_at": _now(now), "linked_by": _who(approved_by), "via": via,
             "binding": binding_of(m, root), "writer": writer_block(False, approved_by, via, now),
             "output_alive": writer_block(False, approved_by, via, now)}
    wrote_lock = wrote_snapshot = False
    try:
        record = pack_lock.approve(data_dir, m, report, approved_by, via=via, hashes=hashes, folder=folder, trust=trust,
                                   tier_fields=fields, signature={"status": "none"}, accepted_warnings=accepted,
                                   link=block, now=now)
        wrote_lock = True
        _save_snapshot(data_dir, m)
        wrote_snapshot = True
        _edit_dirs(config_path, folder, add=True)
    except Exception as e:
        if wrote_lock:
            pack_lock.remove(data_dir, m.name)
        if wrote_snapshot or os.path.isdir(_snapshot_dir(data_dir, m.name)):
            shutil.rmtree(_snapshot_dir(data_dir, m.name), ignore_errors=True)
        audit(data_dir, "link_confirm", by=approved_by, via=via, target=m.name, ok=False, code="write_failed")
        reason = str(e) if isinstance(e, LinkError) else f"{type(e).__name__}"
        raise LinkError(f"連接沒有完成，已經還原（{reason}）")
    audit(data_dir, "link_confirm", by=approved_by, via=via, target=m.name)
    logging.info("[LINK] linked %s %s (by %s via %s)", m.name, m.version, approved_by, via)
    return {"name": m.name, "folder": folder, "record": record}


def _publisher_check(m, typed: Optional[str]) -> None:
    want = str(getattr(m, "publisher", "") or "").strip()
    if not want:
        raise LinkError("pack.json 沒寫 publisher：連接的服務一定要寫")
    if not typed or not str(typed).strip():
        raise LinkError(f"要明確輸入發行者「{want}」才連接（終端機加 --trust-publisher \"{want}\"，或照提示輸入）")
    if str(typed).strip() != want:
        raise LinkError(f"輸入的發行者 {str(typed).strip()!r} 跟 pack.json 的 publisher {want!r} 不一樣，不連接")


def _tier_fields(info: dict, publisher: Optional[str], now: Optional[float]) -> dict:
    from synox.packs import tier as pack_tier
    fields = pack_tier.lock_fields(info, str(publisher).strip() if info.get("tier") == pack_tier.T2 else None, now=now)
    fields["trusted_publisher"] = str(publisher).strip()          # 連接的服務不管哪一層都要輸入（0067 收緊表）
    fields["trusted_at"] = _now(now)
    return fields


# ── changed、重新核准、取消連接、狀態 ──────────────────────────────────

def _linked_record(data_dir: str, name: str) -> dict:
    record = pack_lock.entry(data_dir, name)
    if not pack_lock.is_linked(record):
        raise LinkError(f"沒有叫 {name} 的連接的服務")
    return record


def _snapshot_manifest(data_dir: str, name: str, folder: str):
    from synox.packs.manifest import ManifestError, validate
    path = os.path.join(_snapshot_dir(data_dir, name), SNAPSHOT)
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            raw = json.load(f)
        return validate(raw, folder, strict=False)
    except (OSError, ValueError, ManifestError):
        return None


def changed_report(name: str, data_dir: str) -> dict:
    """狀態 changed 的細節：files（改了哪些檔）、only_docs、manifest（pack.json 改了什麼，alert＝紅字）、
    binding（要跑的程式改了什麼）、alert（有沒有權限變大或程式換了）、scan（現在這一份過不過第 1、2 關＋收緊表）。"""
    from synox.packs import upgrade
    from synox.packs.manifest import ManifestError, read
    record = _linked_record(data_dir, name)
    link = record["link"]
    folder = link.get("source") or ""
    out = {"name": name, "source": folder, "files": [], "only_docs": False, "manifest": [], "binding": [],
           "alert": False, "scan": {"ok": False, "problems": []}}
    if not os.path.isdir(folder):
        out["scan"]["problems"] = ["宣告資料夾不見了"]
        out["alert"] = True
        return out
    try:
        files = pack_lock.diff(pack_lock.files_of(record), pack_lock.hashes_for(record, folder))
    except OSError as e:
        files = [f"讀不了：{type(e).__name__}"]
    out["files"] = files
    names = [f.split(" ", 1)[-1] for f in files]
    out["only_docs"] = bool(files) and all(n.lower().endswith(".md") for n in names)
    try:
        new = read(folder)
    except ManifestError as e:
        out["scan"]["problems"] = [f"pack.json 不合：{e}"]
        out["alert"] = True
        return out
    old = _snapshot_manifest(data_dir, name, folder)
    changes: List[dict] = []
    if old is not None:
        changes = (upgrade.diff_manifests(old, new) + upgrade.agent_changes(old, new) + upgrade.scope_changes(old, new)
                   + upgrade.caller_changes(old, new))
    else:
        changes = [{"kind": "snapshot", "text": "找不到核准當時的 pack.json，比不出改了什麼", "alert": True}]
    out["manifest"] = changes
    out["binding"] = binding_changes(record, new)
    try:
        _m, _r, _h, problems = _gates(folder)
    except LinkError as e:
        problems = [str(e)]
    out["scan"] = {"ok": not problems, "problems": problems}
    # 紅字：pack.json 的改動裡有權限變大／程式換了、要跑的程式解析到別的地方、或說明與 pack.json 以外的檔（啟動檔）改了
    out["alert"] = (any(c.get("alert") for c in changes) or bool(out["binding"])
                    or any(not n.lower().endswith(".md") and n != "pack.json" for n in names))
    return out


def reapprove(name: str, data_dir: str, *, approved_by, via: str, publisher: Optional[str],
              unlock: Optional[Unlock] = None, accept_warnings=None, synox_root: str = "",
              taken: Optional[Dict[str, str]] = None, now: Optional[float] = None) -> dict:
    """第 1、2 關＋收緊表都過才寫新鎖（綁定重算、寫入權退回關）、換掉存的 pack.json。不過＝舊鎖不動（還是 changed）。"""
    from synox.packs import admin
    from synox.packs import tier as pack_tier
    from synox.packs.manifest import agent_trust_problem
    try:
        _require_here(via)
        old = _linked_record(data_dir, name)
        link = dict(old["link"])
        folder, root = link.get("source") or "", link.get("root") or link.get("source") or ""
        for path in {root, folder}:
            bad = path_problem(path, synox_root=synox_root, data_dir=data_dir, inside=(path == folder))
            if bad:
                raise LinkError(bad)
        m, report, hashes, problems = _gates(folder)
        if m.name != name:
            problems.append(f"pack.json 的 name 改成 {m.name} 了：先取消連接 {name} 再重新連接")
        problems += _collision(m, taken, data_dir, self_name=name)
        if problems:
            raise LinkError("不重新核准（安全檢查沒過；舊的核准不動）：" + "；".join(problems[:12]))
        _publisher_check(m, publisher)
        refused = unlock_problem(unlock, has_danger=bool(danger_commands(m)))
        if refused:
            raise LinkError(refused)
        trust = old.get("trust") if old.get("trust") in pack_lock.TRUSTS else pack_lock.DEFAULT_TRUST
        refused = agent_trust_problem(m, trust, "none")
        if refused:
            raise LinkError("不重新核准：" + refused)
        try:
            accepted = admin.warnings_gate(m, "none", accept_warnings, "web" if via == "web-local" else "cli",
                                           previous=old)
        except admin.PackAdminError as e:
            raise LinkError(str(e))
    except LinkError as e:
        audit(data_dir, "link_reapprove", by=approved_by, via=via, target=name, ok=False, code="refused")
        raise LinkError(str(e))
    info = pack_tier.assess(m, report)
    link.update(binding=binding_of(m, root), writer=writer_block(False, approved_by, via, now),
                output_alive=writer_block(False, approved_by, via, now),
                reapproved_at=_now(now), reapproved_by=_who(approved_by))
    record = pack_lock.approve(data_dir, m, report, approved_by, via=via, hashes=hashes, folder=folder, trust=trust,
                               tier_fields=_tier_fields(info, publisher, now), signature={"status": "none"},
                               accepted_warnings=accepted, link=link, now=now)
    try:
        _save_snapshot(data_dir, m)
    except OSError:
        logging.exception("[LINK] snapshot for %s not saved", name)
    audit(data_dir, "link_reapprove", by=approved_by, via=via, target=name)
    return {"name": name, "folder": folder, "record": record}


def unlink(name: str, data_dir: str, config_path: str, *, by=0, via: str, unlock: Optional[Unlock] = None) -> dict:
    """取消連接：從 packs.dirs 拿掉、刪鎖的那一筆、刪 data/links/<名字>/。**不碰服務的任何檔**；工具在 SYNOX 這邊的資料留著。"""
    try:
        _require_here(via)
        record = _linked_record(data_dir, name)
        refused = unlock_problem(unlock)
        if refused:
            raise LinkError(refused)
    except LinkError as e:
        audit(data_dir, "link_unlink", by=by, via=via, target=name, ok=False, code="refused")
        raise LinkError(str(e))
    folder = record["link"].get("source") or ""
    if folder:
        _edit_dirs(config_path, folder, add=False)
    pack_lock.remove(data_dir, name)
    shutil.rmtree(_snapshot_dir(data_dir, name), ignore_errors=True)
    audit(data_dir, "link_unlink", by=by, via=via, target=name)
    return {"name": name, "folder": folder}


def set_writer(data_dir: str, name: str, on: bool, *, by=0, via: str, unlock: Optional[Unlock] = None,
               now: Optional[float] = None) -> dict:
    """寫入權開關（只改鎖的 link.writer）。兩個方向都只在這台電腦；開要驗過碼（有設定驗證器時）、
    宣告有 DANGER 的要先設定驗證器，而且現在的核准要有效（不是 changed）。"""
    from synox.packs.manifest import ManifestError, read
    event = "link_writer_on" if on else "link_writer_off"
    try:
        _require_here(via)
        record = _linked_record(data_dir, name)
        if on:
            folder = record["link"].get("source") or ""
            try:
                m = read(folder)
            except (ManifestError, OSError):
                raise LinkError("宣告讀不了：先處理好、重新核准，才能開寫入權")
            state, _changes = pack_lock.verify(data_dir, name, folder)
            if state != pack_lock.LOCKED or binding_changes(record, m):
                raise LinkError(f"{name} 改過了（changed）：先重新核准（網頁的「重新核准」或 python -m synox links reapprove {name}）"
                                "才能開寫入權")
            refused = unlock_problem(unlock, has_danger=bool(danger_commands(m)), writer=True)
            if refused:
                raise LinkError(refused)
    except LinkError as e:
        audit(data_dir, event, by=by, via=via, target=name, ok=False, code="refused")
        raise LinkError(str(e))
    block = writer_block(on, by, via, now)
    with pack_lock._LOCK:
        data = pack_lock.load(data_dir)
        found = data["packs"].get(name)
        if not pack_lock.is_linked(found):
            raise LinkError(f"沒有叫 {name} 的連接的服務")
        found["link"]["writer"] = block
        pack_lock._save(data_dir, data)
    audit(data_dir, event, by=by, via=via, target=name)
    return block


def set_output_alive(data_dir: str, name: str, on: bool, *, by=0, via: str, unlock: Optional[Unlock] = None,
                     now: Optional[float] = None) -> dict:
    """「舊程式有在印東西就算活著」開關（只改鎖的 link.output_alive；ADR 0067「舊程式的輸出當心跳（暫定）」）。
    擁有者 2026-12-29 決定：逐個服務在設定裡開、預設關；開了，這個服務的長工作（宣告了 events: true 的指令）
    **任何新的輸出**都讓閒置計時重來，不只進度事件。硬上限照舊（任何輸出都延不了）。
    跟寫入權一樣嚴：兩個方向都只在這台電腦；開要驗過碼（有設定驗證器時）、現在的核准要有效（不是 changed）、
    宣告裡要有長工作的指令（沒有＝這個開關用不到，不給開）。重新核准之後退回關。"""
    from synox.packs import link_jobs
    from synox.packs.manifest import ManifestError, read
    event = "link_output_alive_on" if on else "link_output_alive_off"
    try:
        _require_here(via)
        record = _linked_record(data_dir, name)
        if on:
            folder = record["link"].get("source") or ""
            try:
                m = read(folder)
            except (ManifestError, OSError):
                raise LinkError("宣告讀不了：先處理好、重新核准，才能開這個設定")
            state, _changes = pack_lock.verify(data_dir, name, folder)
            if state != pack_lock.LOCKED or binding_changes(record, m):
                raise LinkError(f"{name} 改過了（changed）：先重新核准（網頁的「重新核准」或 python -m synox links reapprove {name}）"
                                "才能開這個設定")
            if not any(link_jobs.is_long(c) for c in getattr(m, "commands", []) or []):
                raise LinkError(f"{name} 沒有宣告長工作的指令（events: true），這個設定用不到")
            refused = unlock_problem(unlock, writer=True)
            if refused:
                raise LinkError(refused)
    except LinkError as e:
        audit(data_dir, event, by=by, via=via, target=name, ok=False, code="refused")
        raise LinkError(str(e))
    block = writer_block(on, by, via, now)
    with pack_lock._LOCK:
        data = pack_lock.load(data_dir)
        found = data["packs"].get(name)
        if not pack_lock.is_linked(found):
            raise LinkError(f"沒有叫 {name} 的連接的服務")
        found["link"]["output_alive"] = block
        pack_lock._save(data_dir, data)
    audit(data_dir, event, by=by, via=via, target=name)
    return block


def status_of(record: dict, data_dir: str, *, elevated_reason: Optional[str] = None) -> Tuple[str, str]:
    """(狀態, 一句說明)：ok｜changed｜missing｜invalid｜blocked-elevated。只讀檔、不執行。"""
    from synox.packs.manifest import ManifestError, read
    name = record.get("name", "")
    folder = (record.get("link") or {}).get("source") or ""
    why = elevated() if elevated_reason is None else elevated_reason
    if why:
        return ELEVATED, TEXT["elevated"]
    if not folder or not os.path.isdir(folder):
        return MISSING, "宣告資料夾不見了"
    try:
        m = read(folder)
    except (ManifestError, OSError) as e:
        return INVALID, f"pack.json 不合：{e}"
    bad = tighten_problems(m)
    if bad:
        return INVALID, "；".join(bad)
    state, changes = pack_lock.verify(data_dir, name, folder)
    if state != pack_lock.LOCKED:
        return CHANGED, "、".join(changes[:10])
    moved = binding_changes(record, m)
    if moved:
        return CHANGED, "；".join(moved[:5])
    return OK, ""


def links(data_dir: str, config=None) -> List[dict]:
    """每個連接的服務：名字、宣告資料夾、狀態、寫入權、綁定、什麼時候接的。只讀。"""
    out = []
    why = elevated()
    for name, record in sorted((pack_lock.load(data_dir).get("packs") or {}).items()):
        if not pack_lock.is_linked(record):
            continue
        link = record["link"]
        state, detail = status_of(record, data_dir, elevated_reason=why)
        writer = link.get("writer") if isinstance(link.get("writer"), dict) else {}
        alive = link.get("output_alive") if isinstance(link.get("output_alive"), dict) else {}
        long_cmds = False
        try:
            from synox.packs import link_jobs
            from synox.packs.manifest import read
            long_cmds = any(link_jobs.is_long(c) for c in getattr(read(link.get("source") or ""), "commands", []) or [])
        except Exception:                                  # noqa: BLE001 — 宣告讀不了：狀態那一欄會說
            long_cmds = False
        listed = True
        if config is not None and hasattr(config, "pack_dirs"):
            keys = {_key(d) for d in config.pack_dirs()}
            listed = _key(link.get("source") or "") in keys
        out.append({"name": name, "source": link.get("source", ""), "root": link.get("root", ""),
                    "status": state, "status_text": STATUS_TEXT[state], "detail": detail,
                    "writer": writer.get("on") is True, "writer_text": WRITER_TEXT[writer.get("on") is True],
                    "long": long_cmds, "output_alive": alive.get("on") is True,
                    "output_alive_text": OUTPUT_ALIVE_TEXT[alive.get("on") is True],
                    "binding": link.get("binding") or {}, "linked_at": link.get("linked_at", ""),
                    "in_dirs": listed})
    return out


def doctor_lines(data_dir: str, config=None) -> List[str]:
    """doctor 的「連接的本機服務」一段；沒有連接任何服務＝[]。"""
    items = links(data_dir, config)
    if not items:
        return []
    lines = [f"• 連接的本機服務：{len(items)} 個（python -m synox links 看細節）"]
    why = elevated()
    if why:
        lines.append(f"  ⛔ {TEXT['elevated']}（{why}）")
    for i in items:
        lines.append(f"  {i['status_text']}  {i['name']}　寫入權：{i['writer_text']}"
                     + (f"　{i['detail']}" if i["detail"] and i["status"] != ELEVATED else "")
                     + ("" if i["in_dirs"] else "　（不在 config.json 的 packs.dirs 裡，不會載入）"))
    return lines


# ── 載入時（loader.load_all） ─────────────────────────────────────────

def load_gate(app, config, m, folder: str, record: dict, lock_state: str, changes: List[str]) -> Optional[Tuple[str, str]]:
    """連接的那一筆：(狀態, 說明) 表示不載入；None＝可以照一般流程載入。"""
    data_dir = getattr(config, "data_dir", "") or ""
    why = elevated()
    if why:
        logging.warning("[LINK] %s not loaded: SYNOX is elevated (%s)", m.name, why)
        audit(data_dir, "link_blocked", via="system", target=m.name, ok=False, code=f"elevated-{why}")
        return ELEVATED, TEXT["elevated"]
    bad = tighten_problems(m)
    if bad:
        return INVALID, "；".join(bad)
    moved = list(changes) if lock_state != pack_lock.LOCKED else []
    if not moved:
        moved = binding_changes(record, m)
    if moved:
        logging.error("[LINK] %s changed since approval, not loaded: %s", m.name, moved)
        notice_changed(app, config, m, moved)
        return CHANGED, "跟核准時不一樣：" + "、".join(moved[:10])
    return None


def changed_text(m) -> str:
    return TEXT["changed"].format(title=m.title, name=m.name)


def notice_changed(app, config, m, changes: List[str]) -> None:
    """changed 只通知擁有者一次（同一份差異）；已經載入的那一個在報告裡改成 changed。"""
    from synox import notify
    data_dir = getattr(config, "data_dir", "") or ""
    report = (getattr(app, "extras", None) or {}).get("synox_pack_report")
    for item in getattr(report, "items", None) or []:
        if getattr(item, "name", "") == m.name and item.status == "loaded":
            item.status, item.detail = CHANGED, "載入之後改過：" + "、".join(changes[:10])
    try:
        fp = pack_lock.fingerprint([CHANGED] + list(changes))
        if not pack_lock.first_notice(data_dir, m.name, fp):
            return
        audit(data_dir, "link_changed", via="system", target=m.name, ok=False, code="changed")
        listing = "\n".join(f"• {c}" for c in changes[:20])
        notify.owner(app, TEXT["notice"].format(title=m.title, name=m.name, listing=listing),
                     kind="safety", level="warn")
    except Exception:
        logging.exception("[LINK] changed notice for %s failed", m.name)


# ── policy.decide 問的（權限只有一個交會點） ──────────────────────────────

def policy_refusal(pack, node, via: str) -> Optional[Tuple[str, str]]:
    """連接的服務的兩條：寫入權關著＝WRITE／DANGER 不給；DANGER 沒有明寫 callers schedule＝排程不給。
    回 (reason, 給人看的一句) 或 None（不是連接的、或放行）。"""
    from isdtelekit.core.registry import DANGER, ROUTINE, SCHEDULE, WRITE
    if pack is None or getattr(pack, "link", None) is None or node is None or getattr(node, "is_group", False):
        return None
    effect = str(getattr(node, "effect", "") or "").lower()
    m = pack.manifest
    if effect in (WRITE, DANGER) and not writer_on(getattr(pack, "data_dir", "") or "", m.name):
        return "link_writer", TEXT["writer_off"].format(name=m.name)
    if effect == DANGER and via in (SCHEDULE, ROUTINE):
        command = node.path.rsplit(".", 1)[-1]
        if "schedule" not in (m.callers.get(command) or []):
            return "link_schedule", TEXT["danger_schedule"]
    return None


def lock_for(pack) -> threading.Lock:
    """同一個連接的服務的 WRITE／DANGER 一次一個（READ 不限）。"""
    with _CACHE_MU:
        lk = getattr(pack, "_link_write_lock", None)
        if lk is None:
            lk = threading.Lock()
            try:
                setattr(pack, "_link_write_lock", lk)
            except AttributeError:
                pass
        return lk
