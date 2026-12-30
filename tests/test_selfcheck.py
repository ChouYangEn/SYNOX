"""程式檔自檢（docs/adr/0080，src/synox/selfcheck.py）：簽好的檔案清單、啟動時對檔、紅燈不開、監工不重開、常駐與服務不准開。

全部用暫存資料夾裡的假 SYNOX 與**這次才產生的拋棄式 Ed25519 金鑰**（keys=[...] 直接傳進去）；
不碰真的發佈鑰匙、不改這個 repo 的任何檔、不開程序、不連網。
"""

import base64
import io
import json
import os
import sys
import zipfile

import pytest

from synox import __main__ as cli
from synox import autostart, selfcheck, service, supervise
from synox.datastore import core

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import release  # noqa: E402

V = "9.0.0"
FILES = {
    "Setup.bat": b"@echo off\r\n",
    "setup/files.txt": b"",                               # 下面填
    "src/synox/__init__.py": b'__version__ = "9.0.0"\n',
    "src/synox/app.py": b"print('app')\n",
    "vendor/isdtelekit/__init__.py": b"",
    "docs/README.md": "說明\n".encode("utf-8"),
}


def keypair():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    key = Ed25519PrivateKey.generate()
    pub = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return key, base64.b64encode(pub).decode()


KEY, PUB = keypair()


def files_txt():
    return ("# list\n" + "".join(f"{rel}\n" for rel in sorted(FILES))).encode()


def make_tree(tmp_path, *, sign=True, key=None, version=V, files=None):
    root = tmp_path / "SYNOX"
    data = root / "data"
    data.mkdir(parents=True)
    files = dict(files or FILES)
    files["setup/files.txt"] = files_txt()
    for rel, blob in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(blob)
    if sign:
        blob = selfcheck.build_list(files.items(), version)
        (root / "setup" / "signed-files.json").write_bytes(blob)
        sig = base64.b64encode((key or KEY).sign(blob)).decode() + "\n"
        (root / "setup" / "signed-files.json.sig").write_text(sig, encoding="ascii")
    return str(root), str(data)


def run_check(root, data, **kw):
    kw.setdefault("keys", [PUB])
    kw.setdefault("version", V)
    return selfcheck.check(root, data, **kw)


# ── 1. 綠燈 ───────────────────────────────────────────────────────────

def test_untouched_install_is_green_and_remembered(tmp_path):
    root, data = make_tree(tmp_path)
    r = run_check(root, data)
    assert r.state == selfcheck.OK and not r.red and r.files == len(FILES) and len(r.list_sha256) == 64
    assert "6 個檔都跟 9.0.0" in r.headline()
    selfcheck.remember(data, r)
    seen = selfcheck.read_seen(data)
    assert seen["version"] == V and seen["list_sha256"] == r.list_sha256 and seen["schema_version"] == 1


