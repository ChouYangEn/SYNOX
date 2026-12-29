# 有名字的工作者（子 AI 的角色）

AI 可以把一件獨立的子任務交給「小幫手」做（[ADR 0052](adr/0052-subagent-delegation.md)，`agent.subagents` 要先打開）。
工作者就是**有名字、有自己角色說明的小幫手**：例如「查資料、每條都附出處的人」「只檢查不動手的人」。
主 AI 派工時可以指定交給哪一個（[ADR 0069](adr/0069-named-workers.md)）。

工作者**只能比主 AI 這一輪能做的更少**：檔案裡寫什麼都不能多拿工具、不能送確認卡、不能拿驗證碼。

## 怎麼加一個

1. 在 SYNOX 的資料夾 `data/agents/` 放一個 `<名字>.md`（資料夾沒有就自己建；位置固定，不能改到別處）：

   ```markdown
   ---
   name: researcher
   description: 查資料、整理出處的人
   tools: note__list, note__search
   maxTurns: 4
   ---
   你只查資料、不改任何東西。每一條結果都附上從哪個工具查到的。
   查不到就說查不到，不要猜。
   ```

2. 在**這台電腦**的終端機核准它（會把整份內容印出來給你看，要親手打一次名字）：

   ```
   python -m synox workers approve researcher
   ```

3. 之後主 AI 的派工工具就多一個 `agent` 可以選 `researcher`。不用重開 SYNOX。

**檔案之後被改過（不管是誰改的）就不會載入**，要再核准一次。這是故意的：別的程式或 AI 自己寫進這個資料夾也不會生效。

## 欄位

| 欄位 | 必填 | 說明 |
|---|---|---|
| `name` | ✅ | 小寫英數字與 `-`，要跟檔名一樣 |
| `description` | ✅ | 一行、200 字以內；主 AI 靠它決定派給誰 |
| `tools` | | 一行、逗號分隔的工具名（SYNOX 的名字，例如 `note__list`）；`none`＝沒有任何工具；不寫＝跟主 AI 這一輪一樣（扣掉要確認的） |
| `disallowedTools` | | 一行、逗號分隔：這幾個不給 |
| `model` | | 現在只能寫 `inherit`（跟主 AI 同一個） |
| `maxTurns` | | 最多幾步（只能比設定的 `subagent_steps` 小） |
| `synox-seconds` | | 最多幾秒（只能比設定的 `subagent_seconds` 小） |

正文＝角色說明，最多 4,000 字。SYNOX 自己的規則永遠優先（正文叫它做規則不准的事也沒用）。

## 不會載入的情況

看狀態：`python -m synox workers`（或 `python -m synox doctor`）。下面任何一種都**整份不載入**，會寫一行原因：

- 還沒核准、或核准之後被改過。
- 欄位寫成多行或 YAML 清單（`tools:` 下一行接 `- note__list`）：請寫成一行逗號分隔。
- 有 `permissionMode`、`hooks`、`mcpServers`、`skills`、`memory`、`isolation`、`background`、`initialPrompt`、`omitClaudeMd`：
  SYNOX 的權限只看自己的規則，這些欄位請拿掉。
- `model` 不是 `inherit`、名字跟檔名不同、太長、不是 UTF-8、有像 SYNOX 分隔符（`⟦SYNOX…`、`SYNOX-TOOL`）的字。

從 Claude Code 搬過來的 `.claude/agents/*.md`：格式一樣，但工具名不同（`Read`、`Bash` 在 SYNOX 對不到任何工具），要改成 SYNOX 的工具名。
`color`、`effort` 這類欄位不影響權限，會被忽略。

## 同時跑幾個

AI 同一步把幾件事分給幾個小幫手時，**預設同時跑**（不限）。電腦跑不動（同時開很多對話、用本機模型）就到網頁
「設定 → 電腦 →🧑‍🤝‍🧑 小幫手同時跑幾個」選「一次一個」（整個 SYNOX 的小幫手排隊），或在 config.json 寫 `"agent": {"subagent_parallel": 1}`
（0＝不限、1＝一次一個、2–5＝上限）。同時跑的時候，父輪剩下的步數平分給它們；每個小幫手能做什麼跟一個一個跑時完全一樣。

## 其他指令

```
python -m synox workers                 每個檔的狀態
python -m synox workers show <名字>      看內容與指紋
python -m synox workers revoke <名字>    拿掉核准（檔案不動）
```
