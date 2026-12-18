# ADR 0066：工具提供的額度查詢（quota oracle）接點

- 日期：2026-12-18
- 狀態：已實作（分支 `claude/quota-oracle-hook`）；真機待驗。
- 號碼：開發分支上原本叫 0060；dev 的 0057–0062 先進來，合併時改成 0066（0063–0066 一起往後移，引用全部跟著改）
- 取代：[0065](0065-deferred-recovery-and-catch-up.md) §2（核心內建的用量查詢與設定 `agent.deferred_usage_tool`，從沒發佈過）。
- 相關：[0053](0053-deferred-ai-work.md)（延後佇列、「探測不丟資料」）、[0025](0025-guard-core-and-stepup.md)（來源）、
  [0024](0024-tool-apps-services.md)（`pack.app_read` 這種「宣告＋登記」的寫法）、[0064](0064-child-process-lifecycle.md)（子程序）。

## 背景

0065 §2 讓核心直接執行某一個外部專案的用量查詢（設定填它的資料夾，核心組它的 argv、讀它的 JSON）。這違反兩條規則：
**SYNOX 本體不再收工具**（AGENTS.md），以及外部程式該經工具（pack）與 SDK 的機器跑。擁有者決定：核心只開一個**通用的接點**，
「怎麼查某一家的額度」由工具提供；擁有者已經有的那個工具（工具庫裡的一個 pack，它本來就會查額度）登記上來就好。

## 決定

### §1 合約（pack.json＋SDK 0.2.7）

```json
"quota": {"sources": ["claude_code"]}
```

- 只收 `kind=python`。`sources`：這個工具查得到哪些 AI 來源的額度，名字是
  `claude_code`、`anthropic`、`openai`、`gemini`、`openai_compat`、`local`（`manifest.QUOTA_SOURCES`）；不空、不重複。
- 安裝時（strict）寫錯＝拒裝；載入時寫壞的當作沒寫（記 log，工具其他部分照常）。舊版 SYNOX 不認得這個欄位＝忽略。
- 工具在 `install(app, pack)` 裡登記：`pack.quota_oracle(fn)`；pack.json 沒宣告就叫＝`ValueError`（跟 `app_read` 一樣，載入失敗、看得到原因）。
  要同時支援舊版 SYNOX 的工具用 `getattr(pack, "quota_oracle", None)` 先看有沒有。
- `fn(user) → dict`，`user`＝擁有者（額度是這台電腦上那個 AI 來源的，設定照工具自己的 `pack.store.of(user)` 讀）：

| 鍵 | 型別 | 意思 |
|---|---|---|
| `limited` | 布林（必填） | 現在用完了嗎 |
| `wait_s` | 數字（選填） | 還要幾秒恢復；0～8 天，超出＝不知道 |
| `reset_at` | 帶時區的 ISO 8601 或 epoch 秒（選填，沒有 `wait_s` 才看） | 幾點恢復；沒時區＝不知道（不猜） |
| `percent` | 0～100（選填） | 用了幾 %，只給畫面看 |

其他鍵一律忽略；**沒有任何字串會被顯示、記錄或交給 AI**（畫面上的名字用 manifest 的標題，問不到的原因是 SYNOX 自己的字）。

`SDK_VERSION` 0.2.6 → **0.2.7**（開發時是 0.2.5 → 0.2.6；dev 的 0061 先用了 0.2.6，合併時改成 0.2.7）：只加不改（[sdk.md](../sdk.md)「SDK 版本」）；`requires.sdk` 的範圍不用動。

### §2 誰會被問

延後佇列（`agent/deferred.py` 的 `Releaser`）每次要探測 AI 之前，由 `agent/quota.py` 的 `Oracles` 找：
這次**載入成功**的工具（`app.extras["synox_packs"]`：擁有者經安裝頁裝的、有鎖、啟用、沒被拒）、`quota.sources` 有目前主要來源的種類
（`quota.source_kind`：Claude Code／本地／API 金鑰的 kind；備援包著的看主要來源；認不出＝不問）、install 裡真的登記了函式；
叫之前再對一次鎖（`tampered_since_load`，檔案被改過＝不問）。有好幾個時問第一個（照載入順序）。

### §3 怎麼叫

- 來源是 `system`（`Origin("system", 0, surface="quota")`），在一條有名字的 daemon 執行緒裡、`CALL_TIMEOUT`（45 秒）逾時；
  逾時的那一次還沒回來之前，同一個工具不再叫（不疊執行緒，0065 §5 同一個道理）。
- 工具自己要開外部程式時照 SDK 的規矩走 `app.jobs`（JobRunner：argv 陣列、不開 shell、有逾時、逾時殺整棵樹）；逾時要比 45 秒短。
- 丟例外、逾時、回的東西看不懂＝當作沒問到：照原本的探測走，原因只寫在主控面板（`GET /api/runtime/status` 的 `ai.deferred.quota`）。

### §4 結果只會讓 SYNOX「晚一點再試」

- `limited: false`：照常**真的探測一次**，過了才放（跟以前一樣不只信它）。
- `limited: true`：這次不叫 AI，算一次探測失敗；下一次看＝它說的恢復時間（＋最多 2 分鐘抖動），不知道時間＝照退避；期限照 0065 §1 延長。
- **連續靠它跳過真的探測最多 `MAX_SKIP_S`（6 小時）**：到了一定真的探測一次（叫得動就放），之後重新算。
  所以說謊、壞掉的工具最多讓事情晚幾個小時做，**不能讓 SYNOX 不經真的探測就放出排著的事，也不能一直拖到期限把佇列收掉**。
- 這不是權限判斷：權限仍然只有 `policy.decide`／`ai_decision`；額度查詢不是指令、不給 AI 用、不出現在工具清單。

## 為什麼不選別的

- **核心內建某一家的查詢（0065 §2 的做法）**：核心要認得外部專案的資料夾結構與輸出格式；換一家就要改核心。
- **照 `health.check` 宣告一個唯讀指令、核心去跑它**：python 工具的指令只會送字給人，沒有結構化的回傳；要讀數字就得解析字，
  而且指令會出現在 `/help`、AI 的工具清單（要另外藏）。函式登記更小、更好測。kind=cli／mcp 之後真的需要再加（可以讀 JSON 信封）。
- **說「用完了」就一直等到它說的時間**：說謊的工具能把事情拖到期限、讓佇列被收掉；所以加 6 小時的上限。

## 已知代價與不做

- 只有 kind=python 的工具能提供；只在延後佇列的探測用（P6「快用完了就少叫 AI」還是提案）。
- 6 小時上限代表真的週額度用完時，每 6 小時會多一次真的探測（失敗的探測不花額度）。

## 測試怎麼守

`tests/test_quota_oracle.py`（假工具、假 AI、假時鐘）：宣告檢查（安裝拒、載入忽略、沒宣告就登記＝載入失敗）、`normalize` 只讀資料、
說用完了＝不探測等到時間、說還有＝仍探測（探測失敗佇列不動）、例外／逾時／垃圾＝照常探測且不疊執行緒、說謊的工具 6 小時內一定真的探測、
來源不對／沒登記／停用／沒鎖／被改過的不問、來源是 system、舊的設定鍵只提醒不擋。

## 待實測（要擁有者的真機）

- 裝一個提供額度查詢的工具（例如工具庫的 Claude 重置計時工具）、主要來源是 Claude Code：額度用完時主控頁寫「額度還沒恢復（額度查詢工具說的…）」、
  沒有跳出黑色視窗、恢復後 2～3 分鐘內接著做；把工具停用或設定弄壞，其他照舊。
