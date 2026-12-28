"""
收發資料夾（ADR 0071 決定 2）：命令列寫請求、SYNOX 拿請求並回覆。不開任何埠。

    <root>/state.json      SYNOX 寫（外部入口開著才有）：pid、開始時間、到期時間、版本
    <root>/in/tmp/         命令列先寫在這裡
    <root>/in/new/         寫完改名進來（maildir 的做法：讀的人只看 new，不會讀到寫一半的）
    <root>/work/           SYNOX 先把 new 裡的項目**改名**進來（改名搬的是連結本身，不會跟到目標），再在這裡檢查、讀
    <root>/out/            SYNOX 回覆：先寫 out/.tmp-<id> 再改名成 out/<id>.json；命令列讀完刪掉

SYNOX 這邊（Spool）的檢查順序：改名進 work → lstat：一般檔、不是連結／reparse point、只有一個硬連結 →
最多讀 MAX_REQUEST_BYTES＋1（不信 stat 的大小）→ JSON → 形狀 → 過期（寫好超過 PICKUP_S 秒＝丟掉）。
命令列這邊（Client）：先看 state.json（沒有＝外部入口沒開或 SYNOX 沒在跑）→ 寫請求 → 等 out/<id>.json。

這個檔不 import synox 的其他模組（命令列、MCP 伺服器在 SYNOX 沒開時也要用）。
"""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
import stat
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from synox.hub import paths, protocol as P

NAME_RE = re.compile(r"^([0-9a-f]{32})\.json$")
OWN_TMP_RE = re.compile(r"^\.tmp-[0-9a-f]{12}$")
MAX_CLAIM = 50


def _now() -> float:
    return time.time()


def atomic_json(path: str, data: Any) -> None:
    """先寫同一個資料夾裡的暫存檔再改名（讀的人不會讀到寫一半的）。"""
    folder = os.path.dirname(path)
    tmp = os.path.join(folder, f".tmp-{secrets.token_hex(6)}")
    blob = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(blob)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def read_limited(path: str, limit: int) -> Optional[bytes]:
    """最多讀 limit＋1 個位元組；超過 limit＝None。POSIX 加 O_NOFOLLOW。"""
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags)
    with os.fdopen(fd, "rb") as f:
        blob = f.read(limit + 1)
    return None if len(blob) > limit else blob


def plain_file(path: str) -> str:
    """""＝是一般檔、不是連結、只有一個硬連結；否則是原因。"""
    if paths.is_link_like(path):
        return "link"
    try:
        st = os.lstat(path)
    except OSError:
        return "missing"
    if not stat.S_ISREG(st.st_mode):
        return "not_file"
    if getattr(st, "st_nlink", 1) != 1:
        return "hardlink"
    return ""


