# ADR 0049：AI 對話記憶存檔（重開不會忘）

- 日期：2026-12-04
- 狀態：**已實作**（2026-12-04，分支 `feat/ai-memory-store`；見文末「實作備註」）。原本：提案（契約定稿），分支 `docs/agent-kernel-adr`
- 待決題（已選建議）：沒有保管箱時**不存檔**（只在記憶體）；`agent.memory_days` 預設 **30**。
- 基準：分支 `main`，commit `6bb79e3`（**已查證**，只讀：`src/synox/agent/loop.py` 的記憶那一段 225–309 行、`src/synox/web/chats.py`、
  `src/synox/web/server.py` 的 `_forget_thread`、`src/synox/vault/vault.py`、`src/synox/datastore/`）。
- 相關：[0044](0044-data-versions-and-migrations.md)（資料版本與遷移）、[0038](0038-wake-ai-after-card.md)（卡片結果的記號）、
  [0021](0021-vlm-vision.md)（圖只有文字替身）、[0001](0001-runtime-loop-heartbeat-mother-session.md) §4（常駐助理讀「最近那段對話」）、
  [0048](0048-turn-kernel.md)（`agent` 設定區塊、一輪的收尾）。

## 背景

現在（`loop.py` 第 10 行的說明、`docs/AGENT.md`「已知限制」第一條）：AI 的對話記憶 `AgentLoop.history` 只在記憶體，
每段對話留最近 `llm.history_turns`（預設 6）輪的「人話 → 最後回答」，**SYNOX 一重開就全忘**。
跨好幾輪的事（今天交代、明天接著做）做不下去；網頁的對話紀錄存了（`data/web_chats/`），但那是畫面，不是 AI 的記憶，
於是畫面上看得到前文、AI 卻不記得。前身專案的對話一直是存檔的。

已經有、要守住的語意：

| 語意 | 在哪 |
|---|---|
| 記憶的鍵：私訊＝這個人；群組＝(群組, 這個人)；網頁每一段對話＝(這個人, `thread:<段>`)；頻道 AI＝頻道 | `memory_key`、`RoomAgent.memory_key` |
| 只記「人話 → 最後回答」，不留工具的中間過程；記多少輪＝`history_turns` | `remember` |
| 圖只有文字替身（`vision.placeholder`）；網頁附件只記檔名；引用只記一行記號 | `_turn_body` 787–794、`_image_turn` |
| 核准卡的結果在記憶裡是記號 `〔卡片結果 <16 hex>〕`，組訊息時才換成包好分隔符的字 | `note_card`、`_expand`、`wake.MARK_RE` |
| `/ai_reset`：忘掉這裡的記憶，回幾輪 | `agent/__init__.py` `cmd_reset` → `reset` |
| 網頁「＋新對話」：新的一段從乾淨的記憶開始 | `web/server.py` `/api/chats`（新段＝新鍵） |
| 被「最多 30 段」擠掉、徹底刪除：AI 對那一段的記憶一起忘掉 | `ChatStore.on_drop` → `_forget_thread` → `reset` |
| 封存不動記憶 | `chat_keeping` |
| 常駐助理看「這個人最近有動靜的那一段」 | `latest_history` ← `runtime/heartbeat.py` |

## 決定