def test_files_outside_the_list_and_outside_code_folders_are_fine(tmp_path):
    root, data = make_tree(tmp_path)
    for rel in ("config.json", "data/x.json", "packs/hello/pack.py", "my-notes.bat", "src/synox/notes.txt",
                "src/synox.egg-info/x.py", "runtime/python.exe"):
        p = os.path.join(root, *rel.split("/"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, "wb").close()
    assert run_check(root, data).state == selfcheck.OK


# ── 2. 紅燈：改過、少了、多出來的程式檔、不檢查原始碼的 .pyc ───────────────────

def test_changed_file_is_red(tmp_path):
    root, data = make_tree(tmp_path)
    with open(os.path.join(root, "src", "synox", "app.py"), "ab") as f:
        f.write(b"import evil\n")
    r = run_check(root, data)
    assert r.state == selfcheck.MODIFIED and r.red and r.changed == ["src/synox/app.py"]
    assert any("改過：src/synox/app.py" in ln for ln in r.lines())


def test_missing_file_is_red(tmp_path):
    root, data = make_tree(tmp_path)
    os.remove(os.path.join(root, "docs", "README.md"))
    r = run_check(root, data)
    assert r.state == selfcheck.MODIFIED and r.missing == ["docs/README.md"]


@pytest.mark.parametrize("rel", ["src/synox/extra.py", "src/sitecustomize.py", "vendor/isdtelekit/x.pth",
                                 "src/synox/helper.pyc", "src/synox/native.pyd"])
def test_extra_code_in_import_folders_is_red(tmp_path, rel):
    root, data = make_tree(tmp_path)
    p = os.path.join(root, *rel.split("/"))
    os.makedirs(os.path.dirname(p), exist_ok=True)
    open(p, "wb").close()
    r = run_check(root, data)
    assert r.state == selfcheck.MODIFIED and r.extra == [rel]


def _pyc(path, flags):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(b"\x00" * 4 + flags.to_bytes(4, "little") + b"\x00" * 8 + b"code")


def test_unchecked_hash_pyc_is_red_but_normal_pyc_is_fine(tmp_path):
    root, data = make_tree(tmp_path)
    cache = os.path.join(root, "src", "synox", "__pycache__")
    _pyc(os.path.join(cache, "app.cpython-311.pyc"), 0)          # 時間戳記（一般的）
    _pyc(os.path.join(cache, "a.cpython-311.pyc"), 0b11)         # checked-hash：Python 會對原始碼
    assert run_check(root, data).state == selfcheck.OK
    _pyc(os.path.join(cache, "b.cpython-311.pyc"), 0b01)         # unchecked-hash：Python 不看 .py 直接跑
    r = run_check(root, data)
    assert r.state == selfcheck.MODIFIED and r.unchecked_pyc == ["src/synox/__pycache__/b.cpython-311.pyc"]


# ── 3. 紅燈：清單本身 ──────────────────────────────────────────────────

def test_list_signed_by_another_key_is_red(tmp_path):
    other, _ = keypair()
    root, data = make_tree(tmp_path, key=other)
    assert run_check(root, data).state == selfcheck.BAD_SIGNATURE


def test_edited_list_is_red(tmp_path):
    root, data = make_tree(tmp_path)
    path = os.path.join(root, "setup", "signed-files.json")
    doc = json.load(open(path, encoding="utf-8"))
    doc["files"]["src/synox/app.py"] = "0" * 64                  # 想把改過的檔「補簽」進清單
    open(path, "w", encoding="utf-8").write(json.dumps(doc))
    assert run_check(root, data).state == selfcheck.BAD_SIGNATURE


@pytest.mark.parametrize("gone", ["signed-files.json", "signed-files.json.sig"])
def test_half_a_list_is_red(tmp_path, gone):
    root, data = make_tree(tmp_path)
    os.remove(os.path.join(root, "setup", gone))
    assert run_check(root, data).state == selfcheck.BAD_SIGNATURE


def test_no_built_in_key_can_verify_a_test_list(tmp_path):
    """keys=None＝程式內建的發佈公鑰：拋棄式金鑰簽的清單一律對不上（沒有環境變數後門）。"""
    root, data = make_tree(tmp_path)
    os.environ["SYNOX_UPDATE_TEST_PUBKEY"] = PUB
    try:
        assert selfcheck.check(root, data, version=V).state == selfcheck.BAD_SIGNATURE
    finally:
        del os.environ["SYNOX_UPDATE_TEST_PUBKEY"]


@pytest.mark.parametrize("rel", ["../outside.py", "/abs.py", "C:/x.py", "a\\b.py", "a//b.py", "./a.py"])
def test_list_paths_must_stay_inside(rel):
    with pytest.raises(selfcheck.ListError):
        selfcheck.parse_list(json.dumps({"kind": selfcheck.KIND, "format": 1, "version": V,
                                         "files": {rel: "0" * 64}}).encode())


def test_list_format_is_checked():
    good = json.loads(selfcheck.build_list([("a.py", b"x")], V))
    assert selfcheck.parse_list(json.dumps(good).encode())["files"] == good["files"]
    for bad in ({**good, "kind": "release"}, {**good, "format": 2}, {**good, "files": {}},
                {**good, "files": {"a.py": "XYZ"}}, {"version": V, "assets": {}}):
        with pytest.raises(selfcheck.ListError):
            selfcheck.parse_list(json.dumps(bad).encode())


# ── 4. 黃燈、開發版、清單不見了 ─────────────────────────────────────────

def test_no_list_is_unsigned_or_dev(tmp_path):
    root, data = make_tree(tmp_path, sign=False)
    assert run_check(root, data).state == selfcheck.UNSIGNED
    open(os.path.join(root, ".git"), "w").close()                # worktree 的 .git 是一個檔
    assert run_check(root, data).state == selfcheck.DEV


def test_list_of_another_version_is_stale(tmp_path):
    root, data = make_tree(tmp_path, version="8.0.0")
    r = run_check(root, data)
    assert r.state == selfcheck.STALE and r.yellow and r.list_version == "8.0.0"


def test_list_that_disappears_after_being_seen_is_red(tmp_path):
    root, data = make_tree(tmp_path)
    selfcheck.remember(data, run_check(root, data))
    open(os.path.join(root, ".git"), "w").close()                # 造一個 .git 也不會變回「開發版」
    for name in ("signed-files.json", "signed-files.json.sig"):
        os.remove(os.path.join(root, "setup", name))
    assert run_check(root, data).state == selfcheck.LIST_GONE
    assert run_check(root, data, version="9.0.1").state == selfcheck.DEV    # 換了版本（更新到沒簽的）＝不算


def test_older_list_put_back_after_being_seen_is_red(tmp_path):
    root, data = make_tree(tmp_path)
    selfcheck.remember(data, run_check(root, data))
    root2, _ = make_tree(tmp_path / "old", version="8.0.0")
    for name in ("signed-files.json", "signed-files.json.sig"):
        os.replace(os.path.join(root2, "setup", name), os.path.join(root, "setup", name))
    assert run_check(root, data).state == selfcheck.LIST_GONE


def test_yellow_is_told_once_per_version(tmp_path):
    root, data = make_tree(tmp_path, sign=False)
    r = run_check(root, data)
    told = []

    class App:
        pass
    import synox.notify as notify
    orig = notify.owner
    notify.owner = lambda app, text, **kw: told.append((text, kw))
    try:
        selfcheck.announce(App(), data, r)
        selfcheck.announce(App(), data, r)
    finally:
        notify.owner = orig
    assert len(told) == 1 and told[0][1]["kind"] == "safety"


def test_program_root_only_for_the_source_layout(tmp_path):
    assert selfcheck.program_root() == ROOT
    assert selfcheck.program_root(str(tmp_path / "site-packages" / "synox" / "selfcheck.py")) is None
    assert selfcheck.check(None, None).state in (selfcheck.DEV, selfcheck.OK)     # 這個 repo（git clone／worktree）


# ── 5. data/selfcheck.json 的版本（ADR 0044）─────────────────────────────

def test_seen_file_migration_and_too_new(tmp_path):
    assert core.SELFCHECK.upgrade_data({"version": 3, "told": "x"}) == {"told": "x", "schema_version": 1}
    data = str(tmp_path)
    with open(os.path.join(data, selfcheck.SEEN_FILE), "w", encoding="utf-8") as f:
        json.dump({"version": V}, f)                             # 0 版（沒有 schema_version）
    assert selfcheck.read_seen(data)["version"] == V
    with open(os.path.join(data, selfcheck.SEEN_FILE), "w", encoding="utf-8") as f:
        json.dump({"schema_version": 99, "version": V}, f)       # 比這版新：當作沒看過（不會讓沒問題的變紅燈）
    assert selfcheck.read_seen(data) == {}
    assert "selfcheck.json" in [name for name, _c, _k in core.DATA_FILES]


# ── 6. 接在啟動、監工、常駐、服務、doctor ─────────────────────────────────

def test_gate_at_start_red_stops_and_writes_the_security_log(tmp_path):
    root, data = make_tree(tmp_path)
    os.remove(os.path.join(root, "src", "synox", "app.py"))
    said = []
    code, r = selfcheck.gate_at_start(data, out=said.append, root=root, keys=[PUB], version=V)
    assert code == selfcheck.EXIT_CODE == supervise.SELFCHECK_EXIT and r.red
    assert any("不開" in s for s in said) and any("Setup.bat" in s for s in said)
    with open(os.path.join(data, "security_audit.jsonl"), encoding="utf-8") as f:
        row = json.loads(f.readline())
    assert row["event"] == "selfcheck" and row["ok"] is False and row["code"] == "modified" and row["missing"] == 1


def test_gate_at_start_green_goes_on(tmp_path):
    root, data = make_tree(tmp_path)
    code, r = selfcheck.gate_at_start(data, out=lambda s: None, root=root, keys=[PUB], version=V)
    assert code is None and r.state == selfcheck.OK and selfcheck.read_seen(data)["version"] == V


def test_gate_at_start_crash_with_a_list_is_red(tmp_path, monkeypatch):
    root, data = make_tree(tmp_path)
    monkeypatch.setattr(selfcheck, "check", lambda *a, **k: 1 / 0)
    code, r = selfcheck.gate_at_start(data, out=lambda s: None, root=root)
    assert code == selfcheck.EXIT_CODE and r.state == selfcheck.CHECK_FAILED
    root2, data2 = make_tree(tmp_path / "b", sign=False)
    code, r = selfcheck.gate_at_start(data2, out=lambda s: None, root=root2)
    assert code is None


def test_cmd_run_stops_before_loading_anything(tmp_path, monkeypatch):
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"owner_id": 1, "data_dir": str(tmp_path / "data")}), encoding="utf-8")
    monkeypatch.setattr(selfcheck, "gate_at_start", lambda data_dir, **kw: (selfcheck.EXIT_CODE, None))
    monkeypatch.setattr(service, "run_guard", lambda *a, **k: pytest.fail("ran past the self-check"))
    args = cli.argparse.Namespace(config=str(cfg), no_browser=True)
    assert cli.cmd_run(args) == selfcheck.EXIT_CODE


