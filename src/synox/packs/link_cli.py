"""
命令列：連接的本機服務（packs/link.py；ADR 0039、0067）。這台電腦的終端機就是「這台電腦」那條路（via="console"）。

    python -m synox link <資料夾> [--yes] [--trust core|third-party] [--trust-publisher NAME] [--accept-warning CODE]
    python -m synox unlink <名字>
    python -m synox links                        每個連接的服務：狀態、寫入權
    python -m synox links show <名字>             改過了（changed）的細節：改了哪些檔、pack.json 改了什麼（紅字）、要跑的程式
    python -m synox links reapprove <名字> [--trust-publisher NAME]
    python -m synox links writer <名字> on|off   寫入權（預設關）
    python -m synox links output-alive <名字> on|off   長工作「有在印東西就算活著」（預設關；暫定，ADR 0067）

- 發行者每次連接、重新核准都要輸入（沒給 --trust-publisher 就問一次；非互動又沒給＝拒）。
- 手機驗證器：開著「危險的動作要先解鎖」、或要開寫入權時，在這裡問 6 位數（碼只交給驗證器核對，不印、不存）。
  宣告裡有 DANGER 指令的服務沒設定驗證器不能連接。保管箱打不開＝不做（不知道有沒有設定，就當作要驗）。
- SYNOX 開著的話：連接、重新核准之後到網頁按「重新載入全部」或重開才會載入；寫入權關掉是馬上生效（每次都讀鎖）。
"""

from __future__ import annotations

import os
from typing import Callable, Optional

from synox.packs import link as pack_link

VIA = "console"


def unlock_from_vault(config) -> pack_link.Unlock:
    """照這台的保管箱算驗證器的狀態（只讀；碼由 ask_code 另外驗）。打不開＝readable=False。"""
    try:
        from synox.guard.stepup import StepUp
        from synox.guard.store import VaultStore
        from synox.vault import open_vault
        vault = open_vault(config)
        owner = int(getattr(config, "owner_id", 0) or 0)
        hub = StepUp(VaultStore(vault, getattr(config, "mode", "personal") == "server"), owner_id=owner,
                     minutes=int(getattr(config, "stepup_minutes", 15) or 15))
        if hub.unreadable(owner):
            return pack_link.Unlock(readable=False)
        u = pack_link.Unlock(readable=True, enrolled=hub.enrolled(owner), protects=hub.protects_danger(owner))
        u._hub, u._owner = hub, owner                   # 給 verify_code 用（不進任何紀錄）
        return u
    except Exception:
        return pack_link.Unlock(readable=False)


def verify_code(u: pack_link.Unlock, code: str) -> bool:
    hub = getattr(u, "_hub", None)
    if hub is None:
        return False
    from synox.guard.origin import Origin
    owner = getattr(u, "_owner", 0)
    return bool(hub.verify(owner, code, origin=Origin("console", owner, surface="console"), purpose="link").ok)


class Console:
    """終端機的輸入輸出與驗證器（測試換成假的）。"""

    def __init__(self, config, *, ask: Callable[[str], str] = input, out: Callable[[str], None] = print,
                 unlock_of: Optional[Callable] = None, verify: Optional[Callable] = None):
        self.config, self.ask, self.out = config, ask, out
        self.unlock_of = unlock_of or unlock_from_vault
        self.verify = verify or verify_code

    def unlock(self, *, has_danger: bool = False, writer: bool = False) -> pack_link.Unlock:
        u = self.unlock_of(self.config)
        if pack_link.needs_code(u, has_danger=has_danger, writer=writer):
            for _ in range(3):
                code = self.ask("打手機驗證器 App 上現在的 6 位數（直接按 Enter 取消）：").strip()
                if not code:
                    break
                if self.verify(u, code):
                    u.unlocked = True
                    break
                self.out("❌ 碼不對（或已經用過）")
        return u

    def publisher(self, given: Optional[str], want: str) -> str:
        if given:
            return given
        try:
            return self.ask(f"要連接就輸入發行者的名字（pack.json 的 publisher：{want}）：").strip()
        except EOFError:
            return ""


