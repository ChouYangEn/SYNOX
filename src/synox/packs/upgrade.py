"""
pack 升級與退回（SDK P6）。同名的 pack 再裝一次＝升級：

    stage(...)                         跟一般安裝一樣：第 1、2 關（admin.stage）
    staged_upgrade(token, …)           已經裝了同名的 → 跟裝著的版本比對，回「改了什麼」報告（沒裝過回 None）
    （給人看報告、按「確認升級」）
    upgrade_staged(token, …)           再跑一次 1、2 關、檔案跟看報告時一樣、版本要比裝著的新
                                       → 舊資料夾搬到 packs/_removed/<name>-<版本>-<時間>（旁邊留一份舊的鎖）
                                       → 新的搬進 packs/ → 第 3 關：packs.lock 換成新的
                                       → （呼叫的人）環境要建／重建就跟全新安裝一樣 admin.build_env
    rollback(name, …)                  `python -m synox packs rollback <name>`：_removed 裡最近一份搬回、鎖改回舊的；
                                       舊版的環境對不上就提示重建（不自動建）

環境（runtime.python／node = auto）：報告裡的 env（env_change）＝新版要環境，而且舊版不用環境、或 requires.pip／
package-lock.json 跟舊版不同、或現在的 data/envs/<name>/ 對不上 → 確認升級後建（失敗不退回升級，doctor 會說）。

「改了什麼」：新增／移除的 command（cli 的 commands、mcp 的 tools_allow；python pack 的指令寫在程式裡，比不出來）；
effect 變寬（READ→WRITE→DANGER）、capabilities 新增、執行方式（kind、runtime、cli.argv／python／cwd／env、python.module）
或 auth 改動、access 變寬、多要密鑰環境變數、新加網頁面板、surfaces 多了 channel、data 變寬（none → user → shared）、
trust（擁有者這次選的，跟舊鎖不同；不在 pack.json）、publisher 改了、mcp.schema_tools 多了工具（巢狀參數給 AI）、
agent.promises 新增或改了、agent.always 新加或改了、agent.load 變成 always（agent_changes，ADR 0030）、
schedule／on 新增或改了指令、參數、時間、觸發（automation_changes，ADR 0061）
——這些 alert=True，畫面上用紅字標出來。第三方信任的新版寫了 agent.always／load=always＝不升級。
容器（S2）：runtime.container 改了（映像 digest、network、resources、mounts、user…）＝「執行方式改了」紅字；
network false → true、映像換了另外各一行紅字；原本用容器、升級後不用（新版不再提供或這次選 host）＝紅字。
執行環境沒選＝沿用舊鎖的 runtime.mode（舊的沒寫、新版有提供容器＝container）。
T2（SDK P7，packs/tier.py）：T1 → T2、新增 exec、可執行的東西變多、publisher 變了 → 紅字，而且要重新輸入發行者
（report["tier"]["needs_publisher"]；upgrade_staged 的 trust_publisher）；都沒有＝沿用舊鎖的 trusted_publisher。

版本：新版本要是 semver（1.2.3、1.2.3-beta.1），而且要比裝著的大；一樣或比較小就拒絕，除非明確選「降級」（allow_downgrade）。

資料不在 pack 資料夾裡（data/<name>.json.enc、{user_data_dir}/<name>/），升級、退回都不會動到；
資料格式要不要升級是 pack 自己的事（docs/pack-format.md「升級」）。
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import time
from typing import Dict, List, Optional, Tuple

from synox.packs import lock as pack_lock
from synox.packs.manifest import Manifest, ManifestError, read, secret_env_names

# SemVer 2.0.0（docs/versioning.md §1）：預覽版的每一段是「沒有前導 0 的數字」或「含字母／- 的字」（alpha.01 不算）；
# +build 是非空的段，比較時不看
_PRE_ID = r"(?:0|[1-9]\d*|\d*[A-Za-z-][0-9A-Za-z-]*)"
SEMVER_RE = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
                       rf"(?:-({_PRE_ID}(?:\.{_PRE_ID})*))?(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?$")
EFFECT_RANK = {"READ": 0, "WRITE": 1, "DANGER": 2}
ACCESS_RANK = {"owner": 0, "member": 1, "everyone": 2}
SIDECAR = ".lock.json"                    # _removed/<資料夾>.lock.json：搬走時那一份的鎖（退回時改回去）
UPGRADE, SAME, DOWNGRADE, INVALID = "upgrade", "same", "downgrade", "invalid"
_TS = r"(?P<ts>\d{8}-\d{6})(?:-(?P<n>\d+))?"


# ── 版本 ───────────────────────────────────────────────────────────────

def semver_key(version: str) -> Optional[tuple]:
    """SemVer 2.0.0 的排序鍵：X.Y.Z 按數值比；正式版 > 同號的預覽版；預覽版逐段比（數字段按數值、數字段 < 文字段、
    文字段照 ASCII，所以 alpha < beta < rc；前面都一樣時段數少的較舊）；`+build` 不看。不是 semver 回 None。"""
    m = SEMVER_RE.match(str(version or "").strip())
    if m is None:
        return None
    pre = m.group(4)
    if pre is None:
        tail: tuple = (1,)
    else:
        tail = (0,) + tuple((0, int(p), "") if p.isdigit() else (1, 0, p) for p in pre.split("."))
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)), tail)


def compare_versions(installed: str, new: str) -> Tuple[str, str]:
    """(upgrade｜same｜downgrade｜invalid, 給人看的一句話)。"""
    new_k, old_k = semver_key(new), semver_key(installed)
    if new_k is None:
        return INVALID, f"新版本 {new!r} 不是 semver（要像 1.2.3 或 1.2.3-beta.1），比不出新舊"
    if old_k is None:
        return INVALID, f"裝著的版本 {installed!r} 不是 semver，比不出新舊"
    if new_k > old_k:
        return UPGRADE, f"{installed} → {new}（升級）"
    if new_k == old_k:
        return SAME, f"版本一樣（都是 {new}）：要重裝同一版，得明確選「降級／重裝」"
    return DOWNGRADE, f"{new} 比裝著的 {installed} 舊：這是降級，得明確選「降級」才會換"


# ── 改了什麼 ───────────────────────────────────────────────────────────

def commands_of(m: Manifest) -> Optional[Dict[str, str]]:
    """{command 名字: effect}；python pack（指令寫在程式裡）回 None。"""
    if m.kind == "cli":
        return {c.get("name"): (c.get("effect") or "READ") for c in m.commands if isinstance(c, dict)}
    if m.kind == "mcp":
        return dict((m.mcp or {}).get("effects") or {})
    if m.kind == "connector":
        return {}
    return None


def _runtime_of(m: Manifest) -> Dict[str, object]:
    cli = m.cli or {}
    return {"kind": m.kind, "runtime": m.runtime or {}, "cli.argv": cli.get("argv") or [],
            "cli.python": cli.get("python") or "", "cli.cwd": cli.get("cwd") or "",
            "cli.env": cli.get("env") or {}, "python.module": (m.python or {}).get("module", "") if m.kind == "python"
            else "", "python.package": bool((m.python or {}).get("package")) if m.kind == "python" else False,
            "mcp.url": (m.mcp or {}).get("url", ""), "mcp.transport": (m.mcp or {}).get("transport", ""),
            "mcp.argv": (m.mcp or {}).get("argv") or [], "mcp.cwd": (m.mcp or {}).get("cwd") or "",
            "mcp.env": (m.mcp or {}).get("env") or {}}


def _short(value) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, sort_keys=True)
    text = text or "（沒有）"
    return text if len(text) <= 120 else text[:117] + "…"


def diff_manifests(old: Manifest, new: Manifest) -> List[dict]:
    """裝著的 → 新的：[{"kind", "text", "alert"}…]；alert=True 的要醒目（紅字）。"""
    out: List[dict] = []

    def add(kind: str, text: str, alert: bool) -> None:
        out.append({"kind": kind, "text": text, "alert": alert})

    old_cmds, new_cmds = commands_of(old), commands_of(new)
    if old_cmds is None or new_cmds is None:
        if new.kind == "python" or old.kind == "python":
            add("commands", "python pack 的指令寫在程式裡，比不出新增／移除了哪些（看下面的檔案差異與掃描報告）", False)
    else:
        for name in sorted(set(new_cmds) - set(old_cmds)):
            eff = new_cmds[name]
            add("command_added", f"新增 command {name}（{eff}）", eff != "READ")
        for name in sorted(set(old_cmds) - set(new_cmds)):
            add("command_removed", f"移除 command {name}", False)
        for name in sorted(set(old_cmds) & set(new_cmds)):
            a, b = old_cmds[name], new_cmds[name]
            if a == b:
                continue
            wider = EFFECT_RANK.get(b, 2) > EFFECT_RANK.get(a, 2)
            add("effect", f"command {name} 的 effect {a} → {b}" + ("（變寬）" if wider else "（變窄）"), wider)
    if old.kind == "mcp" or new.kind == "mcp":
        old_nested = set((old.mcp or {}).get("schema_tools") or ())
        for name in sorted(set((new.mcp or {}).get("schema_tools") or ()) - old_nested):
            add("schema_mode", f"工具 {name} 改成 schema 模式（巢狀參數照 inputSchema 給 AI）", True)
    for cap in new.capabilities:
        if cap not in old.capabilities:
            add("capability_added", f"新增能力 {cap}", True)
    for cap in old.capabilities:
        if cap not in new.capabilities:
            add("capability_removed", f"不再要能力 {cap}", False)
    a_rt, b_rt = _runtime_of(old), _runtime_of(new)
    for key in a_rt:
        if a_rt[key] != b_rt[key]:
            add("runtime", f"執行方式改了：{key} {_short(a_rt[key])} → {_short(b_rt[key])}", True)
    if (old.auth_info or {}) != (new.auth_info or {}):
        add("auth", f"帳號設定（auth）改了：{_short(old.auth_info or {})} → {_short(new.auth_info or {})}", True)
    added_env = [n for n in secret_env_names(new) if n not in secret_env_names(old)]
    if added_env:
        add("secrets", "多要這些密鑰環境變數：" + "、".join(added_env), True)
    if old.access != new.access:
        wider = ACCESS_RANK.get(new.access, 2) > ACCESS_RANK.get(old.access, 2)
        add("access", f"誰能用 {old.access} → {new.access}" + ("（變寬）" if wider else "（變窄）"), wider)
    if new.web.get("panel") and not old.web.get("panel"):
        add("panel", "新加了網頁面板（工具頁的小畫面；SYNOX 會隔開它，但畫面裡的字是作者寫的）", True)
    if old.storage != new.storage:
        add("storage", f"資料存法 {old.storage} → {new.storage}", new.storage == "plain")
    if (old.publisher or "") != (new.publisher or ""):
        add("publisher", f"發行者 publisher {old.publisher or '（沒寫）'} → {new.publisher or '（沒寫）'}", True)
    out += scope_changes(old, new)
    out += agent_changes(old, new)
    out += automation_changes(old, new)
    return out


def automation_changes(old: Manifest, new: Manifest) -> List[dict]:
    """schedule／on 的變化（ADR 0061；到點以擁有者的身分跑 WRITE 指令）：新增、改了指令／參數／時間／觸發＝紅字。"""
    from synox.packs import automation as pack_automation
    return pack_automation.changes(getattr(old, "automation", None) or {}, getattr(new, "automation", None) or {})


def agent_changes(old: Manifest, new: Manifest) -> List[dict]:
    """agent 區塊的變化（ADR 0030）：新增或改了 promises（能背書未來的事）、新增或改了 agent.always、load 變成 always＝紅字；
    索引那一行、觸發字、說明書主題、相依改了＝一般字。"""
    a, b = getattr(old, "agent", None) or {}, getattr(new, "agent", None) or {}
    out: List[dict] = []
    old_promises, new_promises = a.get("promises") or {}, b.get("promises") or {}
    for name in sorted(new_promises):
        if old_promises.get(name) != new_promises[name]:
            out.append({"kind": "agent_promise", "alert": True,
                        "text": f"新增承諾：指令 {name} 成功後 AI 可以背書未來的事（{new_promises[name]}）"})
    for name in sorted(set(old_promises) - set(new_promises)):
        out.append({"kind": "agent_promise", "alert": False, "text": f"不再承諾：指令 {name}"})
    if (b.get("always") or "") != (a.get("always") or ""):
        if b.get("always"):
            out.append({"kind": "agent_always", "alert": True,
                        "text": f"每輪都進 AI 提示的那一段（agent.always）{'改了' if a.get('always') else '新加了'}："
                                + _short(b["always"])})
        else:
            out.append({"kind": "agent_always", "alert": False, "text": "拿掉了 agent.always"})
    if b.get("load") == "always" and a.get("load") != "always":
        out.append({"kind": "agent_load", "alert": True, "text": "載入方式改成 always（每輪都給 AI 這個工具的規格）"})
    elif (a.get("load") or "on_trigger") != (b.get("load") or "on_trigger"):
        out.append({"kind": "agent_load", "alert": False,
                    "text": f"載入方式 {a.get('load') or 'on_trigger'} → {b.get('load') or 'on_trigger'}"})
    if (a.get("index") or "") != (b.get("index") or ""):
        out.append({"kind": "agent_index", "alert": False, "text": f"AI 能力清單那一行：{_short(b.get('index') or '（用 summary）')}"})
    if list(a.get("triggers") or []) != list(b.get("triggers") or []):
        out.append({"kind": "agent_triggers", "alert": False,
                    "text": "觸發字：" + ("、".join(b.get("triggers") or []) or "（沒有）")})
    if sorted(a.get("topics") or {}) != sorted(b.get("topics") or {}):
        out.append({"kind": "agent_topics", "alert": False,
                    "text": "說明書主題：" + ("、".join(sorted(b.get("topics") or {})) or "（沒有）")})
    # 讀說明書就載入工具（docs/adr/0056）：載入範圍伸進別組（also 新增）、私人改成可以給遠端＝紅字；其他一般字
    new_also = [t for t in (b.get("also") or []) if t not in (a.get("also") or [])]
    if new_also:
        out.append({"kind": "agent_also", "alert": True,
                    "text": "讀說明書時另外載入別組的工具：" + "、".join(new_also)})
    if a.get("remote") is False and b.get("remote") is not False:
        out.append({"kind": "agent_remote", "alert": True,
                    "text": "不再標私人（agent.remote）：之後遠端的 AI 來源也看得到這個工具"})
    elif b.get("remote") is False and a.get("remote") is not False:
        out.append({"kind": "agent_remote", "alert": False, "text": "標成私人（agent.remote=false）：預設不給遠端的 AI 來源"})
    if list(a.get("tools") or []) != list(b.get("tools") or []) or \
            (a.get("topic_tools") or {}) != (b.get("topic_tools") or {}):
        out.append({"kind": "agent_tools", "alert": False,
                    "text": "讀說明書時載入的工具：" + ("、".join(b.get("tools") or []) or "（整組）")})
    for key, label in (("packs", "相依的工具"), ("system", "要的系統能力")):
        before, after = (old.requires or {}).get(key) or [], (new.requires or {}).get(key) or []
        if before != after:
            out.append({"kind": f"requires_{key}", "alert": False,
                        "text": f"{label}：{'、'.join(map(str, after)) or '（沒有）'}"})
    return out


def tier_change(old: Manifest, new: Manifest, old_lock: Optional[dict], info: dict) -> dict:
    """升級的信任層級那一段（packs/tier.py）：{"tier", "old_tier", "reconfirm": [原因…], "needs_publisher",
    "publisher", "warning_lines", "changes": [alert…]}。reconfirm 不是空的＝要重新輸入發行者（--trust-publisher）。"""
    from synox.packs import tier as pack_tier
    reasons = pack_tier.reconfirm_reasons(old_lock, old, new, info)
    old_tier = (old_lock or {}).get("tier") or ""
    changes = []
    if info["tier"] == pack_tier.T2 and old_tier and old_tier != pack_tier.T2:
        changes.append({"kind": "tier", "text": f"信任層級 {old_tier} → T2（新版會執行掃不到內容的東西）", "alert": True})
    for r in reasons:
        if not r.startswith("發行者變了"):           # 發行者的變化 diff_manifests 已經列了
            changes.append({"kind": "t2", "text": r, "alert": True})
    return {**info, "old_tier": old_tier, "reconfirm": reasons, "needs_publisher": bool(reasons),
            "trusted_publisher": (old_lock or {}).get("trusted_publisher", ""),
            "warning_lines": pack_tier.warning_lines(info) if reasons else [], "changes": changes}


# ── 權限宣告與信任（PERM-2） ───────────────────────────────────────────

DATA_RANK = {"none": 0, "user": 1, "shared": 2}
SURFACE_RANK = {"dm": 0, "channel": 1}


def scope_changes(old: Manifest, new: Manifest) -> List[dict]:
    """surfaces／data 的變化：變寬（多了 channel；none → user → shared）alert=True。"""
    out: List[dict] = []
    a, b = list(getattr(old, "surfaces", ["dm"])), list(getattr(new, "surfaces", ["dm"]))
    if a != b:
        wider = max(SURFACE_RANK.get(s, 1) for s in b) > max(SURFACE_RANK.get(s, 1) for s in a)
        out.append({"kind": "surfaces", "text": f"在哪裡用 {'＋'.join(a)} → {'＋'.join(b)}"
                    + ("（變寬：可以在頻道裡用了）" if wider else "（變窄）"), "alert": wider})
    da, db = getattr(old, "data", "none"), getattr(new, "data", "none")
    if da != db:
        wider = DATA_RANK.get(db, 2) > DATA_RANK.get(da, 2)
        out.append({"kind": "data", "text": f"資料歸屬 data {da} → {db}" + ("（變寬）" if wider else "（變窄）"),
                    "alert": wider})
    out += caller_changes(old, new)
    out += app_changes(old, new)
    return out


def app_changes(old: Manifest, new: Manifest) -> List[dict]:
    """web.app 的變化（工具服務，ADR 0024 §5）：新加畫面、多了動作或匯出、動作變危險、可以從手機用＝紅字；拿掉的＝一般字。"""
    a = (getattr(old, "web", None) or {}).get("app") or None
    b = (getattr(new, "web", None) or {}).get("app") or None
    out: List[dict] = []

    def add(kind: str, text: str, alert: bool) -> None:
        out.append({"kind": kind, "text": text, "alert": alert})

    if a is None and b is None:
        return out
    if a is None:
        add("app", "新加了完整的網頁畫面（工具服務）", True)
    elif b is None:
        add("app", "拿掉了網頁畫面", False)
        return out
    old_actions = dict((a or {}).get("actions") or {})
    for name, eff in sorted((b.get("actions") or {}).items()):
        if name not in old_actions:
            add("app_action_added", f"畫面多了動作 {name}（{eff.upper()}）", True)
        elif old_actions[name] != eff:
            wider = EFFECT_RANK.get(eff.upper(), 2) > EFFECT_RANK.get(old_actions[name].upper(), 2)
            add("app_effect", f"畫面動作 {name} 的危險程度 {old_actions[name].upper()} → {eff.upper()}", wider)
    for name in sorted(set(old_actions) - set(b.get("actions") or {})):
        add("app_action_removed", f"畫面拿掉了動作 {name}", False)
    old_exports = set((a or {}).get("exports") or ())
    for name in b.get("exports") or []:
        if name not in old_exports:
            add("app_export_added", f"畫面多了匯出 {name}", True)
    for name in sorted(old_exports - set(b.get("exports") or ())):
        add("app_export_removed", f"畫面拿掉了匯出 {name}", False)
    if b.get("remote") and not (a or {}).get("remote"):
        add("app_remote", "這個工具的畫面變成可以從手機用（要你另外打開手機入口）", True)
    elif a and a.get("remote") and not b.get("remote"):
        add("app_remote", "這個工具的畫面不再能從手機用", False)
    return out


def caller_changes(old: Manifest, new: Manifest) -> List[dict]:
    """callers／stepup 的變化（ADR 0025 §3）：拿掉或放寬一條＝紅字；新增或收緊＝一般字。"""
    out: List[dict] = []
    a, b = dict(getattr(old, "callers", {}) or {}), dict(getattr(new, "callers", {}) or {})
    for name in sorted(set(a) | set(b)):
        before, after = set(a.get(name) or ()), set(b.get(name) or ())
        if name not in b:
            out.append({"kind": "callers", "text": f"指令 {name} 原本只收 {'、'.join(sorted(before))}，新版拿掉了限制（變寬）",
                        "alert": True})
        elif name not in a:
            out.append({"kind": "callers", "text": f"指令 {name} 新版只收 {'、'.join(sorted(after))}（收緊）",
                        "alert": False})
        elif before != after:
            wider = bool(after - before)
            out.append({"kind": "callers", "text": f"指令 {name} 收誰叫：{'、'.join(sorted(before))} → "
                        f"{'、'.join(sorted(after))}" + ("（變寬）" if wider else "（收緊）"), "alert": wider})
    sa, sb = set(getattr(old, "stepup", []) or ()), set(getattr(new, "stepup", []) or ())
    for name in sorted(sa - sb):
        out.append({"kind": "stepup", "text": f"指令 {name} 原本一定要先解鎖，新版不用了（變寬）", "alert": True})
    for name in sorted(sb - sa):
        out.append({"kind": "stepup", "text": f"指令 {name} 新版一定要先解鎖（收緊）", "alert": False})
    return out


def trust_change(installed: Optional[str], chosen: Optional[str]) -> Optional[dict]:
    """擁有者這次選的 trust 跟裝著那一份的鎖不一樣 → 一筆 alert（不管哪個方向都標紅）；沒選或一樣回 None。"""
    if chosen is None:
        return None
    before = installed or "（未鎖定）"
    if before == chosen:
        return None
    return {"kind": "trust", "text": f"信任 trust {before} → {chosen}", "alert": True}


def env_change(old: Manifest, new: Manifest, data_dir: Optional[str]) -> dict:
    """升級時環境（runtime.python／node = auto，packs/envs.py）要不要建／重建——跟安裝報告的「要建環境」同一份清單
    （EnvPlan.to_dict），另外加：
      needed   確認升級之後要建：新版要環境，而且（舊版不用環境｜requires.pip／package-lock.json 跟舊版不同｜
               現在的 data/envs/<name>/ 沒建好或對不上新版）
      rebuild  data/envs/<name>/ 已經有東西（重建）；reason 一句人話；keep＝新版要環境、但沿用現在的（不用重建）
    只看、不跑。"""
    from synox.packs import envs
    out = envs.builder(data_dir).plan(new).to_dict()
    needed, reason = False, ""
    if envs.needs_env(new):
        state = envs.read_state(data_dir, new.name)
        if not envs.needs_env(old):
            needed, reason = True, "舊版不用建環境，新版要"
        elif envs.spec_of(old) != envs.spec_of(new):
            needed, reason = True, "套件清單（requires.pip／package-lock.json）跟舊版不同"
        elif state.get("state") != envs.OK or state.get("spec") != envs.spec_of(new):
            needed, reason = True, "現在的環境沒建好或跟 pack.json 對不上"
        rebuild = needed and bool(state)
    else:
        rebuild = False
    out.update(needed=needed, rebuild=rebuild, reason=reason, keep=envs.needs_env(new) and not needed)
    if not needed:
        out["text"] = ""
    return out


def runtime_choice(data_dir: str, new: Manifest, chosen: Optional[str] = None) -> Tuple[Optional[str], Optional[str]]:
    """升級後的執行環境（S2）：(裝著那一份的 runtime.mode｜None, 升級後的 container｜host｜None＝新版沒有容器、不寫)。
    chosen（擁有者這次選的）優先；沒選＝沿用舊的；舊的沒寫＝新版有提供容器就 container。新版沒有容器＝一律 host。"""
    from synox.packs import admin
    installed = pack_lock.runtime_mode(data_dir, new.name)
    if not admin.offers_container(new):
        if chosen == "container":
            raise admin.PackAdminError(f"{new.name} 的新版沒有提供容器（runtime.container），只能選 host")
        return installed, ("host" if installed else None)
    if chosen is not None:
        return installed, admin.check_runtime(new, chosen)
    return installed, installed or "container"


def runtime_changes(old: Manifest, new: Manifest, installed: Optional[str], after: Optional[str]) -> List[dict]:
    """升級報告的執行環境那幾行：用容器 → 不用＝紅字；新版開始提供容器＝一般；容器宣告改了的紅字由 diff_manifests 的 runtime 那行列。"""
    from synox.packs import admin
    out: List[dict] = []
    if installed == "container" and after != "container":
        why = "新版不再提供容器" if not admin.offers_container(new) else "這次選了不用容器"
        out.append({"kind": "runtime_mode", "text": f"執行環境 容器 → 直接在這台跑（{why}）", "alert": True})
    elif after == "container" and installed != "container":
        out.append({"kind": "runtime_mode", "text": "執行環境 → 用容器（新版提供 runtime.container；--runtime host 可以不用）",
                    "alert": False})
    old_c = (old.runtime or {}).get("container") or {}
    new_c = (new.runtime or {}).get("container") or {}
    if old_c and new_c:
        if new_c.get("network") and not old_c.get("network"):
            out.append({"kind": "container", "text": "容器的 network false → true（容器裡可以連外了）", "alert": True})
        if (new_c.get("image"), new_c.get("base")) != (old_c.get("image"), old_c.get("base")):
            out.append({"kind": "container", "text": "容器映像換了（digest 不同）：新的映像要先照 digest 拉好", "alert": True})
    return out


def data_changes(old: Manifest, new: Manifest, data_dir: Optional[str]) -> List[dict]:
    """資料版本（ADR 0044，synox/datastore/packdata.py）：新版要把資料從 N 升到 M（不是紅字：SYNOX 在新版第一次啟動前做，
    先備份、失敗還原）；新版認得的資料版本比現在的舊（退回舊版、或新版拿掉了 data_schema）＝紅字。只看宣告，不執行工具的程式。"""
    from synox.datastore import packdata
    note = packdata.plan_text(getattr(old, "data_schema", None) or {}, getattr(new, "data_schema", None) or {},
                              data_dir or "", new.name) if data_dir else None
    return [{"kind": "data", "text": note["text"], "alert": note["alert"]}] if note else []


def signature_changes(old_sig: Optional[dict], new_sig: Optional[dict]) -> List[dict]:
    """簽章的變化（ADR 0028 §3.1）：舊鎖的 signature → 這一版驗出來的。紅字＝以前是官方現在不是、作者的鑰匙換了、
    以前有簽章現在沒有。invalid 不會走到這裡（stage／upgrade_staged 先拒了）。"""
    from synox.packs import lock as _lock
    from synox.packs import signing
    before = _lock.signature_of({"signature": old_sig})
    after = _lock.signature_of({"signature": new_sig})
    a, b = before["status"], after["status"]
    out: List[dict] = []

    def add(text: str, alert: bool) -> None:
        out.append({"kind": "signature", "text": text, "alert": alert})

    if a == signing.OFFICIAL:
        if b == signing.OFFICIAL:
            add(signing.LABELS[signing.OFFICIAL], False)
        else:
            add("以前是官方的，這一版不是官方", True)
    elif a == signing.AUTHOR:
        if b == signing.AUTHOR:
            same = (before["public_key"] == after["public_key"]) if before["public_key"] and after["public_key"] \
                else before["key_id"] == after["key_id"]
            if same:
                add("作者簽章：鑰匙跟第一次裝的一樣", False)
            else:
                add("簽章的鑰匙跟第一次裝的不一樣（可能換人做了，或有人冒名）", True)
        elif b == signing.OFFICIAL:
            add("這一版有官方簽章了", False)
        else:
            add("以前有作者簽章，這一版沒有", True)
    elif b in (signing.AUTHOR, signing.OFFICIAL):
        add("這一版有簽章了", False)
    return out


def report_for(old: Manifest, old_folder: str, new: Manifest, new_hashes: Dict[str, str],
               data_dir: str, trust: Optional[str] = None, report=None, runtime: Optional[str] = None,
               signature: Optional[dict] = None) -> dict:
    """trust：擁有者這次選的（None＝還沒選：報告只給 installed_trust，畫面自己比）。
    report：新版的掃描報告（有就用它的掃不到內容清單；沒給現算）。runtime：這次選的 container｜host（None＝沿用）。
    signature：新版驗出來的簽章（signing.SignatureResult.lock_block()；None＝當作沒有簽章）；跟舊鎖的比（ADR 0028 §3.1）。"""
    from synox.packs import tier as pack_tier
    status, message = compare_versions(old.version, new.version)
    try:
        old_hashes = pack_lock.hash_files(old_folder)
    except OSError:
        old_hashes = {}
    lock_state, _changes = pack_lock.verify(data_dir, old.name, old_folder)
    installed_signature = pack_lock.signature_of(pack_lock.entry(data_dir, old.name))
    new_signature = pack_lock.signature_of({"signature": signature})
    changes = signature_changes(installed_signature, new_signature)
    changes += diff_manifests(old, new)
    installed_trust = pack_lock.trust_of(data_dir, old.name)
    moved = trust_change(installed_trust, trust)
    if moved:
        changes.append(moved)
    t2 = tier_change(old, new, pack_lock.entry(data_dir, old.name), pack_tier.assess(new, report))
    changes += t2["changes"]
    installed_runtime, after_runtime = runtime_choice(data_dir, new, runtime)
    changes += runtime_changes(old, new, installed_runtime, after_runtime)
    warned = warnings_change(pack_lock.entry(data_dir, old.name), new)          # 標記警告（ADR 0041）
    changes += warned["changes"]
    changes += data_changes(old, new, data_dir)                                 # 資料版本（ADR 0044）
    return {"name": new.name, "pack_warnings": warned, "installed_version": old.version, "new_version": new.version,
            "version_status": status, "version_ok": status == UPGRADE, "version_message": message, "changes": changes,
            "can_force": status != UPGRADE and semver_key(new.version) is not None,   # 可以明確選「降級／重裝」
            "alerts": sum(1 for c in changes if c["alert"]), "files": pack_lock.diff(old_hashes, new_hashes)[:50],
            "installed_lock": lock_state, "env": env_change(old, new, data_dir),
            "installed_trust": installed_trust, "trust": trust or installed_trust or pack_lock.DEFAULT_TRUST,
            "tier": t2, "installed_runtime": installed_runtime, "runtime": after_runtime,
            "installed_signature": installed_signature, "signature": new_signature}


def warnings_change(old_lock: Optional[dict], new: Manifest) -> dict:
    """升級的標記警告那一段（ADR 0041）：{"accepted": 舊鎖確認過、新版還有的, "needs_accept": 還要確認的,
    "items": 新版全部的警告, "changes": [報告的一行…]}。舊鎖確認過的 code 沿用；新的 code 要再確認（--accept-warning）。"""
    from synox.packs import packwarn
    before = packwarn.accepted_of(old_lock)
    now = packwarn.codes(new.warnings)
    accepted = [c for c in before if c in now]
    needs = [c for c in now if c not in accepted]
    changes = [{"kind": "warnings", "text": f"新的警告要你確認：{c}（{packwarn.line(w)}）", "alert": True}
               for w in new.warnings for c in [w["code"]] if c in needs]
    gone = [c for c in before if c not in now]
    if gone:
        changes.append({"kind": "warnings", "text": "這一版拿掉了警告：" + "、".join(gone), "alert": False})
    return {"accepted": accepted, "needs_accept": needs, "items": packwarn.for_agent(new.warnings),
            "problems": list(new.warning_problems), "changes": changes}


def installed_manifest(packs_dir: str, name: str) -> Optional[Tuple[Manifest, str]]:
    """packs/<name> 裝著的那一份 (manifest, 資料夾)；沒裝回 None。pack.json 壞了也當作有裝（版本 ?）。"""
    folder = os.path.join(packs_dir, name)
    if not os.path.exists(folder):
        return None
    try:
        return read(folder), folder
    except ManifestError:
        return Manifest(name=name, title=name, summary="", version="?", kind="?", folder=folder), folder


def staged_upgrade(token: str, data_dir: str, packs_dir: str, trust: Optional[str] = None) -> Optional[dict]:
    """暫存中的那一份如果跟已經裝的同名：回升級報告；沒裝過回 None。trust＝這次要選的（跟舊鎖不同就標紅）。"""
    from synox.packs import admin
    root = admin._staged_root(token, data_dir)
    folder = os.path.join(root, "pack")
    try:
        new = read(folder, strict=True)
    except ManifestError as e:
        raise admin.PackAdminError(f"pack.json 不合（第 1 關）：{e}")
    found = installed_manifest(packs_dir, new.name)
    if found is None:
        return None
    old, old_folder = found
    from synox.packs.scan import scan
    try:
        exec_bits = admin.staged_meta(token, data_dir).get("exec_bits") or ()
    except admin.PackAdminError:
        exec_bits = ()
    from synox.packs import signing
    sig = signing.verify_folder(folder)
    return report_for(old, old_folder, new, pack_lock.hash_files(folder), data_dir,
                      trust=admin.official_trust(trust, sig.status),
                      report=scan(new, exec_bits), signature=sig.lock_block())


def format_upgrade(upg: dict) -> str:
    """升級報告 → 終端機的字；要醒目的前面標 🔴。"""
    lines = [f"🔁 這是升級：裝著的是 {upg.get('installed_version')}，新的是 {upg.get('new_version')}"]
    lines.append(("  ✅ " if upg.get("version_ok") else "  ⛔ ") + str(upg.get("version_message")))
    if upg.get("installed_lock") == pack_lock.TAMPERED:
        lines.append("  ⚠️ 裝著的那一份已經被改過（跟 packs.lock 不符）")
    lines.append("  改了什麼：" if upg.get("changes") else "  改了什麼：宣告沒有變")
    for c in upg.get("changes") or []:
        lines.append(("  🔴 " if c.get("alert") else "  · ") + c["text"])
    files = upg.get("files") or []
    if files:
        lines.append("  檔案：" + "、".join(files[:20]) + ("…" if len(files) > 20 else ""))
    if upg.get("trust"):
        lines.append(f"  🔑 信任：裝著的是 {upg.get('installed_trust') or '（未鎖定）'}，升級後 {upg['trust']}"
                     "（終端機 --trust 改）")
    if upg.get("runtime"):
        names = {"container": "用容器", "host": "不用容器"}
        lines.append(f"  🧱 執行環境：裝著的是 {names.get(upg.get('installed_runtime'), '（沒選）')}，"
                     f"升級後 {names.get(upg['runtime'], upg['runtime'])}（終端機 --runtime container｜host 改）")
    lines += format_tier_upgrade(upg.get("tier") or {})
    lines += format_env(upg.get("env") or {}, upg.get("name") or "")
    lines.append("  資料（data/、使用者資料夾）不會動；資料格式要不要轉換由 pack 自己負責。")
    return "\n".join(lines)


def format_tier_upgrade(t2: dict) -> List[str]:
    """升級報告的 T2 那一段：要重新確認發行者 → 紅字＋怎麼確認；沿用舊的確認 → 一行。"""
    from synox.packs.admin import red
    if t2.get("tier") != "T2":
        return []
    if not t2.get("needs_publisher"):
        return [f"  🧩 T2：沿用之前確認過的發行者「{t2.get('trusted_publisher')}」（發行者、exec、可執行的東西都沒變多）"]
    out = [red("  🔴 T2：要重新確認發行者——" + "；".join(t2.get("reconfirm") or []))]
    out += [red(f"  🔴 {line}") for line in t2.get("warning_lines") or []]
    return out


def format_env(env: dict, name: str = "") -> List[str]:
    """升級報告的環境那一段（跟安裝報告 admin.format_summary 的「🧱 要建環境」同一個樣子）。"""
    where = f"data/envs/{name}/" if name else "data/envs/<pack>/"
    if env.get("keep"):
        return [f"  🧱 環境：套件清單跟舊版一樣，沿用 {where}（不重建）"]
    if not env.get("needed"):
        return []
    head = "要重建環境" if env.get("rebuild") else "要建環境"
    lines = [f"  🧱 {head}（按確認升級之後才建）：" + (env.get("reason") or "")]
    lines += [f"    · {line}" for line in env.get("lines") or []]
    lines.append(f"    （要網路，最多 10 分鐘；建在 {where}；失敗的話 pack 照樣升級好，doctor 會標「環境沒建好」）")
    lines += [f"    ⚠️ {p}" for p in env.get("problems") or []]
    return lines


# ── 搬到 _removed、退回 ────────────────────────────────────────────────

def removed_root(packs_dir: str) -> str:
    from synox.packs.admin import REMOVED
    return os.path.join(packs_dir, REMOVED)


def archive(folder: str, name: str, version: str, packs_dir: str, data_dir: Optional[str],
            now=None, reason: str = "upgrade") -> str:
    """packs/<name> → _removed/<name>-<版本>-<時間>；旁邊寫 <那個資料夾>.lock.json（搬走時的鎖，可能是 null）。
    不改 packs.lock（呼叫的人決定）。回搬到哪。"""
    dest_root = removed_root(packs_dir)
    os.makedirs(dest_root, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(now))
    base = f"{name}-{version}-{stamp}" if semver_key(version) is not None else f"{name}-{stamp}"
    dest, n = os.path.join(dest_root, base), 1
    while os.path.exists(dest) or os.path.exists(dest + SIDECAR):
        n += 1
        dest = os.path.join(dest_root, f"{base}-{n}")
    shutil.move(folder, dest)
    entry = pack_lock.entry(data_dir, name) if data_dir else None
    with open(dest + SIDECAR, "w", encoding="utf-8") as f:
        json.dump({"name": name, "version": version, "reason": reason, "lock": entry,
                   "archived_at": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(now))}, f, ensure_ascii=False)
    return dest


def _sidecar(path: str) -> dict:
    try:
        with open(path + SIDECAR, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def backups(name: str, packs_dir: str) -> List[dict]:
    """_removed 裡這個 pack 的舊版本，新的在前：[{"path", "version", "stamp", "reason"}…]。"""
    root = removed_root(packs_dir)
    if not os.path.isdir(root):
        return []
    pat = re.compile(rf"^{re.escape(name)}-(?:(?P<ver>\d+\.\d+\.\d+[0-9A-Za-z.+-]*)-)?{_TS}$")
    out = []
    for entry in os.listdir(root):
        m = pat.match(entry)
        path = os.path.join(root, entry)
        if m is None or not os.path.isfile(os.path.join(path, "pack.json")):
            continue
        side = _sidecar(path)
        out.append({"path": path, "version": m.group("ver") or side.get("version") or "",
                    "stamp": m.group("ts"), "n": int(m.group("n") or 1), "reason": side.get("reason", "remove")})
    out.sort(key=lambda b: (b["stamp"], b["n"]), reverse=True)
    return out


def _verified_staged(token: str, data_dir: str):
    """跟 admin.install_staged 一樣的再檢查：再跑 1、2 關、檔案跟看報告時一樣。回 (root, folder, m, report, hashes)。"""
    from synox.packs import admin
    root = admin._staged_root(token, data_dir)
    folder = os.path.join(root, "pack")
    meta = admin.staged_meta(token, data_dir)
    m, report, hashes, problems = admin.run_gates(folder, meta.get("exec_bits") or ())
    if problems:
        raise admin.GateRefused("拒裝（安全檢查沒過）：" + "；".join(problems[:12]),
                                admin.summary_of(m, report, hashes, problems))
    reviewed = meta.get("hashes") or {}
    if reviewed != hashes:
        raise admin.PackAdminError("暫存的檔案在你看報告之後被改過了，不裝（重新上傳一次）："
                                   + "、".join(pack_lock.diff(reviewed, hashes)[:10]))
    sig = admin.verified_signature(m, report, hashes, folder)          # ⛔ 被改過 → 拒（ADR 0028 §3.1）
    return root, folder, m, report, hashes, sig


def upgrade_staged(token: str, data_dir: str, packs_dir: str, approved_by=None, via: str = "web",
                   allow_downgrade: bool = False, now=None, trust: Optional[str] = None,
                   trust_publisher: Optional[str] = None, runtime: Optional[str] = None,
                   accept_warnings=None) -> dict:
    """按了「確認升級」：再檢查 → 版本要比較新（或 allow_downgrade）→ 舊的搬到 _removed → 新的搬進來 → 鎖換新。
    標記警告（ADR 0041）：舊鎖確認過的 code 沿用；新版多了的 code 要 accept_warnings，不然不升級。
    trust 沒給＝沿用舊鎖的（舊的沒鎖＝third-party）。
    T2（packs/tier.py）：發行者變了、新增 exec、可執行的東西變多、或舊的沒確認過 → 一定要 trust_publisher（跟新版
    pack.json 的 publisher 一字不差），不然丟錯；都沒有＝沿用舊鎖的 trusted_publisher。
    回 {"name", "from", "to", "backup", "report", "env"}；env＝report["env"]（needed＝要接著建環境：
    呼叫的人照全新安裝一樣叫 admin.build_env；建失敗不退回升級）。沒裝過同名的丟錯（用一般安裝）。"""
    from synox.packs import admin
    if trust is not None:
        trust = admin._trust(trust)
    root, folder, m, report, hashes, sig = _verified_staged(token, data_dir)
    trust = admin.official_trust(trust, sig.status)                    # 官方簽章＋沒選＝core（ADR 0057）
    found = installed_manifest(packs_dir, m.name)
    if found is None:
        raise admin.PackAdminError(f"還沒裝過 {m.name}，不是升級（用一般的「確認安裝」）")
    old, target = found
    upg = report_for(old, target, m, hashes, data_dir, trust=trust, report=report, runtime=runtime,
                     signature=sig.lock_block())
    trust = upg["trust"]
    if not upg["version_ok"] and not (allow_downgrade and upg["can_force"]):
        hint = "（真的要換，明確選「降級／重裝」）" if upg["can_force"] else ""
        raise admin.PackAdminError(f"不升級：{upg['version_message']}{hint}")
    from synox.packs import tier as pack_tier
    from synox.packs.manifest import agent_trust_problem
    refused = agent_trust_problem(m, trust, sig.status)  # 第三方寫了 agent.always／load=always（ADR 0030；官方簽章＝可信）
    if refused:
        raise admin.PackAdminError("不升級：" + refused)
    t2 = upg["tier"]
    previous = pack_lock.entry(data_dir, m.name)
    if t2["needs_publisher"] or (t2["tier"] == pack_tier.T2 and trust_publisher):
        refused = pack_tier.confirm_problem(t2, m, trust_publisher)
        if refused:
            raise admin.PackAdminError("不升級：" + refused + "（" + "；".join(t2["reconfirm"]) + "）"
                                       if t2["reconfirm"] else "不升級：" + refused)
    try:                                                 # 標記警告：官方＋警告拒、新的 code 沒確認不升級（ADR 0041）
        accepted = admin.warnings_gate(m, sig.status, accept_warnings, via, previous=previous)
    except admin.PackAdminError as e:
        raise admin.PackAdminError(str(e).replace("拒裝：", "不升級：", 1).replace("沒有啟用：", "不升級：", 1))
    fields = pack_tier.lock_fields(t2, trust_publisher if t2["tier"] == pack_tier.T2 else None, previous=previous)
    backup = archive(target, m.name, old.version, packs_dir, data_dir, now=now, reason="upgrade")
    try:
        shutil.move(folder, target)
    except Exception:
        if os.path.exists(target):
            shutil.rmtree(target, ignore_errors=True)
        shutil.move(backup, target)
        try:
            os.remove(backup + SIDECAR)
        except OSError:
            pass
        raise
    shutil.rmtree(root, ignore_errors=True)
    pack_lock.approve(data_dir, m, report, approved_by, via=via, hashes=hashes, folder=target, trust=trust,
                      tier_fields=fields, runtime=upg["runtime"], signature=sig.lock_block(),
                      accepted_warnings=accepted)
    logging.info("[PACKS] upgraded %s %s → %s (approved by %s via %s; old one in %s)",
                 m.name, old.version, m.version, approved_by, via, backup)
    return {"name": m.name, "from": old.version, "to": m.version, "backup": backup, "report": upg,
            "env": upg["env"]}


def rollback(name: str, packs_dir: str, data_dir: str, now=None) -> dict:
    """_removed 裡這個 pack 最近一份（升級或移除時搬走的；退回時搬走的那份跳過）搬回 packs/<name>、鎖改回當時的。
    現在裝著的那份先搬到 _removed（reason=rollback）。回 {"name", "version", "restored_from", "archived", "lock", "env"}；
    lock：restored（鎖改回了）｜unlocked（當時就沒鎖）｜mismatch（檔案跟當時的鎖不符：沒鎖，要重新核准）；
    env：舊版要環境、data/envs/<name>/ 卻跟它對不上（例如升級時重建成新版的套件）→ 一句人話（含重建指令）；
    沒問題或不用環境 → None。不自動重建（退回通常是新版出事，先讓人決定）。"""
    from synox.packs import admin
    if not name or not re.match(r"^[a-z][a-z0-9_-]{0,31}$", name):
        raise admin.PackAdminError("pack 名字不對")
    candidates = [b for b in backups(name, packs_dir) if b["reason"] != "rollback"]
    if not candidates:
        raise admin.PackAdminError(f"packs/_removed/ 裡沒有 {name} 的舊版可以退回")
    pick = candidates[0]
    try:
        restored = read(pick["path"])
    except ManifestError as e:
        raise admin.PackAdminError(f"{os.path.basename(pick['path'])} 的 pack.json 讀不了：{e}")
    if restored.name != name:
        raise admin.PackAdminError(f"{os.path.basename(pick['path'])} 裡的 pack 叫 {restored.name}，不是 {name}")
    target = os.path.join(packs_dir, name)
    archived = None
    current = installed_manifest(packs_dir, name)
    if current is not None:
        archived = archive(target, name, current[0].version, packs_dir, data_dir, now=now, reason="rollback")
    try:
        shutil.move(pick["path"], target)
    except Exception:
        if archived:
            shutil.move(archived, target)
            try:
                os.remove(archived + SIDECAR)
            except OSError:
                pass
        raise
    side = _sidecar(pick["path"])
    try:
        os.remove(pick["path"] + SIDECAR)
    except OSError:
        pass
    old_lock = side.get("lock") if isinstance(side.get("lock"), dict) else None
    state = "unlocked"
    if old_lock is not None:
        actual = pack_lock.hashes_for(old_lock, target)
        if actual == (old_lock.get("files") or {}):
            pack_lock.restore(data_dir, name, {**old_lock, "restored_at":
                                               time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(now))})
            state = "restored"
        else:
            pack_lock.remove(data_dir, name)
            state = "mismatch"
    else:
        pack_lock.remove(data_dir, name)
    env = None
    try:
        from synox.packs import envs
        back = read(target)
        if envs.needs_env(back):                   # 舊版要環境：data/envs/<name>/ 可能是新版建的 → 只提示，不自動建
            env = envs.env_problem(back, data_dir)
    except ManifestError:
        pass
    logging.info("[PACKS] rolled back %s to %s (lock %s%s)", name, restored.version, state,
                 "; env needs rebuild" if env else "")
    return {"name": name, "version": restored.version, "restored_from": pick["path"], "archived": archived,
            "lock": state, "env": env}
