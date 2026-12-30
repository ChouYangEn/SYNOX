"""開機服務（NSSM；synox/service.py、setup/service.ps1；docs/adr/0073）。

全部用假的：假的服務管理員（conftest.FakeServiceControl；預設的那個一啟動／停止就讓測試失敗）、假的提權（elevate=）、
假的身分（Ident／假 API）、假的資料夾權限。不會真的建服務、跳 UAC、呼叫 nssm 或 sc，也不執行任何下載來的程式。
"""

import base64
import hashlib
import io
import json
import os
import zipfile

import pytest

from synox import autostart, osident, service, supervise
from synox.vault import keyring

from conftest import FakeServiceControl

ME = "S-1-5-21-1000-2000-3000-1001"
OK_IDENT = osident.Ident(elevated=False, sid=ME, session=1, uac=True)
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class FakeAcl:
    def __init__(self, table=None):
        self.table = table or {}

    def acl(self, path):
        return self.table.get(os.path.normcase(os.path.abspath(path)), (ME, [(0, 0, 0x1F01FF, ME)]))


def _tree(tmp_path, nssm=True):
    root = tmp_path / "SYNOX"
    (root / ".venv" / "Scripts").mkdir(parents=True)
    (root / ".venv" / "Scripts" / "python.exe").write_bytes(b"")
    (root / ".venv" / "Scripts" / "pythonw.exe").write_bytes(b"")
    home = tmp_path / "Python311"
    home.mkdir()
    (root / ".venv" / "pyvenv.cfg").write_text(f"home = {home}\nversion = 3.11.9\n", encoding="utf-8")
    (root / "data").mkdir()
    if nssm:
        (root / "tools" / "nssm").mkdir(parents=True)
        (root / "tools" / "nssm" / "nssm.exe").write_bytes(b"fake nssm")
    return str(root), str(root / "data")


@pytest.fixture
def pinned(monkeypatch):
    """把釘死的 NSSM 雜湊換成假 nssm.exe 的雜湊（真的 nssm 不在測試裡）。"""
    sha = hashlib.sha256(b"fake nssm").hexdigest()
    monkeypatch.setattr(service, "NSSM_EXE_SHA256", {sha: "win64"})
    return sha


@pytest.fixture
def startup_dir():
    from synox.wizard import shortcuts
    return shortcuts.startup_dir()                  # conftest：暫存資料夾


@pytest.fixture
def win(monkeypatch):
    monkeypatch.setattr(service, "_is_windows", lambda: True)
    monkeypatch.setattr(autostart, "_is_windows", lambda: True)


# ── 身分：虛擬帳號的 SID、session 0 的唯一例外 ───────────────────────────────

def test_virtual_sid_matches_windows_for_trustedinstaller():
    assert osident.virtual_sid("TrustedInstaller") == osident.TRUSTED_INSTALLER
    assert osident.virtual_sid("trustedinstaller") == osident.TRUSTED_INSTALLER      # 不分大小寫


def test_service_name_and_account_come_from_the_folder(tmp_path):
    a, b = str(tmp_path / "A"), str(tmp_path / "B")
    na, nb = service.service_name(a), service.service_name(b)
    assert na.startswith("SYNOX-") and len(na) == 14 and na != nb
    assert na == "SYNOX-" + autostart.folder_hash(a)
    assert service.account(na) == "NT SERVICE\\" + na
    assert service.account_sid(a) == osident.virtual_sid(na) and service.account_sid(a).startswith("S-1-5-80-")


class _SvcApi:
    def __init__(self, sid, *, elevated=False, session=0, admin=False, groups=None, broken=()):
        self.v = {"elevated": elevated, "user_sid": sid, "session": session, "is_admin": admin, "uac": True,
                  "groups": [("S-1-5-6", 7), ("S-1-5-11", 7)] if groups is None else groups}
        self.broken = set(broken)

    def __getattr__(self, name):
        if name not in self.v:
            raise AttributeError(name)

        def call():
            if name in self.broken:
                raise OSError(5, name)
            return self.v[name]
        return call


def test_service_identity_only_for_this_folders_virtual_account(tmp_path):
    root = str(tmp_path / "SYNOX")
    good = service.account_sid(root)
    assert osident.service_identity(_SvcApi(good), root=root)
    assert not osident.service_identity(_SvcApi(osident.virtual_sid("SYNOX-00000000")), root=root)   # 別份的服務
    assert not osident.service_identity(_SvcApi(osident.SYSTEM), root=root)
    assert not osident.service_identity(_SvcApi(osident.LOCAL_SERVICE), root=root)
    assert not osident.service_identity(_SvcApi(ME), root=root)                                         # 本人
    assert not osident.service_identity(_SvcApi(good, elevated=True), root=root)
    assert not osident.service_identity(_SvcApi(good, admin=True), root=root)
    # 在 Administrators 裡：啟用的、只拒絕的（UAC 過濾過）都不行
    assert not osident.service_identity(_SvcApi(good, groups=[(osident.ADMINISTRATORS, 7)]), root=root)
    assert not osident.service_identity(_SvcApi(good, groups=[(osident.ADMINISTRATORS, 0x10)]), root=root)
    # 讀不到任何一項＝不是（取最嚴）
    for broken in ("elevated", "user_sid", "is_admin", "groups"):
        assert not osident.service_identity(_SvcApi(good, broken=(broken,)), root=root)
    assert not osident.service_identity(root=root)                         # 跑測試的這個程序不是服務


