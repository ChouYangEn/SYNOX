# SYNOX — AGENT.md

給 AI 與接手的人看的地圖（原始設計規格放在維護者的私有資料夾，不在這個 repo）；
給人看的在 [../README.md](../README.md)。

## Commands

- 安裝（開發）：`py -3.11 -m venv .venv` → `.venv\Scripts\python.exe -m pip install -e .[dev]`；
  用 API 金鑰的 AI 要再裝 ntu_easy_llm（見下面「ntu_easy_llm」）
- 測試：`.venv\Scripts\python.exe -m pytest -q`（2026-11-18 在 Windows：3813 過、16 略過，約 16 分鐘（機器忙時）；不連網、不開 Telegram、不叫 `claude`）。
  Linux／雲端容器的寫法、會略過或已知失敗的測試與原因：[development.md](development.md)「跑測試」（只在 git clone／GitHub 上有）。
  例外：`tests/test_web.py::test_port_already_in_use_is_a_bind_failure` 會在 127.0.0.1 暫時 listen 一個 port（測獨佔綁定）；
  不想開任何 port 的機器加 `--deselect tests/test_web.py::test_port_already_in_use_is_a_bind_failure`
- 終端機：`.venv\Scripts\python.exe -m synox console`（`--llm fake` 換假 AI；沒有 config.json 用示範設定）
- 健康檢查：`.venv\Scripts\python.exe -m synox doctor --offline`
- 重新 vendor SDK：`.venv\Scripts\python.exe scripts\vendor_sdk.py`（`--sdk` 或 `ISDTELEKIT_SDK`）；打包：`scripts\make_zip.py [--tools <Libs dist>]`
- 文字版設定引導：`.venv\Scripts\python.exe -m synox init`（`--non-interactive`、`--dry-run`）；工具庫：`-m synox tools list｜install <名字>`
- 乾淨安裝的模擬：`.venv\Scripts\python.exe scripts\clean_room_check.py [--tools <Libs dist>｜--libs <SYNOX_Libs>]`（暫存資料夾、
  清掉 SYNOX_*／PATH／使用者資料夾；重用這個直譯器，不建 venv、不 pip、不連網）。發佈（lock、wheelhouse、安裝程式）：[adr/0003](adr/0003-distribution-git-clone-and-installer.md)、
  [handoff/clean-machine-test.md](handoff/clean-machine-test.md) B-1
- 對話助理的離線評測：`.venv\Scripts\python.exe scripts\eval_assistant.py [--split tune|holdout|all] [--replies <資料夾>] [--json <檔>]`
  （照劇本重放在真的 AgentLoop 上、假工具、不叫真的 AI；怎麼新增題目：[../evals/assistant/README.md](../evals/assistant/README.md)）
- 主控台是 cp950：跑 Python 前 `$env:PYTHONIOENCODING='utf-8'; $env:PYTHONUTF8='1'`

## Map

