"""隱私瀏覽的網頁按鈕（src/synox/web/static/privacy.js；docs/adr/0078）：純函式用 node 跑 tests/js/test_privacy.js
（找不到 node 就跳過）。不開瀏覽器、不開埠、不連網。"""
import os

import pytest


def test_privacy_js_plan_with_node():
    import shutil
    import subprocess
    node = shutil.which("node")
    if not node:
        pytest.skip("這台沒有 node：tests/js/test_privacy.js 沒跑")
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "SYSTEMROOT", "TEMP", "TMP")}
    proc = subprocess.run([node, os.path.join(root, "tests", "js", "test_privacy.js")], cwd=root, env=env,
                          capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stdout + proc.stderr
