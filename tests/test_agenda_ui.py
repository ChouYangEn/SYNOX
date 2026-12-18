"""網頁「排程與自動化」（src/synox/web/static/agenda.js；docs/adr/0061）。

- 純函式與 API 呼叫：tests/js/test_agenda.js 用假 fetch 測，這裡用 node 跑（找不到 node 就跳過）。
- 塞進 app.html：同一頁、同一個 nonce；主控頁打開時掛上去。文字一律 textContent（不用 innerHTML）。
不開瀏覽器、不開埠、不連網。
"""
import os
import shutil
import subprocess

import pytest

from synox.web import server as web_server

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIC = os.path.join(ROOT, "src", "synox", "web", "static")


def test_agenda_js_with_fake_fetch():
    node = shutil.which("node")
    if not node:
        pytest.skip("這台沒有 node：tests/js/test_agenda.js 沒跑")
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "SYSTEMROOT", "TEMP", "TMP")}
    proc = subprocess.run([node, os.path.join(ROOT, "tests", "js", "test_agenda.js")], cwd=ROOT, env=env,
                          capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_agenda_is_inlined_and_mounted_from_control():
    html = web_server.app_html("n0nce")
    assert "SynoxAgenda" in html and ".agd-item" in html
    assert html.index("SynoxAgenda = api") < html.index("SynoxControl = api")    # 主控之前就定義好
    with open(os.path.join(STATIC, "control.js"), encoding="utf-8") as f:
        control = f.read()
    assert "SynoxAgenda.open(ui.dom.agenda" in control and "SynoxAgenda.leave()" in control
    with open(os.path.join(STATIC, "agenda.js"), encoding="utf-8") as f:
        source = f.read()
    assert "innerHTML" not in source and "insertAdjacentHTML" not in source
