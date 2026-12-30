"""
掃 packs/*/pack.json（＋config.json 的 packs.dirs），一個資料夾一個 pack，裝進 app。
SYNOX 出廠不帶任何工具（packs/ 只有說明；工具在 SYNOX_Libs）：以前的 connectors/ 2026-11-12 也搬走了（docs/legacy/connectors.md）。

  kind=python     import 資料夾裡的 pack.py，呼叫 install(app, pack)
  kind=cli        pack.json 的 cli.argv＋cli.commands → isdtelekit.packs.service.install（會印 JSON 的命令列程式）
  kind=connector  只登記：一個群組、一個葉節點，說「還沒接上」（v0 不連外）
  kind=theme      外觀包（synox/theme）：不載入任何東西、不進指令表；過了第 3 關（鎖）＝網頁「設定 → 外觀」挑得到
  kind=mcp        mcp.transport=stdio：packs/mcp.py（每個 (pack, 使用者) 一個長駐 MCP 子程序，tools_allow 的工具＝葉節點，
                  effect 只看 pack.json）；mcp.transport=http：遠端 MCP（packs/mcp_http.py，同一套工具→葉節點）；
                  沒寫 transport（只有 url）＝同 connector，只登記

安全管線（架構 v1 §4）在載入時做的是第 3 關：packs.lock 有記的 pack 每個檔重算 sha256，不符＝不載入
（tampered）、通知擁有者一次。**沒有 packs.lock 那一筆的不載入**（ADR 0028 §4，S9）：手放進 packs/、packs.dirs 指過去的
＝狀態 unapproved（「沒有經過安裝頁」）、通知擁有者一次；要用就送進安裝頁（packs/adopt.py）或 `packs lock --approve`。
第 1、2 關在安裝時（packs/admin.py），所以載入時不再補掃。
kind=cli 的 argv／env／cwd 樣板代換 {python}、{node}、{pack_dir}、{data_dir}、{user_data_dir}、{tg_id}（每次呼叫照下令的人）；
{prefs_file}＝這個工具 agent.prefs 宣告的鍵的現值（暫存 JSON，data/prefs/<工具>/，指令結束就刪；擁有者自己的對話才帶
soul.md 的值，其他人＝預設；runtime/habits.py）；kind=python 用 pack.prefs(user, chat_id)。
子程序另外拿到 SYNOX_USER_DATA_DIR／SYNOX_TG_ID／SYNOX_MODE／SYNOX_PACK_DIR／SYNOX_PACK_NAME／SYNOX_SECRET_ENV（context_env，給 synox_sdk）。
runtime.python／node = "auto" 的環境在安裝時建（packs/envs.py）；沒建好＝status missing、detail 說怎麼重建。
每次叫 cli 子程序都先過 synox/sandbox.py（PERM-7）：grants 從宣告算、後端包一層 argv（none＝原樣）；
pack 有 runtime.container、擁有者選了容器、這台找得到引擎 → sandbox.box_for 給容器後端，代換改用容器裡的路徑（view_for）；
伺服器版 policy.sandbox.required_for 命中又沒有真隔離 → 那個 cli pack 整組 owner_only（detail 寫原因）。
伺服器版 kind=python 的信任（PERM-8）：看 packs.lock 的 trust（擁有者安裝時選的）。沒鎖的根本不載入（上面），
只有出廠的（BUNDLED，現在是空的）沒鎖也載入＝core。third-party 的 python pack 整組 owner_only（成員打了跟不存在一樣、
AI 工具清單也沒有；detail 寫原因）。
工具登記（ADR 0030，agent/index.py）：requires.packs 的工具排在用它的前面載入；缺了（沒裝、版本不合、沒載入成功）或
requires.system 的系統能力這台沒有＝status missing、detail 寫缺什麼。第三方信任、又沒有官方簽章的工具寫了 agent.always／load=always＝rejected。
全部載入完彙整成索引（記憶體＋data/agent_index.json）。

群組（/help 的一頁）由 loader 依 pack.json 定義（title、summary、access），pack 只往裡面掛葉節點；
access=owner（預設）＝整組只有機器擁有者看得到、用得到（別人打了跟不存在一樣）；
access=member＝伺服器版給「成員」以上（擁有者用 /user_role 升級），個人版等於 owner；
access=everyone＝任何傳訊息給 bot 的人（伺服器版的訪客 GUEST 只看得到這種）。
再套角色的能力上限（config.json policy.roles，synox/policy.py）：pack.json 的 capabilities 裝不下某一級的上限，
那一級（以下）整組看不到；exec、filesystem:any 只有擁有者（pack_group_policy）。
一個 pack 壞掉（pack.json 不合、install 丟例外）只跳過那一個，記在 LoadReport，doctor 會印出來。
pack 拿到的 Pack 物件：.manifest、.store（storage=vault → 密文 data/<name>.json.enc；plain → data/<name>.json）、
.path(...)（data/packs/<name>/... 全部人共用的檔案；伺服器版 data=user 的 pack 呼叫會丟 PackPathError）、
.path_of(user, ...)（這個人自己的檔案：伺服器版 data/users/<id>/<name>/files/，個人版 data/<name>/files/；擋 .. 逃逸）、
.group（指令群組的 Group handle）。
**每個人自己的資料用 pack.store.of(user)**：個人版回同一份共用檔；伺服器版回這個人自己的
data/users/<tg_id>/<name>.json(.enc)（vault 的金鑰由主金鑰＋id 用 HKDF 衍生，別人的檔解不開）。
"""

from __future__ import annotations

import dataclasses
import hashlib
import importlib.util
import logging
import os
import re
import sys
import threading
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from isdtelekit.core import jsonstore
from isdtelekit.core.registry import DANGER, READ, WRITE, Field

from synox import health, notify, policy, sandbox
from synox.config import ROOT
from synox.helpui import examples as help_examples
from synox.packs import envs, kit, link_jobs, outfiles, packwarn, private_out, quiet_jobs, render
from synox.packs import cards as pack_cards
from synox.packs import confirm as tool_confirm
from synox.packs import pkgload
from synox.packs import secrets as pack_secrets
from synox.packs import lock as pack_lock
from synox.packs.manifest import (Manifest, ManifestError, default_text, missing_requirements, read, safe_env,
                                  scenario_of, secret_env_names, synox_problem)
from synox.vault.vault import USERS_DIR

# SYNOX 自己的 pack 資料夾＝使用者裝的工具的落點（PACK_DIRS[0]）。2026-11-12 以前還有 connectors/（出廠的 4 個 connector），
# 搬到 SYNOX_Libs 之後不掃了：從舊版解壓縮蓋過去、留在磁碟上的舊 connectors/ 也不會被載入（docs/legacy/connectors.md）。
PACK_DIRS = (os.path.join(ROOT, "packs"),)
EFFECTS = {"read": READ, "write": WRITE, "danger": DANGER}


def help_title(m: Manifest) -> str:
    """/help 那一頁（SDK 的群組標題）：pack 的 title＋穩定度標籤，例如「💰 記帳（🧪 alpha）」；
    有標記警告（ADR 0041）再加「⚠️ 官方不保證安全」：「🔎 搜尋（🧪 alpha｜⚠️ 官方不保證安全）」。"""
    from synox.packs import packwarn
    warned = packwarn.badge(getattr(m, "warnings", None))
    return f"{m.title}（{m.stage_label}" + (f"｜{warned}" if warned else "") + "）"


class PackStore:
    """pack 的資料：load/save 一份 JSON。storage=vault 時落地是密文（Vault），否則 SDK 的 jsonstore。

    per_user=True（伺服器版）：of(user) 給每個人一份自己的 store；False（個人版）：of(user) 就是自己。"""

    def __init__(self, name: str, data_dir: str, vault=None, *, per_user: bool = False):
        self.name = name
        self._data_dir = data_dir
        self._vault = vault
        self.per_user = per_user
        self.lock = threading.RLock()           # 讀改寫同一份資料時用（update() 已經包好）
        self._scoped: Dict[int, "PackStore"] = {}

    def of(self, user) -> "PackStore":
        """這個人的資料（user：有 tg_id 的使用者物件，或直接給 int）。個人版回共用的那一份。"""
        if not self.per_user:
            return self
        tg_id = user if isinstance(user, int) and not isinstance(user, bool) else getattr(user, "tg_id", None)
        if not isinstance(tg_id, int) or isinstance(tg_id, bool):
            raise ValueError("pack.store.of(user) needs a user with an integer tg_id")
        with self.lock:
            found = self._scoped.get(tg_id)
            if found is None:
                folder = os.path.join(self._data_dir, USERS_DIR, str(tg_id))
                vault = self._vault.for_user(tg_id) if self._vault is not None else None
                found = self._scoped[tg_id] = PackStore(self.name, folder, vault)
            return found

    @property
    def encrypted(self) -> bool:
        return self._vault is not None

    def _key(self, key: Optional[str]) -> str:
        return self.name if not key else f"{self.name}.{key}"

    def file(self, key: Optional[str] = None) -> str:
        if self._vault is not None:
            return self._vault.path(self._key(key))
        return os.path.join(self._data_dir, self._key(key) + ".json")

    def load(self, default: Any = None, key: Optional[str] = None) -> Any:
        if self._vault is not None:
            return self._vault.load_json(self._key(key), default)
        return jsonstore.load_json(self.file(key), default)

    def save(self, data: Any, key: Optional[str] = None) -> None:
        if self._vault is not None:
            self._vault.save_json(self._key(key), data)
        else:
            jsonstore.save_json(self.file(key), data)

    def update(self, fn: Callable[[Any], Any], default: Any, key: Optional[str] = None) -> Any:
        """讀 → fn(data) 原地改 → 存；回 fn 的回傳值。整段持鎖。"""
        with self.lock:
            data = self.load(default, key)
            result = fn(data)
            self.save(data, key)
            return result


