"""
連接的本機服務的「輸出不留紀錄」（ADR 0067「不留紀錄的指令」）：宣告檔在某個指令寫

    "log": false                    這個指令的輸出不留在 SYNOX 的工作紀錄（data/job_logs）

沒寫或寫 true＝照舊（輸出整份留在 job_logs，30 天後刪）。用途：會把私人內容整篇印出來的指令（例如讀日記全文）。

- **只對連接的本機服務生效**（loader 只在 pack.link 不是 None 時走這裡）。裝進來的工具寫了也照舊留紀錄：
  第三方工具不能把自己的輸出從擁有者查問題的紀錄裡藏起來。欄位形狀（要是 true／false）在 manifest 第 1 關查。
- 子程序的輸出不寫進 job_logs：JobRunner 的 log_path 指到 data/job_quiet/<亂數>.out（備份不收、工具資料夾不能叫這個名字），
  SYNOX 讀完結果就刪。給人看的回覆、給 AI 的結果照常（那是當次對話用的）。
- job_logs 只留一個小檔：哪個指令、何時開始與結束、狀態、結束碼、輸出幾個位元組。沒有輸出內容、沒有參數。
- 錯誤訊息不帶輸出：「沒有回 JSON」不附輸出的最後一段（一般指令會附）。工具自己的失敗信封（reason／message）照舊：
  那是工具自己寫給人看的一句話。
- 長工作（events: true）一樣：進度照讀（從私密檔），結束（含取消、逾時）後刪。
- 刪不掉（例如孫程序還開著那個檔）：記 log（沒有內容）、留給下一次清（purge：不是正在跑的就刪）。
- 限制：指令的參數（argv）照舊會出現在 SYNOX 主程式 log 的「started」那一行（vendor JobRunner 印的）；
  不想留下來的內容請走 stdin（commands[].stdin），不要放參數。

測試：tests/test_link_quiet.py（假的 JobRunner，不執行任何外部程式）。
"""

from __future__ import annotations

import logging
import os
import secrets
import threading
from datetime import datetime
from typing import List, Optional, Set

from isdtelekit.jobs.cli import EXIT_OK, EXIT_UNAVAILABLE, CliReply, JsonCli, last_json
from isdtelekit.jobs.runner import read_log, safe_name

FIELD = "log"
QUIET_DIR = "job_quiet"          # data/job_quiet/：跑的時候暫放輸出（讀完就刪）
SUFFIX = ".out"
NOTE = "（這個指令宣告了 \"log\": false：輸出不留在工作紀錄，只記下面這幾行）"

_ACTIVE: Set[str] = set()        # 正在用的私密檔（purge 不碰）
_MU = threading.Lock()


def field_problems(c: dict, where: str) -> List[str]:
    """commands[].log 的形狀（[]＝對）。"""
    if FIELD in c and not isinstance(c[FIELD], bool):
        return [f"{where} 的 log 要是 true 或 false（false＝輸出不留在工作紀錄；只對連接的本機服務生效）"]
    return []


def is_quiet(c) -> bool:
    return isinstance(c, dict) and c.get(FIELD) is False


def quiet_dir(data_dir: str) -> str:
    return os.path.join(str(data_dir or "."), QUIET_DIR)


def _new_path(data_dir: str) -> str:
    folder = quiet_dir(data_dir)
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, secrets.token_hex(12) + SUFFIX)
    with _MU:
        _ACTIVE.add(os.path.normcase(os.path.abspath(path)))
    return path


def _forget(path: str) -> None:
    with _MU:
        _ACTIVE.discard(os.path.normcase(os.path.abspath(path)))


def _remove(path: str) -> bool:
    try:
        os.remove(path)
        return True
    except FileNotFoundError:
        return True
    except OSError:
        logging.warning("[QUIET] could not remove a private output file yet; it will be purged later")
        return False


def purge(data_dir: str) -> int:
    """刪掉 data/job_quiet/ 裡不是正在跑的檔（SYNOX 當掉、或上次刪不掉留下來的）。回刪了幾個。"""
    folder = quiet_dir(data_dir)
    try:
        names = os.listdir(folder)
    except OSError:
        return 0
    with _MU:
        active = set(_ACTIVE)
    gone = 0
    for name in names:
        path = os.path.join(folder, name)
        if not name.endswith(SUFFIX) or os.path.normcase(os.path.abspath(path)) in active or not os.path.isfile(path):
            continue
        if _remove(path):
            gone += 1
    return gone