def test_elevated_reason_lets_only_the_configured_service_through_session0(monkeypatch):
    from synox.config import ROOT
    monkeypatch.setattr(osident.os, "name", "nt")
    good = service.account_sid(ROOT)
    assert osident.elevated_reason(_SvcApi(good)) == ""
    assert osident.elevated_reason(_SvcApi(good, groups=[(osident.ADMINISTRATORS, 0x10)])) == "service"
    assert osident.elevated_reason(_SvcApi(good, elevated=True)) == "service"
    assert osident.elevated_reason(_SvcApi(osident.virtual_sid("OtherSvc"))) == "service"
    assert osident.elevated_reason(_SvcApi(osident.SYSTEM)) == "service"
    assert osident.elevated_reason(_SvcApi(osident.LOCAL_SERVICE, session=0)) == "service"
    assert osident.elevated_reason(_SvcApi(ME, session=0)) == "service"           # 本人在 session 0（排程背景）照舊擋
    assert osident.elevated_reason(_SvcApi(good, broken=("groups",))) == "service"


def test_blocked_for_autostart_is_unchanged_for_the_service_account():
    assert osident.blocked(osident.Ident(False, service.account_sid("."), 0, True)) == "session0"


def test_folder_check_trusts_only_this_folders_service_account(tmp_path):
    root = str(tmp_path / "SYNOX")
    os.makedirs(root)
    mine = service.account_sid(root)
    other = osident.virtual_sid("SYNOX-deadbeef")
    key = os.path.normcase(os.path.abspath(root))
    ok = FakeAcl({key: (ME, [(0, 3, 0x1301BF, ME), (0, 3, 0x1301BF, mine)])})
    assert osident.folder_problems(root, os.path.join(root, "data"), ME, api=ok) == {}
    bad = FakeAcl({key: (ME, [(0, 3, 0x1301BF, other)])})
    assert osident.folder_problems(root, os.path.join(root, "data"), ME, api=bad) == {root: [other]}


# ── 服務管理員（sc.exe）────────────────────────────────────────────────────

class _Out:
    def __init__(self, code, out=b"", err=b""):
        self.returncode, self.stdout, self.stderr = code, out, err


def test_parse_sc_query_reads_the_number_not_the_words():
    assert service.parse_sc_query("SERVICE_NAME: x\n        STATE              : 4  RUNNING \n") == "running"
    assert service.parse_sc_query("        STATE              : 1  STOPPED") == "stopped"
    assert service.parse_sc_query("        STATE              : 2  START_PENDING") == "start_pending"
    assert service.parse_sc_query("???") == "unknown"


def test_sc_control_maps_exit_codes():
    calls = []

    def run(argv, **_kw):
        calls.append(argv[1:])
        verb, name = argv[1], argv[2]
        if verb == "query":
            return _Out(1060, "[SC] OpenService 1060:".encode()) if name == "none" else \
                _Out(0, b"        STATE              : 4  RUNNING")
        if verb == "start":
            return _Out(1056)                       # 已經在跑＝沒事
        return _Out(5, b"Access is denied.")
    sc = service.ScControl(run)
    assert sc.query("none") is None and sc.query("SYNOX-1") == "running"
    sc.start("SYNOX-1")
    with pytest.raises(service.ControlError):
        sc.stop("SYNOX-1")
    assert all(os.path.basename(c) != "nssm.exe" for c in calls[0])
    assert [c[0] for c in calls] == ["query", "query", "start", "stop"]


# ── NSSM：不下載，只驗雜湊；zip 當資料解開 ───────────────────────────────────

def test_no_nssm_says_where_to_get_it_and_never_downloads(tmp_path):
    root, _data = _tree(tmp_path, nssm=False)
    with pytest.raises(service.Refused) as e:
        service.prepare_nssm(root)
    assert service.NSSM_ZIP_URL in str(e.value) and "不會自己下載" in str(e.value)


def test_wrong_nssm_hash_is_refused(tmp_path):
    root, _data = _tree(tmp_path)
    with pytest.raises(service.Refused) as e:
        service.prepare_nssm(root)
    assert "SHA-256" in str(e.value) and hashlib.sha256(b"fake nssm").hexdigest() in str(e.value)


def test_pinned_nssm_exe_is_accepted(tmp_path, pinned):
    root, _data = _tree(tmp_path)
    exe, sha = service.prepare_nssm(root)
    assert exe == os.path.join(root, service.LOCAL_NSSM) and sha == pinned


