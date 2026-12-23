"""套件壞成「一半新一半舊」（synox/envcheck.py）：真的發生過——cryptography 的 Python 檔是新版、_rust.pyd 是舊版，
SYNOX 整個開不起來、安裝精靈第二步一片空白。這裡用假的 site-packages 重現，不跑真的 pip。"""

import base64
import hashlib
import json
import os

import pytest

from synox import envcheck
from synox.update import deps
from synox.wizard import logic

import synox.__main__ as cli

pytestmark = pytest.mark.usefixtures("no_sockets")


def _digest(data: bytes) -> str:
    return "sha256=" + base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()


def make_dist(site, name="cryptography", version="44.0.0", files=None):
    files = files or {f"{name}/__init__.py": b"x = 1\n", f"{name}/hazmat/bindings/_rust.pyd": b"NEW-BINARY"}
    info = site / f"{name}-{version}.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n")
    rows = []
    for rel, data in files.items():
        path = site / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        rows.append(f"{rel},{_digest(data)},{len(data)}")
    rows.append(f"{name}-{version}.dist-info/METADATA,,")
    rows.append(f"{name}-{version}.dist-info/RECORD,,")
    (info / "RECORD").write_text("\n".join(rows) + "\n")
    return info


def dists(site):
    return envcheck._site_dists([str(site)])


def test_a_healthy_package_is_not_flagged(tmp_path):
    make_dist(tmp_path)
    make_dist(tmp_path, "puremod", "1.0", files={"puremod/__init__.py": b"y = 2\n"})
    assert envcheck.broken(dists(tmp_path)) == []


def test_half_replaced_binary_is_found(tmp_path):
    """就是截圖那個：RECORD 是新版的，_rust.pyd 還是舊的。"""
    make_dist(tmp_path)
    (tmp_path / "cryptography" / "hazmat" / "bindings" / "_rust.pyd").write_bytes(b"OLD-BINARY")
    assert envcheck.broken(dists(tmp_path)) == [("cryptography", "44.0.0", ["cryptography/hazmat/bindings/_rust.pyd"])]


def test_missing_file_is_found_and_pure_python_packages_are_not_hashed(tmp_path):
    make_dist(tmp_path)
    os.remove(tmp_path / "cryptography" / "__init__.py")
    make_dist(tmp_path, "puremod", "1.0", files={"puremod/__init__.py": b"y = 2\n"})
    (tmp_path / "puremod" / "__init__.py").write_bytes(b"edited")      # 純 Python：不看（不會被鎖住）
    assert [n for n, _v, _f in envcheck.broken(dists(tmp_path))] == ["cryptography"]


def test_run_check_repairs_with_the_same_version_then_syncs(tmp_path):
    site = tmp_path / "site"
    make_dist(site)
    pyd = site / "cryptography" / "hazmat" / "bindings" / "_rust.pyd"
    pyd.write_bytes(b"OLD-BINARY")
    calls, said, synced = [], [], []

    class Done:
        returncode, stdout, stderr = 0, "", ""

    def run(cmd, **kw):
        calls.append(cmd)
        pyd.write_bytes(b"NEW-BINARY")                       # 假的 pip：同版本重裝把檔換好
        return Done()

    rc = envcheck.run_check(str(tmp_path), python="py", dists_fn=lambda: dists(site), run=run, say=said.append,
                            sync=lambda root, data, say: synced.append(root))
    assert rc == 0 and synced == [str(tmp_path)]
    assert calls == [["py", "-m", "pip", "install", "--disable-pip-version-check", "--no-input", "--force-reinstall",
                      "--no-deps", "cryptography==44.0.0"]]
    assert any("壞了" in s for s in said) and any("修好了" in s for s in said)


def test_run_check_uses_the_offline_wheelhouse(tmp_path):
    (tmp_path / "wheelhouse").mkdir()
    cmd = envcheck.repair_cmd("py", "cryptography", "44.0.0", str(tmp_path))
    assert cmd[-4:] == ["--no-index", "--find-links", str(tmp_path / "wheelhouse"), "cryptography==44.0.0"]