@dataclass
class Pack:
    manifest: Manifest
    store: PackStore
    app: Any = field(repr=False, default=None)
    data_dir: str = ""
    web_routes: Dict[str, Callable] = field(default_factory=dict, repr=False)
    config: Any = field(repr=False, default=None)
    locked_files: Dict[str, str] = field(default_factory=dict, repr=False)   # packs.lock 記的 sha256（有鎖時）
    cli_bridge: Any = field(repr=False, default=None)                       # kind=cli：ServiceBridge（測試用 wait()）
    secret_fields: List[dict] = field(default_factory=list, repr=False)     # auth.fields（SYNOX 收的那些；見 packs/secrets.py）
    secrets: Any = field(repr=False, default=None)                          # PackSecrets（保管箱的 pack_secrets）
    live: Any = field(repr=False, default=None)                             # lock.LiveCheck（有鎖時；每次叫 cli 前再對一次）
    # 工具服務（ADR 0024；SDK 0.2.3）：pack.json web.app 宣告的讀、動作、匯出各掛哪個函式（重新載入時是新的 Pack，自然清空）
    app_reads: Dict[str, Callable] = field(default_factory=dict, repr=False)
    app_actions: Dict[str, Callable] = field(default_factory=dict, repr=False)
    app_describe: Dict[str, Callable] = field(default_factory=dict, repr=False)
    app_exports: Dict[str, Callable] = field(default_factory=dict, repr=False)
    # 額度查詢（ADR 0066；SDK 0.2.7）：pack.json quota 宣告、install 裡 pack.quota_oracle(fn) 登記的函式（重新載入＝新的 Pack，自然清空）
    quota_fn: Optional[Callable] = field(default=None, repr=False)
    # 連接的本機服務（ADR 0039、0067；packs/link.py）：packs.lock 那一筆的 link 區塊（綁定、寫入權…）；不是連接的＝None
    link: Optional[dict] = field(default=None, repr=False)

    def tampered_since_load(self) -> List[str]:
        """載入之後檔案被改過嗎（審查 B #D）：有鎖的 pack 每次叫 cli／開 mcp stdio 子程序之前問；[]＝對得上（或沒鎖：只有出廠的會這樣載入）。
        連接的本機服務另外對綁定（解析後的直譯器、外部程式、資料夾的真實路徑；ADR 0067 決定 3）。"""
        out: List[str] = []
        if self.live is not None:
            try:
                out = list(self.live.changes())
            except Exception as e:               # 對不了就不能說它沒被改
                out = [f"檢查失敗：{type(e).__name__}: {e}"]
        if self.link is not None:
            from synox.packs import link as pack_link
            out += pack_link.binding_changes({"link": self.link}, self.manifest)
        return out

    def secret(self, name: str, user=None) -> Optional[str]:
        """使用者在 Web UI「連接」填的值（pack.json auth.fields 的 name）；沒填回 None。
        伺服器版每人一份：一定要給 user（下令的人），不給丟 SecretError（不會拿別人的）。
        沒宣告的名字丟 KeyError。值只給程式用：不要印出來、不要放進回覆或 log。"""
        if not any(f["name"] == name for f in self.secret_fields):
            raise KeyError(f"{self.name}: auth.fields 沒有宣告 {name!r}")
        if self.secrets is None:
            raise pack_secrets.SecretError("保管箱沒有打開，讀不到 secret。")
        return self.secrets.get(self.name, name, user)

    def report_status(self, state: str, message: str = "", tag: str = "") -> bool:
        """回報這個 pack 的狀態給 runtime（任務 pack.<name>，主控面板與常駐助理看得到；docs/adr/0001 §2）。
        state：ok｜running｜failed｜idle（其他的忽略、回 False）；message 最多 200 字、像密鑰的會被遮掉。
        tag：選填的短標籤（小寫英數字與 . _ -，32 字內），讓連動規則分得出是哪一件事做完了（例如 "diary-image"）。"""
        from synox import runtime
        return runtime.report(self.app, self.name, state, message, title=self.manifest.title, tag=tag)

    def on_event(self, on: str, rule_id: str, do: Callable, *, state="ok", from_state=(), tag: Optional[str] = None,
                 when: Optional[Callable] = None, emits=(), timing: str = "now", cooldown_s: int = 0,
                 max_per_hour: int = 30, name: str = ""):
        """連動規則（docs/adr/0004）：任務 on 變成 state（可加 from_state、tag、when(event)）→ 呼叫 do(event)。
        規則 id 會是 pack.<name>.<rule_id>。do 拿到的 event 有 task、state、prev、tag、at、chain、depth；
        message 只有自己的任務才有（別人的是 ""，跟 peer_status 一樣）。do 裡回報的狀態會接在同一串連動上（防循環）。
        do 會讓哪個任務有新狀態，寫在 emits（例如 ["pack.<name>#asked"]），登記時就能擋掉會繞回自己的規則。
        形狀錯丟 RuleError；會繞回自己＝不收（主控面板看得到原因）、回 None。"""
        from synox import runtime
        from synox.runtime.activator import Rule
        rule = Rule(id=f"pack.{self.name}.{rule_id}", on=on, states=state, from_states=from_state, tag=tag, do=do,
                    when=when, emits=tuple(emits), timing=timing, cooldown_s=cooldown_s, max_per_hour=max_per_hour,
                    owner=self.name, name=name or f"{self.manifest.title}：{rule_id}")
        return runtime.add_rule(self.app, rule)

    def prefs(self, user, chat_id: Optional[int]) -> Dict[str, Any]:
        """這個工具在 pack.json agent.prefs 宣告的鍵 → 這一次的值（核心統一規劃 11.4，runtime/habits.py）：
        擁有者自己的對話（chat_id 一定要給、就是他自己）＝soul.md「習慣與規則」的值蓋過預設；
        成員、群組、頻道、chat_id 是 None＝預設值。
        只回這個工具宣告的鍵。"""
        from synox.runtime import habits
        return habits.values_for(self.app, self, user, chat_id)

    def peer_status(self) -> Dict[str, dict]:
        """別的任務／pack 的狀態：{任務 id: {"state", "at"}}（只有狀態與時間，沒有訊息）。"""
        from synox import runtime
        return runtime.peer_status(self.app)

    def web_route(self, route: str, fn: Callable) -> None:
        """Web UI 面板的資料：GET /api/packs/<name>/<route> → fn(user) 回可以轉 JSON 的東西。
        route 一定要寫在 pack.json 的 web.api 裡（"GET /<route>"），沒寫的掛了也打不到。"""
        if route not in self.manifest.web.get("api", []):
            raise ValueError(f"{self.name}: web route {route!r} is not declared in pack.json web.api")
        self.web_routes[route] = fn

    def _app_decl(self, kind: str) -> list:
        app = (self.manifest.web or {}).get("app") or {}
        return list(app.get(kind) or [])

    def app_read(self, name: str, fn: Callable) -> None:
        """工具畫面的讀：GET /api/read/<name> → fn(user, params) 回可以轉 JSON 的東西。name 要寫在 web.app.reads。"""
        if name not in self._app_decl("reads"):
            raise ValueError(f"{self.name}: app read {name!r} is not declared in pack.json web.app.reads")
        self.app_reads[name] = fn

    def app_action(self, name: str, fn: Callable, *, describe: Optional[Callable] = None) -> None:
        """工具畫面的動作：POST /api/do/<name> → fn(user, values) 回 dict。name 要寫在 web.app.actions，
        而且要有同名的指令（群組.名字），危險程度一樣——一個動作＝一個指令（ADR 0024 §2）。
        describe(user, values) -> str：危險動作確認框的那一句（選填）。"""
        if name not in self._app_decl("actions"):
            raise ValueError(f"{self.name}: app action {name!r} is not declared in pack.json web.app.actions")
        self.app_actions[name] = fn
        if describe is not None:
            self.app_describe[name] = describe

    def quota_oracle(self, fn: Callable) -> None:
        """額度查詢（ADR 0066）：fn(user) → dict｛limited: bool, wait_s／reset_at, percent｝。pack.json 要宣告 quota.sources。
        SYNOX 只在延後佇列要探測 AI 之前叫它（系統來源、有逾時、同時最多一次）；回的東西只當資料讀（agent/quota.py 的 normalize），
        說「用完了」只會讓 SYNOX 晚一點再試，**永遠不會讓 SYNOX 不經真的探測就放出排著的事、也不會清掉佇列**。"""
        if not self.manifest.quota:
            raise ValueError(f"{self.name}: quota oracle is not declared in pack.json quota.sources")
        if not callable(fn):
            raise TypeError(f"{self.name}: quota oracle must be callable")
        self.quota_fn = fn

    def app_export(self, name: str, fn: Callable) -> None:
        """工具畫面的匯出：POST /api/export/<name> → fn(user, params) 回 kit.Download。name 要寫在 web.app.exports。"""
        if name not in self._app_decl("exports"):
            raise ValueError(f"{self.name}: app export {name!r} is not declared in pack.json web.app.exports")
        self.app_exports[name] = fn

    @property
    def name(self) -> str:
        return self.manifest.name

    @property
    def group(self):
        return self.app.registry.group(self.manifest.group)

    @property
    def server(self) -> bool:
        return getattr(self.config if self.config is not None else getattr(self.app, "config", None),
                       "mode", "personal") == "server"

    def path(self, *parts: str) -> str:
        """data/packs/<name>/...：**全部人共用**的檔案（data=shared／none 的 pack 用）。
        伺服器版 data=user 的 pack 呼叫會丟 PackPathError（那是跨戶的同一個資料夾）——改用 path_of(user, ...)。
        個人版照舊可以用（相容）。"""
        if self.server and getattr(self.manifest, "data", "none") == "user":
            raise PackPathError(
                f"{self.name}：data 是 user 的 pack 在伺服器版不能用 pack.path()（data/packs/{self.name}/ 是全部人共用的，"
                f"會讀到別人的檔案）。改用 pack.path_of(user, ...)：每個人自己的 data/users/<id>/{self.name}/files/。")
        folder = os.path.join(self.data_dir, "packs", self.manifest.name)
        os.makedirs(folder, exist_ok=True)
        return _inside(folder, parts, "pack.path")

    def path_of(self, user, *parts: str) -> str:
        """這個人自己的檔案：伺服器版 data/users/<tg_id>/<name>/files/...；個人版 data/<name>/files/...。
        資料夾會先建好；parts 是相對路徑（不准絕對路徑、不准用 .. 跑出這個資料夾，丟 PackPathError）。
        user：有 tg_id 的使用者物件或 int；伺服器版一定要給（不給丟 PackPathError，不會拿到別人的）。"""
        tg_id = user if isinstance(user, int) and not isinstance(user, bool) else getattr(user, "tg_id", None)
        if isinstance(tg_id, bool) or not isinstance(tg_id, int):
            if self.server:
                raise PackPathError(f"{self.name}：pack.path_of(user, ...) 要給下令的人（有整數 tg_id 的使用者）")
            tg_id = None
        if self.server:
            base = os.path.join(self.data_dir, USERS_DIR, str(tg_id))
        else:
            base = self.data_dir
        folder = os.path.join(base, self.manifest.name, "files")
        os.makedirs(folder, exist_ok=True)
        return _inside(folder, parts, "pack.path_of")


class PackPathError(ValueError):
    """pack.path()／pack.path_of() 用錯：伺服器版 data=user 用了共用資料夾，或路徑想跑出 pack 自己的資料夾。"""


