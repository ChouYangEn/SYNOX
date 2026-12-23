"""一台電腦一份 SYNOX（synox/instances.py）：

- 真的發生過：桌面一份在跑、下載又裝一份。新那一份把登入連結寫進自己的 data/，打開 8830 回答的卻是舊那一份 →
  「登入連結不能用」。現在 web-login／精靈先比對 /alive 的開機代號，埠上不是自己就說清楚、問要不要關掉那一份。
- 新的 ZIP 解在舊的上面：舊版有、新版沒有的檔（setup/files.txt 對不到）要清掉，使用者的東西一個都不能動。
- Setup.bat 找得到這台電腦上別的 SYNOX，交棒給原本那一份（update.ps1 -Into），不再裝第二份。
"""

import argparse
import json
import os
import subprocess
import sys

import pytest

from synox import instances
from synox.wizard import logic

import synox.__main__ as cli

pytestmark = pytest.mark.usefixtures("no_sockets")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture(autouse=True)
def _private_registry(tmp_path, monkeypatch):
    """不碰真的使用者登記檔、不掃真的桌面／下載。"""
    monkeypatch.setenv("SYNOX_INSTALLS_FILE", str(tmp_path / "registry" / "installs.json"))
    monkeypatch.setattr(instances, "common_places", lambda home=None: [])
    monkeypatch.setattr(instances, "fetch_boot", lambda port, timeout=1.5: None)
    monkeypatch.setattr(instances, "listener_pid", lambda port, run=None: None)


def make_root(path, *, set_up=True, files=()):
    os.makedirs(path / "src" / "synox", exist_ok=True)
    (path / "Start.bat").write_text("@echo off\r\n")
    (path / "src" / "synox" / "__init__.py").write_text('__version__ = "1.0.0"\n')
    if set_up:
        (path / "config.json").write_text("{}")
    for rel in files:
        f = path / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("x")
    return path


# ── 埠上是誰 ──────────────────────────────────────────────────────────

NETSTAT = """
Active Connections

  Proto  Local Address          Foreign Address        State           PID
  TCP    0.0.0.0:135            0.0.0.0:0              接聽            1000
  TCP    127.0.0.1:8830         0.0.0.0:0              接聽            4242
  TCP    127.0.0.1:8830         127.0.0.1:55001        ESTABLISHED     4242
  TCP    127.0.0.1:55001        127.0.0.1:8830         ESTABLISHED     777
"""


def test_netstat_finds_the_listener_even_when_the_state_column_is_translated():
    assert instances.parse_netstat(NETSTAT, 8830) == 4242
    assert instances.parse_netstat(NETSTAT, 8831) is None
    assert instances.parse_netstat("garbage\n", 8830) is None


def test_port_state_tells_this_folder_from_another_synox(tmp_path):
    data = str(tmp_path / "data")
    assert instances.port_state(data, 8830, fetch=lambda p: None) == "free"
    instances.write_alive(data, "boot-mine", 8830, pid=10)
    assert instances.read_alive(data) == {"version": 1, "boot": "boot-mine", "port": 8830, "pid": 10}
    assert instances.port_state(data, 8830, fetch=lambda p: "boot-mine") == "ours"
    # 別的資料夾的 SYNOX（代號不同）、舊版沒有 /alive（""）：都是 other
    assert instances.port_state(data, 8830, fetch=lambda p: "boot-other", listener=lambda p: None) == "other"
    assert instances.port_state(data, 8830, fetch=lambda p: "", listener=lambda p: None) == "other"


def test_port_state_still_recognises_this_folder_started_by_older_code(tmp_path):
    """這個資料夾的 SYNOX 是舊版程式碼開的（沒寫 web_alive.json）：聽埠的 pid＝自己的 host.lock → ours。"""
    data = tmp_path / "data"
    data.mkdir()
    (data / "host.lock").write_text(json.dumps({"pid": 4242, "created": 1}))
    alive = lambda pid, created: True                                       # noqa: E731
    assert instances.port_state(str(data), 8830, fetch=lambda p: "x", listener=lambda p: 4242, alive=alive) == "ours"
    assert instances.port_state(str(data), 8830, fetch=lambda p: "x", listener=lambda p: 5, alive=alive) == "other"


