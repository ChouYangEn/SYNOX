# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 ChouYangEn and the SYNOX Team
"""
工具協定的一致性檢查（`synox-sdk check --output 檔` 或 `synox-sdk check --exec -- <程式…>`；ADR 0068、docs/tool-protocol.md）。

拿一支程式的輸出（stdout 與 stderr 併在一起，跟 SYNOX 收到的一樣）＋結束碼，逐條說它做到哪一級、哪裡不合：

    L0  什麼都不改：正常結束；結束碼 0＝成功，其他＝失敗；輸出的尾巴當純文字
    L1  最後一個「不是事件」的 JSON 行是結果信封（ok／message／data；失敗信封 v1）
    L2  結果之前印了進度事件行（{"synox": "progress", …}／{"synox": "heartbeat"}／MCP 的 notifications/progress）
    L3  start／status 的回覆帶 job_id＋status（MCP Tasks 的狀態名）；只適用「已經在跑的服務」，看輸出只能認出形狀

事件的認法跟 SYNOX 讀長工作輸出的那一份一樣（一行最多 4096 字元、progress 要遞增、不認得的種類忽略、事件不會被當成結果）。
這裡只看、不改任何東西；`--exec` 會真的跑你給的程式（你自己的程式；有逾時、整棵收掉）。

結果帶 "files"（回傳檔案，ADR 0074）：--output 只看形狀與檔名；--exec 另外給程式一個暫時的 SYNOX_OUT_DIR，
跑完照 SYNOX 一樣的規則（packs/outfiles.collect：只收那個資料夾正下方、不是連結、白名單類型、內容對得上）逐個檢查，看完刪掉。
"""

from __future__ import annotations

import json
import math
import os
import subprocess
import sys
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence

from synox.sdk import author

MCP_PROGRESS = "notifications/progress"
TASK_STATES = ("working", "input_required", "completed", "failed", "cancelled")   # MCP Tasks 的狀態名
EXEC_TIMEOUT = 60
OUTPUT_MAX = 4 * 1024 * 1024            # 檢查最多讀幾個位元組的輸出


@dataclass
class Report:
    level: str = "L0"                   # 做到的最高一級
    passed: List[str] = field(default_factory=list)
    problems: List[str] = field(default_factory=list)   # 不合（要改）
    notes: List[str] = field(default_factory=list)      # 提醒（可以不改）
    result: Optional[dict] = None
    events: int = 0
    event_problems: int = 0

    def event_problem(self, text: str) -> None:
        self.problems.append(text)
        self.event_problems += 1

    @property
    def ok(self) -> bool:
        return not self.problems

    def format(self) -> str:
        lines = [f"協定檢查：做到 {self.level}（{'沒有要改的' if self.ok else f'{len(self.problems)} 個地方要改'}）"]
        lines += [f"  ✅ {t}" for t in self.passed]
        lines += [f"  ❌ {t}" for t in self.problems]
        lines += [f"  💡 {t}" for t in self.notes]
        return "\n".join(lines)