| # | 題目 | 決定 |
|---|---|---|
| 1 | 存哪裡 | `data/agent_memory/<人的 id>.json.enc`：**一個人一個檔**，裡面是他每一段對話的記憶。跟網頁對話紀錄同一種放法（`vault.for_user(id).at(<data>/agent_memory)`） |
| 2 | 加密 | **一律用保管箱、用那個人自己的金鑰**。沒有保管箱（金鑰壞了、換了電腦打不開）＝**不存檔**，照現在只在記憶體，doctor 一行說明。不寫明文的退路 |
| 3 | 存什麼 | 每段：最後寫入的時間、訊息（只有 user／assistant 兩種、只有字）。另外存這個人的記憶還在引用的卡片結果（記號 → 結果）。**圖、附件內容、引用原文、工具中間過程都不存**（本來就不在記憶裡） |
| 4 | 輪數上限 | 照舊 `llm.history_turns`（每段最多幾輪），讀檔時也照現在的設定裁；一個人最多 `MAX_KEYS = 64` 段（超過的丟最久沒動的）；`agent.memory_days`（預設 30）天沒動的段讀寫時丟掉，0＝不丟 |
| 5 | 什麼時候寫 | 一輪結束（`_close_turn`）時把這個人的檔寫一次；核准卡結果、叫醒的記號（`note`／`note_card`，可能在按鈕的執行緒上）**排到背景**寫（`app.tasks`，同一個人併成一次）；忘掉（`reset`）**當場**寫 |
| 6 | 什麼時候讀 | 懶讀：第一次碰到某個人的記憶（組訊息、`remember`、`reset`、`latest_history`）才讀他的檔，整份放進 `history`，之後只在記憶體讀 |
| 7 | 檔壞了 | 解不開／不是 JSON／形狀不對：檔改名 `<檔名>.corrupt-<時間>` 留證據、這個人從空的記憶開始、WARNING 一行；**絕不讓 SYNOX 起不來、絕不讓一輪壞掉** |
| 8 | 版本 | `schema_version: 1`；`datastore` 登記一條 `Chain("agent_memory", current=1)`，0→1 只補版本號；讀的時候經 `upgrade_file(…, VaultCodec(那個人的保管箱))`（有備份、有鎖、太新就不讀不寫） |
| 9 | 頻道 AI | **不存檔**（公開頻道、很多人共用一份；照舊只在記憶體） |
| 10 | 開關 | `agent.persist_memory`（預設 `true`）。關掉＝完全照現在（不讀、不寫任何檔） |

## 為什麼不選別的

- **一段對話一個檔**：網頁一個人最多 30 段，檔案數暴增，而且「這個人最近有動靜的那一段」要掃全部檔。一個人一個檔跟 `web_chats` 同一種形狀，用同一把個人金鑰。
- **沒有保管箱時存明文（`web_chats` 的退路）**：記憶裡有卡片結果（工具的輸出，可能有帳目、行程、個人資料），比畫面上的字更敏感；
  而且沒有保管箱多半是金鑰出問題的時候，那時本來就該少寫。退回「只在記憶體」＝今天的行為，不會更差。
- **整份 `history` 存成一個檔**：伺服器版每個人的記憶要用自己的金鑰，也要能只刪一個人。
- **每次 `remember` 都當場寫**：保管箱每次存檔都換新 salt、跑一次 scrypt（`vault.py` 的說明），在按鈕的執行緒上做會卡住收訊。
  一輪的收尾本來就在背景執行緒（`app.tasks`），在那裡寫；按鈕來的排到背景。
- **把網頁對話紀錄當成 AI 記憶**：畫面上有按鈕、通知、工具輸出、被編輯過的字，跟「人話 → 最後回答」不是同一個東西；而且 Telegram、Discord 沒有那份紀錄。
- **不設天數上限**：以前重開就沒了，等於自然過期；存檔之後要有一個上限，免得很久以前的一句話一直跟著。30 天可以改，0＝永遠留（輪數上限照樣有）。
- **`_wakes`（連續叫醒幾次）也存**：那是防迴圈的計數，重開歸零最多多叫醒 3 次，存它沒有好處。

## 契約

### 1. 新模組 `src/synox/agent/memory.py`

```python
FOLDER = "agent_memory"
MAX_KEYS = 64
MEMORY = Chain("agent_memory", current=1, title="AI 對話記憶 agent_memory")   # synox.datastore.migrate.Chain

@MEMORY.step(0)
def _memory_0_to_1(data: dict) -> dict:
    """1 版＝0 版加上 schema_version。keys／card_results 不是物件的當作空的。"""

def key_name(key, person: int) -> str:
    """記憶鍵 → 檔裡的名字：key == person → "dm"；(chat, "thread:<段>") → "thread:<段>"；(chat, person) → f"chat:{chat}"。
    其他（頻道的負號 id、對不上 person 的）→ ValueError（不存）。"""

def key_of(name: str, person: int):
    """反過來；看不懂的名字 → None（讀檔時跳過那一段）。"""

def person_of(key) -> Optional[int]:
    """這份記憶屬於誰：int → 它自己；(chat, "thread:…") → chat；(chat, uid) → uid。頻道（負號 int）→ None（不存檔）。"""

class MemoryStore:
    def __init__(self, data_dir: str, vault, *, history_turns: int, days: int, clock=time.time): ...
    @property
    def enabled(self) -> bool                     # 有保管箱才是 True
    def load(self, person: int) -> Tuple[Dict[object, List[Message]], Dict[object, float], Dict[str, str]]:
        """(每段的訊息, 每段最後寫入的時間, 卡片結果)。沒有檔＝三個空的。壞檔＝改名、記 log、三個空的。
        太新（TooNewError）＝記 log、三個空的，而且這個人這次執行**不寫**（frozen）。讀完照 history_turns、days、MAX_KEYS 裁。"""
    def save(self, person: int, history: Dict[object, List[Message]], touched: Dict[object, float],
             card_results: Dict[str, str]) -> bool:
        """只寫屬於 person 的段；卡片結果只寫這些段還引用到的記號。寫的永遠是目前格式（MEMORY.upgrade_data）。
        frozen 的人、沒有保管箱 → 不寫回 False。寫失敗 → 記 log 回 False（不往外丟）。全部段都空了＝刪掉檔。"""
```