def test_holder_names_the_other_folder(tmp_path):
    other = make_root(tmp_path / "Desktop" / "SYNOX")
    (other / "data").mkdir()
    (other / "data" / "host.lock").write_text(json.dumps({"pid": 4242, "created": 1}))
    alive = lambda pid, created: True                                       # noqa: E731
    who = instances.holder(8830, str(tmp_path / "Downloads" / "SYNOX"), installs=[str(other)],
                           listener=lambda p: 4242, fetch=lambda p: "", alive=alive)
    assert who == {"pid": 4242, "root": str(other)}
    # 認不出是誰（沒有登記、不是 SYNOX）：只有 pid
    assert instances.holder(8830, "x", installs=[], listener=lambda p: 99, fetch=lambda p: "") == {"pid": 99, "root": ""}


def test_holder_by_boot_id_when_netstat_is_not_available(tmp_path):
    other = make_root(tmp_path / "A")
    instances.write_alive(str(other / "data"), "boot-a", 8830, pid=31)
    who = instances.holder(8830, "x", installs=[str(other)], listener=lambda p: None, fetch=lambda p: "boot-a",
                           alive=lambda pid, created: False)
    assert who["root"] == str(other)


# ── Open-SYNOX.bat（synox web-login） ─────────────────────────────────

def write_config(tmp_path):
    cfg = logic.build_config("", logic.local_owner_id(), {"kind": "none"})
    cfg["vault"] = {"mode": "file"}
    cfg["web"] = {"enabled": True, "port": 8842}
    path = tmp_path / "config.json"
    logic.write_config(str(path), cfg)
    return str(path)


def test_web_login_never_sends_this_folders_link_to_another_synox(tmp_path):
    """就是截圖那個錯：埠上是別的 SYNOX、使用者不要關掉它 → 不開瀏覽器、不發一個一定打不開的連結。"""
    path = write_config(tmp_path)
    opened = []
    rc = cli.cmd_web_login(argparse.Namespace(config=path), is_up=lambda p: True, running=lambda c: True,
                           start=lambda r: None, open_url=opened.append, sleep=lambda s: None,
                           state=lambda: "other", free_port=lambda: False)
    assert rc == 2 and opened == []


def test_web_login_opens_the_link_after_the_other_synox_is_closed(tmp_path, monkeypatch):
    path = write_config(tmp_path)
    monkeypatch.setattr(cli, "CONFIG_PATH", path)
    states = iter(["other", "ours", "ours", "ours"])
    started, opened = [], []
    rc = cli.cmd_web_login(argparse.Namespace(config=path), is_up=lambda p: bool(started),
                           running=lambda c: bool(started), start=started.append, open_url=opened.append,
                           sleep=lambda s: None, state=lambda: next(states), free_port=lambda: True)
    assert rc == 0 and len(started) == 1 and len(opened) == 1


def test_web_login_restarts_this_copy_when_it_ran_without_its_web_page(tmp_path, monkeypatch):
    """這一份其實開著（Telegram 照跑），只是開的時候埠被占，網頁沒開：關掉另一份之後要重開這一份。"""
    path = write_config(tmp_path)
    monkeypatch.setattr(cli, "CONFIG_PATH", path)
    stopped, started, opened = [], [], []
    monkeypatch.setattr(cli, "cmd_stop", lambda args: stopped.append(args.config) or 0)
    state = {"running": True}

    def start(root):
        started.append(root)
        state["running"] = True

    def stop_args(args):
        stopped.append(args.config)
        state["running"] = False
        return 0

    monkeypatch.setattr(cli, "cmd_stop", stop_args)
    seq = iter(["other", "ours"])
    rc = cli.cmd_web_login(argparse.Namespace(config=path), is_up=lambda p: True,
                           running=lambda c: state["running"], start=start, open_url=opened.append,
                           sleep=lambda s: None, state=lambda: next(seq, "ours"), free_port=lambda: True)
    assert rc == 0 and stopped == [path] and len(started) == 1 and len(opened) == 1


