# ADR 0057：官方簽章驗過的工具，信任直接用「核心」，不讓使用者選

- 日期：2026-12-08
- 狀態：已實作（分支 `claude/exciting-hawking-d1ik9u`）
- 相關：[0028](0028-pack-signatures-official-badge.md)（簽章與「✅ 官方」標章）、[0030](0030-tool-registration-index.md)（官方簽章＝可信）、PERM-2（trust 寫進 packs.lock）

## 背景

安裝報告最上面已經寫「✅ 官方：SYNOX 驗過擁有者的簽章」，下面卻還有一格「🔑 信任」要使用者在「核心」與「第三方」之間選，
而且預設是第三方。擁有者的回饋：既然都知道是官方的，為什麼還要讓人選？不會寫程式的人看不懂兩個選項的差別，只會被嚇到或亂選。

## 決定

1. 簽章驗出 `official`（`signing.OFFICIAL`，鑰匙在 `OFFICIAL_PACK_PUBLIC_KEYS`）而且**沒有明確選 trust** → 裝成 `core`
   （`admin.official_trust`；`install_staged`、`upgrade.upgrade_staged` 與升級報告都走它）。
2. 安裝報告多三欄：`trust_fixed: true`、`trust_default: "core"`、`trust_fixed_text`。網頁不畫下拉選單，只寫一行
   「🔑 信任：核心（core）：官方簽章驗過，SYNOX 自動用核心，不用你選」；終端機的報告同一行。
3. 明確選了（終端機 `--trust third-party`）照選的：想更保守的人還是可以。
4. 不是官方（作者簽章、沒有簽章）的照舊：要使用者選，預設 `third-party`。被改過（invalid）的本來就拒裝。

## 為什麼安全

信任來自 SYNOX 自己驗出來的簽章（檔案的每一個 sha256＋Ed25519），不是工具自己寫的字；工具改不了這個結果。
ADR 0030 已經把官方簽章當成可信（`agent.always` 只放行官方或 core）。這裡只是讓畫面跟這個事實一致，沒有放寬任何別的檢查：
靜態掃描、T2 發行者確認、標記警告（官方＋警告照舊拒裝，ADR 0041）都照舊。

## 資料格式

`packs.lock` 不變（trust 本來就存 `core`／`third-party`）；安裝報告多的三欄是給畫面看的，不持久化。