def test_official_zip_is_checked_then_the_exe_inside_is_checked_again(tmp_path, monkeypatch, pinned):
    root, _data = _tree(tmp_path, nssm=False)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(service.NSSM_ZIP_MEMBER, b"fake nssm")
        z.writestr(f"nssm-{service.NSSM_VERSION}/win32/nssm.exe", b"other")
    blob = buf.getvalue()
    zpath = tmp_path / "nssm.zip"
    zpath.write_bytes(blob)
    monkeypatch.setattr(service, "NSSM_ZIP_SHA256", hashlib.sha256(blob).hexdigest())
    exe, sha = service.prepare_nssm(root, str(zpath))
    assert exe == os.path.join(root, service.LOCAL_NSSM) and sha == pinned
    with open(exe, "rb") as f:
        assert f.read() == b"fake nssm"


def test_zip_with_a_different_exe_inside_is_refused(tmp_path, monkeypatch, pinned):
    root, _data = _tree(tmp_path, nssm=False)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(service.NSSM_ZIP_MEMBER, b"swapped")
    zpath = tmp_path / "nssm.zip"
    zpath.write_bytes(buf.getvalue())
    monkeypatch.setattr(service, "NSSM_ZIP_SHA256", hashlib.sha256(buf.getvalue()).hexdigest())
    with pytest.raises(service.Refused):
        service.prepare_nssm(root, str(zpath))
    assert not os.path.exists(os.path.join(root, service.LOCAL_NSSM))


def test_pins_match_the_elevated_script():
    with open(os.path.join(REPO, "setup", "service.ps1"), "rb") as f:
        raw = f.read()
    assert raw.startswith(b"\xef\xbb\xbf") and b"\r\n" in raw           # Windows PowerShell 5.1：UTF-8 有 BOM
    text = raw.decode("utf-8-sig")
    for sha in service.NSSM_EXE_SHA256:
        assert f"'{sha}'" in text
    # 先複製到只有系統管理員改得到的地方，複製「之後」才驗雜湊、才執行
    assert text.index("Copy-Item -LiteralPath $Nssm") < text.index("Get-FileHash -LiteralPath $NssmExe")
    assert "$env:ProgramFiles" in text
    # 身分只有虛擬帳號；沒有 LocalSystem、沒有要密碼
    assert "@('ObjectName', \"NT SERVICE\\$Name\")" in text
    assert "LocalSystem" not in text and "Get-Credential" not in text and "Password" not in text
    # 不下載、不碰防火牆
    for bad in ("Invoke-WebRequest", "DownloadFile", "winget", "netsh", "New-NetFirewallRule", "curl"):
        assert bad not in text
    assert "SERVICE_DELAYED_AUTO_START" in text and "'AppExit', 'Default', 'Restart'" in text
    assert "@('AppExit', '3', 'Exit')" in text                          # 結束碼 3（自檢紅燈）不重開；見下一個測試
    assert "(A;;RPWPLCLORC;;;$OwnerSid)" in text                        # 本人：查詢／啟動／停止，沒有改設定與刪除
    assert "*${Sid}:(OI)(CI)M" in text and "*${Sid}:(OI)(CI)RX" in text


def test_exit_code_3_is_not_restarted_by_nssm():
    """程式檔自檢紅燈（ADR 0080）時 `synox run` 回 3；NSSM 照 AppExit Default Restart 會一直重開（每次都紅燈）。
    service.ps1 對 3 單獨設 Exit：服務停在「已停止」，等人修好檔再開。碼要跟自檢、監工、套件壞了的那個一致。"""
    import re
    from synox import selfcheck, supervise
    from synox import __main__ as cli
    with open(os.path.join(REPO, "setup", "service.ps1"), encoding="utf-8-sig") as f:
        text = f.read()
    exits = re.findall(r"@\('AppExit', '([^']+)', '([^']+)'\)", text)
    assert exits == [("Default", "Restart"), (str(selfcheck.EXIT_CODE), "Exit")]   # 先設預設，再設例外；沒有別的碼
    assert selfcheck.EXIT_CODE == supervise.SELFCHECK_EXIT == 3
    assert "return 3" in open(cli.__file__, encoding="utf-8").read()             # 套件壞了（BROKEN_PACKAGE）也是 3：重開一樣沒用
    # 只動安裝那一步的設定；repair 照舊不動服務設定（已經裝好的服務要重裝才拿到這一條）
    repair = text[text.index("function Repair-SynoxService"):text.index("function Uninstall-SynoxService")]
    assert "AppExit" not in repair


def test_ps_args_for_install_and_uninstall(tmp_path):
    root, data = _tree(tmp_path)
    args = service.ps_args("install", root, data, owner_sid=ME, nssm="N", nssm_sha256="a" * 64, home="H")
    name = service.service_name(root)
    assert args[0] == os.path.join(os.path.abspath(root), "setup", "service.ps1")
    pairs = dict(zip(args[1::2], args[2::2]))
    assert pairs["-Action"] == "install" and pairs["-Name"] == name and pairs["-Sid"] == service.account_sid(root)
    assert pairs["-OwnerSid"] == ME and pairs["-Nssm"] == "N" and pairs["-NssmSha256"] == "a" * 64
    assert pairs["-Python"] == service.venv_python(root) and pairs["-PythonHome"] == "H"
    assert pairs["-Log"].endswith(os.path.join("logs", "service-install.log"))
    un = dict(zip(*[iter(service.ps_args("uninstall", root, data, home="H")[1:])] * 2))
    assert un["-Action"] == "uninstall" and "-Nssm" not in un and "-OwnerSid" not in un


