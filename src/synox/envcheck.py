r"""
開 SYNOX 之前，先確認 .venv 裡的套件沒有壞成「一半新一半舊」，壞了就自動修；接著補裝這版要的套件。

真的發生過：`cryptography` 的 Python 檔是新版、`_rust.pyd` 還是舊版 →
`ImportError: cannot import name 'fernet' from 'cryptography.hazmat.bindings._rust'`，SYNOX 整個開不起來。
原因：Windows 上**被載入的 .pyd 會被鎖住**。以前 `synox run` 在自己的程序裡呼叫 pip 補套件（那時讀設定已經載入了
cryptography）、網頁「再試一次」也是、SYNOX 開著時重跑 Setup.bat 也是——pip 換到一半換不動，就留下兩個版本混在一起。

所以：
1. 這支在一個**乾淨的程序**裡跑（`python -m synox.envcheck`；Start.bat、Open-SYNOX.bat、Setup.bat 在開 SYNOX 之前叫），
   只用標準函式庫與套件的中繼資料，**不 import 任何要檢查的套件**，所以檔案不會被自己鎖住。
2. 怎麼看出壞了：pip 裝每個套件時在 `RECORD` 記下每個檔的 SHA256。有編譯檔（.pyd／.so／.dll）的套件，逐一比對
   （純 Python 的檔不會被鎖住，不用看；`.pyc` 沒有雜湊）。檔案不見或雜湊不對＝壞了。
3. 修：`pip install --force-reinstall --no-deps <套件>==<RECORD 那個版本>`（有 wheelhouse\ 就離線裝）。修完再比一次。
4. 再跑 `update/deps.sync`（這版要的套件補齊）：一樣在這個乾淨的程序裡，不會撞到鎖。正在跑的 SYNOX 不再替自己已經載入的套件跑 pip
   （update/deps.py 的 busy 檢查），交給下次開之前的這一步。
5. 修不好：說清楚怎麼辦（關掉所有 SYNOX 視窗 → Uninstall.bat 選「移除環境」→ Setup.bat；設定和資料都不會動），結束碼 3。
   Start.bat 照樣試著開（讓人看到原本的錯誤），Open-SYNOX.bat 停下來給人看。
"""

from __future__ import annotations

import base64
import hashlib
import os
import subprocess
import sys
from typing import Callable, Iterable, List, Optional, Tuple

BINARY = (".pyd", ".so", ".dll", ".dylib")
SKIP_DISTS = {"pip", "setuptools", "wheel", "synox"}
PIP_TIMEOUT = 600


def _canon(name: str) -> str:
    return name.lower().replace("_", "-").replace(".", "-")


def _site_dists(paths: Optional[List[str]] = None):
    from importlib import metadata
    return list(metadata.distributions(path=paths) if paths is not None else metadata.distributions())


def _record_hash(value: str) -> Tuple[str, str]:
    algo, _, digest = (value or "").partition("=")
    return algo, digest


def _file_digest(path: str, algo: str) -> str:
    h = hashlib.new(algo)
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return base64.urlsafe_b64encode(h.digest()).rstrip(b"=").decode("ascii")


def _record_rows(dist) -> List[Tuple[str, str]]:
    """RECORD 的 (路徑, 雜湊)。自己讀：新版 Python 的 dist.files 會悄悄略過不存在的檔（就看不出「檔案不見了」）。"""
    import csv
    text = dist.read_text("RECORD") or ""
    return [(row[0], row[1] if len(row) > 1 else "") for row in csv.reader(text.splitlines()) if row and row[0]]


def check_dist(dist) -> List[str]:
    """這個套件（有編譯檔的才看）壞掉的檔：不見了或雜湊跟 RECORD 不一樣。回相對路徑清單；沒壞＝[]。"""
    rows = _record_rows(dist)
    if not any(name.lower().endswith(BINARY) for name, _h in rows):
        return []
    bad = []
    for name, value in rows:
        if name.startswith(("..", "/")) or ":" in name.split("/")[0]:
            continue                                         # site-packages 外面的（Scripts\*.exe、bin/）：安裝時會改寫，不看
        algo, digest = _record_hash(value)
        if not digest or algo not in hashlib.algorithms_available:
            continue
        path = str(dist.locate_file(name))
        try:
            if _file_digest(path, algo) != digest:
                bad.append(name)
        except OSError:
            bad.append(name)
    return bad


