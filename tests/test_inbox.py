# -*- coding: utf-8 -*-
"""收件夾（notify/inbox.py、ADR 0068）：只收擁有者開的名字、先搬再檢查（連結、硬連結、檔名、大小、太舊）、
格式不對就丟（log 不記內容）、頻率上限、提權時不讀、紙條只進通知清單（不經 Hub.notify、沒有按鈕、不給 AI）、
data/inbox.json 的版本與遷移。全部在暫存資料夾，不開埠、不連網。"""
import json
import logging
import os
import time

import pytest

from synox.datastore import core
from synox.datastore.versioned import TooNewError
from synox.notify import inbox as inboxmod
from synox.sdk import author
from synox.sdk.notes import notify

NAME = "downloader"


def normal():
    return ""


@pytest.fixture
def box(tmp_path):
    posted = []
    data = tmp_path / "data"
    data.mkdir()
    b = inboxmod.Inbox(str(data), lambda text, level, d: posted.append((text, level, d)),
                       root=str(tmp_path / "SYNOX" / "inbox"), probe=normal)
    b.posted = posted
    b.allow(NAME)
    return b


def new_dir(b, name=NAME):
    return os.path.join(b.root, name, "new")


def drop(b, text="下載好了", *, name=NAME, fname=None, extra=None, raw=None):
    fname = fname or f"20260101T000000-{len(os.listdir(new_dir(b, name))):04d}{time.time_ns() % 100000}.json"
    path = os.path.join(new_dir(b, name), fname)
    body = raw if raw is not None else json.dumps({"v": 1, "text": text, "level": "info", **(extra or {})})
    with open(path, "wb") as f:
        f.write(body.encode("utf-8") if isinstance(body, str) else body)
    return path


def test_allow_creates_the_folders_and_settings(box, tmp_path):
    for sub in ("new", "tmp"):
        assert os.path.isdir(os.path.join(box.root, NAME, sub))
    assert os.path.isdir(box.work) and os.path.dirname(box.work) == os.path.dirname(box.root)
    data = json.loads((tmp_path / "data" / "inbox.json").read_text(encoding="utf-8"))
    assert data["schema_version"] == core.INBOX.current and NAME in data["senders"]
    # 權限收緊之後，自己照樣讀寫得了（不會把擁有者鎖在外面）
    probe = os.path.join(box.root, NAME, "new", "probe.txt")
    with open(probe, "w") as f:
        f.write("x")
    os.remove(probe)
    with pytest.raises(ValueError):
        box.allow("Bad Name")


def test_a_note_becomes_a_plain_unverified_notification(box):
    drop(box, "下載好了：lecture-03.mp4", extra={"level": "warn", "buttons": [{"id": "ok"}], "x_more": 1})
    res = box.scan()
    assert res.shown == 1 and not res.dropped
    [(text, level, data)] = box.posted
    assert text.startswith("📮 來源未驗證：自稱是「downloader」\n") and text.endswith("下載好了：lecture-03.mp4")
    assert level == "warn"
    assert data == {"inbox": NAME, "unverified": True}          # 沒有按鈕、沒有別的欄位
    assert os.listdir(new_dir(box)) == [] and os.listdir(box.work) == []


def test_level_warn_is_kept_and_unknown_level_becomes_info(box):
    drop(box, raw=json.dumps({"v": 1, "text": "a", "level": "warn"}))
    drop(box, raw=json.dumps({"v": 1, "text": "b", "level": "alarm"}))
    box.scan()
    assert sorted(level for _t, level, _d in box.posted) == ["info", "warn"]


def test_bad_notes_are_dropped_without_logging_their_content(box, caplog):
    secret_text = "不要出現在 log 裡的內容"
    drop(box, raw="{not json " + secret_text)
    drop(box, raw=json.dumps({"v": 2, "text": secret_text}))
    drop(box, raw=json.dumps({"v": 1, "text": 5}))
    drop(box, raw=json.dumps([secret_text]))
    drop(box, raw="[" * 5000 + "]" * 5000)                      # 太深
    drop(box, raw=b"\xff\xfe" + secret_text.encode("utf-16-le"))
    with caplog.at_level(logging.INFO):
        res = box.scan()
    assert res.shown == 0 and box.posted == []
    assert res.dropped == {"bad_json": 3, "bad_note": 3}
    assert secret_text not in caplog.text and "dropped a note for downloader" in caplog.text
    assert os.listdir(new_dir(box)) == [] and os.listdir(box.work) == []