def test_python_home_reads_pyvenv_cfg(tmp_path):
    root, _data = _tree(tmp_path)
    assert service.python_home(root) == str(tmp_path / "Python311")


# ── 裝之前的檢查 ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("ident, needle", [
    (osident.Ident(True, ME, 1, True), "系統管理員"),
    (osident.Ident(False, osident.SYSTEM, 0, True), "系統帳號"),
    (osident.Ident(False, ME, 0, True), "背景工作階段"),
])
def test_install_refuses_wrong_identity(tmp_path, win, pinned, ident, needle):
    root, data = _tree(tmp_path)
    with pytest.raises(service.Refused) as e:
        service.check_can_install(root, data, ident=ident, acl_api=FakeAcl(), interactive=True,
                                  control=FakeServiceControl())
    assert needle in str(e.value)


def test_install_refuses_without_a_person_at_the_console(tmp_path, win, pinned):
    root, data = _tree(tmp_path)
    with pytest.raises(service.Refused) as e:
        service.check_can_install(root, data, ident=OK_IDENT, acl_api=FakeAcl(), interactive=False,
                                  control=FakeServiceControl())
    assert "本人" in str(e.value)


def test_install_refuses_when_another_account_can_write(tmp_path, win, pinned):
    root, data = _tree(tmp_path)
    flagged = FakeAcl({os.path.normcase(os.path.abspath(root)): (ME, [(0, 3, 0x1301BF, "S-1-5-11")])})
    with pytest.raises(service.Refused) as e:
        service.check_can_install(root, data, ident=OK_IDENT, acl_api=flagged, interactive=True,
                                  control=FakeServiceControl())
    assert "Authenticated Users" in str(e.value)


def test_install_refuses_when_a_service_with_that_name_exists(tmp_path, win, pinned):
    root, data = _tree(tmp_path)
    ctl = FakeServiceControl({service.service_name(root): "stopped"})
    with pytest.raises(service.Refused) as e:
        service.check_can_install(root, data, ident=OK_IDENT, acl_api=FakeAcl(), interactive=True, control=ctl)
    assert "不要覆蓋" in str(e.value)
    service.save_state(data, {"name": service.service_name(root)})
    with pytest.raises(service.Refused) as e:
        service.check_can_install(root, data, ident=OK_IDENT, acl_api=FakeAcl(), interactive=True, control=ctl)
    assert "已經裝成開機服務" in str(e.value)


# ── 裝、移除（假的提權）────────────────────────────────────────────────────

def _installer(ctl, root, code=0):
    seen = []

    def elevate(args, cwd):
        seen.append(list(args))
        if code == 0:
            ctl.services[service.service_name(root)] = "running"
        return code
    return elevate, seen


def test_install_happy_path(tmp_path, win, pinned, startup_dir):
    root, data = _tree(tmp_path)
    ctl = FakeServiceControl()
    elevate, seen = _installer(ctl, root)
    order = []
    lines = service.install(root, data, control=ctl, elevate=elevate, ident=OK_IDENT, acl_api=FakeAcl(),
                            interactive=True, confirm=lambda q: "yes" in q and order.append("confirm") is None,
                            vault_mode="file", stop_running=lambda: order.append("stop") or [],
                            autostart_off=lambda: order.append("autostart_off") or [])
    assert order == ["confirm", "stop", "autostart_off"]
    assert len(seen) == 1 and seen[0][2] == "install" and ME in seen[0]
    assert any("裝好了" in x for x in lines) and any(service.account(service.service_name(root)) in x for x in lines)
    st = service.read_state(data)
    assert st["name"] == service.service_name(root) and st["schema_version"] == 1 and st["tray_entry"] is True
    with open(os.path.join(startup_dir, service.TRAY_ENTRY), encoding="ascii") as f:
        cmd = f.read()
    assert "-m synox tray" in cmd and "pythonw.exe" in cmd and " run" not in cmd
    assert not os.path.exists(os.path.join(data, service.HANDOFF_FILE))       # file 模式不用交棒


def test_install_says_no_when_not_confirmed(tmp_path, win, pinned):
    root, data = _tree(tmp_path)
    ctl = FakeServiceControl()
    elevate, seen = _installer(ctl, root)
    assert service.install(root, data, control=ctl, elevate=elevate, ident=OK_IDENT, acl_api=FakeAcl(),
                           interactive=True, confirm=lambda q: False, vault_mode="file") == []
    assert seen == [] and service.read_state(data) == {}


