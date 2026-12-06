"""
讀說明書就載入它宣告的工具（docs/adr/0056）：小模型先看能力清單，要做哪一類事就 `skill_read(name)`，
那個工具在 pack.json 宣告的工具同時加進這一輪（與這段對話之後）的工具清單。

    on = skillload.enabled(agent_cfg, limit)          # agent.skill_load：auto（預設：有每輪工具上限時）｜on｜off
    units = skillload.units(entries, skills)           # 看得到的每個工具／系統能力一個「可讀單位」（沒有 SKILL.md 也有）
    spec = skillload.read_spec(units)                  # 這個模式的 skill_read 規格（名字＋標題、主題、會載入工具的那一句）
    res = skillload.plan(unit, topic, offered, full, cap_tokens=…, loaded_tokens=…)   # 這次要加哪幾個工具
    text = skillload.result_text(unit, body, res, units)

規則（ADR 0056 §決定）：
- **載入範圍只由 pack 宣告（資料）決定**：agent.tools（沒寫＝整組）、主題的 tools、agent.also；再跟這一輪的全集
  （已經過 ai_decision 與健康檢查）取交集。程式**不從工具結果、說明書內文、使用者的話裡抓工具名**來載入。
- 清單**只加不換**：新工具接在最後、不重排、不重複；一輪之內不收。超過整段對話的上限時，下一輪開始前才收掉最久沒用的。
- 每次載入 ≤ PER_LOAD_TOOLS 個、≤ PER_LOAD_TOKENS（估的）；一輪最多載入 PER_TURN_LOADS 次；整段對話載入的工具
  ≤ context 的 SESSION_FRACTION（不知道 context 時 ≤ SESSION_TOOLS_NO_BUDGET 個）。
- 叫了還沒載入的工具：不執行；用得到的回「先讀 skill X」，沒權限、私人、載入範圍外的＝「沒有這個工具」（名字不外洩）。
- 私人工具（agent.remote=false）：遠端的 AI 來源預設看不到（能力清單、說明書、工具都沒有），config 的
  agent.remote_skills 明列才給。
- 權限不在這裡：每次呼叫照舊經 loop.call_tool（ai_decision、第 4 關、核准卡）。
"""

from __future__ import annotations

import json
import logging
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

from synox.agent.skills import SKILL_READ, Skill
from synox.llm.base import ToolSpec

MODES = ("auto", "on", "off")
PER_LOAD_TOOLS = 16                 # 跟 packs/manifest.AGENT_LOAD_TOOLS_MAX 一樣
PER_LOAD_TOKENS = 3000
PER_TURN_LOADS = 4
SESSION_FRACTION = 0.35
SESSION_TOOLS_NO_BUDGET = 48
REMOTE_KEY = "remote_skills"        # config 的 agent.remote_skills：私人工具也給遠端來源的工具名清單
MODE_KEY = "skill_load"
REMOTE_MAX = 50
SEP = "__"

LOADS_NOTE = "讀了之後，這個技能的工具會加進你的工具清單，下一步就能直接呼叫（還沒讀的技能，它的工具叫不到）"
CONFUSABLE_TAIL = "分不清楚使用者要的是哪一個，就先問他，不要猜。"


# ── 設定 ──────────────────────────────────────────────────────────────

def parse_mode(value) -> str:
    """agent.skill_load：auto｜on｜off（true／false 也收）。沒寫＝auto；寫錯丟 ValueError。"""
    if value is None or value == "":
        return "auto"
    if isinstance(value, bool):
        return "on" if value else "off"
    mode = str(value).strip().lower()
    if mode not in MODES:
        raise ValueError("agent.skill_load 只能是 auto、on、off（或 true／false）。")
    return mode


def parse_remote(value) -> List[str]:
    """agent.remote_skills：工具名（pack 的 name）的清單；寫錯丟 ValueError。"""
    from synox.packs.manifest import NAME_RE
    if not isinstance(value, list) or len(value) > REMOTE_MAX or \
            not all(isinstance(v, str) and NAME_RE.match(v) for v in value):
        raise ValueError(f"agent.remote_skills 要是工具名的清單（最多 {REMOTE_MAX} 個）。")
    return list(dict.fromkeys(value))


