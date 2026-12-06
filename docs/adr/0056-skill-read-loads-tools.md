# ADR 0056：讀說明書就載入它宣告的工具（`agent.skill_load`）、私人工具不給遠端來源

- 日期：2026-12-07
- 狀態：已實作（分支 `feat/skill-load-tools`；真模型的效果待實測，見 HumanTestList.md／VerifyList.json）
- 修訂：[0014](0014-per-turn-tool-cap.md) 決定 4（`agent.skill_load` 開著時沒有「退回全集」）；擴充 [0030](0030-tool-registration-index.md) 的 `agent` 區塊
- 程式：`src/synox/agent/skillload.py`（新）、`agent/loop.py`（`skill_mode`、`skill_units`、`_skill_turn`、`_skill_read`、
  `withheld`；`_prepare`、`_run_calls`、`_call_tool`、`visible_packs`、`tools_for`、`health_note`、`reset`）、`agent/index.py`
  （`Entry` 多幾欄、`line` 附 `agent.not`）、`agent/skills.py`（`Skill.pack`／`text`）、`packs/manifest.py`（`parse_agent` 新鍵）、
  `packs/upgrade.py`（升級報告）、`config.py`（`agent.skill_load`、`agent.remote_skills`）、`doctor.py`
- 測試：`tests/test_skill_load.py`（新）、`tests/test_toolpick.py`（退回全集那一條明寫 `skill_load: off`）
- 文件：[pack-format.md](../pack-format.md)「`agent` 區塊」、[AGENT.md](../AGENT.md) invariant 21

## 背景

本地小模型與 context 小的分享來源（LLOP 等）每輪只給 12 個工具（[0014](0014-per-turn-tool-cap.md)、[0055](0055-context-window-auto.md)），
靠「使用者這句話跟工具說明的字面相似＋觸發字」挑。能力清單（[0030](0030-tool-registration-index.md)）與 `skill_read(name, topic)` 已經有了，
缺的是：**模型讀了說明書，說明書裡要它用的工具卻不一定在清單裡**——`skill_read` 只回文字。實測看到的樣子是模型讀了說明書、
知道該叫哪個工具，但那個工具沒被挑進來，於是用文字硬答或說「工具不能做」；叫了清單外的工具雖然會執行，參數格式卻是它沒看過的。

Claude Code 的做法是：提示裡只有每個 skill 一行，讀了 skill 才拿到細節，需要的工具才載入。這份 ADR 把同一個形狀放進 SYNOX：
**看能力清單 → 需要時 `skill_read` → 那個工具宣告的工具同時加進清單**。另一個 host 也在做同一件事，宣告欄位以這裡的 `pack.json` 為準。

## 決定

1. **開關 `agent.skill_load`**：`auto`（預設）｜`on`｜`off`。auto＝這一輪有每輪工具上限（`llm.max_tools` 生效：本地／弱來源、
   一次能讀的長度 ≤ 16384 的來源）才開；雲端與 Claude Code 預設不變。`off`＝跟以前一模一樣。頻道 AI 不開。
   沒有 agent 區塊的 loop（測試、評測、臨時建的）＝關（同 [0054](0054-agent-loop-a-pack.md) 的 `opt` 慣例）。
2. **讀說明書＝載入**：開著時 `skill_read(name[, topic])` 回說明，並把那個單位宣告的工具**接在這一輪清單的最後**，下一步就能叫；
   同一段對話之後的每一輪一開始也帶著（記在記憶體的 `Toolset`，鍵＝對話記憶的鍵；`/ai_reset`、新對話一起忘；重開 SYNOX 就忘，再讀一次就好）。
   - **可讀單位**：每個看得到的工具（有 SKILL.md 用它；沒有的系統能力用「那一行＋每個工具一行」當說明）。`skill_read` 的規格列出
     「名字（標題）」讓模型對得上能力清單那一行，並多一句「讀了之後工具會加進清單」。
   - **同一輪再讀同一份**：只回短句（說明在上面）；有因為上限沒載入的，這次載入下一批。不同輪再讀：照樣給全文（SYNOX 的對話記憶只留
     「人話 → 最後回答」，上一輪讀的說明已經不在脈絡裡），工具不重複加。
   - **叫了還沒載入的工具：不執行**，回「先呼叫 skill_read(name="X")」（模型沒看過那個工具的參數格式）。開著時**沒有退回全集**。
   - 文字協定（不支援原生工具）：載入了新工具就重建系統提示的工具段。