class QuietRunner:
    """JobRunner 的外殼：start 時把輸出放到私密檔；scrub(job) 刪掉它、在 job_logs 留一個沒有內容的小檔。
    其他屬性（extend、cancel、get、_now…）照轉給原本的 JobRunner。"""

    def __init__(self, runner, data_dir: str, label: str):
        self._runner = runner
        self._data_dir = str(data_dir or ".")
        self._label = str(label or "")
        self._mu = threading.Lock()
        self._done: Set[str] = set()

    def __getattr__(self, name):
        return getattr(self._runner, name)

    def start(self, name, argv, **kw):
        path = _new_path(self._data_dir)
        kw["log_path"] = path
        on_done = kw.pop("on_done", None)
        wrapped = None
        if on_done is not None:
            def wrapped(job, _inner=on_done):
                try:
                    _inner(job)
                finally:
                    self.scrub(job)
        try:
            job = self._runner.start(name, argv, on_done=wrapped, **kw)
        except BaseException:
            _forget(path)
            _remove(path)
            raise
        if os.path.normcase(os.path.abspath(job.log_path)) != os.path.normcase(os.path.abspath(path)):
            _forget(path)                    # 執行器自己挑了別的路徑（測試的假執行器）：scrub 照 job.log_path 刪
            _remove(path)
        return job

    def run(self, name, argv, **kw):
        """start 再等它結束（JsonCli.call 用；scrub 由 QuietCli 在讀完結果之後做）。"""
        job = self.start(name, argv, **kw)
        job.done.wait()
        return job

    def _log_root(self) -> str:
        return str(getattr(self._runner, "_log_root", "") or os.path.join(self._data_dir, "job_logs"))

    def scrub(self, job) -> Optional[str]:
        """刪掉這個工作的輸出、在 job_logs 寫摘要（每個工作只做一次）。回摘要檔的路徑。"""
        with self._mu:
            if job.id in self._done:
                return None
            self._done.add(job.id)
        path = job.log_path
        try:
            size = os.path.getsize(path)
        except OSError:
            size = 0
        _remove(path)
        _forget(path)
        started = getattr(job, "started_at", None) or datetime.now()
        finished = getattr(job, "finished_at", None)
        meta = os.path.join(self._log_root(), started.strftime("%Y-%m-%d"),
                            f"{started:%H%M%S}_{job.id}_{safe_name(self._label or job.name)}.log")
        lines = [NOTE,
                 f"command: {self._label or job.name}",
                 f"started: {started.isoformat(timespec='seconds')}",
                 f"finished: {finished.isoformat(timespec='seconds') if finished else ''}",
                 f"state: {getattr(job, 'state', '')}",
                 f"exit: {'' if job.returncode is None else job.returncode}",
                 f"output_bytes: {size}"]
        try:
            os.makedirs(os.path.dirname(meta), exist_ok=True)
            with open(meta, "w", encoding="utf-8") as f:
                f.write("\n".join(lines) + "\n")
        except OSError:
            logging.warning("[QUIET] could not write the job summary for #%s", job.id)
            meta = ""
        job.log_path = meta or path
        return meta or None

    def scrub_id(self, job_id: str) -> None:
        job = self._runner.get(job_id) if job_id else None
        if job is not None:
            self.scrub(job)


def no_json_reason(state: str, raw: str) -> str:
    """「沒有回 JSON」：不附輸出，只說有幾個位元組。"""
    size = len((raw or "").encode("utf-8"))
    return f"沒有回 JSON（{state}）：輸出不留紀錄（{size} 位元組）" if size else f"沒有回 JSON（{state}）：沒有輸出"


class QuietCli(JsonCli):
    """宣告了 "log": false 的指令用的 JsonCli：輸出不留在 job_logs、錯誤訊息不帶輸出。"""

    quiet = True

    def __init__(self, jobs, argv_prefix, *, data_dir: str, label: str, **kw):
        super().__init__(QuietRunner(jobs, data_dir, label), argv_prefix, **kw)

    def call(self, *args: str, timeout: Optional[float] = None, stdin: Optional[str] = None) -> CliReply:
        problem = self.unavailable()
        if problem:
            return CliReply(EXIT_UNAVAILABLE, {"reason": problem})
        try:
            job = self._jobs.run(self._job_name(args), self.argv(*args), cwd=self.cwd,
                                 timeout=self.timeout if timeout is None else timeout, env=self._env(),
                                 input_text=stdin)
        except OSError as e:
            return CliReply(EXIT_UNAVAILABLE, {"reason": f"叫不起來：{e}"})
        try:
            return self.reply_of(job)
        finally:
            self._jobs.scrub(job)

    @staticmethod
    def reply_of(job) -> CliReply:
        raw = read_log(job.log_path)
        data = last_json(raw)
        code = job.returncode if job.returncode is not None else 1
        if data is None:
            return CliReply(code if code != EXIT_OK else 1, {"reason": no_json_reason(job.state, raw)}, raw, job.id)
        return CliReply(code, data, raw, job.id)