def enabled(agent_cfg: Optional[dict], limit: int) -> bool:
    """這一輪開不開：on＝開；off＝關（跟以前一模一樣）；auto＝這一輪有每輪工具上限（llm.max_tools，本地／弱／小 context 來源）。
    agent 區塊是 None／{}（測試、評測、臨時建的 loop）＝關，跟 AgentLoop.opt 同一個慣例（docs/adr/0054）。"""
    if not isinstance(agent_cfg, dict) or not agent_cfg:
        return False
    try:
        mode = parse_mode((agent_cfg or {}).get(MODE_KEY))
    except ValueError:
        mode = "auto"
    return mode == "on" or (mode == "auto" and limit > 0)


# ── 遠端來源與私人工具 ──────────────────────────────────────────────────

def remote_source(adapter) -> bool:
    """這個 AI 來源會不會把內容送出這台電腦（私人工具的判斷用）。看不出來（含 None）＝當作遠端（寧可少給）。
    本機：fake；kind=local 而且網址是本機／私網（沒寫網址＝本地伺服器的預設 loopback）；openai_compat 指到 loopback／私網；
    kind=source 的 local/* 而且網址（有的話）是本機／私網。kind=local 指到公網位址＝遠端（內容會經網路送到那台機器）。
    備援鏈（有 members）：任何一個成員是遠端就算遠端。只看屬性，不呼叫、不連網。"""
    if adapter is None:
        return True
    members = getattr(adapter, "members", None)
    if isinstance(members, (list, tuple)) and members:
        return any(remote_source(getattr(m, "inner", m)) for m in members)
    kind = str(getattr(adapter, "kind", "") or "")
    if kind == "fake":
        return False
    from synox.llm.local import is_local_url
    base = str(getattr(adapter, "base_url", "") or "")
    if kind == "local":
        return bool(base) and not is_local_url(base)
    if kind == "openai_compat":
        return not is_local_url(base)
    source = str(getattr(adapter, "source", "") or "")
    if source.startswith("local/"):
        return bool(base) and not is_local_url(base)
    return True


def private_packs(packs: Iterable) -> Dict[str, str]:
    """{工具名: 群組}：pack.json 寫了 agent.remote=false 的已載入工具（直接看 manifest，不靠彙整好的索引）。"""
    out = {}
    for p in packs:
        m = getattr(p, "manifest", p)
        if (getattr(m, "agent", None) or {}).get("remote") is False:
            out[m.name] = m.group
    return out


def withheld(packs: Iterable, adapter, agent_cfg: Optional[dict]) -> Dict[str, str]:
    """{工具名: 群組}：這個來源不給的私人工具（agent.remote=false、沒在 agent.remote_skills）。本機來源＝{}。
    agent.remote_skills 寫錯＝當作沒寫（全部不給：寧可少給）。"""
    if not remote_source(adapter):
        return {}
    try:
        allow = set(parse_remote((agent_cfg or {}).get(REMOTE_KEY) or []))
    except ValueError:
        allow = set()
    return {name: group for name, group in private_packs(packs).items() if name not in allow}


def in_groups(path: str, groups: Iterable[str]) -> bool:
    """節點路徑（a.b）或工具名（a__b）屬不屬於這幾個群組。"""
    path = (path or "").replace(SEP, ".")
    return any(g and (path == g or path.startswith(g + ".")) for g in groups)


# ── 可讀單位 ──────────────────────────────────────────────────────────

