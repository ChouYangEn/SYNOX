"""
保管箱的主金鑰（32 bytes 隨機）放哪裡：data/.synox.key。

- Windows（vault.mode = "dpapi"，預設）：用 DPAPI（CryptProtectData）包起來再存。只有**同一台電腦、同一個
  Windows 帳號**解得開——硬碟被拷走、雲端備份被看，拿到的都只是包過的金鑰和密文。
- 其他平台，或 vault.mode = "file"：金鑰明文存在檔案裡（記一筆 WARNING）。這時「拿到 data/ 資料夾＝拿到資料」。

檔案格式：一行 "SYNOXKEY1 dpapi <base64>" 或 "SYNOXKEY1 file <base64>"。
開機服務（docs/adr/0073）：服務的帳號解不開本人的 DPAPI，所以有自己的一份 data/.synox.key.svc（同一把金鑰、服務帳號的
DPAPI 包）；安裝時本人寫交棒檔 data/service-handoff.key（"SYNOXKEY1 handoff <base64>"），服務第一次讀時收下、包好、刪掉。
**金鑰檔不見 = 加密的資料再也解不開**，所以 load_or_create 只在「金鑰檔不存在而且 data/ 裡也還沒有任何
*.json.enc」時才產生新的；否則丟 KeyringError，不會默默換一把新金鑰。
"""

from __future__ import annotations

import base64
import ctypes
import glob
import logging
import os
import sys

KEY_FILE = ".synox.key"
MAGIC = "SYNOXKEY1"


class KeyringError(Exception):
    pass


# ── DPAPI（Windows）──────────────────────────────────────────────────

class _Blob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.POINTER(ctypes.c_char))]


CRYPTPROTECT_UI_FORBIDDEN = 0x01


def dpapi_available() -> bool:
    return sys.platform == "win32"


def _blob_in(data: bytes):
    buf = ctypes.create_string_buffer(data, len(data))
    return _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf


def _blob_out(blob: _Blob) -> bytes:
    try:
        return ctypes.string_at(blob.pbData, blob.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(blob.pbData)


def dpapi_protect(data: bytes, description: str = "SYNOX vault key") -> bytes:
    if not dpapi_available():
        raise KeyringError("DPAPI 只有 Windows 有。")
    blob_in, _keep = _blob_in(data)
    blob_out = _Blob()
    ok = ctypes.windll.crypt32.CryptProtectData(ctypes.byref(blob_in), ctypes.c_wchar_p(description), None, None,
                                                None, CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(blob_out))
    if not ok:
        raise KeyringError(f"CryptProtectData 失敗（錯誤碼 {ctypes.GetLastError()}）。")
    return _blob_out(blob_out)


def dpapi_unprotect(data: bytes) -> bytes:
    if not dpapi_available():
        raise KeyringError("DPAPI 只有 Windows 有。")
    blob_in, _keep = _blob_in(data)
    blob_out = _Blob()
    ok = ctypes.windll.crypt32.CryptUnprotectData(ctypes.byref(blob_in), None, None, None, None,
                                                  CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(blob_out))
    if not ok:
        raise KeyringError("金鑰檔解不開：它是在別台電腦或別的 Windows 帳號上建立的（DPAPI 綁帳號）。")
    return _blob_out(blob_out)


# ── 金鑰檔 ───────────────────────────────────────────────────────────

def key_path(data_dir: str) -> str:
    return os.path.join(data_dir, KEY_FILE)


def read_key(path: str) -> bytes:
    with open(path, "r", encoding="ascii") as f:
        parts = f.read().strip().split()
    if len(parts) != 3 or parts[0] != MAGIC or parts[1] not in ("dpapi", "file"):
        raise KeyringError(f"{path} 的格式不對。")
    raw = base64.b64decode(parts[2])
    return dpapi_unprotect(raw) if parts[1] == "dpapi" else raw


def write_key(path: str, key: bytes, mode: str) -> str:
    """回實際用的方式（要 dpapi 但不是 Windows → file）。"""
    if mode == "dpapi" and not dpapi_available():
        logging.warning("[VAULT] 這個平台沒有 DPAPI：金鑰改存成明文檔 %s（拿到 data/ 就能解開資料）。", path)
        mode = "file"
    if mode == "file":
        logging.warning("[VAULT] 金鑰以明文存在 %s；請保護好 data/ 資料夾。", path)
    payload = dpapi_protect(key) if mode == "dpapi" else key
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="ascii", newline="\n") as f:
        f.write(f"{MAGIC} {mode} {base64.b64encode(payload).decode('ascii')}\n")
    os.replace(tmp, path)
    return mode