def test_run_check_says_how_to_recover_when_repair_fails(tmp_path):
    site = tmp_path / "site"
    make_dist(site)
    (site / "cryptography" / "hazmat" / "bindings" / "_rust.pyd").write_bytes(b"OLD")

    class Failed:
        returncode, stdout, stderr = 1, "", "ERROR: could not install"

    said = []
    rc = envcheck.run_check(str(tmp_path), python="py", dists_fn=lambda: dists(site), run=lambda c, **k: Failed(),
                            say=said.append, sync=lambda *a, **k: None)
    assert rc == 3
    assert any("Uninstall.bat" in s and "Setup.bat" in s for s in said)


def test_running_synox_never_pips_a_package_it_has_loaded(tmp_path):
    """以前 `synox run` 在自己的程序裡補套件，cryptography 早就載入了 → Windows 上換到一半。現在交給下次開之前補。"""
    root = tmp_path
    (root / "pyproject.toml").write_text('[project]\nname = "synox"\ndependencies = ["cryptography>=45"]\n')
    (root / ".venv").mkdir()
    ran = []
    result = deps.sync(str(root), str(root / "data"), say=lambda s: None, run=lambda *a, **k: ran.append(a),
                       have=lambda n: "44.0.0", requires=lambda n: [], prefix=str(root / ".venv"), environ={},
                       loaded=lambda name: True)
    assert ran == [] and result["busy"] and not result["ok"]
    assert "下次開 SYNOX 之前會先補" in result["problems"][0]["reason"]
    # 「正在用」不算失敗：下一次（乾淨的程序）不能被 6 小時的退避擋住
    result = deps.sync(str(root), str(root / "data"), say=lambda s: None,
                       run=lambda *a, **k: type("P", (), {"returncode": 0, "stdout": "", "stderr": ""})(),
                       have=lambda n: "44.0.0", requires=lambda n: [], prefix=str(root / ".venv"), environ={},
                       loaded=lambda name: False)
    assert not result.get("busy") and "上次自動補裝沒成功" not in " ".join(result["lines"])


def test_clean_process_does_not_load_what_it_has_to_repair(tmp_path):
    """Start.bat 的乾淨程序：`from synox.update import deps` 以前會連帶載入 synox.packs → 保管箱 → cryptography，
    於是 busy 檢查把整張清單跳過，舊的 cryptography 永遠升不上去。現在乾淨程序真的升得到它。"""
    import subprocess
    import sys
    root = tmp_path / "root"
    root.mkdir()
    (root / "pyproject.toml").write_text('[project]\nname = "synox"\ndependencies = ["cryptography>=99"]\n')
    (root / ".venv").mkdir()
    script = (
        "import json, sys\n"
        "from synox import envcheck\n"
        "from synox.update import deps\n"
        "ran = []\n"
        "class Done:\n"
        "    returncode, stdout, stderr = 0, '', ''\n"
        "def run(cmd, **kw):\n"
        "    ran.append(cmd)\n"
        "    return Done()\n"
        "out = {}\n"
        "def sync(root, data, say):\n"
        "    out['r'] = deps.sync(root, data, say=say, run=run, have=lambda n: '44.0.0', requires=lambda n: [],\n"
        "                         prefix=root + '/.venv', environ={})\n"
        "envcheck.run_check(sys.argv[1], dists_fn=lambda: [], say=lambda s: None, sync=sync)\n"
        "print(json.dumps({'loaded': sorted(m for m in sys.modules if m.split('.')[0] == 'cryptography'),\n"
        "                  'busy': bool(out['r'].get('busy')), 'pip': [c[-1] for c in ran]}))\n")
    env = {**os.environ, "PYTHONPATH": os.path.dirname(os.path.dirname(envcheck.__file__)), "PYTHONUTF8": "1"}
    proc = subprocess.run([sys.executable, "-c", script, str(root)], capture_output=True, text=True, env=env,
                          timeout=120)
    assert proc.returncode == 0, proc.stderr
    got = json.loads(proc.stdout.strip().splitlines()[-1])
    assert got == {"loaded": [], "busy": False, "pip": ["cryptography>=99"]}