def broken(dists: Optional[Iterable] = None) -> List[Tuple[str, str, List[str]]]:
    """[(套件名, 版本, 壞掉的檔), …]。"""
    out = []
    seen = set()
    for dist in dists if dists is not None else _site_dists():
        name = (dist.metadata.get("Name") or "") if dist.metadata else ""
        if not name or _canon(name) in SKIP_DISTS or _canon(name) in seen:
            continue
        seen.add(_canon(name))
        try:
            bad = check_dist(dist)
        except Exception:                                    # 讀不了 RECORD：不當作壞掉，只是看不出來
            continue
        if bad:
            out.append((name, dist.version, bad))
    return out


def repair_cmd(python: str, name: str, version: str, root: str) -> List[str]:
    cmd = [python, "-m", "pip", "install", "--disable-pip-version-check", "--no-input", "--force-reinstall",
           "--no-deps"]
    wheels = os.path.join(root, "wheelhouse")
    if os.path.isdir(wheels):
        cmd += ["--no-index", "--find-links", wheels]
    return cmd + [f"{name}=={version}"]


def repair(items, *, python: str, root: str, run=subprocess.run, say: Callable[[str], None] = print) -> bool:
    ok = True
    for name, version, _bad in items:
        say(f"[SYNOX] 🔧 重裝 {name} {version}（同一個版本，把壞掉的檔換掉）…")
        env = dict(os.environ, PIP_NO_INPUT="1")
        env.pop("PIP_USER", None)
        try:
            proc = run(repair_cmd(python, name, version, root), cwd=root, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=PIP_TIMEOUT, env=env)
            if proc.returncode != 0:
                ok = False
                tail = ((proc.stderr or "") + (proc.stdout or "")).strip().splitlines()[-3:]
                say(f"[SYNOX] ❌ {name} 重裝失敗：" + " / ".join(tail))
        except (OSError, subprocess.SubprocessError) as e:
            ok = False
            say(f"[SYNOX] ❌ {name} 重裝失敗：{e}")
    return ok


HOW = ("[SYNOX] 修不好的話：關掉所有 SYNOX 視窗（或點 Stop.bat）→ 點兩下 Uninstall.bat 選「2 移除環境」→ 點兩下 Setup.bat。"
       "設定、資料、工具都不會動。")


def run_check(root: str, *, python: Optional[str] = None, dists_fn=None, run=subprocess.run,
              say: Callable[[str], None] = print, sync=None, data_dir: Optional[str] = None) -> int:
    """0＝好的（或修好了）；3＝壞了、修不好。從不丟例外。"""
    python = python or sys.executable
    dists_fn = dists_fn or (lambda: _site_dists())
    try:
        bad = broken(dists_fn())
        if bad:
            for name, version, files in bad:
                shown = ", ".join(files[:3]) + (" …" if len(files) > 3 else "")
                say(f"[SYNOX] ⚠️ 套件 {name} {version} 壞了：有檔案跟安裝紀錄對不上（{shown}）。"
                    "多半是 SYNOX 開著的時候換過套件、換到一半。")
            repair(bad, python=python, root=root, run=run, say=say)
            still = broken(dists_fn())
            if still:
                say("[SYNOX] ❌ 還是壞的：" + "、".join(n for n, _v, _f in still))
                say(HOW)
                return 3
            say("[SYNOX] ✅ 套件修好了。")
    except Exception as e:                                   # 檢查本身出錯：不擋 SYNOX
        say(f"[SYNOX] （沒能檢查套件：{type(e).__name__}）")
    try:
        from synox.update import deps
        (sync or deps.sync)(root, data_dir or os.path.join(root, "data"), say=lambda text: say(f"[SYNOX] {text}"))
    except Exception:
        pass
    return 0


def _data_dir(root: str) -> str:
    import json
    try:
        with open(os.path.join(root, "config.json"), "r", encoding="utf-8-sig") as f:
            rel = (json.load(f) or {}).get("data_dir")
    except (OSError, ValueError, AttributeError):
        rel = None
    if isinstance(rel, str) and rel.strip():
        return rel if os.path.isabs(rel) else os.path.join(root, rel)
    return os.path.join(root, "data")


def main() -> int:                                           # pragma: no cover - 薄薄一層
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return run_check(root, data_dir=_data_dir(root))


if __name__ == "__main__":                                   # pragma: no cover
    sys.exit(main())