def test_web_login_gives_up_when_the_port_keeps_answering_for_someone_else(tmp_path, capsys):
    path = write_config(tmp_path)
    opened = []
    seq = iter(["free"])
    rc = cli.cmd_web_login(argparse.Namespace(config=path), is_up=lambda p: True, running=lambda c: True,
                           start=lambda r: None, open_url=opened.append, sleep=lambda s: None,
                           state=lambda: next(seq, "other"), free_port=lambda: True)
    assert rc == 2 and opened == []
    assert "不是這一份 SYNOX" in capsys.readouterr().out


def test_free_port_asks_then_stops_the_other_copy(tmp_path, capsys):
    config = argparse.Namespace(root=str(tmp_path / "B"))
    stopped = []
    ok = cli._free_port_for_us(config, 8830, holder=lambda port, here: {"pid": 4242, "root": "C:/Desktop/SYNOX"},
                               ask=lambda q: True, stop=stopped.append, wait_free=lambda port: True)
    out = capsys.readouterr().out
    assert ok and stopped == [4242]
    assert "C:/Desktop/SYNOX" in out and "打不開" in out


def test_free_port_does_nothing_without_a_yes_or_a_pid(tmp_path):
    config = argparse.Namespace(root=str(tmp_path))
    stopped = []
    assert not cli._free_port_for_us(config, 8830, holder=lambda p, h: {"pid": 1, "root": ""},
                                     ask=lambda q: False, stop=stopped.append, wait_free=lambda p: True)
    assert not cli._free_port_for_us(config, 8830, holder=lambda p, h: {"pid": None, "root": ""},
                                     ask=lambda q: True, stop=stopped.append, wait_free=lambda p: True)
    assert stopped == []


def test_free_port_never_offers_to_kill_an_unknown_program(tmp_path, capsys, monkeypatch):
    """埠上不是認得出來的 SYNOX（holder 沒給 root）：以前也問「要關掉嗎？Enter＝好」然後 taskkill /T /F。現在不問、不關。"""
    config = argparse.Namespace(root=str(tmp_path))
    stopped, asked = [], []
    ok = cli._free_port_for_us(config, 8830, holder=lambda p, h: {"pid": 4242, "root": ""},
                               ask=lambda q: asked.append(q) or True, stop=stopped.append, wait_free=lambda p: True)
    out = capsys.readouterr().out
    assert not ok and stopped == [] and asked == []
    assert "4242" in out and "web.port" in out and "不會幫你關" in out
    # 安裝精靈完成頁也一樣：認不出是 SYNOX 的不關
    killed = []
    monkeypatch.setattr(instances, "stop_pid", killed.append)
    monkeypatch.setattr(instances, "wait_port_free", lambda port: True)
    assert logic.stop_other({"port": 8830, "pid": 4242, "root": ""}) is False and killed == []
    assert logic.stop_other({"port": 8830, "pid": 4242, "root": "C:/Desktop/SYNOX"}) is True and killed == [4242]


def test_wizard_opens_the_link_only_once_this_copy_answers(tmp_path):
    path = write_config(tmp_path)
    seq = iter(["other", "free", "ours"])
    link = logic.web_login_link_when_ready(path, timeout=5, sleep=lambda s: None, state=lambda: next(seq))
    assert link.startswith("http://127.0.0.1:8842/login?t=")
    assert logic.web_login_link_when_ready(path, timeout=1, sleep=lambda s: None, state=lambda: "other") == ""


def test_install_here_is_a_cli_command():
    parser_help = subprocess.run([sys.executable, "-m", "synox", "-q", "--help"], capture_output=True, text=True,
                                 cwd=ROOT, env=dict(os.environ, PYTHONPATH=os.path.join(ROOT, "src"))).stdout
    assert "install-here" in parser_help


# ── 這台電腦有哪幾份 ──────────────────────────────────────────────────