def test_only_the_loaded_packages_wait_for_the_next_start(tmp_path):
    """網頁「安裝 LLOP」：正在跑的 SYNOX 載入了 cryptography（而它剛好也要升）——選裝組的套件照樣裝，
    只有 cryptography 等下次開之前補。"""
    root = tmp_path
    (root / "pyproject.toml").write_text(
        '[project]\nname = "synox"\ndependencies = ["cryptography>=45"]\n'
        '[project.optional-dependencies]\nllop = ["llopkit>=1.0"]\n')
    (root / ".venv").mkdir()
    deps.set_extras(str(root / "data"), add=["llop"])
    have = {"cryptography": "44.0.0"}
    ran = []

    class Done:
        returncode, stdout, stderr = 0, "", ""

    def run(cmd, **kw):
        ran.append(cmd)
        have["llopkit"] = "1.2"
        return Done()

    result = deps.sync(str(root), str(root / "data"), say=lambda s: None, run=run, have=have.get,
                       requires=lambda n: [], prefix=str(root / ".venv"), environ={}, force=True,
                       loaded=lambda name: name == "cryptography")
    assert [c[-1] for c in ran] == ["llopkit>=1.0"]                     # 沒有 cryptography：它被這個程序鎖著
    assert [i["name"] for i in result["fixed"]] == ["llopkit"]
    assert [(p["name"], p["reason"]) for p in result["problems"]] == [("cryptography", deps.TEXT["why_busy"])]
    assert result["busy"] and not result["ok"]                          # 剩下的只是「正在用」：不觸發退避


def test_cli_turns_a_broken_package_into_instructions(monkeypatch, capsys):
    def boom(args):
        raise ImportError("cannot import name 'fernet' from 'cryptography.hazmat.bindings._rust'",
                          path=r"C:\SYNOX\.venv\Lib\site-packages\cryptography\hazmat\bindings\_rust.pyd")
    monkeypatch.setattr(cli, "cmd_about", boom)
    assert cli.main(["-q", "about"]) == 3
    out = capsys.readouterr().out
    assert "套件壞了" in out and "Setup.bat" in out and "Uninstall.bat" in out


def test_wizard_token_page_survives_a_vault_that_cannot_open(tmp_path):
    """精靈第二步一片空白：讀舊 token 時保管箱打不開（cryptography 壞了）丟出 ImportError，那一頁畫到一半就停。"""
    def opener(existing):
        raise ImportError("cannot import name 'fernet'")
    existing = {"bot_token": "vault:telegram_bot_token"}
    assert logic.existing_telegram_token(existing, vault_opener=opener) == ""


def test_launchers_check_packages_before_starting():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    start = open(os.path.join(root, "Start.bat"), "rb").read().decode("ascii")
    assert start.index("-m synox.envcheck") < start.index("-m synox run")
    opener = open(os.path.join(root, "Open-SYNOX.bat"), "rb").read().decode("ascii")
    assert opener.index("-m synox.envcheck") < opener.index("-m synox web-login")
    boot = open(os.path.join(root, "setup", "bootstrap.ps1"), "rb").read().decode("utf-8-sig")
    main = boot[boot.index("    Install-Packages\r\n    # pip 只看版本號"):]
    assert main.index("synox.envcheck") < main.index("install-here") < main.index("opening_wizard")
    for name in ("Start.bat", "Open-SYNOX.bat"):
        assert b"\r\n" in open(os.path.join(root, name), "rb").read()


def test_launcher_scripts_outside_site_packages_are_ignored(tmp_path):
    """pip 在 Scripts\\ 產生的啟動檔安裝時會改寫，雜湊本來就可能對不上：不能當成壞掉（在真的環境裡試出來的誤判）。"""
    site = tmp_path / "lib" / "site"
    info = make_dist(site)
    rec = info / "RECORD"
    rec.write_text(rec.read_text() + "../../bin/tool," + _digest(b"orig") + ",4\n")
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "tool").write_bytes(b"rewritten")
    assert envcheck.broken(dists(site)) == []
