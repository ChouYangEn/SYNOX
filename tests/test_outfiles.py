# -*- coding: utf-8 -*-
"""命令列工具把檔案與圖片回傳到對話（commands[].files: true；packs/outfiles.py、ADR 0074）。

一律假的通道、假的 JobRunner（不執行任何外部程式）、暫存資料夾；不開埠、不連網。"""

import json
import os
import types

import pytest

from conftest import OWNER_ID

from synox import sandbox
from synox.packs import outfiles
from synox.packs.manifest import ManifestError, read
from synox.sdk import author, protocol
from synox.web.channel import WebChannel

from test_link_quiet import PathRunner, all_text
from test_pack_link import do_link, manifest, write_service
from test_tool_images import png, store_at

pytestmark = pytest.mark.usefixtures("no_sockets", "no_subprocess")

PDF = b"%PDF-1.4\n% fake\n"
PRIVATE = "私人的檔 PRIVATE-9876"


@pytest.fixture(autouse=True)
def _not_elevated(monkeypatch):
    from synox.packs import link
    monkeypatch.setattr(link, "_probe", lambda: "")


def put(folder, name, data):
    path = os.path.join(str(folder), name)
    with open(path, "wb") as f:
        f.write(data if isinstance(data, bytes) else data.encode("utf-8"))
    return path


def private_file(tmp_path):
    folder = tmp_path / "private"
    folder.mkdir(exist_ok=True)
    return put(folder, "secret.txt", PRIVATE)


class Chan:
    """假的通道：記下送出去的檔（送的當下讀內容；SYNOX 送完會刪暫存檔）。"""

    def __init__(self, name="telegram", photo_ok=True, doc_ok=True):
        self.channel_name = name
        self.photo_ok, self.doc_ok = photo_ok, doc_ok
        self.got = []
        self.texts = []

    def send_message(self, chat_id, text, **kw):
        self.texts.append(str(text))
        return {"ok": True}

    def _rec(self, how, chat_id, path, caption):
        with open(path, "rb") as f:
            self.got.append((how, chat_id, os.path.basename(path), f.read(), caption))

    def send_photo(self, chat_id, photo, caption=""):
        if not self.photo_ok:
            return {"ok": False}
        self._rec("photo", chat_id, photo, caption)
        return {"ok": True}

    def send_document(self, chat_id, document, caption=""):
        if not self.doc_ok:
            return {"ok": False}
        self._rec("document", chat_id, document, caption)
        return {"ok": True}


USER = types.SimpleNamespace(tg_id=42)


# ── 宣告與名字 ─────────────────────────────────────────────────────────

def test_files_field_must_be_a_boolean(tmp_path):
    bad = manifest()
    bad["cli"]["commands"][0]["files"] = "yes"
    with pytest.raises(ManifestError, match="files 要是 true 或 false"):
        read(write_service(tmp_path / "bad", bad), strict=True)
    good = manifest()
    good["cli"]["commands"][0]["files"] = True
    m = read(write_service(tmp_path / "good", good), strict=True)
    assert outfiles.wants_files(m.commands[0]) and not outfiles.wants_files(m.commands[1])


@pytest.mark.parametrize("name", ["chart.png", "台股 2330.jpg", "report (1).pdf", "清單.csv", "a.b.txt", "x.XLSX"])
def test_good_names(name):
    assert outfiles.name_problem(name) == ""


@pytest.mark.parametrize("name", ["../x.png", "a/b.png", "a\\b.png", ".hidden.png", "x.png.", "x.png ", " x.png",
                                  "CON.png", "nul.txt", "x.exe", "x.html", "x.svg", "x.zip", "x", "a..b.png",
                                  "evil\u202egnp.txt", "tab\tx.png", "c:x.png", "x" * 101 + ".png", "", None, 3])
def test_bad_names(name):
    assert outfiles.name_problem(name) != ""


