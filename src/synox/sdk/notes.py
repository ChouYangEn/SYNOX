# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 ChouYangEn and the SYNOX Team
"""
丟一張紙條到這台電腦的 SYNOX 收件夾（ADR 0068、docs/tool-protocol.md「紙條」）。

    from synox.sdk import notify
    notify("下載好了：lecture-03.mp4", to="downloader")      # 或命令列：synox-sdk notify --to downloader "…"

不放進單檔版 synox_sdk.py：那個檔會被複製進 pack、過第 2 關的靜態掃描，寫檔的程式碼會讓每個用它的 pack 都要宣告 filesystem 能力。
不用 SYNOX 的程式照 docs/tool-protocol.md 的兩步自己寫就好（先寫 tmp/、再改名進 new/）。格式常數與 inbox_root() 在 author.py（兩邊共用）。
"""

from __future__ import annotations

import os
import time
import uuid
from datetime import datetime
from typing import Optional

from synox.sdk.author import (INBOX_NAME_RE, INBOX_NEW, INBOX_TMP, NOTE_BYTES_MAX, NOTE_LEVELS, NOTE_TEXT_MAX, NOTE_V,
                              _clip, _dumps, _env, inbox_root)


def _now_iso() -> str:
    return datetime.now().astimezone().replace(microsecond=0).isoformat()


def notify(text: str, *, to: str = "", level: str = "info", root: Optional[str] = None) -> bool:
    """丟一張紙條到 SYNOX 的收件夾：`<收件夾>/<to>/new/<時間>-<隨機>.json`（先寫 tmp/ 再改名進 new/，SYNOX 不會讀到寫一半的）。

        notify("下載好了：lecture-03.mp4", to="downloader")

    to：收件夾的名字（擁有者在 SYNOX 那邊用 `python -m synox inbox allow <名字>` 開的；從 SYNOX 叫的工具沒給＝自己的工具名）。
    回 True＝放進去了（**不代表 SYNOX 已經讀到**：SYNOX 每 15 秒看一次，沒開著就等它開）；False＝這個名字的收件夾沒開。
    SYNOX 只把它當純文字通知（標「來源未驗證」、不給 AI、不帶按鈕、不轉手機）；太長截到 500 字，太多會被略過。"""
    name = str(to or _env("SYNOX_PACK_NAME") or "").strip()
    if not INBOX_NAME_RE.match(name):
        raise ValueError(f"notify: to 只能用小寫英數字與 _ -，40 字內（收到 {name!r}）")
    if level not in NOTE_LEVELS:
        raise ValueError(f"notify: level 只能是 {'、'.join(NOTE_LEVELS)}（收到 {level!r}）")
    body = _clip(str(text or "").strip(), NOTE_TEXT_MAX)
    if not body:
        raise ValueError("notify: text 不能是空的")
    box = os.path.join(root or inbox_root(), name)
    new_dir, tmp_dir = os.path.join(box, INBOX_NEW), os.path.join(box, INBOX_TMP)
    if not (os.path.isdir(new_dir) and os.path.isdir(tmp_dir)):
        return False                                # SYNOX 沒開這個收件夾：不自己建（資料夾與權限是 SYNOX 設的）
    note = {"v": NOTE_V, "text": body, "level": level, "at": _now_iso()}
    blob = _dumps(note).encode("utf-8")
    if len(blob) > NOTE_BYTES_MAX:                  # 500 字一定放得下；保險
        raise ValueError("notify: 紙條太大")
    fname = f"{time.strftime('%Y%m%dT%H%M%S')}-{uuid.uuid4().hex[:12]}.json"
    tmp_path = os.path.join(tmp_dir, fname)
    try:
        with open(tmp_path, "xb") as f:
            f.write(blob)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, os.path.join(new_dir, fname))   # 同一個磁碟裡改名：SYNOX 看到的一定是寫完的
    except BaseException:
        try:
            os.remove(tmp_path)
        except OSError:
            pass
        raise
    return True


__all__ = ["notify"]
