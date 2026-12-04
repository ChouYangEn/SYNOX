# SYNOX 實驗室紀錄（docs/lab）

本地模型、VLM、訂閱登入的調查、測試紀錄與設計（2026-11-13 起）。先讀 HANDOFF-2026-11-13-round2.md。這些是實驗紀錄，不是產品文件；全部使用假資料。

| 文件 | 內容 |
|---|---|
| [HANDOFF-2026-11-13.md](HANDOFF-2026-11-13.md) | **先讀這份**：這一輪做了什麼、在哪、還沒做什麼、要你決定什麼 |
| [HANDOFF-2026-11-13-round2.md](HANDOFF-2026-11-13-round2.md) | **第二輪（先讀這份）**：local 平台、虛假完成閘門、小模型 harness、VLM 都已合進 dev；沒驗證的事與測試方法 |
| [research/](research/) | 中國團隊小模型 harness 技術研究（HTML 交接書＋摘要） |
| [2026-11-13-local-llm-ollama-test-record.md](2026-11-13-local-llm-ollama-test-record.md) | 本地模型（Ollama）接 SYNOX harness 的測試紀錄 |
| [2026-11-13-vlm-vision-design.md](2026-11-13-vlm-vision-design.md) | VLM（看圖）接進 harness 的設計（含本地實測） |
| [2026-11-13-subscription-login-research.md](2026-11-13-subscription-login-research.md) | 各家訂閱登入調查、`ntu_easy_llm` 結構確認 |
| [tools/local-llm-live/](tools/local-llm-live/) | 對真的 Ollama 跑 SYNOX AgentLoop 的測試腳本與原始結果 |
| [discussions/](discussions/) | 沙盒／容器的設計討論（2026-11-10）：為什麼、比較表、階段 S0–S8，與實作 how-to（原 `docs/discussions/`） |
| [2026-11-13-ecosystem-security-research.md](2026-11-13-ecosystem-security-research.md) | 接上 OpenClaw／Hermes 等生態、市集、沙盒與安全的研究（35 題擁有者決定在第七節，2026-11-16 已答） |
| [2026-11-13-ecosystem-implementation-plan.md](2026-11-13-ecosystem-implementation-plan.md) | 上面那份的實作計畫；設計在 [adr/0022](../adr/0022-ecosystem-bridge-and-sandbox.md)（已採用，附擁有者修正 O1（設計中）：所有來源一律可以安裝、一律顯示安全提醒）；第零節是核准後的現況 |
| [PROMPT-ecosystem-bridge-and-sandbox.md](PROMPT-ecosystem-bridge-and-sandbox.md) | 生態接入與沙盒的完整任務書（分階段、兩道關卡）；第 0 節是現況與下一步 |
| [2026-11-16-security-hotfix-audit.md](2026-11-16-security-hotfix-audit.md) | 安裝／載入／畫面信任面的稽核（2026-11-16）：發現清單（嚴重度、哪一行、修了沒）、修法、沒修的理由、沒驗證的事；設計在 [adr/0028](../adr/0028-pack-signatures-official-badge.md) |
| [2026-11-14-tool-apps-implementation-plan.md](2026-11-14-tool-apps-implementation-plan.md) | 工具服務（每個工具自己的完整網頁）的實作計畫：合約、八個工作包、只有擁有者能做的真機驗收；設計在 [adr/0024](../adr/0024-tool-apps-services.md)（提案） |
| [2026-11-14-stepup-remote-plan.md](2026-11-14-stepup-remote-plan.md) | 門禁核心、手機驗證器、手機入口的實作計畫（S1–S15，含工具服務的八包）；設計在 [adr/0025](../adr/0025-guard-core-and-stepup.md)、[adr/0026](../adr/0026-remote-tool-apps.md) |

> 這些檔案原本在本機專案 維護者的私有文件庫，2026-11-13 併入 SYNOX 的 docs/lab（路徑已改成 <HOME> 佔位）。文中提到「維護者的私有文件庫」「尚未 push」的地方是搬進來之前的狀態。

> **改名（2026-11-13）**：文中的 `openai_login` 已改名為 [ChatGPTLogin](https://github.com/ChouYangEn/ChatGPTLogin)（套件 `chatgpt_login`），`copilot_login` 已改名為 [GithubCopilotLogin](https://github.com/ChouYangEn/GithubCopilotLogin)（套件 `github_copilot_login`），兩個都已推上 GitHub；文中「本機 git、無 origin」是改名前的狀態。

- 待開的 issue 內容（尚未驗證的項目）：[issues-to-open.md](issues-to-open.md)
