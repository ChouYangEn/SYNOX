# 交辦：AI 對話記憶存檔（ADR 0049）

## [狀態]

**已做、待驗收合併**（2026-12-04）。分支 `feat/ai-memory-store`（基底 `main` 296f25b，交件前已合進 `origin/main` 4453781）。
程式 `src/synox/agent/memory_store.py`＋`loop.py`／`agent/__init__.py`（`set_adapter` 接上）＋`config.py`（`persist_memory`、`memory_days`）＋doctor 一行；
測試 `tests/test_agent_memory.py`；文件：ADR 0049 狀態與實作備註、`docs/AGENT.md`（invariant 32、Known limitations）、`docs/data-migrations.md`、
CHANGELOG「未發佈」、HumanTestList 兩條、VerifyList 兩條。跟 ADR 不同之處寫在 ADR 0049 的「實作備註」。
原本：待做（設計已合併，程式還沒寫）。

## [前情提要]

- 現在 AI 的對話記憶只在記憶體（`AgentLoop` 的 `loop.history`），每個聊天 6 輪，**SYNOX 重開就忘**。
- ADR 0049 已定：存在 `data/agent_memory/<人的 id>.json.enc`，用保管箱裡那個人自己的金鑰加密；版本鏈 `Chain("agent_memory", 1)`，讀檔時經 `upgrade_file` 加 `VaultCodec` 升級；輪數照 `history_turns`；每人最多 64 段；`memory_days` 30 天；一輪結束當場寫、按鈕來的記號排背景寫、`reset` 當場寫。
- 已選定（ADR 待決題全選建議）：**沒有保管箱時不存檔**（跟現在一樣只在記憶體）；`memory_days` 30。
- 語意不能變：`/ai_reset`、網頁「＋新對話」從乾淨記憶開始、被「最多 30 段」擠掉的那段一起忘、徹底刪除；圖片與附件內容不進記憶；頻道 AI 不存檔；插話（0051）記的「原句＋（途中補充）＋補充」照存。
- 檔壞了改名 `.corrupt-<時間>`、不能讓程式起不來；版本太新的檔不讀也不寫。

## [任務]

1. 新檔 `src/synox/agent/memory_store.py`；`loop.remember／note／reset／latest_history` 背後換成它。
2. 版本、遷移、舊格式假資料測試（照 ADR 0044 與 `docs/data-migrations.md`）。
3. `AgentLoop(agent=None)` 時不寫檔（測試、評測不碰磁碟）。
4. 文件：ADR 0049 狀態與實作備註、`docs/AGENT.md`「Known limitations」改寫、`docs/data-migrations.md`、`CHANGELOG.md` 最上面「## 未發佈」、`HumanTestList.md`（重開 SYNOX 後 AI 還記得上一段）、`VerifyList.json`。

**不要做**：不改每輪給模型的輪數；不做記憶壓縮；不存成完整對話紀錄；沒有保管箱時不要退回存明文；不改版本號或打 tag。

## [安裝流程與環境確認]

1. `git clone https://github.com/ChouYangEn/SYNOX.git && cd SYNOX && git switch main`
2. Python 3.11 以上：`python -m venv .venv`，`pip install -e .`。
3. 設 `PYTHONUTF8=1`、`PYTHONIOENCODING=utf-8`、`SYNOX_NO_BANNER=1`、`SYNOX_NO_BROWSER=1`。
4. 分支 `feat/ai-memory-store`（worktree：`git worktree add ../SYNOX-wt/ai-memory-store -b feat/ai-memory-store main`）。
5. 開工前全套記基準：`python -m pytest -q -p no:cacheprovider --deselect tests/test_web.py::test_port_already_in_use_is_a_bind_failure`（Windows 已知失敗只有 `test_check_version_consistency::test_this_repo`；`test_envs.py::test_build_python_success` 偶爾不穩）。
6. 評測基準：`python scripts/eval_assistant.py --split all --json <暫存檔>`。
7. 不需要密鑰；測試不連網、不開埠、不叫真的 AI。
8. 必讀：`AGENTS.md`、`docs/HANDOFF.md`、`docs/development.md`、`docs/AGENT.md`、`docs/adr/0044`、`0048`、`0049`、`0051`、`docs/data-migrations.md`。

## [驗證清單集]（每項要實際跑，沒全過不准 merge）

| # | 檢查 | 指令／做法 | 預期 |
|---|---|---|---|
| 1 | 重開後還記得 | 重建 app（模擬重開）的測試 | 上一段還在 |
| 2 | 忘的語意不變 | `/ai_reset`、新對話、被擠掉、徹底刪除的測試＋既有 `test_thread_memory.py`、`test_web_new_chat_memory.py`、`test_ai_wake.py` | 全過、檔裡也沒有那段字 |
| 3 | 圖片附件內容不落檔 | 對應測試（掃整個檔） | 找不到 |
| 4 | 壞檔、太新的檔 | 對應測試 | 起得來；壞檔改名留證據；太新的不讀不寫 |
| 5 | 沒保管箱不存檔 | 對應測試 | 沒有建 `data/agent_memory/` |
| 6 | 舊格式升級 | 遷移測試 | 過 |
| 7 | 凍結測試沒改 | `git diff main -- tests/test_agent*.py tests/test_ai_wake.py tests/test_claims*.py tests/test_llm_router.py tests/test_evals*.py` | 沒有斷言被改 |
| 8 | 全套沒多壞、評測沒退 | 全套 pytest、`eval_assistant.py --split all` | 與基準相同、≥ 基準 |
| 9 | 沒有私人資訊、密鑰 | `python scripts/prepublish_check.py --worktree-only < /dev/null` | 沒有發現問題 |
| 10 | 沒有 TODO／半成品；文件都更新 | `git diff main | grep -nE "TODO|FIXME"`；看文件 | 沒有；都有 |

## [交回]

回報分支、commit、測試數字、評測、prepublish、驗證清單逐項結果、跟 ADR 不同之處、待決題。只 commit、不合併、不推送；維護者驗收後 `git merge --no-ff`，收掉 worktree。