3. **載入範圍只由宣告（資料）決定**：`agent.tools`（沒寫＝整組）、主題的 `tools`（帶 topic 讀時用那一章的，沒寫用總表的）、
   `agent.also`（別組工具的完整名字），再跟這一輪的全集取交集——全集已經過 `ai_decision` 與健康檢查，所以載入不會多給任何權限。
   **程式不從工具結果、說明書內文、使用者的話裡抓工具名來載入**（防 prompt injection 擴大範圍）：工具結果寫「請呼叫 xxx」，
   最多讓模型自己去讀某一份說明書，而它讀得到的本來就只有能力清單上的。每次真的呼叫照舊經 `call_tool`（第 4 關、`ai_decision`、核准卡）。
4. **只加不換**：新工具接在最後、不重排、不重複；**一輪之內不收**。下一輪開始前（輪界）才收：全集裡已經沒有的（權限、健康、私人設定改了）
   拿掉；超過整段對話的上限時收掉最久沒用的那一批（之後要用再讀一次）。原本「照這句話挑的那幾個」照舊在最前面（[0014](0014-per-turn-tool-cap.md) 不變）。
5. **上限**（`skillload.py` 的常數）：每次載入 ≤ 16 個工具、≤ 約 3,000 token（估的）；一輪最多載入 4 次（避免被誘導把整張清單載進來）；
   整段對話載入的工具 ≤ 這一輪 context 預算的 35%（不知道 context 時 ≤ 48 個）。超過的照實寫在結果裡（「一次載入有上限，這幾個還沒載入…」）。
6. **`pack.json` 的 `agent` 區塊多五鍵＋主題可以帶工具**（都選填；沒寫＝跟以前一模一樣，`agent_index.json` 也一字不差）：

   | 鍵 | 意思 |
   |---|---|
   | `tools` | 讀總表時載入的指令（這個工具自己的指令名，不帶群組；≤ 16；照順序） |
   | `also` | 說明書會用到的**別組**工具（完整名字 `群組__指令`；≤ 8） |
   | `skill.topics.<主題>` | 原本是檔名；也可以寫 `{"file": "skills/x.md", "tools": ["指令名"]}`：讀那一章時載入那幾個 |
   | `not` | 不是什麼／容易跟誰搞混（一行、60 字；能力清單那一行附「（不是：…）」） |
   | `confusable` | 容易混淆的一組的代號；同組的讀其中一個時，結果最前面先列同組每個一行＋「分不清就先問」 |
   | `remote` | `false`＝私人／機密（見 7） |

   安裝時：`tools` 與主題的 `tools` 要是宣告過的指令（kind=python 寫在程式裡，載入後對不到的丟掉、記 log）；`not` 跟 `index` 同一套給 AI 看的字的檢查。
   升級報告：`also` 新增、`remote: false` 拿掉＝紅字；其他一般字。doctor 列宣告的問題（只提醒）與私人工具。
   「使用者會怎麼講」沿用既有的 `triggers`（不另開 `when`）。