@pytest.mark.parametrize("code, needle", [(-1, "UAC"), (5, "結束碼 5")])
def test_install_failure_leaves_nothing_behind(tmp_path, win, pinned, code, needle):
    root, data = _tree(tmp_path)
    ctl = FakeServiceControl()
    elevate, _seen = _installer(ctl, root, code=code)
    with open(os.path.join(data, service.HANDOFF_FILE), "w") as f:
        f.write("SYNOXKEY1 handoff x")
    with pytest.raises(service.ControlError) as e:
        service.install(root, data, control=ctl, elevate=elevate, ident=OK_IDENT, acl_api=FakeAcl(),
                        interactive=True, confirm=lambda q: True, vault_mode="file",
                        stop_running=lambda: [], autostart_off=lambda: [])
    assert needle in str(e.value)
    assert service.read_state(data) == {} and not os.path.exists(os.path.join(data, service.HANDOFF_FILE))


@pytest.mark.skipif(os.name != "nt", reason="DPAPI 只有 Windows 有")
def test_install_hands_the_vault_key_over(tmp_path, win, pinned):
    root, data = _tree(tmp_path)
    key = keyring.load_or_create(data, "dpapi")
    ctl = FakeServiceControl()
    elevate, _seen = _installer(ctl, root)
    lines = service.install(root, data, control=ctl, elevate=elevate, ident=OK_IDENT, acl_api=FakeAcl(),
                            interactive=True, confirm=lambda q: True, vault_mode="dpapi",
                            stop_running=lambda: [], autostart_off=lambda: [], tray=lambda: "x.cmd")
    assert any("交給服務" in x for x in lines)
    with open(os.path.join(data, service.HANDOFF_FILE), encoding="ascii") as f:
        magic, kind, b64 = f.read().split()
    assert magic == keyring.MAGIC and kind == "handoff" and base64.b64decode(b64) == key


def test_uninstall(tmp_path, win, startup_dir):
    root, data = _tree(tmp_path)
    name = service.service_name(root)
    ctl = FakeServiceControl({name: "running"})
    service.save_state(data, {"name": name, "tray_entry": True})
    service.set_tray_entry(root)
    with open(os.path.join(data, keyring.SVC_KEY_FILE), "w") as f:
        f.write("x")
    seen = []

    def elevate(args, cwd):
        seen.append(list(args))
        ctl.services.pop(name)
        return 0
    lines = service.uninstall(root, data, control=ctl, elevate=elevate)
    assert seen[0][2] == "uninstall" and any("移除" in x for x in lines)
    assert service.read_state(data) == {} and not os.path.exists(os.path.join(startup_dir, service.TRAY_ENTRY))
    assert not os.path.exists(os.path.join(data, keyring.SVC_KEY_FILE))


def test_uninstall_when_not_installed_does_not_elevate(tmp_path, win):
    root, data = _tree(tmp_path)
    assert service.uninstall(root, data, control=FakeServiceControl()) == [service.TEXT["not_installed"]]


def test_start_stop_go_through_scm(tmp_path):
    root, _data = _tree(tmp_path)
    name = service.service_name(root)
    ctl = FakeServiceControl({name: "stopped"})
    service.start(root, ctl)
    service.stop(root, ctl)
    assert ctl.calls[-1] == "stop:" + name and "start:" + name in ctl.calls
    assert service.start(root, FakeServiceControl()) == [service.TEXT["not_installed"]]


# ── 二選一：登入時常駐 ↔ 開機服務 ─────────────────────────────────────────

def test_autostart_on_is_refused_while_the_service_is_installed(tmp_path, win, monkeypatch):
    root, data = _tree(tmp_path)
    monkeypatch.setattr(service, "default_control",
                        lambda: FakeServiceControl({service.service_name(root): "running"}))
    with pytest.raises(autostart.Refused) as e:
        autostart.check_can_enable(root, data, ident=OK_IDENT, acl_api=FakeAcl(), interactive=True)
    assert "開機服務" in str(e.value) and "service uninstall" in str(e.value)


def test_update_resume_starts_the_service_and_the_tray(tmp_path, win, monkeypatch):
    root, data = _tree(tmp_path)
    name = service.service_name(root)
    ctl = FakeServiceControl({name: "stopped"})
    monkeypatch.setattr(service, "default_control", lambda: ctl)
    service.save_state(data, {"name": name, "tray_entry": True})
    trays = []
    monkeypatch.setattr(supervise, "start_tray_detached", lambda r, d, c="": trays.append(r) or True)
    supervise.write_mark(data, supervise.UPDATE_MARK, "update")
    assert autostart.resume(root, data) == 0
    assert ctl.services[name] == "running" and trays == [root]
    assert supervise.mark_time(data, supervise.UPDATE_MARK) is None


# ── 不開第二支：別的帳號的程序看不到，要當成「在跑」────────────────────────────

def _lock(data, pid):
    with open(os.path.join(data, "host.lock"), "w", encoding="utf-8") as f:
        json.dump({"pid": pid, "created": 1}, f)


