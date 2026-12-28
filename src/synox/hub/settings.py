"""
外部入口的開關：data/hub/settings.json（ADR 0071 決定 9；資料版本 ADR 0044 的鏈 HUB_SETTINGS）。

    {"schema_version": 1, "enabled": false, "write": false, "expires_at": null,
     "changed_at": <epoch 秒>, "changed_by": <tg id>, "via": "web-local"|"cli"|"expired"|"elevated"}

- 預設關。**只有**網頁（擁有者、這台電腦、要時先解鎖；hub/web.py）能開；終端機只能關（hub/cli.py）。
- 開的時候一定有到期時間（DAYS 裡選一個，預設 30）；到了 service 自己關（via="expired"）。
- write：外部入口發起的 WRITE 可以不出核准卡（預設 false＝要卡；DANGER 永遠要卡）。
- 寫檔一律目前的版本；比這版新的檔＝不寫、當作關（不准用舊格式蓋過去）；壞掉＝當作關。
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from typing import Any, Callable, Dict, Optional, Tuple

from synox.datastore.migrate import Chain
from synox.datastore.versioned import TooNewError, atomic_write_bytes

FILE = os.path.join("hub", "settings.json")
DAYS = (1, 7, 30, 90)
DEFAULT_DAYS = 30
VIA = ("web-local", "web", "cli", "expired", "elevated", "test")

HUB_SETTINGS = Chain("hub_settings", current=1, title="外部入口的開關 hub/settings.json")


@HUB_SETTINGS.step(0)
def _settings_v0(data):
    """0 → 1：沒有版本號（不應該有人寫過）：照 v1 的欄位整理，看不懂的一律當作關。"""
    return {"schema_version": 1, "enabled": data.get("enabled") is True, "write": data.get("write") is True,
            "expires_at": _num(data.get("expires_at")), "changed_at": _num(data.get("changed_at")),
            "changed_by": data.get("changed_by") if isinstance(data.get("changed_by"), int) else None,
            "via": data.get("via") if data.get("via") in VIA else ""}


def _num(value) -> Optional[float]:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def off() -> Dict[str, Any]:
    return {"schema_version": HUB_SETTINGS.current, "enabled": False, "write": False, "expires_at": None,
            "changed_at": None, "changed_by": None, "via": ""}


class HubSettings:

    def __init__(self, data_dir: str, clock: Callable[[], float] = time.time):
        self.path = os.path.join(data_dir, FILE)
        self._clock = clock
        self._lock = threading.Lock()
        self.writable = True

    def read(self) -> Dict[str, Any]:
        """現在的設定（v1 的形狀）。沒有檔＝關；壞掉＝關；比這版新＝關且之後不寫。"""
        with self._lock:
            return self._read()

    def _read(self) -> Dict[str, Any]:
        try:
            with open(self.path, "rb") as f:
                raw = json.loads(f.read(64 * 1024).decode("utf-8"))
        except FileNotFoundError:
            return off()
        except (OSError, ValueError, UnicodeDecodeError):
            logging.warning("[HUB] settings.json unreadable; treating the external entry as off")
            return off()
        if not isinstance(raw, dict):
            return off()
        try:
            data = HUB_SETTINGS.upgrade_data(dict(raw), where="hub/settings.json")
        except TooNewError:
            logging.warning("[HUB] settings.json is from a newer SYNOX; treating the external entry as off")
            self.writable = False
            return off()
        except Exception:
            logging.exception("[HUB] settings.json could not be upgraded; treating the external entry as off")
            return off()
        out = off()
        out.update({k: data.get(k) for k in out if k in data})
        out["enabled"] = out.get("enabled") is True
        out["write"] = out.get("write") is True
        return out

    def _write(self, data: Dict[str, Any]) -> None:
        if not self.writable:
            raise TooNewError("hub/settings.json 是比較新的 SYNOX 寫的，這一版不改它。")
        data = HUB_SETTINGS.upgrade_data(dict(data))
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        atomic_write_bytes(self.path, json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8"))

    def enable(self, *, days: int, write: bool, by: int, via: str) -> Dict[str, Any]:
        """打開（只有 hub/web.py 叫，via="web-local"）。days 不在 DAYS 裡＝ValueError。"""
        if days not in DAYS:
            raise ValueError(f"有效天數只能是 {DAYS}")
        now = self._clock()
        with self._lock:
            data = {"schema_version": HUB_SETTINGS.current, "enabled": True, "write": bool(write),
                    "expires_at": now + days * 86400, "changed_at": now, "changed_by": int(by), "via": via}
            self._write(data)
            return data

    def set_write(self, write: bool, *, by: int, via: str) -> Dict[str, Any]:
        with self._lock:
            data = self._read()
            if not data["enabled"]:
                return data
            data.update(write=bool(write), changed_at=self._clock(), changed_by=int(by), via=via)
            self._write(data)
            return data

    def disable(self, *, by: Optional[int], via: str) -> Dict[str, Any]:
        with self._lock:
            data = off()
            data.update(changed_at=self._clock(), changed_by=by, via=via)
            try:
                self._write(data)
            except TooNewError:
                pass
            return data

    def active(self) -> Tuple[bool, Dict[str, Any]]:
        """(現在開著嗎, 設定)。到期了＝自動關（寫回 via="expired"）。"""
        data = self.read()
        if not data["enabled"]:
            return False, data
        expires = data.get("expires_at")
        if not isinstance(expires, (int, float)) or expires <= self._clock():
            logging.info("[HUB] the external entry expired; turning it off")
            return False, self.disable(by=None, via="expired")
        return True, data