@dataclass
class Unit:
    """skill_read 讀得到的一個單位：一個工具（pack）或一個系統能力。"""
    name: str                                      # skill_read 的名字（SKILL.md 的 name；沒有 SKILL.md＝索引的名字）
    entry: str                                     # 索引的名字
    group: str
    title: str
    index: str = ""
    avoid: str = ""
    confusable: str = ""
    tools: List[str] = field(default_factory=list)          # 讀總表時載入的（完整工具名）
    also: List[str] = field(default_factory=list)
    topic_tools: Dict[str, List[str]] = field(default_factory=dict)
    skill: Optional[Skill] = None

    def declares(self, tool: str) -> bool:
        """讀這一份載得到這個工具（總表、某一章、also；只看宣告）。"""
        return tool in self.tools or tool in self.also or any(tool in v for v in self.topic_tools.values())


def auto_text(entry) -> str:
    """沒有 SKILL.md 的單位：說明＝那一行＋每個工具一行（工具名：說明）。"""
    lines = [f"{entry.title}：{entry.index}" if entry.index else entry.title, "", "這一組沒有說明書。工具："]
    lines += [f"- {c['tool']}：{c.get('summary') or ''}".rstrip("：") for c in entry.commands]
    return "\n".join(lines)


def units(entries: Iterable, skills: Sequence[Skill]) -> List[Unit]:
    """看得到的索引項目（index.visible_entries，已濾掉私人工具）＋說明書 → 可讀單位（名字不重複，先來的留著）。
    只列有指令或說明書的；只登記的 connector／mcp（listed=False）不列。"""
    by_pack = {s.pack: s for s in skills if getattr(s, "pack", "")}
    out: List[Unit] = []
    seen: Set[str] = set()
    for e in entries:
        if not getattr(e, "listed", True):
            continue
        skill = by_pack.get(e.name) if getattr(e, "source", "pack") == "pack" else None
        if skill is None:
            if not e.commands:
                continue
            skill = Skill(name=e.name, description=e.index or e.title, path="", text=auto_text(e), pack=e.name)
        if skill.name in seen:
            continue
        seen.add(skill.name)
        out.append(Unit(name=skill.name, entry=e.name, group=e.group, title=e.title, index=e.index,
                        avoid=getattr(e, "avoid", ""), confusable=getattr(e, "confusable", ""),
                        tools=list(getattr(e, "load_tools", None) or e.tools), also=list(getattr(e, "also", None) or []),
                        topic_tools={k: list(v) for k, v in (getattr(e, "topic_tools", None) or {}).items()},
                        skill=skill))
    return out


def read_spec(units_: Sequence[Unit]) -> ToolSpec:
    """這個模式的 skill_read 規格：可讀的名字（附標題，對得上能力清單那一行）、主題、讀了就載入工具的那一句。"""
    listing = "、".join(f"{u.name}（{u.title}）" if u.title and u.title != u.name else u.name for u in units_) or "（沒有）"
    props = {"name": {"type": "string", "description": "技能名稱"}}
    desc = f"讀一個技能的完整說明（什麼時候用哪個工具、注意事項）。{LOADS_NOTE}。可讀：{listing}"
    with_topics = [u for u in units_ if u.skill is not None and u.skill.topics]
    if with_topics:
        topics = "；".join(f"{u.name}：{'、'.join(sorted(u.skill.topics))}" for u in with_topics)
        props["topic"] = {"type": "string", "description": "選填：只讀這個技能的某一章（主題名）"}
        desc += f"。先讀總表，要細節再帶 topic 讀那一章（那一章的工具跟著載入）。主題：{topics}"
    return ToolSpec(SKILL_READ, desc, {"type": "object", "properties": props, "required": ["name"]})


# ── 估大小 ────────────────────────────────────────────────────────────

def tokens_of(spec: ToolSpec) -> int:
    from synox.agent import context
    return context.estimate(json.dumps({"name": spec.name, "description": spec.description,
                                        "parameters": spec.parameters}, ensure_ascii=False))


def session_cap(context_limit: int) -> Tuple[Optional[int], Optional[int]]:
    """(整段對話載入的工具最多佔幾個 token, 最多幾個)：知道 context＝比例；不知道＝只限個數。"""
    if context_limit and context_limit > 0:
        return int(context_limit * SESSION_FRACTION), None
    return None, SESSION_TOOLS_NO_BUDGET