def _inside(folder: str, parts, what: str) -> str:
    """folder／parts…，但一定還在 folder 裡面（絕對路徑、..、磁碟機代號、連結跑出去都擋）。"""
    for part in parts:
        if not isinstance(part, str):
            raise PackPathError(f"{what}：路徑每一段都要是字串（拿到 {type(part).__name__}）")
        if os.path.isabs(part) or os.path.splitdrive(part)[0] or part.startswith(("/", "\\")):
            raise PackPathError(f"{what}：不能用絕對路徑（{part!r}）")
    target = os.path.normpath(os.path.join(folder, *parts))
    root_real = os.path.realpath(folder)
    target_real = os.path.realpath(target)
    try:
        inside = os.path.commonpath([os.path.normcase(root_real), os.path.normcase(target_real)]) == \
            os.path.normcase(root_real)
    except ValueError:                      # 不同磁碟機
        inside = False
    if not inside:
        raise PackPathError(f"{what}：路徑跑出 pack 自己的資料夾了（{os.path.join(*parts) if parts else ''!r}）")
    return target


@dataclass
class PackStatus:
    name: str
    folder: str
    status: str                 # loaded｜connector｜disabled｜invalid｜missing｜incompatible｜error｜tampered｜rejected｜unapproved
    #                             ｜unaccepted（標記警告還沒確認，ADR 0041）
    #                             ｜changed｜blocked-elevated（連接的本機服務，ADR 0039、0067；packs/link.py）
    detail: str = ""
    kind: str = ""
    version: str = ""
    lock: str = ""              # locked｜unlocked｜tampered｜changed（packs.lock，第 3 關；changed＝連接的本機服務）
    scan: str = ""              # 相容用，永遠是 ""（以前伺服器版沒鎖的 pack 載入時補掃；現在沒鎖＝unapproved、不載入）
    # pack.json 的標記警告（ADR 0041，packwarn.for_agent 的形狀）；不管有沒有載入都帶著（設定頁、doctor 顯示）
    warnings: List[dict] = field(default_factory=list)
    warning_problems: List[str] = field(default_factory=list)
    # 有警告時：SYNOX 自己寫的「這台實況」（sandbox.isolation_note；只是顯示）。沒有警告＝{}
    isolation: dict = field(default_factory=dict)


@dataclass
class LoadReport:
    items: List[PackStatus] = field(default_factory=list)

    def by_status(self, status: str) -> List[PackStatus]:
        return [i for i in self.items if i.status == status]

    @property
    def ok(self) -> bool:
        return not any(i.status in ("invalid", "error", "tampered", "rejected") for i in self.items)


def group_policy(app, access: str, server: bool) -> dict:
    """pack.json 的 access → define_group 的權限。member 在個人版等於 owner（個人版沒有成員）。"""
    if access == "owner" or (access == "member" and not server):
        return {"owner_only": True}
    if access == "member":
        from isdtelekit.users.roles import next_up
        roles = app.users.roles
        return {"role": next_up(roles, min(roles)) or max(roles)}
    return {}


def pack_group_policy(app, config, m: Manifest, server: bool) -> dict:
    """group_policy（access）再套角色能力上限（synox/policy.py，PERM-1）：pack.json 的 capabilities 裝不下某個角色的上限
    → 這一組對那個角色整組不可見（群組的最低角色拉到裝得下的那一級；哪一級都裝不下＝owner_only）。擁有者全部可見。
    SDK 的 authorize／visible 因此自己就擋：/help、選單、網頁、人打字、AI 工具清單都是同一條。"""
    return policy.group_policy_for(config, app.users.roles, m.capabilities, group_policy(app, m.access, server))


# ── 權限宣告（PERM-2）：surfaces、data=shared ───────────────────────────

def surface_policy(m: Manifest) -> dict:
    """pack.json 的 surfaces 沒有 channel（預設 ["dm"]）→ 整組 private_only：SDK authorize 自己擋群組／頻道。"""
    return {} if "channel" in (getattr(m, "surfaces", None) or ["dm"]) else {"private_only": True}


def shared_write_admin(app, m: Manifest, server: bool) -> int:
    """data=shared 的 pack 在伺服器版：WRITE／DANGER 的葉節點最低角色拉到管理員（角色階梯最高那一級）。
    群組定義、葉節點都掛好之後呼叫。回改了幾個節點。個人版、data 不是 shared 不動。"""
    if not server or getattr(m, "data", "none") != "shared":
        return 0
    group = app.registry.node(m.group)
    if group is None:
        return 0
    admin = max(app.registry.roles)
    n = 0
    for node in group.walk():
        if not node.is_group and node.effect in (WRITE, DANGER) and node.own.role < admin:
            node.own = dataclasses.replace(node.own, role=admin)
            n += 1
    return n


# ── 伺服器版 python pack 的信任（PERM-8） ─────────────────────────────────

# 出廠的 pack（在 PACK_DIRS 裡、名字在這張表上）＝core，不看 packs.lock。
# 2026-11-12 起 SYNOX 出廠不帶任何工具：money、notes、remind（docs/legacy/builtin-packs.md）與 4 個 connector
# （docs/legacy/connectors.md）都搬到 SYNOX_Libs，這張表是空的。**不要再把工具加回出廠**：新工具放 SYNOX_Libs、走安裝流程。
# 機制留著（is_bundled 的位置＋名字判斷、審查 A #5 的「有鎖以鎖為準」），測試用 monkeypatch 填名字來測。
# **不要再把名字加回 BUNDLED**：沒有鎖又不是出廠的不載入（ADR 0028 §4），加一個名字＝替它開一道不經安裝頁的門。
BUNDLED: tuple = ()


def is_bundled(m: Manifest) -> bool:
    """出廠的：名字在 BUNDLED，而且資料夾就在內建的 PACK_DIRS 底下（packs.dirs 另外放的不算）。現在 BUNDLED 是空的＝永遠 False。
    只看名字和位置，所以**只在沒有 packs.lock 那一筆時**拿來決定信任（python_trust、sandbox.trust_of）：
    經安裝／升級流程進來的同名 pack 一定有鎖，以鎖記的 trust 為準（審查 A #5）。"""
    if m.name not in BUNDLED:
        return False
    parent = os.path.normcase(os.path.realpath(os.path.dirname(os.path.abspath(m.folder))))
    return parent in {os.path.normcase(os.path.realpath(d)) for d in PACK_DIRS}


def python_trust(config, m: Manifest) -> str:
    """kind=python 在伺服器版的信任：有鎖＝packs.lock 的 trust（擁有者安裝時選的；舊鎖沒寫＝third-party）；
    沒有鎖：出廠的＝core，其他＝third-party——但沒鎖又不是出廠的 pack 根本不載入（unapproved，ADR 0028 §4），
    這個答案只在 doctor／報告裡說明用。
    以前出廠的名字優先——第三方作者把 pack 取名 notes、經升級裝進 packs/，就被當成 core。"""
    locked = pack_lock.trust_of(getattr(config, "data_dir", "") or "", m.name)
    if locked is not None:
        return locked
    return pack_lock.CORE if is_bundled(m) else pack_lock.THIRD_PARTY


def trust_reason(config, m: Manifest) -> str:
    """伺服器版、kind=python、trust=third-party → 一句話說為什麼只給擁有者（""＝不受影響；個人版永遠 ""）。"""
    if getattr(config, "mode", "personal") != "server" or m.kind != "python":
        return ""
    if python_trust(config, m) != pack_lock.THIRD_PARTY:
        return ""
    locked = pack_lock.entry(getattr(config, "data_dir", "") or "", m.name) is not None
    why = ("安裝時信任選的是第三方（third-party）" if locked
           else "沒有 packs.lock（沒有經過安裝頁），當作第三方（third-party）；這種工具現在不會載入")
    return (f"只對擁有者開放：{why}；python pack 在 SYNOX 程序裡跑、沒有沙盒，伺服器版不給成員用"
            f"（信得過就跑 python -m synox packs lock --approve {m.name} --trust core）")


# ── 沒有經過安裝頁的（ADR 0028 §4，S9） ──────────────────────────────────

UNAPPROVED = "unapproved"
UNAPPROVED_TEXT = ("這個工具不是從安裝頁裝的，SYNOX 沒有載入它。要用它：到網頁「設定 → 功能與安裝」按「送去安裝頁檢查」，"
                   "看過報告、按確認才會裝。")
UNAPPROVED_DEV_TEXT = ("這個工具不是從安裝頁裝的，SYNOX 沒有載入它。"
                       "進階：這是 config.json packs.dirs 指過去的資料夾。要用它，在電腦上跑 "
                       "`python -m synox packs lock --approve {name}`（會先檢查、印報告再鎖）。")


def in_user_dir(folder: str, dirs) -> bool:
    """pack 資料夾就在使用者的 packs/（dirs 的第一個）底下＝SYNOX 管的、可以送去安裝頁／移除；
    packs.dirs 指過去的不是（跟 web/server.py 的 removable 同一條規則）。"""
    dirs = tuple(dirs or ())
    if not dirs:
        return False
    parent = os.path.normcase(os.path.realpath(os.path.dirname(os.path.abspath(folder))))
    return parent == os.path.normcase(os.path.realpath(dirs[0]))


def unapproved_text(m: Manifest, folder: str, dirs) -> str:
    return UNAPPROVED_TEXT if in_user_dir(folder, dirs) else UNAPPROVED_DEV_TEXT.format(name=m.name)


def unapproved_items(report: "Optional[LoadReport]") -> List[PackStatus]:
    """載入報告裡「沒有經過安裝頁」的那幾個（設定頁列出來、給「送去安裝頁檢查」鈕用）。"""
    return report.by_status(UNAPPROVED) if report is not None else []


def _unapproved_notice(app, config, m: Manifest, folder: str) -> None:
    """沒有經過安裝頁的只通知擁有者一次（同一份內容；內容變了再通知一次）。"""
    try:
        fp = pack_lock.fingerprint([UNAPPROVED], pack_lock.hash_files(folder))
        if not pack_lock.first_notice(config.data_dir, m.name, fp):
            return
        notify.owner(app, f"⚠️ 有一個工具不是從安裝頁裝的，SYNOX 沒有載入它：{m.title}（{m.name}）。\n"
                          "如果是你放的、想用它：到網頁「設定 → 功能與安裝」按「送去安裝頁檢查」，看過報告再按確認。"
                          "如果不是你放的：不要裝，把那個資料夾刪掉。",
                     kind="safety", level="warn")
    except Exception:
        logging.exception("[PACKS] unapproved notice for %s failed", m.name)