| Path | Role |
|---|---|
| `vendor/isdtelekit/` | ISDTeleKitSDK 的**原樣**複製（版本與 commit 在 `vendor/VERSION`）。不要改；要不同的行為就在 `src/synox` 寫轉接 |
| `src/synox/__main__.py` | `python -m synox run｜console [--llm fake|none] [--as <id>]｜wizard｜init｜tools list｜install <名字…>｜check｜update <名字…>|--all｜doctor [--offline]｜stop｜open（＝web-login）｜about｜tips [--all]｜install <檔> [--yes] [--trust-publisher <名字>] [--runtime container|host]｜packs status｜packs lock --approve <name> [--trust-publisher <名字>] [--runtime container|host]｜packs runtime <name> container|host｜packs rollback <name>｜packs env rebuild <name>｜connect <pack>｜discord token｜pair｜stepup setup｜status｜reset｜update --check｜--weekly on|off｜filetype register｜unregister｜status｜sentinel｜remind-window｜import-legacy schedule-rules --from=<檔> [--apply]｜call [<工具> [<動作> 欄位=值]]｜do "…" [--wait]｜task [<編號>] [--wait|--cancel]｜mcp｜hub [status|off|skill]`（後五個是外部入口，[adr/0071](adr/0071-cli-hub-external-callers.md)；import 沒加 --apply＝乾跑；全部以 `python -m synox --help` 為準） |
| `src/synox/app.py` | `build(config, home=, adapter=, vault=, config_path=)`：SDK `build_app` → basics/help → `packs.load_all` → `agent.install` → `schedule.install` → `web.install` |
| `src/synox/config.py` | `SynoxConfig`＝SDK `BotConfig`＋`mode`（personal｜server）／`llm`／`vault`／`packs`／`policy`；路徑相對 SYNOX 資料夾（`ROOT`＝`default_root()`：SYNOX_HOME → 原始碼版面 → 目前資料夾，`ROOT_SOURCE` 記哪一種，doctor 會印） |
| `src/synox/policy.py` | `decide`（權限唯一交會點）、`parse_policy`（`policy.roles` 能力上限，第 1 關式檢查）、`group_policy_for`（loader 用）、`ceiling`／`fits`；bot 範圍 `bot_scope`／`using_bot`／`current_bot`／`run_as`；`install`（把 decide 接到 SDK 的 `registry.authorize`） |
| `src/synox/procs.py` | 子程序與記憶體的一生（[adr/0064](adr/0064-child-process-lifecycle.md)）：`spawn_tree`（Windows Job Object／POSIX 新 session）、`kill_tree`、`release`、帳本 `track`／`untrack`／`tracked`／`snapshot`／`counts`／`kill_all`（`app.on_stop`＋atexit）、`note_restart`／`restart_reasons`（網頁「🔄 重新啟動」的原因） |
| `src/synox/sandbox.py` | 運行空間（PERM-7）：`Sandbox.wrap(argv, env, cwd, grants)`、`Grants`、後端 none／jobobject／bwrap／systemd／container（每個 pack 自己的，S1）／appcontainer（介面）、`set_factory`／`sandbox_for`、`box_for`／`view_for`／`set_engine_which`／`set_container_factory`、`grants_for`、`data_scope`（推斷集中處）、`trust_of`、`restricted_reason`、`doctor_line`；jobobject 的 launcher（`python -I sandbox.py jobobject …`） |
| `src/synox/discord/scope.py` | bot 範圍報告：`/bot_status`（`install`）、`report`／`lines`（doctor 也用）、`REASONS`（不會出現的原因，可擴充）、`channel_line`（頻道型的收訊設定） |
| `src/synox/discord/` 其他 | `bots.py`（BotSpec、設定檢查；頻道型 `guilds`／`role_map`／`trigger`／`rate_per_minute`）、`events.py`（`parse_event` 私訊、`parse_room_event` 頻道）、`rest.py`（`DiscordChannel`）、`gateway.py`（`INTENTS`／`CHANNEL_INTENTS`、`on_ready`）、`__init__.py`（`install`、`DiscordEntry`、`RoomEntry`／`RoomReply`／`RoomThrottle`、`MultiHome`、配對）。見 [discord.md](discord.md) |
| `src/synox/llm/` | `base.py`（`ChatAdapter`（`supports_vision`／`check_vision`）、`Message`（`images`）、`ImagePart`、`Reply`（含 `warnings`）、`ToolCall`、`ToolSpec`）、`vision.py`（看圖：`llm.vision`／`vision_model`／`vision_limits` 的檢查、`route`＝native／describe／none、`prepare`（格式、大小、像素、去 EXIF，Pillow 選用）、`describe`（兩段式）、`placeholder`（記憶的文字替身）、`PROMPT_NOTE`、`summary`（設定頁／doctor）、雲端名單 `cloud_supports`；[adr/0021](adr/0021-vlm-vision.md)）、`easy_llm.py`（openai／anthropic／gemini／openai_compat，經 `ntu_easy_llm.agent`，lazy import；有圖的 user 訊息 content 換成該家的 parts，靠 0.5.0 原樣傳遞）、`claude_code`（不支援圖）、`local.py`（kind=local 本地模型，SYNOX 內建、只用 urllib：`LocalAdapter`（ollama 的 `/api/chat` NDJSON、vllm／lmstudio／other 的 `/v1/chat/completions` SSE、無進展逾時＋總上限、截斷提醒；Ollama 的取樣參數 `sampling`／`options`＝Qwen3 不思考模式，[adr/0019](adr/0019-qwen3-no-think-sampling.md)）、`validate`（config 檢查）、`host_kind`／`url_warning`、唯讀的 `inspect`／`probe`、`report_lines`；[adr/0007](adr/0007-local-llm-platform.md)）、`local_advice.py`（context-size 建議：純函式 `advise`、`kv_bytes_per_token`、`system_ram`、`from_report`、`lines`、`option_label`）、`fake`、`claude_code`（`classify`＝失敗 → (kind, retry_after)【待實測真的輸出】；`internal_retries`＝`CLAUDE_CODE_MAX_RETRIES`，[adr/0053](adr/0053-deferred-ai-work.md)）、`textproto`（文字協定；`strip_think`、`parse_leaked`／`LEAK_MARKERS`＝救回文字裡的 `<tool_call>`／Qwen XML／MiniMax 呼叫，[adr/0009](adr/0009-leaked-tool-call-recovery.md)）、`factory.make_adapter`（`opener=` 給測試；`easy_timeout`：`llm.timeout`，openai_compat 指到 loopback／私網預設 450 秒；`router_cls=` 給測試）、`sources.py`（來源目錄、kind=source）、`kinds.py`（錯誤種類 → 中文）、`router.py`（備援 `llm.waterfall`）；[adr/0046](adr/0046-llm-source-tree-and-waterfall.md) |
| `src/synox/vault/` | `vault.py`（Fernet＋每檔 scrypt、`*.json.enc`；`for_user(id)`＝伺服器版每人的保管箱，HKDF 衍生）、`keyring.py`（DPAPI 包住主金鑰 `data/.synox.key`） |
| `src/synox/packs/` | `manifest.py`（pack.json v2 檢查＝第 1 關；`surfaces`／`data`（`_check_scope`、`default_data`、`cli_templates`）；`requires.synox`＝`synox_problem`、`requires.env`→`secret_env_names`、`fields[].kind`、`auth.fields`；工具頁用的 `category`、穩定度 `stage`（`STAGES`、`stage_label`／`stage_text`，沒寫＝alpha；/help 標題用 `loader.help_title`）、strict 時的說明欄位型別 `_field_doc_problems`、提醒 `doc_warnings`）、`secrets.py`（pack 的 secret：`PackSecrets`、`managed_fields`）、`scan.py`（ast 靜態掃描＝第 2 關；`_check_data_python`／`_check_data_cli`＝data 宣告的規則；`ImportContext`＝import 的來源、`_fold`＝拼出來的字串，審查 C #C5）、`lock.py`（`data/packs.lock`＝第 3 關；`trust`、`trust_of`）、`loader.py`（掃 `packs/`（＋`packs.dirs`）、`Pack`／`PackStore`／`store.of(user)`、`group_policy`、`surface_policy`（沒有 channel＝private_only）、`shared_write_admin`、cli 代換與 `build_argv`）、`kit.py`（照位置填的指令）、`envs.py`（`runtime.python／node = "auto"`：`Builder.plan`／`build(m, jobs, on_done)` 建 `data/envs/<pack>/`、`python_of`／`node_of`／`node_env` 給 loader 代換、`env_problem` 給 loader／doctor；`set_factory` 換實作） |
| `src/synox/packs/mcp.py` | kind=mcp stdio（P4a）：`Session`（JSON-RPC over stdio、讀執行緒、`request`／`notify`）、`handshake`（先 `discover` 探新版 2026-07-28，不是新版再 `initialize`／initialized；然後 tools/list；ADR 0072）、`spawn`（Windows Job Object）、`McpPool`（每個 key 一個長駐程序、`reap()` 閒置回收、`close_all`；`clock`／`spawner` 可換）、`Scope`／`PerUserScope`／`SharedScope`（介面）、`shape_of`（inputSchema → fields）、`to_arguments`、`needs_confirm_of`、`render_result`、快取 `data/mcp/<pack>.tools.json`、`doctor_notes`、`Backend`／`StdioBackend`（連法）、`redact`、`install`（loader 叫，兩種連法共用） |
| `src/synox/packs/mcp_version.py` | MCP 兩代的版本工具（ADR 0072，只用標準函式庫、用戶端與伺服器殼可共用）：版本清單、`_meta` 鍵、新版錯誤碼、`choose`（從對方清單挑版本）、`stamp`（蓋 `_meta`、保留確認 token）、`result_problem`（`resultType`）、`header_value`／`header_params`／`param_headers`（新版 HTTP 的標頭鏡射與 `x-mcp-header` 驗證） |
| `src/synox/packs/mcp_http.py` | kind=mcp http（P4b）：`HttpSession`（Streamable HTTP：POST JSON-RPC、JSON／單次 SSE 回應、舊版的 `Mcp-Session-Id`／新版的標頭鏡射、不跟轉址、舊版 DELETE 收尾）、`HttpBackend`（Bearer token 或 OAuth）、`parse_sse`、`new_session`（測試換掉） |
| `src/synox/packs/oauth.py` | 遠端 MCP 的 OAuth（選配）：`Flow`（PKCE＋state、貼回網址、換／更新 token 存 PackSecrets、`/<群組>_login／_code／_logout`）、`Listener`／`PasteListener`／`LoopbackListener`（只有介面，叫了就拒） |
| `src/synox/sdk/` | 給 pack 作者：JSON 信封、`Pack.load`、`init_pack`（預設不產生面板，`--panel` 才有）、`zip_pack`；`synox-sdk init｜check｜zip｜keygen｜sign｜verify｜notify`（`python -m synox.sdk`；簽章三個要 `cryptography`，單檔版沒有）；`protocol.py`＝`check --output／--exec`（工具協定 L0–L3，[tool-protocol.md](tool-protocol.md)）。說明 [sdk.md](sdk.md) |
| `src/synox/agent/` | `kernel.py`（一輪的核心，[adr/0048](adr/0048-turn-kernel.md)：`TurnContext`（turn id、對話鍵、父輪、深度、`TurnLimits`、`CancelFlag`、`TurnInbox`、出口代號 `EXIT_*`、`finish`、`child`）、`TurnHook` 與 `StartInfo`／`ModelInfo`／`ToolInfo`、app 層的登記表 `ActiveTurns`／`turns_of(app)`）、`trace.py`（追蹤檔 `data/agent_trace/<日期>.jsonl`：`Tracer`／`TurnTrace`／`NullTrace`、`STAGE_FIELDS`、`TraceHook`（order 10）、`omit_tool`、讀的 `turn_events`／`day_totals`；config `agent.trace`／`trace_text`／`trace_days`）、`tools.py`（葉節點 → ToolSpec；`description(node, app)`：pack.json 寫了 `commands[].ai.scenario` 的＝「用途。情境：…」（[adr/0013](adr/0013-tool-scenario-descriptions.md)），沒寫＝照舊；`CANNOT_DO`／`cannot_do_spec`＝「做不到」的偽工具，[adr/0011](adr/0011-cannot-do-exit.md)）、`loop.py`（`ai_decision`、一輪（`run_turn`／`wake_turn` 在對話鎖裡 `_open_turn`→`_close_turn`；`_turn_body` 是骨架：`_prepare`→`_step_model`→`_parse_reply`→`_answer`｜`_run_calls`→`_out_of_steps`，六個掛點）、用量；停止詞、救回洩漏的呼叫、連續失敗、步數用完的總結；`system_prompt`／`turn_layer` 呼叫 `prompt.py`（七層提示：身分、行為守則與承諾規則、能力清單（工具登記索引）、說明書索引、工具規格、使用者偏好、本輪規則＋時間最後一行；前四層多輪逐字相同）、`recite_line`＝多步覆誦目標（`llm.prompt_tail`，[adr/0017](adr/0017-tail-rules-and-time-last.md)、[0018](adr/0018-goal-recitation.md)）；`pick_tools`、`_fit`、`_cap`）、`claims.py`（完成宣稱檢查：`verdict`／`claims`／`forged`／`progress_only`、`Evidence` 證據帳本、修正字句、`guard_on`（auto＝本地／私網來源）；[adr/0008](adr/0008-completion-guard.md)）、`auto.py`（「auto」開關的共用判斷：`weak_source`＝kind=local 或指到 loopback／私網的 openai_compat、`switch_on`、doctor 的 harness 行）、`toolpick.py`（每輪工具數上限：2-gram 排序、永遠保留 `system__cannot_do`／`skill_read`／系統指令（不寫死 `remind__*`，問工具登記索引的 `keep_for(app)`，[adr/0030](adr/0030-tool-registration-index.md)）、觸發字加分、`llm.max_tools`；[adr/0014](adr/0014-per-turn-tool-cap.md)）、`skillload.py`（讀說明書就載入工具，[adr/0056](adr/0056-skill-read-loads-tools.md)：`enabled`（`agent.skill_load`）、`units`（每個看得到的工具／系統能力一個可讀單位，沒有 SKILL.md 也有）、`read_spec`、`plan`（每次／每輪／整段對話的上限）、`Toolset`（一段對話載入過的，只加不換、輪界才收）、`not_loaded`、`remote_source`／`withheld`（私人工具不給遠端來源）、`problems`（靜態檢查，doctor 用）；loop 的 `skill_mode`／`_skill_turn`／`_skill_read`）、`context.py`（context 預算：`estimate`、`fit`（Qwen-Agent 式分級截斷）、`cap_result`、`llm.context_size`／`llm.tool_result_chars`；[adr/0015](adr/0015-context-budget.md)、[0016](adr/0016-tool-result-cap.md)）、`validate.py`（第 4 關呼叫驗證）、`delimit.py`（第 5 關工具結果分隔符；`forged_input`＝使用者原話裡偽造的 SYNOX 分隔符，[adr/0054](adr/0054-agent-loop-a-pack.md)）、`said.py`（工具呼叫之前寫的字：`worth_keeping`、`merge`，adr/0054）、`media.py`（Telegram 私訊的照片 → 記憶體裡的位元組：`telegram_image`、`fetch_telegram`（getFile＋串流、超過上限就停、不寫檔）、`telegram_loader`＝給 `run_turn(images=…)` 的延遲載入；[adr/0021](adr/0021-vlm-vision.md)）、`budget.py`（伺服器版成員每月額度；`BotPool` 頻道型 bot 一池）、`room.py`（頻道 AI：`RoomAgent`、`redact_reply`）、`capture.py`（`CaptureApi`；`note_structured`／`for_ai`＝給 AI 的那一份；`CardRunApi`＝核准卡按 ✅ 之後執行用：照常送給人、順便記下）、`structured.py`（給 AI 的結構化結果：信封的 `ai`／`data` → message＋精簡 JSON，一定合法、在上限內；`for_people` 拿掉 `ai`；規劃 11.6）、`approve.py`（核准卡；AI 發的卡記得 `waker`）、`wake.py`（核准卡按了之後叫醒 AI：`CardOutcome`、`event_text`、`QUIET`、連續最多 `MAX_WAKES`＝3 次；規劃 11.10）、`ask.py`（AI 問使用者，[adr/0059](adr/0059-ask-user-buttons.md)：內部工具 `system__ask_user` 的 `clean`（選項當資料）、`markup`、`AskDesk`（只在記憶體：問題、「我正在聽」、`on_button`、`claim_reply`）、`start_answer`（答案＝人話的一輪）、`set_reply_to`／`with_reply_to`／`install_entry`（Telegram／Discord 的「回覆哪一則」））、`skills.py`、`aicall.py`（叫 AI 的同一個入口 `call(app, purpose, fn)`＋`AiHealth`（只在記憶體）＋`retryable`，[adr/0053](adr/0053-deferred-ai-work.md)）、`deferred.py`（AI 不可用時的延後工作：`consider`／`on_llm_error`、`DeferredStore`（`data/agent_deferred/<id>.json.enc`＋沒有字的 `index.json`，`DEFERRED` 鏈）、`Releaser`（runtime 任務 `system.agent_deferred`、探測、放出來、卡、`/ai_retry_list`）、`DeferredHook`）、`quota.py`（工具提供的額度查詢，[adr/0066](adr/0066-quota-oracle-hook.md)：`Oracles`（找、問、記；`candidates`／`ask`／`view`）、`normalize`（只讀資料）、`source_kind`、`MAX_SKIP_S`）、`memory_store.py`（AI 對話記憶存檔，[adr/0049](adr/0049-agent-memory-store.md)：`MemoryStore`（`data/agent_memory/<id>.json.enc`，`MEMORY` 鏈）、`person_of`／`key_name`／`key_of`、`clean_messages`；loop 的 `set_memory`／`_ensure`／`_flush`）、`delegate.py`（子 agent 派工 `system__delegate`，[adr/0052](adr/0052-subagent-delegation.md)：`enabled`／`offer`（開關、深度、每輪次數、剩下的步數）、`narrow`（工具只能收窄）、`check_args`、`SubRun`／`SubOutcome`、`result_text`、`merge_evidence`（`Evidence.via`）、`SubCaptureApi`（子輪什麼都不送給人；放行到真的 channel 的只有白名單 `PASS_THROUGH`）；子輪本身在 `loop.py` 的 `_delegate`／`_sub_turn`／`_sub_step`／`_sub_body`）、`workers.py`（有名字的工作者，[adr/0069](adr/0069-named-workers.md)：`parse`（嚴格的 frontmatter，看不懂就拒）、`scan`／`roster_of`（只載入 `workers.lock` 指紋對得上的）、`approve`／`revoke`；終端機指令在 `workers_cli.py`）、`turnout.py`（一輪的送出匣，[adr/0050](adr/0050-turn-delivery-status-card.md)：`TurnOutbox`（答案 → 面板 → 核准卡 → 提醒 → 錯誤、一輪一則響）、`quiet_send`／`sender`（Telegram post＋disable_notification、Discord quiet）；loop 的 `say`／`_emit`／`_emit_call`／`_desk_kw`）、`statuscard.py`（狀態卡：`support`、`StatusCard`（開卡在這一輪的執行緒、改卡在自己的執行緒、5 秒節流、429、收卡）、`StatusCardHook`（order 20）、`step_for_tool`） |
| `src/synox/privacy/` | 隱私瀏覽模式（[adr/0078](adr/0078-private-browsing-mode.md)，說明 [privacy-mode.md](privacy-mode.md)）：`__init__.py`（`Sessions` 登記表：開、關、閒置／最長／網頁沒來問、`end_surface`；`tag_of`／`allowed_here`／`node_private`；log 遮罩 `quiet_logs`；給 AI 的字 `AI_SHOWN` 等）、`commands.py`（`/private on|off`、`problem`、`install`）、`texts.py`（12 種語言，照 lang.txt）；私人輸出的合約在 `packs/private_out.py`；網頁 `static/privacy.js` |
| `src/synox/hub/` | 外部入口（[adr/0071](adr/0071-cli-hub-external-callers.md)，說明 [cli-and-other-ais.md](cli-and-other-ais.md)）：`protocol.py`（線上格式、op、MCP Tasks 的狀態名、錯誤碼與 exit code、上限）、`paths.py`（使用者資料夾裡的收發資料夾、這份 SYNOX 的代號、連結檢查、`is_elevated`）、`spool.py`（`Spool`＝SYNOX 拿請求：先改名進 work 再 lstat、過期丟掉、回覆、清理；`Client`＝命令列寫請求、等回覆）、`settings.py`（保管箱 `data/hub/settings.json.enc`，`HUB_SETTINGS`；明文的關掉記號 `data/hub/off`）、`service.py`（`HubService`、`install`：runtime 任務 `system.hub`、分派、上限、稽核、A 的任務執行）、`call.py`（B：`Caller.catalog`／`call`，照 AI 工具呼叫的順序）、`tasks.py`（`TaskStore`＝`data/hub/tasks.json.enc`、`HUB_TASKS`；`CallWaker`＝核准卡的 waker；`HubTurnHook`＝出口對狀態、外部交辦那一段的每一輪標記 `in_hub_turn`）、`gate.py`（外部入口發起的 WRITE 要卡，`validate.wants_confirm` 叫）、`client.py`／`cli.py`（`synox call｜do｜task｜mcp｜hub`）、`mcp_server.py`（`synox mcp`，stdio、新舊兩代）、`web.py`＋`web/static/hub.js`（設定 → 🔐 安全的卡）、`skill.py`（給外部 AI 的 SKILL.md） |
| `src/synox/evals/`、`evals/assistant/` | 對話助理的離線評測（量，不改助理）：`cases.py`（題目格式、`DISTRIBUTION`、範例網域檢查；`images`＝每一輪附的假圖，`evals/assistant/images/`，[adr/0021](adr/0021-vlm-vision.md)）、`fake_tools.py`（假工具掛成指令樹的葉節點）、`replay.py`（`ReplayAdapter` 照劇本回話、`run_case` 用 `app.build` 建暫存的整支 SYNOX 跑真的 `AgentLoop`、不同步＝`replay_mismatch`、`stamp`）、`checks.py`（硬檢查、拒絕／替代標記、簡體字表；`claimed_without_call` 每題都跑、`must_call` 的 `any_of`、`cannot_do`＝missing_tool 題）、`report.py`（決定性的文字＋JSON；`metrics`＝Reliable Pass Rate、工具觸發 F1、第 4 關通過率，`merge_repeats`＝重跑 N 次的合併，[adr/0020](adr/0020-eval-missing-tool-param-and-metrics.md)）；題目與劇本在 `evals/assistant/`（不進發佈物：`make_zip.ROOT_ONLY_DIRS`）。**沒有真跑的路徑**，要加先看 README 最後一節 |
| `src/synox/runtime/` | 常駐的排程迴圈與常駐助理（[adr/0001](adr/0001-runtime-loop-heartbeat-mother-session.md)，網頁合約 [runtime-api.md](runtime-api.md)）：`loop.py`（`RuntimeLoop`／`Task`：睡到最早的 next_due（最多 5 秒）、`next_hint`／`poke`、每個任務自己的執行緒、逾時（逾時的那條還沒回來前不開同一個任務的下一次，adr/0065 §5）、退避、連續 5 次失敗通知一次、`report`、`peer_states`、`data/runtime/state.json`（狀態或失敗數變了才馬上寫，只差執行時間的最多每 `SAVE_GAP` 秒寫一次））、`heartbeat.py`（`system.heartbeat`、快照與「沒事別吵」的規則）、`mother.py`（`MotherSession`：沒有工具、自己的記憶在保管箱、`NOTIFY:`／`SOUL+:` 格式）、`soul.py`（`SoulStore`：保管箱、追加規則、稽核、超過上限時挑筆記）、`ledger.py`（`SoulLedger`：助理筆記的來歷、等擁有者確認的提議、收起來的、整理 `system.soul_tidy`、遺忘、匯出；[adr/0005](adr/0005-soul-ledger-memory-provenance-review.md)）、`habits.py`（soul.md「習慣與規則」段的〔鍵=值〕：解析、型別、放寬、`declarations`／`values_for`、`{prefs_file}` 暫存檔、網頁與 doctor 的檢視；純函式）、`habit_card.py`（系統群組 `soul`：`soul__propose_habit` 只出卡、擁有者按 ✅ 才 `set_habit`、❌ 進帳本 suppress；範圍只收 human／ai）、`habit_import.py`（`python -m synox import-legacy schedule-rules`；[adr/0031](adr/0031-soul-habits-and-prefs.md)）、`activator.py`（`Activator`／`Rule`：狀態一變照規則觸發下一件、靜態找循環、連動串的層數與總件數、每條規則的冷卻與每小時上限、全部的總量、斷路器與重設、留給心跳的待處理；[adr/0004](adr/0004-activator-event-driven-rules.md)）、`automation.py`（`Automations`：pack.json 的 `schedule`＝loop 任務 `pack.<名字>.<id>`、`on`＝連動規則；到點以擁有者經 `policy.decide`＋第 4 關，要確認卡的排進「等你處理」；`data/runtime/automation.json`；[adr/0061](adr/0061-agenda-and-pack-automation.md)）、`agenda.py`／`agenda_api.py`（`/api/agenda`：只讀的總表，動作轉交各來源本來的 API）、`settings.py`（config `runtime` 的預設與檢查，含 `activator.rules`）、`web_api.py`（`/api/runtime/...`）、`__init__.py`（`install`、`report`／`ingest_envelope`／`peer_env`，`Runtime.use_fakes` 給測試） |
| `src/synox/schedule/` | `store.py`（伺服器版 `store.of(user)` 每人一份、`all_stores()`）、`runner.py`（`tick` 由 runtime 的任務 `system.schedule` 叫：睡到下一件事的時間（`next_wake`）、最多每 10 秒一次，清單有寫入就 `poke` 馬上重看；沒有 runtime 才自己開執行緒；via=ROUTINE，以檔案主人的身分跑）、`commands.py`（`install_system_remind`＝系統指令「⏰ 提醒（系統）」`/remind_*`，app.build 在載入 pack 之前掛；`/schedule_*`）；提醒必達（[adr/0029](adr/0029-reminder-delivery-on-notify-hub.md)）：`reminder.py`（一筆提醒／待辦的格式，契約）、`engine.py`（`ReminderEngine`：到點、晚了補響、交給送達層）、`receipt.py`（排程回執，契約）、`actions.py`（`ReminderActions`：任何管道按的完成／延後）、`timeparse.py`（「半小時後」「明天 9 點」，讀法差很多時反問） |
| `src/synox/web/` | Web UI：`server.py`（`WebUI.route(method, path, headers, body, session)` 做全部判斷；`_Handler` 是薄殼；只綁 127.0.0.1）、`channel.py`（`WebChannel`＝SDK Channel）、`chats.py`（每人的對話紀錄，密文）、`tokens.py`（一次性登入連結、cookie session）、`static/app.html`（一頁、vanilla JS；設定頁分頁＝`#settings:<tab>`，安裝 pack 的頁＝`#packs`：待核准清單、步驟 `synox:install-step` 事件、`window.SynoxInstall` 入口）、`__init__.py`（`install`、`/web`、`/web_off`）；工具頁：`toolpage.py`（指令卡與參數表單的資訊 `command_info`、群組排版 `effective`／`parse_layout`、每人的偏好 `UserPrefs`＝`data/web_prefs/<id>.json.enc`）＋`static/tools.js`／`tools.css`；工具摘要卡（ADR 0060）：`glance.py`（`Glances`：讀、每張卡逾時、動作的代號與重驗、每分鐘上限）、`toolbar.py`（每人的釘選，`TOOLBAR` 有版本）、`static/glance.js`（🔔 面板的工具分頁、「⋯」、側欄小標籤；合約在 `packs/glance.py`）（`server.render_app` 換掉 app.html 的 `<!-- include: … -->`，同一個 nonce） |
| `src/synox/web/apps/` | 工具服務（[adr/0024](adr/0024-tool-apps-services.md)）：`manager.py`（`AppManager`：開關、埠、閒置、交接票；`start` 只收 web／telegram）、`site.py`（`AppSite.handle`：一個工具的站，C4–C6.1）、`listen.py`（唯一開埠的地方，`127.0.0.2`）、`sessions.py`（交接票、app 登入，綁在有 `alive()` 的上一層）、`spec.py`、`audit.py`（`data/apps_audit.jsonl`、`safe_trace`）、`web_api.py`（主機台的 `/api/apps…`、`POST /apps/<名>/open`）、`commands.py`（`/apps`、`/app_open`、`/app_close`）、`testing.py`（`AppClient`、`FakeListen`）；共用元件 `static/appkit.js`／`appkit.css` |
| `src/synox/guard/` | 門禁核心（[adr/0025](adr/0025-guard-core-and-stepup.md)）：`origin.py`（來源）、`inputs.py`（輸入的基本檢查）、`limits.py`、`audit.py`（`data/security_audit.jsonl`）、`stepup.py`（手機驗證器）、`scope.py`（callers／stepup）、`store.py`、`qr.py`、`commands.py`（/unlock）、`web_api.py`（/api/stepup）、`cli.py`（`python -m synox stepup`）、`testing.py` |
| `src/synox/web/remote/` | 手機入口（[adr/0026](adr/0026-remote-tool-apps.md)）：`manager.py`（`RemoteManager`：前提、開、關、時間）、`gate.py`（`RemoteGate.handle_raw`：進門頁、鑰匙＋新碼、白名單轉給工具站）、`tunnel.py`（`Tunnel` 介面、`CloudflaredTunnel`）、`binary.py`（通道程式的雜湊與核准）、`commands.py`（`/app_remote`）、`web_api.py`（`/api/remote…`）、`testing.py`（`FakeTunnel`、`RemoteClient`）；請求檢查在 `guard/http.py`；進門頁 `static/remote_enter.*` |
| `src/synox/present/` | 呈現層（[presentation.md](presentation.md)，`config.json` `presentation.enabled`，**預設關**）：`blocks.py`（區塊、Span、信任等級 system／assistant／external、`safe_url`、`visible`）、`markdown.py`（Markdown／純文字 → 區塊，不用第三方套件、不丟例外）、`telegram.py`／`discord.py`／`web.py`（輸出；切割在 `split.py`、表格降級在 `tables.py`、寬度在 `width.py`）、`__init__.py`（`render`、`deliver`）。只接 AI 回覆（`AgentLoop.say`、`RoomAgent.say`）；按鈕群／確認卡只有 system 才是真的按鈕；網頁送 JSON 區塊給 `static/blocks.js`（textContent） |
| `src/synox/packs/glance.py` | 工具摘要卡的合約（ADR 0060）：`parse_decl`（pack.json `web.glance` 的 route＋可以按的指令）、`normalize`（`glance: 1` → 截斷過的卡片）、`normalize_input`／`input_problem`（輸入欄 text／number／choice／date／time）、`arg_problem`、`problems`／`preview_lines`（給 `synox-sdk run`／`check`）。純函式，不碰網頁與指令樹 |
| `src/synox/packs/cards.py`、`src/synox/cards.py`、`src/synox/packs/actions.py` | 聊天裡的摘要卡（ADR 0077）：`packs/cards.py`＝合約（`parse_decl`（pack.json `cards.actions`）、`field_problems`（`commands[].card`）、`pop`、`normalize`（`card: 1` 截斷）、`problems`、`render_text`／`markup`／`preview_lines`），純函式；`cards.py`＝`CardDesk`（`show`：只在私訊、`unwrap` CaptureApi／MultiHome、一事一卡原地改、改不動退回新的一張；`on_button`：代號、每分鐘上限、重驗、SYNOX 的確認、送進 dispatcher）、`Places`（`data/cards.json`，`datastore.core.CARDS`）、`install`（app.build；綁 `sxcard:` 到 `help`）；`packs/actions.py`＝0060 與 0077 共用的按鈕規則（`problem`、`needs_confirm`、`command_text`、`gate4_text`） |
| `src/synox/packs/signing.py` | 工具簽章與標章（ADR 0028）：`OFFICIAL_PACK_PUBLIC_KEYS`（擁有者貼公鑰的地方，現在空的）、`pack.sig.json` 的 `verify_folder`／`verify_zip`／`sign_zip`、`lookalike_problems`（非官方寫「官方／SYNOX」標紅）、`summary_block`、`SAFETY_NOTICE`；私鑰只有 `synox-sdk keygen／sign` 讀，SYNOX 本身從不碰 |
| `src/synox/packs/packwarn.py` | pack.json 的標記警告（ADR 0041）：`parse`（形狀、清理、壞格式換成 `malformed_warning`）、`official_problem`（官方＋`vendor_no_security_guarantee` 拒）、`accept_problem`／`unaccepted_codes`／`merge_accepted`（第一次啟用要確認，記在鎖的 `accepted_warnings`）、顯示用的 `badge`／`lines`／`agent_note`／`for_agent`／`AGENT_RULE` |
| `src/synox/packs/adopt.py` | 「送去安裝頁檢查」：`stage_unlocked(name, packs_dir, data_dir)`（沒鎖的 pack 原地打包 → `admin.stage`，summary 多 `adopt`）、`install(token, …)`（原地那份 `upgrade.archive` 到 `_removed` → `install_staged`，失敗搬回） |
| `src/synox/web/paneltickets.py` | 面板的票（ADR 0028 §5）：`PanelTickets.issue／get／drop_session／drop_all`，只在記憶體、只存雜湊、綁 pack＋session＋tg_id、8 小時；`server.py` 的 `POST /api/packs/<name>/panel-ticket`、`GET /packs/<name>/panel/<票>/[api/<route>]` 用 |
| `src/synox/packs/admin.py` | `.synoxpack`：stage（zip 檢查（重複路徑、大小寫相撞、一邊解一邊數位元組）→ 簽章（`signing.verify_folder`，⛔ 被改過＝GateRefused）→ 第 1、2 關；記 zip 的執行位元、不解出 `__pycache__`；summary 第一塊是 `signature`＋`safety_notice`）→ install_staged（再驗一次＋T2 要 `trust_publisher`＋第 3 關寫鎖）／移除到 `packs/_removed/`／`reload()`（Web UI、`synox install` 共用）；`list_staged`（待核准清單，順便清掉過期／半套的暫存）／`discard_staged`；`format_tier`／`red`＝T2 的紅字段 |
| `src/synox/packs/tier.py` | 信任層級（SDK P7）：`assess`（T0／T1／T2＋掃不到內容的檔、外部程式、runtime auto 套件）、`warning_lines`、`confirm_problem`（publisher 一字不差）、`reconfirm_reasons`（升級）、`lock_fields` |
| `src/synox/packs/upgrade.py` | 同名再裝＝升級：`staged_upgrade`（「改了什麼」、semver 版本檢查，權限變大的標 alert＝紅字）→ `upgrade_staged`（舊的搬到 `_removed/<name>-<版本>-<時間>`＋旁邊留舊鎖、鎖換新）；`rollback`（`python -m synox packs rollback <name>`）。資料不在 pack 資料夾，不動；資料 schema 升級由 pack 自己負責 |
| `Install-Pack.bat`、`scripts/pack_zip.py` | 點兩下／拖上來的 `.synoxpack` 的落點；打包。檔案關聯：`shortcuts.synoxpack_keys`（HKCU `Software\Classes`：副檔名、`OpenWithProgids`、`SYNOX.Pack` 的 `DefaultIcon`＝`src/synox/assets/synoxpack.ico`（`scripts/make_pack_icon.py` 畫的，決定性）、`shell\open\command`）、`register_synoxpack`（同值不重寫，回改了哪些）／`unregister_synoxpack`（`.synoxpack` 指到別人就不動）；`python -m synox filetype register｜unregister｜status`（`Setup.bat`→bootstrap.ps1 呼叫；精靈沒勾＝unregister；`Uninstall.bat` 用 uninstall.ps1 刪）。**測試只寫拋棄式的 `Software\SYNOX-test-<亂數>\Classes`（`classes=`）並刪乾淨**，不碰真的關聯。拖進網頁：`static/packdrop.js`／`packdrop.css`（INCLUDE；只把檔交給設定頁的 `#pack-file`＋`#pack-upload`，不另開 API）；伺服器 `pack_upload` 驗 Content-Type、大小，`admin.stage` 驗 zip 檔頭 `ZIP_MAGIC` |
| `src/synox/backup.py` | `export_backup`／`read_backup`：data/ 的 zip 用保管箱主金鑰加密（`Vault.encrypt_bytes`） |
| `src/synox/wizard/` | `pages.py`（tkinter 畫面：這台給誰用 → token → 配對 → AI → 完成）、`logic.py`（寫 config、mode、AI 頁的 helper、金鑰進保管箱；`env:` 照原樣）、`telegram_probe.py`（getMe、配對碼）、`shortcuts.py`；`init_cli.py`（文字版 `synox init`：同一份 config，`Prompter` 可換、`--non-interactive`／`--dry-run`）、`tools.py`（工具庫：位置規則＝`packs.library` → `<SYNOX>/tools`、讀 `index.json`、`file_of` 對檔名與 sha256、`pick` 名字或組合；`packs/library.py` 也用它） |
| `scripts/` 發佈 | `make_zip.py`（`release_files`＝會發出去的檔案，`--tools`／`--wheelhouse`；`INTERNAL`＝只給 git clone 的開發用檔案，ZIP、安裝程式不帶，`.gitattributes` 的 export-ignore 與 `synox.iss` 的 `[InstallDelete]` 要跟它一致）、`lock_deps.py`（`requirements.lock`，只讀已裝的版本與本機 wheel）、`stage_installer.py`（安裝程式的 stage：只複製）、`clean_room_check.py`（乾淨副本＋清掉這台的環境跑一遍）；`setup/installer/synox.iss`（Inno Setup，每個使用者自己裝） |
| `src/synox/doctor.py` | 健康檢查（不改任何檔、不產生金鑰） |
| `src/synox/health/` | 工具健康（[tool-health.md](tool-health.md)）：`failure.py`（失敗信封 v1、類別碼表、正規化、`ai_line`）、`state.py`（狀態機、指紋）、`store.py`（`data/health/tools.json.enc`，保管箱）、`settings.py`（config `health`）、`__init__.py`（`HealthRegistry`、fail open 的入口 `observe_*`／`hidden`、runtime 任務 `system.health`）。loader（cli）、`packs/mcp.py`、`agent/loop.py` 只經這些入口；權限仍只看 `policy.decide` |
| `src/synox/brand.py` | 終端機門面：歡迎畫面（`show_banner`；`BANNER_COMMANDS`＝沒參數／run／open／wizard／init／doctor／about）、`about_text`、`TIPS`。只在互動終端機印；`--quiet`、`SYNOX_NO_BANNER`、`CI`、管線＝不印（既有輸出一個字都不變），`TERM=dumb`＝一行，`NO_COLOR`＝不上色；Windows 主控台 code page 不是 65001（cp950）或 `SYNOX_ASCII=1`＝ASCII logo。預覽 `docs/ui/cli-welcome.txt`（`scripts/make_cli_welcome.py`） |
| `src/synox/notify/` | 通知中心（[notifications.md](notifications.md)）：`hub.py`（同一則送網頁、Telegram、Discord；`notify.install` 把 `app.notify_owner` 換成 hub 的）、`channels.py`（送達層的管道，包住 hub 的送法）、`turnout.py`（要確定送到的那幾則：每人一份、重開照樣重試）、`delivery.py`（送達介面，契約）、`desk.py`（跟電腦提醒視窗與哨兵的檔案溝通，不開埠，契約）、`deskapp.py`（`install_delivery`：佇列、視窗、誰是提醒引擎）、`alarms.py`（接下來會響的、可能漏掉的原因）、`inbox.py`（收件夾：別的程式丟的紙條＝純文字通知，[adr/0068](adr/0068-tool-protocol-and-inbox.md)）、`store.py`、`web_api.py`；`install_buttons` 在 app.build 最後裝（[adr/0029](adr/0029-reminder-delivery-on-notify-hub.md)） |
| `src/synox/remindwin/` | 電腦提醒視窗＋提醒哨兵（Windows 個人版）：`logic.py`（不開視窗就能測的邏輯）、`window.py`（tkinter，只負責畫）、`sentinel.py`（`python -m synox sentinel`：SYNOX 沒開時當提醒引擎，開著時讓位）、`launcher.py` |
| `src/synox/update/` | SYNOX 自己更新（[adr/0023](adr/0023-updates-and-hotfixes.md)）：`check.py`（只在按了或打開每週檢查時才連網）、`prepare.py`（`Update.bat` 的前半段：下載、驗 SHA256／簽章、解到暫存）、`signing.py`（`release.json` 的 Ed25519、`RELEASE_PUBLIC_KEYS`）、`web_api.py`（卡片；網頁一鍵更新＝背景 prepare＋`Update.bat -Apply -FromWeb`，只收有簽章的，[adr/0047](adr/0047-web-update-and-deps-sync.md)）、`deps.py`（`synox run` 開頭把 `.venv` 的套件補到這版要的，選裝組記在 `data/deps.json`，失敗照常啟動）；換檔與退回在 `setup/update.ps1` |
| `src/synox/helpui/`、`src/synox/aliases.py`、`src/synox/web/api_commands.py` | 新的 `/help`（工具按鈕 → 工具卡 → 指令卡，白話＋範例；`/help all` 照舊）；每人自己的指令符號與名字（例 `@記帳`，[commands.md](commands.md)）；網頁的 `/api/help`、`/api/aliases` |
| `src/synox/tour/`、`src/synox/tutorials.py` | 新手教學引擎（`/tutorial`，[tutorials-engine.md](tutorials-engine.md)）：內建 `tour/tours/*.json`、畫面位置只能用 `tour/anchors.py` 的名字（不寫 CSS 選擇器）；`tutorials.py` 給圖文教學頁的路徑 |
| `src/synox/theme/` | 外觀（換裝，[themes.md](themes.md)）：token 與 slot 的合約（`contract.py`）、SVG／CSS 消毒（`sanitize.py`）、外觀包 `kind=theme`（`pack.py`）、每個人選哪一套（`appearance.py`） |
| `src/synox/identity.py`、`src/synox/telegram_link.py` | 身分對照：（通道, 外部 id）→ 內部使用者 id（`data/identities.json`；伺服器頻道用負號 id）；擁有者沒有 Telegram id 時之後在網頁配對 Telegram（資料不用搬） |
| `packs/` | **出廠是空的**（2026-11-12，[legacy/builtin-packs.md](legacy/builtin-packs.md)）：使用者裝的工具的落點（`PACK_DIRS` 只有它），只有 `README.md` 進 git。所有工具的正本在 **SYNOX_Libs**（工具庫，另一個 repo；ADR 在它的 `docs/adr/0001`） |
| ~~`connectors/`~~ | **已拿掉**（2026-11-12 搬走、2026-11-13 連說明都刪了，[legacy/connectors.md](legacy/connectors.md)）：以前的 notion、todoist、google-calendar、apple-reminders 連同測試在 SYNOX_Libs；loader 不掃、`BUNDLED` 是空的；舊版解壓縮蓋過來留下的 `connectors\` 不會被載入 |
| `src/synox/packs/library.py` | 「還沒裝任何工具、去哪裡裝」：`installed_tools`（不算 `BUNDLED`；現在是空的）、`empty_hint`／`start_hint`（/start、/help 只給擁有者）、`install`（包 SDK 的 /help）、`status`（網頁 `/api/tools`、`/api/settings` 的 `library`）、`doctor_lines`；工具庫位置＝`config.json` 的 `packs.library`（`library_location`，不寫死路徑） |
| `sdk/` | 單檔 SDK `synox_sdk.py`（產生的）＋`pyproject.toml`（`pip install <SYNOX>/sdk`＝`synox-sdk` 套件，版本讀 `SDK_VERSION`） |
| `tests/fixtures/packs/` | host 測試用的 money／notes（下架前的凍結複本，不是正本、不加功能）；提醒直接測核心的 `/remind_*` |
| `src/synox/connect.py` | `python -m synox connect <pack>`（例如 `connect apple-reminders`；入口屬於工具本身，SYNOX 不再附 `.bat`；要先從工具庫裝好那個工具）：照 pack.json `auth.fields` 用 getpass 問帳密，存進 `pack_secrets`（`src/synox/packs/secrets.py`，保管箱的鍵 `packs/<pack>/<field>`；跟 Web UI 工具頁「連接」表單是同一份）。帳密不經聊天：Telegram 會留紀錄、`[ROUTE]` log 印指令全文 |
| `Setup.bat`、`setup/bootstrap.ps1` | 一鍵安裝；`Start.bat`／`Stop.bat`／`Console.bat` |
| `src/synox/datastore/` | 資料版本與逐版升級（ADR 0044，[data-migrations.md](data-migrations.md)）：`versioned.py`（版本號、原子寫入、檔案鎖、備份）、`migrate.py`（`Chain`、升級 JSON／密文／旁檔／SQLite／資料夾）、`core.py`（`config.json`、`packs.lock`、`pack_data.json`，啟動時升）、`packdata.py`（工具的 `data_schema`、載入前升）、`report.py`（doctor、`data` 指令、設定頁共用）。**不變式：改任何持久化資料的格式＝加一個 `v→v+1` 步驟＋舊格式假資料的測試；寫檔先過 `Chain.upgrade_data`；不跳號、不降級** |
| `tests/` | pytest；`conftest.py` 的 `make_bot` 用測試用的 packs＋真的 Vault＋`FakeAdapter`＋SDK `BotHarness`。測試期間 `loader.PACK_DIRS` 一律換成 `tests/fixtures/packs`（autouse `_test_pack_dirs`；不讀 repo 的 `packs/`），伺服器版的 make_bot 先把三個測試 pack 鎖成 core。空 host 的測試在 `tests/test_empty_host.py`。要讀工具庫的測試（`SYNOX_LIBS=<工具庫>`，沒有就跳過）：`test_empty_host` 的「工具庫每個工具打包→裝進空 host」、`test_smoke_real` 的四個服務、`test_sdk_p2_secret` 的 connector 不被 SYNOX 管 secret。connector 自己的測試在工具庫。穩定度 `stage` 的測試在 `tests/test_stage.py` |
| `docs/` | 文件，索引在 [README.md](README.md)（新文件要登記在那裡）。產品文件是頂層的 `*.md`；`adr/` 架構決定；`handoff/` 給使用者的真機測試教學；`legacy/` 下架說明；`QuestionToUser.md` 等擁有者拍板的問答；`lab/` 實驗、研究、提案（`lab/discussions/` 設計討論、`lab/cross-repo/` 請別的 repo 做的事）。**已發佈頁面的本機副本不能搬**：`landing/`、`guide/`、`installer/`、`tutorials/`（執行時讀取）、`artifacts/`、`lab/design/`（`artifacts.json` 的 `local`、頁尾路徑、`tests/test_artifact_registry.py`） |

## Invariants

SDK 的 12 條照用（只 vendor 了套件、沒有 vendor 文件；原文在 ISDTeleKitSDK repo 的 AGENT.md：唯一的 `authorize()`、
權限沿樹只收緊、指令名由路徑產生、按鈕綁節點、核心不認識 Telegram、等待都有期限、表單、🔐 fail closed、
jsonstore、外部程式經 JobRunner、回覆走 handler 的 api、角色階梯是參數）。SYNOX 多的（spec §7）：

1. **AI 能不能用一個節點只有一個判斷**：`agent/loop.py` 的 `ai_decision(app, user, node)`＝`policy.decide(via=AI)`。工具清單、每次呼叫、
   排程裡包的指令都問它。`effect=DANGER`（含 `Node.effect_of` 算出來的）、要 /sudo、有驗證碼欄位的 → 一律核准卡。
   驗證碼欄位不出現在工具 schema（`tools.schema` 跳過 `fresh_code`），核准後由人那一端照常問碼。
2. **adapter 只會聊天**：`llm/*` 不 import registry、不拿 Telegram api。換 LLM 只改 `config.json` 的 `llm`。
3. **pack 不互相 import、不自己開檔**：資料經 `pack.store`（vault → 密文）；每個人的檔案經 `pack.path_of(user, …)`
   （`data/users/<id>/<pack>/files/`，擋 `..`）；全部人共用的檔案經 `pack.path()`（伺服器版 `data: user` 的 pack 呼叫丟 `PackPathError`）。
   共用的放 `synox`（例如 `synox.packs.kit`）。
4. **安裝不需要使用者打任何指令**：Setup.bat 之後全部在視窗裡點。
5. **沒有隱藏的背景程式**：Start.bat 開看得到的（最小化）視窗；開機自啟是使用者在精靈裡勾的。登入時常駐（[adr/0070](adr/0070-autostart-supervisor-tray.md)）只能本人在電腦前 `synox autostart on`、工作排程器裡看得到（不設 Hidden）；有托盤＝狀態在托盤，沒裝托盤＝監工把 SYNOX 開在最小化的視窗（關掉＝停止）。開機服務（[adr/0073](adr/0073-boot-service-low-privilege.md)）只能本人在電腦前 `synox service install`（打 yes＋一次 UAC），在 Windows「服務」裡看得到、托盤看得到。
6. **.bat 只用 ASCII＋CRLF；.ps1 UTF-8 有 BOM＋CRLF；requirements.txt 只用 ASCII**。`.gitattributes` 的萬用規則放第一行（後面的規則才蓋得過它）。
7. **測試不綁埠、不連網、不開 Telegram、不開 `claude`**；requests 用假的 session，`claude` 用假的 runner/which；
   Web UI 測 `WebUI.handle()`／`route()`，不開 `ThreadingHTTPServer`。
8. **repo 裡沒有真名、token、Telegram id 或個人資料**；`config.json`、`data/` 在 `.gitignore`。範例一律佔位字。
9. **主機台只綁 127.0.0.1；工具服務（與之後的遠端閘門）只綁 127.0.0.2、只由 `web/apps/listen.py` 開埠**。
   主機台：`web/server.py` 的 `HOST`，不從 config 讀；對外是營運者的反向代理＋TLS。
   工具服務（[adr/0024](adr/0024-tool-apps-services.md)）：`listen.APP_HOST = "127.0.0.2"`，不從 config.json 讀、沒有環境變數、不經 `bind_host()`；
   整個 repo 新增的 `_Server(` 只有 `listen.py` 那一個。app 的埠**不用 cookie**（不讀、不發），只能用主機台發的一次性交接票進（30 秒、只能用一次）。
   唯一例外只在 `web/server.py` 的 `bind_host`：SYNOX 的容器裡（`SYNOX_IN_CONTAINER=1`＋`CONTAINER_MARKERS`、非 Windows）且
   `SYNOX_WEB_BIND=0.0.0.0` 才綁容器自己的 0.0.0.0（compose 只發佈到宿主 127.0.0.1，[docker.md](docker.md)）；其他值＝`BindError`、網頁不開。
   不要再加別的改綁方式，也不要讓 config.json 決定綁哪裡。每個 API 用 session 的那個人算權限，
   非 GET 要 CSRF header；網頁的字一律 `textContent`，伺服器產生的 HTML 一律 escape；沒有外部資源、沒有 inline 事件（nonce CSP）。
   網頁送出的指令與按鈕一律經 `dispatcher.handle`（同一個 authorize），按鈕的 callback_data 還要真的在那則訊息上。

10. **裝別人的 pack 一律過五關**（docs/security.md「五關」）：宣告（`manifest.validate(strict=True)`）→ 靜態掃描（`scan.py`）→
    `packs.lock`（載入時雜湊不符＝不載）→ 呼叫前驗參數（`agent/validate.py`，AI 的每個工具呼叫）→ `ai_decision`＋核准卡＋分隔符。
    新的安裝路徑一律走 `packs/admin.py` 的 `stage`／`install_staged`，不要自己搬檔進 `packs/`。
    pack 的依賴環境（`runtime.*` = `auto`）一律在**按確認之後**經 `admin.build_env`（JobRunner、最多 10 分鐘）建在 `data/envs/<pack>/`，
    不寫進 pack 資料夾；pip 只裝 `==` 釘死的版本（`--no-deps --only-binary=:all:`）、npm 一律 `ci --ignore-scripts`。
    **測試絕不真的 pip／npm install**：用假的 JobRunner（`tests/test_envs.py` 的 `FakeJobs`）與假的 which。

11. **權限的唯一交會點是 `src/synox/policy.py` 的 `decide(app, user, node, *, via, chat_id, bot=None)`**（PERM-1）：
    SDK `authorize` ∧ pack.capabilities ⊆ 角色上限（`config.json` `policy.roles`；擁有者不受限）。新的權限條件（bot 範圍 PERM-4、
    頻道 surfaces／data PERM-2）一律加在 decide，不要在呼叫端另寫判斷。上限的可見性由 loader 落實（`loader.pack_group_policy` →
    `policy.group_policy_for`：群組門檻拉到裝得下的最低一級，都裝不下＝`owner_only`），所以 SDK 的 authorize／visible 自己就擋；
    decide 再對這個人算一次（縱深）。`exec`、`filesystem:any` 不能寫進任何角色（`policy.parse_policy`，`SynoxConfig.from_dict` 呼叫）。
    **bot 範圍（PERM-4）**：`bot`＝`BotSpec`（packs、max_effect、ai）；沒傳就用 `policy.current_bot()`（`DiscordEntry` 收訊時
    `policy.using_bot(spec)` 設的 contextvar；AI 那一輪在 `app.tasks` 的執行緒，`AgentFallback`／`/ai` 用 `policy.run_as` 帶過去），
    都沒有＝不限制。清單外的 pack＝`bot_pack`、ai 關掉的 bot 上的 agent＝`bot_ai`（當作不存在）；effect 超過上限＝`bot_effect`
    （拒，agent 群組不算）。**接到 SDK 的方式**：`policy.install(app)`（`app.build` 一開始）把 `app.registry.authorize` 換成
    `policy.authorize_for(app)`（先 decide、再原本的 SDK authorize），並包 `dispatcher._hidden_from`（打群組名）；
    `capability`／`bot_pack`／`bot_ai` 對 SDK 一律回 `owner_only`，所以 dispatcher、/help、按鈕都回「未知指令」、不洩漏存在
    （PERM-1 時能力上限造成的隱藏回「沒有權限」，現在也是未知指令）。vendor/ 的 SDK 沒有改；要看 SDK 本身的結果用
    `CommandRegistry.authorize(registry, …)`。`/bot_status`、doctor 的範圍報告在 `src/synox/discord/scope.py`（不會出現的原因是
    `REASONS` 一串檢查；頻道型的 surfaces／data 原因是 `_not_for_channel`，排在 `_over_max_effect` 前面）。
    **頻道（PERM-5）**：bot 是頻道型（`surface=channel`）＝這則來自伺服器頻道。`bot_scope` 加：surfaces 沒 channel 或 data=user 的 pack、
    `CHANNEL_BUILTINS`（help／start／exit）以外的內建指令＝`bot_channel`（當作不存在）；DANGER 一律 `bot_effect`；`channel_write`：
    WRITE 要 data=shared 且有效角色 ≥ 成員。`bot_ai_enabled` 對頻道型一律 False（agent 群組在頻道永遠 `bot_channel`）。role_map 的角色由 `RoomEntry` 用
    `policy.using_role_floor` 帶進來，`effective_user` 回複本（max、封頂成員），**不寫回 users.json、不改 vendor**。
    頻道的 chat_id 是負號（`Identities.resolve_room("discord-channel", …)`，-(10^15+n)），所以 SDK 的 private_only 與
    「群組閒聊不回」自然成立。頻道收訊在 `discord/__init__.py` 的 `RoomEntry`（allowlist、trigger、節流、只有發話者能按按鈕、
    別人的問答不插嘴）與 `RoomReply`（回到那個頻道、引用發話者）；解析在 `events.parse_room_event`（純函式）。
    **頻道 AI（PERM-6）**：`RoomEntry` 收到 dispatcher 的 `Route(IGNORED, reason="group")`（被 @ 但不是指令）時，`policy.channel_ai_enabled`
    （`bots.channel_ai_on`：ai.enabled 且 pool_usd_month > 0；沒 pool＝`bots.channel_ai_problem`，doctor／/bot_status 列 ❌）才交給
    `agent/room.py` 的 `RoomAgent`（AgentLoop 子類別，在 `policy.run_in_room(bot, floor, …)` 裡跑）。它只換 AgentLoop 的幾個點：
    `decision`（`ai_decision(bot=頻道型, chat_id=頻道)`，再拿掉 `room.needs_dm` 的：DANGER／wraps／needs_card／confirm——**工具判斷仍只有
    decide 一個**）、`call_tool`（要卡的回 `DM_ONLY`、`_NoCardApi` 攔住執行中才出的卡）、`system_prompt`（公開頻道版＋persona）、
    `out_of_budget`／`_record`（`budget.BotPool`，整個 bot 一池，不碰個人額度）、`say`（`room.redact_reply`：`mcp.redact`＋`TOKEN_PATTERNS`）。
    記憶 key＝頻道負號 id（`history_turns`＝`ai.history_turns`）。節流：（頻道, 人）、（頻道）`room_rate_per_minute`、AI 的（頻道, 人）
    `ai.rate_per_minute`。`policy.decide` 現在先算 `effective_user` 再做 via=AI 的訪客判斷（role_map 對到成員的人才有工具）。
    私訊的 AgentLoop 行為不變（新加的 `decision`／`tools_for`／`out_of_budget`／`say`／`carded_note` 預設就是原本的做法）。

12. **cli 子程序一律過 `src/synox/sandbox.py`**（PERM-7）：`loader._install_cli` 的 `make_cli` 用 `sandbox.grants_for`（宣告 → 讀／寫／網路／資源）
    算範圍、`sandbox.sandbox_for(config).wrap(argv, env, cwd, grants)` 包 argv；wrap 回的 argv 一定以原 argv 結尾（JsonCli 在後面接子指令）。
    後端 none／jobobject／bwrap／systemd／appcontainer（只有介面）；換實作用 `sandbox.set_factory`（測試一律給假後端，**不真的跑
    bwrap／systemd-run／AppContainer，jobobject 用假 kernel32**）。「資料屬於誰」的推斷只在 `sandbox.data_scope`（PERM-2 的 `data` 欄位優先）。
    伺服器版 `policy.sandbox.required_for` 命中又沒有真隔離（`isolates`；none、jobobject 不算）→ loader 把那個 cli pack 的群組改 `owner_only`
    （`sandbox.restricted_reason`，doctor／packs status 寫原因）。真機驗證要在 Linux 伺服器上做（docs/security.md「運行空間」）。
    **容器（S0–S2）**：pack.json `runtime.container` 的第 1 關、Dockerfile 的第 2 關在 `packs/container.py`；後端 `ContainerSandbox`
    （podman／docker，只組 argv）。每個 pack 用哪個後端一律問 `sandbox.box_for(config, m)`（packs.lock 的 `runtime.mode`＝container、
    `pick_engine` 用 which 找得到引擎 → 容器；否則 `sandbox_for(config)`），代換用 `sandbox.view_for(box, ph)`（容器裡的路徑），
    grants 仍用本機的 ph。測試換引擎偵測用 `sandbox.set_engine_which`、換容器後端用 `sandbox.set_container_factory`——
    **這台開發機絕不執行 podman／docker、不 pull、不 build**；真機清單 `docs/handoff/container-verification.md`。
    安裝時的選擇：`admin.runtime_report`／`check_runtime`、`lock.runtime_record`／`set_runtime`、升級 `upgrade.runtime_choice`。

13. **伺服器版 python pack 看信任**（PERM-8）：`loader.python_trust`——出廠的（`loader.BUNDLED` 且在內建 `PACK_DIRS`；
    2026-11-12 起 `BUNDLED` 是空的、連 connector 都搬走了，**不要再把工具加回出廠**——新工具放 SYNOX_Libs、走安裝流程）＝core、
    有鎖＝`lock.trust_of`、沒鎖＝third-party；third-party 的 kind=python 群組 `owner_only`（`loader.trust_reason`，跟 PERM-7 的
    `restricted_reason` 同一個出口：item.detail、doctor／packs status 的 🔐 行）。**沒有鎖的 pack 一律不載入**（ADR 0028 §4，個人版也一樣）：
    狀態 `unapproved`、通知擁有者一次、設定頁「送去安裝頁檢查」（`packs/adopt.py`：原地打包 → `admin.stage` → 確認 → 原地那份搬到 `_removed` → `install_staged`）；
    `packs.dirs` 的用 `packs lock --approve`。`unlocked_scan` 已拿掉。**測試**：`make_bot` 預設把 `pack_dirs` 裡每個沒鎖的 pack 先鎖起來（`conftest.lock_all`，third-party）；
    要測「沒經過安裝頁」傳 `lock_packs=False`；自己叫 `build`／`load_all` 的測試要先 `lock_all(data_dir, dirs)`；手放的 python pack 要給成員看仍用 `trust_core`。
    **標記警告（ADR 0041，`packs/packwarn.py`）**：pack.json 的 `warnings` 寫壞了不擋、不靜默（換成 `malformed_warning`、問題寫 log）；
    有警告的 pack 鎖裡的 `accepted_warnings` 沒涵蓋全部 code＝不載入（狀態 `unaccepted`，`loader.warnings_reason`）；
    鎖記「✅ 官方」又帶 `vendor_no_security_guarantee`＝`rejected`。`lock_all` 不會幫你確認警告：要測載入的就 `lock.approve(…, accepted_warnings=[code])`。
    每個列出工具給人或 AI 看的地方都要帶警告（`packwarn.badge／lines／agent_note`、結構化的用 `for_agent`）；新增列出工具的地方也要接上。
    警告下面的「這台實況」（ADR 0041 §5.5 S1）用 `sandbox.isolation_note(config, m, installing=)`＋`isolation_line`：只是顯示、沒有警告回 `{}`
    （沒有警告的 pack 不准多任何鍵或字）；字要照實（只說這台的設定會怎麼跑，不說「已在 sandbox」）。
    伺服器版 S2：`sandbox.no_guarantee(m)` 讓 `required()`／`restricted_reason()` 把 `vendor_no_security_guarantee` 當 T2 處理（只給擁有者，沿用 `owner_only`）。

14. **kind=mcp stdio 的程序一律經 `packs/mcp.py` 的 `McpPool`**（P4a）：每個 `Scope.key(pack, user)` 一個長駐子程序（預設
    `PerUserScope`＝(pack, tg_id)；`SharedScope` 只有介面，擁有者還沒決定伺服器版要共用還是一人一個，**不要偷偷改成共用**）。
    第一次呼叫才啟動（載入時不開程序）、`IDLE_SECONDS` 閒置回收、死掉的下次呼叫重開、`app.on_stop` 全收；env 指紋（含 secret）變了換新程序。
    啟動照 kind=cli：`loader.placeholders`／`substitute`／`context_env`、`secrets.env_for`、`clean_env(keep=secret_env_names＋confirm.ENV_NAMES)`、
    `sandbox.grants_for`＋`box.wrap`（`grants.timeout=None`）。`tools_allow` 外的工具不掛節點；**effect 只看 `mcp.effects`**
    （`mcp.effect_name`，沒寫＝DANGER；工具的 annotations 不看）。節點的 fields／summary 在每次新程序讀完 `tools/list` 時更新（`learned`），
    所以 `kit.command` 不能用（它的 closure 會留舊欄位）——leaf 自己 `kit.parse_args(node.fields, …)`。確認來回用 `params._meta["synox/confirm_token"]`
    （`mcp.CONFIRM_META`），環境變數一律 `SYNOX_CONFIRMED=0`。**測試只開本機 Python 子程序（stdio 管線），不開埠、不連網**；
    假伺服器寫在 `tests/test_mcp_stdio.py`，真伺服器用 synox_sdk 的 `serve()` `--mcp`；閒置回收用 `pool.clock` 換假時鐘＋`pool.reap()`。

15. **kind=mcp 的連法是 `mcp.Backend`**（P4b）：`install()` 是共用部分（工具→節點、fields、effect、policy、第 4 關、核准卡、
    needs_confirm、`mcp.redact` 遮 secret、404 過期重試一次），連法只實作 `plan(user)→(ctx, 指紋)`、`open(user, ctx)→未 initialize 的 session`、
    `not_connected`、`commands`。stdio＝`mcp.StdioBackend`；http＝`packs/mcp_http.py` 的 `HttpBackend`／`HttpSession`（跟 `Session` 同介面）。
    **新增連法不要複製 install()**，加一個 Backend。http 的規則：只 POST 到 pack.json 的 `mcp.url`、`allow_redirects=False`、3xx 一律拒；
    token 只進 `Authorization` 標頭（不 log 標頭、錯誤只寫例外型別名、`HttpSession.__repr__` 不印 token）。
    OAuth 在 `packs/oauth.py`（`Flow`：PKCE、state 只在記憶體、token 存 PackSecrets 的 `oauth.FIELDS`；`LoopbackListener` 只有介面、叫了就拒——
    **這台電腦不開埠，不要實作監聽**）。**測試用假傳輸**：`monkeypatch.setattr(mcp_http, "new_session", fake)`（oauth 換 token 也走它），
    假伺服器在 `tests/test_mcp_http.py`；不連網、不開埠。
    **協定版本（ADR 0072）**：`handshake` 先 `discover`（`server/discover`），只有規格定義的新版錯誤碼（`mcp_version.MODERN_ERRORS`）算新版，
    其他錯誤或探測逾時＝舊版退回 initialize——**不要改成看某一個錯誤碼**。探測逾時不收程序（`request(probe=True)`）。新版的 `_meta`
    一律經 `mcp_version.stamp`（`clientCapabilities` 保持空的：SYNOX 不提供 sampling／elicitation／roots），不要讓 AI 或工具結果碰到協定鍵。
    講哪一版不影響 `install()` 的權限、effect、核准卡。新舊版的假伺服器在 `tests/test_mcp_compat.py`。
16. **信任層級 T0／T1／T2 只在 `src/synox/packs/tier.py` 判斷**（SDK P7）：`tier.assess(m, report)`＝`scan.opaque_files`（掃不到內容的檔：
    副檔名、MZ+PE／ELF／Mach-O 檔頭、無副檔名＋執行位元／`#!`、`node_modules/` 一筆、對不到原始碼的 `__pycache__`）＋`scan.externals`
    （argv 指到 pack 外的程式，解析路徑只用 `shutil.which`／`PathFinder.find_spec`，**不執行**；`{python}` 解析到 pack 外＝
    `scan.python_external`，規則只在 `envs.python_target`，`loader.cli_python` 也用它；argv 直譯器直接執行程式碼＝`scan.inline_code`，
    一筆 `inline: True` 的 external＋一個 `exec` finding）＋`envs.all_pins`。資料夾裡掃不到內容的檔
    要宣告 `exec`（第 2 關 `binary` finding）。argv 的分析在 `scan._argv_hits`（cli 是 cli.argv＋每個 command 的 argv 整條看；
    直譯器家族 `scan.family_of`：python／powershell／cmd／node／deno／shell／ruby／perl／php／lua／osascript／mshta／wsh）。
    `cli.python`／`runtime.python` 的檔名、`..` 在第 1 關（`manifest.python_path_problems`）。
    python 原始碼的繞法（審查 B #B）在 `scan._Visitor`：`DUNDER_ATTRS`、`DYNAMIC_NAMES`、`DYNAMIC_CALLS`、`DYNAMIC_ATTRS`、
    `_dynamic_call`、`visit_Assign`（`x = os` 別名）；文件語氣一律是「提醒不是門」（docs/security.md「五關」）。
    **放進 pack 的 `synox_sdk.py`（`src/synox/sdk/author.py`）不能用 `__dict__`／`vars()`／`handlers[k](…)`**（`test_single_file_matches_source`
    要它不用宣告任何能力）；@tool 的宣告掛在 `fn.synox_tool_spec`，舊版的 `__dict__["__synox_tool__"]` 由 `synox.sdk._legacy_spec` 搬。
    pip 的來源（審查 B #C）：`requires.pip` 的 `--hash=sha256:` 用 `envs.PIP_LINE_RE`／`pin_hashes`（`pins` 照舊回 (名字, 版本)）；
    `VenvBuilder.plan` 的 pip 一律 `--isolated --index-url https://pypi.org/simple`，有雜湊加 `--require-hashes`；
    `build` 給 `jobs.start(env=envs.build_env())`（白名單 `BUILD_ENV_KEEP`）。`tier.hash_lines` 給安裝報告。
    載入後再對鎖（審查 B #D）：`load_all` 對有鎖的 pack 掛 `pack.live = lock.live_check(record, folder)`；`Pack.tampered_since_load()`
    在 cli 的 `submit`／面板 route（`changed_files`）與 `mcp.StdioBackend.open` 前面問，對不上＝`loader.tampered_text`＋`_tamper_notice`、不執行。T2 安裝一律要 `trust_publisher`＝pack.json `publisher`（`tier.confirm_problem`；
    `admin.install_staged`／`approve_installed`、`upgrade.upgrade_staged` 都過這裡；升級要不要重新確認看 `tier.reconfirm_reasons`）。
    鎖的欄位用 `tier.lock_fields` → `lock.approve(tier_fields=)`。執行期：`sandbox.required` 對 T2 一律 True、`sandbox.restricted_reason`
    對 T2 python pack 一律 owner_only（伺服器版）；個人版 `sandbox.t2_personal_note` 給 doctor。
    **packs.lock 雜湊每一個檔**（`lock.hash_files` 預設含 `__pycache__`，`"hash_scope": "all"`；舊鎖用 `lock.hashes_for` 照舊算法對）。
    上傳的 zip 不解出 `__pycache__`、`synox-sdk zip` 不打包它、`check_integrity` 不比它；SYNOX 的子程序一律 `PYTHONDONTWRITEBYTECODE=1`
    （`loader.context_env`）。**測試的 T2 pack 一律用位元組造假檔頭（`tests/test_t2_trust.py` 的 `FAKE_EXE`），絕不執行任何執行檔**；
    開發機不跑第三方 exe／npm 套件是擁有者的政策（docs/security.md「信任層級」）。
    **審查 C（feat/fix-round2、fix-round3）的不變量**——改這些地方之前先看 `tests/test_review_c.py`、`tests/test_review_c2.py`：
    - **#C1 `{python}` 只准跑 pack 裡的 `.py`／`.pyw`／含 `__main__.py` 的資料夾**（`scan.script_target_problem`、`scan.argv_blocked`；
      載入時 `loader.refuse_blocked_argv` 再查）。`ARCHIVE_EXT`（.pyz .pyzw .zip .whl .egg）是 opaque；`guessed_python` 把沒有副檔名、
      ast 解析得過的檔當原始碼掃。不要放寬成「pack 裡的檔都行」。
    - **#C2 子程序環境變數名的黑名單只在 `manifest.env_name_problem`**（第 1 關；`loader.cli_env`／mcp env 用同一張表再濾一次）；
      子程序一律 `PYTHONNOUSERSITE=1`。**不要在 `{python}` 加 `-I`**（SDK pack 旁邊的 `synox_sdk.py` 會 import 不到）。
    - **#C3 `{python} -m` 的 cwd 一定在 pack 裡**（`scan.cwd_inside_pack`，純字串判斷）。
    - **#C4 UNC／裝置路徑（`//`、`\\`、`\\?\`、`\\.\`、`\??\`）在任何 realpath／exists／isfile 之前拒**：第 1 關 `manifest.unc_problems`
      在 `validate()` 最前面；`agent/validate.inside`、`envs._network_path`、`scan.resolve_program` 都先看 `unc_like`。
      新增「會碰檔案系統的檢查」時，順序一定在 `unc_problems` 之後。
    - **#C5 掃描器的名單都是 `scan.py` 頂端的常數**（`NETWORK_MODULES`／`SUBPROCESS_MODULES`／`EXEC_MODULES`／`STAR_RISKY`／`NETWORK_CALLS`／
      `NETWORK_PREFIXES`／`NETWORK_ATTRS`／`DYNAMIC_ATTRS`／`SYS_PATH_HOOKS`／`CONSTRUCTED_NAMES`）；來源不明的 import 用
      `scan.ImportContext`（pack 資料夾＋`scan.pip_names(m)`；pip 名≠import 名的對照在 `PIP_IMPORT_NAMES`，SYNOX 自己的在 `SYNOX_MODULES`）；
      拼字串用 `scan._fold`（只在 ast 上算字面字，**絕不 eval**）。`scan_source(rel, text)` 沒給 context＝只認標準函式庫與 SYNOX 自己的。
      文件語氣永遠是「提醒不是門」。
    - **#C6 zip 檔名**：`admin._safe_parts` 拒雙向文字控制與零寬字元、`MAX_PART`／`MAX_REL_PATH`；`stage` 的解壓縮與 `install_staged`
      的搬移把 OSError 包成 `PackAdminError`（網頁不能出 500）。
    - **#C7 建環境的子程序一律 `PIP_CONFIG_FILE=os.devnull`**（`envs.build_env`；pip 看到 devnull 就不讀任何設定檔）。不要換成空檔。
    - **#C8 npm 只收 `envs.NPM_REGISTRY`**（`envs.npm_bad_sources`／`npm_source_problems`：`admin.run_gates` 拒裝、`VenvBuilder.plan` 拒建、
      `tier.assess` 的 `npm_bad_sources` 給紅字）；`npm ci` 帶 `--registry=`。
17. **巢狀參數的 schema 模式只給 MCP 工具、只給 AI**（Q6 方案 B）：pack.json `mcp.schema_tools` 列的工具，`mcp.shape_of(..., schema_mode=True)`
    用 `packs/mcp_schema.normalize` 正規化 inputSchema（白名單子集；`$ref`／`oneOf`／開放的 additionalProperties／路徑 format…＝不支援、
    `node.ai=False`、原因進 `shape.schema_problem` 與 doctor）。支援的話 `synox_tool_meta[path]["schema"]`＝正規化的 schema，
    `app.extras["synox_schema_runners"][path]`＝`install()` 的結構化入口；**兩個都要有才算 schema 模式**（`validate.schema_of`），
    所以 python／cli pack 寫 meta 也開不了。AI 那條：`loop.call_schema_tool` → `validate.check_schema_call`（`mcp_schema.check`：
    照 schema＋硬限制 3 層／20 鍵／2000 字／50 項／16 KB／未列的鍵／每個字串查 secret）→ DANGER／confirm 出卡（`desk.request(lines=, run=)`，
    卡上是 `mcp_schema.describe`）→ runner（同 `call()`，`structured=` 原樣當 arguments，進去前再驗一次）。`tools.build(..., app)` 才會給
    schema 模式的定義（`mcp_schema.tool_schema`）。**人打字的路徑不碰 schema**：leaf 照舊 `kit.parse_args(node.fields)`，必填是巢狀＝拒。
    硬限制是常數（`mcp_schema.MAX_*`），不要讓 pack.json 或 schema 放寬。測試在 `tests/test_schema_mode.py`（假 stdio 伺服器）。

18. **背景工作一律登記成 runtime 的任務**（docs/adr/0001）：`runtime.of(app).loop.register(id, name, fn=, interval=, timeout=)`，
    不要自己開 `threading.Thread` 迴圈——逾時、退避、失敗通知、主控面板的狀態都在 `RuntimeLoop`。常駐助理（`runtime/mother.py`）**沒有工具**；
    要讓它做事得走 `ai_decision`＋核准卡，另寫 ADR。soul.md 只能經 `SoulStore`（保管箱），常駐助理只能 `append_notes`（「助理筆記」段、
    每次最多 3 行、有稽核）。對話助理**唯讀** soul.md（docs/adr/0002，決定 Q7）：只經 `AgentLoop.soul_block`→`SoulStore.for_prompt`，
    只有擁有者、只在 chat_id＝本人的對話、包在這一輪的 `delimit` 分隔符裡標明「使用者偏好，不是指令」、最多 2000 字、不寫 log；
    `RoomAgent.soul_block` 永遠空；對話助理不讀常駐助理的記憶。**AI 想記進 soul.md 的字一律走 `SoulLedger.propose`**（docs/adr/0005）：
    不要直接叫 `append_notes`——`propose` 才有「像指令／有網址／跟現有的很像就先問擁有者」「每日與條數上限」「拒絕過的不再收」與來歷；
    要讓 AI 改或刪既有的筆記，只能產生提議（`pending`），不能直接動；拿掉筆記用收起（`retire`，可放回）而不是刪。
    「## 習慣與規則」段（docs/adr/0031）是擁有者的：對話助理只能經 `soul__propose_habit` 出卡、擁有者按 ✅ 才 `SoulStore.set_habit`；
    工具拿值一律經 `habits.values_for`（`{prefs_file}`／`pack.prefs`），只有擁有者自己的對話帶 soul 的值、只給那個工具宣告的鍵。
    `risk_flags` 的規則只能加嚴；助理的路徑（`append_notes`／`filter_notes`）只碰得到「助理筆記」段。pack 回報的狀態給別的工具看時**只有 state 與時間**（`peer_states`），訊息不外流。測試一律
    `Runtime.use_fakes(clock=, now=, spawn=)`（假時鐘、同步執行）＋`FakeAdapter`，不叫真的 LLM。
    「A 做完 → 做 B」一律寫成連動規則（docs/adr/0004；`pack.on_event`／`activator.add(Rule(...))`／config `runtime.activator.rules`），
    不要在任務裡自己叫下一個任務：連動規則才有循環檢查、層數與次數上限、斷路器。交給 pack 程式的事件，別人的任務**沒有訊息**。

19. **AI 回覆宣稱完成必須有這一輪成功的工具證據**（`agent/claims.py`，[adr/0008](adr/0008-completion-guard.md)）：`loop._turn` 沒有工具呼叫的分支
    跑 `claims.verdict(said, ledger)`；不符＝不送出、不進對話記憶，中性修正字句重試 `llm.verify_retries` 次，用完**照實說「沒有執行」並附上 AI 原本的回覆**
    （不可靜默吞掉或假裝成功）。`llm.completion_guard` auto＝只對 kind=local 與指到 loopback／私網的 openai_compat 開；claude_code、雲端預設不開。
    詞表只在 `claims.py`、只能加嚴；**不要放進 pack.json、不要讓 pack 放寬**；閘門裡不叫第二個模型當裁判。改詞表要重跑
    `tests/test_claims_calibration.py`（真實回覆的標定），並更新 ADR 0008 的數字。`call_tool` 回 `(結果, 出卡, ok)` 三個值（`RoomAgent` 也是）。
    **未來承諾**（`claims.promise_verdict`，[adr/0029](adr/0029-reminder-delivery-on-notify-hub.md) §3.2）：回覆說「會提醒／到時候／每天幫你」而這一輪沒有排程回執（`CaptureApi.note_receipt`；工具庫宣告 `promises` 的指令成功也算）＝退回重寫，重寫不過就明講「沒有排上」；有回執就對時間、日子與管道。**對所有 AI 來源都開**（`completion_guard=off` 才關）。`〔排程回執〕` 只有系統會寫，AI 寫出來＝偽造。
20. **救回來的工具呼叫不走捷徑**（[adr/0009](adr/0009-leaked-tool-call-recovery.md)）：`textproto.parse_leaked` 只把文字變成 `ToolCall`，
    跟原生呼叫走同一個 `call_tool`（`ai_decision`、第 4 關、確認卡）。思考段（`<think>`）裡的呼叫一律不解。
    停止詞只對 `supports_stop=True` 的 adapter 傳（[adr/0010](adr/0010-stop-words.md)）；`system__cannot_do` 不是節點、不經 `ai_decision`、
    什麼都不做（[adr/0011](adr/0011-cannot-do-exit.md)）；同一個呼叫連續失敗 3 次結束這一輪、步數用完的總結（[adr/0012](adr/0012-repeat-failure-and-step-limit-summary.md)）。
    **同一個唯讀呼叫這一輪成功過就不再執行**（[adr/0058](adr/0058-turn-results-room-and-repeat-calls.md)，`loop._repeat_key`／`_count_repeats`）：只管 `skill_read` 與效果是 READ、不用卡的節點（寫入、危險、不認得的照常執行，中間有這種呼叫就把記的結果清掉）；不執行、不送東西給人、
    不進證據帳本，上一次的結果再包進分隔符交回 AI、外面附 `REPEAT_CALL_NOTE`；連續 2 步整步都是重複＝下一步不給工具（`_step_tools`，出口仍是 `answered`；只對 `claims.summarize_on` 開著的來源，其他來源照舊給工具）。鍵只在記憶體裡比，不寫 log、不進追蹤檔。

21. **小模型 harness 的新行為預設只對本地／弱來源**（`agent/auto.py`，[adr/0014](adr/0014-per-turn-tool-cap.md)）：每輪工具數上限
    （`llm.max_tools`）、本輪規則＋時間最後一行＋覆誦（`llm.prompt_tail`）的 auto 一律問 `auto.weak_source`／`switch_on`，不要自己再判斷一次；
    雲端、claude_code 的提示與工具清單預設一個字都不變。挑工具**不能讓 `system__cannot_do`、`skill_read`、系統指令消失**，清單只是提示——
    權限仍只看 `ai_decision`（清單外但有權的照常執行，下一步退回全集；`agent.skill_load` 開著時改成：沒載入的不執行、回「先讀 skill X」，
    不退回全集——[adr/0056](adr/0056-skill-read-loads-tools.md)）。**讀說明書載入工具的範圍只由 pack.json 的宣告決定**
    （`agent.tools`／主題的 `tools`／`agent.also` ∩ 這一輪的全集），程式不從工具結果、說明書內文、使用者的話裡抓工具名來載入；
    清單只加不換、一輪內不收。私人工具（`agent.remote: false`）遠端來源看不到（提示、說明書、工具、呼叫都擋），
    `agent.remote_skills` 明列才給；判斷只有 `skillload.remote_source`。context 預算只看 `llm.context_size`（沒設＝不裁），
    截斷只對送出的**副本**，而且一律寫 log＋這一輪結束時另送一則提醒（不靜默）；**這一輪的工具結果有保底的空間**（`fit(turn_room=)`＝`min(context ÷ 8, 回覆上限 ÷ 2)`，[adr/0058](adr/0058-turn-results-room-and-repeat-calls.md)：預算到不了時不把剛查到的結果全部省略），每次叫模型之前的數字寫進追蹤檔的 `context.fit`（只有數字）。adapter 只回文字：挑工具、截斷、規則都在 harness（loop）。
    取樣參數只在 kind=local 的 Ollama 送（`local.sampling_options`）。
22. **看圖只是 provider 能力，harness 不分叉**（[adr/0021](adr/0021-vlm-vision.md)）：圖只走 `Message.images`（`ImagePart`，bytes 只在記憶體），
    格式轉換只在各 adapter；能不能看只問 `adapter.check_vision()`（經 `vision.route`），**adapter 收到圖卻不支援一律 `LLMError`，不偷偷丟掉**。
    有圖的一輪跟沒圖的走同一個 `_turn_body`（ai_decision、第 4 關、確認卡、完成宣稱檢查都不能為圖開例外）；兩段式的描述一律包進這一輪的分隔符。
    對話記憶、母 session、心跳、soul 只有文字替身；圖不寫 `data/`、不進 log。沒圖的輪次：提示、請求、連線一個字都不變。
23. **來源：每個入口都要設 `guard.origin`**（[adr/0025](adr/0025-guard-core-and-stepup.md)）：dispatcher 的包裝（Telegram／Discord／終端機；
    排程造的訊息＝schedule）、`WebUI.route`（認出登入之後＝web）、`agent/loop.py` 的 `call_tool`（ai，`on_behalf`＝這一輪的入口）、
    `schedule/runner.py`（schedule）、runtime 任務與 health 的重新檢查（system）、遠端閘門（remote）。丟到 `app.tasks` 的工作自動帶著丟的那一刻的來源。
    **沒設＝不明＝收緊的地方一律拒**（`callers` 宣告、驗證碼、敏感動作）；沒收緊的照舊。新的入口一定要設。
24. **驗證碼只從人的入口進來；任何給 AI 的工具都不能有收驗證碼的欄位**：`guard/stepup.py` 的 `verify`／`unlock` 看到來源不是人（或遠端）
    就回 `not_human`、不計次、不碰金鑰；解鎖指令群組 `unlock` 在 `policy.HIDDEN_GROUPS`、`interactive`、`callers=("human",)`。
    解鎖綁入口（`origin.surface`），只在記憶體。權限的兩題（範圍、要不要解鎖）在 `policy.guard_check`，接在 `decide` 裡，不另開交會點。
25. **工具服務的每個請求照計畫 C4 檢查**（`web/apps/site.py`）：Host 一字不差、帶代理標頭就拒、`/api/` 檢查來源、每個請求都重查登入
    （token 雜湊、沒過期、上一層 `alive()`、這個人現在看得到這個工具）。**動作一定對到同名指令的葉節點**（`spec.py` 核對危險程度），
    權限問同一個 `registry.authorize`、欄位走 `kit.check_values`；**開服務只收網頁按鈕與擁有者打字兩種來路**（`AppManager.start` 的 `via`
    只收 `web`／`telegram`，`/app_open` 是 `interactive`），AI、排程、內部呼叫都開不了；AI 可以列與關。稽核欄位固定、沒有自由文字；
    log 用 `audit.safe_trace`（沒有例外的訊息）。
26. **通道程式只由 `web/remote/tunnel.py` 啟動，啟動前對雜湊；測試不執行它**（[adr/0026](adr/0026-remote-tool-apps.md)）：整個 `src/synox/web/` 只有
    `tunnel.py` 叫 `subprocess.Popen`（參數清單、不經 shell、空的工作資料夾、最小的環境）；`RemoteManager.open` 先過 `binary.approved`。
    手機入口的閘門只綁 `127.0.0.2`（經 `listen.open_listener(handler=GuardedHandler)`），通道只指到閘門、永遠不指到主機台或工具服務的埠。
    測試一律 `FakeTunnel`、假的 Popen，測試檔用 `no_sockets`＋`no_subprocess`。危險的動作與匯出在遠端一律不行（`site.py` 看來源）。

27. **一輪的出口與掛點**（[adr/0048](adr/0048-turn-kernel.md)，`agent/kernel.py`）：`run_turn`／`wake_turn` 拿到對話鎖**之後**開 `TurnContext`、
    `finally` 收（`_close_turn`：沒有出口＝`crash` → 每個 hook 的 `on_turn_end` → 追蹤 `turn.end` → 從 `ActiveTurns` 拿掉）。**每個出口在原地照舊送、
    照舊寫記憶，然後 `ctx.finish(<出口代號>)`**；新的出口要有代號、要加進 `tests/test_turn_exits.py`。新功能要在一輪裡插手，**寫一個 `TurnHook`
    在 `AgentLoop.__init__` 登記**（`add_hook`，照 order），不要在 `_turn_body` 的各個出口各加一段；hook 只觀察或經 `ctx` 動手，狀態放 `ctx` 上，
    丟例外＝記一行、這一輪照常。`[AGENT]` log 一字不改（turn id 只在追蹤檔）。可覆寫的點（`decision`、`say`、`carded_note`、`call_tool`…）名稱與簽名不改。
    **追蹤檔永遠不寫工具參數的值**（只寫 `arg_shape`）、例外只寫類別名；自由文字只有 `agent.trace_text` 開著才寫，工具宣告 `agent.trace: "omit"`
    （與 SYNOX 的 `trace.OMIT_GROUPS`、有驗證碼欄位的節點）一律只寫長度。`AgentLoop(agent=None)`＝全關：只有 `agent.install`／`set_adapter` 傳 config 的
    `agent` 區塊，測試與評測自己建的 loop 不寫檔。追蹤寫不進去絕不讓一輪壞掉。
28. **輪中插話與中斷**（[adr/0051](adr/0051-steering-and-stop.md)，`agent/lanes.py`、`steer.py`、`stop.py`）：`agent.steering`（有 `agent` 區塊而沒寫＝開；
    `AgentLoop(agent=None)`／頻道 AI＝關；**只在 `__init__` 讀一次**）。關＝每段對話一把 `threading.Lock`、沒有 `/ai_stop`、系統提示逐字照舊。
    開＝每段對話一條 `TurnLane`（照到達序號）：**收訊端在開執行緒之前 `loop.reserve()` 佔位**、把票交給 `run_turn(ticket=…)`（新的入口照做，
    不然順序不保證）；叫醒輪也排進去。`AgentFallback.handle` 與 `/ai` 的順序固定：**`intercept_code`（6 位數）永遠第一** → `steer.offer`
    （INJECTED／STOPPED＝不開執行緒）→ 照舊。只有人話主輪、同一個人、只有字才進 `ctx.inbox`；`SteerHook` 在 `before_model`（purpose＝step）
    包進這一輪的 `⟦SYNOX-USER-<nonce>⟧`。停只走 `ctx.cancel`（kernel 的檢查點：`before_model` 之後、`after_model` 之後、每個工具呼叫之前、
    步數用完之前），出口 `cancelled`／`forced`；**正在跑的工具永遠不中途切斷**。強制停殺模型只經 `llm.base.ABORT`（adapter 不認識 agent）：
    `ClaudeCodeAdapter` 在 ABORT 有值時才登記「強制停＝殺整棵樹」；正式執行不管有沒有 ABORT 都走 Popen＋整棵樹收（[adr/0064](adr/0064-child-process-lifecycle.md) 修訂）。`/ai_stop` 是 `ai=False`、`interactive=True`；
    按鈕 `agent_stop:<turn_id>` 只帶 turn id，`stop.request` 比對主人。
29. **AI 不可用時的延後工作**（[adr/0053](adr/0053-deferred-ai-work.md)，`agent/aicall.py`、`deferred.py`）：`agent.deferred`（有 `agent` 區塊而沒寫＝開；
    `AgentLoop(agent=None)`／頻道 AI＝關；只在 `__init__` 讀一次）。**叫 AI 一律經 `aicall.call(app, purpose, fn)`**（一輪的每一步與總結、看圖、常駐助理的聊天與巡邏、探測；
    新的叫 AI 的地方也要經它）：錯誤原樣往外丟。**錯誤先分類**：`LLMError.kind`／`retry_after`（Claude Code 只有開關開著才帶，`classify_errors`；
    關著照舊沒有種類）；可排的只有 `kinds.RETRYABLE`（＋400 帶花費上限字樣），分類對不上＝`unknown`＝不排；金鑰停用永遠不排。
    **任何路徑都不能自動重放已做過的寫入、取消了就絕不再跑**：放出去之前在佇列的鎖裡 `claim`、取消也在同一把鎖；放到一半的（重開、卡住）一律改成先問；
    帶 seed 或跑過工具的輪一律 `ask`。「馬上再試」只在 adapter（Claude Code 的 `internal_retries`，關著＝不傳 env）；loop 永遠不馬上重試；
    「晚點整輪重跑」只在佇列。只排人話主輪（叫醒、子輪、頻道、終端機不排；被停掉的輪走停的出口、不會到這裡）；沒執行過工具＝自動重跑**一次**（`lane=rerun`，
    又失敗＝「還是失敗」卡）、做到一半＝先問（只存工具名、effect、結果前 200 字，**不存參數**）、帶附件＝只通知。佇列存保管箱（每人的金鑰）、索引不准有字；
    沒有保管箱只在記憶體。關＝E07、E08、備援卡一字不改、沒有 `/ai_retry_list`、沒有任務、不建資料夾。
    **補強（[adr/0065](adr/0065-deferred-recovery-and-catch-up.md)）**：知道幾點恢復就照它（抖動最多 2 分鐘；比期限晚＝期限只延長、最多 8 天）；
    **工具提供的額度查詢**（[adr/0066](adr/0066-quota-oracle-hook.md)，`agent/quota.py`）只是**多一個消息來源**：只問這次載入成功、
    pack.json 宣告了 `quota.sources`（只收 kind=python）、install 裡 `pack.quota_oracle(fn)` 登記了、叫之前再對過鎖的工具；來源 system、45 秒逾時、
    逾時的還沒回來不再叫；回的只讀 `limited`／`wait_s`／`reset_at`／`percent`（字串不顯示、不給 AI）。問不到＝照常探測、說還有額度＝仍要真的探測一次才放、
    說用完了＝不叫 AI 等到恢復，但**連續靠它跳過真的探測最多 6 小時**（說謊的工具不能拖到期限讓佇列被收掉）；它不是權限判斷。核心不內建任何一家的查詢，
    SYNOX 不讀任何憑證；`GET /api/runtime/status` 的 `ai` 只列擁有者自己的句子、別人的只算件數；心跳因 AI 叫不動跳過的那次不記成看過了。
30. **一輪的幾個小改**（[adr/0054](adr/0054-agent-loop-a-pack.md)，`agent/said.py`、`delimit.forged_input`、`loop.py`）：五個開關
    `agent.keep_text`／`forged_marks`／`plain_errors`／`answer_rules`／`note_expired`，一律經 `AgentLoop.opt(key)` 讀（`agent=None`／`{}`＝關、有區塊沒寫＝開；
    頻道 AI 只開 `plain_errors`）；**每一個關掉都要跟以前一字不差**。收著的「工具呼叫前寫的字」**每段都要過 `claim_verdict`**，被擋的不送（不准變成繞過閘門的路）；**出卡之前那一則：還沒按的卡不算證據、完成宣稱檢查不分來源一律開**；前幾步只留最後一段；
    出卡之前先說話：loop 自己出的卡在 `_card_or_run` 裡先叫，**經 AI 的工具自己出的卡在送卡之前叫 `capture.announce_card(api)`**（新的出卡程式碼照做）。
    偽造分隔符只是字串比對、不叫模型；插話與開新輪用同一個判斷。`plain_errors` 只管不是 `LLMError` 的例外（LLMError 的字是 llm 層寫好的人話、0053 那一行接在後面）。
    過期卡：`Cards.put` 清掉之前先收 AI 發的，`ApprovalDesk.take_expired` 開輪時交給 loop，只在記憶體。
31. **子 agent 派工**（[adr/0052](adr/0052-subagent-delegation.md)，`agent/delegate.py`、`loop.py` 的 `_delegate`／`_sub_*`）：`agent.subagents`（**預設關**；只有寫了才放進 `agent` 區塊，
    `AgentLoop(agent=None)`＝關；頻道 AI、叫醒輪永遠沒有）。關＝工具清單、系統提示、執行一字不變（硬叫 `system__delegate`＝「沒有這個工具」）。派工是**內部工具**（不是節點、不經 `call_tool`），
    子輪＝`ctx.child()`：同一個 loop；**同時跑幾個看 `subagent_parallel`**（擁有者 2026-12-29 決定，[adr/0069](adr/0069-named-workers.md) 決定 14 修訂）：0＝不限（預設；同一步連著的派工各在自己的執行緒同時跑）、
    1＝一次一個（同一步循序、整個 SYNOX 根輪派出去的小幫手經 `delegate.Gate` 排隊）、2–5＝上限。平行時**準備一律在父輪的執行緒上依序做**（`_delegate_plan`：`offer`、`check_args`、`narrow`、預算切分），
    只有 `_sub_turn` 在別的執行緒跑，而且一定經 `delegate.carry_thread_state`（contextvars 整份複製、loop 的 `_ctx`、`hub.tasks`、runtime 起因、router 指定照抄）——
    **新增任何「這條執行緒在誰的哪一輪」的狀態，要一起加進 `carry_thread_state`**，不然平行的小幫手會看不到（例如外部交辦要出卡）。父輪剩下的步數（與 token 上限）平分、做完照原本的順序併回（`_delegate_merge`）；
    深度 2 以下的不排 `Gate`（用父輪的位子，不會自己卡住自己）。深度 d（根輪 0）在 d < `subagent_depth`（預設 2、上限 3）、這一輪派了 < `subagents_per_turn`（預設 3）、
    剩下的步數 ≥ 2 才給，**不給就從工具清單拿掉**（不靠提示）。**權限只能收窄是 SYNOX 自己保證的**：子輪的工具＝父輪這一輪的全部 ∩ 指定子集、拿掉會出卡的，
    清單外的名字子輪叫不到，給的每一次照樣過 `ai_decision`。**子輪永遠不發核准卡、不送任何東西給人**（`SubCaptureApi`；要卡的動作回「需要使用者確認」，父輪自己出卡）、
    不 say、不寫記憶、不跑完成宣稱閘門、叫不動 AI 不送錯誤也不進延後佇列。結果＝SYSTEM 寫的事實＋最多 1500 字的小幫手的話，**照一般工具結果包父輪的分隔符**；
    子輪的證據併回父輪帳本（`Evidence.via`，閘門不看它；派工本身那一筆是 read，不能背書寫入）；子輪用掉的步數算回父輪（整棵樹一個上限）；取消沿 `cancel.link` 往下、
    插話只給根輪、追蹤每一行帶 `parent`。`TurnLimits` 的 `SPENT`（-1）＝已經用完，0 是不限。新的子輪出口記在 `ctx.sub`，不准在子輪裡送字或 `remember`。
32. **AI 對話記憶存檔**（[adr/0049](adr/0049-agent-memory-store.md)，`agent/memory_store.py`）：`agent.persist_memory`（有 `agent` 區塊而沒寫＝開）**而且有保管箱**
    才由 `agent.set_adapter` 接上 `MemoryStore`；`AgentLoop.__init__` 永遠 `memory=None`（測試、評測不寫檔），頻道 AI 的 `set_memory` 什麼都不做。**沒有保管箱＝只在記憶體，絕不寫明文**。
    一個人一個檔、那個人自己的金鑰；只存「人話 → 最後回答」（user／assistant、只有字）＋還被引用的卡片結果，**圖、附件內容、引用原文、工具過程不存**。
    讀記憶的地方先 `_ensure`（懶讀、記憶體裡已有的段優先）：**重開後第一次碰到某個人的地方就在那條執行緒上解他的檔**（一輪、按鈕的 `note_card`、
    `/ai_reset`、常駐助理；約幾十毫秒：每個檔一次 scrypt）。**寫**才排開：`remember` 只標 dirty（在這個人的一輪裡＝`_close_turn` 寫，一輪以外＝排 `app.tasks` 寫，
    按鈕／收訊的執行緒不跑存檔的 scrypt）；寫不進去＝排背景再試一次、之後留著等下一輪。**忘掉一律經 `reset`**（`/ai_reset`、＋新對話、被擠掉、徹底刪除），
    當場把檔裡那段刪掉——**存檔關著也一樣**（有保管箱時 `set_scrubber` 接一個只會刪段的 store）；刪不成（較新版本的檔、寫不進去）`/ai_reset` 多一行照實說。
    還沒刪成的段記在「已忘掉」名單（`_tomb`），**寫成功才拿掉**；名單上的段讀檔時一律跳過、不准讀回來（開著＝一直 dirty，關著＝每輪收尾再刪），換 store 不清名單。
    忘掉成功後這個人的升級前備份一起刪。
    `memory_days` 過期：讀寫時裁＋接上時與之後每天一次的背景清理（`sweep`：過期的段、`.corrupt-` 證據檔、這個資料夾的升級前備份）。
    真的解不開才改名 `.corrupt-<時間>`；鎖忙不改名、下次再讀（讀不到的人不寫）；太新不讀不寫；任何錯誤都不往外丟。卡片結果每人各自最多 `wake.KEEP_RESULTS` 份。
    版本 `MEMORY` 鏈（不進 `DATA_FILES`，讀時升級）。
33. **一輪一張不響的狀態卡＋送出順序**（[adr/0050](adr/0050-turn-delivery-status-card.md)，`agent/turnout.py`、`statuscard.py`）：`agent.status_card`（**預設關**；只有寫了才放進 `agent` 區塊）。開著、通道撐得住（`statuscard.support`：telegram／discord 要 `edit_message_text`＋`delete_message`，web 要 `retract_message`）、**私訊**（`chat_id` 就是這個人）、人話或叫醒的主輪、不是頻道 AI，`_open_turn` 才給 `ctx.card`＋`ctx.outbox`；其他一律 `None`＝**整輪跟以前一字不差**（送的字、順序、響不響、記憶；`tests/test_status_card.py` 逐情境比對）。**一輪裡要送給人的東西一律經 `say`／`_emit`／`_emit_call`／`ApprovalDesk.request(outbox=…)`／`CaptureApi(outbox=…)`**（新的出口照做，不要直接 `api.send_message`），送出匣在 `_close_turn` 裡、狀態卡收掉（`on_turn_end`）之後才 flush；flush 之後才登記的當場送。每一則的字不變，只改順序與響不響（面板、提醒不響；錯誤響；答案或只有核准卡時核准卡響）。只延後 cli／mcp 工具的面板與宣告過的卡（`announce_card` 之後那一則，排成核准卡）；SYNOX 自己的指令與 python 工具的面板照舊當場送（可能之後拿 message id 改）。卡上只放人話（不放工具名、參數、步數、turn id）；開卡在這一輪的執行緒送一次（不響），之後改卡在卡自己的執行緒、`MIN_EDIT_GAP`＝5 秒、照 `retry_after`，**改卡永遠不擋這一輪**；叫停時卡上換字、按鈕換〔⏹ 強制停〕，不另送「⏹ 收到」；Telegram 不響一律 `post("sendMessage", disable_notification)`（vendor 的 `send_message(quiet=)` 不是不響）、配對過的擁有者換成真的聊天 id。
34. **AI 問使用者＝選項按鈕＋〔我自己輸入〕**（[adr/0059](adr/0059-ask-user-buttons.md)；按鈕編號、建議、打號碼回答見 53，`agent/ask.py`、`loop._ask_user`）：`agent.ask_buttons`（`AGENT_LOOP_DEFAULTS`，經 `opt`；`agent=None`＝關＝工具清單與提示一字不變）。`system__ask_user` 跟 `system__cannot_do` 同類：不是節點、不經 `ai_decision`、什麼都不能做，呼叫＝出口 `asked`（E22）；只給私訊的主輪（頻道 AI、子輪拿不到）。**選項是 AI 寫的字＝資料**：一行、≤ 40 字、≤ 5 個、像驗證碼（拿掉空白後連續 6 位數字）／偽造分隔符／被遮過 secret 的整個拿掉；`callback_data` 只帶 token 與序號。按鈕綁 **`agent.ai`**（跟打字給 AI 同一個權限；不是 `ai_approve`），`AskDesk` 再比對主人、聊天、通道（網頁＝同一段對話），別人按＝「這不是你的按鈕」不動卡；過期／作廢／答過＝一句話、不叫 AI。**答案永遠是一則人話**，走打字的同一條路（`reserve` → `start_turn` → `run_turn(quote=Quote("ask", 問題))`）：不執行、不按任何卡，危險的照舊核准卡。〔我自己輸入〕送「我正在聽」（Telegram force reply、網頁 `listen` 接好回覆），**只有回覆那一則**才接上：`AgentFallback.handle` 在 `intercept_code` **之後**、插話之前叫 `claim_reply`；一般的訊息不是答案。Telegram／Discord 的「回覆哪一則」只放 contextvar（`ask.install_entry` 包最外層 `dispatch`、Discord `on_dispatch`），只拿來比對。全部只在記憶體（重開＝過期），沒有資料檔。
35. **工具摘要卡與按鈕**（[adr/0060](adr/0060-pack-glance-cards.md)，`packs/glance.py`＝合約、`web/glance.py`＝讀與按、`web/toolbar.py`＝釘選）：作者只給資料（`glance: 1`），SYNOX 截斷、網頁只用 `textContent`、沒有作者的連結；只讀**已載入**、群組看得到的工具，每張卡共用 4 秒期限、同一人同一工具同時只跑一個；摘要不進對話、不給 AI。按鈕只能是 pack.json `web.glance.actions` 白名單裡、這個工具群組底下的節點（不能 interactive／wraps／elevated／驗證碼欄位）；網頁只拿**代號**（綁人、工具、指令、固定值、輸入欄），按的時候**用現在的宣告重跑全部規則**＋輸入欄規則＋`Field.check`＋第 4 關 `check_call`＋每人每分鐘上限，DANGER 與要確認的先回 confirm；送出走 `WebUI.send`（＝工具頁同一條路、同一個 authorize）。不要讓網頁送固定的值、不要繞過代號、不要自動按。釘選 `web_prefs.toolbar` 有 `schema_version`，改格式＝`TOOLBAR` 加一步。
36. **子程序與記憶體的一生**（[adr/0064](adr/0064-child-process-lifecycle.md)，`synox/procs.py`）：SYNOX 開的**每一個長時間或會開孫程序的子程序**
    （`claude -p`、MCP stdio、cloudflared）都登記在 `procs` 的帳本（`track`／`untrack`），關 SYNOX 時 `app.on_stop` 與 atexit 各 `kill_all` 一次。
    新的子程序照做；會開孫程序的一律用 `procs.spawn_tree`（Windows＝KILL_ON_JOB_CLOSE 的 Job Object，SYNOX 當掉也收；POSIX＝新 session）
    並且**逾時與強制停一律殺整棵樹**（`procs.kill_tree`），不准只殺直接的子程序。`claude -p` 同時最多 `claude_code.MAX_PARALLEL` 個、帶
    `--no-session-persistence`（舊版不認得＝那次執行拿掉重送一次）。只有重開才放得掉的（移除／升級過的 Python 工具）用 `procs.note_restart`
    記下，網頁的「🔄 重新啟動」列出原因。刻意脫離的（提醒視窗、重開小幫手、Update.bat）不登記，各自有單一執行的保護。
37. **送給 AI 的請求省 token**（[adr/0063](adr/0063-llm-context-efficiency.md)，`agent/prompt.with_turn_note`、`llm/efficiency.py`）：`agent.stable_prefix`（有 `agent` 區塊而沒寫＝開；
    `AgentLoop(agent=None)`／頻道 AI＝關）。開著時**系統提示只放第 1～5 層、多輪逐字相同**——任何「這一輪才有」的東西（時間、nonce、soul、狀態、這一輪挑到的筆記）
    一律接在這一輪使用者那一則的後面，不准再放回系統提示或工具說明（會讓本地 KV 前綴重用與雲端提示快取每輪全部失效）；對話記憶只記原話。關掉＝跟以前一字不差。
    `llm.prompt_cache`（auto＝只有 Anthropic API 來源送 `cache_control`）、`llm.keep_alive`（auto＝不送）、本地 Qwen3 系列關思考（`llm.think: true` 不關）：
    伺服器回 400 而且提到我們補的欄位＝拿掉再送**一次**；使用者在 `source_options` 寫了的不蓋。工具結果 auto 上限：有預算（設定或伺服器回報）3000、沒有 12000。
38. **連接的本機服務一律經 `packs/link.py`**（[adr/0039](adr/0039-local-project-link.md)＋[adr/0067](adr/0067-local-service-bridge.md)，提案）：鎖的那一筆 `linked: true`＋`link`
    （`source`、`root`、`binding`、`writer`；`packs.lock` 2 版，`datastore/core.py` 的 1→2 步驟），`files` 多一個不是檔名的記號 `lock.LINK_MARKER`
    （讀 `files` 一律經 `lock.files_of`）。**連接、重新核准、取消、開關寫入權只在這台電腦**（`link.here_problem`：via 只收 `console`／`web-local`，
    來源是聊天／手機入口／AI／排程／背景工作一律拒；網頁那條路是 `packs/link_web.py`：擁有者＋`guard.web_api.is_local` 過了才准用
    `web-local`，不能只看來源位址；不是這台電腦的 GET 只給名字與狀態），發行者每次都要輸入，
    要解鎖的照 `link.unlock_problem`。**寫入權的判斷只在 `policy.decide`（`link_check` → `link.policy_refusal`）**：關著＝`WRITE`／`DANGER` 不給
    （人、AI、排程同一條）；`DANGER` 沒在 `callers` 明寫 `schedule`＝排程不給；寫入權每次都讀鎖（`link.writer_on`），不要快取在 `Pack` 上。
    loader 載入前過 `link.load_gate`（提權＝`blocked-elevated`、收緊表、`changed`），每次叫子程序前 `Pack.tampered_since_load` 連綁定一起對；
    同一個服務的寫入用 `link.lock_for(pack)` 排隊。不要加讓連接的服務繞過這些的捷徑（自動重核准、只改說明自動放行、聊天裡核准、提權照載入）；
    要放寬任何一條先寫 ADR、由維護者決定。測試一律換掉 `link._probe`（提權）與 `JsonCli.call`（不執行外部程式）。
    **提權的判斷只有一份**：`osident.elevated_reason`（本條、39 的收件夾、41 的登入時常駐、42 的外部入口共用；任何一項看出提權或查不出來就算提權），不要在別處另寫一份。
    session 0 的唯一例外是 `osident.service_identity`（50）：不要加別的例外、不要從設定檔或環境變數讀「哪個 SID 可以放行」。
    **長工作**（`commands[].events: true`；`packs/link_jobs.py`＋`packs/cli_events.py`，ADR 0067「長工作」）：硬上限是 JobRunner 的 `timeout`，
    **不要做任何讓程式輸出延長硬上限的路**（事件只能 `extend()` 閒置的 `deadline`）；上限 `IDLE_MAX_S`（600 秒）／`HARD_MAX_S`（6 小時，擁有者 2026-12-29 決定）只能往嚴改，要再放寬先問擁有者；
    沙盒的 `RuntimeMaxSec` 要等於硬上限；每個長工作要在 `procs` 帳本（SYNOX 關掉一起收，不活過重開）；讀輸出是 runtime 任務 `link.jobs`；
    事件的文字不進 AI；只有宣告了 `events` 的指令才解析事件行。
    「有在印東西就算活著」（`link.output_alive`／`set_output_alive`，擁有者 2026-12-29 決定、**暫定**）：每個服務一個開關、預設關、只在這台電腦＋要解鎖＋核准有效、
    重新核准退回關；開了也**只動閒置**（`pump` 的 `moved`），不准讓它碰硬上限、不准變成全域開關或預設開、不准套到沒宣告 `events` 的指令。測試用假的 JobRunner（`tests/test_link_jobs.py`）。
    **不留紀錄**（`commands[].log: false`；`packs/quiet_jobs.py`，ADR 0067 P1–P5）：只對連接的服務生效（`loader.quiet_name` 看 `pack.link`），
    輸出放 `data/job_quiet/`、讀完結果就 `scrub`（`job_logs` 只留摘要、錯誤不附輸出）；新增叫子程序的路（面板、背景、長工作以外的）也要走
    `make_cli(…, quiet=…)`，不要直接 `JsonCli(app.jobs, …)` 繞過。**本機的請求**（`Origin.local`，P6–P7）：只有 `console` 與過了
    `guard.web_api.is_local` 的 `web` 是 true（`web/server.web_origin`）；不要用來源位址判斷、不要讓其他種類變成 true。測試 `tests/test_link_quiet.py`。
39. **收件夾的紙條與進度事件只是資料**（[adr/0068](adr/0068-tool-protocol-and-inbox.md)，`notify/inbox.py`、`sdk/author.py`、`sdk/notes.py`、`sdk/protocol.py`）：
    紙條只進擁有者的通知清單（`hub.store.add`，`kind: "inbox"`、`actions=[]`、開頭「來源未驗證：自稱是…」）；**不經 `Hub.notify`**（不轉 Telegram／Discord）、
    不跳提醒視窗、不交給 AI、不觸發任何動作；電腦提醒只有托盤的桌面通知，**只給寄件的名字**（`Inbox.desktop`→`tray/notices.put`，擁有者 2026-12-29 決定；不准把內文、按鈕、連結放進去）。只收 `data/inbox.json` 裡擁有者開的名字；**SYNOX 提權（或查不出來）時整個不讀、不建**；
    處理一律「先 rename 進 `inbox-work` 再 lstat（一般檔、不是 reparse point、`st_nlink == 1`、檔名白名單）→ 最多讀 16 KB＋1 → 刪（不跟連結）」，
    不要改成先檢查再搬、不要用 `open` 直接讀 `new/` 裡的檔。掃描只能是 runtime 任務 `system.notify.inbox`。上限（每名字每分鐘 3、全部 10）只能加嚴。
    進度事件行只能讓閒置計時重來與顯示文字；之後要加會改狀態的事件，走環境變數指定的檔，不走 stdout。結果＝最後一個**不是事件**的 JSON 行。
40. **有名字的工作者**（[adr/0069](adr/0069-named-workers.md)，`agent/workers.py`）：工作者檔**只能收窄、解析不了就整份不載入**——
    frontmatter 用 `workers.parse` 的嚴格版（不准改用 `skills.parse`：它看不懂的行直接略過，`tools` 寫成多行清單會變成「沒寫＝全部」）；
    工作者的 `tools` 是 `delegate.narrow(..., worker)` 的**獨立參數**（`None`＝不另限、空集合＝只剩 `system__cannot_do`），不准先跟派工的 `tools` 合併。
    位置固定 `<data_dir>/agents/`（不准加設定改位置）；只有 `workers.lock` 裡指紋對得上的才載入，核准只在 `python -m synox workers approve`（互動終端機、親手打名字、沒有 `--yes`），
    不准加任何「AI／工具／網頁不經擁有者在電腦前」就能核准或寫進 `agents/` 的路。名字、描述、正文擋偽造分隔符；角色正文**不包分隔符**、在 `sub_rules` 之後、第 7 層之前。
    沒有載入成功的工作者＝派工規格、`check_args`、提示跟 0052 一字不差（`tests/test_workers.py` 比對）。
41. **登入時常駐**（[adr/0070](adr/0070-autostart-supervisor-tray.md)，`autostart.py`、`supervise.py`、`osident.py`、`tray/`）：工作排程器只建「本人 SID、`InteractiveToken`、`LeastPrivilege`、`PT0S`、不隱藏」的登入時工作（`task_xml` 是純函式、有逐欄位測試；**不准**改成 Highest、S4U、開機觸發、存密碼、服務）；`autostart on` 一定先過 `check_can_enable`（本人在主控台打 yes、`osident.blocked` 為 None、`folder_problems` 是空的），不准加「略過檢查」的參數，也不准從網頁或聊天開；不打 yes 的只有兩個：安裝精靈完成頁（`enable_from_setup`：本人在桌面勾、按完成；身分與權限檢查照舊，不過就不建、收掉舊的「啟動」資料夾捷徑），以及 `install-here` 的 `migrate_legacy`（擁有者 2026-12-29 決定：「啟動」資料夾有 SYNOX 自己指著這一份的舊捷徑才換；開機服務模式不動；檢查照舊走 `check_can_enable`；建好讀回來確認才收舊的，任何一步不行就留舊的、刪掉新的；結果經 `data/autostart_migrated.json` 通知一次）。不准給它們開別的入口（網頁、聊天、AI、排程），也不准把 `migrate_legacy` 的條件放寬成「沒有舊捷徑也建」。網頁卡（`web/autostart_api.py`）只看狀態，`stop`／`restart` 只收 `guard.web_api.is_local` 為真的請求，沒有開啟。監工、托盤、本體之間**只用 `data/` 的記號檔**（`supervise.stop`／`supervise.restart`／`update.inprogress`），不開埠、不開具名管道；任何會停掉 SYNOX 的新地方都經 `supervise.request_stop`（先寫記號再停；SYNOX 自己停自己的，例如網頁卡的停止，先寫 `supervise.stop` 再走 `restart.app_stopper`），否則監工會把它開回來。托盤的連結上限是規則 44 的例外（15 分鐘，`issue_owner_link(…, tray=True)`，擁有者決定），托盤不呼叫要登入的 API、所有改圖示／選單在同一條執行緒。跟工作排程器說話一律經 `autostart.Scheduler`；測試由 conftest 的 `_no_real_task_scheduler` 換成假的。
42. **外部入口（hub）**（[adr/0071](adr/0071-cli-hub-external-callers.md)，`synox/hub/`）：命令列與其他 AI 經**使用者資料夾裡的收發資料夾**（`paths.root_for`；不放 `data/`、不開任何埠、不新增入站 API）送請求給正在跑的 SYNOX；runtime 任務 `system.hub` 只在開著時每秒排（關著＝`interval None`、不建資料夾）。**拿請求一律先改名進 `work/` 再 `lstat`**（一般檔、不是連結／reparse point、`st_nlink == 1`、最多讀 64 KB＋1），寫好超過 `PICKUP_S`（120 秒）的請求丟掉不執行。**來源一律 `hub`（`guard.origin`，不是人）、身分擁有者**；B 的每一次呼叫＝`ai_decision`（來源 `ai`、`on_behalf=hub`）＋隔離清單＋第 4 關，跟 AI 的工具呼叫同一套，不另寫權限判斷；A＝`AgentLoop.run_turn`（來源 `hub`），不經 dispatcher（`intercept_code`、解鎖碰不到外部的字）。DANGER／`elevated`／驗證碼欄位／`confirm` 只出核准卡（網頁，外部按不到）；**外部入口發起的 WRITE 也出卡**（`validate.wants_confirm` → `hub/gate.wants_card`：來源鏈上有 hub，或這個執行緒在跑外部交辦那一段對話的**任何一輪**＝`tasks.in_hub_turn`，那一段由 `HubService.is_hub_chat` 認：任務紀錄清掉了也記得＋標題「📨」），擁有者在網頁打開「直接寫入」才不出；私人工具（`agent.remote: false`）一律看不到，外部交辦那一段也一樣（`AgentLoop.withheld` 看 `in_hub_turn`）。外部交辦的輪不進延後重跑、不給〔⏰ 恢復後自動重跑〕（`deferred.consider`／`later_for` 看 `api.hub_task`）。開關存保管箱 `data/hub/settings.json.enc`（寫一個明文 JSON 打不開）：**只有網頁（擁有者＋`guard.web_api.is_local`＋要時先解鎖）能打開或放寬**、終端機只能關（明文記號 `data/hub/off`）、一定有到期（最長 90 天）；SYNOX 提權在跑（`paths.is_elevated`，問不到＝當作是）＝整個不讀。每個請求（含被擋的）寫安全紀錄（不寫參數值）。**測試一律 `SYNOX_HUB_DIR` 暫存資料夾**（conftest 的 autouse），不碰真的 `%LOCALAPPDATA%`。
43. **工具回傳的檔案只能來自那一次的輸出資料夾**（[adr/0074](adr/0074-tool-return-files.md)，`packs/outfiles.py`、`packs/loader.py` 的 `_install_cli`、`web/channel.py`、`web/server.chat_file`）：
    只有 `commands[].files: true` 的指令拿到 `SYNOX_OUT_DIR`（每次 `outfiles.new_dir` 一個新的，沒宣告的**一律明寫空字串**、蓋過 `cli.env`）；結果的 `files` 只能是那個資料夾**正下方**的名字。
    處理一律經 `outfiles.collect`：**先把整個資料夾 rename 成 `.claimed` 再 lstat**（不是連結、是資料夾）→ 每個檔 lstat（一般檔、不是 reparse point、`st_nlink == 1`）→ `os.open` 後 fstat 跟 lstat 同一個檔 → 讀進記憶體（有上限）→
    `content_problem` 看內容；不准改成照工具給的路徑直接 `open`、不准跟連結、不准放寬白名單（`TYPES`）或上限（只能加嚴；放寬要先問擁有者）。
    送出一律經 `outfiles.deliver`：同一個 api、同一個 chat_id、**只在私訊**、只走 `SUPPORTED_CHANNELS`；檔案內容與 `files` 永遠不進給人看的字（`outfiles.split`）、不進給 AI 的結果、不進 log（只記個數與原因代碼）。
    用完（含失敗、逾時、取消、要確認、沒跑起來）一律 `outfiles.remove`（`_rm_tree` 不跟連結）。網頁下載一律 `application/octet-stream`＋`attachment`＋`nosniff`＋CSP sandbox，只給本人、這段對話裡有那個檔的訊息。
    新增叫子程序的路（背景、長工作、核准卡重跑以外的）要走同一個 `release()`，不要漏掉清除。測試 `tests/test_outfiles.py`。
44. **一次性登入連結只能更短**（[adr/0074](adr/0074-tool-return-files.md) 決定 13，`web/tokens.py`）：`TOKEN_TTL` 是 10 分鐘；`issue_owner_link(ttl=)` 只能給更短的。
    **唯一的例外**是托盤的「打開網頁介面」：`issue_owner_link(…, tray=True)` 上限 `TRAY_TOKEN_TTL`＝15 分鐘（擁有者 2026-12-29 在看板決定，[adr/0070](adr/0070-autostart-supervisor-tray.md)「擁有者的調整」），只有 `tray/app.py` 傳 `tray=True`。
    例外由擁有者決定：不准為了方便拉長登入連結的效期、不准再加別的例外或給別的入口 `tray=True`（登入後的 session 效期是另一個數字 `SESSION_TTL`）；要放寬先問擁有者。
45. **聊天裡的摘要卡**（[adr/0077](adr/0077-summary-cards.md)，`packs/cards.py`＝合約、`synox/cards.py`＝送卡改卡與按鈕）：只有 `commands[].card: true` 的命令列指令才把信封最上層的 `card` 拿出來（`pack_cards.pop`，在算給人看的字與給 AI 的結果**之前**）；沒宣告的**一字不動**。卡的身分＝（人、工具、`key`），`data/cards.json`（`datastore.core.CARDS`）只記雜湊過的鍵→通道名、聊天、訊息編號、時間——**不准存卡的內容或作者的 key、log 只記工具名與原因代碼**。同一個通道同一個聊天＝`edit_message_text` 改那一則；改不動＝舊的 `remove_buttons`＋另送一張（不要改成每次都發新的、也不要改成刪掉重發）。只在私訊（`chat_id == user.tg_id`）、只在 `SHOW_SURFACES`。經 `CaptureApi`（AI、核准卡之後、排程、外部入口）一律 `cards.unwrap` 送到裡面那一支、AI 那一份只記 `TEXT["ai_note"]`——**卡的字與按鈕不准進 AI 的結果、記憶、自動化的輸出**；那一輪有送出匣（0050）＝`outbox.add(PANEL, …)` 排到輪結束、不響（不要直接送）。按鈕的 callback_data 只放 `PREFIX`＋動作＋隨機代號（記憶體、綁人＋聊天＋工具＋指令＋固定值、會過期、卡換新就作廢；**不准把代號存到磁碟或放固定值在通道上**）；按下去一律 `packs/actions.problem`（用**現在的** `cards.actions`）＋第 4 關＋`tampered_since_load` 再驗，然後**只能**經 `dispatcher.handle(Inbound(通道, 按的人, 聊天, command_text))` 送出（同一個 authorize：`policy.decide`、寫入權、解鎖、`callers`）；不准加直接呼叫節點或工具的捷徑、不准讓卡片的確認變成 `SYNOX_CONFIRMED=1`（那只來自 `packs/confirm` 的 grant）、不准自動按。DANGER／`wants_confirm` 先出 SYNOX 自己的確認（`sxcard:y/n`，一次性）。按鈕綁 `help` 節點只是第一關；新增卡片的來源（python 工具、MCP、長工作）要照同一套，先寫 ADR。
46. **「卡片上的按鈕」的規則只有一份**（`packs/actions.py`）：網頁 🔔 的摘要卡（0060，`web/glance.Glances.action_problem`）與聊天的摘要卡（0077）都叫 `actions.problem`／`needs_confirm`／`command_text`；要改按鈕能按什麼，改這一份，兩邊一起生效；不要在任一邊另寫一份判斷。
47. **排程指令的限定星期與自動暫停、`schedule.json` 的版本**（[adr/0076](adr/0076-schedule-days-and-auto-pause.md)，`schedule/days.py`、`schedule/store.py`、`schedule/runner.py`）：清單只經 `ScheduleStore` 讀寫（`_load`／`_save`）；寫的一律是 1 版物件 `{"schema_version": 1, "items"}`，**不准再寫回清單**；改格式＝`SCHEDULE` 鏈加一步＋舊格式假資料的測試。比程式新的檔讀寫都丟 `TooNewError`（不准當成空的再蓋過去）。排程指令的新欄位一律**選填、沒有＝舊行為**（每天、沒暫停）。失敗只算 dispatcher 的 `denied`／`unknown_command` 與例外；暫停中的不到點跑、不算錯過。恢復只有 `ScheduleStore.resume` 一條路，入口（`/schedule_resume`、〔▶ 恢復〕、總表 `resume`）各自先過 `schedule.resume` 節點的權限（按鈕＝`bind_callback`，handler 只找按的人自己的清單）。`days.PAUSE_AFTER` 只能往嚴改要先問擁有者；工具宣告的排程最短 15 分鐘（`packs/automation.MIN_INTERVAL_MIN`）不在這條、不准放寬。
48. **「在等你的」總表只看不做事**（[adr/0075](adr/0075-waiting-board-and-process-list.md)，`runtime/waiting.py`、`agent/approve.py`、`agent/ask.py`）：`/api/waiting` 只有 GET、網頁卡沒有按鈕；**不准在這張表（或 `/pending`）加任何核准、執行、刪除、恢復的路**。叫回只能把**同一張卡／同一題**（同一個 token 的按鈕）再送一次（`ApprovalDesk.recall` 只送到卡主人的私訊；`AskDesk.recall` 只在同一個聊天＋通道），按了走原本的 `on_button`。表上只用 token 的雜湊當代號，不給 token、參數、選項、紙條內文；不是這台電腦的請求（`_local_request` 為假）只給 `PUBLIC_KEYS`（名字與狀態）。`/pending` 是 `ai=False`＋`scope.restrict(callers=human)`＋只在私訊。新增一種「在等你的」＝在 `waiting.py` 加一個只讀的來源 adapter。
49. **外部程式清單只碰子程序帳本**（[adr/0075](adr/0075-waiting-board-and-process-list.md)，`procs.listing／stop`、`web/procs_api.py`）：列與停的對象只有 `procs.track()` 登記過的（用帳本號碼指定），**不准**加讀系統程序清單、用 pid 或名字找程式、停帳本以外的程式。停只收擁有者＋`guard.web_api.is_local`＋body `{"confirm": true}`，路徑留在 `/api/settings/` 底下（stepup 預設擋）；每一次寫 `proc_stop` 安全紀錄（不寫標籤）。不加聊天指令。測試只登記假的帳本項目，不開程序。
50. **開機服務**（[adr/0073](adr/0073-boot-service-low-privilege.md)，`service.py`、`setup/service.ps1`、`osident.service_identity`、`vault/keyring.load_service_key`）：身分**只有**虛擬帳號 `NT SERVICE\SYNOX-<資料夾雜湊>`——不准改成 LocalSystem、LocalService、NetworkService、使用者本人的帳號、任何要存密碼的帳號。`service_identity` 的條件（SID＝從資料夾算的虛擬帳號 SID、不在 Administrators（含只拒絕）、`TokenElevation` 否、`IsUserAnAdmin` 否、不是系統帳號；任何一項讀不到＝否）只能往嚴改。NSSM 不自動下載、只接受 `NSSM_EXE_SHA256`／`NSSM_ZIP_SHA256` 釘的檔；`service.ps1` 先複製到 `%ProgramFiles%` 再驗雜湊才執行，兩邊的雜湊要一致（有測試）。`service install` 一定先過 `check_can_install`（本人在主控台打 yes 或精靈完成頁親手勾、`blocked()` 為 None、資料夾權限、NSSM 雜湊），不准加略過檢查的參數，也不准從網頁、聊天開；網頁不停服務。`synox run` 開頭一定經 `service.run_guard`（不讓兩個帳號同時跑）；服務讀保管箱只用自己的 `.synox.key.svc` 或交棒檔，**不產生新金鑰**。跟 SCM 說話一律經 `service.ServiceControl`、提權經 `service.default_elevate`；測試由 conftest 的 `_no_real_windows_service` 換成假的。
51. **隱私瀏覽模式**（[adr/0078](adr/0078-private-browsing-mode.md)，`synox/privacy/`、`web/chats.py`、`web/channel.py`、`web/server.py`、`agent/loop.py`）：`/private on` 只收擁有者＋私訊＋來源是人＋`Origin.local`（終端機，或過了 `guard.web_api.is_local` 的網頁）＋通道是 web／console（`privacy.commands.problem`）；**不准**讓 Telegram、Discord、手機入口、外部入口、AI、排程開，也不准加「略過」參數——要放寬先寫看板問題。指令 `ai=False`、`callers: human`。隱私段的代號 `private:<亂數>` 就是通道的 `thread`（網頁 `WebChannel.private_tag` 在建通道的那一刻由伺服器決定，終端機是 `ConsoleChannel.thread`）；記憶鍵 `(chat, "private:…")`——`memory_store.person_of` 認不得＝永遠不存，**不准**讓它變成存得進去的鍵。開著時：網頁訊息帶 `private` 只在記憶體（`ChatStore._save` 寫過濾過的複本、不改標題與 updated、events／按鈕／回覆只給 `private_ok`＝開它的那個登入），那一段結束了才到的訊息**丟掉**（`private_alive`），圖與檔不收；追蹤 `NULL`；這一段跑的每個 cli 指令走 `QuietCli`；`deferred.consider` 不排；`latest_history` 跳過；`[ROUTE]`／`[JOBS] started` 經 `privacy.quiet_logs`／終端機查登記表換成不帶字的一行。登記表與清理**只在記憶體**（daemon 計時器；**不准**改成 runtime 任務或寫任何檔）。結束（off、閒置、最長、網頁沒來問、登出、停）一律經 `Sessions.end`→每個 `on_end`。新增任何會把對話內容寫檔、送到別處的地方，都要先看它在隱私段裡該不該做（預設不做）。
52. **私人輸出的指令**（[adr/0078](adr/0078-private-browsing-mode.md)，`packs/private_out.py`、`packs/loader.py`、`agent/capture.PrivateCaptureApi`）：`commands[].private: true` 只收 `effect: READ`、不跟 `confirm`／`background`／長工作／`card`／`files` 一起、`callers` 只 human／ai、不被 `web` routes／glance、`cards.actions`、`schedule`／`on`、`health.check` 指到（第 1 關，安裝與載入都擋；只能往嚴改）。執行只在 `privacy.allowed_here`（這個人的、還開著的隱私段）為真時；其他一律回 `need`、不啟動子程序。經 AI：隱私段以外不在工具清單、叫到也拒；子輪不准；要卡的不准；跑的時候用 `PrivateCaptureApi`——**結果、信封的 ai／data、失敗原因都不准進 AI 的結果**（AI 只拿 `privacy.AI_SHOWN`／`AI_FAILED`）。隔離清單只記類別碼（原因、diag 清空）。`SYNOX_CALLER_PRIVATE` 每次都明寫（`make_cli`）。這一版只有 kind=cli。
53. **問使用者的規則**（[adr/0079](adr/0079-ask-rules-and-trigger-conflicts.md) A，`agent/ask.py`、`prompt.CONDUCT_ASK_RULES`）：AI 的建議（`recommended`）**只是標記，永遠不會自己套用**——不准加「逾時就照建議／預設」的路，過期就是過期。打字回答只認 `ask.typed_choice`：整句一個號碼（1～選項數）或一字不差的選項原字，而且只在同一個人、同一個聊天、同一個通道只有一題開著時（`AskDesk.claim_typed`）；不准改成模糊比對、「好／不用」當答案、或讓 AI 事後替他接回答案。`intercept_code` 永遠在 `claim_reply`／`claim_typed` 之前。答案一律是一則人話（`start_turn` → `run_turn(quote=…)`），不執行、不按任何卡。問法守則只在給了 `system__ask_user` 時接在 `CONDUCT_ASK` 後面；沒給＝提示一字不變。
54. **觸發詞撞到時讓使用者選**（[adr/0079](adr/0079-ask-rules-and-trigger-conflicts.md) B，`agent/trigger_pick.py`、`AgentFallback.handle`）：只在私訊、一般句子（不是在回答問題、沒有附件／圖／引用）、`agent.trigger_pick` 開著時檢查；撞到＝`index.visible_entries`（他看得到的）裡兩個以上工具的觸發字在這句話裡重疊（`trigger_pick.find`）。選擇卡的按鈕綁 `agent.ai`、`callback_data` 只放 `PREFIX`＋動作＋隨機代號＋序號，收著的句子只在記憶體；按了**只能**經 `trigger_pick.start`（跟打字同一條路）開一輪，帶 `pick` 只改「先給哪些工具」（`toolpick.pick_for(drop=)`、`also`）與狀態裡一行說明——**不准讓 pick 改權限、加工具、跳過 `ai_decision`／核准卡**，也不准把收著的句子改寫。記住的選擇只經 `trigger_pick.Picks`（`user_prefs` 的 `trigger_picks`，`{"version": 1, "picks"}`；改格式＝`upgrade` 加一步＋舊格式假資料的測試；比程式新＝`TooNewError`、不准當成空的蓋過去）。任何錯誤都當作沒撞到（不擋他的字）。
55. **安裝與連接報告的觸發詞提醒只是提醒**（`packs/admin.trigger_warnings`、`trigger_pick.install_warnings`）：只讀這台的 `data/agent_index.json`、只進 `summary["warnings"]`（字串），不拒裝、不改鎖；沒有 `config.data_dir` 或外觀包＝跟以前一字不差。
56. **啟動時自檢**（[adr/0080](adr/0080-startup-selfcheck.md)，`synox/selfcheck.py`、`scripts/release.py` 的 `embed_signed_files`）：發版時 `release.py sign` 用**發佈鑰匙**（`update/signing.RELEASE_PUBLIC_KEYS`，不新增鑰匙）簽 `setup/signed-files.json`（`setup/files.txt` 列的每個檔、用 ZIP 裡實際的位元組算 sha256）＋`.sig`，放進 ZIP 再算 ZIP 的雜湊；`synox run` 在讀完設定、**載入任何工具／AI／網頁之前**叫 `selfcheck.gate_at_start`——不要把它往後搬，也不要在它前面多 import 會跑使用者程式碼的模組。紅燈（`RED`：改過／少了／`src`、`vendor` 多出程式檔／unchecked-hash .pyc／清單簽章不對／這一版看過清單卻不見了／有清單但對檔出錯）＝不開（結束碼 `EXIT_CODE`＝3＝`supervise.SELFCHECK_EXIT`，監工不重開；開機服務靠 `setup/service.ps1` 的 `AppExit 3 Exit` 不重開，不准拿掉）、`autostart.check_can_enable` 與 `service.check_can_install` 拒絕；黃燈（沒有清單、清單是別版的）照常開、同一版只通知一次；有 `.git` 而沒有清單＝開發版、只記 log。**不准加略過自檢的參數、設定、環境變數或「接受現在的檔」**；驗章只用程式內建的公鑰（`keys=None`），`SYNOX_UPDATE_TEST_PUBKEY` 這裡不看，測試直接傳 `keys=[…]`。`data/selfcheck.json`（`datastore.core.SELFCHECK`）讀不懂＝當作沒看過，**不能讓沒問題的變紅燈**。要放寬任何一條先問擁有者。工具、綁定、工作者照舊各自對自己的鎖（規則 10、38、40），不在這裡重做。

另外：
- **本地模型（kind=local，[adr/0007](adr/0007-local-llm-platform.md)）**：`llm.timeout` 是**無進展**逾時（每次 socket 讀取；
  0＝450 秒），`llm.max_total_timeout` 是很寬的總上限（1800）——不要改回「總時限」，CPU 上的模型一直在吐字時不能砍。
  `llm.sampling`（auto＝模型名有 qwen3 才送 temperature 0.7／top_p 0.8／top_k 20／min_p 0）與 `llm.options`（num_ctx／num_predict／stop 不收）只給 Ollama。
  `inspect`／`probe`／建議**只能唯讀**（`/api/tags`、`/api/show`、`/api/ps`、`/v1/models`），絕不送 chat／generate（不載入模型）。
  截斷一律大聲說（`Reply.warnings` → AgentLoop 另送一則提醒、不進對話記憶；`adapter.last_warning` → 設定頁）。
  訊息轉換只在 `local.ollama_message`／`openai_message`（圖片也在這裡：Ollama 原生是純 base64 的 `images`，/v1 是 data URI 的 content parts，[adr/0021](adr/0021-vlm-vision.md)）。**測試一律用假 opener**（`tests/test_local_llm.py`）：
  不 listen、不連網、不開 Ollama。
- **保持清醒（`runtime/keepawake.py`，[adr/0006](adr/0006-keep-awake-screen-may-sleep.md)）預設關**；打開它的每個地方都要顯示
  `keepawake.NOTICE`（會覆蓋 Windows 的「睡眠」設定）。測試一律假電源（`FakePower`／假 kernel32），不碰真的電源請求；
  SYNOX 不修改任何電源設定（排查步驟 [keep-awake-troubleshooting.md](keep-awake-troubleshooting.md) 只叫人自己看）。
- **⏰ 提醒（系統）＝系統指令，不是 pack**（擁有者 2026-11-12，QuestionToUser QL5）：`/remind_add`／`/remind_list`／`/remind_rm` 由
  `schedule.install_system_remind` 在 `loader.load_all` **之前**掛，群組名 `remind` 登記在 `app.extras[loader.SYSTEM_GROUPS_KEY]`；
  pack 宣告 `group: remind`（例如工具庫的舊 remind 工具）＝`loader.system_group_problem` → 狀態 `incompatible`＋一句「不需要了、去移除」，不載入。
  權限照以前的 remind pack（`group_policy(member)`＋`private_only`）；它是系統指令，所以跟 `/schedule_*` 一樣**不看 Discord bot 的 `packs` 清單**
  （頻道型 bot 照樣看不到：不在 `CHANNEL_BUILTINS`）。資料就是 `data/schedule.json.enc`（伺服器版每人一份），跟以前同一份。
  名字刻意寫「（系統）」：工具、文件不要再用 remind／reminder 指別的東西；Apple 提醒事項是 connector `apple-reminders`，另一回事。
  網頁工具頁把 SYNOX 自己的指令都歸在「系統」群組（`toolpage.BUILTIN`）。
- **沒有 hidden dependency**（[adr/0003](adr/0003-distribution-git-clone-and-installer.md) D）：路徑一律相對 `config.ROOT` 或可設定（config、環境變數、參數）；
  不寫任何一台電腦的路徑或使用者名稱。「找 SYNOX 旁邊的兄弟資料夾」只能當有文件的後備，那一行標 `clean-room: sibling-fallback`；
  `tests/test_clean_room_check.py` 擋所有 git 追蹤的檔案裡沒標記的猜測與 `C:\Users\<名字>` 這類路徑。相依要能照 `requirements.lock` 離線裝。
- pack 的群組由 loader 依 pack.json 定義（`loader.group_policy`）：`access: owner`（預設）＝整組 `owner_only`；`member`＝伺服器版 `role=MEMBER`、
  個人版 `owner_only`；`everyone`＝最低一級；再套角色能力上限（只會更嚴，見 invariant 11）。agent 群組也用同一個規則（`member`）：個人版只有擁有者，伺服器版成員以上；
  `AgentFallback.accepts` 問的是 `authorize(user, agent.ai)`，不另寫判斷。訪客（最低一級）在 `ai_decision` 一律沒有工具。
- 權限宣告（PERM-2）：`surfaces` 沒有 `channel`（預設）→ `loader.surface_policy` 給群組 `private_only`；`data: shared` 的 WRITE／DANGER 葉節點
  在伺服器版由 `loader.shared_write_admin` 拉到角色階梯最高那一級（install 之後跑；個人版不動）。第 2 關照 `data` 檢查（`data: user` 不准裸 `pack.store`、
  `pack.secret(name)` 不給 user、`pack.path(` 要改 `pack.path_of(user, …)`（PERM-8）、cli 不准 `{data_dir}`）。`trust`（core｜third-party）不在 pack.json：安裝報告上選、`lock.approve(trust=)` 寫進鎖，
  舊鎖沒有＝third-party；升級沒給＝沿用舊鎖的。工具庫的 pack 與 connector 都宣告 `surfaces: ["dm"]`、`data: user`，新寫的 pack 也要寫。
- **SDK 版本（`requires.sdk`，SYNOX_Libs ADR-0001）**：`SDK_VERSION` 只寫在 `src/synox/sdk/author.py`（SYNOX 給工具的介面合約：pack.json 格式、
  子程序的環境變數與 JSON 信封、kind=python 的 `install(app, pack)`／`Pack` 方法／`synox.packs.kit`）。改了不相容的地方就升 MINOR（0.x）並重產
  `sdk/synox_sdk.py`（`scripts/build_synox_sdk.py`）。檢查只在 `manifest.synox_problem`（先 `requires.synox` 再 `sdk_problem`）：安裝的
  `admin.run_gates`、`loader.load_all`（incompatible）、doctor、`/bot_status` 都經它，不要另寫一份。
  可見性的總判斷（`policy.decide`）是 PERM-1，不在這裡。
- **每個人自己的資料一律 `pack.store.of(user)`**（notes、money）。伺服器版 → `data/users/<id>/`，vault 金鑰 HKDF(主金鑰, `user:<id>`)；
  個人版 → 共用的那一份。營運者仍讀得到（docs/security.md）；「營運者也看不到」的 SYNOX Node 是另一份規格，不在這裡做。
- 伺服器版才裝 SDK 的 `accounts`、`limits` pack（`app.install_server_packs`）；陌生人＝GUEST（SDK `UserManager`）。
- 保管箱解不開時**丟 VaultError，絕不當成空的再蓋過去**；金鑰檔不見而 `data/` 已有 `*.json.enc` 時不產生新金鑰。
- kind=cli（`loader._install_cli`）：經 AI 呼叫（`api.via_ai is True`，agent 的 `CaptureApi`）的一般指令**同步**跑、回覆被攔下來交回 AI
  （loop 包 nonce）；`api.sync_result is True`（AI 發的核准卡按 ✅ 之後的 `CardRunApi`，本身已經在 `app.tasks` 上）也同步跑；人打字的照舊丟 `app.tasks`。子程序環境照 SDK `clean_env` 拿掉像密鑰的變數，`keep_env` 只放 `manifest.secret_env_names(m)`
  （`requires.env`＋`auth.fields[].env`）——不要整包放行。`fields[].kind` 的格式檢查在 `validate.typed_check`（掛在 `Field.check`，經
  `kit.parse_args`，人打字與 AI 兩條路都跑），交給程式前 `validate.normalize`；AI 的 schema 一律字串。
- 工具的確認來回（SDK P3，`packs/confirm.py`）：cli 工具回 `needs_confirm` → `submit` 的 `finish` 不顯示結果，`ConfirmGrants.issue`
  發一次性憑證（綁 pack／指令／`args_hash`／tg_id、`timing.confirm_ttl` 過期）→ `ApprovalDesk.request(..., grant=, rerun=)` 出卡
  （`app.extras["synox_approval_desk"]`）→ ✅：desk 先 BUTTON authorize，再 `rerun` ＝ `submit(..., _grant=)`（同一組原始參數，
  不重新解析 argv）→ `redeem` 對得上才 `make_cli(confirmed=token)`。**`SYNOX_CONFIRMED`／`SYNOX_CONFIRM_TOKEN` 每次都明寫**
  （`env_for`，蓋過 `cli.env`），名字加進 `keep_env`（`_TOKEN` 結尾會被 `clean_env` 拿掉）。`_grant` 只有 desk 的 rerun 給，
  kit.command／Forms／AI 都只傳四個參數。經 AI：`CaptureApi.mark_carded()` → `call_tool` 回 carded、這一輪結束。
  確認過的重跑又回 needs_confirm → `AGAIN`，不再出卡。`commands[].confirm`（AI 呼叫前的卡）不受影響，兩張卡可以先後出現。
- pack 的 secret（`packs/secrets.py`）：`auth.type` token／file 的 `auth.fields` 由 SYNOX 收（`managed()`：kind=cli、或 python 原始碼有
  `.secret(`；`auth.managed` 可以強制），存保管箱 `pack_secrets`、鍵 `packs/<pack>/<field>`、伺服器版 `vault.for_user`。只有 Web UI
  `/api/pack-secrets/<name>`（CSRF＋Origin；個人版擁有者、伺服器版本人）與 `python -m synox connect` 能寫；**不加 Telegram 指令**。
  值永遠不回網頁（`status()` 只給 set／last4）。cli：`env_for()` 進 `env_extra`，**絕不進 argv**；python：`Pack.secret(name, user)`。
  第 4 關 `check_call` 拒「值＝已存 secret（或夾著 8 字以上的）」。工具庫的 4 個 connector（以前內建）沒呼叫 pack.secret，不受影響——別讓它們變 managed，
  除非一起改成讀 `pack.secret`（遷移時加 `"managed": "synox"`）。
- `requires.synox` 不合 → `PackStatus.status = "incompatible"`（不載入、不算 `LoadReport.ok` 的失敗）；doctor、`packs status`、安裝的第 1、2 關都用
  `manifest.synox_problem` 那句人話。

## 跟 SDK 的差異／轉接（vendor 沒有改過）

| 什麼 | 為什麼 |
|---|---|
| `synox.packs.kit.command`（照位置填）而不是 SDK `Forms.leaf` | SDK 的 `parse_fields` 把第一個 `key=` 之前的字全給第一個欄位：`/money 120 午餐` 會變成 amount="120 午餐"。kit 照位置分配，最後一個欄位吃剩下的；仍設 `node.fields` 給 AI schema。缺必填回用法、不開問答；不收 `fresh_code` 欄位（要碼的指令用 SDK Forms） |
| `llm/claude_code.py` 直接開子程序，不經 `JobRunner`（SDK invariant 10） | adapter 不拿 app（invariant 2）。改經 `synox/procs.py`（[adr/0064](adr/0064-child-process-lifecycle.md)）：argv 陣列、不開視窗、逾時；Windows 放進 KILL_ON_JOB_CLOSE 的 Job Object（只讀 vendor 的 `_WinJob`），逾時／強制停殺整棵樹 |
| 核准卡的節點叫 `agent.ai_approve`（`/ai_approve`），不是 `agent.approve` | 群組 `agent` 是 bare（葉節點直接用自己的名字：`/ai`、`/ai_usage`），`approve` 會變成 `/approve`，跟 AI 無關的名字容易撞名 |
| 排程（`synox/schedule`） | SDK D6 沒有排程。照前身專案的排程器做法，只做每天 HH:MM 與某一天一次；跑在 runtime 的任務 `system.schedule` 裡（逾時、退避、連續失敗通知；不自動暫停，見 adr/0001） |

## 模式（`config.json` 的 `mode`）

| | personal（預設） | server |
|---|---|---|
| 誰用得到 | 擁有者 | 擁有者＋被升級的人；陌生人是 GUEST，只看得到 `access: everyone` |
| 帳號管理 | 沒有 | SDK `accounts`（`/me`、`/me_upgrade`、`/user_list`、`/user_role`）＋`limits`（`/limit_*`） |
| pack 資料 | `data/<pack>.json.enc` 一份 | `data/users/<id>/<pack>.json.enc` 每人一份 |
| 提醒、排程 | 擁有者；`data/schedule.json.enc` | 成員以上；每人 `data/users/<id>/schedule.json.enc`，提醒送給建立的人，排程以他的身分跑（建立時 via=SCHEDULE 檢查裡面的指令） |
| AI | 擁有者 | 成員以上；工具只有 `ai_decision` 對他放行的；每月額度 `ai_member_monthly_usd`（預設 2.0，`/ai_budget` 調），用量 `data/users/<id>/llm_usage.json` |
| 網頁介面 | `/web`：擁有者 | `/web`：每個人（訪客也可以，看到的只有自己能用的）；帳號頁給擁有者／管理員。網頁只聽 127.0.0.1：沒設 `web.public_url` 時連結只在伺服器那台電腦打得開，設了就人人能從外面登入（白話表：security.md「誰進得了網頁」；要不要收緊：QuestionToUser QS1） |
| 舊資料 | — | 個人版的共用檔不會自動搬到 `data/users/<擁有者>/`（留著不動；改回個人版又會用它們） |

工程師模式：不跑精靈，照 `config.example.json` 寫 `config.json`（含 `mode`），`python -m synox run`。

## ntu_easy_llm（創始維護者的套件，LLM 那一層）

- 用 API 金鑰的四種 kind（`openai`、`anthropic`、`gemini`、`openai_compat`）都經 `ntu_easy_llm.agent.chat`（0.5.0 起才有；舊的 `ask*` 沒有工具呼叫）。
  `claude_code`、`fake`、`none` 不需要它。`easy_llm.py` 用到時才 import；沒裝 → `LLMError("還沒安裝 ntu_easy_llm：…")`。
- **釘的版本：0.6.0a5**（GitHub release 的預發布版；2026-12-04 從 0.6.0a4 升上來，配合 LLOP 0.4）：`pyproject.toml` 的 `llm`、`llop` 兩組都是**同一個**官方 release wheel 的直接網址
  （`tests/test_update_deps.py` 檢查兩組一致；升版時兩行一起改，`synox deps sync` 會把舊的 `.venv` 補到這一版）

  ```
  llm = ["ntu_easy_llm @ https://github.com/ChouYangEn/ntu_easy_llm/releases/download/ntu_easy_llm-0.6.0a5/ntu_easy_llm-0.6.0a5-py3-none-any.whl"]
  llop = ["ntu_easy_llm[llop] @ <同一個網址>"]      # LLOP 的 SDK 由 ntu_easy_llm 的 [llop] 釘（0.6.0a5 的 [llop] 釘 LLOP 0.4.0a3 的 release wheel；維護者的開發機 venv 另外升到 SDK 0.4.0a2，測試在那上面跑）
  ```

  0.6.0a3 起另有訂閱登入的選裝組（`claude-login`、`copilot`、`chatgpt`、`subscriptions`）；SYNOX 的 pyproject **沒有**對應的組，
  訂閱來源在設定頁反灰、寫「要先安裝 ntu_easy_llm[…]」。目錄的 `SourceNode.tools`（訂閱來源＝False，只能聊天）SYNOX 沒用：
  `SourceAdapter` 看 adapter 的 `capabilities().tools`，不支援就不送工具、agent 走文字協定。
  開發機：`.venv\Scripts\python.exe -m pip install -e .[llm]`（它會一起裝 openai、anthropic、google-genai 三個 SDK——
  那是舊 API 要的；SYNOX 用的 `agent` 只用標準函式庫打 HTTP）。
  `setup/bootstrap.ps1` **連網、照 pyproject 範圍裝**的那一條已改成 `pip install -e "$Root[llm]"`；wheelhouse 離線與
  `requirements.lock` 那兩條沒動（鎖與 wheelhouse 不含 llm 組，`scripts/lock_deps.py` 的 `top_level` 只看 dependencies）。
  `requirements.txt` **刻意沒加**：Dockerfile（`pip wheel -r requirements.txt`）與 devcontainer 也讀它，加了會把三個 SDK
  帶進每個映像檔，而且這台不 build 容器、驗不了；要加請在能 build 的機器上一起改（同一行網址，本身是 ASCII）。
  **不要**寫成只有名字的 `ntu_easy_llm>=…` 給一般使用者裝：它不在 PyPI 上，萬一有人在 PyPI 註冊了同名套件，pip 會去裝那個。
- **本地模型（kind=local）不經 ntu_easy_llm**：SYNOX 內建（`llm/local.py`，標準函式庫 urllib），沒有登入要包，所以不像
  claude_login／openai_login 另做套件（[adr/0007](adr/0007-local-llm-platform.md)）。**不要把它搬進 ntu_easy_llm**（擁有者定案）。
- **0.6 起（[adr/0046](adr/0046-llm-source-tree-and-waterfall.md)）**：`llm/sources.py`（設定頁的來源目錄＝`ntu_easy_llm.catalog`＋SYNOX 內建的
  本地與 Claude Code；`kind: "source"` 的形狀檢查，選項在 `llm.source_options`——不用 `options`，那是 kind=local 的 Ollama 參數）、
  `llm/easy_llm.py` 的 `SourceAdapter`（`get_adapter` 包成 ChatAdapter；舊的四種 kind 有新 adapter 就走新路，沒有走 `agent.chat`）、
  `llm/kinds.py`（`.kind` → 中文）、`llm/router.py`（`llm.waterfall`：成員包成 `AsEasyAdapter`、`RouterAdapter` 包 `ntu_easy_llm.router.Router`；
  ask 丟 `FallbackAsk`，卡在 `agent/fallback_card.py`）。SYNOX **不直接 import llmop**（LLOP 經 `ntu_easy_llm[llop]`）；換不換來源的邏輯
  全在 ntu_easy_llm 的 router（0.6.0a1 起就有），SYNOX 不寫重試／冷卻。ntu_easy_llm 的雙語原因（「中文 / English」，斜線前面不一定有空白）
  在設定頁只留中文（`sources.unavailable_text`）。
- **LLOP 0.4（2026-12-04）**：沒有帳號，key 由服務提供者在管理頁建立、交給使用者「API 連結＋key」；設定檔在使用者那台的終端機建（明文 `llmop client add-plain`；加密 `prepare` → `add`），SYNOX 只列已建好的（`sources.LLOP_PROFILE_HELP`）。每把 key 的用量上限（429 `tokens_limit_exceeded`／`rate_limit_exceeded`＋`Retry-After`）與停用（403 `key_disabled`）只在 SYNOX 的 `kinds.message_for` 講成人話（等多久、找管理員），`kind` 不變。LLOP SDK 的版本由 ntu_easy_llm 的 `[llop]` 釘：2026-12-04 起 `pyproject.toml` 的 `llm`、`llop` 兩行一起釘 ntu_easy_llm 0.6.0a4（它的 `[llop]` 釘 LLOP 0.4.0a1 的 release wheel；開發機的 venv 實際裝 SDK 0.4.0a2）。使用者怎麼接（明文／加密、`max_tokens`、長回答被切）寫在 [advanced-install.md](advanced-install.md)「AI 來源：接 LLOP」。
- **設定頁的「列出模型」**（API 金鑰來源與 kind=source）：`POST /api/settings/llm/models` 先用來源的 `list_models`（新 adapter），沒有時
  `llm/model_list.py` 只替 OpenAI／OpenAI 相容服務退一步讀 `GET <網址>/models`；錯誤一句白話＋「還是可以自己輸入」，**金鑰一律 `scrub()` 掉**。
  「測一下」失敗帶 `kind`（`ChatAdapter.probe_kind`、`logic.probe_llm_kind`），`model_not_found`／`permission` 回 `relist: true`（建議重選）。
  本地內建（kind=local）照舊用 `llm/local_models.py`。

## Known limitations / next steps

- AI 對話記憶（每段對話最近 `llm.history_turns`＝6 輪）有保管箱時存進 `data/agent_memory/<id>.json.enc`，重開還記得（[adr/0049](adr/0049-agent-memory-store.md)）；
  還沒做的：沒有保管箱（金鑰壞了、換了電腦）時只在記憶體、重開就忘（刻意不寫明文）；頻道 AI 的記憶不存；`agent.memory_days`（30）天沒動的段會丟掉；
  不做摘要、不做「閒置太久自動開新對話」；網頁看不到記憶內容（要忘用 `/ai_reset`，存檔關著也會刪檔裡那段；或刪檔）。網頁對話紀錄檔若重建（段號從 c1 重來），新段一律經「＋新對話」，那裡先忘掉同號的舊記憶，不會接上舊的 `thread:cN`；固定的兩段（工具頁、常駐助理）照舊接著用。重開之後接著問那一條還沒在真機驗過（HumanTestList）。
- 經 AI 呼叫的 kind=cli 一般指令已改成同步（`api.via_ai`），結果交回 AI。仍然例外：`background: true` 的 cli 指令（AI 只拿到「開始了」，
  結果之後直接送給使用者），以及 python pack 自己丟背景執行緒回覆的指令（同樣的問題，要 pack 自己看 `api.via_ai` 改成同步）。
- 核准卡（AI 發的）按了之後：結果寫進 AI 記憶、開一輪叫醒 AI（`agent/wake.py`，同一段對話連續最多 3 次）。還沒做的：卡片過期的計時與叫醒（卡過期就是按不動，沒有計時器）；`background: true` 的 cli 指令按 ✅ 之後 AI 只拿到「開始了」；kind=python 的 pack 沒有交結構化結果的介面（AI 拿到的是它送出的字）；kind=mcp 的 `structuredContent` 還沒給 AI（只給 content 的字）。人自己打的指令出的確認卡不叫醒 AI。
- `Setup.bat` 的完整安裝路徑（winget、embeddable zip、wheelhouse 離線、文字版 init 退路）與安裝程式（`setup/installer/synox.iss`）
  都沒有在任何一台陌生電腦上跑過（清單：[handoff/clean-machine-test.md](handoff/clean-machine-test.md)）；精靈的畫面沒有自動化測試（只測了 logic／probe／shortcuts）。
  `requirements.lock` 還沒產生（開發機的 .venv 少 websocket-client，要在發佈機的乾淨 venv 產生）。
- 工具庫的 connector（notion、todoist、google-calendar、apple-reminders）全部接上了，但都只對假傳輸測過（標 🧪 alpha）。網頁工具頁對 kind=python 一律顯示「已連接」，沒設憑證時要打各自的 `_status`；
  Notion 指令參數照空白切（換行變空白）；Todoist 呼叫是同步的、逾時 15 秒；Apple 的帳號在電腦上用 `python -m synox connect apple-reminders`（或網頁工具頁的「連接」）設。
- `[ROUTE]` log 會印指令全文（SDK dispatcher），所以任何密碼都不能設計成「在聊天裡打」的指令（Notion／Todoist 的 token 指令靠 `redact_in_logs` 遮罩）。
- Google 日曆：連接只有指令（`/gcal_setup`、貼網址列回來），網頁沒有「連接」按鈕；只用主要日曆；`/gcal_rm` 的編號是最近一次列表；沒有改行程。
- 文字協定一次只解析一個工具呼叫。
- 看圖（[adr/0021](adr/0021-vlm-vision.md)）：收圖的入口是 Telegram 私訊與網頁對話（📎、拖進來、貼上截圖，`web/uploads.py`，只在記憶體）；Telegram 那條 SDK 把照片的說明文字（caption）丟了（AI 收到固定的「使用者只傳了圖片」）；Discord 私訊沒有收圖的入口。沒有在任何真的 VLM 上跑過；Pillow 那條路（縮圖、轉正、GIF 第一幀）沒測；context 預算不估圖的 token。
- kind=mcp：stdio（P4a）與遠端 http（P4b，token／OAuth 貼回網址）；OAuth loopback、動態註冊、GET 長連線串流沒做；巢狀 object／array 參數只有列進 `mcp.schema_tools` 的工具給 AI（schema 模式，
  `$ref`／`oneOf` 之類不支援、人打字打不出巢狀），其他的不給（doctor 列出）；還沒啟動過的 MCP 工具第一次只有 `args`
  一個參數（讀完 tools/list 才換成真的欄位，同一輪 AI 的 schema 是舊的、但第 4 關已經用新欄位）；`SharedScope` 沒做；
  沙盒後端包長駐程序（bwrap／systemd-run `--pipe`）沒在 Linux 真機驗過。
- 伺服器版：個人版的舊資料不會自動搬到擁有者的 `data/users/<id>/`；精靈的伺服器版沒有多問「誰是管理員」（擁有者之後用 `/user_role <id> admin`
  或網頁帳號頁）。成員的 AI 額度用 token × 單價估（`llm.price_in`／`price_out`，預設 3／15 美元每百萬 token），不是供應者的帳單。
- Web UI：主動通知經通知中心同時送到網頁（🔔）、Telegram、Discord（[notifications.md](notifications.md)），但網頁的**對話頁**只看得到在網頁上講的；圖片、檔案在網頁只顯示一行說明；
  網頁與 Telegram 的私訊共用同一份 AI 對話記憶（chat_id 都是那個人的 id）；pack reload 拿不掉 pack 自己綁的按鈕前綴；
  Telegram 指令選單在 reload 之後不會自動重設（重開 bot 才會）；設定頁改 AI 來源**立刻生效**（`agent.set_adapter`：對話助理與常駐助理一起換；只有「啟動時沒有 AI 才沒建的 Discord 頻道 AI」要重開才出現）。
- `/backup` 的 Telegram 指令與還原按鈕沒做（只有網頁下載＋`synox.backup.restore_cli`）；備份綁 DPAPI，換電腦解不開。

## 公開前檢查清單（repo 改成 public 或發佈 zip 之前）

1. 跑 `.venv\Scripts\python.exe scripts\prepublish_check.py`（只用標準函式庫、不連網）。它看**目前的檔案**（git 追蹤的＋沒被忽略的新檔）
   與 **git 歷史**（所有分支、每個不同版本的檔案讀一次、每個 commit 的作者信箱），找：疑似密鑰（Telegram、OpenAI／Anthropic `sk-`、
   Google `AIza`／`GOCSPX-`、Slack `xox`、GitHub `ghp_`、AWS `AKIA`、私鑰檔頭、Notion、Discord）、`C:\Users\<名字>`／`/Users/<名字>`
   這類本機路徑、個人信箱、不該提交的檔名（`.env`、`config.json`、`*.enc`、`packs.lock`…；`config.example.json` 可以）。
   報告只列「檔名:行號＋種類」，不印內容；有發現時退出碼是 1。`--worktree-only` 只看目前的檔案（PR 前自檢用）。
2. 「目前的檔案」那一段必須是零。確定是範例或測試假值的行，在同一行加 `prepublish-check: allow`（並在 PR 說明為什麼）。
3. 「git 歷史」那一段：舊版本裡的本機路徑不一定要改寫歷史，由維護者決定；**真的密鑰**一律先到服務端撤銷、換新，再考慮改寫歷史。
4. commit 作者信箱若是個人信箱：要不要改寫成 GitHub 的 noreply 信箱，由維護者決定。
5. 文件：README 頂端的 alpha 說明仍然屬實；`<待補：…>` 佔位（SECURITY.md、LICENSING.md、CONTRIBUTING.md、.github/MAINTAINERS.md）都填好了。
6. 測試全過：`.venv\Scripts\python.exe -m pytest -q`。

### 維護者推送之前（每一次，2026-11 起）

公開 repo 的歷史曾經帶出私人專案名與原話：舊的推送檢查只看「這次新增的行」，已經在檔案裡的字一直沒被擋。現在改成：

1. **私人詞清單放在 repo 外**：`.git/info/synox-private-terms.txt`（在 `.git` 裡，不會被 commit；同一個 clone 的所有 worktree 共用）。
   格式：一行一個字（不分大小寫）、`re:` 開頭是正規式、`#` 是註解、`# @category: <類別>`、`# @level: block|note`（note 不擋）。
   也可以用 `--terms <檔>`、環境變數 `SYNOX_PRIVATE_TERMS`（檔案路徑）或 `SYNOX_PRIVATE_TERMS_TEXT`（內容本身，給 CI 的 secret）。
   **清單不要放進 repo、不要貼進 issue／PR／commit 訊息。** 沒有清單時檢查會大聲警告；推送前檢查會直接擋下。
2. **裝推送前檢查**（每個 clone 一次）：`cp scripts/hooks/pre-push .git/hooks/pre-push`（已經有自己的 pre-push 就在裡面呼叫它）。
   它跑 `scripts/prepublish_check.py --pre-push <remote>`：每個要推的 ref 都看**推上去之後的整棵樹**（不是只看 diff），
   加上遠端還沒有的**每一個 commit**（訊息、作者／提交者、帶進來的每個檔案與檔名）和 annotated tag 的訊息。有發現就擋下，報告只列位置與種類。
3. **推之前自己再跑一次全量**：`.venv\Scripts\python.exe scripts\prepublish_check.py`（目前的檔案＋所有分支的歷史＋所有 commit／tag 訊息）。
4. 被擋下時：把字換成中性說法（例如「另一個個人專案」）再 commit；已經推上去的舊 commit 裡有，要不要改寫歷史由維護者決定。
   `git push --no-verify` 只有維護者本人可以決定。
5. CI（`.github/workflows/prepublish-check.yml`）每次 push／PR 跑同一支檢查（目前的所有檔案；舊 commit 由推送前檢查與本機全量檢查負責）；repo 的 secret `SYNOX_PRIVATE_TERMS_TEXT`
   有放清單時連私人詞一起查，沒有就只查其他項目並在紀錄裡警告。

## 線上頁面（Artifact）的規則（擁有者 2026-11-13）

- **每一份**發佈到 claude.ai 的 Artifact 都要有 repo 裡的本機 HTML 副本（Artifact 壞了也還能給人用），並登記在 `docs/artifacts.json`
  （更早的規劃與調查頁面是維護者的私有文件，不在公開 repo；工具庫的頁面在 SYNOX_Libs 的 `docs/site/`）。
- 頁尾最下面一行很小的字（使用者不會注意）：線上網址＋本機路徑＋頁面版本 `<span data-stamp>`。頁面版本＝內容的 sha256 前 10 碼＋日期，
  線上版和本機版一樣＝同一份。改頁面的順序：改本機檔 → `python scripts/page_stamp.py <檔>`（介紹頁用 `scripts/make_landing.py`、安裝教學用 `scripts/build_guide.py`）→ 重新發佈同一個網址。
  介紹頁與安裝教學上的版本、下載連結是組頁面時從 `pyproject.toml` 帶入的：**每次發版都要重組、重新發佈**（[release-playbook.md](release-playbook.md) 第 7 節）。
- `tests/test_artifact_registry.py` 會擋：沒有本機副本、頁尾沒有線上網址、改了內容沒重蓋頁面版本。
- 頁面都要支援手機（360–390px 不能左右滑）與深淺色。