### 2. 檔案格式（v1，保管箱裡解開之後的 JSON）

```json
{
  "schema_version": 1,
  "person": 42,
  "keys": {
    "dm":        {"touched": 1764838502.1, "messages": [{"role": "user", "content": "…"}, {"role": "assistant", "content": "…"}]},
    "thread:c3": {"touched": 1764838000.0, "messages": [...]},
    "chat:-1001": {"touched": 1764830000.0, "messages": [...]}
  },
  "card_results": {"0123456789abcdef": "給 AI 的卡片結果（已經是工具的資料，組訊息時才包分隔符）"}
}
```

- `messages`：`role` 只收 `"user"`／`"assistant"`（其他的那一則丟掉）；`content` 是字串。不存 `images`、`tool_calls`、`tool_call_id`、`name`（記憶裡本來就不會有；存的時候也只取這兩欄）。
- 讀的時候：`person` 跟檔名不同＝當壞檔（不讀別人的記憶）。`messages` 長度是奇數或角色不是一問一答交錯＝只留最後完整的那幾對。

### 3. `AgentLoop` 的改動

```python
self.memory: Optional[MemoryStore] = None      # agent.persist_memory 開而且有保管箱才建（install／set_adapter）；RoomAgent 永遠 None
self._loaded: Set[int] = set()                  # 讀過檔的人
self._dirty: Set[int] = set()                   # 要寫的人
```

- `_ensure(person)`：`self.memory` 有而且 `person not in self._loaded` ＝ `load(person)`，把結果**合併**進 `self.history`／`self._touched`／`self._card_results`
  （記憶體裡已經有的段以記憶體為準：同一次執行剛寫的比檔新），記進 `_loaded`。下面幾個地方開頭叫它（`person_of(key)` 是 None 就跳過）：
  `remember`、`reset`、`_turn_body` 讀 `self.history[...]` 之前（`_prepare`）、`latest_history`（user_id 就是 person）。
- `remember(...)`：照舊改記憶體，另外 `self._dirty.add(person)`。**記憶體裡的內容、裁切規則一字不改。**
- `note`／`note_card`（可能在按鈕的執行緒）：照舊，然後 `_save_soon(person)`：`app.tasks.run(lambda: self._flush(person), name="agent-memory")`，
  同一個人已經排了就不再排。
- `_close_turn`（[0048](0048-turn-kernel.md) §2）：這一輪的 person 在 `_dirty` ＝ 當場 `_flush(person)`（一輪的收尾在背景執行緒，可以等 scrypt）。
- `reset(...)`：照舊拿掉記憶體的那一段、回幾則，然後**當場** `_flush(person)`；那一段引用的卡片結果在寫檔時自然不會被寫進去
  （`save` 只寫還被引用的記號）。所以 `/ai_reset`、網頁被擠掉、徹底刪除之後，**那一段的字不在檔裡了**。
- `_flush(person)`：拿這個人的鎖（`self._mem_locks[person]`）→ `memory.save(...)` → 成功才從 `_dirty` 拿掉。
- 換 AI 來源（`set_adapter` 只換 adapter）不動記憶；`agent.persist_memory` 在設定頁從開改成關：`self.memory = None`，**檔不刪**（要刪用 `/ai_reset` 或刪檔）；
  從關改成開：之後碰到的人才讀檔（記憶體裡的段以記憶體為準）。

### 4. 版本與遷移（ADR 0044、`docs/data-migrations.md`）