# ── 一段對話載入過的（只加不換；輪界才收） ───────────────────────────────

class Toolset:
    """一段對話（loop 的記憶鍵）載入過的工具：{(單位, 主題): [工具名…]}，照載入的順序。只在記憶體（重開就忘：再讀一次就好）。"""

    def __init__(self):
        self.loads: "OrderedDict[Tuple[str, str], List[str]]" = OrderedDict()
        self.used: Dict[Tuple[str, str], int] = {}
        self._tick = 0

    def names(self) -> List[str]:
        return list(dict.fromkeys(n for names in self.loads.values() for n in names))

    def _bump(self) -> int:
        self._tick += 1
        return self._tick

    def add(self, key: Tuple[str, str], names: Sequence[str]) -> None:
        have = set(self.names())
        new = [n for n in names if n not in have]
        if key in self.loads:
            self.loads[key] = self.loads[key] + new
        else:
            self.loads[key] = list(new)
        self.used[key] = self._bump()

    def touch(self, tool: str) -> None:
        for key, names in self.loads.items():
            if tool in names:
                self.used[key] = self._bump()

    def prune(self, full: Sequence[ToolSpec], cap_tokens: Optional[int], cap_count: Optional[int]) -> List[Tuple[str, str]]:
        """輪界（一輪開始前）才叫：全集裡已經沒有的工具拿掉（權限、健康、私人工具改了）；超過上限就收掉最久沒用的那一批。"""
        specs = {t.name: t for t in full}
        for key in list(self.loads):
            self.loads[key] = [n for n in self.loads[key] if n in specs]
            if not self.loads[key]:
                self.loads.pop(key)
                self.used.pop(key, None)
        dropped = []
        while self.loads and self._over(specs, cap_tokens, cap_count):
            oldest = min(self.loads, key=lambda k: self.used.get(k, 0))
            self.loads.pop(oldest)
            self.used.pop(oldest, None)
            dropped.append(oldest)
        return dropped

    def _over(self, specs: Dict[str, ToolSpec], cap_tokens: Optional[int], cap_count: Optional[int]) -> bool:
        names = self.names()
        if cap_count is not None and len(names) > cap_count:
            return True
        return cap_tokens is not None and sum(tokens_of(specs[n]) for n in names if n in specs) > cap_tokens


def extend(offered: Sequence[ToolSpec], names: Sequence[str], full: Sequence[ToolSpec]) -> List[ToolSpec]:
    """offered 後面接上 names 裡還沒有的（照 names 的順序；只取全集裡有的）。不重排、不重複。"""
    out = list(offered)
    have = {t.name for t in out}
    specs = {t.name: t for t in full}
    for n in names:
        if n not in have and n in specs:
            out.append(specs[n])
            have.add(n)
    return out


# ── 一次載入 ──────────────────────────────────────────────────────────

@dataclass
class LoadResult:
    added: List[ToolSpec] = field(default_factory=list)
    already: List[str] = field(default_factory=list)       # 已經在清單裡
    later: List[str] = field(default_factory=list)         # 超過這次的上限，沒載入（再讀一次載入下一批）
    # 宣告了但這一輪的全集裡沒有（沒權限、私人、暫時不能用、不存在）：只記 log，**不寫進給 AI 的字**（名字也不外洩）
    unavailable: List[str] = field(default_factory=list)
    full: bool = False                                     # 整段對話的上限滿了


def wanted(unit: Unit, topic: str = "") -> List[str]:
    """這次讀（總表或某一章）要載入的工具名：主題有宣告就用那一章的，否則用總表的；再加 also。只看宣告（資料）。"""
    base = unit.topic_tools.get(topic) if topic and unit.topic_tools.get(topic) else unit.tools
    return list(dict.fromkeys(list(base) + list(unit.also)))