def test_split_keeps_files_out_of_what_people_and_ai_see():
    env = {"ok": True, "message": "好了", "data": {"n": 1}, "files": ["C:\\somewhere\\chart.png"]}
    shown, spec = outfiles.split(env)
    assert "files" not in shown and spec == ["C:\\somewhere\\chart.png"] and env["files"]
    assert outfiles.split({"ok": True}) == ({"ok": True}, None)


# ── 收：先搬、再檢查 ───────────────────────────────────────────────────

def test_collect_reads_the_whitelisted_files_and_remove_cleans_up(tmp_path):
    out = outfiles.new_dir(str(tmp_path))
    put(out, "chart.png", png())
    put(out, "report.pdf", PDF)
    put(out, "list.csv", "a,b\n1,2\n")
    files, problems, codes = outfiles.collect(out, ["chart.png", {"name": os.path.join(out, "report.pdf"),
                                                                  "caption": "報告\u202e\n第二行"}, "list.csv"])
    assert problems == [] and codes == []
    assert [(f.name, f.kind) for f in files] == [("chart.png", "photo"), ("report.pdf", "document"),
                                                 ("list.csv", "document")]
    assert files[0].data == png() and files[1].caption == "報告 第二行"
    assert not os.path.exists(out) and os.path.isdir(out + outfiles.CLAIMED)      # 先搬到 SYNOX 取的名字
    outfiles.remove(out)
    assert os.listdir(outfiles.root(str(tmp_path))) == []


def test_paths_outside_the_out_dir_are_refused_and_never_read(tmp_path):
    secret = private_file(tmp_path)
    out = outfiles.new_dir(str(tmp_path))
    put(out, "ok.txt", "fine")
    sneaky = os.path.join(out, "..", "..", "private", "secret.txt")
    files, problems, codes = outfiles.collect(out, [secret, sneaky, "../private/secret.txt", "sub/ok.txt",
                                                    os.path.join(out, "..", os.path.basename(out), "ok.txt"),
                                                    "ok.txt"])
    assert [f.name for f in files] == ["ok.txt"] and len(problems) == 5
    assert set(codes) <= {"outside", "name"}
    assert all(PRIVATE.encode() not in f.data for f in files)
    outfiles.remove(out)


def test_content_must_match_the_extension(tmp_path):
    out = outfiles.new_dir(str(tmp_path))
    put(out, "fake.png", "not a png")
    put(out, "fake.pdf", "hello")
    put(out, "bin.txt", b"\x00\x01\x02")
    put(out, "big5.txt", "中文".encode("big5"))
    put(out, "fake.xlsx", "x")
    put(out, "gif.png", b"GIF89a" + b"\x01\x00\x01\x00" + b"\x00" * 20)
    files, problems, codes = outfiles.collect(out, ["fake.png", "fake.pdf", "bin.txt", "big5.txt", "fake.xlsx",
                                                    "gif.png"])
    assert files == [] and len(problems) == 6 and set(codes) == {"content"}
    outfiles.remove(out)


def test_missing_duplicate_and_shape_problems(tmp_path):
    out = outfiles.new_dir(str(tmp_path))
    put(out, "a.txt", "a")
    files, problems, codes = outfiles.collect(out, ["a.txt", "A.txt", "gone.txt", 5, {"caption": "沒有名字"}])
    assert [f.name for f in files] == ["a.txt"] and {"dup", "missing", "shape"} <= set(codes)
    assert outfiles.collect(out, "a.txt")[1] == ["files 要是清單"]
    outfiles.remove(out)


def test_limits_on_count_size_and_total(tmp_path, monkeypatch):
    out = outfiles.new_dir(str(tmp_path))
    for i in range(outfiles.MAX_FILES + 2):
        put(out, f"f{i}.txt", "x")
    files, problems, _codes = outfiles.collect(out, [f"f{i}.txt" for i in range(outfiles.MAX_FILES + 2)])
    assert len(files) == outfiles.MAX_FILES and any("最多" in p for p in problems)
    outfiles.remove(out)
    monkeypatch.setattr(outfiles, "MAX_FILE_BYTES", 10)
    monkeypatch.setattr(outfiles, "MAX_TOTAL_BYTES", 15)
    out = outfiles.new_dir(str(tmp_path))
    put(out, "big.txt", "x" * 11)
    put(out, "a.txt", "x" * 8)
    put(out, "b.txt", "x" * 8)                      # a 之後只剩 7
    files, problems, codes = outfiles.collect(out, ["big.txt", "a.txt", "b.txt"])
    assert [f.name for f in files] == ["a.txt"] and codes.count("too_big") == 2
    outfiles.remove(out)