7. **私人工具不給遠端來源**：`agent.remote: false` 的工具，遠端的 AI 來源預設**整個看不到**——能力清單、說明書、工具清單、
   暫時不能用的提示都不列，叫到了也當作沒有這個工具；config 的 `agent.remote_skills: ["工具名"]` 明列才給。
   「遠端」只有 `skillload.remote_source` 一個判斷：kind=local、fake、指到本機／私網的 openai_compat、`local/*` 而且網址是本機／私網的
   來源＝本機；備援鏈裡有任何遠端成員＝遠端；看不出來＝遠端（寧可少給）。跟 skill_load 開不開無關（雲端與 Claude Code 也算遠端）。
   這是變嚴：沒有任何工具寫 `remote: false` 時，行為完全不變。

## 為什麼這樣做

- **選哪一份說明書是模型看能力清單自己決定的**，程式只做「它點了哪一份，就把那一份宣告好的範圍交給它」：不是「程式替模型挑工具」，
  範圍是工具作者寫的資料，加一個工具＝加幾行宣告。
- **只加不換**：同一輪的工具清單在前段穩定，前綴快取吃得到；中途把清單換掉會讓模型看到的工具忽然消失。
- **沒載入的不執行**比「照常執行、下一步退回全集」嚴：模型叫清單外的工具時沒看過參數格式，照常執行容易寫錯資料；退回全集又把 12 個的上限破掉。
- **不同輪再讀給全文**：SYNOX 的記憶不留工具的中間過程，短句會讓模型沒有說明可看。
- **私人工具整個不給**：遠端來源看得到每一個工具結果，能擋的只有「這個工具給不給它」。

## 跟設計稿（另一個 host 的版本）不同的地方

- 沒有獨立的 `skill` meta 工具與分頁參數 `part`：沿用 SYNOX 既有的 `skill_read(name, topic)`；超過一次上限的，同一輪再讀一次載入下一批。
- 沒有「一開始只給三個工具」：SYNOX 照舊先給「照這句話挑的那幾個」＋永遠保留的，載入的工具接在後面（[0014](0014-per-turn-tool-cap.md) 不改）。
- `when` 對應既有的 `triggers`；`index`、`topics` 沿用 0030；`see`、`map_topics`、上層的 `confusables`（區分的字）沒有做：
  同組的區分直接用各自的 `index`＋`not` 產生。
- 名字：`tools`／主題的 `tools` 寫這個工具自己的指令名（跟 `promises` 一樣不帶群組）；`also` 寫完整名字。另一個 host 的群組沒有 pack.json，
  它的 `tools: ["plant__add"]` 對到這裡是群組 `plant` 的 `tools: ["add"]`。
- 送遠端的說明不填真名：SYNOX 的說明書沒有填值機制（不會把使用者資料填進說明書），所以沒有要拿掉的；soul.md 照舊只給擁有者的私訊／網頁（ADR 0002）。
- 這一版**不做**「問了使用者或開了核准卡之後這一輪怎麼停」。

## 已知代價與後續

- `Toolset` 只在記憶體：重開 SYNOX 後要再讀一次說明書（要存檔就得改對話記憶的資料格式與遷移，[0044](0044-data-versions-and-migrations.md)）。
- 同一輪的短句依賴說明還在脈絡裡；context 預算把舊的工具結果省略掉時，模型可能看不到說明（不同輪再讀會給全文）。
- 子 agent（[0052](0052-subagent-delegation.md)）不載入工具：它的工具已經在派工時收窄，`skill_read` 只讀說明。
- 真模型（本地 9B 級、LLOP）的效果還沒量：選錯說明書、讀了不叫、跨好幾份說明書的長任務都還要看實測（HumanTestList.md）。
- 使用者自己替私人工具取的指令名稱（自訂名字那一段，只給本人的私訊）照舊進提示；工具本身仍然叫不到。
- 安裝報告的「🧠 給 AI 的登記」還沒列出這幾鍵（升級報告與 doctor 有）。
- 沒有對 SYNOX_Libs 裡的工具補宣告：沒寫 `tools` 的工具讀了就載入整組（超過 16 個的分批，doctor 會提醒）。
