# 交辦：子 agent 派工（ADR 0052）

## [狀態]

**做完，等驗收**（2026-12-04）：分支 `feat/sub-agents`（基底 `main` 1b6954d），程式、測試、評測題、文件都在這條分支上；還沒合併、沒推送。
跟 ADR 契約不一樣的地方寫在 `docs/adr/0052-subagent-delegation.md` 最後的「實作備註」（最重要的：子輪叫清單外的工具一律拒、子輪也套每輪工具數上限、
`SubCaptureApi` 攔得更多、狀態卡那一行等 0050）。真機要試的在 `HumanTestList.md`（五條「子 agent」）。驗收照下面的驗證清單集逐項跑。

（原本的狀態：待做。設計已合併（`docs/adr/0052-subagent-delegation.md`），程式還沒寫。地基都在 `main`：一輪的核心（ADR 0048，`src/synox/agent/kernel.py`）、輪中插話與停止（ADR 0051）、AI 不可用時的延後工作（ADR 0053）。）

## [前情提要]

- 目標：主控的 AI 可以把一件事拆給「子 agent」做，子 agent 也可以再往下派（遞迴），做完把結果交回。
- 業界做法的結論已寫進 ADR 0052：子 agent 當成父輪的一個工具；全新 context，只帶任務說明；工具只能比父輪少；到深度上限就把派工工具拿掉（不靠提示）；結果包分隔符當資料；寫入照常回父輪走核准。
- 已定的參數：預設深度 2（設定上限 3）；每輪最多派 3 次；循序、不並行；子輪不發核准卡（要核准的回報父輪）；子輪不寫對話記憶；子輪用掉的步數算回父輪（整棵樹有硬上限）；`agent.subagents` 預設關；頻道 AI（Discord 頻道）不給派工；內部工具名 `system__delegate`。
- kernel 已經留好位置：`TurnContext.child()`、`TurnLimits.slice()`、`CancelFlag.link()`（強制停會往子輪傳）、`TurnContext.delegations`、出口代號 `sub_limit`。
- 已知待決（ADR 0048 實作備註）：`TurnLimits.slice` 用 0 同時表示「不限」與「用完」。**接子 agent 時改成用 -1 表示「已用完」**（已選定）。

## [任務]

1. 新檔 `src/synox/agent/delegate.py`，照 ADR 0052 的契約實作 `system__delegate`；工具規格加在 `src/synox/agent/tools.py`。
2. 工具集＝父輪這一輪的完整清單 ∩ 指定子集，再拿掉所有會出核准卡的；每次呼叫仍過 `policy.ai_decision`（SYNOX 自己保證只能收窄）。
3. 子輪的 `needs_confirm` 用 `SubCaptureApi` 攔下交回父輪；結果限長＋系統寫的「實際做了什麼」，包父輪分隔符；證據併回父輪帳本並用 `Evidence.via` 標來源（不然完成宣稱閘門會誤擋）。
4. 取消沿樹往下傳；插話只給根輪；追蹤檔帶父子 id。
5. 修 `TurnLimits.slice` 的 0／-1 語意，附測試。
6. 評測題庫（`scripts/eval_assistant.py` 用的）加一類派工題。
7. 文件：ADR 0052 狀態與實作備註、`docs/AGENT.md`、`CHANGELOG.md` 最上面「## 未發佈」、`HumanTestList.md`、`VerifyList.json`。

**不要做**：並行派工；讓子輪發核准卡；給 Discord 頻道 AI 派工；改 `vendor/isdtelekit/`；改版本號或打 tag。

## [安裝流程與環境確認]

1. `git clone https://github.com/ChouYangEn/SYNOX.git && cd SYNOX && git switch main`
2. Python 3.11 以上：`python -m venv .venv`，`.venv/bin/pip install -e .`（Windows 用 `.venv\Scripts\pip`）。不需要裝選用套件組。
3. 設 `PYTHONUTF8=1`、`PYTHONIOENCODING=utf-8`、`SYNOX_NO_BANNER=1`、`SYNOX_NO_BROWSER=1`。
4. 開分支 `feat/sub-agents`（若用 worktree：`git worktree add ../SYNOX-wt/sub-agents -b feat/sub-agents main`）。
5. 開工前跑一次全套記基準：`python -m pytest -q -p no:cacheprovider --deselect tests/test_web.py::test_port_already_in_use_is_a_bind_failure`。Windows 上已知會失敗的只有 `test_check_version_consistency::test_this_repo`（發版前才會綠）；`test_envs.py::test_build_python_success` 偶爾不穩，單獨重跑會過。Linux 的基準以 `docs/development.md` 第 3 節為準。
6. 評測基準：`python scripts/eval_assistant.py --split all --json <暫存檔>`（`main` 上 42/42；這條分支加了 delegate 類之後是 44/44）。
7. 不需要任何密鑰：測試一律用假的 AI adapter、假通道，不連網、不開埠、不叫真的 `claude`。
8. 必讀：`AGENTS.md`、`docs/HANDOFF.md`、`docs/development.md`、`docs/AGENT.md`、`docs/adr/0048`、`0051`、`0052`、`0053`。

## [驗證清單集]（給驗證的高水準模型；每項要實際跑，沒全過不准 merge）

| # | 檢查 | 指令／做法 | 預期 |
|---|---|---|---|
| 1 | 子輪拿不到父輪沒有的工具 | `pytest -q tests/test_sub_agents.py -k narrow`（或同名測試；實作的檔名是 `tests/test_subagents.py`） | 過；另讀程式確認每次呼叫都過 `ai_decision` |
| 2 | 深度與次數超限回錯誤給父輪、不拋例外 | 對應測試 | 過；出口 `sub_limit` |
| 3 | 取消傳到孫輪；強制停殺得到子輪的子程序（假的） | 對應測試 | 過 |
| 4 | 子輪結果裡像指令的文字不被當指令 | 分隔符測試 | 過 |
| 5 | 父輪拿子輪的證據通過完成宣稱閘門 | 閘門測試加派工情境 | 過 |
| 6 | `agent.subagents` 關著時行為逐字照舊 | 關開關的測試；`git diff main -- tests/test_agent*.py tests/test_ai_wake.py tests/test_claims*.py tests/test_llm_router.py tests/test_evals*.py` | 測試過；這些凍結測試的斷言沒有被改 |
| 7 | 全套沒有比基準多壞 | 全套 pytest | 失敗清單與基準相同 |
| 8 | 評測沒退 | `eval_assistant.py --split all` | ≥ 基準 |
| 9 | 沒有私人資訊、密鑰 | `python scripts/prepublish_check.py --worktree-only < /dev/null` | 「沒有發現問題」 |
| 10 | 沒有 TODO／半成品 | `git diff main | grep -nE "TODO|FIXME|XXX"` | 沒有新增的 |
| 11 | 文件都更新 | 看 ADR 0052 狀態、AGENT.md、CHANGELOG、HumanTestList、VerifyList | 都有 |

驗證者要列出沒過的項目與留下的問題。

## [交回]

回報：分支、commit 清單、基準與交件的測試數字、評測前後、prepublish 結果、驗證清單逐項結果、跟 ADR 不同的地方、待決題。只 commit 在自己的分支、不合併、不推送；合併由維護者驗收後用 `git merge --no-ff` 做，合併完收掉 worktree。