def _json_obj(line: str) -> Optional[dict]:
    if not line.startswith("{"):
        return None
    try:
        data = json.loads(line)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _num(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    return value if math.isfinite(value) and value >= 0 else None


def _marked(data: dict) -> bool:
    """帶事件標記的物件（跟 SYNOX 讀長工作輸出的規則一樣）：有 "synox" 鍵，或 JSON-RPC 通知（有 method、沒有 id）。"""
    if author.EVENT_KEY in data:
        return True
    return data.get("jsonrpc") == "2.0" and isinstance(data.get("method"), str) and "id" not in data


def _event_params(data: dict) -> Optional[dict]:
    """是事件就回它的欄位（progress 的 params；heartbeat 回 {}）；不是事件回 None。"""
    kind = data.get(author.EVENT_KEY)
    if kind == author.EVENT_HEARTBEAT:
        return {}
    if kind == author.EVENT_PROGRESS:
        return data
    if data.get("jsonrpc") == "2.0" and data.get("method") == MCP_PROGRESS and isinstance(data.get("params"), dict):
        return data["params"]
    return None


def check_output(text: str, exit_code: Optional[int] = None) -> Report:
    """一支程式的整段輸出＋結束碼 → Report。"""
    rep = Report()
    lines = [ln.strip() for ln in (text or "").splitlines()]
    lines = [ln for ln in lines if ln]
    if exit_code is not None:
        rep.passed.append(f"結束碼 {exit_code}（{'成功' if exit_code == 0 else '失敗'}）——L0 就靠這個")
    else:
        rep.notes.append("沒有結束碼（--output 時用 --exit-code 給）：L0 的成敗要看結束碼")
    last_progress: Optional[float] = None
    result_at = -1
    result: Optional[dict] = None
    event_after_result = False
    unknown_at = 0
    for i, line in enumerate(lines, 1):
        data = _json_obj(line)
        if data is None:
            continue
        params = _event_params(data)
        if params is None and _marked(data):                # 事件標記（synox 鍵、JSON-RPC 通知）但不認得：永遠不是結果
            what = (f"{author.EVENT_KEY}={data.get(author.EVENT_KEY)!r}" if author.EVENT_KEY in data
                    else f"JSON-RPC 通知 {data.get('method')!r}")
            rep.notes.append(f"第 {i} 行 {what} 這種事件 SYNOX 不認得，會忽略（也不會當成結果）")
            unknown_at = i
            continue
        if params is not None:
            rep.events += 1
            if result is not None:
                event_after_result = True
            if len(line) > author.EVENT_LINE_MAX:
                rep.event_problem(f"第 {i} 行事件超過 {author.EVENT_LINE_MAX} 字元：SYNOX 整行忽略")
                continue
            if data.get(author.EVENT_KEY) == author.EVENT_HEARTBEAT:
                continue
            value = _num(params.get("progress"))
            if value is None:
                rep.event_problem(f"第 {i} 行 progress 要是 0 以上的數字：SYNOX 會把它當雜訊")
                continue
            if last_progress is not None and value <= last_progress:
                rep.event_problem(f"第 {i} 行 progress={params.get('progress')!r} 沒有比上一次大：SYNOX 不算有進度"
                                    "（沒進度可說就印 heartbeat）")
            last_progress = value if last_progress is None else max(last_progress, value)
            total = params.get("total")
            if total is not None and _num(total) is None:
                rep.event_problem(f"第 {i} 行 total 要是 0 以上的數字")
            message = params.get("message")
            if message is not None and not isinstance(message, str):
                rep.event_problem(f"第 {i} 行 message 要是字串")
            elif isinstance(message, str) and len(message) > author.EVENT_MESSAGE_MAX:
                rep.notes.append(f"第 {i} 行 message 超過 {author.EVENT_MESSAGE_MAX} 字，SYNOX 會截掉")
            continue
        result, result_at = data, i
    rep.result = result
    if unknown_at > result_at:
        rep.problems.append(f"最後一個 JSON 行（第 {unknown_at} 行）是事件（\"{author.EVENT_KEY}\" 鍵或 JSON-RPC 通知）："
                            "SYNOX 不會把它當結果——結果信封不要有 synox 鍵，結果放最後一行")
    if result is None:
        rep.notes.append("沒有結果信封（最後一個 JSON 行）：SYNOX 把輸出的尾巴當純文字——這樣就是 L0；"
                         "要 L1 就在最後印一行 {\"ok\": true, \"message\": \"…\"}")
        _l2(rep, lines, event_after_result=False)
        return rep
    _l1(rep, result, result_at, len(lines), exit_code)
    _l2(rep, lines, event_after_result)
    return rep


def _l1(rep: Report, res: dict, at: int, total_lines: int, exit_code: Optional[int]) -> None:
    before = len(rep.problems)
    ok = res.get("ok")
    if ok is None:
        rep.notes.append(f"結果（第 {at} 行）沒有 \"ok\"：SYNOX 用結束碼判成敗；寫 \"ok\": true／false 更清楚")
    elif not isinstance(ok, bool):
        rep.problems.append(f"結果（第 {at} 行）的 \"ok\" 要是 true 或 false")
    elif ok:
        if exit_code not in (None, 0):
            rep.problems.append(f"結果說成功（ok: true），結束碼卻是 {exit_code}：成功要回 0")
        if res.get("needs_confirm") and not res.get("confirm_token"):
            rep.problems.append("needs_confirm 的結果要有 confirm_token")
    else:
        if exit_code == 0:
            rep.problems.append("結果說失敗（ok: false），結束碼卻是 0：失敗要回非 0（通常 1）")
        if not isinstance(res.get("error"), str) or not res.get("error"):
            rep.problems.append("失敗的結果要有 \"error\"：給人看的一句話")
        fail = res.get("failure")
        if fail is None:
            rep.notes.append("失敗信封 v1（\"failure\": {\"v\": 1}＋\"code\" 用固定的類別碼）讓 SYNOX 分得出能不能重試；"
                             "見 docs/tool-health.md")
        elif not isinstance(fail, dict) or fail.get("v") != author.FAILURE_V:
            rep.problems.append("\"failure\" 要是 {\"v\": 1, …}")
        elif res.get("code") not in author.FAILURE_CODES:
            rep.problems.append(f"失敗信封 v1 的 code {res.get('code')!r} 不在固定的類別碼裡（SYNOX 當 unclassified）")
    _card(rep, res)
    for key in ("message", "error"):
        if key in res and not isinstance(res[key], str):
            rep.problems.append(f"結果的 \"{key}\" 要是字串")
    if at != total_lines:
        rep.notes.append(f"結果（第 {at} 行）後面還有 {total_lines - at} 行：SYNOX 取最後一個不是事件的 JSON 行，"
                         "但結果放最後一行最不會出錯")
    _files(rep, res)
    if len(rep.problems) == before:
        rep.level = "L1"
        rep.passed.append(f"第 {at} 行是結果信封" + (f"（ok: {str(ok).lower()}）" if isinstance(ok, bool) else "") + "——L1")
    job, state = res.get("job_id"), res.get("status")
    if job is not None or (isinstance(res.get("data"), dict) and "job_id" in res["data"]):
        body = res if job is not None else res["data"]
        if not isinstance(body.get("job_id"), str) or not body.get("job_id"):
            rep.problems.append("job_id 要是非空字串")
        elif body.get("status") not in TASK_STATES:
            rep.problems.append(f"有 job_id 的回覆，status 要是 {'／'.join(TASK_STATES)} 其中之一（MCP Tasks 的名字）")
        elif not rep.problems:
            rep.level = "L3"
            rep.passed.append(f"像 L3 的 start／status 回覆（job_id＋status={body.get('status')}）；"
                              "記得 L3 只給已經在跑的服務（start 自己開的背景程序會被 SYNOX 收掉）")
    elif state in TASK_STATES and isinstance(state, str) and "job_id" not in res:
        rep.notes.append("有 status 卻沒有 job_id：L3 的回覆要兩個都有")


def _files(rep: Report, res: dict) -> None:
    """結果信封的 "files"（ADR 0074）：形狀與檔名（--exec 另外看檔本身）。"""
    if "files" not in res:
        return
    from synox.packs import outfiles
    spec = res.get("files")
    if not isinstance(spec, list) or not spec:
        rep.problems.append("\"files\" 要是不空的清單（檔名，或 {\"name\": 檔名, \"caption\": 說明}）")
        return
    if res.get("ok") is False:
        rep.notes.append("失敗的結果帶 files：SYNOX 不會送（只有成功的結果才送檔）")
    if len(spec) > outfiles.MAX_FILES:
        rep.problems.append(f"一次最多 {outfiles.MAX_FILES} 個檔（SYNOX 後面的不送）")
    for i, item in enumerate(spec, 1):
        name = item.get("name", item.get("path")) if isinstance(item, dict) else item
        if not isinstance(name, str):
            rep.problems.append(f"files 第 {i} 項要是檔名，或 {{\"name\": 檔名, \"caption\": 說明}}")
            continue
        if os.path.isabs(name):
            rep.notes.append(f"files 第 {i} 項是絕對路徑：只有在 SYNOX_OUT_DIR 正下方才收；給檔名就好（結果裡不要放本機路徑）")
            name = os.path.basename(name)
        problem = outfiles.name_problem(name)
        if problem:
            rep.problems.append(f"files 第 {i} 項 {name!r}：{problem}")
    rep.notes.append("有 files：pack.json 那個指令要寫 \"files\": true，SYNOX 才給輸出資料夾、才送檔")


def check_out_dir(rep: Report, out_dir: str) -> None:
    """--exec 跑完：照 SYNOX 的規則把 files 指的檔逐個檢查一次（outfiles.collect），看完整個資料夾刪掉。"""
    from synox.packs import outfiles
    try:
        spec = (rep.result or {}).get("files") if isinstance(rep.result, dict) else None
        if spec is None or (rep.result or {}).get("ok") is False:
            return
        files, problems, _codes = outfiles.collect(out_dir, spec)
        rep.problems.extend(problems)
        if files:
            rep.passed.append(f"{len(files)} 個檔都過了 SYNOX 的檢查（" + "、".join(f.name for f in files) + "）")
    finally:
        outfiles.remove(out_dir)


def _card(rep: Report, res: dict) -> None:
    """結果信封的 "card"（聊天裡的摘要卡，ADR 0077）：照 SYNOX 同一份規則（packs/cards.problems）看形狀。"""
    if "card" not in res:
        return
    from synox.packs import cards as pack_cards
    if res.get("ok") is False:
        rep.notes.append("失敗的結果帶 card：SYNOX 不會畫（只有成功的結果才畫卡）")
    rep.problems.extend(f"card：{p}" for p in pack_cards.problems(res.get("card")))
    rep.notes.append("有 card：pack.json 那個指令要寫 \"card\": true，SYNOX 才畫；按鈕的指令要列在 \"cards\": {\"actions\": [...]}"
                     "（synox-sdk check <資料夾> 會對照）")


def _l2(rep: Report, lines: List[str], event_after_result: bool) -> None:
    if not rep.events:
        rep.notes.append("沒有進度事件：跑得久的話先印 {\"synox\": \"progress\", \"progress\": 1, \"total\": 10}（印完 flush）就是 L2")
        return
    if event_after_result:
        rep.notes.append("結果之後還有事件行：沒壞，但結果之後的事件 SYNOX 不會用")
    bad = rep.event_problems > 0
    if not bad and rep.level in ("L1", "L3"):
        if rep.level == "L1":
            rep.level = "L2"
        rep.passed.append(f"{rep.events} 行進度事件格式都對——L2（pack.json 那個指令要寫 \"events\": true，SYNOX 才看）")
    elif not bad:
        rep.passed.append(f"{rep.events} 行進度事件格式都對（但還沒有結果信封，所以算不到 L2）")


def run_and_capture(argv: Sequence[str], *, timeout: float = EXEC_TIMEOUT, cwd: Optional[str] = None,
                    extra_env: Optional[Dict[str, str]] = None):
    """跑一次（stdout＋stderr 併成一份，跟 SYNOX 一樣；stdin 接 DEVNULL；PYTHONUNBUFFERED=1）。回 (輸出, 結束碼)；逾時結束碼 None。"""
    env = dict(os.environ)
    env.update(extra_env or {})
    env.setdefault("PYTHONUNBUFFERED", "1")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    kwargs: Dict[str, Any] = {}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    else:
        kwargs["start_new_session"] = True
    proc = subprocess.Popen(list(argv), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            cwd=cwd, env=env, **kwargs)
    try:
        out, _ = proc.communicate(timeout=timeout)
        code: Optional[int] = proc.returncode
    except subprocess.TimeoutExpired:
        _kill_tree(proc)
        out, _ = proc.communicate()
        code = None
    return (out or b"")[:OUTPUT_MAX].decode("utf-8", errors="replace"), code


def _kill_tree(proc) -> None:
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        else:
            import signal
            os.killpg(proc.pid, signal.SIGKILL)
    except Exception:
        pass
    try:
        proc.kill()
    except Exception:
        pass


def read_output_file(path: str) -> str:
    with open(path, "rb") as f:
        return f.read(OUTPUT_MAX).decode("utf-8", errors="replace")


def check_command(argv: Sequence[str], *, timeout: float = EXEC_TIMEOUT, cwd: Optional[str] = None) -> Report:
    """跑一次再檢查。給程式一個暫時的輸出資料夾（SYNOX_OUT_DIR，ADR 0074），結果帶 files 就照 SYNOX 的規則看檔，看完刪掉。"""
    import tempfile
    from synox.packs import outfiles
    base = tempfile.mkdtemp(prefix="synox-check-")
    try:
        out_dir = outfiles.new_dir(base)
        out, code = run_and_capture(argv, timeout=timeout, cwd=cwd, extra_env={outfiles.OUT_ENV: out_dir})
        rep = check_output(out, code)
        if code is None:
            rep.problems.append(f"跑超過 {timeout:g} 秒被停掉（--timeout 可以調）")
        check_out_dir(rep, out_dir)
    finally:
        outfiles._rm_tree(base)
    return rep


def main_check(args, out=None) -> int:
    """synox-sdk check --output／--exec 的本體。結束碼：0＝沒有要改的、1＝有。"""
    out = out or sys.stdout
    if args.exec_argv:
        argv = list(args.exec_argv)
        if argv and argv[0] == "--":
            argv = argv[1:]
        if not argv:
            out.write("❌ --exec 後面要有要跑的程式（例：--exec -- python tool.py note --json）\n")
            return 2
        rep = check_command(argv, timeout=args.timeout)
    else:
        rep = check_output(read_output_file(args.output), args.exit_code)
    out.write(rep.format() + "\n")
    return 0 if rep.ok else 1


__all__ = ["Report", "check_command", "check_out_dir", "check_output", "main_check", "read_output_file", "run_and_capture"]