def key_mode(path: str) -> str:
    try:
        with open(path, "r", encoding="ascii") as f:
            return f.read().split()[1]
    except (OSError, IndexError):
        return ""


SVC_KEY_FILE = ".synox.key.svc"       # 開機服務自己的那份（服務帳號的 DPAPI 包同一把金鑰；docs/adr/0073 決定 7）
HANDOFF_FILE = "service-handoff.key"  # 安裝時本人寫的交棒檔（synox/service.write_handoff）；服務收下就刪


def _as_service() -> bool:
    """這個程序是不是這個資料夾設定好的開機服務身分（osident.service_identity；看不出來＝不是）。"""
    if os.name != "nt":
        return False
    try:
        from synox import osident
        return osident.service_identity()
    except Exception:                                      # noqa: BLE001
        return False


def load_service_key(data_dir: str) -> bytes:
    """開機服務讀主金鑰：.synox.key.svc（自己的 DPAPI）→ 本人的是明文檔就直接讀 → 收交棒檔、用自己的 DPAPI 包好、刪交棒檔。
    都沒有就丟 KeyringError（**不產生新金鑰**：那會跟本人那份分岔）。"""
    svc = os.path.join(data_dir, SVC_KEY_FILE)
    if os.path.exists(svc):
        return read_key(svc)
    owner = key_path(data_dir)
    if os.path.exists(owner) and key_mode(owner) == "file":
        return read_key(owner)
    handoff = os.path.join(data_dir, HANDOFF_FILE)
    if os.path.exists(handoff):
        with open(handoff, "r", encoding="ascii") as f:
            parts = f.read().strip().split()
        if len(parts) != 3 or parts[0] != MAGIC or parts[1] != "handoff":
            raise KeyringError(f"{handoff} 的格式不對。")
        key = base64.b64decode(parts[2])
        if len(key) != 32:
            raise KeyringError(f"{handoff} 裡的金鑰長度不對。")
        write_key(svc, key, "dpapi")
        if read_key(svc) != key:
            raise KeyringError("服務的金鑰檔寫完讀回來不一樣，先不刪交棒檔。")
        try:
            size = os.path.getsize(handoff)
            with open(handoff, "r+b") as f:                 # 先蓋掉內容再刪
                f.write(b"\0" * size)
            os.remove(handoff)
        except OSError:
            logging.warning("[VAULT] 交棒檔刪不掉：%s（請手動刪掉）", handoff)
        return key
    raise KeyringError("開機服務還拿不到保管箱的金鑰（Windows 的 DPAPI 綁帳號，服務的帳號解不開你的 .synox.key）。"
                       "請在 SYNOX 資料夾用一般的命令列執行 synox service uninstall 再 synox service install（會重新交棒）。")


def load_or_create(data_dir: str, mode: str = "dpapi") -> bytes:
    if _as_service():
        return load_service_key(data_dir)
    path = key_path(data_dir)
    if os.path.exists(path):
        return read_key(path)
    existing = glob.glob(os.path.join(data_dir, "*.json.enc"))
    if existing:
        raise KeyringError(f"找不到金鑰檔 {path}，但 data/ 裡已經有 {len(existing)} 個加密檔；"
                           "不會產生新金鑰（那些檔就再也解不開了）。把原本的 .synox.key 放回來。")
    key = os.urandom(32)
    write_key(path, key, mode)
    return key
