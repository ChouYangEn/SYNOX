"""共用的假東西：整支 SYNOX（測試用的 pack、真的 vault 加密）跑在記憶體裡，不連 Telegram、不連網、不開埠。

SYNOX 出廠不帶工具（2026-11-12，docs/legacy/builtin-packs.md、docs/legacy/connectors.md）。測試期間 `loader.PACK_DIRS`（「SYNOX 自己的 pack 資料夾」）
一律換成 tests/fixtures/packs/（money、notes：下架前內建版本的凍結複本，正本在 SYNOX_Libs；以前還加 connectors/，
那 4 個連同測試搬到 SYNOX_Libs 了）
（_test_pack_dirs，autouse）：make_bot、doctor、/bot_status、web 的 reload 看到的都是這一份，不讀 repo 的 packs/
（那裡是使用者裝工具的地方，開發機上可能有東西）。提醒（/remind_*）是系統指令，不在這裡（QL5）。伺服器版的 make_bot 先把這兩個鎖成 trust=core
（以前它們是「出廠＝core」；現在要經安裝流程，見 trust_core）。要測「空的 host」就給 pack_dirs=() 或換 PACK_DIRS。

沒有 packs.lock 那一筆的 pack 不載入（ADR 0028 §4：狀態 unapproved）。所以 make_bot 在 build 之前把要掃的資料夾裡
還沒鎖的 pack 全部鎖起來（lock_all：trust 預設 third-party＝擁有者「裝過」）；伺服器版先跑 trust_core，fixture 的 money／notes
是 core。測「沒有經過安裝頁」的給 make_bot(..., lock_packs=False)。自己叫 build 的測試用 lock_all(data_dir, dirs)；
build 之後才放進去、要 reload 載入的 pack 也要先 lock_all（或 lock.approve）。"""

import os

import pytest

from isdtelekit.testing import OWNER_ID, BotHarness, FakeChannel

from synox.app import build
from synox.config import SynoxConfig
from synox.llm.fake import FakeAdapter
from synox.vault import Vault

OTHER_ID = 555
FIXTURE_PACKS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "packs")
DEFAULT_PACK_DIRS = (FIXTURE_PACKS,)
FIXTURE_NAMES = ("money", "notes")


class SynoxBot(BotHarness):
    """BotHarness ＋ 等 AI 那一輪（app.tasks）做完。"""

    def talk(self, user_id, text, **kw):
        route = self.say(user_id, text, **kw)
        assert self.app.tasks.wait(10), "AI turn did not finish"
        return route

    def press_and_wait(self, user_id, data, **kw):
        route = self.press(user_id, data, **kw)
        self.app.tasks.wait(10)
        return route


@pytest.fixture
def make_bot(tmp_path):
    def factory(script=None, *, adapter=None, llm=None, raw=None, supports_tools=True, pack_dirs=None,
                lock_packs=True):
        data = tmp_path / "data"
        raw = dict(raw or {})
        # 穩定開頭（agent.stable_prefix，docs/adr/0063；產品預設開）：這裡預設關，讓既有測試照舊檢查「系統提示尾端是第 7 層、
        # 使用者那一則就是原話」。開著的版面與它跟記憶、插話、看圖、soul、context 預算的配合在 tests/test_stable_prefix.py；
        # 要開就在 raw 的 agent 寫 "stable_prefix": true。
        agent_block = dict(raw.get("agent") or {})
        agent_block.setdefault("stable_prefix", False)
        raw["agent"] = agent_block
        cfg = {"owner_id": OWNER_ID, "data_dir": str(data), "vault": {"mode": "file"},
               "llm": llm or {"kind": "fake"}, **raw}
        config = SynoxConfig.from_dict(cfg, require_token=False, root=str(tmp_path))
        api = FakeChannel()
        vault = Vault(b"k" * 32, str(data))
        if adapter is None and (llm or {}).get("kind") != "none":
            adapter = FakeAdapter(script, supports_tools=supports_tools)
        if config.mode == "server":            # 以前「出廠＝core」；現在當作擁有者安裝時選了 core
            trust_core(data, *(os.path.join(FIXTURE_PACKS, n) for n in FIXTURE_NAMES))
        if lock_packs:                         # 沒鎖的不載入：測試裡手放的 pack 當作擁有者經安裝頁裝過
            lock_all(data, pack_dirs if pack_dirs is not None else config.pack_dirs())
        kw = {"pack_dirs": pack_dirs} if pack_dirs is not None else {}
        app = build(config, home=api, adapter=adapter, vault=vault, **kw)
        return SynoxBot(app, api)
    return factory