def test_run_guard_refuses_while_the_service_runs(tmp_path, win):
    root, data = _tree(tmp_path)
    ctl = FakeServiceControl({service.service_name(root): "running"})
    why = service.run_guard(root, data, control=ctl, environ={}, state_of=lambda p: "gone")
    assert why and "開機服務" in why


def test_run_guard_refuses_when_another_account_holds_the_lock(tmp_path, win):
    root, data = _tree(tmp_path)
    _lock(data, 4321)
    why = service.run_guard(root, data, control=FakeServiceControl(), environ={}, state_of=lambda p: "denied")
    assert why and "4321" in why
    assert service.run_guard(root, data, control=FakeServiceControl(), environ={}, state_of=lambda p: "gone") is None
    assert service.running(root, data, control=FakeServiceControl(), state_of=lambda p: "denied")


def test_service_waits_for_the_other_synox_instead_of_exiting(tmp_path, win):
    root, data = _tree(tmp_path)
    _lock(data, 4321)
    states = iter(["alive", "denied", "gone"])
    slept = []
    why = service.run_guard(root, data, environ={"SYNOX_LAUNCHER": "service"}, state_of=lambda p: next(states),
                            sleep=slept.append)
    assert why is None and slept == [service.WAIT_POLL, service.WAIT_POLL]


def test_run_guard_is_quiet_off_windows(tmp_path, monkeypatch):
    monkeypatch.setattr(service, "_is_windows", lambda: False)
    root, data = _tree(tmp_path)
    assert service.run_guard(root, data) is None and not service.running(root, data)


def test_pid_state_of_this_process_is_alive():
    assert service.pid_state(os.getpid()) == "alive"
    assert service.pid_state(0) == "gone"


# ── 保管箱主金鑰交棒（服務那一邊）────────────────────────────────────────────

@pytest.mark.skipif(os.name != "nt", reason="DPAPI 只有 Windows 有")
def test_service_adopts_the_handoff_with_its_own_dpapi(tmp_path):
    data = str(tmp_path)
    key = os.urandom(32)
    with open(os.path.join(data, keyring.HANDOFF_FILE), "w", encoding="ascii") as f:
        f.write(f"{keyring.MAGIC} handoff {base64.b64encode(key).decode()}\n")
    assert keyring.load_service_key(data) == key
    assert not os.path.exists(os.path.join(data, keyring.HANDOFF_FILE))
    assert keyring.key_mode(os.path.join(data, keyring.SVC_KEY_FILE)) == "dpapi"
    assert keyring.load_service_key(data) == key                           # 第二次讀自己的那份


def test_service_without_handoff_never_makes_a_new_key(tmp_path, monkeypatch):
    data = str(tmp_path)
    with open(os.path.join(data, keyring.KEY_FILE), "w", encoding="ascii") as f:
        f.write(f"{keyring.MAGIC} dpapi AAAA\n")
    with pytest.raises(keyring.KeyringError) as e:
        keyring.load_service_key(data)
    assert "service install" in str(e.value)
    assert not os.path.exists(os.path.join(data, keyring.SVC_KEY_FILE))


def test_service_reads_a_plain_file_key_directly(tmp_path):
    data = str(tmp_path)
    keyring.write_key(os.path.join(data, keyring.KEY_FILE), b"k" * 32, "file")
    assert keyring.load_service_key(data) == b"k" * 32


def test_load_or_create_uses_the_service_key_only_as_the_service(tmp_path, monkeypatch):
    data = str(tmp_path)
    keyring.write_key(os.path.join(data, keyring.KEY_FILE), b"o" * 32, "file")
    keyring.write_key(os.path.join(data, keyring.SVC_KEY_FILE), b"s" * 32, "file")
    assert keyring.load_or_create(data, "file") == b"o" * 32
    monkeypatch.setattr(keyring, "_as_service", lambda: True)
    assert keyring.load_or_create(data, "file") == b"s" * 32


def test_handoff_names_agree():
    assert service.HANDOFF_FILE == keyring.HANDOFF_FILE


def test_backups_skip_the_service_key_and_handoff():
    from synox import backup
    assert {keyring.SVC_KEY_FILE, keyring.HANDOFF_FILE} <= backup.SKIP_FILES


# ── data/service.json（ADR 0044）──────────────────────────────────────────

def test_service_state_v0_is_upgraded_and_too_new_is_frozen(tmp_path):
    data = str(tmp_path)
    path = os.path.join(data, service.STATE_FILE)
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"name": "SYNOX-12345678"}, f)                            # 沒有版本號的舊檔
    st = service.read_state(data)
    assert st["schema_version"] == 1 and st["name"] == "SYNOX-12345678" and st["tray_entry"] is False
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"schema_version": 99, "name": "x"}, f)
    assert service.read_state(data) == {"_frozen": True}
    service.save_state(data, {"_frozen": True, "name": "y"})               # 太新＝不寫
    with open(path, encoding="utf-8") as f:
        assert json.load(f)["schema_version"] == 99


# ── `synox stop`、`synox service` ─────────────────────────────────────────