def _paths(config):
    from synox.config import CONFIG_PATH, ROOT
    data_dir = config.data_dir if config is not None else os.path.join(ROOT, "data")
    root = getattr(config, "root", ROOT) if config is not None else ROOT
    return data_dir, root


def _owner(config):
    return getattr(config, "owner_id", None) or 0


def cmd_link(args, config, config_path: str, console: Console) -> int:
    out = console.out
    if config is None:
        out("❌ 找不到 config.json（先跑安裝精靈）")
        return 2
    data_dir, root = _paths(config)
    bad = pack_link.text_problem(args.folder)
    if bad:
        out(f"❌ {bad}")
        return 2
    given = os.path.abspath(args.folder)
    found = pack_link.find_packs(given)
    if not found:
        out("❌ 這個資料夾裡沒有 pack.json（找過：pack.json、skills/*/pack.json、synox-agent/、synox-pack/）")
        return 2
    code = 0
    for folder in found:
        taken = pack_link.taken_names(config.pack_dirs(), exclude=folder)
        try:
            summary = pack_link.stage_link(folder, data_dir, root=given, config=config, taken=taken, synox_root=root)
        except pack_link.LinkError as e:
            out(f"❌ {os.path.basename(folder)}：{e}")
            code = 2
            continue
        from synox.packs import admin
        for line in pack_link.format_link(summary):
            out(line)
        out(admin.format_summary(summary))
        if not (summary.get("scan") or {}).get("ok"):
            out("❌ 不連接（先修好上面的問題）")
            code = 2
            continue
        if not args.yes:
            try:
                yes = console.ask(f"要連接 {summary['name']} 嗎？[y/N]：").strip().lower() in ("y", "yes", "是")
            except EOFError:
                yes = False
            if not yes:
                out("（沒有連接）")
                code = code or 1
                continue
        typed = console.publisher(args.trust_publisher, summary.get("publisher") or "")
        u = console.unlock(has_danger=bool((summary.get("link") or {}).get("danger")))
        try:
            done = pack_link.confirm_link(folder, data_dir, config_path, approved_by=_owner(config), via=VIA,
                                          publisher=typed, root=given, reviewed=summary.get("hashes"),
                                          trust=args.trust, unlock=u, accept_warnings=args.accept_warning,
                                          config=config, taken=taken, synox_root=root)
        except pack_link.LinkError as e:
            out(f"❌ {e}")
            code = 2
            continue
        out(f"🔗 {done['name']} 連接好了（寫入權：關，只能讀）。SYNOX 開著的話到網頁按「重新載入全部」或重開才會載入。")
        out(f"   要讓它可以寫：python -m synox links writer {done['name']} on")
    return code


def cmd_unlink(args, config, config_path: str, console: Console) -> int:
    if config is None:
        console.out("❌ 找不到 config.json")
        return 2
    data_dir, _root = _paths(config)
    try:
        done = pack_link.unlink(args.name, data_dir, config_path, by=_owner(config), via=VIA, unlock=console.unlock())
    except pack_link.LinkError as e:
        console.out(f"❌ {e}")
        return 2
    console.out(f"✂️ 取消連接 {done['name']}（服務自己的檔一個都沒動）。SYNOX 開著的話重新載入或重開之後就不在了。")
    return 0