@pytest.fixture(autouse=True)
def _no_real_hub_dir(monkeypatch, tmp_path_factory):
    """外部入口（ADR 0071）的收發資料夾一律在暫存資料夾（不碰這台的 %LOCALAPPDATA%）。"""
    monkeypatch.setenv("SYNOX_HUB_DIR", str(tmp_path_factory.mktemp("hubspool")))


@pytest.fixture(autouse=True)
def _test_pack_dirs(monkeypatch):
    from synox.packs import loader
    monkeypatch.setattr(loader, "PACK_DIRS", DEFAULT_PACK_DIRS)


@pytest.fixture(autouse=True)
def _clean_process_book():
    """synox/procs.py 的帳本與「要重開才放得掉」是整個程序共用的：每個測試從空的開始、結束時清掉（docs/adr/0064）。"""
    from synox import procs
    from synox.packs import admin
    procs.clear_restart()
    admin._LEFT_IN_MEMORY.clear()
    yield
    procs.clear_restart()
    admin._LEFT_IN_MEMORY.clear()
    with procs._LOCK:
        procs._LIVE.clear()


@pytest.fixture(autouse=True)
def _no_real_pip(monkeypatch):
    """`synox run` 開頭的套件補裝（update/deps.py，ADR 0047）在測試裡只看不裝：在開發機的主 checkout 跑測試時，
    Python 剛好就是 repo 的 .venv，不關掉就會真的叫 pip。要測補裝的測試自己傳 environ／run。"""
    monkeypatch.setenv("SYNOX_DEPS_SYNC", "off")


@pytest.fixture(autouse=True)
def _no_real_startup_folder(monkeypatch, tmp_path_factory):
    """Windows「啟動」資料夾（wizard.shortcuts.startup_dir）在測試裡換成暫存資料夾：`app.start()` 的 on_start 會照設定放上
    提醒哨兵的啟動檔（notify/deskapp.py），不換的話在 Windows 開發機上跑測試，會在使用者真的「啟動」資料夾留下一支指向
    測試用 config.json 的 SYNOX-remind-sentinel.cmd（還會蓋掉真的那一支）。要測啟動資料夾的測試自己傳 folder。"""
    from synox.wizard import shortcuts
    made = []

    def folder() -> str:
        if not made:
            made.append(str(tmp_path_factory.mktemp("startup")))
        return made[0]

    monkeypatch.setattr(shortcuts, "startup_dir", folder)


class FakeScheduler:
    """假的工作排程器（autostart.Scheduler）：工作只存在這個物件裡。refuse＝建立／執行一律拒絕（autouse 的預設）。"""

    def __init__(self, tasks=None, refuse=False):
        self.tasks = dict(tasks or {})
        self.refuse = refuse
        self.calls = []

    def _guard(self, what):
        self.calls.append(what)
        if self.refuse:
            raise AssertionError(f"tests must not {what} a real scheduled task (pass a FakeScheduler)")

    def create(self, name, xml_text):
        self._guard("create")
        self.tasks[name] = xml_text

    def delete(self, name):
        self._guard("delete")
        self.tasks.pop(name, None)

    def query_xml(self, name):
        self.calls.append("query")
        return self.tasks.get(name)

    def names(self):
        self.calls.append("names")
        return list(self.tasks)

    def run(self, name):
        self._guard("run")
        self.calls.append("run:" + name)


@pytest.fixture(autouse=True)
def _no_real_task_scheduler(monkeypatch):
    """Windows 工作排程器（synox/autostart.default_scheduler → schtasks.exe）在測試裡換成空的假排程器：
    doctor、install-here、autostart status 讀得到「沒有工作」，任何建立／刪除／執行都會讓測試失敗（ADR 0070）。
    要測建立的測試自己傳 FakeScheduler。"""
    from synox import autostart
    monkeypatch.setattr(autostart, "default_scheduler", lambda: FakeScheduler(refuse=True))


class FakeServiceControl:
    """假的 Windows 服務管理員（service.ServiceControl）：服務只存在這個物件裡。refuse＝啟動／停止一律讓測試失敗。"""

    def __init__(self, services=None, refuse=False):
        self.services = dict(services or {})
        self.refuse = refuse
        self.calls = []

    def query(self, name):
        self.calls.append("query")
        return self.services.get(name)

    def start(self, name):
        if self.refuse:
            raise AssertionError("tests must not start a real Windows service (pass a FakeServiceControl)")
        self.calls.append("start:" + name)
        if name in self.services:
            self.services[name] = "running"

    def stop(self, name):
        if self.refuse:
            raise AssertionError("tests must not stop a real Windows service (pass a FakeServiceControl)")
        self.calls.append("stop:" + name)
        if name in self.services:
            self.services[name] = "stopped"