def test_synox_stop_asks_scm_when_the_service_runs(tmp_path, win, monkeypatch, capsys):
    from synox import __main__ as m
    root, data = _tree(tmp_path)
    name = service.service_name(root)
    ctl = FakeServiceControl({name: "running"})
    monkeypatch.setattr(service, "is_service_process", lambda environ=None: False)
    assert m._stop_service(root, data, False, control=ctl) == 0
    assert ctl.calls.count("stop:" + name) == 1 and ctl.services[name] == "stopped"
    assert m._stop_service(root, data, False, control=FakeServiceControl()) is None      # 沒裝＝照舊


def test_synox_stop_for_update_writes_the_update_mark(tmp_path, win, monkeypatch, capsys):
    from synox import __main__ as m
    root, data = _tree(tmp_path)
    ctl = FakeServiceControl({service.service_name(root): "running"})
    monkeypatch.setattr(service, "is_service_process", lambda environ=None: False)
    monkeypatch.setattr(supervise, "request_stop", lambda *a, **k: ["SYNOX 沒有在跑。"])
    assert m._stop_service(root, data, True, control=ctl) == 0
    assert supervise.mark_time(data, supervise.UPDATE_MARK) is not None


def test_cli_service_status(tmp_path, win, monkeypatch, capsys):
    from synox import __main__ as m
    root, data = _tree(tmp_path)
    monkeypatch.setattr(m, "_root_and_data", lambda args: (None, root, data))
    ctl = FakeServiceControl({service.service_name(root): "running"})
    args = m.argparse.Namespace(service_action="status", config=None, nssm="", yes=False)
    assert m.cmd_service(args, control=ctl, ident=OK_IDENT) == 0
    out = capsys.readouterr().out
    assert "裝好了" in out and service.account(service.service_name(root)) in out and ME not in out


def test_cli_service_install_refusal_is_printed(tmp_path, win, monkeypatch, capsys):
    from synox import __main__ as m
    root, data = _tree(tmp_path, nssm=False)
    monkeypatch.setattr(m, "_root_and_data", lambda args: (None, root, data))
    args = m.argparse.Namespace(service_action="install", config=None, nssm="", yes=False)
    assert m.cmd_service(args, control=FakeServiceControl(), ident=OK_IDENT, acl_api=FakeAcl(),
                         interactive=True) == 2
    assert "NSSM" in capsys.readouterr().out


def test_parser_knows_service():
    from synox import __main__ as m
    with pytest.raises(SystemExit):
        m.main(["service", "bogus"])


# ── 網頁重開：服務模式＝自己結束，NSSM 開回來 ────────────────────────────────

def test_restart_mode_service():
    from synox.web import restart
    assert restart.start_mode({"SYNOX_LAUNCHER": "service"}, "nt") == "service"
    assert restart.start_mode({"SYNOX_LAUNCHER": "service"}, "posix") == "manual"
    assert "service" in restart.SELF_RESTART


def test_restarter_in_service_mode_just_exits(tmp_path):
    from synox.web import restart
    spawned, stopped = [], []

    class T:
        def __init__(self, delay, fn):
            self.fn = fn
            self.daemon = False

        def start(self):
            self.fn()
    r = restart.Restarter(str(tmp_path), str(tmp_path), stop=lambda: stopped.append(1),
                          spawn=lambda a, c: spawned.append(a), mode="service", timer=T)
    code, out, why = r.request()
    assert code == 202 and why == "ok" and spawned == [] and stopped == [1]
    assert supervise.mark_time(str(tmp_path), supervise.RESTART_MARK) is None


# ── 托盤（服務模式）─────────────────────────────────────────────────────

def test_tray_snapshot_and_actions_in_service_mode():
    from synox.tray import logic
    st = {"supervisor": None, "running": None, "updating": False}
    snap = logic.snapshot(st, lambda: "ours", "running")
    assert snap.state == "running" and snap.service and "開機服務" in snap.line
    assert logic.snapshot(st, lambda: "free", "start_pending").state == "unsure"
    stopped = logic.snapshot(st, lambda: "free", "stopped")
    assert stopped.state == "stopped" and not stopped.running
    menu = {i.id: i for i in logic.menu_model(stopped)}
    assert menu["start"].enabled and not menu["stop"].enabled
    calls = []

    def ctx(snap):
        return logic.Ctx(snap=snap, issue_link=lambda ttl: "u", open_url=lambda u: None,
                         request_stop=lambda: calls.append("marker-stop") or [],
                         start_supervisor=lambda: calls.append("supervisor"),
                         write_restart=lambda: calls.append("marker-restart"), open_path=lambda p: None,
                         logs_dir="", help_path="", service_start=lambda: calls.append("svc-start"),
                         service_stop=lambda: calls.append("svc-stop"))
    logic.run_action("start", ctx(stopped))
    logic.run_action("stop", ctx(snap))
    logic.run_action("restart", ctx(snap))
    assert calls == ["svc-start", "svc-stop", "svc-stop", "svc-start"]     # 不碰監工的記號檔
    assert logic.snapshot(st, lambda: "ours", None).service is False       # 沒裝服務＝照舊