def discover(dirs=PACK_DIRS) -> List[str]:
    """dirs 的每一項：裝很多 pack 的資料夾（底下每個有 pack.json 的子資料夾算一個），或本身就是一個 pack（直接有 pack.json）。
    同一個 pack 資料夾只算一次（config `packs.dirs` 跟內建的重複時）。"""
    folders: List[str] = []
    seen = set()

    def add(folder: str) -> None:
        key = os.path.normcase(os.path.realpath(folder))
        if key not in seen:
            seen.add(key)
            folders.append(folder)

    for base in dirs:
        if not os.path.isdir(base):
            continue
        if os.path.isfile(os.path.join(base, "pack.json")):
            add(base)
            continue
        for name in sorted(os.listdir(base)):
            folder = os.path.join(base, name)
            if os.path.isfile(os.path.join(folder, "pack.json")):
                add(folder)
    return folders


def apply_scope(app, m: Manifest) -> None:
    """pack.json 的 callers／stepup 掛到門禁核心的對照表（ADR 0025 §3）。先清掉這個群組舊的（重新載入不會殘留）。
    對不到指令的那一條當作沒寫（記 log）；危險的指令列了 remote：拿掉 remote（只會更緊）。"""
    from isdtelekit.core.registry import DANGER
    from synox import guard
    g = guard.of(app)
    if g is None or g.scope is None:
        return
    g.scope.clear_prefix(m.group)
    for name in sorted(set(m.callers) | set(m.stepup)):
        node = app.registry.node(f"{m.group}.{name}")
        if node is None or node.is_group:
            logging.warning("[PACKS] %s: callers/stepup names %s, which is not one of its commands; ignored",
                            m.name, name)
            continue
        callers = m.callers.get(name)
        if callers and node.effect == DANGER and "remote" in callers:
            callers = [c for c in callers if c != "remote"] or ["human"]
            logging.warning("[PACKS] %s.%s is dangerous; remote dropped from callers", m.name, name)
        g.scope.restrict(node.path, callers=callers, stepup=name in m.stepup)


def _drop_group(registry, group: str) -> None:
    node = registry.node(group)
    if node is None:
        return
    for leaf in [n for n in node.walk() if not n.is_group]:
        registry.remove(leaf.path)
    registry.remove(group)