@pytest.fixture(autouse=True)
def _no_real_windows_service(monkeypatch):
    """Windows 服務管理員（synox/service.default_control → sc.exe）與提權（default_elevate → UAC）在測試裡換成假的：
    查詢讀得到「沒有服務」，任何啟動／停止／提權都讓測試失敗（ADR 0073）。要測的測試自己傳 FakeServiceControl／elevate。"""
    from synox import service

    def no_uac(*_a, **_k):
        raise AssertionError("tests must not elevate (UAC); pass elevate=")
    monkeypatch.setattr(service, "default_control", lambda: FakeServiceControl(refuse=True))
    monkeypatch.setattr(service, "default_elevate", no_uac)
    monkeypatch.setattr(service, "_runas", no_uac)


@pytest.fixture(autouse=True)
def _fresh_budget_notes():
    """context 預算提醒的「12 小時內不重複」記在模組裡（agent/loop.py）：每個測試從空的開始。"""
    from synox.agent import loop
    loop._NOTE_SEEN.clear()
    yield
    loop._NOTE_SEEN.clear()


@pytest.fixture
def no_sockets(monkeypatch):
    """新的測試檔一律用（pytestmark = pytest.mark.usefixtures("no_sockets")）：測試不准開埠。"""
    import socket

    def refuse(*_a, **_k):
        raise AssertionError("測試不准開埠")
    monkeypatch.setattr(socket.socket, "bind", refuse)
    monkeypatch.setattr(socket.socket, "listen", refuse)


@pytest.fixture
def no_subprocess(monkeypatch):
    """手機入口的測試一律用（ADR 0026）：subprocess.Popen 一叫就失敗（通道程式永遠不在這台開發機跑）。"""
    import subprocess

    def refuse(*_a, **_k):
        raise AssertionError("測試不准開子程序")
    monkeypatch.setattr(subprocess, "Popen", refuse)


APP_PACKS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "app_pack")


@pytest.fixture
def counter(make_bot, tmp_path):
    """有工具服務 fixture（counter）的 bot＋它的管理員（假 listener：不開埠）。counter(raw=…, script=…)。
    伺服器版先把 counter 鎖成 core（跟其他 fixture 一樣，不然第三方 python pack 只給擁有者）。"""
    def factory(script=None, **kw):
        if (kw.get("raw") or {}).get("mode") == "server":
            trust_core(tmp_path / "data", os.path.join(APP_PACKS, "counter"))
        bot = make_bot(script, pack_dirs=(FIXTURE_PACKS, APP_PACKS), **kw)
        from synox.web import apps
        from synox.web.apps.testing import FakeListen
        manager = apps.of(bot.app)
        manager.listen = FakeListen()
        return bot, manager
    return factory


@pytest.fixture
def owner():
    return OWNER_ID


def trust_core(data_dir, *folders):
    """把 tmp 裡手放的 pack 鎖成 trust=core（擁有者安裝時選「核心」）：伺服器版沒鎖的 python pack＝third-party、
    只給擁有者（PERM-8），測成員可見性的測試要先這樣核准。"""
    from synox.packs import lock
    from synox.packs.manifest import read
    for folder in folders:
        lock.approve(str(data_dir), read(folder), None, OWNER_ID, via="test", trust="core")


def lock_all(data_dir, dirs):
    """dirs 裡每個還沒有 packs.lock 那一筆的 pack 都鎖起來（trust 預設 third-party；已經有鎖的不動）。
    pack.json 壞掉的略過（讓 loader 照樣報 invalid）。回鎖了哪些名字。"""
    from synox.packs import loader, lock
    from synox.packs.manifest import ManifestError, read
    done = []
    for folder in loader.discover(tuple(dirs)):
        try:
            m = read(folder)
        except ManifestError:
            continue
        if lock.entry(str(data_dir), m.name) is None:
            lock.approve(str(data_dir), m, None, OWNER_ID, via="test", folder=folder)
            done.append(m.name)
    return done


def enc_files(bot):
    return sorted(f for f in os.listdir(bot.app.config.data_dir) if f.endswith(".json.enc"))