- `MemoryStore.load` 先 `upgrade_file(path, MEMORY, VaultCodec(person_vault))`（沒有檔＝`missing`，跳過）：有舊版就備份到
  `data/agent_memory/_migration_backups/`、在記憶體跑完步驟、原子寫回、重讀驗證；太新＝`too_new`，不讀不寫（frozen）；失敗＝原檔不動、這個人從空的開始、frozen。
- 寫的地方一律 `MEMORY.upgrade_data(data)` 再存（寫出去永遠是目前版本）。
- 實作時在 `docs/data-migrations.md` 盤點表加一行：`D/agent_memory/<id>.json.enc`｜保管箱｜`schema_version`｜物件｜agent/memory｜使用者資料｜✅（讀時升級）。
- 這種檔一個人一個、用各自的金鑰，所以**不放進** `datastore/core.py` 的 `DATA_FILES`（啟動時的整批升級拿不到每個人的金鑰）；改在讀的時候升（同一個 `upgrade_file`）。

### 5. 看得到的地方

- doctor：`agent.persist_memory` 開但沒有保管箱＝一行「AI 對話記憶不會存檔（保管箱打不開），重開會忘」。
- `/ai_reset` 的回覆字**不改**（`「🤖 好，忘掉這裡的對話紀錄了（N 輪）。」`）。
- `web/server.py` `chat_keeping` 的說明「重開 SYNOX 記憶本來就沒了」改成符合現況（封存的段放回來，AI 還記得，重開也一樣，除非超過 `memory_days`）。
- `CHANGELOG.md`「未發佈」寫一條使用者看得到的改變；`docs/AGENT.md`「已知限制」第一條改掉；`HumanTestList.md` 加「重開之後接著上一句問」一條。

## 不做的

- 頻道 AI 的記憶不存（之後要做另寫 ADR：誰的金鑰、誰能刪）。
- 不存工具的中間過程、不做摘要或長期記憶（那是 soul.md 與常駐助理的事，ADR 0001／0005）。
- 不做「閒置太久自動開新對話」（前身專案有，跟這份無關，之後另議）。
- 不做明文退路、不做匯出、不在網頁顯示記憶內容。
- 不改 `history_turns` 的預設、不改記憶的鍵規則、不改 `remember` 寫進記憶體的內容。

## 測試怎麼寫

`tests/test_agent_memory.py`（新；`no_sockets`、`tmp_path`、真的 `Vault`〔測試金鑰〕、`FakeAdapter`）：

1. **重開還記得**：一輪之後建一個新的 `AgentLoop`（同一個資料夾、同一個保管箱），下一輪送給 adapter 的 `messages` 裡有上一輪的人話與回答，跟沒重開時逐字相同。
2. 網頁兩段對話、私訊各自一段，重開後各自的記憶各自回來；「＋新對話」的新段是空的（`test_web_new_chat_memory.py` 的情境在重開後再跑一次）。
3. `/ai_reset`：回的輪數照舊；**檔裡**那一段不見了（解開檔案檢查），別段還在；那一段引用的卡片結果也不在檔裡。
4. 被擠掉（`ChatStore` 第 31 段）與徹底刪除：`on_drop` 之後檔裡沒有那一段。
5. 有圖的一輪：檔裡只有 `vision.placeholder` 的字，沒有任何 base64、沒有 `images` 欄位；網頁附件：只有檔名那一行；引用：只有記號那一行。
6. 卡片結果記號重開後還展得開（包在**那一輪**的分隔符裡）；沒被引用的記號不寫進檔。
7. 壞檔（隨便的位元組、解得開但不是 JSON、`person` 不對、`keys` 不是物件）：SYNOX 照樣建得起來、那一輪照常回答、檔被改名成 `.corrupt-<時間>`、從空的記憶開始。
8. 舊格式的假資料（沒有 `schema_version` 的 0 版）讀得進來、寫回是 1 版、有備份；`schema_version: 99` 的檔：不讀、不寫、檔案位元組不變。`MEMORY.gaps() == []`。
9. 裁切：檔裡有 10 輪、`history_turns=6` → 讀進來 6 輪；超過 `memory_days` 的段讀進來就沒有；超過 64 段丟最舊的。
10. 沒有保管箱（`build(config, vault=None)`）：不建資料夾、不寫檔，行為跟現在一樣。
11. `agent.persist_memory: false`：不讀不寫；同一個情境的送出與記憶跟現在逐字相同。
12. 頻道 AI：永遠沒有檔。
13. `note_card` 從另一個執行緒呼叫：不在那個執行緒上寫檔（排到 `app.tasks`），`app.tasks.wait()` 之後檔裡有。
14. 既有的 `test_thread_memory.py`、`test_web_new_chat_memory.py`、`test_ai_wake.py`、`test_agent*.py` 不改斷言照樣過。

