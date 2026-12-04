"""GitHub 帳號改名之後（舊帳號名 → ChouYangEn）：程式、腳本、CI、套件設定裡不能再有舊帳號名，
更新與工具庫的白名單只認新帳號名（不放寬成跟著轉址走）。

為什麼：更新程式為了安全不跟 GitHub 的轉址（docs/adr/0023），寫死的舊帳號名會讓「檢查更新」一直回「無法判斷」。
"""
from __future__ import annotations

import os

import pytest

from synox.packs import catalog
from synox.update import check as upd

pytestmark = pytest.mark.usefixtures("no_sockets")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OLD = "ChouYangEn" + "0401"          # 拆開寫，這支檔本身才不會被自己（或 git grep）找到
NEW = "ChouYangEn"

SCAN_DIRS = ("src", "scripts", ".github")
SCAN_FILES = ("pyproject.toml", "README.md", "NOTICE")
SKIP_DIRS = {"__pycache__", "node_modules", ".venv"}


def _files():
    for d in SCAN_DIRS:
        for base, dirs, names in os.walk(os.path.join(ROOT, d)):
            dirs[:] = [x for x in dirs if x not in SKIP_DIRS]
            for n in names:
                yield os.path.join(base, n)
    for f in SCAN_FILES:
        p = os.path.join(ROOT, f)
        if os.path.isfile(p):
            yield p


def test_no_old_github_owner_left():
    hits = []
    needle = OLD.lower().encode()
    for path in _files():
        try:
            with open(path, "rb") as fh:
                blob = fh.read()
        except OSError:
            continue
        if needle in blob.lower():
            hits.append(os.path.relpath(path, ROOT))
    assert hits == [], f"還有舊帳號名：{hits}"


def test_constants_use_new_owner():
    assert upd.OWNER_REPO == f"{NEW}/SYNOX"
    assert upd.API_URL.startswith(f"https://api.github.com/repos/{NEW}/SYNOX/")
    assert catalog.REPO_PATH == f"/{NEW}/SYNOX_Libs/releases/"


def test_update_allowlist_refuses_old_owner_and_redirect_targets():
    for bad in (f"https://api.github.com/repos/{OLD}/SYNOX/releases/latest",
                f"https://github.com/{OLD}/SYNOX/releases/download/v1/x.zip",
                "https://api.github.com/repositories/123456/releases/latest"):   # GitHub 改名轉址的樣子
        assert not upd.allowed(bad, first=True), bad
        assert not upd.allowed(bad, first=False), bad
    assert upd.allowed(f"https://api.github.com/repos/{NEW}/SYNOX/releases?per_page=20", first=True)
    assert upd.allowed(f"https://github.com/{NEW}/SYNOX/releases/download/v1/x.zip", first=True)


def test_update_does_not_follow_a_redirect_back_to_the_old_owner():
    class Moved:                    # 跟 tests/test_update.py 的 FakeGitHub 一樣的介面：(狀態, 轉址, 內容)
        calls = []

        def __call__(self, url, timeout, limit, sink=None):
            self.calls.append(url)
            return 301, f"https://api.github.com/repos/{OLD}/SYNOX/releases/latest", b""

    gh = Moved()
    r = upd.check("0.2.0", opener=gh, tools=lambda: 0)
    assert r.status == "error"
    assert all(OLD not in u for u in gh.calls)       # 沒有跟過去


def test_library_allowlist_refuses_old_owner():
    assert not catalog._allowed(f"https://github.com/{OLD}/SYNOX_Libs/releases/download/v0.3.1/index.json", True)
    assert catalog._allowed(catalog.OFFICIAL_INDEX_URL, True)
    assert catalog.DOWNLOAD_PREFIX == f"https://github.com/{NEW}/SYNOX_Libs/releases/download/"