def _remove(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


# ── SYNOX 這邊 ─────────────────────────────────────────────────────────

class Spool:

    def __init__(self, root: str, clock: Callable[[], float] = _now):
        self.root = root
        self._clock = clock

    def _p(self, *parts: str) -> str:
        return os.path.join(self.root, *parts)

    def prepare(self) -> str:
        """建好資料夾、清掉 work 裡上次留下的；回 ""＝可以用，否則是不能用的原因。"""
        why = paths.ensure(self.root)
        if why:
            return why
        for path in self._own_files(self._p("work")):
            _remove(path)
        return ""

    def _safe(self, folder: str) -> bool:
        """這個子資料夾現在還能碰嗎：上一層與它自己都不是連結／reparse point（每次掃之前都看，別人可能剛換掉）。"""
        return not paths.is_link_like(self.root) and paths.unsafe_reason(folder) == ""

    def _own_files(self, folder: str, limit: int = 1000) -> List[str]:
        """只列「我們自己的檔名」（<32 個十六進位字>.json、.tmp-…）、而且是檔案（不是資料夾）；別的名字一律不碰（不搬、不刪）。
        資料夾不安全＝空清單。"""
        if not self._safe(folder):
            return []
        out: List[str] = []
        try:
            with os.scandir(folder) as it:
                for entry in it:
                    if not (NAME_RE.match(entry.name) or OWN_TMP_RE.match(entry.name)):
                        continue
                    try:
                        if entry.is_dir(follow_symlinks=False) or (paths.is_link_like(entry.path)
                                                                   and os.path.isdir(entry.path)):
                            continue                  # 資料夾、junction：不搬、不刪（刪不掉，也不是我們寫的）
                    except OSError:
                        continue
                    out.append(entry.path)
                    if len(out) >= limit:
                        break
        except OSError:
            pass
        return out

    def claim(self, limit: int = MAX_CLAIM) -> List[Tuple[str, Optional[dict], str]]:
        """拿走 in/new 裡的請求：[(id, 請求或 None, 問題)]。問題非空＝這個請求不處理（呼叫端回一個錯誤）。
        只碰 <id>.json 這種名字（別的名字留著不動、不讀）；in/new 或 work 不安全＝什麼都不拿。"""
        out: List[Tuple[str, Optional[dict], str]] = []
        now = self._clock()
        if not self._safe(self._p("work")):
            return out
        found = [p for p in self._own_files(self._p("in", "new"), limit * 4) if NAME_RE.match(os.path.basename(p))]
        for src in sorted(found)[:limit]:
            name = os.path.basename(src)
            rid = NAME_RE.match(name).group(1)
            dst = self._p("work", name)
            try:
                os.replace(src, dst)                  # 先搬進自己的處理區（連結搬的是連結本身）
            except OSError:
                continue
            req, problem = self._read(dst, now)
            _remove(dst)
            if problem == "expired":
                logging.info("[HUB] dropped an expired request")
                continue                             # 命令列早就放棄了：不執行、不回
            out.append((rid, req, problem))
        return out

    def _read(self, path: str, now: float) -> Tuple[Optional[dict], str]:
        why = plain_file(path)
        if why:
            return None, "unsafe:" + why
        try:
            mtime = os.lstat(path).st_mtime
            blob = read_limited(path, P.MAX_REQUEST_BYTES)
        except OSError:
            return None, "unreadable"
        if blob is None:
            return None, "too_large"
        if now - mtime > P.PICKUP_S:
            return None, "expired"
        try:
            req = json.loads(blob.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return None, "json"
        problem = P.request_problem(req)
        if problem:
            return None, problem
        at = float(req["at"])
        if now - at > P.PICKUP_S:
            return None, "expired"
        if at - now > 60:
            return None, "at 在未來"
        return req, ""

    def respond(self, rid: str, envelope: Dict[str, Any]) -> None:
        if not P.ID_RE.match(rid or ""):
            return
        envelope = dict(envelope)
        envelope.setdefault(P.KEY, P.VERSION)
        envelope["id"] = rid
        try:
            atomic_json(self._p("out", f"{rid}.json"), envelope)
        except OSError:
            logging.exception("[HUB] cannot write a reply")

    def sweep(self) -> None:
        """清掉沒人拿的回覆（OUT_KEEP_S）、寫一半的暫存（TMP_KEEP_S）。只碰自己的檔名。"""
        now = self._clock()
        for folder, keep in ((self._p("out"), P.OUT_KEEP_S), (self._p("in", "tmp"), P.TMP_KEEP_S)):
            for path in self._own_files(folder):
                try:
                    if now - os.lstat(path).st_mtime > keep:
                        _remove(path)
                except OSError:
                    continue

    def clear(self) -> None:
        """外部入口關掉：還沒處理的請求、回覆、狀態檔都刪掉（資料夾留著）。只碰自己的檔名、只在資料夾安全時。"""
        for folder in (self._p("in", "new"), self._p("in", "tmp"), self._p("work"), self._p("out")):
            for path in self._own_files(folder):
                _remove(path)
        if not paths.is_link_like(self.root) and not plain_file(self._p(paths.STATE)):
            _remove(self._p(paths.STATE))

    def write_state(self, state: Dict[str, Any]) -> None:
        data = {P.KEY: P.VERSION, **state}
        try:
            atomic_json(self._p(paths.STATE), data)
        except OSError:
            logging.exception("[HUB] cannot write state.json")

    def remove_state(self) -> None:
        _remove(self._p(paths.STATE))


# ── 命令列這邊 ─────────────────────────────────────────────────────────

class Client:

    def __init__(self, root: str, clock: Callable[[], float] = _now, sleep: Callable[[float], None] = time.sleep,
                 poll: float = 0.1):
        self.root = root
        self._clock = clock
        self._sleep = sleep
        self.poll = poll

    def _p(self, *parts: str) -> str:
        return os.path.join(self.root, *parts)

    def state(self) -> Optional[dict]:
        """state.json（外部入口開著、SYNOX 在跑才有）；沒有、讀不懂、不安全＝None。"""
        path = self._p(paths.STATE)
        if plain_file(path):
            return None
        try:
            blob = read_limited(path, 16 * 1024)
            data = json.loads((blob or b"").decode("utf-8"))
        except (OSError, ValueError, UnicodeDecodeError):
            return None
        return data if isinstance(data, dict) and data.get(P.KEY) == P.VERSION else None

    def send(self, op: str, args: Dict[str, Any], client: str = "cli") -> str:
        rid = secrets.token_hex(16)
        req = {P.KEY: P.VERSION, "id": rid, "op": op, "client": P.clean_client(client), "at": self._clock(),
               "args": args or {}}
        blob = json.dumps(req, ensure_ascii=False).encode("utf-8")
        if len(blob) > P.MAX_REQUEST_BYTES:
            raise ValueError("too_large")
        for folder in (self._p("in", "tmp"), self._p("in", "new")):
            if paths.unsafe_reason(folder):
                raise OSError("spool_unsafe")
        tmp = self._p("in", "tmp", f"{rid}.json")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(blob)
        os.replace(tmp, self._p("in", "new", f"{rid}.json"))
        return rid

    def wait(self, rid: str, timeout: float, no_pickup: float = P.NO_PICKUP_S) -> Dict[str, Any]:
        """等回覆：拿到＝回覆的信封（讀完刪掉）；no_pickup 秒還沒被拿走＝no_response（把請求收回）；timeout＝timeout。"""
        start = self._clock()
        pending = self._p("in", "new", f"{rid}.json")
        out = self._p("out", f"{rid}.json")
        while True:
            if os.path.exists(out) and not plain_file(out):
                try:
                    blob = read_limited(out, 8 * 1024 * 1024)
                    data = json.loads((blob or b"{}").decode("utf-8"))
                except (OSError, ValueError, UnicodeDecodeError):
                    data = P.error("internal", "SYNOX 的回覆讀不懂。")
                _remove(out)
                return data if isinstance(data, dict) else P.error("internal", "SYNOX 的回覆讀不懂。")
            waited = self._clock() - start
            if waited >= no_pickup and os.path.exists(pending):
                try:
                    os.remove(pending)               # 收回：之後 SYNOX 才醒來也不會執行
                    return P.error("no_response")
                except FileNotFoundError:
                    pass                             # 剛好被 SYNOX 拿走了：照常等回覆（不能說「沒執行」）
                except OSError:
                    return P.error("no_response", "SYNOX 沒有回應，而且請求收不回來：它之後可能還是會執行，"
                                                  "重送之前先用 synox task 看一下。")
            if waited >= timeout:
                return {**P.error("timeout"), "status": P.WORKING}
            self._sleep(self.poll)

    def request(self, op: str, args: Optional[Dict[str, Any]] = None, *, client: str = "cli",
                timeout: float = 30.0) -> Dict[str, Any]:
        try:
            rid = self.send(op, args or {}, client)
        except ValueError:
            return P.error("too_large")
        except OSError as e:
            return P.error("spool_unsafe" if str(e) == "spool_unsafe" else "no_response")
        return self.wait(rid, timeout)
