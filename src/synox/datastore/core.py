"""
SYNOX 核心自己的持久化資料：登記了哪些檔、各自目前的版本、0→1 的升級步驟（ADR 0044）。

    upgrade_config(config.json 的路徑)        啟動時第一件事（讀設定之前）
    upgrade_data_dir(data/)                   讀完設定、開工具之前
    status(config.json 的路徑, data/)          doctor、設定頁、`python -m synox data status`（只看不改）

已經接上的（其他還沒接上的見 docs/data-migrations.md 的盤點表與 ADR 0044 的採用計畫）：

    config.json            頂層 "schema_version"（新加；0→1 只補版本號）
    data/packs.lock        頂層 "version"（早就有，沿用；0→1 補上 packs 物件；1→2 連接的本機服務的 link.writer，ADR 0067；
                           2→3 link.output_alive「舊程式的輸出當心跳」開關，預設關）
    data/pack_data.json    頂層 "schema_version"（新檔：工具資料的版本登記表，packdata.py）
    data/cards.json        頂層 "schema_version"（新檔：摘要卡放在哪一則訊息，synox/cards.py、ADR 0077）

**改這些檔的格式＝在這裡加一個遷移步驟（current+1、@X.step(舊版)）＋測試**（AGENTS.md）。
寫這些檔的程式一律先過 X.upgrade_data(data)：寫出去的永遠是目前的格式與版本號；檔案比較新就拒絕寫。
"""

from __future__ import annotations

import logging
import os
from typing import List, Optional

from synox.datastore.migrate import JSON, Chain, JsonCodec, Outcome, inspect_file, upgrade_file

CONFIG = Chain("config.json", current=1, title="設定檔 config.json")
LOCK = Chain("packs.lock", current=3, version_key="version", title="工具核准紀錄 packs.lock")
PACK_DATA = Chain("pack_data.json", current=1, title="工具資料版本登記表 pack_data.json")


@CONFIG.step(0)
def _config_0_to_1(cfg: dict) -> dict:
    """1 版＝0 版加上 schema_version；內容不變。"""
    return cfg


@LOCK.step(0)
def _lock_0_to_1(data: dict) -> dict:
    """很早期的 packs.lock 沒有 version；packs 不是物件的當作空的（跟 lock.load 一樣）。"""
    if not isinstance(data.get("packs"), dict):
        data["packs"] = {}
    return data


@LOCK.step(1)
def _lock_1_to_2(data: dict) -> dict:
    """2 版：連接的本機服務（`linked: true`，ADR 0039、0067）的那一筆多 link.binding 與 link.writer。
    舊的那一筆沒有 writer＝關（唯讀）；沒有 binding 就不補（載入時當作 changed，要在這台電腦重新核准一次，
    核准才會記下綁定）。沒有連接的那幾筆一個字都不動。重跑一次結果一樣。"""
    for record in (data.get("packs") or {}).values():
        if not isinstance(record, dict) or record.get("linked") is not True:
            continue
        link = record.get("link")
        if not isinstance(link, dict):
            link = record["link"] = {}
        writer = link.get("writer")
        if not isinstance(writer, dict) or not isinstance(writer.get("on"), bool):
            link["writer"] = {"on": False, "changed_at": "", "changed_by": 0, "via": "migration"}
    return data


@LOCK.step(2)
def _lock_2_to_3(data: dict) -> dict:
    """3 版：連接的本機服務的那一筆多 link.output_alive（「舊程式有在印東西就算活著」，擁有者 2026-12-29 決定、暫定；
    ADR 0067）。舊的那一筆沒有＝關（只看進度事件，跟以前一樣）。沒有連接的那幾筆一個字都不動。重跑一次結果一樣。"""
    for record in (data.get("packs") or {}).values():
        if not isinstance(record, dict) or record.get("linked") is not True:
            continue
        link = record.get("link")
        if not isinstance(link, dict):
            link = record["link"] = {}
        alive = link.get("output_alive")
        if not isinstance(alive, dict) or not isinstance(alive.get("on"), bool):
            link["output_alive"] = {"on": False, "changed_at": "", "changed_by": 0, "via": "migration"}
    return data