def test_hardlink_is_refused_and_the_target_is_untouched(tmp_path):
    secret = private_file(tmp_path)
    out = outfiles.new_dir(str(tmp_path))
    try:
        os.link(secret, os.path.join(out, "leak.txt"))
    except OSError:
        pytest.skip("這個檔案系統不能建硬連結")
    files, _problems, codes = outfiles.collect(out, ["leak.txt"])
    assert files == [] and codes == ["hardlink"]
    outfiles.remove(out)
    with open(secret, encoding="utf-8") as f:
        assert f.read() == PRIVATE


def test_symlink_is_refused(tmp_path):
    secret = private_file(tmp_path)
    out = outfiles.new_dir(str(tmp_path))
    try:
        os.symlink(secret, os.path.join(out, "leak.txt"))
    except (OSError, NotImplementedError):
        pytest.skip("建符號連結要權限（Windows 開發人員模式）")
    files, _problems, codes = outfiles.collect(out, ["leak.txt"])
    assert files == [] and codes == ["link"]
    outfiles.remove(out)
    assert os.path.isfile(secret)


def test_out_dir_swapped_for_a_junction_sends_nothing_and_keeps_the_target(tmp_path):
    if os.name != "nt":
        pytest.skip("junction 只有 Windows")
    import _winapi
    secret = private_file(tmp_path)
    out = outfiles.new_dir(str(tmp_path))
    os.rmdir(out)
    _winapi.CreateJunction(os.path.dirname(secret), out)            # 工具把輸出資料夾換成指到私人資料夾的 junction
    files, problems, codes = outfiles.collect(out, ["secret.txt"])
    assert files == [] and codes == ["dir_link"] and problems
    outfiles.remove(out)
    assert not os.path.exists(out + outfiles.CLAIMED)
    with open(secret, encoding="utf-8") as f:
        assert f.read() == PRIVATE                                   # 只刪了 junction 本身


def test_junction_inside_the_out_dir_is_refused_and_remove_does_not_follow_it(tmp_path):
    if os.name != "nt":
        pytest.skip("junction 只有 Windows")
    import _winapi
    secret = private_file(tmp_path)
    out = outfiles.new_dir(str(tmp_path))
    _winapi.CreateJunction(os.path.dirname(secret), os.path.join(out, "inner.txt"))
    files, _problems, codes = outfiles.collect(out, ["inner.txt"])
    assert files == [] and codes == ["link"]
    outfiles.remove(out)
    assert os.path.isfile(secret)


def test_purge_removes_leftovers_but_not_folders_in_use(tmp_path):
    live = outfiles.new_dir(str(tmp_path))
    stale = os.path.join(outfiles.root(str(tmp_path)), "deadbeef")
    os.mkdir(stale)
    put(stale, "old.png", png())
    os.mkdir(stale + "2" + outfiles.CLAIMED)
    assert outfiles.purge(str(tmp_path)) == 2
    assert os.path.isdir(live) and not os.path.exists(stale)
    outfiles.remove(live)


# ── 送 ─────────────────────────────────────────────────────────────────

def _files():
    return [outfiles.OutFile("chart.png", "photo", "image/png", png(), "圖"),
            outfiles.OutFile("r.pdf", "document", "application/pdf", PDF, "")]


def test_deliver_only_in_private_chat_and_on_supported_channels(tmp_path):
    ch = Chan()
    sent, problems = outfiles.deliver(ch, 42, USER, _files())
    assert sent == 2 and problems == []
    assert [(g[0], g[1], g[2], g[3]) for g in ch.got] == [("photo", 42, "chart.png", png()), ("document", 42, "r.pdf", PDF)]
    group = Chan()
    assert outfiles.deliver(group, -100123, USER, _files())[0] == 0 and group.got == []
    console = Chan("console")
    sent, problems = outfiles.deliver(console, 42, USER, _files())
    assert sent == 0 and console.got == [] and "網頁" in problems[0]