def cmd_links(args, config, config_path: str, console: Console) -> int:
    out = console.out
    data_dir, root = _paths(config)
    action = getattr(args, "links_cmd", None) or "status"
    if action == "status":
        items = pack_link.links(data_dir, config)
        if not items:
            out("（沒有連接任何本機服務；python -m synox link <資料夾> 連接一個）")
            return 0
        for i in items:
            out(f"{i['status_text']}  {i['name']}　寫入權：{i['writer_text']}　{i['source']}")
            if i["detail"]:
                out(f"    {i['detail']}")
            if i.get("long"):
                out(f"    長工作：{i['output_alive_text']}（python -m synox links output-alive {i['name']} on|off）")
            if not i["in_dirs"]:
                out("    ⚠️ 不在 config.json 的 packs.dirs 裡：不會載入（重新連接一次，或取消連接）")
        return 0
    name = getattr(args, "name", None)
    if not name:
        out("❌ 要給名字（python -m synox links 看有哪些）")
        return 2
    if action == "show":
        try:
            r = pack_link.changed_report(name, data_dir)
        except pack_link.LinkError as e:
            out(f"❌ {e}")
            return 2
        out(f"🔗 {name}　{r['source']}")
        for c in r["manifest"]:
            out(("🔴 " if c.get("alert") else "  · ") + c["text"])
        for line in r["binding"]:
            out(f"🔴 要跑的程式：{line}")
        if r["files"]:
            out("  改了的檔：" + "、".join(r["files"][:20]) + ("（只有說明）" if r["only_docs"] else ""))
        elif not r["manifest"] and not r["binding"]:
            out("  跟核准時一樣")
        scan = r["scan"]
        out("  現在這一份：" + ("✅ 檢查都過" if scan["ok"] else "❌ " + "；".join(scan["problems"][:8])))
        return 0
    if action == "reapprove":
        try:
            r = pack_link.changed_report(name, data_dir)
        except pack_link.LinkError as e:
            out(f"❌ {e}")
            return 2
        for c in r["manifest"]:
            out(("🔴 " if c.get("alert") else "  · ") + c["text"])
        for line in r["binding"]:
            out(f"🔴 要跑的程式：{line}")
        from synox.packs.manifest import ManifestError, read
        try:
            m = read(r["source"])
        except (ManifestError, OSError) as e:
            out(f"❌ 宣告讀不了：{e}")
            return 2
        typed = console.publisher(args.trust_publisher, m.publisher)
        u = console.unlock(has_danger=bool(pack_link.danger_commands(m)))
        try:
            pack_link.reapprove(name, data_dir, approved_by=_owner(config), via=VIA, publisher=typed, unlock=u,
                                accept_warnings=args.accept_warning, synox_root=root,
                                taken=pack_link.taken_names(config.pack_dirs() if config is not None else (),
                                                            exclude=r["source"]))
        except pack_link.LinkError as e:
            out(f"❌ {e}")
            return 2
        out(f"🔒 {name} 重新核准了（寫入權退回關）。SYNOX 開著的話到網頁按「重新載入全部」或重開。")
        return 0
    if action == "writer":
        state = getattr(args, "state", None)
        if state not in ("on", "off"):
            out("❌ 要寫 on 或 off（python -m synox links writer <名字> on|off）")
            return 2
        on = state == "on"
        has_danger = False
        if on:
            from synox.packs.manifest import ManifestError, read
            record = pack_link.pack_lock.entry(data_dir, name) or {}
            try:
                has_danger = bool(pack_link.danger_commands(read((record.get("link") or {}).get("source") or "")))
            except (ManifestError, OSError):
                has_danger = False
        u = console.unlock(has_danger=has_danger, writer=True) if on else None
        try:
            pack_link.set_writer(data_dir, name, on, by=_owner(config), via=VIA, unlock=u)
        except pack_link.LinkError as e:
            out(f"❌ {e}")
            return 2
        out(f"✍️ {name} 的寫入權：{pack_link.WRITER_TEXT[on]}（馬上生效）")
        return 0
    if action == "output-alive":
        state = getattr(args, "state", None)
        if state not in ("on", "off"):
            out("❌ 要寫 on 或 off（python -m synox links output-alive <名字> on|off）")
            return 2
        on = state == "on"
        u = console.unlock(writer=True) if on else None
        try:
            pack_link.set_output_alive(data_dir, name, on, by=_owner(config), via=VIA, unlock=u)
        except pack_link.LinkError as e:
            out(f"❌ {e}")
            return 2
        out(f"⏳ {name} 的長工作：{pack_link.OUTPUT_ALIVE_TEXT[on]}（下一次叫的長工作起生效；最長能跑多久的上限不變）")
        return 0
    out(f"❌ 不認得 {action}")
    return 2