def plan(unit: Unit, topic: str, offered: Sequence[ToolSpec], full: Sequence[ToolSpec], *,
         loaded: Sequence[str] = (), cap_tokens: Optional[int] = None, cap_count: Optional[int] = None) -> LoadResult:
    """這次要加哪幾個工具。offered＝這一輪現在的清單；full＝這一輪的全集（權限、健康已過）；loaded＝這段對話已載入的名字
    （算整段對話的上限用）。上限：每次 PER_LOAD_TOOLS 個／PER_LOAD_TOKENS、整段對話 cap_tokens／cap_count。"""
    res = LoadResult()
    shown = {t.name for t in offered}
    specs = {t.name: t for t in full}
    session_names = list(dict.fromkeys(list(loaded)))
    session_tokens = sum(tokens_of(specs[n]) for n in session_names if n in specs)
    load_tokens = 0
    for name in wanted(unit, topic):
        if name in shown:
            res.already.append(name)
            continue
        spec = specs.get(name)
        if spec is None:
            res.unavailable.append(name)
            continue
        size = tokens_of(spec)
        if len(res.added) >= PER_LOAD_TOOLS or (res.added and load_tokens + size > PER_LOAD_TOKENS):
            res.later.append(name)
            continue
        over_count = cap_count is not None and len(session_names) + 1 > cap_count
        over_tokens = cap_tokens is not None and session_tokens + size > cap_tokens
        if over_count or over_tokens:
            res.full = True
            res.later.append(name)
            continue
        res.added.append(spec)
        load_tokens += size
        session_tokens += size
        session_names.append(name)
    return res


# ── 給 AI 的字 ─────────────────────────────────────────────────────────

def confusable_lines(unit: Unit, all_units: Sequence[Unit]) -> List[str]:
    """同一組容易混淆的（agent.confusable 一樣）：每個一行＋「分不清就問」。只有自己一個＝[]。"""
    if not unit.confusable:
        return []
    group = [u for u in all_units if u.confusable == unit.confusable]
    if len(group) < 2:
        return []
    lines = ["〔這幾個容易搞混〕"]
    for u in group:
        text = u.index + (f"（不是：{u.avoid}）" if u.avoid else "")
        lines.append(f"- {u.name}（{u.title}）：{text}" if text else f"- {u.name}（{u.title}）")
    lines.append(CONFUSABLE_TAIL)
    return lines


def load_note(res: LoadResult, unit: Unit) -> str:
    """結果最後的系統說明（載入了什麼、什麼沒載入）。"""
    parts = []
    if res.added:
        parts.append("已載入工具：" + "、".join(t.name for t in res.added) + "。下一步可以直接呼叫。")
    if res.already:
        parts.append("已經在清單裡：" + "、".join(res.already) + "。")
    if res.later:
        if res.full:
            parts.append("這段對話載入的工具已經太多，這幾個沒有載入：" + "、".join(res.later) + "。先把目前的事做完。")
        else:
            parts.append("一次載入有上限，這幾個還沒載入：" + "、".join(res.later)
                         + f"。要用它們，再呼叫一次 skill_read(name=\"{unit.name}\")。")
    return "〔" + " ".join(parts) + "〕" if parts else ""


def result_text(unit: Unit, body: str, res: LoadResult, all_units: Sequence[Unit]) -> str:
    head = confusable_lines(unit, all_units)
    note = load_note(res, unit)
    return "\n\n".join(x for x in ("\n".join(head), body, note) if x)


def again_text(unit: Unit, topic: str, res: LoadResult) -> str:
    """同一輪再讀同一份：只回短句（說明在上面），有下一批就載入下一批。"""
    what = f"{unit.name} 的 {topic} 這一章" if topic else unit.name
    return f"（{what}這一輪已經讀過，說明在上面。）" + load_note(res, unit)


def busy_text(unit: Unit) -> str:
    return (f"（這一輪已經載入 {PER_TURN_LOADS} 次技能，{unit.name} 的工具這一輪不再載入。"
            "先用已經有的工具把事情做完，或告訴使用者還差什麼。）")