def _install_python(app, pack: Pack) -> None:
    """從原始碼編譯、執行 pack.py（不讀 __pycache__ 的 .pyc：那裡的檔不在 packs.lock 的雜湊裡）。
    有鎖時，編譯的那一份 bytes 再對一次雜湊（檢查完到執行之間被換掉也抓得到）。
    python.package=true（多檔工具）：pack.py 是套件 synox_pack_<名字>，子模組由 pkgload 的載入器從原始碼編譯、
    每個檔都對鎖、不准跑出工具資料夾；不加 sys.path。"""
    m = pack.manifest
    module_name = m.python.get("module", "pack")
    path = os.path.join(m.folder, f"{module_name}.py")
    with open(path, "rb") as f:
        source = f.read()
    expected = pack.locked_files.get(f"{module_name}.py")
    if expected and hashlib.sha256(source).hexdigest() != expected:
        raise ManifestError(f"{module_name}.py 跟 packs.lock 記的不一樣（剛剛被改過？）")
    if m.python.get("package") is True:
        # 多檔工具（packs/pkgload.py）：套件身分載入，子模組只從工具資料夾的 .py 原始碼編譯、有鎖時每個檔對雜湊
        module = pkgload.load(m.name, m.folder, module_name, path, source, pack.locked_files)
    else:
        pkgload.forget(m.name)                  # 上一次載入留下的（含從多檔改回單檔的）先清掉
        spec = importlib.util.spec_from_file_location(pkgload.module_name(m.name), path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        exec(compile(source, path, "exec"), module.__dict__)
    if not callable(getattr(module, "install", None)):
        raise ManifestError(f"{module_name}.py 沒有 install(app, pack)")
    module.install(app, pack)


# ── kind=cli：樣板代換（{python}、{node}、{pack_dir}、{data_dir}、{user_data_dir}、{tg_id}） ─────────

_PLACEHOLDER = re.compile(r"\{(\w+)\}")


def cli_python(m: Manifest, data_dir: Optional[str] = None) -> str:
    """{python} 換成什麼，照順序：
    1. cli.python：絕對路徑｜"venv"（<pack 資料夾>/../.venv 的 python）
    2. runtime.python（Windows）／runtime.python_posix（其他）："auto"＝data/envs/<pack>/venv（安裝時建，packs/envs.py）；
       其他＝相對於 pack 資料夾（或絕對路徑）
    3. 都沒寫＝SYNOX 自己的 Python
    （envs.python_target：第 2 關用同一份規則判斷它在不在 pack 外；pack 外的＝未鎖定執行環境、T2）"""
    return envs.python_target(m, data_dir)[0]


def user_data_dir(config, tg_id) -> str:
    """伺服器版：data/users/<tg_id>；個人版：data。"""
    if getattr(config, "mode", "personal") == "server" and tg_id is not None:
        return os.path.join(config.data_dir, USERS_DIR, str(tg_id))
    return config.data_dir


def placeholders(m: Manifest, config, user=None) -> Dict[str, str]:
    tg_id = getattr(user, "tg_id", None) if user is not None else None
    if tg_id is None:
        tg_id = getattr(config, "owner_id", None)
    return {"python": cli_python(m, config.data_dir), "node": envs.node_of(m, config.data_dir),
            "pack_dir": m.folder, "data_dir": config.data_dir,
            "user_data_dir": user_data_dir(config, tg_id), "tg_id": "" if tg_id is None else str(tg_id)}


def substitute(text: str, values: Dict[str, str]) -> str:
    """{名字} → values[名字]（只換 values 有的；一次換完，換進來的字不會再被換）。"""
    return _PLACEHOLDER.sub(lambda mm: values.get(mm.group(1), mm.group(0)), str(text))


def build_argv(template, values: Dict[str, str]) -> List[str]:
    """樣板 → argv。{x} 換成值；值是空的那一段拿掉——只有「單獨一段的 {x}」才連前面那個字面的 --旗標 一起拿掉。

    不用 SDK 的 service.build_argv：它看的是「已經換好的前一段」是不是 - 開頭，所以
    ["--amount={amount}", "--date={date}"] 在 date 沒填時會把已經填好的 --amount=120 一起丟掉（記帳本的 add 就會壞）。"""
    out: List[str] = []
    literal_flag = False                       # out 的最後一段是樣板裡字面的 --旗標（不是換出來的）
    for token in template:
        token = str(token)
        names = _PLACEHOLDER.findall(token)
        if names and any(not str(values.get(n, "") or "").strip() for n in names):
            if token == "{" + names[0] + "}" and len(names) == 1 and literal_flag:
                out.pop()
            literal_flag = False
            continue
        if names:
            out.append(_PLACEHOLDER.sub(lambda mm: str(values.get(mm.group(1), "")).strip(), token))
            literal_flag = False
        else:
            out.append(token)
            literal_flag = token.startswith("-") and "=" not in token
    return out


def pack_path(m: Manifest, values: Dict[str, str], rel: str) -> str:
    """argv 裡 ./x 的完整路徑：values 的 pack_dir（容器裡＝/pack，用 / 接）；沒有就 pack 資料夾。"""
    base = values.get("pack_dir") or m.folder
    if base.startswith("/") and os.name == "nt":            # Windows 上的容器路徑（Docker Desktop）：一律 /
        return base.rstrip("/") + "/" + rel.replace("\\", "/")
    return os.path.join(base, rel)


def cli_prefix(m: Manifest, values: Dict[str, str]) -> List[str]:
    out = []
    for part in m.cli["argv"]:
        part = str(part)
        if part.startswith("./") or part.startswith(".\\"):
            part = pack_path(m, values, part[2:])
        out.append(substitute(part, values))
    return out


def cli_env(m: Manifest, values: Dict[str, str]) -> Dict[str, str]:
    """cli.env（代換過）；runtime.node=auto 再加 NODE_PATH＝data/envs/<pack>/node_modules（pack 自己寫的優先）。"""
    out = envs.node_env(m, values.get("data_dir") or None)
    # 審查 C #C2：PYTHONPATH（pack 外）、NODE_OPTIONS、PATH… 第 1 關就拒；這裡再濾一次（防禦深度）
    out.update({k: substitute(v, values) for k, v in safe_env(m.cli.get("env") or {}).items()})
    return out


def _caller_kind() -> str:
    from synox.guard import origin
    return origin.current().kind


def _caller_local() -> str:
    """"1"＝這台電腦送來的（Origin.local：終端機，或過了 guard.web_api.is_local 的網頁）；其他一律 "0"。"""
    from synox.guard import origin
    return "1" if origin.current().local else "0"


def context_env(m: Manifest, config, values: Dict[str, str], secret_fields=()) -> Dict[str, str]:
    """synox_sdk 的 context()／secret() 讀的環境變數（每次呼叫照下令的人；蓋過 pack 自己寫的同名變數）：
    SYNOX_USER_DATA_DIR、SYNOX_TG_ID、SYNOX_MODE（personal｜server）、SYNOX_PACK_DIR、SYNOX_PACK_NAME，
    SYNOX_SECRET_ENV＝「auth 欄位名=環境變數名」逗號接起來（只有名字，值照舊只在那個環境變數裡）。"""
    out = {"SYNOX_USER_DATA_DIR": values.get("user_data_dir", ""), "SYNOX_TG_ID": values.get("tg_id", ""),
           "SYNOX_MODE": str(getattr(config, "mode", "personal") or "personal"),
           "SYNOX_PACK_DIR": values.get("pack_dir") or m.folder, "SYNOX_PACK_NAME": m.name,
           # 誰叫的（ADR 0025 §2；synox_sdk 的 caller()／require_human() 讀）：只有種類，看得到、改不了
           "SYNOX_CALLER": _caller_kind(),
           # 是不是這台電腦送來的（ADR 0067「本機的請求」；synox_sdk 的 caller().local 讀）：經中繼／對外網址的網頁是 "0"
           "SYNOX_CALLER_LOCAL": _caller_local(),
           # P7：packs.lock 鎖每一個檔（含 __pycache__）；子程序的 python 不准在 pack 資料夾裡寫 .pyc
           "PYTHONDONTWRITEBYTECODE": "1",
           # 審查 C #C2：子程序的 python 不讀使用者層的 site-packages（%APPDATA%\Python、~/.local 裡的 .pth 會在
           # 啟動時執行，不在鎖裡）；SYNOX／runtime auto 的 venv 本來就不讀，這裡讓系統 Python 也一樣
           "PYTHONNOUSERSITE": "1"}
    pairs = [f"{f['name']}={f['env']}" for f in secret_fields or () if f.get("env")]
    if pairs:
        out["SYNOX_SECRET_ENV"] = ",".join(pairs)
    return out


def refuse_blocked_argv(m: Manifest) -> None:
    """載入時再看一次 argv（審查 C）：第 2 關一定擋的寫法（{python} 跑 pack 裡不是 .py 的檔…，scan.argv_blocked）
    → 丟 ManifestError、不載入。已經裝好、鎖住的舊 pack 不會重跑第 2 關，這裡補上。只查路徑，不執行。"""
    from synox.packs import scan as pack_scan
    blocked = pack_scan.argv_blocked(m)
    if blocked:
        raise ManifestError("；".join(f"{at}：{detail}" for _p, detail, at in blocked[:3]))


def _install_cli(app, pack: Pack) -> None:
    """每個 command 一個表單指令（SDK Forms）。不直接用 SDK service.install：argv 的開頭、env、cwd 要照
    「這一次是誰」代換（{tg_id}、{user_data_dir}），service.install 的 JsonCli 是裝的時候就固定的。
    其他行為照 service.install：值以 - 開頭拒絕、一般指令丟 app.tasks、background 先回「開始了」。
    例外：經 AI 呼叫（api.via_ai）的一般指令同步跑完，結果交回 AI（不然 AI 拿到空的、結果直接跑去給使用者）。
    工具回 needs_confirm（SDK P3）：不顯示結果，出核准卡；按 ✅ 用同一組參數重跑，子程序這次才拿到
    SYNOX_CONFIRMED=1／SYNOX_CONFIRM_TOKEN（packs/confirm.py；其他時候一律明寫 0／空）。
    fields[].kind（int｜number｜bool｜choice）在 Field.check 檢查、交給程式前 normalize；
    requires.env 列的名字當 keep_env 給 JsonCli（其他看起來像密鑰的環境變數照樣拿掉）。"""
    from isdtelekit.jobs.cli import JsonCli
    from isdtelekit.packs import service

    from synox import runtime
    from synox.agent import structured as ai_result
    from synox.agent import validate as gate4

    m = pack.manifest
    refuse_blocked_argv(m)
    config = pack.config if pack.config is not None else app.config
    bridge = service.ServiceBridge()
    pack.cli_bridge = bridge

    # 子程序只看得到 requires.env／auth.fields[].env 列的密鑰名（其他照 JsonCli 拿掉）；
    # SYNOX_CONFIRM_TOKEN 名字像密鑰，但值是 SYNOX 自己每次明寫的（packs/confirm.py），要留著
    keep_env = list(secret_env_names(m)) + list(tool_confirm.ENV_NAMES)
    by_name = {c["name"]: c for c in m.commands}
    from synox.runtime import habits
    uses_prefs = habits.uses_prefs_file(m)
    grants = tool_confirm.grants_of(app)
    nodes: Dict[str, Any] = {}           # 指令名 → 節點（needs_confirm 出卡要用；節點在 submit 之後才掛）

    def boxed(ph: Dict[str, str]):
        """這一次的後端與代換用的值（選了容器＝容器裡的路徑，sandbox.view_for）。"""
        box = sandbox.box_for(config, m)
        return box, sandbox.view_for(box, ph)

    def make_cli(ph: Dict[str, str], user=None, confirmed: Optional[str] = None, box_view=None,
                 runtime_max: Optional[float] = None, quiet: str = "", private: bool = False) -> "JsonCli":
        # private：這一次是在隱私瀏覽裡叫的（ADR 0078）——SYNOX_CALLER_PRIVATE=1；輸出不留紀錄由呼叫端給 quiet
        # quiet：指令名（"log": false 的連接服務指令；packs/quiet_jobs.py）——輸出不留在 job_logs、錯誤訊息不帶輸出
        # runtime_max：長工作的硬上限（packs/link_jobs.py）——沙盒的 RuntimeMaxSec 要等於它，不是閒置秒數
        # 運行空間（synox/sandbox.py，PERM-7；選了容器＝ContainerSandbox，S1）：照宣告算範圍，交給後端包一層（none＝原樣）
        box, view = box_view or boxed(ph)
        cwd = os.path.normpath(os.path.join(m.folder, substitute(m.cli.get("cwd") or ".", ph)))   # 本機的（引擎用戶端也在這裡跑）
        env = cli_env(m, view)
        env.update(context_env(m, config, view, pack.secret_fields))
        env.update(tool_confirm.env_for(confirmed))      # 「已確認」只有這裡給（蓋過 cli.env）
        env.update(runtime.peer_env(app))                # SYNOX_PEER_STATUS：別人的狀態（只有 state 與時間）
        if view.get("cancel_file"):                      # 長工作：程式看這個檔出現就該收尾（link_jobs.CANCEL_ENV）
            env[link_jobs.CANCEL_ENV] = view["cancel_file"]
        # 回檔（commands[].files: true；ADR 0074、packs/outfiles.py）：這一次的輸出資料夾；沒宣告的一律明寫空（蓋過 cli.env）
        env[outfiles.OUT_ENV] = view.get("out_dir") or ""
        from synox import privacy
        env[privacy.PRIVATE_ENV] = "1" if private else "0"    # 隱私瀏覽（ADR 0078）：一律明寫（蓋過 cli.env）
        if pack.secret_fields and pack.secrets is not None:
            # auth.fields 有寫 env 的 secret：只走子程序環境（keep_env 放行這個名字），永遠不進 argv
            env.update(pack.secrets.env_for(m.name, pack.secret_fields, user))
        grants = sandbox.grants_for(m, config, ph, pass_env=keep_env,          # 本機的路徑（要掛哪些資料夾）
                                    runtime_max=runtime_max)
        if box.name != "none":
            for folder in grants.write:            # 要掛進去的可寫資料夾得先存在
                os.makedirs(folder, exist_ok=True)
        prefix, env = box.wrap(cli_prefix(m, view), env, cwd, grants)
        options = dict(cwd=cwd, name=m.name,
                       # 逾時一律不超過 SYNOX 的天花板（6 小時；ADR 0067「長工作」）
                       timeout=min(float(m.cli.get("timeout", 120)), link_jobs.HARD_MAX_S),
                       json_flag=m.cli.get("json_flag", "--json"),
                       env_extra=env or None, keep_env=keep_env)
        if quiet:
            return quiet_jobs.QuietCli(app.jobs, prefix, data_dir=config.data_dir, label=f"{m.name}.{quiet}",
                                       **options)
        return JsonCli(app.jobs, prefix, **options)

    def quiet_name(c: Optional[dict]) -> str:
        """這個指令宣告了 "log": false、而且是連接的本機服務 → 指令名；其他（含裝進來的工具）＝""（照舊留紀錄）。"""
        return str(c.get("name") or "") if pack.link is not None and quiet_jobs.is_quiet(c) else ""

    if pack.link is not None and any(quiet_jobs.is_quiet(c) for c in m.commands):
        quiet_jobs.purge(config.data_dir)          # 上次當掉或刪不掉留下來的輸出（正在跑的不碰）
    if any(outfiles.wants_files(c) for c in m.commands):
        outfiles.purge(config.data_dir)            # 回檔的輸出資料夾：上次當掉或刪不掉留下來的（正在用的不碰）

    def not_connected(user) -> str:
        """必填的 secret 還沒填：回一句話（空字串＝可以跑）。"""
        if not pack.secret_fields:
            return ""
        if pack.secrets is None or not pack.secrets.available:
            return f"🔌 {m.title} 要先連接，但保管箱沒有打開（python -m synox doctor 看原因）。"
        missing = pack.secrets.missing(m.name, pack.secret_fields, user)
        if not missing:
            return ""
        return (f"🔌 {m.title} 還沒連接：缺 {'、'.join(missing)}。"
                f"到網頁介面的工具頁，按這個 pack 的「連接」填（/web 拿登入連結；為了安全，不在聊天裡收）。")

    def say(api, chat_id, text):
        try:
            api.send_message(chat_id, text)
        except Exception:
            logging.exception("[PACKS] reply to %s failed", chat_id)

    def changed_files() -> str:
        """載入之後 pack 的檔案被換過（跟 packs.lock 對不上）：回一句人話、通知擁有者一次（空字串＝可以跑）。
        連接的本機服務（宣告或綁定變了）＝changed：同樣不執行、通知一次、說要在這台電腦重新核准。"""
        changes = pack.tampered_since_load()
        if not changes:
            return ""
        logging.error("[PACKS] %s changed after load, refusing to run: %s", m.name, changes)
        if pack.link is not None:
            from synox.packs import link as pack_link
            pack_link.notice_changed(app, config, m, changes)
            return pack_link.changed_text(m)
        _tamper_notice(app, config, m, changes)
        return tampered_text(m, changes)

    def make_submit(cmd: "service.ServiceCommand", stdin_template: Optional[str] = None):
        """stdin_template：pack.json commands[].stdin，例如 "{answers}"——這個欄位的內容走 stdin 給程式，
        不進 argv（日記正文、長文字；不會出現在程序清單與 log 的 argv 那一行）。"""
        kinds_of = {f["name"]: f.get("kind", "text") for f in by_name.get(cmd.name, {}).get("fields") or []}
        choices_of = {f["name"]: tuple(f.get("choices") or ()) for f in by_name.get(cmd.name, {}).get("fields") or []}
        via_stdin = set(_PLACEHOLDER.findall(stdin_template or ""))

        def ask_confirm(api, chat_id, user, raw_values, values, envelope, again: bool) -> None:
            """工具回 needs_confirm：出核准卡（why＝工具的 summary），按 ✅ 用同一組參數帶一次性憑證重跑。"""
            if again:                                   # 已經確認過的重跑又要確認：不再出卡（不會無限來回）
                say(api, chat_id, tool_confirm.AGAIN.format(name=cmd.name))
                return
            desk = app.extras.get("synox_approval_desk")
            node = nodes.get(cmd.name)
            if desk is None or node is None:
                say(api, chat_id, tool_confirm.NO_DESK.format(name=cmd.name))
                return
            gid = grants.issue(m.name, cmd.name, values, getattr(user, "tg_id", None),
                               tool_confirm.tool_token(envelope), app.timing.confirm_ttl)
            shown = [f"{k}={str(v)[:60]}" for k, v in raw_values.items() if k not in via_stdin and str(v).strip()]

            def rerun(api2, chat2, clicker, grant):
                submit(api2, chat2, clicker, raw_values, _grant=grant)

            try:
                desk.request(api, chat_id, user, node, shown, tool_confirm.summary_of(envelope), grant=gid,
                             rerun=rerun, header="⚠️ 要你確認才會做")
            except Exception:
                grants.discard(gid)
                raise
            mark = getattr(type(api), "mark_carded", None)     # 經 AI（CaptureApi）：這一輪停在這裡
            if callable(mark):
                mark(api)

        def submit(api, chat_id, user, values, _grant: str = ""):
            """_grant：只有核准卡按 ✅ 的重跑會給（kit.command、Forms、AI 都只傳四個參數，造不出來）。"""
            from synox import privacy
            # 隱私瀏覽（ADR 0078）：私人指令只在本人的隱私段裡跑；在隱私段裡跑的每個指令，輸出都不留在工作紀錄
            private_cmd = private_out.is_private(by_name.get(cmd.name))
            private_run = privacy.in_session(app, api)
            if private_run:
                privacy.touch(app, api)                 # 有動靜：閒置計時重來
            if private_cmd and not privacy.allowed_here(app, api, chat_id, user):
                if _grant:
                    grants.discard(_grant)
                from synox.privacy import texts as private_texts
                say(api, chat_id, private_texts.t("need", private_texts.lang_of()))
                return
            blocked = not_connected(user) or changed_files()
            if blocked:
                if _grant:
                    grants.discard(_grant)
                say(api, chat_id, blocked)
                return
            tool_path = nodes[cmd.name].path if cmd.name in nodes else f"{m.group}.{cmd.name}"
            if getattr(api, "via_ai", False) is not True:
                warning = health.manual_warning(app, tool_path, user)     # 人自己打：照常執行，前面多一行警告
                if warning:
                    say(api, chat_id, warning)
            raw_values = dict(values)
            ph = placeholders(m, config, user)
            if getattr(config, "mode", "personal") == "server":
                os.makedirs(ph["user_data_dir"], exist_ok=True)
            values = {k: gate4.normalize(kinds_of.get(k, "text"), v, choices_of.get(k, ())) for k, v in values.items()}
            user_id = getattr(user, "tg_id", None)
            for k, v in values.items():
                # kind: path：人打字也要在這個人的資料夾裡（AI 那條第 4 關本來就查；typed_check 不知道是誰）
                if kinds_of.get(k) == "path" and str(v or "").strip():
                    _full, problem = gate4.inside(ph["user_data_dir"], str(v).strip())
                    if problem:
                        if _grant:
                            grants.discard(_grant)
                        say(api, chat_id, f"❌ {cmd.name}：{k} 的路徑{problem}。")
                        return
            confirmed: Optional[str] = None
            if _grant:
                confirmed = grants.redeem(_grant, m.name, cmd.name, values, user_id)
                if confirmed is None:                   # 過期、用過、參數或人對不上：不執行
                    say(api, chat_id, tool_confirm.EXPIRED)
                    return
            # {prefs_file}（核心統一規劃 11.4）：只有這個工具宣告的鍵、這一次的值（擁有者自己的對話才帶 soul.md 的），
            # 寫成暫存 JSON；指令結束（finish）或啟動失敗就刪
            prefs_path = habits.write_prefs_file(config.data_dir, m.name, habits.values_for(app, pack, user, chat_id)) \
                if uses_prefs else ""
            if prefs_path:
                ph = dict(ph, prefs_file=prefs_path)
            # 回檔（commands[].files: true；ADR 0074）：這一次專用的輸出資料夾；容器裡跑的這一版不給（路徑對不上）
            out_dir = ""
            if outfiles.wants_files(by_name.get(cmd.name)) and sandbox.box_for(config, m).name != "container":
                try:
                    out_dir = outfiles.new_dir(config.data_dir)
                except Exception:
                    habits.remove_prefs_file(prefs_path)
                    raise
                ph = dict(ph, out_dir=out_dir)

            def release():
                """這一次的暫存（{prefs_file}、輸出資料夾）收掉；叫幾次都沒事。"""
                habits.remove_prefs_file(prefs_path)
                outfiles.remove(out_dir)
            # 長工作（commands[].events: true；只有連接的本機服務；ADR 0067「長工作」、packs/link_jobs.py）：
            # 一律背景跑、先回編號；有進度就延閒置期限，硬上限延不了；SYNOX 關掉一起收
            long_spec = (by_name.get(cmd.name) or {}) if pack.link is not None else {}
            long_job = link_jobs.is_long(long_spec)
            cancel_file = ""
            try:
                if long_job:
                    cancel_file = link_jobs.new_cancel_file(config.data_dir)
                    ph = dict(ph, cancel_file=cancel_file)
                box_view = boxed(ph)
                cli = make_cli(ph, user, confirmed, box_view,
                               runtime_max=link_jobs.limits_of(long_spec)[1] if long_job else None,
                               quiet=quiet_name(by_name.get(cmd.name)) or (cmd.name if private_run else ""),
                               private=private_run)
                view = box_view[1]                      # 容器裡跑：{user_data_dir} 這些是容器裡的路徑
                argv = build_argv(cmd.argv, {**values, **view})
                timeout = {"timeout": min(float(cmd.timeout), link_jobs.HARD_MAX_S)} if cmd.timeout else {}
                if stdin_template:
                    timeout["stdin"] = substitute(stdin_template, {**values, **view})
            except Exception:
                release()
                link_jobs.drop_cancel_file(cancel_file)
                raise
            done = bridge._started()

            def finish(reply):
                try:
                    runtime.ingest_envelope(app, m.name, reply.data, title=m.title)   # 信封的 status（選填）
                    if not reply.ok:
                        # 失敗信封 v1（health/failure.py）：正規化、截長、遮密鑰；記進隔離清單，經 AI 的改回 AI 一行 FAIL
                        failure = health.failures.from_cli_reply(reply)
                        kept = failure
                        if private_cmd:                    # 私人指令（ADR 0078）：原因只給人看，隔離清單只記類別
                            import dataclasses as _dc
                            kept = _dc.replace(failure, reason="", diag={}, remedy_summary="")
                        health.observe_failure(app, api, tool=tool_path, pack=m.name, failure=kept, user=user,
                                               tool_version=m.version)
                        say(api, chat_id, health.failures.user_text(failure, cmd.name))
                        return
                    health.observe_success(app, api, tool_path, user)
                    if private_cmd and tool_confirm.is_needs_confirm(reply.data):
                        say(api, chat_id, f"❌ {cmd.name}：私人指令不能要確認（ADR 0078），這次沒有做。")
                        return
                    if tool_confirm.is_needs_confirm(reply.data):
                        ask_confirm(api, chat_id, user, raw_values, values, reply.data, again=confirmed is not None)
                        return
                    # 摘要卡（commands[].card: true；ADR 0077、synox/cards.py）：信封的 "card" 拿出來（不進給人看的字、不給 AI）；
                    # 沒宣告的指令照舊（不動工具的輸出）
                    card_spec = pack_cards.pop(reply.data) if pack_cards.wants_card(by_name.get(cmd.name)) else None
                    # 信封的 "files"（ADR 0074）：不進給人看的字、不進給 AI 的結果；沒宣告 files 的指令一律不理
                    shown, file_spec = outfiles.split(reply.data)
                    try:
                        # SYNOX 自己攤平 JSON（SDK 的只會印「N 筆」）；信封的 "ai" 只給 AI，不進給人看的字
                        text = render.render(ai_result.for_people(shown))
                    except Exception as e:
                        text = f"⚠️ 服務回了結果，但顯示的時候出錯：{e}"
                    if card_spec is not None and not any(k in reply.data for k in ("message", "data")):
                        text = ""                            # 只回一張卡：不另外說「（沒有內容）」
                    if text:
                        say(api, chat_id, text)
                    if file_spec is not None:
                        if out_dir:
                            for line in outfiles.handle(api, chat_id, user, out_dir, file_spec, tool=tool_path):
                                say(api, chat_id, line)
                        else:
                            logging.info("[OUTFILES] %s returned files without a usable output folder", tool_path)
                            say(api, chat_id, "📎 這個工具回了檔案，但這個指令沒有宣告 \"files\": true"
                                              "（或在容器裡跑），檔案沒有送出。")
                    if card_spec is not None:
                        from synox import cards as cards_desk
                        for line in cards_desk.show(app, api, chat_id, user, pack, card_spec):
                            say(api, chat_id, line)
                    has, payload = ai_result.payload_of(reply.data)
                    note = getattr(type(api), "note_structured", None)
                    if has and callable(note):               # 經 AI（或核准卡之後）：AI 拿 message＋精簡 JSON（規劃 11.6）
                        note(api, text or "", ai_result.message_of(reply.data), payload)
                finally:
                    release()
                    done.set()

            # 連接的本機服務：同一個服務的 WRITE／DANGER 一次一個（排隊；READ 不限。ADR 0067 決定 6）
            serial = pack.link is not None and cmd.effect in (WRITE, DANGER)

            def call_and_finish():
                with privacy.quiet_logs(private_run):     # 隱私瀏覽：[JOBS] started 那一行不印 argv（ADR 0078）
                    _call_and_finish()

            def _call_and_finish():
                try:
                    if serial:
                        from synox.packs import link as pack_link
                        busy = link_jobs.manager(app).busy_text(m.name, m.group)
                        if busy:                         # 長工作占著寫入：直接說，不排隊等好幾個小時
                            release()
                            say(api, chat_id, busy)
                            done.set()
                            return
                        with pack_link.lock_for(pack):
                            reply = cli.call(*argv, **timeout)
                    else:
                        reply = cli.call(*argv, **timeout)
                except Exception:
                    release()
                    raise
                finish(reply)

            try:
                if long_job:
                    from synox.packs import link as pack_link

                    def cleanup():
                        release()
                        done.set()
                    with privacy.quiet_logs(private_run):
                        _job, text = link_jobs.manager(app).start(
                            pack=m.name, group=m.group, command=cmd.name, cli=cli, args=argv, stdin=timeout.get("stdin"),
                            spec=long_spec, api=api, chat_id=chat_id, user=user, finish=finish, cleanup=cleanup,
                            write_lock=pack_link.lock_for(pack) if serial else None, cancel_file=cancel_file,
                            output_alive=pack_link.output_alive_on(config.data_dir, m.name))
                    say(api, chat_id, text)
                    return
                if cmd.background and serial:
                    say(api, chat_id, f"⏳ {cmd.name} 開始了，做完通知你。")
                    app.tasks.run(call_and_finish, name=f"pack-{m.name}-{cmd.name}")
                    return
                if cmd.background:
                    say(api, chat_id, f"⏳ {cmd.name} 開始了，做完通知你。")
                    with privacy.quiet_logs(private_run):
                        cli.start(*argv, on_done=finish, **timeout)
                    return
                if getattr(api, "via_ai", False) is True or getattr(api, "sync_result", False) is True:
                    # 經 AI 呼叫（agent 的 CaptureApi）：同步跑完，回覆被攔下來當工具結果交回 AI
                    # （loop 再包 nonce 分隔符）。AI 那一輪本來就在 app.tasks 上，不會卡住收訊。
                    # sync_result：AI 發的核准卡按 ✅ 之後（agent/capture.CardRunApi，已經在 app.tasks 上）——結果要交回 AI。
                    call_and_finish()
                    return
                typing = getattr(api, "typing", None)
                if callable(typing):
                    typing(chat_id)
                app.tasks.run(call_and_finish, name=f"pack-{m.name}-{cmd.name}")
            except Exception:
                release()     # 沒跑起來（finish 不會被叫）：暫存檔照樣收掉
                raise
        return submit

    def panel_route(c: dict):
        def fn(user, timeout: Optional[float] = None):   # Web UI 面板的 GET：在網頁的請求執行緒上跑（等它結束）
            blocked = not_connected(user) or changed_files()
            if blocked:
                return {"ok": False, "error": blocked}
            ph = placeholders(m, config, user)
            box_view = boxed(ph)
            # timeout：摘要卡（ADR 0060）給一個短的期限，子程序到了就被 JobRunner 收掉；面板照舊用 cli.timeout
            limit = {} if timeout is None else {"timeout": float(timeout)}
            cli = make_cli(ph, user, None, box_view, quiet=quiet_name(c))
            reply = cli.call(*build_argv(c.get("argv") or [], box_view[1]), **limit)
            return reply.data if reply.ok else {"ok": False, "error": reply.error}
        fn.synox_takes_timeout = True          # web/glance.py 看到這個才傳 timeout（python pack 的 fn 只收 user）
        return fn

    for route, target in (m.web.get("routes") or {}).items():
        pack.web_route(route, panel_route(by_name[target]))

    meta = app.extras.setdefault("synox_tool_meta", {})
    for c in m.commands:
        kinds = {f["name"]: f.get("kind", "text") for f in c.get("fields") or []}
        fields = [Field(f["name"], f.get("ask", f["name"]), required=bool(f.get("required")),
                        default=default_text(f.get("default")), choices=tuple(f.get("choices") or ()),
                        check=gate4.typed_check(kinds.get(f["name"], "text"), tuple(f.get("choices") or ())))
                  for f in c.get("fields") or []]
        cmd = service.ServiceCommand(c["name"], c["argv"], c.get("summary", c["name"]), fields=fields,
                                     effect=EFFECTS.get(str(c.get("effect", "read")).lower(), READ),
                                     background=bool(c.get("background")), default=bool(c.get("default")),
                                     timeout=c.get("timeout"))
        safe_fields = [service._no_dash(f) for f in fields]
        stdin_template = c.get("stdin") if isinstance(c.get("stdin"), str) else None
        if any(f.fresh_code for f in fields):
            # 要驗證碼的走 SDK Forms（碼永遠最後問、收到就驗）
            node = app.forms.leaf(pack.group, cmd.name, make_submit(cmd, stdin_template), cmd.summary,
                                  fields=safe_fields, effect=cmd.effect, default=cmd.default, ai=c.get("ai") is not False)
        else:
            # 其他的跟內建 pack 一樣「照位置填、key=value 補、選填不追問」：/cashbook 120 午餐 直接存
            # （SDK Forms 會停下來問「要補充這些嗎？」，手機上多一輪、下一句指令還會把它打斷）。
            # 照位置填幾個：pack.json 的 commands[].positional；沒寫＝必填的個數。
            n_required = sum(1 for f in fields if f.required)
            try:
                n_pos = int(c.get("positional", n_required))
            except (TypeError, ValueError):
                n_pos = n_required
            submit = make_submit(cmd, stdin_template)
            node = kit.command(pack.group, cmd.name, lambda api, chat_id, user, values, _s=submit: _s(api, chat_id, user, values),
                               cmd.summary, fields=safe_fields, positional=max(0, min(n_pos, len(safe_fields))),
                               effect=cmd.effect, default=cmd.default, ai=c.get("ai") is not False)
        nodes[cmd.name] = node
        if private_out.is_private(c):                 # 私人指令（ADR 0078）：只給人與 AI（隱私段裡）；排程、手機入口、背景都不行
            from synox import guard
            gate = guard.of(app)
            if gate is not None and gate.scope is not None:
                gate.scope.restrict(node.path, callers=private_out.CALLERS_OK)
        positional = [n for n in kinds if f"{{{n}}}" in c.get("argv", [])]
        # commands[].confirm：AI 呼叫前先送確認卡（effect 照寫的算；agent/loop.py 看這個）
        meta[node.path] = {"argv": True, "positional": positional, "kinds": kinds, "confirm": c.get("confirm") is True,
                           # commands[].private：私人輸出（ADR 0078；agent/loop.py、privacy.node_private 看這個）
                           "private": private_out.is_private(c),
                           # commands[].ai.scenario：給 AI 的使用情境（agent/tools.description；docs/adr/0013）
                           "scenario": scenario_of(c),
                           # 網頁工具頁的表單說明（pack.json fields[].help；只給人看，不進 AI 的 schema）
                           "help": {f["name"]: f["help"] for f in c.get("fields") or []
                                    if isinstance(f.get("help"), str) and f["help"].strip()}}
    if pack.link is not None and any(link_jobs.is_long(c) for c in m.commands):
        link_jobs.install_leaves(app, pack)        # /<群組>_jobs、/<群組>_cancel_job（ADR 0067「長工作」）


def tampered_text(m: Manifest, changes: List[str]) -> str:
    listing = "、".join(changes[:5]) + ("…" if len(changes) > 5 else "")
    return (f"⚠️ {m.title} 的檔案在載入之後被改過了（{listing}），跟安裝時核准的不一樣，為了安全這次不執行；已經通知擁有者。"
            f"如果是擁有者自己改的，在電腦上跑 python -m synox packs lock --approve {m.name} 重新核准後重新載入。")


def _install_connector(app, pack: Pack) -> None:
    m = pack.manifest

    def status(api, chat_id, user, args):
        api.send_message(chat_id, f"🔌 {m.title} 還沒接上（SYNOX v0 只登記 connector，不連外）。\n"
                                  f"接法的設計寫在這個 pack 資料夾的 README.md（{os.path.basename(m.folder)}）。")

    pack.group.leaf("status", status, "還沒接上（打了看說明）", default=True, ai=False)


def _install_mcp(app, pack: Pack) -> None:
    """mcp.transport=stdio／http：真的連（packs/mcp.py：每個 (pack, 使用者) 一條連線——stdio 是長駐子程序、
    http 是遠端 MCP（packs/mcp_http.py）；tools_allow 的工具變成葉節點）。沒寫 transport（只有 url）：照舊只登記。"""
    m = pack.manifest
    if m.mcp_connected:
        from synox.packs import mcp
        if m.mcp_stdio:
            refuse_blocked_argv(m)
        mcp.install(app, pack)
        return
    allow = "、".join(m.mcp.get("tools_allow") or [])

    def status(api, chat_id, user, args):
        api.send_message(chat_id, f"🔌 {m.title} 是 MCP 連接器，這一版只登記、還沒接上。\n允許的工具：{allow}")

    pack.group.leaf("status", status, "還沒接上（打了看說明）", default=True, ai=False)


def _tamper_notice(app, config, m: Manifest, changes: List[str]) -> None:
    """竄改只通知擁有者一次（同一份差異）。"""
    try:
        fp = pack_lock.fingerprint(changes, pack_lock.hash_files(m.folder))
        if not pack_lock.first_notice(config.data_dir, m.name, fp):
            return
        listing = "\n".join(f"• {c}" for c in changes[:20])
        notify.owner(app, f"⚠️ pack「{m.title}」（{m.name}）的檔案跟安裝時核准的不一樣，這次沒有載入：\n{listing}\n"
                         f"如果是你自己改的，在電腦上跑 python -m synox packs lock --approve {m.name} 重新核准。",
                     kind="safety", level="warn")
    except Exception:
        logging.exception("[PACKS] tamper notice for %s failed", m.name)


# SYNOX 系統指令佔住的群組名 → 撞到的 pack 給人看的一句話（例如 remind＝⏰ 提醒（系統），schedule/commands.py 在載入 pack 之前登記）。
SYSTEM_GROUPS_KEY = "synox_system_groups"


def system_group_problem(app, m: Manifest) -> str:
    """pack 的群組是系統指令的名字 → 一句說明（狀態 incompatible、不載入，不算壞掉）；不是 → ""。"""
    owned = (getattr(app, "extras", None) or {}).get(SYSTEM_GROUPS_KEY) or {}
    return owned.get(m.group.split(".")[0], "")


def _dependency_order(found: List[tuple]) -> List[tuple]:
    """[(folder, manifest 或 ManifestError)…]（已照 kind、order、名字排好）→ 相依的工具（requires.packs）排在用它的前面；
    其他維持原本的順序。互相依賴（繞圈）的照原本的順序，載入時會說缺什麼。"""
    from synox.packs.manifest import required_packs
    names = {m.name for _f, m in found if isinstance(m, Manifest)}

    def deps(m) -> List[str]:
        try:
            return [n for n, _spec in required_packs(m.requires) if n in names and n != m.name]
        except ValueError:
            return []

    out: List[tuple] = []
    placed: set = set()
    pending = list(found)
    while pending:
        progressed = False
        for entry in list(pending):
            m = entry[1]
            if not isinstance(m, Manifest) or all(d in placed for d in deps(m)):
                out.append(entry)
                pending.remove(entry)
                if isinstance(m, Manifest):
                    placed.add(m.name)
                progressed = True
        if not progressed:                     # 繞圈：剩下的照原本的順序
            out += pending
            break
    return out


def _read_all(dirs) -> List[tuple]:
    found: List[tuple] = []
    for folder in discover(dirs):
        try:
            found.append((folder, read(folder)))
        except ManifestError as e:
            found.append((folder, e))

    def key(entry) -> tuple:
        folder, m = entry
        if not isinstance(m, Manifest):
            return (2, 0, folder)
        try:
            order = int(m.raw.get("order", 100))
        except (ValueError, TypeError):
            return (2, 0, folder)
        return (0 if m.kind not in ("connector", "mcp") else 1, order, m.name)
    return _dependency_order(sorted(found, key=key))


def agent_trust_reason(config, m: Manifest) -> str:
    """agent.always／load=always 只給核心信任（packs.lock 的 trust；沒鎖＝出廠的才算核心）或鎖裡記著「✅ 官方」簽章的
    （ADR 0028；鎖是安裝時驗過才寫的）：其他 → 一句話（不載入）。"""
    from synox.packs.manifest import agent_trust_problem
    if not (m.agent or {}).get("always") and (m.agent or {}).get("load") != "always":
        return ""
    data_dir = getattr(config, "data_dir", "") or ""
    signature = pack_lock.signature_of(pack_lock.entry(data_dir, m.name) if data_dir else None)["status"]
    return agent_trust_problem(m, sandbox.trust_of(data_dir, m), signature)


UNACCEPTED = "unaccepted"


def warnings_reason(config, m: Manifest) -> "Optional[tuple]":
    """標記警告（ADR 0041）在載入時的關：(status, detail) 或 None（可以載入）。
    - 鎖裡記著「✅ 官方」簽章，pack 又標了 vendor_no_security_guarantee → ("rejected", 原因)
    - pack 有警告、鎖裡的 accepted_warnings 沒有全部確認 → ("unaccepted", 原因＋怎麼確認)
    沒有警告的 pack 一律 None（舊 pack 行為不變）。出廠的（BUNDLED，空的）沒有鎖：一樣要確認，所以也不載入。"""
    if not m.warnings:
        return None
    data_dir = getattr(config, "data_dir", "") or ""
    record = pack_lock.entry(data_dir, m.name) if data_dir else None
    bad = packwarn.official_problem(m, pack_lock.signature_of(record)["status"])
    if bad:
        return "rejected", bad
    missing = packwarn.unaccepted_codes(m, packwarn.accepted_of(record))
    if missing:
        listing = "；".join(packwarn.line(w) for w in m.warnings if w["code"] in missing)
        flags = " ".join(f"--accept-warning {c}" for c in missing)
        return UNACCEPTED, (f"這個工具標了警告，你還沒確認，所以沒有啟用（{listing}）。看過、決定要用：重新從安裝頁裝一次並勾選，"
                            f"或在電腦上跑 `python -m synox packs lock --approve {m.name} {flags}`")
    return None


def _isolation(config, m: Manifest) -> dict:
    """帶警告的 pack 的「這台實況」（ADR 0041 S1）；沒有警告＝{}。算不出來也不擋載入。"""
    if not m.warnings:
        return {}
    try:
        return sandbox.isolation_note(config, m)
    except Exception:
        logging.exception("[PACKS] %s: isolation note failed (ignored)", m.name)
        return {}


def data_upgrade_problem(config, m: Manifest, vault=None, lock_state: str = "", runner=None) -> str:
    """工具宣告了 data_schema（ADR 0044）：載入前把它的資料升到這一版（synox/datastore/packdata.py）。
    ""＝可以載入；否則一句人話（升級失敗已還原、缺步驟、資料比工具新）。python 的 migrations 照 packs.lock 對過才執行。"""
    if not getattr(m, "data_schema", None):
        return ""
    from synox.datastore import packdata
    locked = None
    if lock_state == pack_lock.LOCKED:
        locked = pack_lock.files_of(pack_lock.entry(config.data_dir, m.name))
    result = packdata.ensure(m, config, vault, locked=locked, runner=runner)
    if result.action == "upgraded":
        logging.info("[PACKS] %s: data upgraded %s -> %s", m.name, result.before, result.after)
    return "" if result.ok else f"資料沒有升級成功，先不載入：{result.message}"


def load_all(app, config, vault=None, dirs=PACK_DIRS) -> LoadReport:
    from synox.agent import index as agent_index
    report = LoadReport()
    packs: List[Pack] = app.extras.setdefault("synox_packs", [])
    secret_store = pack_secrets.PackSecrets(vault, server=getattr(config, "mode", "personal") == "server")
    app.extras["synox_pack_secrets"] = secret_store
    agent_index.ensure_core(app)               # 系統層（提醒、排程、通知）先登記：requires.system 對它們
    systems = agent_index.system_names(app)
    loaded = {p.manifest.name: p.manifest.version for p in packs}
    for folder, m in _read_all(dirs):
        if isinstance(m, ManifestError):
            report.items.append(PackStatus(os.path.basename(folder), folder, "invalid", str(m)))
            logging.error("[PACKS] %s: %s", folder, m)
            continue
        item = PackStatus(m.name, folder, "loaded", kind=m.kind, version=m.version,
                          warnings=packwarn.for_agent(m.warnings), warning_problems=list(m.warning_problems),
                          isolation=_isolation(config, m))
        report.items.append(item)
        if not config.pack_enabled(m.name):
            item.status = "disabled"
            continue
        item.lock, changes = pack_lock.verify(config.data_dir, m.name, folder)
        if item.lock == pack_lock.UNLOCKED and not is_bundled(m):
            # 沒有 packs.lock 那一筆＝沒有經過安裝頁（手放進 packs/、packs.dirs 指過去的）：不載入、不定義群組（ADR 0028 §4）
            item.status, item.detail = UNAPPROVED, unapproved_text(m, folder, dirs)
            logging.warning("[PACKS] %s has no packs.lock entry (not installed through the install page): not loaded",
                            m.name)
            _unapproved_notice(app, config, m, folder)
            continue
        record = pack_lock.entry(config.data_dir, m.name)
        linked = pack_lock.is_linked(record)
        if linked:
            # 連接的本機服務（ADR 0039、0067）：提權、收緊表、宣告資料夾或綁定變了（changed）＝不載入
            from synox.packs import link as pack_link
            gate = pack_link.load_gate(app, config, m, folder, record, item.lock, changes)
            if gate:
                item.status, item.detail = gate
                continue
        too_old = synox_problem(m)                 # requires.synox：版本不合就不載入
        if too_old:
            item.status, item.detail = "incompatible", too_old
            continue
        system_owned = system_group_problem(app, m)    # 例：舊的 remind 工具（提醒已經是系統指令）
        if system_owned:
            item.status, item.detail = "incompatible", system_owned
            continue
        missing = missing_requirements(m, config)
        if missing:
            item.status, item.detail = "missing", f"缺 {missing}"
            continue
        lacking = agent_index.dependency_problems(m, loaded, systems)    # requires.packs／requires.system（ADR 0030）
        if lacking:
            item.status, item.detail = "missing", "缺 " + "、".join(lacking)
            logging.warning("[PACKS] %s not loaded, missing: %s", m.name, "; ".join(lacking))
            continue
        no_env = envs.env_problem(m, config.data_dir)   # runtime.python／node=auto 的環境沒建好、沒有 node
        if no_env:
            item.status, item.detail = "missing", no_env
            continue
        if m.kind != "theme" and app.registry.node(m.group) is not None:
            item.status, item.detail = "error", f"群組 {m.group} 已經被別的 pack 用了"
            continue
        use_vault = m.storage == "vault"
        if use_vault and vault is None:
            item.status, item.detail = "error", "這個 pack 要保管箱（storage=vault），但保管箱沒有打開"
            continue
        if item.lock == pack_lock.TAMPERED:
            item.status, item.detail = "tampered", "檔案跟核准時不一樣：" + "、".join(changes[:10])
            logging.error("[PACKS] %s tampered: %s", m.name, changes)
            _tamper_notice(app, config, m, changes)
            continue
        untrusted = agent_trust_reason(config, m)       # 第三方寫了 agent.always／load=always＝不載入
        if untrusted:
            item.status, item.detail = "rejected", untrusted
            logging.error("[PACKS] %s rejected: %s", m.name, untrusted)
            continue
        warned = warnings_reason(config, m)             # 標記警告（ADR 0041）：官方＋警告＝rejected；沒確認＝unaccepted
        if warned:
            item.status, item.detail = warned
            logging.warning("[PACKS] %s not loaded (%s): %s", m.name, item.status, item.detail)
            continue
        if m.kind == "theme":                    # 外觀包：沒有程式、不進指令表；網頁「設定 → 外觀」套用（synox/theme）
            item.detail = "外觀包：到「設定 → 外觀」套用"
            continue
        blocked = data_upgrade_problem(config, m, vault if use_vault else None, item.lock)
        if blocked:                              # 資料升級（ADR 0044）：工具的程式第一次跑之前；失敗／資料比工具新＝不載入
            item.status, item.detail = "error", blocked
            logging.error("[PACKS] %s not loaded (data): %s", m.name, blocked)
            continue
        server = getattr(config, "mode", "personal") == "server"
        store = PackStore(m.name, config.data_dir, vault if use_vault else None, per_user=server)
        pack = Pack(m, store, app, config.data_dir, config=config,
                    secret_fields=pack_secrets.managed_fields(m), secrets=secret_store)
        if item.lock == pack_lock.LOCKED:
            record = record or {}
            pack.locked_files = pack_lock.files_of(record)
            pack.live = pack_lock.live_check(record, folder)
            if linked:
                pack.link = dict(record["link"])
        group_rules = {**pack_group_policy(app, config, m, server), **surface_policy(m)}
        boxed_out = sandbox.restricted_reason(config, m)   # 要沙盒卻沒有真隔離 → 只給擁有者（PERM-7）
        boxed_out = boxed_out or trust_reason(config, m)   # 伺服器版第三方 python pack → 只給擁有者（PERM-8）
        if boxed_out:
            group_rules = {**group_rules, "owner_only": True}
            item.detail = boxed_out
        # /help 的那一頁標題帶穩定度（「💰 記帳（🧪 alpha）」）；網頁、AI 用的是 manifest.title，不受影響
        app.registry.define_group(m.group, help_title(m), m.summary, **group_rules)
        try:
            {"python": _install_python, "cli": _install_cli, "connector": _install_connector,
             "mcp": _install_mcp}[m.kind](app, pack)
            shared_write_admin(app, m, server)
        except Exception as e:
            logging.exception("[PACKS] %s failed to install", m.name)
            _drop_group(app.registry, m.group)
            if m.kind == "python":
                pkgload.forget(m.name)             # 不留半套模組（多檔工具的子模組也清掉）
            item.status, item.detail = "error", f"{type(e).__name__}: {e}"
            continue
        apply_scope(app, m)
        try:                                   # 白話與範例 → synox_tool_meta（跑不動的範例丟掉、doctor 報；/help、網頁用）
            help_examples.attach(app, pack)
        except Exception:
            logging.exception("[PACKS] %s: help examples not attached (ignored)", m.name)
        if m.registered_only:
            item.status = "connector"
        packs.append(pack)
        loaded[m.name] = m.version
    app.extras["synox_pack_report"] = report
    try:                                       # 工具登記索引（agent/index.py）：記憶體一份、data/agent_index.json 一份
        agent_index.build(app, config, packs)
    except Exception:
        logging.exception("[PACKS] agent index not built (ignored)")
    from synox import runtime
    runtime.sync_automations(app)              # pack.json 的 schedule／on 重排（ADR 0061；第一次載入時還沒有 runtime＝什麼都不做）
    return report