def test_photo_refused_falls_back_to_document_and_staging_is_deleted(tmp_path, monkeypatch):
    import tempfile
    made = []
    real = tempfile.mkdtemp

    def spy(*a, **kw):
        made.append(real(*a, **kw))
        return made[-1]
    monkeypatch.setattr(tempfile, "mkdtemp", spy)
    ch = Chan(photo_ok=False)
    assert outfiles.deliver(ch, 42, USER, _files()[:1]) == (1, [])
    assert ch.got[0][0] == "document"
    assert made and not any(os.path.exists(p) for p in made)
    broken = Chan(doc_ok=False, photo_ok=False)
    sent, problems = outfiles.deliver(broken, 42, USER, _files())
    assert sent == 0 and len(problems) == 2


def test_web_channel_stores_a_download_and_drops_it_with_the_message(tmp_path):
    store = store_at(tmp_path, keep=2)
    ch = WebChannel(store, 42, "c1")
    sent, problems = outfiles.deliver(ch, 42, USER, _files())
    assert sent == 2 and problems == []
    msgs = store.events(42, "c1")[0]
    assert msgs[0]["images"] and msgs[1]["files"][0]["name"] == "r.pdf" and msgs[1]["files"][0]["size"] == len(PDF)
    fid = msgs[1]["files"][0]["id"]
    assert store.media.get_file(42, fid) == ("r.pdf", "application/pdf", PDF)
    # 不在白名單的（Python 工具直接 send_document 一個 .zip）：照舊一行字，不給下載
    zpath = put(tmp_path, "x.zip", b"PK\x03\x04zip")
    assert ch.send_document(42, zpath, "壓縮檔")["ok"]
    assert "files" not in store.events(42, "c1")[0][-1]
    store.append(42, "c1", "bot", "擠掉")                              # keep=2：帶檔的那則被擠掉，檔一起刪
    assert store.media.get_file(42, fid) is None


def test_web_download_url_is_an_attachment_and_only_for_its_owner(make_bot, owner, tmp_path):
    from test_web import Client, ui_of
    bot = make_bot()
    ui = ui_of(bot)
    c = Client(ui)
    c.login(owner)
    ui.chats.new_chat(owner, "t", "c5")
    ch = ui.channel(bot.app.users.get_or_create(owner, "o"), "c5")
    path = put(tmp_path, "報告 1.pdf", PDF)
    assert ch.send_document(owner, path, "報告")["ok"]
    meta = ui.chats.events(owner, "c5")[0][-1]["files"][0]
    status, headers, body = c.raw("GET", f"/api/chat/c5/file/{meta['id']}")
    h = dict(headers)
    assert status == 200 and body == PDF and h["Content-Type"] == "application/octet-stream"
    assert h["Content-Disposition"].startswith("attachment;") and "filename*=UTF-8''" in h["Content-Disposition"]
    assert h["X-Content-Type-Options"] == "nosniff" and "sandbox" in h["Content-Security-Policy"]
    assert c.raw("GET", f"/api/chat/tools/file/{meta['id']}")[0] == 404
    assert c.raw("GET", "/api/chat/c5/file/AAAAAAAAAAAAAAAA")[0] == 404
    assert Client(ui).raw("GET", f"/api/chat/c5/file/{meta['id']}")[0] in (401, 403)


# ── 跟 SYNOX 接起來：假的 JobRunner ────────────────────────────────────

class FileRunner(PathRunner):
    """start 時照 env 的 SYNOX_OUT_DIR 寫檔（假裝是工具寫的）。writes＝{檔名: 內容}。"""

    def __init__(self, tmp_path, script=(), writes=None, extra=None):
        super().__init__(tmp_path, script)
        self.writes = writes or {}
        self.extra = extra

    def start(self, name, argv, *, env=None, **kw):
        out = (env or {}).get(outfiles.OUT_ENV) or ""
        if out:
            for fname, data in self.writes.items():
                put(out, fname, data)
            if self.extra:
                self.extra(out)
        return super().start(name, argv, env=env, **kw)