## 關掉時的行為

`agent.persist_memory: false`、沒有保管箱、或 loop 沒拿到 `agent` 設定（測試、評測、頻道 AI）：`self.memory is None`，
`_ensure`／`_flush` 什麼都不做，記憶只在記憶體、重開就忘——**跟現在逐字相同**。已經存在的檔留著不動（不自動刪）。

## 實作備註（2026-12-04）

- 檔名：模組叫 `src/synox/agent/memory_store.py`（照交辦單；契約 §1 寫的 `memory.py` 是同一份東西），測試 `tests/test_agent_memory.py`。
- 接上的地方只有 `agent.set_adapter`（`_memory`）：`agent.persist_memory` 開＋`app.extras["vault"]` 有＋config 有 `data_dir` 才
  `loop.set_memory(MemoryStore(...))`；`AgentLoop.__init__` 永遠是 `None`（測試、評測、`prompt_chars` 臨時建的 loop、頻道 AI 都不寫檔）。
  設定頁存設定時同一個保管箱就沿用原本的 store（只更新 `days`／`history_turns`，讀過的人不重讀）；關掉＝`set_memory(None)`、檔不刪。
- 寫的時機比 §3 稍微一般化：`remember` 一律標 `_dirty`，**在這個人的一輪裡**（這條執行緒的 `ctx.key` 屬於同一個人）＝等 `_close_turn` 寫；
  **一輪以外**記的（`note`／`note_card`／`note_expired` 從按鈕執行緒、`stop.py` 取消排隊輪時記的「沒做」、習慣卡、常駐助理）＝`_save_soon`
  排到 `app.tasks`（同一個人已經排了就不再排）。這樣 §3 點名的 `note`／`note_card` 之外，叫停的那幾筆也不會只留在記憶體。
- `_close_turn` 的順序：hook 的 `on_turn_end` → 送出匣 → **記憶存檔**（`_flush_turn`；子輪不寫，根輪收尾時一起寫）→ 追蹤 `turn.end`。
  沒經 `run_turn` 的「detached」輪在 `_turn_body` 的 finally 寫。
- `reset`：先 `_ensure`（檔裡的那段也要忘）、拿掉記憶體那段，**有拿掉東西或這個人本來就 dirty** 才當場寫（「＋新對話」的新段本來就空＝不寫、不建資料夾）。
- `_flush` 先從 `_dirty` 拿掉再存（存的同時又記一筆＝又是 dirty，不漏）；存失敗＝放回 `_dirty`，下一輪收尾再寫。沒讀過檔的人不寫（不然會蓋掉檔裡還沒讀進來的段）。
- 讀檔：先 `inspect_file`（只看、不拿鎖）。**真的解不開、不是 JSON、形狀不對**＝改名 `.corrupt-<時間>`、從空的開始，**不 frozen**（之後照常寫新的檔；
  §4 寫的「失敗＝frozen」跟 §7 的「改名、從空的開始」以 §7 為準，跟 0053 的佇列同一種做法）。`too_new` 才 frozen（不讀不寫，位元組不動）。
  舊版才 `upgrade_file`；它回 `failed`（別的程序拿著鎖＝`BusyError`，或步驟出錯）＝**BUSY：不改名、這次不算讀過、也不寫**（免得蓋掉檔裡的段），下次碰到再讀；
  之後讀到時，這段時間記的接在檔裡那段的後面（`join_messages`：檔的尾巴跟記憶體的開頭重疊的只留一份，存檔關了又開時同一段不會變兩份）。`Vault.decrypt` 對「解得開但不是 JSON」丟的是 `ValueError`（`VaultCodec` 只轉 `VaultError`），一律當壞檔。
- 卡片結果的上限 `wake.KEEP_RESULTS` **每個人各自計**（`_card_owner` 記每個記號屬於誰；`note_card` 與讀檔都經 `_cap_cards`）：伺服器版讀進 A 的舊結果不會擠掉 B 的。
  只有一個人時跟以前的全體上限一樣。`_ensure` 的合併在 `_mem_guard` 底下、包 try（不往外丟）。
