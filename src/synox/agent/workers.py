"""
有名字的工作者（docs/adr/0069）：使用者自己寫的子 agent 角色。一個工作者＝`<data_dir>/agents/<name>.md` 一個檔：

    ---
    name: researcher
    description: 查資料、整理出處的人
    tools: note__list, web__search          （選填；逗號分隔、一行；none＝沒有任何工具）
    disallowedTools: web__post              （選填）
    model: inherit                          （選填；第一步只認 inherit）
    maxTurns: 4                             （選填；只能比 agent.subagent_steps 小）
    synox-seconds: 60                       （選填；只能比 agent.subagent_seconds 小）
    ---
    （正文＝這個工作者的角色提示）

欄位名照 Claude Code 的 `.claude/agents/*.md`，**可攜的只有格式和正文**：工具名是 SYNOX 自己的（`note__list`），
Claude Code 的 `Read`、`Bash` 在這裡對不到任何工具（交集後只剩 system__cannot_do，安全但沒用處）。

規則（每一條都是程式保證，不靠提示）：
- **只能收窄**：工作者的 tools／disallowedTools 只在 delegate.narrow 裡跟父輪這一輪拿得到的取交集、再減掉；
  它們是獨立的參數，**空集合＝只剩 system__cannot_do**（不會退回「全部」）。子輪的每一次呼叫照樣過 ai_decision。
- **解析不了＝整份不載入**（fail-closed）：沒有 frontmatter、多行 YAML（縮排續行、`- 項目`）、值是空的、
  `[`/`{`/`|`/`>` 開頭的 YAML 寫法、重複的鍵、不認得的 `synox-` 欄位、會放寬權限的欄位（permissionMode、hooks、
  mcpServers、skills、memory、isolation、background、initialPrompt、omitClaudeMd）、model 不是 inherit、
  name／description／正文有偽造的 SYNOX 分隔符——全部不載入，doctor 與 `python -m synox workers` 寫一行原因。
  其他不認得的欄位（例如 Claude Code 的 color、effort）不影響權限：忽略、寫一行提醒。
- **位置固定**：`<data_dir>/agents/`（沒有設定可以改）；資料夾是連結（symlink／junction）到別處＝一個都不載入；
  只讀這一層的 `*.md`、不跟連結的檔。
- **擁有者在電腦前核准一次才載入**：`python -m synox workers approve <name>`（只在這台電腦的終端機、要親手打名字確認）
  把那個檔的 sha256 記進 `<data_dir>/workers.lock`；檔案之後被改過（任何人、任何工具）＝指紋對不上＝不載入，
  要再核准一次。所以就算有工具寫進 agents/，沒有擁有者在電腦前核准就不會生效。
- 角色正文**不包分隔符**（分隔符＝資料不是指令）；放在子輪提示 sub_rules 之後、第 7 層之前，標題寫「上面的規則優先」。
- 沒有任何載入成功的工作者＝派工工具規格、參數檢查、提示跟 ADR 0052 一字不差。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable, Dict, FrozenSet, List, Optional, Tuple

from synox.agent import delimit
from synox.datastore.migrate import Chain, JsonCodec
from synox.datastore.versioned import TooNewError, atomic_write_bytes

DIR_NAME = "agents"
LOCK_FILE = "workers.lock"
FILE_MAX = 64 * 1024                    # 一個工作者檔最多幾個位元組（多的整份不載入）
BODY_MAX = 4000                         # 角色正文最多幾個字（多的整份不載入：截斷可能切掉一半規則）
DESC_MAX = 200
NAME_MAX = 64
TOOLS_MAX = 100
WORKERS_MAX = 20                        # 最多載入幾個（照名字排序，多的不載入、寫一行提醒）
SECONDS_MAX = 3600

NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
KEY_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")
TOOL_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,80}$")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]")
_YAML_SPECIAL = ("[", "{", "|", ">", "&", "*", "!", "%", "@", "`")

KNOWN = ("name", "description", "tools", "disallowedTools", "model", "maxTurns", "synox-seconds")
# 會放寬權限、或 SYNOX 刻意不做的欄位：出現就整份不載入（選比較嚴的：不讓使用者以為它有作用）
REFUSED = ("permissionMode", "hooks", "mcpServers", "skills", "memory", "isolation", "background",
           "initialPrompt", "omitClaudeMd")
SYNOX_PREFIX = "synox-"

# 狀態
OK, UNAPPROVED, CHANGED, INVALID = "ok", "unapproved", "changed", "invalid"
STATUS_TEXT = {OK: "已核准、載入", UNAPPROVED: "還沒核准（不載入）", CHANGED: "核准後被改過（不載入，要重新核准）",
               INVALID: "格式不對（不載入）"}

# workers.lock 的版本（ADR 0044：新檔一律 schema_version；0→1 補上 workers 物件）
LOCK = Chain("workers.lock", current=1, title="工作者核准紀錄 workers.lock")


@LOCK.step(0)
def _lock_0_to_1(data: dict) -> dict:
    if not isinstance(data.get("workers"), dict):
        data["workers"] = {}
    return data


class WorkerError(ValueError):
    """工作者檔不合格式（訊息是給人看的一句話）。"""


@dataclass(frozen=True)
class Worker:
    name: str
    description: str
    body: str
    sha256: str
    path: str
    tools: Optional[FrozenSet[str]] = None          # None＝沒寫（不另外限制）；空集合＝沒有任何工具
    disallowed: FrozenSet[str] = frozenset()
    max_turns: Optional[int] = None
    seconds: Optional[int] = None
    ignored: Tuple[str, ...] = ()                   # 不認得、忽略掉的欄位名


@dataclass
class Entry:
    """agents/ 裡的一個檔：狀態與原因（doctor、`workers` 指令用）。"""
    file: str
    status: str
    reason: str = ""
    worker: Optional[Worker] = None
    sha256: str = ""


@dataclass
class Roster:
    workers: List[Worker] = field(default_factory=list)      # 只有 OK 的
    entries: List[Entry] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)            # 整體的提醒（資料夾是連結、太多個、核准紀錄讀不懂）

    def get(self, name) -> Optional[Worker]:
        for w in self.workers:
            if w.name == name:
                return w
        return None

    def names(self) -> List[str]:
        return [w.name for w in self.workers]


# ── 位置 ─────────────────────────────────────────────────────────────

def workers_dir(data_dir: str) -> str:
    """固定在 <data_dir>/agents（沒有設定可以改：少一個把它指到工具寫得到的地方的後門）。"""
    return os.path.join(data_dir, DIR_NAME)


def lock_path(data_dir: str) -> str:
    return os.path.join(data_dir, LOCK_FILE)


def _redirected(data_dir: str) -> bool:
    """agents/ 本身是連結（symlink、Windows 的 junction）指到別處：一個都不載入。"""
    folder = workers_dir(data_dir)
    try:
        if os.path.islink(folder) or (hasattr(os.path, "isjunction") and os.path.isjunction(folder)):
            return True
        return os.path.normcase(os.path.realpath(folder)) != \
            os.path.normcase(os.path.join(os.path.realpath(data_dir), DIR_NAME))
    except OSError:
        return True


# ── 解析 ─────────────────────────────────────────────────────────────

def _forged(text: str) -> bool:
    return delimit.looks_forged(text) or delimit.forged_input(text)


def _frontmatter(text: str) -> Tuple[Dict[str, str], str]:
    """嚴格的 frontmatter：一行一個 `key: value`；任何看不懂的寫法丟 WorkerError（不猜、不略過）。"""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise WorkerError("開頭不是 ---（要有 frontmatter：name、description）")
    meta: Dict[str, str] = {}
    for i, line in enumerate(lines[1:], 1):
        if line.strip() == "---":
            return meta, "\n".join(lines[i + 1:]).strip()
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if line[0] in (" ", "\t") or line.startswith("-"):
            raise WorkerError(f"第 {i + 1} 行是多行值或清單：每個欄位只能寫一行（清單用逗號分隔）")
        key, sep, value = line.partition(":")
        key, value = key.strip(), value.strip()
        if not sep or not KEY_RE.match(key):
            raise WorkerError(f"第 {i + 1} 行看不懂（要像 key: value）")
        if key in meta:
            raise WorkerError(f"{key} 寫了兩次")
        if not value:
            raise WorkerError(f"{key} 沒有值（多行值、清單不支援：寫成一行）")
        if value[0] in ('"', "'"):
            if len(value) < 2 or value[-1] != value[0]:
                raise WorkerError(f"{key} 的引號沒有成對")
            value = value[1:-1].strip()
            if not value:
                raise WorkerError(f"{key} 沒有值")
        elif value.startswith(_YAML_SPECIAL):
            raise WorkerError(f"{key} 用了 SYNOX 不認的 YAML 寫法（{value[0]}）：寫成一行純文字")
        meta[key] = value
    raise WorkerError("frontmatter 沒有收尾的 ---")


def _tool_list(key: str, value: str, *, allow_none: bool) -> FrozenSet[str]:
    if allow_none and value.strip().lower() == "none":
        return frozenset()
    names = [n.strip() for n in value.split(",")]
    if not all(names) or len(names) > TOOLS_MAX:
        raise WorkerError(f"{key} 要是逗號分隔的工具名（最多 {TOOLS_MAX} 個、不能有空的）")
    if any(n.lower() == "none" for n in names):
        raise WorkerError(f"{key} 的 none 只能單獨寫")
    bad = [n for n in names if not TOOL_RE.match(n)]
    if bad:
        raise WorkerError(f"{key} 有看不懂的工具名：{bad[0][:40]!r}")
    return frozenset(names)


def _positive(key: str, value: str, high: int) -> int:
    if not value.isdigit() or not 1 <= int(value) <= high:
        raise WorkerError(f"{key} 要是 1～{high} 的整數")
    return int(value)


def parse(blob: bytes, filename: str = "") -> Worker:
    """一個工作者檔的位元組 → Worker；任何問題丟 WorkerError（整份不載入）。filename：檔名要跟 name 一樣。"""
    if len(blob) > FILE_MAX:
        raise WorkerError(f"檔案太大（最多 {FILE_MAX // 1024} KB）")
    try:
        text = blob.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise WorkerError("不是 UTF-8 文字檔") from None
    meta, body = _frontmatter(text.replace("\r\n", "\n").replace("\r", "\n"))
    refused = [k for k in meta if k in REFUSED]
    if refused:
        raise WorkerError(f"{refused[0]} 會改權限或 SYNOX 不做這件事：拿掉才會載入（權限只看 SYNOX 自己的規則）")
    unknown_synox = [k for k in meta if k.startswith(SYNOX_PREFIX) and k not in KNOWN]
    if unknown_synox:
        raise WorkerError(f"不認得 {unknown_synox[0]}（synox- 開頭的欄位只有 {'、'.join(k for k in KNOWN if k.startswith(SYNOX_PREFIX))}）")
    name, desc = meta.get("name", ""), meta.get("description", "")
    if not name or not desc:
        raise WorkerError("缺 name 或 description")
    if len(name) > NAME_MAX or not NAME_RE.match(name):
        raise WorkerError(f"name {name[:40]!r} 只能用小寫英數字與單個 -（{NAME_MAX} 字內，不以 - 開頭結尾）")
    stem = os.path.splitext(os.path.basename(filename))[0] if filename else name
    if stem != name:
        raise WorkerError(f"name {name!r} 要跟檔名（{stem}）一樣")
    if len(desc) > DESC_MAX:
        raise WorkerError(f"description 太長（最多 {DESC_MAX} 字）")
    if not body:
        raise WorkerError("沒有正文（正文＝這個工作者的角色說明）")
    if len(body) > BODY_MAX:
        raise WorkerError(f"正文太長（最多 {BODY_MAX} 字）")
    for key, value in list(meta.items()) + [("正文", body)]:
        if _forged(value):
            raise WorkerError(f"{key} 裡有像 SYNOX 分隔符的字（⟦SYNOX…、SYNOX-TOOL）：不載入")
        if key != "正文" and _CONTROL.search(value):
            raise WorkerError(f"{key} 有看不見的控制字元")
    model = meta.get("model")
    if model is not None and model.strip().lower() != "inherit":
        raise WorkerError("model 第一步只支援 inherit（跟主 AI 用同一個；換模型之後另外做）")
    tools = _tool_list("tools", meta["tools"], allow_none=True) if "tools" in meta else None
    disallowed = _tool_list("disallowedTools", meta["disallowedTools"], allow_none=False) \
        if "disallowedTools" in meta else frozenset()
    turns = _positive("maxTurns", meta["maxTurns"], 1000) if "maxTurns" in meta else None
    seconds = _positive("synox-seconds", meta["synox-seconds"], SECONDS_MAX) if "synox-seconds" in meta else None
    ignored = tuple(k for k in meta if k not in KNOWN)
    return Worker(name=name, description=desc, body=body, sha256=hashlib.sha256(blob).hexdigest(),
                  path=filename, tools=tools, disallowed=disallowed, max_turns=turns, seconds=seconds, ignored=ignored)


# ── 核准紀錄（workers.lock）────────────────────────────────────────────

def read_lock(data_dir: str) -> Tuple[Dict[str, dict], str]:
    """(名字 → {sha256, approved_at, via}, 問題)。讀不懂、比較新的版本寫的＝當作一個都沒核准（fail-closed）。"""
    path = lock_path(data_dir)
    if not os.path.exists(path):
        return {}, ""
    try:
        with open(path, "rb") as f:
            data = JsonCodec().decode(f.read(), LOCK_FILE)
        if not isinstance(data, dict):
            raise ValueError("not an object")
        data = LOCK.upgrade_data(data, LOCK_FILE)
    except TooNewError:
        return {}, f"{LOCK_FILE} 是比較新的 SYNOX 寫的：這一版看不懂，工作者一個都不載入"
    except Exception as e:
        return {}, f"{LOCK_FILE} 讀不懂（{type(e).__name__}）：工作者一個都不載入"
    rows = data.get("workers") if isinstance(data.get("workers"), dict) else {}
    return {str(k): v for k, v in rows.items() if isinstance(v, dict) and isinstance(v.get("sha256"), str)}, ""


def _write_lock(data_dir: str, rows: Dict[str, dict]) -> None:
    """寫目前的格式與版本號（呼叫的人先用 read_lock 確認過不是比較新的版本寫的、讀得懂）。"""
    data = LOCK.upgrade_data({LOCK.version_key: LOCK.current, "workers": rows}, LOCK_FILE)
    atomic_write_bytes(lock_path(data_dir), (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))


# ── 載入 ─────────────────────────────────────────────────────────────

def _files(data_dir: str) -> List[str]:
    folder = workers_dir(data_dir)
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return []
    return [os.path.join(folder, n) for n in names if n.lower().endswith(".md")]


def _read(path: str) -> bytes:
    """只讀一般檔（不跟連結）；最多讀 FILE_MAX＋1 個位元組。"""
    if os.path.islink(path) or not os.path.isfile(path):
        raise WorkerError("不是一般檔（連結或資料夾不讀）")
    with open(path, "rb") as f:
        return f.read(FILE_MAX + 1)


def scan(data_dir: str) -> Roster:
    """看一遍 agents/：每個檔的狀態；只有格式對、而且指紋跟核准紀錄一樣的才進 workers。每次都重讀（檔案很小）。"""
    roster = Roster()
    if not data_dir or not os.path.isdir(workers_dir(data_dir)):
        return roster
    if _redirected(data_dir):
        roster.notes.append(f"{DIR_NAME}/ 是連結到別處的資料夾：工作者一個都不載入（要放在 SYNOX 的資料夾裡）")
        return roster
    approved, problem = read_lock(data_dir)
    if problem:
        roster.notes.append(problem)
    for path in _files(data_dir):
        file = os.path.basename(path)
        try:
            blob = _read(path)
            worker = parse(blob, file)
        except (WorkerError, OSError) as e:
            roster.entries.append(Entry(file, INVALID, str(e) if isinstance(e, WorkerError) else "讀不到"))
            continue
        row = approved.get(worker.name)
        if row is None:
            roster.entries.append(Entry(file, UNAPPROVED, "", worker, worker.sha256))
        elif row.get("sha256") != worker.sha256:
            roster.entries.append(Entry(file, CHANGED, "", worker, worker.sha256))
        else:
            roster.entries.append(Entry(file, OK, "", worker, worker.sha256))
    ok = [e.worker for e in roster.entries if e.status == OK]
    if len(ok) > WORKERS_MAX:
        roster.notes.append(f"工作者太多：只載入照名字排的前 {WORKERS_MAX} 個")
        ok = ok[:WORKERS_MAX]
    roster.workers = ok
    return roster


def data_dir_of(loop) -> str:
    config = getattr(getattr(loop, "app", None), "config", None)
    return str(getattr(config, "data_dir", "") or "")


def roster_of(loop) -> Roster:
    """這個 loop 現在可以派的工作者（派工沒開＝空的，不讀任何檔）。"""
    from synox.agent import delegate
    if not delegate.enabled(loop):
        return Roster()
    try:
        return scan(data_dir_of(loop))
    except Exception:                                   # 讀不到就當作沒有（沒有＝跟 ADR 0052 一樣）
        return Roster()


# ── 核准（只在這台電腦的終端機；__main__ 的 workers 指令）────────────────

def approve(data_dir: str, name: str, *, via: str = "console", now: Optional[Callable[[], str]] = None,
            expect: str = "") -> Worker:
    """把 agents/<name>.md 現在的指紋記進 workers.lock。格式不對＝WorkerError（不記）。
    expect：給人看過的那一份的指紋；現在讀到的不一樣（看的時候被改了）＝WorkerError（不記）。"""
    if not NAME_RE.match(str(name or "")):
        raise WorkerError("名字只能用小寫英數字與 -")
    if _redirected(data_dir):
        raise WorkerError(f"{DIR_NAME}/ 是連結到別處的資料夾：不核准")
    path = os.path.join(workers_dir(data_dir), f"{name}.md")
    if not os.path.exists(path):
        raise WorkerError(f"找不到 {DIR_NAME}/{name}.md")
    worker = parse(_read(path), os.path.basename(path))
    if expect and worker.sha256 != expect:
        raise WorkerError("檔案在你看的時候被改過了：沒有核准，請再看一次")
    rows, problem = read_lock(data_dir)
    if problem:
        raise WorkerError(problem)
    rows[worker.name] = {"sha256": worker.sha256, "via": via,
                         "approved_at": (now or (lambda: datetime.now().isoformat(timespec="seconds")))()}
    _write_lock(data_dir, rows)
    return worker


def revoke(data_dir: str, name: str) -> bool:
    rows, problem = read_lock(data_dir)
    if problem:
        raise WorkerError(problem)
    if name not in rows:
        return False
    rows.pop(name)
    _write_lock(data_dir, rows)
    return True


def doctor_lines(data_dir: str) -> Tuple[List[str], int]:
    """doctor 的幾行：(行, 要處理的個數)。沒有 agents/ 資料夾＝沒有任何行。"""
    roster = scan(data_dir)
    if not roster.entries and not roster.notes:
        return [], 0
    lines = [f"• 工作者（{DIR_NAME}/）：載入 {len(roster.workers)} 個"]
    bad = 0
    for e in roster.entries:
        if e.status == OK:
            if e.worker and e.worker.ignored:
                lines.append(f"  - {e.file}：忽略了不認得的欄位 {'、'.join(e.worker.ignored[:5])}")
            continue
        bad += 1
        lines.append(f"  - {e.file}：{STATUS_TEXT[e.status]}" + (f"：{e.reason}" if e.reason else "")
                     + ("；在這台電腦跑 python -m synox workers approve " + e.worker.name
                        if e.status in (UNAPPROVED, CHANGED) and e.worker else ""))
    for n in roster.notes:
        bad += 1
        lines.append(f"  - {n}")
    return lines, bad


__all__ = ["CHANGED", "DIR_NAME", "INVALID", "LOCK", "LOCK_FILE", "OK", "Roster", "STATUS_TEXT", "UNAPPROVED",
           "Worker", "WorkerError", "approve", "doctor_lines", "parse", "read_lock", "revoke", "roster_of", "scan",
           "workers_dir"]