def test_registry_remembers_the_current_copy_and_finds_the_others(tmp_path):
    a = make_root(tmp_path / "Desktop" / "SYNOX")
    b = make_root(tmp_path / "Downloads" / "SYNOX-main")
    instances.remember(str(a))
    instances.remember(str(b))
    reg = instances.read_registry()
    assert reg["schema_version"] == 1 and instances.same_folder(reg["current"], str(b))
    assert [os.path.normcase(p) for p in instances.find_installs(str(b))] == [os.path.normcase(str(a))]
    assert instances.find_installs(str(a)) == [str(b)]


def test_find_installs_scans_two_levels_and_skips_unset_folders(tmp_path):
    make_root(tmp_path / "Downloads" / "SYNOX-main (1)" / "SYNOX-main")
    make_root(tmp_path / "Downloads" / "fresh", set_up=False)            # 解開了、還沒裝過：不算
    make_root(tmp_path / "Desktop" / "SYNOX" / "_previous" / "0.1", set_up=False)
    found = instances.find_installs("", places=[str(tmp_path / "Downloads"), str(tmp_path / "Desktop")])
    assert found == [str(tmp_path / "Downloads" / "SYNOX-main (1)" / "SYNOX-main")]


def test_registry_written_by_a_newer_version_is_ignored(tmp_path):
    reg = tmp_path / "registry" / "installs.json"
    reg.parent.mkdir()
    reg.write_text(json.dumps({"schema_version": 99, "current": "x"}))
    assert instances.read_registry()["current"] == ""


# ── 清掉舊版留下的檔 ──────────────────────────────────────────────────

def manifest(root, files):
    (root / "setup").mkdir(exist_ok=True)
    (root / "setup" / "files.txt").write_text("# header\n" + "".join(f + "\n" for f in files))


def test_tidy_removes_only_files_the_old_version_had_and_the_new_one_does_not(tmp_path):
    root = make_root(tmp_path / "SYNOX", files=["src/synox/old_mod.py", "src/synox/gone/x.py", "docs/old.md",
                                                "my-notes.txt", "packs/mine/pack.json", "data/keep.json",
                                                "tools/index.json"])
    old = ["Start.bat", "src/synox/__init__.py", "src/synox/old_mod.py", "src/synox/gone/x.py", "docs/old.md",
           "setup/files.txt", "packs/mine/pack.json", "data/keep.json"]
    (root / "data").mkdir(exist_ok=True)
    (root / "data" / "install_files.json").write_text(json.dumps({"schema_version": 1, "files": old}))
    manifest(root, ["Start.bat", "src/synox/__init__.py", "setup/files.txt"])
    removed = instances.tidy(str(root))
    assert sorted(removed) == ["docs/old.md", "src/synox/gone/x.py", "src/synox/old_mod.py"]
    assert not (root / "src" / "synox" / "gone").exists()                 # 空了的資料夾一起拿掉
    assert not (root / "docs").exists()
    for kept in ("my-notes.txt", "packs/mine/pack.json", "data/keep.json", "tools/index.json", "config.json",
                 "Start.bat", "src/synox/__init__.py"):
        assert (root / kept).exists(), kept                                 # 使用者的東西、KEEP：永遠不動
    record = json.loads((root / "data" / "install_files.json").read_text())
    assert record == {"schema_version": 1, "files": ["Start.bat", "setup/files.txt", "src/synox/__init__.py"]}
    assert instances.tidy(str(root)) == []                                  # 再跑一次：沒事


def test_tidy_without_a_record_only_cleans_program_code(tmp_path):
    """這個功能之前裝的（沒有上次的清單）：只清 src/synox/ 底下新版沒有的檔；__pycache__、egg-info、別處都不動。"""
    root = make_root(tmp_path / "SYNOX", files=["src/synox/stale.py", "src/synox/__pycache__/stale.cpython-312.pyc",
                                                "src/synox.egg-info/PKG-INFO", "docs/maybe-mine.md"])
    manifest(root, ["Start.bat", "src/synox/__init__.py", "setup/files.txt"])
    assert instances.tidy(str(root)) == ["src/synox/stale.py"]
    assert (root / "src" / "synox.egg-info" / "PKG-INFO").exists()
    assert (root / "docs" / "maybe-mine.md").exists()