def test_too_big_bad_name_and_too_old_are_dropped(box):
    drop(box, raw=json.dumps({"v": 1, "text": "x" * (author.NOTE_BYTES_MAX + 10)}))
    drop(box, fname="evil name.json")
    drop(box, fname=".hidden.json")
    old = drop(box, "很久以前")
    past = time.time() - inboxmod.MAX_AGE_S - 60
    os.utime(old, (past, past))
    res = box.scan()
    assert res.dropped == {"too_big": 1, "bad_name": 2, "too_old": 1} and box.posted == []


def test_hardlinked_file_is_refused_and_the_original_is_untouched(box, tmp_path):
    private = tmp_path / "private.json"
    private.write_text(json.dumps({"v": 1, "text": "SYNOX 自己的資料"}), encoding="utf-8")
    try:
        os.link(private, os.path.join(new_dir(box), "20260101T000000-link.json"))
    except (OSError, NotImplementedError):
        pytest.skip("這個檔案系統不能建硬連結")
    res = box.scan()
    assert res.dropped == {"hardlink": 1} and box.posted == []
    assert private.read_text(encoding="utf-8")                  # 原檔還在、沒被改
    assert os.listdir(new_dir(box)) == [] and os.listdir(box.work) == []


def test_symlink_is_refused_and_the_target_is_untouched(box, tmp_path):
    target = tmp_path / "target.json"
    target.write_text(json.dumps({"v": 1, "text": "別處的檔"}), encoding="utf-8")
    try:
        os.symlink(target, os.path.join(new_dir(box), "20260101T000000-sym.json"))
    except (OSError, NotImplementedError):
        pytest.skip("這台不能建符號連結（Windows 要開發人員模式）")
    res = box.scan()
    assert res.dropped == {"not_file": 1} and box.posted == []
    assert target.exists()


def test_junction_is_refused_and_its_target_is_untouched(box, tmp_path):
    if os.name != "nt":
        pytest.skip("junction 只有 Windows")
    import _winapi
    target = tmp_path / "elsewhere"
    target.mkdir()
    (target / "keep.json").write_text(json.dumps({"v": 1, "text": "x"}), encoding="utf-8")
    _winapi.CreateJunction(str(target), os.path.join(new_dir(box), "20260101T000000-dir.json"))
    res = box.scan()
    assert res.dropped == {"not_file": 1}
    assert (target / "keep.json").exists()                      # 沒有跟進去刪
    assert os.listdir(box.work) == []                           # 只拿掉了連結本身


def test_inbox_root_that_is_a_link_is_not_used(tmp_path):
    if os.name != "nt":
        pytest.skip("junction 只有 Windows")
    import _winapi
    real = tmp_path / "real"
    real.mkdir()
    (tmp_path / "SYNOX").mkdir()
    _winapi.CreateJunction(str(real), str(tmp_path / "SYNOX" / "inbox"))
    data = tmp_path / "data"
    data.mkdir()
    (data / "inbox.json").write_text(json.dumps({"schema_version": 1, "senders": {NAME: {}}}), encoding="utf-8")
    b = inboxmod.Inbox(str(data), lambda *a: None, root=str(tmp_path / "SYNOX" / "inbox"), probe=normal)
    assert b.scan().skipped == "unsafe_root"
    assert os.listdir(real) == []
    with pytest.raises(inboxmod.UnsafeFolder):
        b.allow("other")


def test_rate_limit_and_one_summary(box):
    for i in range(6):
        drop(box, f"第 {i} 張")
    res = box.scan()
    assert res.shown == 3 and res.dropped == {"rate": 3}
    assert res.summary() == "顯示 3 則；丟掉 rate 3"
    assert len(box.posted) == 4 and box.posted[-1][2].get("suppressed") is True
    assert "還有 3 張" in box.posted[-1][0]
    drop(box, "再一張")
    res = box.scan()                                            # 同一分鐘：不顯示、也不再多一則摘要
    assert res.shown == 0 and len(box.posted) == 4


def test_global_rate_limit_across_names(tmp_path):
    posted = []
    data = tmp_path / "data"
    data.mkdir()
    b = inboxmod.Inbox(str(data), lambda *a: posted.append(a), root=str(tmp_path / "SYNOX" / "inbox"), probe=normal)
    names = [f"tool{i}" for i in range(5)]
    for n in names:
        b.allow(n)
        for _ in range(3):
            drop(b, name=n)
    res = b.scan()
    assert res.shown == inboxmod.GLOBAL_PER_MIN


def test_names_that_are_not_allowed_are_not_read(box):
    other = os.path.join(box.root, "stranger", "new")
    os.makedirs(other)
    with open(os.path.join(other, "20260101T000000-a.json"), "w", encoding="utf-8") as f:
        json.dump({"v": 1, "text": "hi"}, f)
    box.scan()
    assert box.posted == [] and os.listdir(other) == ["20260101T000000-a.json"]


