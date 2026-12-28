"""
連接的本機服務的「長工作」（ADR 0067「長工作」；擁有者 2026-12-29 決定：有進度就繼續等＋閒置上限＋硬上限）。

一般指令一次最多 600 秒（link.MAX_TIMEOUT_S）。宣告檔在某個寫入類指令寫：

    "events": true                 這個指令會在 stdout 印進度事件（packs/cli_events.py）＝長工作
    "idle_timeout": 600            （選填）多久沒有新進度就停，秒；最多 IDLE_MAX_S（600）
    "max_runtime": 14400           （選填）最長跑多久，秒；最多 HARD_MAX_S（14400＝4 小時）

寫更大的一律夾到上限；沒寫 events 的指令完全照舊（600 秒、一行事件都不解析）。

- 在背景跑：聊天先回「開始了＋工作編號」；`/<群組>_jobs` 看狀態、`/<群組>_cancel_job <編號>` 取消；
  做完把結果送回原本的對話（跟一般指令同一個 finish：顯示、失敗信封、needs_confirm）。
- 計時用 vendor JobRunner 本來就有的兩個機制（不改 vendor、不另起爐灶）：
  · 硬上限＝JobRunner 的 timeout（process.wait 到時間就收整棵樹；**沒有任何方法延長**，程式印什麼都一樣）。
  · 閒置上限＝JobRunner 的 deadline；看到「有進度」的事件就用 extend() 把 deadline 推到「現在＋閒置上限」。
    多久沒有新進度＝deadline 到了＝JobRunner 收整棵樹。
- 同一個服務一次一個長工作；長工作只能放在寫入類指令（link.tighten_problems 擋），跑的時候占著那個服務的寫入
  （ADR 0067 決定 6）：同一個服務的其他寫入直接回「正在做長工作」，不會排隊等好幾個小時。
- stdin 照舊（沒宣告 stdin＝DEVNULL）。「禮貌取消」（cancel／grace：先叫程式自己停、等一下再收）這一版不做：
  vendor 的 JobRunner 寫完 stdin 就關，要做得改 vendor 或自己開程序；宣告了 cancel／grace 的服務接不上（link 擋），
  停的時候一律整棵樹收（跟逾時一樣）。
- **不活過 SYNOX 重開**（ADR 0064）：每個長工作都登記在子程序帳本（procs.track），SYNOX 關掉時 kill_all 收整棵樹；
  Windows 的 Job Object（KILL_ON_JOB_CLOSE）是第二層（SYNOX 當掉也收）。工作紀錄只在記憶體，重開就沒有。
- 只對連接的本機服務生效（loader 只在 pack.link 不是 None 時走這裡）；寫入權、核准、changed、提權照舊在前面做完。

測試注入假的 JobRunner（tests/test_link_jobs.py），不執行任何外部程式。
"""

from __future__ import annotations

import itertools
import logging
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, List, Optional, Tuple

from synox.packs import cli_events

IDLE_MAX_S = 600            # 閒置上限最多幾秒（多久沒有新進度就收掉）
HARD_MAX_S = 14400          # 硬上限最多幾秒（4 小時；不能被進度延長）
IDLE_MIN_S = 30
HARD_MIN_S = 60
TICK_S = 1.0                # 多久讀一次輸出
READ_CHUNK = 1 << 20        # 一次最多讀多少位元組（洪水也不會一次吃光記憶體）
MAX_EVENTS_PER_READ = 50    # 一次讀到的事件最多算幾個（多的丟掉，不算錯）
HISTORY = 20                # 記憶體裡留幾筆結束的
LEAF_STATUS, LEAF_CANCEL = "jobs", "cancel_job"
RESERVED = (LEAF_STATUS, LEAF_CANCEL)
FIELDS = ("events", "idle_timeout", "max_runtime")
NOT_YET = ("cancel", "grace")