def test_supervisor_does_not_restart_after_a_red_selfcheck(tmp_path):
    from test_autostart import Clock, FakeProc, make_sup
    clock = Clock()
    sup, data, spawned = make_sup(tmp_path, clock, [lambda c: FakeProc(c, 1, code=supervise.SELFCHECK_EXIT)])
    assert sup.run() == 1 and len(spawned) == 1
    st = supervise.read_state(data)
    assert st["last"] == "selfcheck" and st["gave_up"] is True


def test_autostart_and_service_refuse_on_red(tmp_path, monkeypatch):
    from test_autostart import OK_IDENT, FakeAcl, _synox_tree
    root, data = _synox_tree(tmp_path)
    monkeypatch.setattr(autostart, "_is_windows", lambda: True)
    monkeypatch.setattr(service, "_is_windows", lambda: True)
    monkeypatch.setattr(selfcheck, "refuse_reason", lambda data_dir, **kw: "❌ 程式檔自檢：紅燈")
    with pytest.raises(autostart.Refused, match="程式檔自檢"):
        autostart.check_can_enable(root, data, ident=OK_IDENT, acl_api=FakeAcl({}), interactive=True)
    os.makedirs(os.path.dirname(service.venv_python(root)), exist_ok=True)
    open(service.venv_python(root), "wb").close()
    with pytest.raises(service.Refused, match="程式檔自檢"):
        service.check_can_install(root, data, ident=OK_IDENT, acl_api=FakeAcl({}), interactive=True)


