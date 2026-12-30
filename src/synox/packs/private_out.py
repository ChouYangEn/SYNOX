"""
私人輸出的指令（ADR 0078「隱私瀏覽模式」）：命令列工具在 pack.json 的指令寫

    "private": true            這個指令的輸出是私人內容：直接給本人看、不交給 AI，只在隱私瀏覽模式下能用

- 第 1 關（manifest，安裝與載入都查）只收得緊的組合：`effect` 只能是 READ；不准跟 `confirm`、`background`、長工作
  （`events`…）、摘要卡（`card`）、回傳檔案（`files`）一起；`callers` 只能是 human／ai；不准被網頁面板的 route、🔔 摘要卡、
  聊天摘要卡的按鈕、工具宣告的排程與連動、`health.check` 指到（那些路徑會在隱私瀏覽以外跑它、或把結果交給別處）。
- 執行（loader `_install_cli`）：不在隱私段裡＝不跑、回一句「先開隱私瀏覽」；在＝輸出不進工作紀錄（job_logs，同
  `"log": false` 的做法，不管是不是連接的本機服務）、失敗原因不進隔離清單、`SYNOX_CALLER_PRIVATE=1`。
- 經 AI（agent/loop.py `_run_private`）：結果直接給人（`PrivateCaptureApi`），AI 只拿一行「已經顯示了」。
- 只給 kind=cli（commands 是 cli 才有的）。python 工具、MCP 這一版沒有這個欄位。

測試：tests/test_privacy_mode.py。
"""

from __future__ import annotations

from typing import Iterable, List, Optional

FIELD = "private"
NOT_WITH = ("confirm", "background", "card", "files", "events", "idle_timeout", "max_runtime", "cancel", "grace")
CALLERS_OK = ("human", "ai")


def is_private(c) -> bool:
    return isinstance(c, dict) and c.get(FIELD) is True


def field_problems(c: dict, where: str) -> List[str]:
    """commands[].private 的形狀與組合（[]＝對）。"""
    if FIELD not in c:
        return []
    if not isinstance(c[FIELD], bool):
        return [f"{where} 的 private 要是 true 或 false（true＝輸出直接給本人、不給 AI，只在隱私瀏覽模式能用）"]
    if c[FIELD] is not True:
        return []
    out = []
    effect = str(c.get("effect") or "").upper()
    if effect != "READ":
        out.append(f"{where} 寫了 private: true，effect 只能是 READ（私人輸出是「看」，不是「改」）")
    bad = [k for k in NOT_WITH if k in c and c[k] not in (False, None)]
    if bad:
        out.append(f"{where} 寫了 private: true，不能再寫 {'、'.join(bad)}（那些會在隱私瀏覽以外跑它，或把結果交給別處）")
    return out


def _names(values: Optional[Iterable]) -> List[str]:
    out = []
    for v in values or ():
        if isinstance(v, str):
            out.append(v)
    return out


def pack_problems(raw: dict, commands, *, web: Optional[dict] = None, cards: Optional[dict] = None,
                  automation: Optional[dict] = None, health: Optional[dict] = None) -> List[str]:
    """私人指令不准被別的宣告指到（[]＝對）。commands：整理過的 cli.commands。"""
    private = {c.get("name") for c in commands or () if is_private(c)}
    if not private:
        return []
    out = []
    web = web or {}
    used = {
        "web.api／web.routes（網頁面板）": _names((web.get("routes") or {}).values()),
        "web.glance.actions（🔔 摘要卡）": _names(web.get("glance_actions")),
        "cards.actions（聊天摘要卡）": _names((cards or {}).get("actions")),
        "schedule（工具宣告的排程）": _names(e.get("command") for e in (automation or {}).get("schedule") or ()
                                       if isinstance(e, dict)),
        "on（連動）": _names(e.get("command") for e in (automation or {}).get("on") or () if isinstance(e, dict)),
        "health.check": _names([(health or {}).get("check")]),
    }
    for label, names in used.items():
        hit = sorted(private & set(names))
        if hit:
            out.append(f"{label} 不能指到私人指令 {'、'.join(hit)}（private: true 只在隱私瀏覽模式、由本人叫）")
    callers = raw.get("callers") if isinstance(raw.get("callers"), dict) else {}
    for name in sorted(private):
        declared = callers.get(name)
        if isinstance(declared, list):
            extra = [c for c in declared if c not in CALLERS_OK]
            if extra:
                out.append(f"callers.{name} 只能是 human、ai（私人指令；不能給 {'、'.join(map(str, extra))}）")
    return out


__all__ = ["CALLERS_OK", "FIELD", "NOT_WITH", "field_problems", "is_private", "pack_problems"]
