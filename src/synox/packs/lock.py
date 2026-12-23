"""
安全管線第 3 關：完整性鎖定（架構 v1 §4；跟 前身專案 14e「審查釘住 commit」同一個想法）。

`data/packs.lock`（JSON，SYNOX 的資料夾 data/ 裡）：

    {"version": 1, "packs": {
       "hello": {"name": "hello", "version": "0.1.0",
                 "files": {"pack.json": "<sha256>", "pack.py": "<sha256>", …},
                 "scan": {"files": 3, "findings": 0, "required": [], "declared": []},
                 "approved_by": 123456789, "via": "web", "approved_at": "2026-11-10T21:00:00"}}}

- 誰寫：Web UI 設定頁按「確認安裝」（stage → 第 1 關 → 第 2 關 → 給人看報告 → 確認 → 第 3 關 → 裝）、
  `python -m synox install <檔> --yes`、工程師的 `python -m synox packs lock --approve <name>`。
- 載入時（loader.load_all）：有鎖的 pack 每個檔重算 sha256；**不符＝不載入**（報告裡是 tampered），
  用 app.home 通知擁有者一次（同樣的竄改只通知一次，記在 data/packs_tamper_notified.json）；doctor 也列出來。
- 載入之後（審查 B #D）：有鎖的 cli pack 每次叫子程序前、mcp stdio 每次開子程序前再對一次（LiveCheck：
  先比 stat，不一樣才算雜湊；每 FULL_EVERY 秒全部重算），不符＝不執行、通知擁有者。
- 沒有鎖的 pack（手放進 packs/、packs.dirs 指過去的；ADR 0028 §4）**不載入**：狀態 unapproved、報告與 doctor 說「沒有經過安裝頁」；
  要用它就從設定頁「送去安裝頁檢查」（packs/adopt.py），工程師可以 `python -m synox packs lock --approve <name>`（跑 1、2 關、印報告再鎖）。
  BUNDLED 是空的，所以沒有任何名字能不經安裝頁載入。
- 雜湊涵蓋 pack 資料夾裡的**每一個檔**（P7：含 __pycache__、node_modules、執行檔；`"hash_scope": "all"`）。
  P7 以前寫的鎖沒有 hash_scope：照當時的算法（跳過 __pycache__）對檔，不會因為升級 SYNOX 就全部變成被改過。
  SYNOX 開 cli／mcp 子程序時一律 PYTHONDONTWRITEBYTECODE=1，自己不會在 pack 資料夾裡產生 __pycache__。
  pack 資料夾**外**的程式（cli.argv 的 npx、git、絕對路徑、{python} -m 外部模組）不進雜湊：鎖裡的 t2.external
  記解析後的路徑，報告標「未鎖定執行環境」。
- T2（P7，packs/tier.py）：`"tier": "T0|T1|T2"`；T2 另外有 `"t2": {"opaque", "external", "packages", "runs"}`、
  `"trusted_publisher"`（安裝者明確輸入的 pack.json publisher）、`"trusted_at"`。
- trust（PERM-2）：`"trust": "core"｜"third-party"`，擁有者在安裝報告上選（預設 third-party），跟著每一筆鎖；
  也記當時的 `surfaces`／`data`。**舊的鎖沒有 trust**＝當作 third-party（`trust_of`）；沒有鎖＝None（出廠、手放的，由呼叫的人決定）。
- runtime（S2，容器）：`"runtime": {"mode": "container"|"host", "image", "digest", "dockerfile_sha256", "base", "network",
  "chosen_by", "chosen_at"}`，跟 trust 並列，擁有者在安裝報告上選（pack.json 有 runtime.container 時預設 container）；
  `packs runtime <name> container|host` 只改這一塊。沒寫＝host（sandbox.runtime_mode）。
- signature（ADR 0028 §3）：`"signature": {"status": "official"|"author", "key_id", "public_key"}` 或 `{"status": "none"}`，
  安裝時驗出來的簽章（packs/signing.py）。之後不重驗簽章，靠上面的逐檔雜湊守著（pack.sig.json 本身也在 files 裡）。
  讀的人一律用 signature_of(record)（ADR 0028 以前的鎖沒寫＝none）。
- linked／link（ADR 0039、0067：「連接的本機服務」，packs/link.py）：`"linked": true`、
  `"link": {"source", "root", "linked_at", "linked_by", "via", "binding": {…}, "writer": {"on", "changed_at", "changed_by", "via"}}`。
  連接的那一筆 files 多一個不是檔名的記號 LINK_MARKER（舊版 SYNOX 不認得「連接」：對檔時一定少一個檔＝當作被改過、不載入，
  不會繞過寫入權）；讀 files 一律經 files_of()。連接的被改過回 CHANGED（不是 TAMPERED）。2 版（ADR 0044）多這兩欄。
- accepted_warnings（ADR 0041）：`["vendor_no_security_guarantee", …]`，擁有者安裝／核准／升級時明確確認過的標記警告 code
  （packs/packwarn.py）。pack.json 有警告、鎖裡沒確認＝不載入（loader 的 unaccepted）。沒有警告的 pack 不寫這一欄。
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from typing import Dict, List, Optional, Tuple

from isdtelekit.core import jsonstore

from synox.packs.scan import pack_files

LOCK_FILE = "packs.lock"
NOTIFIED_FILE = "packs_tamper_notified.json"
_LOCK = threading.Lock()

LOCKED, UNLOCKED, TAMPERED = "locked", "unlocked", "tampered"
CHANGED = "changed"              # 連接的本機服務（ADR 0039 §3）：宣告資料夾或綁定跟核准時不一樣
# 連接的那一筆 files 裡的記號（不是檔名：Windows 的檔名不能有 < >）。舊版 SYNOX 對檔時一定「少了」它＝不載入
LINK_MARKER = "<linked>"
LINK_MARKER_VALUE = "linked-service: needs a SYNOX that understands ADR 0067"
CORE, THIRD_PARTY = "core", "third-party"
TRUSTS = (CORE, THIRD_PARTY)
DEFAULT_TRUST = THIRD_PARTY


def check_trust(trust) -> str:
    """None／"" → 預設 third-party；core｜third-party 原樣；其他丟 ValueError。"""
    if trust in (None, ""):
        return DEFAULT_TRUST
    if trust not in TRUSTS:
        raise ValueError(f"trust 只能是 {'、'.join(TRUSTS)}（現在是 {trust!r}）")
    return trust


def trust_of(data_dir: str, name: str) -> "Optional[str]":
    """packs.lock 記的 trust；舊的鎖沒寫＝third-party；沒有鎖＝None。"""
    found = entry(data_dir, name)
    if found is None:
        return None
    value = found.get("trust")
    return value if value in TRUSTS else DEFAULT_TRUST


def lock_path(data_dir: str) -> str:
    return os.path.join(data_dir, LOCK_FILE)


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


HASH_SCOPE_ALL = "all"


def hash_files(folder: str, include_cache: bool = True) -> Dict[str, str]:
    """pack 資料夾 → {相對路徑: sha256}：**每一個檔**（含 __pycache__、node_modules、執行檔；P7）。
    include_cache=False 是舊的算法（跳過 __pycache__），只給 P7 以前寫的鎖對檔用（hashes_for）。"""
    return {rel: sha256_file(os.path.join(folder, *rel.split("/")))
            for rel in pack_files(folder, include_cache=include_cache)}


def hashes_for(record: Optional[dict], folder: str) -> Dict[str, str]:
    """照這一筆鎖當時的算法重算：hash_scope=all（P7 之後）＝每個檔；舊的鎖＝跳過 __pycache__。"""
    scope_all = isinstance(record, dict) and record.get("hash_scope") == HASH_SCOPE_ALL
    return hash_files(folder, include_cache=scope_all)


def is_linked(record: Optional[dict]) -> bool:
    """這一筆鎖是「連接的本機服務」（ADR 0039、0067）。"""
    return isinstance(record, dict) and record.get("linked") is True and isinstance(record.get("link"), dict)


def files_of(record: Optional[dict]) -> Dict[str, str]:
    """這一筆鎖記的 {檔: sha256}（拿掉連接的記號）。沒有鎖＝{}。"""
    files = record.get("files") if isinstance(record, dict) else None
    if not isinstance(files, dict):
        return {}
    return {k: v for k, v in files.items() if k != LINK_MARKER}


def load(data_dir: str) -> dict:
    """讀 packs.lock。沒有版本號的舊檔在記憶體裡當 1 版（0→1 只是補上欄位，synox/datastore/core.py）；
    比這支程式新的版本照樣讀（盡量），但 _save 會拒絕寫回（ADR 0044：不服務降級，不拿舊格式蓋掉新資料）。"""
    data = jsonstore.load_json(lock_path(data_dir), {}) or {}
    if not isinstance(data, dict):
        data = {}
    data.setdefault("version", 1)
    if not isinstance(data.get("packs"), dict):
        data["packs"] = {}
    return data


def _save(data_dir: str, data: dict) -> None:
    """寫 packs.lock：一律是目前的格式與版本號（synox/datastore/core.py 的 LOCK）；檔案是較新版本寫的 → 丟 TooNewError、不寫。"""
    from synox.datastore import core as data_core
    jsonstore.save_json(lock_path(data_dir), data_core.LOCK.upgrade_data(data, LOCK_FILE))


def entry(data_dir: str, name: str) -> Optional[dict]:
    found = load(data_dir)["packs"].get(name)
    return found if isinstance(found, dict) else None


RUNTIME_MODES = ("container", "host")


def runtime_record(manifest, mode: str, chosen_by, *, now: Optional[float] = None,
                   folder: Optional[str] = None) -> dict:
    """packs.lock 的 runtime 區塊（S2）：擁有者選的 mode（container｜host）＋當時 pack.json 宣告的容器
    （image、digest、dockerfile 的 sha256、base、network）＋誰、何時選的。沒有 runtime.container 一律 host。
    folder：pack 現在的資料夾（安裝時從暫存搬進 packs/ 之後，manifest.folder 還是暫存的路徑）。"""
    from synox.packs import container as pack_container
    if mode not in RUNTIME_MODES:
        raise ValueError(f"runtime 只能是 {'、'.join(RUNTIME_MODES)}（現在是 {mode!r}）")
    if folder and folder != getattr(manifest, "folder", folder):
        import dataclasses
        manifest = dataclasses.replace(manifest, folder=folder)
    info = pack_container.summary(manifest)
    if not info:
        mode = "host"
    record = {"mode": mode, "chosen_by": chosen_by, "chosen_at": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(now))}
    if info:
        image = info.get("image") or ""
        record.update(image=info.get("run_image", ""), digest=image.rsplit("@", 1)[-1] if "@" in image else "",
                      dockerfile_sha256=info.get("dockerfile_sha256", ""), base=info.get("base", ""),
                      network=bool(info.get("network")))
    return record


def runtime_mode(data_dir: str, name: str) -> Optional[str]:
    """鎖裡記的 runtime.mode；沒有鎖或沒寫回 None。"""
    found = entry(data_dir, name) or {}
    rt = found.get("runtime")
    return rt.get("mode") if isinstance(rt, dict) and rt.get("mode") in RUNTIME_MODES else None


def set_runtime(data_dir: str, manifest, mode: str, chosen_by, now: Optional[float] = None) -> dict:
    """`python -m synox packs runtime <name> container|host`：只改這一筆鎖的 runtime（檔案雜湊、trust 都不動）。
    沒有鎖丟 KeyError（先 packs lock --approve）。"""
    record = runtime_record(manifest, mode, chosen_by, now=now)
    with _LOCK:
        data = load(data_dir)
        found = data["packs"].get(manifest.name)
        if not isinstance(found, dict):
            raise KeyError(manifest.name)
        found["runtime"] = record
        _save(data_dir, data)
    return record


def approve(data_dir: str, manifest, report, approved_by, *, via: str, hashes: Optional[Dict[str, str]] = None,
            folder: Optional[str] = None, now: Optional[float] = None, trust: Optional[str] = None,
            tier_fields: Optional[dict] = None, runtime: Optional[str] = None,
            signature: Optional[dict] = None, accepted_warnings: Optional[List[str]] = None,
            link: Optional[dict] = None) -> dict:
    """寫（或換掉）這個 pack 的鎖。hashes 沒給就現算 folder（預設 manifest.folder）；一律是每個檔（hash_scope=all）。
    signature：安裝時驗出來的簽章（ADR 0028 §3：{"status", "key_id", "public_key"}；none 只有 status）；
    沒給＝{"status": "none"}。
    trust：core｜third-party（沒給＝third-party；不認得丟 ValueError）。
    tier_fields：tier.lock_fields 的結果（tier、t2、trusted_publisher、trusted_at）；沒給＝照檔案現算 tier（不寫確認）。
    runtime：container｜host（S2；擁有者在安裝報告上選的）；沒給＝不寫（舊的寫法；sandbox 當作 host）。
    accepted_warnings：擁有者確認過的標記警告 code（ADR 0041，packs/packwarn.py）；沒給（None）＝不寫（沒有警告的 pack 跟以前一樣）。
    link：連接的本機服務（packs/link.py 給；ADR 0039、0067）：寫 linked＋link，files 多 LINK_MARKER。"""
    trust = check_trust(trust)
    runtime_block = (runtime_record(manifest, runtime, approved_by, now=now, folder=folder)
                     if runtime is not None else None)
    hashes = dict(hashes) if hashes is not None else hash_files(folder or manifest.folder)
    if tier_fields is None:
        from synox.packs import tier as pack_tier
        tier_fields = pack_tier.lock_fields(pack_tier.assess(manifest, report), None)
    record = {"name": manifest.name, "version": manifest.version, "kind": manifest.kind,
              "publisher": getattr(manifest, "publisher", ""), "files": hashes, "hash_scope": HASH_SCOPE_ALL,
              "scan": report.summary(manifest) if report is not None else {},
              "trust": trust, "surfaces": list(getattr(manifest, "surfaces", ["dm"])),
              "data": getattr(manifest, "data", "none"),
              "approved_by": approved_by, "via": via,
              "approved_at": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(now)), **tier_fields,
              "signature": signature_of({"signature": signature})}
    if runtime_block is not None:
        record["runtime"] = runtime_block
    if accepted_warnings:
        record["accepted_warnings"] = [str(c) for c in accepted_warnings]
    if link is not None:
        record["linked"] = True
        record["link"] = dict(link)
        record["files"] = {**hashes, LINK_MARKER: LINK_MARKER_VALUE}
    with _LOCK:
        data = load(data_dir)
        data["packs"][manifest.name] = record
        _save(data_dir, data)
    return record


SIGNED_STATUSES = ("official", "author")


def signature_of(record: Optional[dict]) -> dict:
    """這一筆鎖記的簽章（ADR 0028 §3）：{"status": "official"|"author", "key_id", "public_key"} 或 {"status": "none"}。
    沒寫（ADR 0028 以前的鎖）、寫壞了＝{"status": "none"}。工具頁、設定頁、doctor、packs status 都從這裡拿標章。"""
    sig = record.get("signature") if isinstance(record, dict) else None
    if isinstance(sig, dict) and sig.get("status") in SIGNED_STATUSES:
        return {"status": sig["status"], "key_id": str(sig.get("key_id") or ""),
                "public_key": str(sig.get("public_key") or "")}
    return {"status": "none"}


def restore(data_dir: str, name: str, record: dict) -> None:
    """`packs rollback`：把搬走時留下的那一筆鎖原樣放回（呼叫的人先確認過檔案對得上）。"""
    with _LOCK:
        data = load(data_dir)
        data["packs"][name] = dict(record)
        _save(data_dir, data)


def remove(data_dir: str, name: str) -> bool:
    with _LOCK:
        data = load(data_dir)
        if data["packs"].pop(name, None) is None:
            return False
        _save(data_dir, data)
        return True


def diff(expected: Dict[str, str], actual: Dict[str, str]) -> List[str]:
    """兩份 {檔: sha256} 差在哪：['改了 pack.py', '多了 x.py', '少了 SKILL.md']。"""
    out = [f"改了 {f}" for f in sorted(expected) if f in actual and actual[f] != expected[f]]
    out += [f"多了 {f}" for f in sorted(actual) if f not in expected]
    out += [f"少了 {f}" for f in sorted(expected) if f not in actual]
    return out


def verify(data_dir: str, name: str, folder: str) -> Tuple[str, List[str]]:
    """(locked｜unlocked｜tampered｜changed, 差異清單)。連接的本機服務被改過＝changed（ADR 0039 §3）。"""
    found = entry(data_dir, name)
    if found is None:
        return UNLOCKED, []
    bad = CHANGED if is_linked(found) else TAMPERED
    try:
        actual = hashes_for(found, folder)
    except OSError as e:
        return bad, [f"讀不了：{e}"]
    changes = diff(files_of(found), actual)
    return (bad, changes) if changes else (LOCKED, [])


class LiveCheck:
    """載入之後、每次叫 cli（或啟動 mcp stdio 子程序）之前再對一次鎖（審查 B #D：之前只在 load_all 驗一次，
    載入後到下次 reload 之間 pack 裡的 ./script.py 被換掉不會發現）。

    便宜的做法：列一次資料夾（os.scandir，Windows 上大小與修改時間跟著目錄列表回來），每個檔比 (修改時間, 大小, inode)；
    跟上次驗過的一樣就不算雜湊，不一樣才重算 sha256 跟鎖比。第一次呼叫每個檔都算一次（載入時那次不算數：檔案可能在那之後就換了）。
    每 FULL_EVERY 秒不管 stat 一不一樣全部重算一次（刻意把修改時間改回去的也抓得到）。
    changes() → ["改了 x.py", "多了 y.py", "少了 z.py"]；空＝對得上。"""

    FULL_EVERY = 600.0

    def __init__(self, folder: str, expected: Dict[str, str], *, include_cache: bool = True, clock=None):
        self.folder = folder
        self.expected = dict(expected)
        self.include_cache = include_cache
        self._clock = clock or time.monotonic
        self._ok: Dict[str, tuple] = {}          # 驗過、跟鎖一樣的檔 → 當時的 stat
        self._last_full = None
        self._lock = threading.Lock()

    @staticmethod
    def _sig(st) -> tuple:
        # Windows 的 DirEntry.stat() 沒有 inode（0），兩邊都不比；其他系統比 inode（換成新檔就不一樣）
        return (st.st_mtime_ns, st.st_size, 0 if os.name == "nt" else getattr(st, "st_ino", 0))

    def _listing(self) -> Dict[str, tuple]:
        out: Dict[str, tuple] = {}
        stack = [("", self.folder)]
        while stack:
            prefix, path = stack.pop()
            with os.scandir(path) as it:
                for entry in it:
                    rel = prefix + entry.name
                    if entry.is_dir(follow_symlinks=False):
                        if self.include_cache or entry.name != "__pycache__":
                            stack.append((rel + "/", entry.path))
                    elif entry.is_symlink() and entry.is_dir():
                        continue                         # 連到資料夾的捷徑：os.walk（pack_files）也不進去
                    else:
                        out[rel] = self._sig(entry.stat())
        return out

    def changes(self) -> List[str]:
        with self._lock:
            now = self._clock()
            if self._last_full is None or now - self._last_full >= self.FULL_EVERY:
                self._ok.clear()
                self._last_full = now
            try:
                listing = self._listing()
            except OSError as e:
                return [f"讀不了 pack 資料夾：{e}"]
            out: List[str] = []
            for rel in sorted(self.expected):
                sig = listing.get(rel)
                if sig is None:
                    out.append(f"少了 {rel}")
                    continue
                if self._ok.get(rel) == sig:
                    continue
                path = os.path.join(self.folder, *rel.split("/"))
                try:
                    digest = sha256_file(path)
                    after = self._sig(os.stat(path))
                except OSError:
                    out.append(f"讀不了 {rel}")
                    continue
                if digest != self.expected[rel]:
                    out.append(f"改了 {rel}")
                    self._ok.pop(rel, None)
                elif after == sig:                   # 算雜湊的時候沒有被改：記住這個 stat
                    self._ok[rel] = sig
            out += [f"多了 {rel}" for rel in sorted(listing) if rel not in self.expected]
            return out


def live_check(record: Optional[dict], folder: str, clock=None) -> Optional[LiveCheck]:
    """有鎖的 pack → LiveCheck（照這一筆鎖當時的算法：hash_scope=all 含 __pycache__）；沒鎖回 None。"""
    if not isinstance(record, dict) or not isinstance(record.get("files"), dict):
        return None
    return LiveCheck(folder, files_of(record), include_cache=record.get("hash_scope") == HASH_SCOPE_ALL, clock=clock)


def check_integrity(manifest, hashes: Dict[str, str]) -> List[str]:
    """pack.json 的 integrity.sha256（作者打包時算的）跟實際的檔案比。沒寫 integrity 回 []。"""
    declared = getattr(manifest, "integrity", {}) or {}
    if not declared:
        return []
    # __pycache__ 不是作者打包的東西（synox-sdk zip 不放、安裝不解出來）：不跟 integrity 比；packs.lock 照樣鎖它
    # pack.sig.json 是 zip 之後才 sign 加進去的（ADR 0028 §1）：不在 integrity 裡；packs.lock 照樣鎖它
    skip = ("pack.json", "pack.sig.json")
    actual = {k: v for k, v in hashes.items() if k not in skip and "__pycache__" not in k.split("/")[:-1]}
    declared = {k: v for k, v in declared.items() if k != "pack.sig.json"}
    problems = [f"integrity：{c}" for c in diff(declared, actual)]
    return problems


def fingerprint(changes: List[str], actual: Optional[Dict[str, str]] = None) -> str:
    blob = json.dumps({"changes": changes, "files": actual or {}}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def first_notice(data_dir: str, name: str, fp: str) -> bool:
    """同一個 pack、同一種竄改只回一次 True（之後回 False）。"""
    path = os.path.join(data_dir, NOTIFIED_FILE)
    with _LOCK:
        seen = jsonstore.load_json(path, {}) or {}
        if not isinstance(seen, dict):
            seen = {}
        if seen.get(name) == fp:
            return False
        seen[name] = fp
        jsonstore.save_json(path, seen)
        return True