def test_tidy_leaves_git_checkouts_and_newer_records_alone(tmp_path):
    root = make_root(tmp_path / "git", files=["src/synox/stale.py"])
    (root / ".git").mkdir()
    manifest(root, ["Start.bat", "src/synox/__init__.py"])
    assert instances.tidy(str(root)) == [] and (root / "src" / "synox" / "stale.py").exists()
    other = make_root(tmp_path / "newer", files=["src/synox/stale.py"])
    (other / "data").mkdir()
    (other / "data" / "install_files.json").write_text(json.dumps({"schema_version": 7, "files": []}))
    manifest(other, ["Start.bat", "src/synox/__init__.py"])
    assert instances.tidy(str(other)) == [] and (other / "src" / "synox" / "stale.py").exists()


def test_tidy_refuses_paths_outside_the_folder(tmp_path):
    root = make_root(tmp_path / "SYNOX")
    victim = tmp_path / "outside.txt"
    victim.write_text("x")
    (root / "data").mkdir()
    (root / "data" / "install_files.json").write_text(json.dumps(
        {"schema_version": 1, "files": ["../outside.txt", str(victim), "data/x", ".venv/y"]}))
    manifest(root, ["Start.bat"])
    assert instances.tidy(str(root)) == [] and victim.exists()


def test_install_here_tidies_and_registers(tmp_path, capsys):
    root = make_root(tmp_path / "SYNOX", files=["src/synox/stale.py"])
    manifest(root, ["Start.bat", "src/synox/__init__.py", "setup/files.txt"])
    other = make_root(tmp_path / "Old")
    instances.remember(str(other))
    lines = instances.install_here(str(root))
    assert any("清掉舊版留下的 1 個檔" in ln for ln in lines)
    assert any(str(other) in ln for ln in lines)                            # 還有另一份：說出來
    assert instances.same_folder(instances.read_registry()["current"], str(root))


# ── 檔案清單、Setup.bat、Update.bat ───────────────────────────────────

def test_manifest_is_up_to_date():
    if not os.path.isdir(os.path.join(ROOT, ".git")):
        pytest.skip("needs a git checkout")
    rc = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "make_manifest.py"), "--check"],
                        capture_output=True, text=True)
    assert rc.returncode == 0, rc.stdout + "（新增、搬動、刪掉檔案之後跑 python scripts/make_manifest.py）"


def test_manifest_matches_the_release_zip_and_keeps_user_data_out():
    files = instances.read_manifest(ROOT)
    assert "src/synox/__init__.py" in files and "setup/files.txt" in files and "Setup.bat" in files
    assert not any(f.split("/")[0] in instances.KEEP for f in files if f != "packs/README.md")   # 出廠的說明檔
    assert not any(f.startswith(("tests/", "evals/")) or f in ("AGENTS.md", "CLAUDE.md") for f in files)


def _ps(name):
    return open(os.path.join(ROOT, "setup", name), "rb").read().decode("utf-8-sig")


def test_setup_looks_for_another_synox_before_installing_a_second_one():
    text = _ps("bootstrap.ps1")
    main = text[text.index("try {\r\n    $others = @(Find-OtherPythons)"):]
    assert main.index("Invoke-OtherSynox") < main.index("Show-SetupIntro") < main.index("Install-Packages")
    assert "update.ps1') -Into $other -Yes" in text
    assert "synox -q install-here" in text
    assert "Stop-SynoxIn $Root" in text                                      # 重跑：先關掉這一份再換套件
    for source in ("SYNOX\\installs.json", "Win32_Process", "SYNOX.lnk", "SYNOX.cmd", "SYNOX.Pack\\shell\\open\\command",
                   "Downloads"):
        assert source in text, source
    assert "-ceq 'DELETE'" in text                                          # 裝過的資料夾：要打 DELETE 才刪