- `memory_days`／`persist_memory` 跟 0051／0053／0054 一樣「只有寫了才放進 agent 區塊」（`config.AGENT_MEMORY_DEFAULTS`），寫錯＝預設＋doctor 一行。
- doctor：`.synox.key` 在但保管箱打不開時印「AI 對話記憶不會存檔（保管箱打不開），重開會忘」（跟 0053 那一行同一個條件）。
- 一起存得起來、重開讀得回來的（都有測試）：0051 插話的「原句＋（途中補充）＋補充」、0054 `note_expired` 的那一筆與 `keep_text` 合成的整則回答、
  0053 延後重跑的那一輪；0052 子輪不寫（檔裡沒有子輪的字）。
- 審核修正（同日）：
  - **存檔關著時的「忘掉」也刪檔**：有保管箱、檔也在，`reset` 一律從檔裡刪掉那段（不管開關）。關著時 `set_adapter` 給 loop 一個只會刪段的 store
    （`set_scrubber`，`MemoryStore.forget`：讀、拿掉那段與它引用的卡片結果、寫回，一段不剩＝刪檔）；不讀別的段進記憶體、不寫別的。
    這樣「關 → `/ai_reset` → 開」不會把忘掉的那段讀回來。
  - **`/ai_reset` 刪不成就照實說**：存檔是較新版本寫的（frozen）、或當下寫不進去，回覆多一行（`loop.RESET_FROZEN`／`RESET_RETRY`）；寫不進去的排背景再試一次
    （一輪收尾寫不進去也一樣），那次再失敗就留在 dirty 等下一輪收尾，不會一直重排。平常的回覆字一字不改。`reset()` 照舊回 int，`reset_with_note()` 多回那一行。
  - **`memory_days` 真的從磁碟清掉**：接上存檔時（啟動、設定頁打開）背景做一次 `sweep`，之後每輪收尾看一下、最多每天一次：每個人的檔拿掉過期的段（全部過期＝刪檔），
    `.corrupt-` 證據檔與 `agent_memory/_migration_backups/` 裡超過天數的刪掉。`memory_days: 0`＝都不清。資料夾不在＝不排。
  - `datastore/packdata.py` 的 `RESERVED_DIRS` 補 `agent_memory`、`agent_deferred`、`agent_trace`（工具剛好同名時不當成它的資料夾）。
  - `RoomAgent.set_memory`／`set_scrubber` 覆寫成什麼都不做（第二道防線）。
  - 讀檔的時機照實寫：重開後第一次碰到某個人的地方（一輪、按鈕的 `note_card`、`/ai_reset`、常駐助理）就在那條執行緒上解他的檔，約幾十毫秒（一次 scrypt）；寫才一律排開。
  - 網頁對話紀錄檔重建時段號從 c1 重來：新段一律經「＋新對話」（`/api/chats`），那裡先 `reset` 同號的舊記憶（`_forget_thread`），所以不會接上舊的 `thread:cN`
    （有測試）；固定的兩段（工具頁、常駐助理）照舊接著用。
- 複查修正（同日）：
  - **讀不到檔時忘掉的段不准回來**：`reset` 把那段記進「已忘掉」名單（`_tomb[人]`＝檔裡的段名），**寫成功才拿掉**。名單還在時：讀檔合併一律跳過那幾段
    （連它們引用的卡片結果）；存檔開著＝這個人一直是 dirty，讀到檔的當下就排一次寫（寫的是讀過檔的記憶體，沒有那段），寫成功才清名單；
    存檔關著＝scrubber 不是試一次就放棄：當下試、背景再試一次、之後**每輪收尾**再試，接上新的 scrubber 時也試；名單在 `set_memory` 換 store 時**不清**，
    所以「關著讀不到 → 忘掉 → 打開」也讀不回來。
  - 忘掉一段成功之後，這個人在 `agent_memory/_migration_backups/` 的升級前備份一起刪掉（`drop_backups`）：舊版的備份裡還有那段的字。
  - 存檔關著時 scrubber 也用設定的 `memory_days`：接上時背景清一次超過天數的 `.corrupt-` 證據檔與升級前備份（`sweep(segments=False)`，段本身不動）。
  - 還留著的縫：讀不到檔（別的程序拿著升級的鎖）的期間忘掉一段，**SYNOX 在讀得到之前就重開**，名單只在記憶體，重開後那段會回來。
    鎖只在升級舊版檔的那一下拿，這個時間窗很小；要補就得把名單也存檔（另案）。