def test_elevated_synox_does_not_read_or_open_the_inbox(box):
    drop(box, "x")
    box.probe = lambda: "admin"
    res = box.scan()
    assert res.skipped == "elevated:admin" and box.posted == [] and len(os.listdir(new_dir(box))) == 1
    with pytest.raises(PermissionError):
        box.allow("another")
    box.probe = lambda: (_ for _ in ()).throw(RuntimeError("probe failed"))    # 查不出來＝當作提權
    assert box.scan().skipped == "elevated:unknown"


def test_no_names_means_no_folders(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    b = inboxmod.Inbox(str(data), lambda *a: None, root=str(tmp_path / "SYNOX" / "inbox"),
                       probe=lambda: pytest.fail("沒開任何名字就不用查提權"))
    assert b.scan().shown == 0
    assert not (tmp_path / "SYNOX").exists()


def test_deny_stops_and_clears(box):
    drop(box, "x")
    with open(os.path.join(box.root, NAME, "tmp", "half.json"), "w") as f:
        f.write("{")
    assert box.deny(NAME) == 2
    assert not os.path.exists(os.path.join(box.root, NAME))
    assert NAME not in inboxmod.load_senders(box.data_dir)
    assert notify("x", to=NAME, root=box.root) is False   # 寄件的程式看得出來關了


def test_sdk_notify_end_to_end(box):
    assert notify("轉檔完成", to=NAME, root=box.root) is True
    assert box.scan().shown == 1
    assert box.posted[0][0].endswith("轉檔完成")


def test_clean_text_is_plain_and_short():
    text = inboxmod.clean_text("a\x00b\x1b[31mc\u202e\r\nline2\n\n\n\n\nend token=" + "sk-" + "a" * 40 + " " + "x" * 600)
    assert "\x00" not in text and "\x1b" not in text and "\u202e" not in text
    assert "\n\n\n\n" not in text and "a" * 40 not in text
    assert len(text) == author.NOTE_TEXT_MAX


# ── 接上主程式：只進通知清單，不經 Hub.notify（不轉手機）、沒有按鈕 ─────────────────

class FakeStore:
    def __init__(self):
        self.items = []

    def add(self, uid, text, *, kind, level="info", actions=None, data=None):
        self.items.append({"uid": uid, "text": text, "kind": kind, "level": level, "actions": actions, "data": data})
        return {"id": len(self.items)}


class FakeHub:
    def __init__(self):
        self.store = FakeStore()

    def notify(self, *a, **kw):
        raise AssertionError("紙條不能經 Hub.notify（那會轉到 Telegram／Discord）")

    notify_owner = notify


class FakeApp:
    owner_id = 4242

    def __init__(self, hub):
        from synox import notify
        self.extras = {notify.EXTRA: hub}


class Config:
    def __init__(self, data_dir, mode="personal"):
        self.data_dir, self.mode = data_dir, mode


def test_install_posts_only_to_the_owner_list(tmp_path, monkeypatch):
    monkeypatch.setenv("SYNOX_INBOX_DIR", str(tmp_path / "SYNOX" / "inbox"))
    monkeypatch.setattr(inboxmod, "_probe_elevated", normal)
    hub = FakeHub()
    app = FakeApp(hub)
    data = tmp_path / "data"
    data.mkdir()
    b = inboxmod.install(app, Config(str(data)))
    assert app.extras[inboxmod.EXTRA] is b
    b.allow(NAME)
    assert notify("好了", to=NAME) is True
    b.scan()
    [item] = hub.store.items
    assert item["uid"] == 4242 and item["kind"] == "inbox" and item["actions"] == [] and item["data"]["unverified"]
    assert inboxmod.install(FakeApp(FakeHub()), Config(str(data), mode="server")) is None   # 伺服器版不裝


def test_cli_allow_list_deny(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("SYNOX_INBOX_DIR", str(tmp_path / "SYNOX" / "inbox"))
    monkeypatch.setattr(inboxmod, "_probe_elevated", normal)
    data = str(tmp_path / "data")
    assert inboxmod.cli("list", None, data) == 0
    assert "沒有開給任何名字" in capsys.readouterr().out
    assert inboxmod.cli("allow", None, data) == 2
    assert inboxmod.cli("allow", NAME, data) == 0
    assert inboxmod.cli("list", None, data) == 0
    assert NAME in capsys.readouterr().out
    assert inboxmod.cli("deny", NAME, data) == 0
    assert inboxmod.load_senders(data) == {}


# ── data/inbox.json 的版本（ADR 0044）────────────────────────────────────

def test_inbox_settings_chain_and_migration(tmp_path):
    assert core.INBOX.gaps() == []
    old = {"senders": "壞的"}                                      # 0 版（沒有版本號）
    new = core.INBOX.upgrade_data(old)
    assert new == {"schema_version": 1, "senders": {}}
    assert core.INBOX.upgrade_data({"senders": {NAME: {}}})["senders"] == {NAME: {}}
    with pytest.raises(TooNewError):
        core.INBOX.upgrade_data({"schema_version": 99, "senders": {}})
    (tmp_path / "inbox.json").write_text(json.dumps({"senders": {NAME: {"since": "x"}, "Bad": {}}}), encoding="utf-8")
    assert inboxmod.load_senders(str(tmp_path)) == {NAME: {"since": "x"}}
    (tmp_path / "inbox.json").write_text(json.dumps({"schema_version": 99, "senders": {NAME: {}}}), encoding="utf-8")
    assert inboxmod.load_senders(str(tmp_path)) == {}             # 比較新的版本寫的：不讀
    assert "inbox.json" in [name for name, _c, _k in core.DATA_FILES]


# ── 電腦提醒（擁有者 2026-12-29 決定：不轉手機，只在網頁通知中心＋電腦提醒）────────────────

def test_desktop_notice_says_only_who_sent_it(tmp_path):
    from synox.tray import notices
    data = tmp_path / "data"
    data.mkdir()
    desk = []
    b = inboxmod.Inbox(str(data), lambda *a: None, root=str(tmp_path / "SYNOX" / "inbox"), probe=normal,
                       desktop=desk.append)
    b.allow(NAME)
    for i in range(5):
        drop(b, f"秘密內容 {i}")
    b.scan()
    assert desk == [NAME] * inboxmod.RATE_PER_MIN                # 顯示幾張就跳幾次；「還有 N 張略過」那一則不跳
    text = notices.text_for(desk[:1])
    assert text == "有一張來自「downloader」（來源未驗證）的通知" and "秘密" not in text
    assert "秘密" not in notices.text_for(desk) and "3 張" in notices.text_for(desk)


def test_tray_notice_files_round_trip_only_names_and_only_when_the_tray_runs(tmp_path):
    from synox.tray import notices
    data = str(tmp_path / "data")
    os.makedirs(data)
    assert notices.put(data, NAME, tray_running=lambda d: False) is False       # 托盤沒開：不寫（不堆檔）
    assert not os.path.isdir(notices.folder(data))
    assert notices.put(data, "Bad Name", tray_running=lambda d: True) is False  # 名字不合規則
    assert notices.put(data, NAME, tray_running=lambda d: True) is True
    [fname] = os.listdir(notices.folder(data))
    raw = json.loads(open(os.path.join(notices.folder(data), fname), encoding="utf-8").read())
    assert raw == {"v": 1, "from": NAME}                                         # 檔裡只有名字
    assert notices.take(data) == [NAME] and os.listdir(notices.folder(data)) == []
    for _ in range(notices.MAX_FILES + 5):
        notices.put(data, NAME, tray_running=lambda d: True)
    assert len(os.listdir(notices.folder(data))) == notices.MAX_FILES           # 滿了不再寫


def test_tray_drops_old_bad_and_oversized_notice_files(tmp_path):
    from synox.tray import notices
    data = str(tmp_path / "data")
    box = notices.folder(data)
    os.makedirs(box)
    def write(name, body):
        with open(os.path.join(box, name), "w", encoding="utf-8") as f:
            f.write(body)
    write("1-a.json", json.dumps({"v": 1, "from": "Evil Name"}))
    write("2-b.json", json.dumps({"v": 2, "from": NAME}))
    write("3-c.json", "{broken")
    write("4-d.json", json.dumps({"v": 1, "from": NAME, "pad": "x" * 1000}))
    write("5-e.json", json.dumps({"v": 1, "from": NAME}))
    old = os.path.join(box, "6-f.json")
    write("6-f.json", json.dumps({"v": 1, "from": "old"}))
    past = time.time() - notices.MAX_AGE_S - 60
    os.utime(old, (past, past))
    assert notices.take(data) == [NAME] and os.listdir(box) == []


def test_tray_loop_shows_the_notice_text(tmp_path):
    """托盤只跳 text_for 的那一句（tray/app.py 的工作執行緒）；這裡確認那一句不帶內文、不同名字合併。"""
    from synox.tray import notices
    assert notices.text_for([]) == ""
    assert notices.text_for(["a", "b", "a"]) == "有 3 張來自「a」、「b」（來源未驗證）的通知"
    many = notices.text_for(["a", "b", "c", "d"])
    assert many.startswith("有 4 張來自「a」、「b」、「c」等")