# ── 網頁卡 ───────────────────────────────────────────────────────────────

def test_web_card_shows_service_and_refuses_stop_in_service_mode(make_bot, monkeypatch):
    from synox.web import autostart_api
    from test_autostart_ui import OK_IDENT as UI_IDENT, FakeAcl as UiAcl
    from test_web import Client, ui_of
    from test_web_restart import fake_restarter
    monkeypatch.setattr(autostart, "_is_windows", lambda: True)
    monkeypatch.setattr(service, "_is_windows", lambda: True)
    monkeypatch.setattr(autostart_api, "_probe", lambda: UI_IDENT)
    monkeypatch.setattr(autostart_api, "_acl_api", lambda: UiAcl())
    monkeypatch.setattr(supervise, "tray_available", lambda: False)
    bot = make_bot()
    ui = ui_of(bot)
    root = os.path.abspath(ui.config.root)
    ctl = FakeServiceControl({service.service_name(root): "running"})
    monkeypatch.setattr(service, "default_control", lambda: ctl)
    c = Client(ui)
    c.login(bot.app.config.owner_id)
    fake_restarter(ui, mode="service")
    status, d = c.get("/api/settings/autostart")
    assert status == 200 and d["service"]["installed"] and d["service"]["state"] == "running"
    assert d["service_mode"] and not d["can_stop"] and d["can_restart"] and not d["can_enable_here"]
    assert "service uninstall" in d["service_text"]
    status, d = c.post("/api/settings/autostart", {"action": "stop", "confirm": True})
    assert status == 409 and "service stop" in d["error"]
    assert ctl.calls.count("query") >= 1 and not [x for x in ctl.calls if x.startswith(("start", "stop"))]


# ── 安裝精靈完成頁的「改裝成開機服務」────────────────────────────────────────

def test_wizard_apply_service_installs_with_the_same_checks(tmp_path, win, pinned):
    from synox.wizard import pages
    root, data = _tree(tmp_path)
    ctl = FakeServiceControl()
    elevate, seen = _installer(ctl, root)
    out = pages.apply_service(root, data, {"vault": {"mode": "file"}}, control=ctl, elevate=elevate,
                              ident=OK_IDENT, acl_api=FakeAcl())
    assert "✅" in out[0] and len(seen) == 1 and ctl.services[service.service_name(root)] == "running"


def test_wizard_apply_service_explains_a_refusal_and_does_not_fall_back(tmp_path, win, monkeypatch):
    from synox.wizard import pages
    root, data = _tree(tmp_path, nssm=False)
    called = []
    monkeypatch.setattr(autostart, "enable_from_setup", lambda *a, **k: called.append(1))
    out = pages.apply_service(root, data, None, control=FakeServiceControl(), elevate=lambda a, c: 1 / 0,
                              ident=OK_IDENT, acl_api=FakeAcl())
    assert "❌" in out[0] and "NSSM" in out[0] and called == []


# ── 更新後修權限、別份的服務 ──────────────────────────────────────────────

def test_repair_reapplies_access_through_one_uac(tmp_path, win):
    root, data = _tree(tmp_path)
    name = service.service_name(root)
    ctl = FakeServiceControl({name: "stopped"})
    seen = []
    lines = service.repair(root, data, control=ctl, elevate=lambda a, c: seen.append(list(a)) or 0)
    assert seen[0][2] == "repair" and "-PythonHome" in seen[0] and ctl.services[name] == "running"
    assert any("權限" in x for x in lines)
    assert service.repair(root, data, control=FakeServiceControl()) == [service.TEXT["not_installed"]]
    with pytest.raises(service.ControlError):
        service.repair(root, data, control=FakeServiceControl({name: "stopped"}), elevate=lambda a, c: -1)


def test_sc_names_and_foreign_services(tmp_path, win):
    root, _data = _tree(tmp_path)
    mine = service.service_name(root)
    text = (f"SERVICE_NAME: {mine}\n        STATE              : 4  RUNNING\n"
            "SERVICE_NAME: SYNOX-deadbeef\n        STATE              : 1  STOPPED\n"
            "SERVICE_NAME: Spooler\n").encode()
    sc = service.ScControl(lambda argv, **kw: _Out(0, text))
    assert sc.names() == [mine, "SYNOX-deadbeef"]

    class Ctl(FakeServiceControl):
        def names(self):
            return [mine, "SYNOX-deadbeef"]
    assert service.foreign_services(root, Ctl()) == ["SYNOX-deadbeef"]
    assert service.foreign_services(root, FakeServiceControl()) == []          # 沒有 names()＝不知道＝不吵


def test_ps1_has_repair_and_parses_its_actions():
    with open(os.path.join(REPO, "setup", "service.ps1"), encoding="utf-8-sig") as f:
        text = f.read()
    assert "ValidateSet('install', 'uninstall', 'repair')" in text and "'repair' { Repair-SynoxService }" in text
