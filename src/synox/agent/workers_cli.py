"""
命令列：有名字的工作者（agent/workers.py；docs/adr/0069）。這台電腦的終端機就是「擁有者在電腦前」那條路。

    python -m synox workers                  每個工作者檔：狀態、原因（只看）
    python -m synox workers show <名字>       這個檔會給子 AI 的內容（名字、描述、工具、正文）與指紋（只看）
    python -m synox workers approve <名字>    看過內容、親手打一次名字確認 → 指紋記進 workers.lock
    python -m synox workers revoke <名字>     拿掉核准（檔案不動；之後不載入）

- approve 只在互動的終端機做（stdin 不是終端機＝拒絕）、沒有 --yes：要人親手打名字。AI 或工具在背後叫這個指令做不到核准。
- 核准之後檔案被改過（任何人、任何工具）＝指紋對不上＝不載入，要再核准一次。
- SYNOX 開著也可以核准：每一輪都重讀，下一次派工就生效。
"""

from __future__ import annotations

import sys
from typing import Callable, Optional

from synox.agent import workers as workers_mod

VIA = "console"


def _show(w: "workers_mod.Worker", out: Callable[[str], None]) -> None:
    tools = "（沒寫：跟主 AI 這一輪能用的一樣，扣掉要確認的）" if w.tools is None else \
        ("（none：沒有任何工具）" if not w.tools else "、".join(sorted(w.tools)))
    out(f"名字：{w.name}")
    out(f"描述：{w.description}")
    out(f"工具：{tools}")
    if w.disallowed:
        out(f"不給的工具：{'、'.join(sorted(w.disallowed))}")
    if w.max_turns is not None:
        out(f"最多步數：{w.max_turns}")
    if w.seconds is not None:
        out(f"最多秒數：{w.seconds}")
    if w.ignored:
        out(f"忽略的欄位（SYNOX 不認得）：{'、'.join(w.ignored)}")
    out(f"指紋（sha256）：{w.sha256}")
    out("── 角色正文（會放進子 AI 的系統提示；工具只會更少、不會更多）──")
    out(w.body)
    out("──")


def run(data_dir: str, action: str, name: str = "", *, ask: Callable[[str], str] = input,
        out: Callable[[str], None] = print, interactive: Optional[Callable[[], bool]] = None) -> int:
    action = action or "list"
    if action == "list":
        roster = workers_mod.scan(data_dir)
        if not roster.entries and not roster.notes:
            out(f"沒有工作者檔（放在 {workers_mod.DIR_NAME}/<名字>.md；格式見 docs/workers.md）。")
            return 0
        for e in roster.entries:
            out(f"- {e.file}：{workers_mod.STATUS_TEXT[e.status]}" + (f"：{e.reason}" if e.reason else ""))
        for n in roster.notes:
            out(f"⚠️ {n}")
        return 0
    if not name:
        out(f"要給名字：python -m synox workers {action} <名字>")
        return 2
    if action == "revoke":
        try:
            gone = workers_mod.revoke(data_dir, name)
        except workers_mod.WorkerError as e:
            out(f"❌ {e}")
            return 2
        out(f"✅ 拿掉 {name} 的核准（之後不載入）" if gone else f"{name} 本來就沒有核准")
        return 0
    if action not in ("show", "approve"):
        out("只有 list、show、approve、revoke")
        return 2
    import os
    path = os.path.join(workers_mod.workers_dir(data_dir), f"{name}.md")
    try:
        if not workers_mod.NAME_RE.match(name) or not os.path.exists(path):
            raise workers_mod.WorkerError(f"找不到 {workers_mod.DIR_NAME}/{name}.md")
        with open(path, "rb") as f:
            worker = workers_mod.parse(f.read(workers_mod.FILE_MAX + 1), os.path.basename(path))
    except workers_mod.WorkerError as e:
        out(f"❌ {e}")
        return 2
    _show(worker, out)
    if action == "show":
        return 0
    if not (interactive or (lambda: sys.stdin.isatty()))():
        out("❌ 核准要在這台電腦的終端機親手做（不能從程式或管線叫）。")
        return 2
    typed = ask(f"看過上面的內容、要讓子 AI 用這個角色，請打一次名字 {name} 確認（直接按 Enter 取消）：").strip()
    if typed != name:
        out("取消，沒有核准。")
        return 1
    try:
        approved = workers_mod.approve(data_dir, name, via=VIA, expect=worker.sha256)   # 記的＝給人看的那一份
    except workers_mod.WorkerError as e:
        out(f"❌ {e}")
        return 2
    out(f"✅ 已核准 {name}（指紋 {approved.sha256[:12]}…）。檔案之後被改過就要再核准一次。")
    return 0