@PACK_DATA.step(0)
def _pack_data_0_to_1(data: dict) -> dict:
    if not isinstance(data.get("packs"), dict):
        data["packs"] = {}
    return data


# data/inbox.json（新檔，ADR 0068）：收件夾開給哪些名字（notify/inbox.py）。頂層 "schema_version"；0→1 補上 senders 物件
INBOX = Chain("inbox.json", current=1, title="收件夾開給誰 inbox.json")


@INBOX.step(0)
def _inbox_0_to_1(data: dict) -> dict:
    if not isinstance(data.get("senders"), dict):
        data["senders"] = {}
    return data


# data/cards.json（新檔，ADR 0077）：每張摘要卡現在放在哪一則訊息（synox/cards.py）。只有雜湊過的鍵、通道名、聊天與訊息編號、
# 時間——沒有卡的內容。頂層 "schema_version"；0→1 補上 places 物件
CARDS = Chain("cards.json", current=1, title="摘要卡放在哪一則 cards.json")


@CARDS.step(0)
def _cards_0_to_1(data: dict) -> dict:
    if not isinstance(data.get("places"), dict):
        data["places"] = {}
    return data


# data/selfcheck.json（新檔，ADR 0080）：哪一版看過有效的簽好檔案清單（version、list_sha256）、黃燈說過了沒（told）。
# 頂層 "schema_version"；0→1 只把不是字串的欄位拿掉（讀不懂＝當作沒看過，不會讓沒問題的變紅燈）
SELFCHECK = Chain("selfcheck.json", current=1, title="程式檔自檢紀錄 selfcheck.json")


@SELFCHECK.step(0)
def _selfcheck_0_to_1(data: dict) -> dict:
    for key in ("version", "list_sha256", "told", "at"):
        if key in data and not isinstance(data[key], str):
            del data[key]
    return data


# 每個檔用原本寫它的程式的縮排（config.json：wizard.write_config；packs.lock：SDK 的 jsonstore）
CONFIG_CODEC = JsonCodec(indent=2)
DATA_FILES = (("packs.lock", LOCK, JSON), ("pack_data.json", PACK_DATA, JSON), ("inbox.json", INBOX, JSON),
              ("cards.json", CARDS, JSON),
              ("selfcheck.json", SELFCHECK, JSON))


def upgrade_config(path: str, *, dry_run: bool = False) -> Outcome:
    return upgrade_file(path, CONFIG, CONFIG_CODEC, dry_run=dry_run)


def upgrade_data_dir(data_dir: str, *, dry_run: bool = False) -> List[Outcome]:
    return [upgrade_file(os.path.join(data_dir, name), chain, codec, dry_run=dry_run)
            for name, chain, codec in DATA_FILES]


def status(config_path: Optional[str], data_dir: str) -> List[Outcome]:
    """每一份登記的核心資料：版本、要不要升級（不拿鎖、不寫）。"""
    out = [inspect_file(config_path, CONFIG, CONFIG_CODEC)] if config_path else []
    return out + [inspect_file(os.path.join(data_dir, name), chain, codec) for name, chain, codec in DATA_FILES]


def upgrade_on_start(config_path: str, data_dir_of=None, *, log=logging) -> List[Outcome]:
    """啟動用：config.json 先升（讀設定之前），data_dir_of() 讀完設定拿 data/ 再升其他的。
    回全部結果；呼叫的人看 failed() 決定要不要停。太新的（較新版本寫的）只記 log、照樣開（那份檔不會被寫）。"""
    results = [upgrade_config(config_path)]
    if data_dir_of is not None:
        data_dir = data_dir_of()
        if data_dir:
            results += upgrade_data_dir(data_dir)
    for r in results:
        if r.action == "upgraded":
            log.info("[DATA] %s upgraded %s -> %s (backup %s)", r.kind, r.before, r.after, r.backup)
        elif not r.ok:
            log.warning("[DATA] %s: %s", r.kind, r.message)
    return results


def failed(results: List[Outcome]) -> List[Outcome]:
    """要擋住啟動的：步驟失敗、缺步驟、看不懂（太新的不算：只是不寫它）。"""
    return [r for r in results if r.action == "failed"]