WORKING, COMPLETED, FAILED, CANCELLED = "working", "completed", "failed", "cancelled"   # MCP Tasks 的狀態名
STATE_TEXT = {WORKING: "⏳ 在跑", COMPLETED: "✅ 做完了", FAILED: "❌ 失敗", CANCELLED: "🛑 取消了"}
WHY_IDLE, WHY_HARD, WHY_USER, WHY_SHUTDOWN = "idle", "hard", "user", "shutdown"


# ── 宣告 ─────────────────────────────────────────────────────────────

def _seconds(value) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        return None
    return float(value)


def field_problems(c: dict, where: str) -> List[str]:
    """commands[] 的 events／idle_timeout／max_runtime 形狀（[]＝對）。cancel／grace 另外由 link 擋（這一版不支援）。"""
    out: List[str] = []
    if "events" in c and not isinstance(c["events"], bool):
        out.append(f"{where} 的 events 要是 true 或 false")
    for key in ("idle_timeout", "max_runtime"):
        if key in c and _seconds(c[key]) is None:
            out.append(f"{where} 的 {key} 要是大於 0 的秒數")
    if ("idle_timeout" in c or "max_runtime" in c) and c.get("events") is not True:
        out.append(f"{where} 寫了 idle_timeout／max_runtime 就要寫 \"events\": true（長工作才有這兩個上限）")
    return out


def is_long(c: dict) -> bool:
    return isinstance(c, dict) and c.get("events") is True


def limits_of(c: dict) -> Tuple[float, float]:
    """(閒置上限, 硬上限)，秒。沒寫的用最大值；寫更大的夾到 IDLE_MAX_S／HARD_MAX_S；硬上限不會比閒置短。"""
    c = c if isinstance(c, dict) else {}
    idle = _seconds(c.get("idle_timeout")) or IDLE_MAX_S
    hard = _seconds(c.get("max_runtime")) or HARD_MAX_S
    idle = min(max(idle, IDLE_MIN_S), IDLE_MAX_S)
    hard = min(max(hard, HARD_MIN_S), HARD_MAX_S)
    return idle, max(hard, idle)


# ── 一筆長工作 ───────────────────────────────────────────────────────

@dataclass
class LongJob:
    id: str
    pack: str
    command: str
    chat_id: Any
    user_id: Any
    idle: float
    hard: float
    started: datetime
    t0: float = field(default_factory=time.monotonic)
    state: str = WORKING
    why: str = ""                         # 停下來的原因：idle｜hard｜user｜shutdown（正常結束＝""）
    tracker: cli_events.Tracker = field(default_factory=cli_events.Tracker)
    runner_job: Any = field(default=None, repr=False)
    runner: Any = field(default=None, repr=False)
    token: Optional[int] = field(default=None, repr=False)
    finished_at: Optional[datetime] = None
    _offset: int = field(default=0, repr=False)
    _buf: bytes = field(default=b"", repr=False)
    _mu: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _ready: threading.Event = field(default_factory=threading.Event, repr=False)

    def line(self) -> str:
        if self.finished_at is not None:
            took = (self.finished_at - self.started).total_seconds()
        else:
            took = time.monotonic() - self.t0
        progress = self.tracker.text()
        return (f"#{self.id} {self.command}：{STATE_TEXT[self.state]}（{max(0, int(took // 60))} 分鐘）"
                + (f"　{progress}" if progress else ""))


def _say(api, chat_id, text) -> None:
    try:
        api.send_message(chat_id, text)
    except Exception:
        logging.exception("[LINKJOB] reply to %s failed", chat_id)