CHART = {"name": "chart", "argv": ["chart", "--code={code}"], "effect": "READ", "summary": "畫圖", "files": True,
         "fields": [{"name": "code", "ask": "代號", "required": True}]}


def _bot(tmp_path, make_bot, script, *, writes=None, extra=None, declare=True, env=None):
    raw = manifest()
    cmd = dict(CHART)
    if not declare:
        cmd.pop("files")
    raw["cli"]["commands"].append(cmd)
    if env:
        raw["cli"]["env"] = env
    folder, _data, _cfg, _ = do_link(tmp_path, tmp_path / "svc", raw=raw)
    bot = make_bot(pack_dirs=(folder,), lock_packs=False)
    runner = FileRunner(tmp_path, script, writes, extra)
    bot.app.jobs = runner
    chan = Chan()
    bot.api.channel_name = "telegram"
    bot.api.send_photo = chan.send_photo
    bot.api.send_document = chan.send_document
    return bot, runner, chan


def test_linked_tool_returns_a_chart_to_the_caller(tmp_path, make_bot):
    data_dir = str(tmp_path / "data")
    result = {"ok": True, "message": "2330 的圖", "files": [{"name": "chart.png", "caption": "2330 日線"}]}
    bot, runner, chan = _bot(tmp_path, make_bot, [([result], 0)], writes={"chart.png": png()})
    bot.say(OWNER_ID, "/ledger_chart 2330")
    bot.app.tasks.wait(5)
    out = runner.started[0]["env"][outfiles.OUT_ENV]
    assert os.path.dirname(out) == outfiles.root(data_dir)
    assert [(g[0], g[1], g[2], g[3], g[4]) for g in chan.got] == [("photo", OWNER_ID, "chart.png", png(), "2330 日線")]
    texts = "\n".join(bot.texts(OWNER_ID))
    assert "2330 的圖" in texts and "chart.png" not in texts and out not in texts        # files 不攤在字裡
    assert os.listdir(outfiles.root(data_dir)) == []                                  # 用完就刪
    logs = all_text(runner.dir) + all_text(os.path.join(data_dir, "job_logs")) if os.path.isdir(
        os.path.join(data_dir, "job_logs")) else ""
    assert "\x89PNG" not in logs


def test_refused_file_is_explained_and_nothing_else_is_sent(tmp_path, make_bot):
    secret = private_file(tmp_path)
    result = {"ok": True, "message": "好了", "files": [secret, "page.html"]}
    bot, runner, chan = _bot(tmp_path, make_bot, [([result], 0)], writes={"page.html": "<script>"})
    bot.say(OWNER_ID, "/ledger_chart 2330")
    bot.app.tasks.wait(5)
    assert chan.got == []
    texts = "\n".join(bot.texts(OWNER_ID))
    assert "沒送" in texts and PRIVATE not in texts
    assert os.listdir(outfiles.root(str(tmp_path / "data"))) == []


def test_undeclared_command_gets_no_out_dir_even_if_cli_env_sets_one(tmp_path, make_bot):
    result = {"ok": True, "message": "好了", "files": ["chart.png"]}
    bot, runner, chan = _bot(tmp_path, make_bot, [([result], 0)], declare=False,
                             env={outfiles.OUT_ENV: str(tmp_path / "private")})
    bot.say(OWNER_ID, "/ledger_chart 2330")
    bot.app.tasks.wait(5)
    assert runner.started[0]["env"][outfiles.OUT_ENV] == ""
    assert chan.got == [] and any("沒有宣告" in t for t in bot.texts(OWNER_ID))


def test_failed_result_sends_no_files_and_cleans_up(tmp_path, make_bot):
    result = {"ok": False, "error": "壞了", "files": ["chart.png"]}
    bot, runner, chan = _bot(tmp_path, make_bot, [([result], 1)], writes={"chart.png": png()})
    bot.say(OWNER_ID, "/ledger_chart 2330")
    bot.app.tasks.wait(5)
    assert chan.got == [] and os.listdir(outfiles.root(str(tmp_path / "data"))) == []