def test_refuse_reason_only_for_red(tmp_path):
    root, data = make_tree(tmp_path)
    assert selfcheck.refuse_reason(data, root=root, keys=[PUB], version=V) is None
    os.remove(os.path.join(root, "Setup.bat"))
    assert "先修好" in selfcheck.refuse_reason(data, root=root, keys=[PUB], version=V)
    root2, data2 = make_tree(tmp_path / "b", sign=False)
    assert selfcheck.refuse_reason(data2, root=root2, keys=[PUB], version=V) is None    # 黃燈不擋


def test_doctor_line_counts_red_as_a_problem(tmp_path):
    root, data = make_tree(tmp_path)
    lines, bad = selfcheck.doctor_line(data, root=root)          # 內建公鑰驗不過拋棄式金鑰＝紅燈
    assert bad == 1 and lines[0].startswith("• ❌")
    root2, data2 = make_tree(tmp_path / "b", sign=False)
    lines, bad = selfcheck.doctor_line(data2, root=root2)
    assert bad == 0 and lines[0].startswith("• ⚠️")


def test_cli_selfcheck_json(tmp_path, capsys):
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"owner_id": 1, "data_dir": str(tmp_path / "data")}), encoding="utf-8")
    out = []
    code = cli.cmd_selfcheck(cli.argparse.Namespace(config=str(cfg), json=True), out=out.append)
    doc = json.loads(out[0])
    assert code == 0 and doc["state"] in ("dev", "ok") and doc["red"] is False


# ── 7. 發版：release.py sign 把清單放進 ZIP → 解開就是綠燈 ────────────────────

def test_release_embeds_a_list_that_the_unpacked_zip_passes(tmp_path):
    files = dict(FILES)
    files["setup/files.txt"] = files_txt()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for rel, blob in files.items():
            z.writestr("SYNOX/" + rel, blob)
        z.writestr("SYNOX/tools/index.json", b"{}")               # 工具庫不在 files.txt：不進清單
        z.writestr("SYNOX/setup/signed-files.json", b"old")       # 重簽：舊的那份換掉
    zpath = tmp_path / "SYNOX-9.0.0.zip"
    zpath.write_bytes(buf.getvalue())
    blob, sig = release.embed_signed_files(str(zpath), KEY, V, str(tmp_path))
    with zipfile.ZipFile(zpath) as z:
        names = z.namelist()
        assert names.count("SYNOX/setup/signed-files.json") == 1 and "SYNOX/tools/index.json" in names
        z.extractall(tmp_path / "out")
    assert "tools/index.json" not in json.loads(blob)["files"]
    assert (tmp_path / "signed-files.json").read_bytes() == blob
    root = str(tmp_path / "out" / "SYNOX")
    os.makedirs(os.path.join(root, "data"))
    assert selfcheck.check(root, os.path.join(root, "data"), keys=[PUB], version=V).state == selfcheck.OK


def test_release_refuses_a_zip_without_files_txt(tmp_path):
    zpath = tmp_path / "SYNOX-9.0.0.zip"
    with zipfile.ZipFile(zpath, "w") as z:
        z.writestr("SYNOX/Setup.bat", b"x")
    with pytest.raises(release.ReleaseError):
        release.embed_signed_files(str(zpath), KEY, V)