def not_loaded(tool: str, all_units: Sequence[Unit], usable: Iterable[str]) -> str:
    """叫了還沒載入的工具：不執行。這個人這一輪用得到（usable＝全集的名字：權限、私人、健康都過了）而且讀某一份載得到
    ＝「先讀 skill X」；其他（沒權限、私人、載入範圍外、不存在）＝跟沒有這個工具一樣，名字與歸屬都不透露。"""
    if tool not in set(usable):
        return f"沒有 {tool} 這個工具（或你不能用）。"
    for u in all_units:
        if u.declares(tool):
            return (f"沒有執行：{tool} 還沒載入。先呼叫 skill_read(name=\"{u.name}\")，"
                    "讀了它的工具才會出現在清單裡，再照說明呼叫。")
    return f"沒有 {tool} 這個工具（或你不能用）。"


# ── 靜態檢查（doctor、測試） ─────────────────────────────────────────────

def problems(entries: Sequence) -> List[str]:
    """宣告的問題：載入的工具不存在、also 指到沒有的工具、also 指到私人工具（遠端來源永遠載不到）、
    整組超過一次能載入的量又沒寫 agent.tools／主題、有指令不在任何載入範圍、confusable 只有自己一個。
    不寫進 AI 的字，只給人看。"""
    all_tools = {c["tool"] for e in entries for c in e.commands}
    # 只看 pack.json 的時候（doctor），kind=python 的指令寫在程式裡、還不知道：那幾組不檢查，免得誤報
    unknown = {e.group for e in entries if getattr(e, "kind", "") == "python" and not e.commands}
    private = {e.group: e.name for e in entries if getattr(e, "remote", True) is False and e.group}
    labels: Dict[str, List[str]] = {}
    out: List[str] = []
    for e in entries:
        mine = {c["tool"] for c in e.commands}
        for t in list(getattr(e, "load_tools", []) or []) + [x for v in (getattr(e, "topic_tools", {}) or {}).values()
                                                            for x in v]:
            if t not in mine and e.group not in unknown:
                out.append(f"{e.name}：agent.tools 的 {t} 不是它的指令")
        for t in getattr(e, "also", []) or []:
            group = t.split(SEP, 1)[0]
            if t not in all_tools and group not in unknown:
                out.append(f"{e.name}：agent.also 的 {t} 找不到（沒裝那個工具，或名字寫錯）")
            elif group in private and private[group] != e.name:
                out.append(f"{e.name}：agent.also 的 {t} 是私人工具（{private[group]}），遠端的 AI 來源讀這一份時載不到它")
        declared = list(getattr(e, "load_tools", []) or [])
        if declared:
            reach = set(declared) | {x for v in (getattr(e, "topic_tools", {}) or {}).values() for x in v}
            left = sorted(mine - reach)
            if left:
                out.append(f"{e.name}：{'、'.join(left)} 不在 agent.tools 或任何主題的 tools 裡"
                           "（讀說明書載不到它，小模型只有字面相似挑中時才叫得到）")
        if len(mine) > PER_LOAD_TOOLS and not getattr(e, "load_tools", None):
            out.append(f"{e.name}：有 {len(mine)} 個指令，一次只能載入 {PER_LOAD_TOOLS} 個；"
                       "建議在 agent.tools 寫最常用的，或用說明書主題分章")
        if getattr(e, "confusable", ""):
            labels.setdefault(e.confusable, []).append(e.name)
    for label, names in sorted(labels.items()):
        if len(names) < 2:
            out.append(f"{names[0]}：agent.confusable「{label}」只有它自己（要跟容易搞混的工具寫同一個）")
    return out


def remote_note(names: Sequence[str]) -> str:
    """doctor 一行：哪些私人工具不給遠端來源（只列名字）。"""
    if not names:
        return ""
    return "私人工具（agent.remote=false，遠端的 AI 來源預設看不到）：" + "、".join(names) + \
        "；要給遠端用，把名字寫進 config 的 agent.remote_skills"


def log_dropped(dropped: Sequence[Tuple[str, str]]) -> None:
    if dropped:
        logging.info("[AGENT] skill load: dropped %d least-used skill load(s) at the turn boundary", len(dropped))
