---
title: "螢幕閱讀器驗收"
audience: [contributors, maintainers]
lang: zh
---

# 螢幕閱讀器驗收

> 用真的螢幕閱讀器聽 portal 的四個主要流程，約 30 分鐘。GA 前，或這些流程的操作方式改過之後做。

## 誰檢查什麼

| 方式 | 螢幕閱讀器與瀏覽器 | 何時 |
|---|---|---|
| 自動：[`screen-reader.yaml`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/.github/workflows/screen-reader.yaml) | Windows 的 NVDA 配 Chromium、macOS 的 VoiceOver 配 WebKit | 每週三，也可以手動執行 |
| 真人：照本頁 | Windows 的 NVDA 配 Chrome | GA 前 |

自動測試只確認關鍵句有念出來，聽不出順序怪、太囉嗦或聽不懂，所以不能取代真人。

**沒驗過的**：VoiceOver 沒有真人聽過，只有 macOS 雲端機上的播報紀錄；紀錄用的是 WebKit，不是 Safari。

## 準備

1. 在 Windows 安裝 [NVDA](https://www.nvaccess.org/download/) 與 Chrome。
2. 在 WSL2 的 repo 根目錄啟動。它提供 portal 和一份假的租戶資料，不會改到任何真的設定：

   ```bash
   make portal-build
   node tests/e2e/screen-reader/server.mjs
   ```

3. 在 Windows 用 Chrome 的無痕視窗開 `http://localhost:8080/interactive/`，右上角的語言按鈕顯示「EN」就按它，切到英文；顯示「中文」表示已經是英文，不用按。下表寫的是英文介面的句子。
4. 按 `Ctrl+Alt+N` 啟動 NVDA。開它的語音檢視器（`NVDA+N` → 工具 → 語音檢視器），念過的句子會留在上面。

NVDA 自己補的字，例如「按鈕」「已核取」「標題」，用的是 NVDA 介面的語言，中文英文都對。頁面上的句子才要和右欄一致。

常用按鍵（`NVDA` 鍵預設是 `Insert`）：

| 按鍵 | 作用 |
|---|---|
| `Tab`、`Shift+Tab` | 下一個、上一個可操作的項目 |
| `H` | 下一個標題 |
| `↓` | 往下念一行 |
| `NVDA+Space` | 切換瀏覽與輸入模式；按字母鍵沒反應時用 |
| `Ctrl` | 停止目前的播報 |
| `NVDA+Q` | 關閉 NVDA |

## 聽四個流程

全程不看滑鼠、只用鍵盤。每一步聽兩件事：有沒有念出右欄的句子，以及念完之後知不知道自己在哪、下一步能做什麼。

### 1. 首頁

| 做什麼 | 應該聽到 |
|---|---|
| 選「Tenant」角色，按 `Enter` | 接著按 `Tab`，可以走到 Change role 與這個角色的工具 |
| 在「Change role」按 `Enter` | START WITH YOUR ROLE |

### 2. 入門精靈

從首頁的「All tools」打開 Getting Started Wizard。

| 做什麼 | 應該聽到 |
|---|---|
| 選「Platform engineer」 | What do you want to get done? |
| 選「Deploy the platform from scratch」 | 再念一次這個目標，作為新步驟的標題 |
| 在第一個步驟的核取方塊按 `Space` | NVDA 說它已勾選（英文版念 checked） |
| 在「Start over」按 `Enter` | What is your role? |

### 3. 租戶管理器

從首頁的「All tools」打開 Tenant Manager。

| 做什麼 | 應該聽到 |
|---|---|
| 按幾次 `H` | 頁名、群組、每個租戶的名稱 |
| 搜尋欄輸入 `beta` | 1 tenant listed |
| 改成 `zzz` | 0 tenants listed |
| 改成 `error` | The search failed (HTTP 500)… |
| 改成 `busy`（重新整理前只會出現一次） | API rate limit hit…；約 4 秒後自動重試，念 3 tenants listed，再做下一步 |
| 在「Select alpha」按 `Space` | Selected: 1 tenant |
| 在「Maintenance mode」按 `Enter` | 對話框的名稱 Maintenance mode |
| 結束時間改成過去 | The end must be in the future |
| 改回未來的時間，按「Apply」 | Applied. It takes effect… |
| 按 `Esc` | 回到 Maintenance mode 按鈕 |

### 4. Federation token 對話框

接著上一步，alpha 還是選取的狀態。

| 做什麼 | 應該聽到 |
|---|---|
| 在「Federation tokens」按 `Enter` | 對話框的名稱 Federation tokens — alpha |
| 說明輸入 `refuse`，按「Issue」 | You lack the permission… |
| 說明改成別的字，按「Issue」 | This is the only time the token is shown… |
| 直接按 `Esc` | The token is still on screen… |
| 按「I have saved it」 | Federation tokens — alpha |
| 到 tok-1 的「Revoke」按 `Enter` | Revoke tok-1?… |
| 按 `Shift+Tab` 到「Confirm revoke」（它在 Cancel 前面），按 `Enter` | Revoked tok-1… |
| 按 `Esc` | 回到 Federation tokens 按鈕 |

## 記下結果

把下面這段填好，貼到追蹤的 issue。沒有問題的流程寫「通過」就好；有問題的每一項另外開 issue。

```text
日期、NVDA 版本、Chrome 版本：
1. 首頁：
2. 入門精靈：
3. 租戶管理器：
4. Federation token：
有問題的步驟：做了什麼／聽到什麼／應該聽到什麼
```

沒念出來是錯誤。念得囉嗦或不順，是用字問題。
