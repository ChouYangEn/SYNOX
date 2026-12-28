"""
外部入口的開關（ADR 0071 決定 9；資料版本 ADR 0044 的鏈 HUB_SETTINGS）：

    data/hub/settings.json.enc（保管箱，SYNOX 的金鑰）
      {"schema_version": 1, "enabled": false, "write": false, "expires_at": null,
       "changed_at": <epoch 秒>, "changed_by": <tg id>, "via": "web-local"|"web"|"cli"|"expired"|"elevated"}
    data/hub/off（明文的「關掉」記號：只能讓入口變關，SYNOX 看到就關、把記號拿掉）

- 預設關。**只有**網頁（擁有者、這台電腦、要時先解鎖；hub/web.py）能開；終端機只能關（`synox hub off` 只寫記號）。
- **放在保管箱**：外部的 AI 就算能改這台電腦上的檔，也不能寫一個 JSON 就把入口打開或放寬（要拿到 SYNOX 的金鑰才寫得出來）；
  沒有保管箱＝永遠關著、也打不開。
- 開的時候一定有到期時間（DAYS 裡選一個，預設 30；最長 MAX_DAYS），到了 service 自己關（via="expired"）。
- write：外部入口發起的 WRITE 可以不出核准卡（預設 false＝要卡；DANGER 永遠要卡）。
- 寫檔一律目前的版本；比這版新的檔＝當作關、不覆蓋；解不開（壞檔、換了金鑰）＝當作關、改名 .corrupt-<時間> 留著。
"""

from __future__ import annotations

import logging
import os
import threading
import time
from typing import Any, Callable, Dict, Optional, Tuple

from synox.datastore.migrate import Chain
from synox.datastore.versioned import TooNewError

VAULT_NAME = "settings"
FILE = os.path.join("hub", "settings.json.enc")
OFF_MARK = os.path.join("hub", "off")
DAYS = (1, 7, 30, 90)
DEFAULT_DAYS = 30
MAX_DAYS = max(DAYS)
VIA = ("web-local", "web", "cli", "expired", "elevated", "test")

HUB_SETTINGS = Chain("hub_settings", current=1, title="外部入口的開關 hub/settings.json.enc")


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


def request_off(data_dir: str) -> bool:
    """終端機的 `synox hub off`：寫「關掉」記號（不需要金鑰；只能讓入口變關）。已經有了＝不動。
    O_EXCL：那個名字已經存在（含別人放的連結）就不寫，不會順著連結寫到別的檔。"""
    path = os.path.join(data_dir, OFF_MARK)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(b"off\n")
        return True
    except FileExistsError:
        return True
    except OSError:
        logging.exception("[HUB] could not write the off mark")
        return False


class HubSettings:

    def __init__(self, data_dir: str, vault=None, clock: Callable[[], float] = time.time):
        self.data_dir = data_dir
        self.path = os.path.join(data_dir, FILE)
        self.off_path = os.path.join(data_dir, OFF_MARK)
        self._vault = vault.at(os.path.join(data_dir, "hub")) if vault is not None else None
        self._clock = clock
        self._lock = threading.Lock()
        self.writable = self._vault is not None

    def read(self) -> Dict[str, Any]:
        """現在的設定（v1 的形狀）。沒有檔、沒有保管箱、壞掉、比這版新＝關。"""
        with self._lock:
            return self._read()

    def _read(self) -> Dict[str, Any]:
        if self._vault is None:
            return off()
        try:
            raw = self._vault.load_json(VAULT_NAME, None)
        except Exception:
            logging.warning("[HUB] settings.json.enc unreadable; treating the external entry as off (kept aside)")
            self._set_aside()
            return off()
        if not isinstance(raw, dict):
            return off()
        try:
            data = HUB_SETTINGS.upgrade_data(dict(raw), where="hub/settings.json.enc")
        except TooNewError:
            logging.warning("[HUB] settings.json.enc is from a newer SYNOX; treating the external entry as off")
            self.writable = False
            return off()
        except Exception:
            logging.exception("[HUB] settings.json.enc could not be upgraded; treating the external entry as off")
            return off()
        out = off()
        out.update({k: data.get(k) for k in out if k in data})
        out["enabled"] = out.get("enabled") is True
        out["write"] = out.get("write") is True
        return out

    def _set_aside(self) -> None:
        try:
            os.replace(self.path, f"{self.path}.corrupt-{int(self._clock())}")
        except OSError:
            self.writable = False

    def _write(self, data: Dict[str, Any]) -> None:
        if self._vault is None:
            raise RuntimeError("沒有保管箱：外部入口不能打開。")
        if not self.writable:
            raise TooNewError("hub/settings.json.enc 是比較新的 SYNOX 寫的，這一版不改它。")
        self._vault.save_json(VAULT_NAME, HUB_SETTINGS.upgrade_data(dict(data)))

    def enable(self, *, days: int, write: bool, by: int, via: str) -> Dict[str, Any]:
        """打開（只有 hub/web.py 叫，via="web-local"）。days 不在 DAYS 裡＝ValueError。順便拿掉終端機留的「關掉」記號
        （擁有者剛在網頁上明確打開）。"""
        if days not in DAYS:
            raise ValueError(f"有效天數只能是 {DAYS}")
        now = self._clock()
        with self._lock:
            data = {"schema_version": HUB_SETTINGS.current, "enabled": True, "write": bool(write),
                    "expires_at": now + days * 86400, "changed_at": now, "changed_by": int(by), "via": via}
            self._write(data)
            self._drop_mark()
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
            except (TooNewError, RuntimeError):
                pass
            except Exception:
                logging.exception("[HUB] could not write settings.json.enc (the entry stays off in memory)")
            return data

    def _drop_mark(self) -> None:
        try:
            if os.path.lexists(self.off_path):
                os.remove(self.off_path)
        except OSError:
            logging.warning("[HUB] could not remove the off mark")

    def active(self) -> Tuple[bool, Dict[str, Any]]:
        """(現在開著嗎, 設定)。終端機留了「關掉」記號＝關（寫回 via="cli"、拿掉記號；拿不掉＝一直當作關）；
        到期了、到期時間比 MAX_DAYS 還遠（不是 SYNOX 自己寫的）＝關（寫回 via="expired"）。"""
        if os.path.lexists(self.off_path):
            data = self.disable(by=None, via="cli")
            self._drop_mark()
            return False, data
        data = self.read()
        if not data["enabled"]:
            return False, data
        expires = data.get("expires_at")
        changed = data.get("changed_at")
        now = self._clock()
        too_far = isinstance(expires, (int, float)) and expires - (changed if isinstance(changed, (int, float))
                                                                    else now) > MAX_DAYS * 86400 + 60
        if not isinstance(expires, (int, float)) or expires <= now or too_far:
            logging.info("[HUB] the external entry expired; turning it off")
            return False, self.disable(by=None, via="expired")
        return True, data