class LongJobs:
    """一個 SYNOX 一份（manager(app)）。"""

    def __init__(self, tick: float = TICK_S):
        self._tick = tick
        self._ids = itertools.count(1)
        self._mu = threading.Lock()
        self._jobs: Dict[str, LongJob] = {}

    # 查
    def running(self, pack: str) -> Optional[LongJob]:
        with self._mu:
            return next((j for j in self._jobs.values() if j.pack == pack and j.state == WORKING), None)

    def get(self, job_id: str) -> Optional[LongJob]:
        with self._mu:
            return self._jobs.get(str(job_id).strip().lstrip("#"))

    def list(self, pack: Optional[str] = None) -> List[LongJob]:
        with self._mu:
            jobs = [j for j in self._jobs.values() if pack is None or j.pack == pack]
        return sorted(jobs, key=lambda j: (j.state != WORKING, -int(j.id)))

    def busy_text(self, pack: str, group: str) -> str:
        """同一個服務有長工作在跑：給一般寫入的回覆（空字串＝沒有）。"""
        job = self.running(pack)
        if job is None:
            return ""
        return (f"⏳ {pack} 正在做長工作 #{job.id}（{job.command}），同一個服務一次只寫一件；"
                f"做完再叫，或 /{group}_{LEAF_CANCEL} {job.id} 取消它。")

    # 開
    def start(self, *, pack: str, group: str, command: str, cli, args: List[str], stdin: Optional[str], spec: dict,
              api, chat_id, user, finish: Callable[[Any], None], cleanup: Callable[[], None],
              write_lock: Optional[threading.Lock] = None) -> Tuple[Optional[LongJob], str]:
        """開一個長工作。回 (工作, 給人看的一句)；沒開成＝(None, 原因)（cleanup 已經叫過）。
        finish(reply)：結束（含閒置／硬上限收掉）時呼叫；取消的（人按的、SYNOX 關掉）不叫 finish、只叫 cleanup。"""
        idle, hard = limits_of(spec)
        runner = cli._jobs
        clock = getattr(runner, "_now", datetime.now)
        with self._mu:
            other = next((j for j in self._jobs.values() if j.pack == pack and j.state == WORKING), None)
            if other is not None:
                cleanup()
                return None, (f"⏳ {pack} 已經有一個長工作在跑：#{other.id}（{other.command}）。同一個服務一次一個；"
                              f"/{group}_{LEAF_STATUS} 看進度，/{group}_{LEAF_CANCEL} {other.id} 取消。")
            if write_lock is not None and not write_lock.acquire(blocking=False):
                cleanup()
                return None, f"⏳ {pack} 正在寫別的東西，同一個服務一次只寫一件；等一下再叫。"
            job = LongJob(str(next(self._ids)), pack, command, chat_id, getattr(user, "tg_id", None),
                          idle, hard, clock(), runner=runner)
            self._jobs[job.id] = job
            self._trim()

        def give_back():
            if write_lock is not None:
                try:
                    write_lock.release()
                except RuntimeError:
                    pass

        problem = cli.unavailable()
        rj = None
        if not problem:
            try:
                # timeout＝硬上限（JobRunner 收整棵樹，沒有延長的路）；deadline＝閒置上限（看到進度才 extend）
                rj = runner.start(cli._job_name(args), cli.argv(*args), cwd=cli.cwd, timeout=hard, env=cli._env(),
                                  input_text=stdin, deadline=job.started + timedelta(seconds=idle),
                                  on_done=lambda finished, _j=job: self._done(_j, finished, api, finish, cleanup,
                                                                              give_back))
            except OSError as e:
                problem = f"叫不起來：{e}"
        if rj is None:
            with self._mu:
                self._jobs.pop(job.id, None)
            give_back()
            cleanup()
            return None, f"❌ {command}：{problem or '叫不起來'}"
        job.runner_job = rj
        from synox import procs
        job.token = procs.track("link_job", f"{pack}.{command}", None, kill=lambda _j=job: self._stop(_j, WHY_SHUTDOWN))
        job._ready.set()
        threading.Thread(target=self._watch, args=(job,), daemon=True, name=f"LinkJob-{job.id}").start()
        logging.info("[LINKJOB] #%s %s.%s started (idle %ss, max %ss)", job.id, pack, command, int(idle), int(hard))
        return job, (f"⏳ {command} 開始了（長工作 #{job.id}）。做完把結果傳到這裡；"
                     f"{max(1, int(idle // 60))} 分鐘沒有新進度、或跑超過 {hard / 3600:g} 小時會自動停。\n"
                     f"看進度：/{group}_{LEAF_STATUS}　取消：/{group}_{LEAF_CANCEL} {job.id}")

    # 停
    def cancel(self, job_id: str) -> Optional[LongJob]:
        job = self.get(job_id)
        if job is None or job.state != WORKING or job.runner_job is None:
            return None
        self._stop(job, WHY_USER)
        return job

    @staticmethod
    def _stop(job: LongJob, why: str) -> None:
        with job._mu:
            if job.state != WORKING or job.runner_job is None:
                return
            job.why = job.why or why
        try:
            job.runner.cancel(job.runner_job.id)        # JobRunner.cancel：Job Object 收整棵樹（狀態 cancelled）
        except Exception:
            logging.exception("[LINKJOB] could not stop #%s", job.id)

    def stop_all(self, why: str = WHY_SHUTDOWN) -> int:
        n = 0
        for job in self.list():
            if job.state == WORKING:
                self._stop(job, why)
                n += 1
        return n

    # 讀輸出、算閒置
    def _watch(self, job: LongJob) -> None:
        rj = job.runner_job
        while not rj.done.wait(self._tick):
            try:
                self.pump(job)
            except Exception:
                logging.exception("[LINKJOB] reading #%s failed", job.id)

    def pump(self, job: LongJob) -> int:
        """讀新的輸出、認事件；有進度就把閒置 deadline 推到「現在＋閒置上限」。回這次認到幾個事件。"""
        rj = job.runner_job
        if rj is None:
            return 0
        with job._mu:
            try:
                with open(rj.log_path, "rb") as f:
                    f.seek(job._offset)
                    chunk = f.read(READ_CHUNK)
            except OSError:
                return 0
            job._offset += len(chunk)
            lines = (job._buf + chunk).split(b"\n")
            job._buf = lines.pop()
            if len(job._buf) > cli_events.MAX_LINE:          # 一直不換行的輸出：丟掉，不累積
                job._buf = b""
            seen, moved = 0, False
            for raw in lines:
                event = cli_events.parse(raw.decode("utf-8", errors="replace"))
                if event is None:
                    continue
                seen += 1
                if seen > MAX_EVENTS_PER_READ:
                    continue
                moved = job.tracker.feed(event) or moved
            working = job.state == WORKING
        if moved and working:
            self._touch(job)
        return seen

    @staticmethod
    def _touch(job: LongJob) -> None:
        rj, runner = job.runner_job, job.runner
        current = getattr(rj, "deadline", None)
        if current is None or runner is None:
            return
        clock = getattr(runner, "_now", datetime.now)
        delta = (clock() + timedelta(seconds=job.idle) - current).total_seconds()
        if delta > 0:
            runner.extend(rj.id, delta)       # 只動 deadline（閒置）；硬上限是 timeout，沒有延長的路

    # 結束
    def _done(self, job: LongJob, rj, api, finish, cleanup, give_back) -> None:
        job._ready.wait(5)
        try:
            self.pump(job)
        except Exception:
            logging.exception("[LINKJOB] last read of #%s failed", job.id)
        from isdtelekit.jobs.cli import CliReply
        from isdtelekit.jobs.runner import CANCELLED as R_CANCELLED, TIMED_OUT, read_log
        from synox import procs
        procs.untrack(job.token)
        give_back()
        raw = read_log(rj.log_path)
        code = rj.returncode if rj.returncode is not None else 1
        why = job.why
        if rj.state == TIMED_OUT and not why:
            why = WHY_HARD if time.monotonic() - job.t0 >= job.hard - 1 else WHY_IDLE
        job.finished_at = rj.finished_at or datetime.now()
        if rj.state == R_CANCELLED or why in (WHY_USER, WHY_SHUTDOWN):
            job.state, job.why = CANCELLED, why or WHY_USER
            _say(api, job.chat_id,
                 f"🛑 長工作 #{job.id}（{job.command}）已取消，連同它開的子程序一起停了。" if job.why == WHY_USER else
                 f"🛑 SYNOX 關掉了，長工作 #{job.id}（{job.command}）一起停了（不會活過重開；要做請重新叫）。")
            logging.info("[LINKJOB] #%s cancelled (%s)", job.id, job.why)
            cleanup()
            return
        if why == WHY_IDLE:
            reply = CliReply(code or 1, {"reason": f"逾時：{max(1, int(job.idle // 60))} 分鐘沒有新的進度，"
                                                   f"已停止（連同子程序）"}, raw, rj.id)
        elif why == WHY_HARD:
            reply = CliReply(code or 1, {"reason": f"逾時：超過 {job.hard / 3600:g} 小時的上限，已停止（連同子程序）"},
                             raw, rj.id)
        else:
            data = cli_events.result_of(raw)
            if data is None:
                tail = " ".join(ln for ln in raw.splitlines() if not cli_events.is_event(ln))
                tail = " ".join(tail.split())[-300:]
                reply = CliReply(code if code != 0 else 1,
                                 {"reason": f"沒有回 JSON（{rj.state}）：{tail or '沒有輸出'}"}, raw, rj.id)
            else:
                reply = CliReply(code, data, raw, rj.id)
        job.why = why
        job.state = COMPLETED if reply.ok else FAILED
        logging.info("[LINKJOB] #%s %s (%s)", job.id, job.state, why or rj.state)
        _say(api, job.chat_id, f"🏁 長工作 #{job.id}（{job.command}）結束：{STATE_TEXT[job.state]}")
        finish(reply)

    def _trim(self) -> None:
        done = sorted((j for j in self._jobs.values() if j.state != WORKING), key=lambda j: int(j.id))
        for j in done[:max(0, len(done) - HISTORY)]:
            self._jobs.pop(j.id, None)