def test_sandbox_grants_only_this_out_dir_for_writing(tmp_path):
    m = types.SimpleNamespace(name="ledger", folder=str(tmp_path / "pack"), cli={"timeout": 60}, kind="cli",
                              capabilities=(), data="none")
    config = types.SimpleNamespace(data_dir=str(tmp_path / "data"), policy={})
    out = os.path.join(str(tmp_path / "data"), "tool_out", "abc")
    grants = sandbox.grants_for(m, config, {"out_dir": out, "user_data_dir": str(tmp_path / "u")})
    assert os.path.normpath(out) in grants.write
    plain = sandbox.grants_for(m, config, {"user_data_dir": str(tmp_path / "u")})
    assert not any("tool_out" in w for w in plain.write)


def test_backup_and_pack_data_skip_the_out_folder():
    from synox import backup
    from synox.datastore import packdata
    assert "tool_out" in backup.SKIP_DIRS and "tool_out" in packdata.RESERVED_DIRS


# ── SDK 與 synox-sdk check ─────────────────────────────────────────────

def test_sdk_out_file_and_envelope(tmp_path, monkeypatch):
    monkeypatch.delenv(author.OUT_ENV, raising=False)
    with pytest.raises(author.ToolError) as e:
        author.out_file("chart.png")
    assert e.value.code == "no_out_dir"
    monkeypatch.setenv(author.OUT_ENV, str(tmp_path))
    path = author.out_file("chart.png")
    assert path == os.path.join(str(tmp_path), "chart.png") and not os.path.exists(path)   # 只算路徑、不寫檔
    for bad in ("../x.png", "a/b.png", "x.exe", ".x.png", "x.svg"):
        with pytest.raises(author.ToolError):
            author.out_file(bad)
    env = author.ok_envelope({"n": 1}, "好了", files=[path, {"name": path, "caption": "說明"}])
    assert env["files"] == ["chart.png", {"name": "chart.png", "caption": "說明"}]       # 結果裡不放本機路徑
    assert "files" not in author.ok_envelope({"n": 1})
    assert set(author.OUT_TYPES) == set(outfiles.TYPES) and author.OUT_ENV == outfiles.OUT_ENV
    assert author.OUT_NAME_MAX == outfiles.NAME_MAX


def test_sdk_tool_files_flag_goes_into_pack_json():
    @author.tool("READ", files=True)
    def chart(code: str):
        """畫圖。"""
        return author.Ok("好了", files=["c.png"])

    @author.tool("READ")
    def plain_one():
        """不回檔。"""
        return "好"
    cmds = {c["name"]: c for c in author.commands_for([chart, plain_one])}
    assert cmds["chart"]["files"] is True and "files" not in cmds["plain_one"]
    env, code = author._call(author.tool_spec(chart), {"code": "1"})
    assert code == 0 and env["files"] == ["c.png"]


def test_check_output_flags_bad_file_entries():
    rep = protocol.check_output(json.dumps({"ok": True, "files": ["chart.png", "../x.png", "a.exe", 3]}), 0)
    assert len([p for p in rep.problems if "files" in p]) == 3
    good = protocol.check_output(json.dumps({"ok": True, "files": ["chart.png"]}), 0)
    assert good.ok and any("\"files\": true" in n for n in good.notes)


def test_check_out_dir_uses_the_same_rules_and_cleans_up(tmp_path):
    out = outfiles.new_dir(str(tmp_path))
    put(out, "chart.png", png())
    put(out, "fake.pdf", "nope")
    rep = protocol.check_output(json.dumps({"ok": True, "files": ["chart.png", "fake.pdf"]}), 0)
    protocol.check_out_dir(rep, out)
    assert any("chart.png" in p for p in rep.passed) and any("fake.pdf" in p for p in rep.problems)
    assert os.listdir(outfiles.root(str(tmp_path))) == []