def test_update_can_hand_a_download_over_to_the_installed_copy():
    text = _ps("update.ps1")
    assert "[string]$Into = ''" in text and "function Invoke-Into" in text
    into = text[text.index("function Invoke-Into"):text.index("function Invoke-InstallHere")]
    assert "Invoke-Swap $ready" in into and "rebuild_venv = $true" in into
    assert "$Keep -contains $item.Name" in into                             # 下載那一份的 .venv、data 不帶過去
    assert "'ahead'" in into                                                # 下載的比較舊：先問
    assert "Join-Path $Root $extra" not in into   # tools\ 不能直接放進原本的資料夾：換檔會把它搬進 _previous（就不見了）
    swap = text[text.index("function Invoke-Swap"):]
    assert swap.index("Invoke-InstallHere") < swap.index("Save-Result @{ action = 'update'; from = \"$($ready.from)\"; to = \"$($ready.version)\"; ok = $true")
    assert text.encode("utf-8").count(b"\r\n") > 100                        # CRLF


def test_setup_handoff_to_a_newer_copy_is_not_reported_as_a_failure():
    """Setup.bat 交棒一定帶 -Yes，「下載的比較舊，真的要換回去嗎？」永遠問不到：以前 update.ps1 回 1，
    Setup.bat 當成「更新失敗」（other_handoff_failed）整個停掉。現在沒換＝結束碼 4，Setup.bat 說清楚、問要不要另外裝。"""
    update = _ps("update.ps1")
    into = update[update.index("function Invoke-Into"):update.index("function Invoke-InstallHere")]
    older = into[into.index("-eq 'ahead'"):into.index("Say (T 'into_copy')")]
    assert older.count("return 4") == 2 and "return 1" not in older and "return 0" not in older
    assert "into_older_kept" in update.split("'en' = @{", 1)[1]                 # 兩種語言都有這句
    assert "into_older_kept" in update.split("'zh' = @{", 1)[1].split("'en' = @{", 1)[0]
    boot = _ps("bootstrap.ps1")
    other = boot[boot.index("function Invoke-OtherSynox"):boot.index("# ── Python")]
    handoff = other[other.index("-Into $other -Yes"):]
    assert handoff.index("-eq 4") < handoff.index("other_handoff_failed")       # 4 先接住，不是失敗
    older_branch = handoff[handoff.index("-eq 4"):handoff.index("other_handoff_failed")]
    assert "other_older_question" in older_branch and "'^[nN]'" in older_branch
    assert older_branch.index("Stop-SynoxIn $other") < older_branch.index("return 'continue'")
    assert "return 'done'" in older_branch                                      # 預設：結束，原本那一份照舊


def test_keep_lists_agree():
    from synox.update.prepare import KEEP
    assert set(KEEP) <= set(instances.KEEP)
    text = _ps("update.ps1")
    for name in KEEP:
        assert f"'{name}'" in text.split("$Keep = @(", 1)[1].split(")", 1)[0]


def test_uninstall_only_removes_this_folders_shortcuts_and_cleans_leftovers():
    """在用不到的那一份按 Uninstall.bat：不能把原本那一份的桌面捷徑、開機自動啟動、.synoxpack 一起拿掉。"""
    text = _ps("uninstall.ps1")
    shortcuts = text[text.index("function Remove-Shortcuts"):]
    assert "Test-Mine (Get-LnkFolder $Lnk)" in shortcuts and "Test-Mine (Get-StartupFolder $f)" in shortcuts
    assert "(Pack-Registered) -and (Pack-Mine)" in shortcuts
    leftovers = text[text.index("function Remove-Leftovers"):text.index("function Forget-ThisFolder")]
    for item in ("'_previous'", "'update'", "'__pycache__'", "'*.egg-info'"):
        assert item in leftovers, item
    main = text[text.index("if ($Mode -in @('env', 'all')) {"):]
    assert main.index("Remove-Leftovers") < main.index("Forget-ThisFolder") < main.index("if ($Mode -eq 'all')")
    assert "SYNOX\\installs.json" in text


def test_registry_reads_a_one_item_list_written_by_powershell(tmp_path):
    reg = tmp_path / "registry" / "installs.json"
    reg.parent.mkdir()
    reg.write_text(json.dumps({"schema_version": 1, "current": "C:/A", "known": "C:/B"}))
    assert instances.read_registry()["known"] == ["C:/B"]
