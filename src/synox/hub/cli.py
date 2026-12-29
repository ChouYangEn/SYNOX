"""
命令列（ADR 0071 決定 1）：五個短動詞，每個都有 --json，exit code 照 protocol.exit_code。

    synox call                                  外部呼叫可以用的工具
    synox call <工具>                            這個工具的動作與參數
    synox call <工具> <動作> [欄位=值 …]          直接執行（不經 AI）；也收 <工具>__<動作> 一個字
    synox do "<要做的事>" [--wait [秒]]           交給 SYNOX 的 AI（背景）；回任務編號
    synox task [<編號>] [--wait [秒]] [--cancel]  最近的任務／看一件／等它做完／取消
    synox mcp                                   MCP stdio 伺服器
    synox hub [status|off|skill]                外部入口的狀態／從終端機關掉／印給外部 AI 的 SKILL.md

__main__.py 只叫 add_parsers(sub) 與 HANDLERS（最小的掛接）。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from synox.hub import protocol as P

WAIT_TASK_DEFAULT = 600.0
POLL_S = 2.0


def _common(p) -> None:
    p.add_argument("--json", action="store_true", help="輸出 JSON（給程式與其他 AI 讀；形狀見 docs/cli-and-other-ais.md）")
    p.add_argument("--client", default="", metavar="NAME", help="你是誰（只是自稱，進紀錄；預設 cli）")
    p.add_argument("--start", action="store_true", help="SYNOX 沒在跑就先幫你開")


def add_parsers(sub) -> None:
    p = sub.add_parser("call", help="直接執行 SYNOX 裝好的工具（不經 AI）：call｜call <工具>｜call <工具> <動作> 欄位=值")
    p.add_argument("words", nargs="*", help="<工具> [<動作>] [欄位=值 …]（沒寫欄位名的值照順序填）")
    p.add_argument("--wait", type=float, default=P.CALL_WAIT_DEFAULT, metavar="秒",
                   help=f"最多等幾秒（預設 {int(P.CALL_WAIT_DEFAULT)}，最多 {int(P.CALL_WAIT_MAX)}）")
    _common(p)
    p = sub.add_parser("do", help="把一件事交給 SYNOX 的 AI（背景做；網頁上會有一段這件事的對話）")
    p.add_argument("text", help="要做的事（用引號包起來）")
    p.add_argument("--title", default="", help="網頁那一段對話的標題（預設用前 24 字）")
    p.add_argument("--wait", nargs="?", type=float, const=WAIT_TASK_DEFAULT, default=None, metavar="秒",
                   help="等它做完（或要你按核准卡）再回來；可以給秒數")
    _common(p)
    p = sub.add_parser("task", help="外部交辦的任務：task（最近的）｜task <編號> [--wait] [--cancel]")
    p.add_argument("id", nargs="?", default="", help="任務編號（t-xxxxxxxx）")
    p.add_argument("--wait", nargs="?", type=float, const=WAIT_TASK_DEFAULT, default=None, metavar="秒",
                   help="等它做完（或要你按核准卡）")
    p.add_argument("--cancel", action="store_true", help="取消這件")
    _common(p)
    p = sub.add_parser("mcp", help="MCP stdio 伺服器（給 Claude Code、Codex 等的設定檔用；不開任何埠）")
    p.add_argument("--client", default="", metavar="NAME", help=argparse.SUPPRESS)
    p.add_argument("--start", action="store_true", help="SYNOX 沒在跑就先幫你開")
    p = sub.add_parser("hub", help="外部入口（命令列與其他 AI）：status（狀態）｜off（關掉）｜skill（給外部 AI 的 SKILL.md）")
    p.add_argument("hub_cmd", nargs="?", choices=["status", "off", "skill"], default="status")
    p.add_argument("--generic", action="store_true", help="skill：指令前綴寫 <SYNOX>（不寫這台的路徑）")
    p.add_argument("--json", action="store_true", help="status：輸出 JSON")


# ── 小工具 ────────────────────────────────────────────────────────────

def split_words(words: List[str]) -> Tuple[str, str, Dict[str, str], List[str]]:
    """["note", "add", "text=買牛奶", "多的"] → ("note", "add", {"text": "買牛奶"}, ["多的"])；"note__add" 一個字也行。"""
    words = [w for w in (words or []) if w is not None]
    if not words:
        return "", "", {}, []
    tool, rest = words[0], words[1:]
    action = ""
    if "__" not in tool and rest and "=" not in rest[0]:
        action, rest = rest[0], rest[1:]
    named: Dict[str, str] = {}
    positional: List[str] = []
    for w in rest:
        if "=" in w and w.split("=", 1)[0].strip() and " " not in w.split("=", 1)[0]:
            k, v = w.split("=", 1)
            named[k.strip()] = v
        else:
            positional.append(w)
    return tool.lower(), action.lower(), named, positional


def _print_json(out: Dict[str, Any]) -> None:
    print(json.dumps(out, ensure_ascii=False, indent=2))


def _human_error(out: Dict[str, Any]) -> str:
    err = out.get("error") or {}
    return f"❌ {err.get('message') or err.get('code') or '失敗'}"


def _effect_text(effect: str) -> str:
    return {"read": "讀", "write": "寫（外部呼叫要核准卡）", "danger": "危險（一定要核准卡）"}.get(effect, effect)


def _show_catalog(out: Dict[str, Any], one: bool) -> None:
    tools = out.get("tools") or []
    if not tools:
        print("外部呼叫現在沒有可以用的工具。")
        return
    for t in tools:
        print(f"{t['name']}　{t.get('title', '')}")
        for a in t.get("actions") or []:
            mark = "（現在不能用）" if a.get("unavailable") else ""
            print(f"  {a['name']:<16} {_effect_text(a.get('effect', 'read'))}　{a.get('summary', '')}{mark}")
            if one:
                for f in a.get("fields") or []:
                    need = "必填" if f.get("required") else "選填"
                    choices = f"（{'／'.join(f['choices'])}）" if f.get("choices") else ""
                    print(f"      {f['name']}=…　{need}　{f.get('ask', '')}{choices}")
    if not one:
        print("\n看一個工具的參數：synox call <工具>；執行：synox call <工具> <動作> 欄位=值")


def _show_task(out: Dict[str, Any]) -> None:
    status = out.get("status", "")
    print(f"{out.get('task', '')}　{P.STATE_TEXT.get(status, status)}　{out.get('title', '')}")
    if out.get("note"):
        print(f"  {out['note']}")
    if out.get("answer"):
        print("")
        print(out["answer"])
    if out.get("tools"):
        used = "、".join(f"{t['tool']}{'' if t.get('ok') else '（失敗）'}" for t in out["tools"])
        print(f"\n用過的工具：{used}")
    if status == P.INPUT_REQUIRED:
        print("\n👉 到這台電腦的 SYNOX 網頁按核准卡（或回答問題），之後再用 synox task "
              f"{out.get('task', '')} --wait 拿結果。")


def _finish(out: Dict[str, Any], as_json: bool, show: Callable[[Dict[str, Any]], None]) -> int:
    code = P.exit_code(out)
    if as_json:
        _print_json(out)
        return code
    if out.get("ok") is False:
        print(_human_error(out), file=sys.stderr)
        return code
    show(out)
    return code


def _connect(args, connect=None):
    from synox.hub import client as client_mod
    return (connect or client_mod.connect)(getattr(args, "config", "") or "", start=bool(getattr(args, "start", False)))


def _client_name(args) -> str:
    return P.clean_client(getattr(args, "client", "") or "cli")


# ── 指令 ──────────────────────────────────────────────────────────────

def cmd_call(args, *, connect=None) -> int:
    tool, action, named, positional = split_words(args.words)
    hub = _connect(args, connect)
    if not hub.ok:
        return _finish(hub.error, args.json, lambda o: None)
    client = _client_name(args)
    if not tool or (not action and "__" not in tool and not named and not positional):
        out = hub.request(P.TOOLS, {"tool": tool} if tool else {}, client=client, timeout=30)
        return _finish(out, args.json, lambda o: _show_catalog(o, bool(tool)))
    wait = max(1.0, min(float(args.wait or P.CALL_WAIT_DEFAULT), P.CALL_WAIT_MAX))
    out = hub.request(P.CALL, {"tool": tool, "action": action, "args": named, "positional": positional},
                      client=client, timeout=wait)

    def show(o):
        if o.get("status") == P.INPUT_REQUIRED:
            _show_task(o)
            return
        if o.get("text"):
            print(o["text"])
        elif o.get("data") is not None:
            _print_json(o["data"])
        else:
            print("（做完了，沒有輸出）")
    return _finish(out, args.json, show)


def _wait_task(hub, tid: str, seconds: float, client: str, sleep=time.sleep, clock=time.time) -> Dict[str, Any]:
    deadline = clock() + max(1.0, float(seconds))
    out = hub.request(P.TASK_GET, {"id": tid}, client=client, timeout=30)
    while out.get("ok") is not False and out.get("status") in (P.WORKING,) and clock() < deadline:
        sleep(POLL_S)
        out = hub.request(P.TASK_GET, {"id": tid}, client=client, timeout=30)
    if out.get("ok") is not False and out.get("status") == P.WORKING:
        out = dict(out)
        out["error"] = {"code": "timeout", "message": P.ERROR_TEXT["timeout"]}
    return out


def cmd_do(args, *, connect=None, sleep=time.sleep) -> int:
    hub = _connect(args, connect)
    if not hub.ok:
        return _finish(hub.error, args.json, lambda o: None)
    client = _client_name(args)
    out = hub.request(P.TASK_START, {"text": args.text, "title": args.title}, client=client, timeout=30)
    if out.get("ok") is not False and args.wait is not None and out.get("task"):
        out = _wait_task(hub, out["task"], args.wait, client, sleep=sleep)
        return _finish(out, args.json, _show_task)

    def show(o):
        print(f"📨 交給 SYNOX 了：{o.get('task')}（網頁上有一段「{o.get('title', '')}」的對話）")
        print(f"   看結果：synox task {o.get('task')} --wait")
    return _finish(out, args.json, show)


def cmd_task(args, *, connect=None, sleep=time.sleep) -> int:
    hub = _connect(args, connect)
    if not hub.ok:
        return _finish(hub.error, args.json, lambda o: None)
    client = _client_name(args)
    if not args.id:
        out = hub.request(P.TASK_LIST, {}, client=client, timeout=30)

        def show(o):
            rows = o.get("tasks") or []
            if not rows:
                print("還沒有外部交辦的任務。")
            for r in rows:
                print(f"{r['task']}　{P.STATE_TEXT.get(r.get('status'), r.get('status'))}　{r.get('title', '')}"
                      f"　（{r.get('client', '')}）")
        return _finish(out, args.json, show)
    if not P.TASK_ID_RE.match(args.id):
        print("❌ 任務編號長這樣：t-1a2b3c4d", file=sys.stderr)
        return P.EXIT_USAGE
    if args.cancel:
        out = hub.request(P.TASK_CANCEL, {"id": args.id}, client=client, timeout=30)

        def show(o):
            _show_task(o)
            if o.get("text"):
                print(o["text"])
        return _finish(out, args.json, show)
    if args.wait is not None:
        out = _wait_task(hub, args.id, args.wait, client, sleep=sleep)
    else:
        out = hub.request(P.TASK_GET, {"id": args.id}, client=client, timeout=30)
    return _finish(out, args.json, _show_task)


def cmd_mcp(args, *, connect=None) -> int:
    from synox.hub import mcp_server
    return mcp_server.serve(config_path=getattr(args, "config", "") or "", start=bool(args.start), connect=connect)


def cmd_hub(args) -> int:
    """status：看收發資料夾的 state.json（SYNOX 在跑、外部入口開著才有；終端機讀不到保管箱裡的設定，也不需要）。
    off：寫「關掉」記號（SYNOX 下一秒就關、沒在跑就下次開的時候關）＋丟掉還沒處理的請求。終端機沒有「打開」。"""
    from synox.hub import client as client_mod, paths, skill
    from synox.hub.settings import request_off
    from synox.hub.spool import Client, Spool
    if args.hub_cmd == "skill":
        sys.stdout.write(skill.text(generic=bool(args.generic)))
        return 0
    config = client_mod.load_config(getattr(args, "config", "") or "")
    data_dir = client_mod.data_dir_of(config)
    root = paths.root_for(data_dir)
    if args.hub_cmd == "off":
        ok = request_off(data_dir)
        if not paths.is_link_like(root) and paths.unsafe_reason(root) == "":
            Spool(root).clear()
        if not ok:
            print("❌ 寫不進「關掉」的記號（看一下 data 資料夾的權限）。也可以到網頁的同一張卡按「關掉」。", file=sys.stderr)
            return P.EXIT_FAILED
        print("🔒 外部入口關掉了（還沒處理的請求一起丟掉；SYNOX 沒在跑的話，下次開的時候關）。"
              "要再打開：到這台電腦的 SYNOX 網頁 →「⚙ 設定」→「🔐 安全」。")
        return 0
    state = Client(root).state()
    running = client_mod.synox_running(data_dir)
    listening = bool(state and state.get("enabled") and client_mod.pid_alive(state.get("pid")))
    out = {P.KEY: P.VERSION, "ok": True, "synox_running": running, "listening": listening,
           "enabled": listening, "write": bool(state.get("write")) if listening else False,
           "expires_at": state.get("expires_at") if listening else None}
    if args.json:
        _print_json(out)
        return 0
    if listening:
        until = time.strftime("%Y-%m-%d %H:%M", time.localtime(out["expires_at"])) \
            if isinstance(out["expires_at"], (int, float)) else "?"
        print(f"🔓 外部入口開著（到 {until}）；外部呼叫{'可以直接寫入' if out['write'] else '要寫入時會出核准卡'}。")
    elif running:
        print("🔒 SYNOX 在跑，但外部入口關著。要打開：到這台電腦的 SYNOX 網頁 →「⚙ 設定」→「🔐 安全」→「命令列與外部 AI」。")
    else:
        print("💤 SYNOX 沒在跑（外部入口開不開，要等 SYNOX 開起來才知道）。")
    return 0


HANDLERS = {"call": cmd_call, "do": cmd_do, "task": cmd_task, "mcp": cmd_mcp, "hub": cmd_hub}