_MANAGER_MU = threading.Lock()


def manager(app) -> LongJobs:
    with _MANAGER_MU:
        jobs = app.extras.get("synox_link_jobs")
        if jobs is None:
            jobs = app.extras["synox_link_jobs"] = LongJobs()
        return jobs


# ── 聊天裡看狀態、取消（只在有長工作的連接服務上掛） ─────────────────────

def install_leaves(app, pack) -> None:
    """/<群組>_jobs（看這個服務的長工作；READ）與 /<群組>_cancel_job <編號>（WRITE：寫入權關著就不能用）。
    兩個都不給 AI：進度的 message 是工具印的資料，不進 AI；取消要人自己下。"""
    from isdtelekit.core.registry import READ, WRITE
    m = pack.manifest
    group = m.group

    def status(api, chat_id, user, args):
        jobs = manager(app).list(m.name)
        if args:
            jobs = [j for j in jobs if j.id == str(args[0]).strip().lstrip("#")]
        if not jobs:
            _say(api, chat_id, f"{m.title} 目前沒有長工作（只記這次開 SYNOX 之後的）。")
            return
        lines = [f"🧰 {m.title} 的長工作"] + [j.line() for j in jobs[:10]]
        if any(j.state == WORKING for j in jobs):
            lines.append(f"\n取消：/{group}_{LEAF_CANCEL} <編號>")
        _say(api, chat_id, "\n".join(lines))

    def cancel(api, chat_id, user, args):
        if not args:
            _say(api, chat_id, f"用法：/{group}_{LEAF_CANCEL} <編號>（編號看 /{group}_{LEAF_STATUS}）")
            return
        wanted = str(args[0]).strip().lstrip("#")
        job = manager(app).get(wanted)
        if job is None or job.pack != m.name or job.state != WORKING:
            _say(api, chat_id, f"❌ {m.title} 沒有在跑的長工作 #{wanted}。")
            return
        _say(api, chat_id, f"🛑 正在停 #{job.id}（{job.command}）……")
        manager(app).cancel(job.id)

    pack.group.leaf(LEAF_STATUS, status, "看長工作的進度", usage="[編號]", effect=READ, ai=False)
    pack.group.leaf(LEAF_CANCEL, cancel, "取消在跑的長工作（連同子程序）", usage="<編號>", effect=WRITE, ai=False)
