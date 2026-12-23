---
title: "ADR-206: 依時點決定的設定由呼叫端給定時點，設定函式庫不讀真實時鐘"
tags: [adr, architecture, exporter, testing, ci]
audience: [platform-engineers, contributors]
version: v2.9.0
lang: zh
id: ADR-206
tracking_kind: adr
status: accepted
domain: exporter
created_at: 2026-12-05
updated_at: 2026-12-22
---

# ADR-206: 依時點決定的設定由呼叫端給定時點，設定函式庫不讀真實時鐘

> **Language / 語言：** **中文 (Current)** | [English](./206-configuration-decided-by-an-instant-takes-the-instant-from-its-caller.en.md)

**決策摘要**：threshold-exporter 的設定函式庫 `pkg/config` 不讀真實時鐘。載入設定時要由呼叫端給定時點，沒給（零值）就 panic；真實時鐘只在程式的入口讀。還在讀真實時鐘的測試，由每週一次的 CI 工作找出來：它把 Go 的 `time.Now()` 往未來推，跑全部 Go 測試。

## 狀態

**Accepted**（2026-12-05）

## 背景

設定裡的閾值可以寫 `expires:`：過了那一刻就當作沒寫，改用下一層的值；下面各層都沒有值時，到期的值照舊送出。這件事在載入（合併設定樹）時就決定，所以同一棵樹在不同時點載入，得到的設定可能不同。

函式庫若自己讀真實時鐘，會有兩個問題：

- **同一次執行會用到兩個時點。** 載入讀一次時鐘、之後判斷再讀一次，`expires:` 剛好落在中間時，前後兩步的答案互相矛盾。
- **測試裡會埋下時間炸彈。** 測試以固定時點比對結果，卻以真實時鐘載入設定。真實日期還沒走到 fixture 裡的某個 `expires:` 時兩邊一致；走過之後就每次都紅，與當天改了什麼無關。

## 決策

1. **載入與合併的入口一律要求時點。** 不提供不帶時點的版本，漏給的呼叫端過不了編譯；給了零值就 panic（時點放在輸入結構裡的入口，例如 `BuildFlatConfig`，漏填就是零值），訊息說明要在入口取時點，不退回 `time.Now()`。目錄掃描需要時鐘時（判斷檔案是不是剛改過、量掃描耗時），由呼叫端經掃描選項傳入。每個入口的時點怎麼給，列在 [test-map.md](../internal/test-map.md) 的〈依時點決定的設定：入口與時點〉。
2. **`pkg/config` 由 lint 禁止讀真實時鐘。** golangci-lint 的 forbidigo（禁止呼叫指定名稱的 linter）擋下 `time.Now`、`time.Since`、`time.Until`，測試檔也算；它依型別比對，替 `time` 取別名一樣抓得到。另有一支測試不准以 `nolint` 註解繞過。
3. **真實時鐘只在組合根讀。** 組合根是程式組裝相依物件的地方，只有它知道這次執行代表哪一刻：
   - `da-guard`（讀整棵設定樹、回報問題與實際送出值的命令列工具）每個子命令在入口取一次（收 `--at` 的子命令可以改用指定的時點），載入與之後的判斷都用它。
   - exporter 的 `ConfigManager` 每次重載讀自己的時鐘。預設是真實時鐘，測試在建構時或建構後換成假時鐘。
   - tenant-api 處理寫入或讀取單一租戶設定時，每個請求取一次。租戶清單用快取的快照，在重建快照時取一次；它的 `log-projection` 子命令每次載入取一次。
4. **每週跑一次時鐘位移測試。** CI 複製一份 Go 工具鏈，把複本的 `time.Now()` 往後推，用它跑 repo 裡全部 Go module 的測試。分兩格：往後 398 天（一年多一點，跨過年、月、星期的邊界）與固定的 2080-06-01。複本改寫失敗，或跑測試時用到的不是複本，工作就失敗，不會拿沒有位移的時鐘跑完全部測試還報綠。

不受這條決策約束的：

- **讀取時才判斷的設定。** 排程時段，以及 `_silent_mode`、`_state_maintenance` 的 `expires`，依讀取時傳入的時點判斷，與載入時點無關。讀取函式同樣要求時點，但不檢查零值。
- **不影響設定結果的時間戳**，例如重載耗時的指標，或 `da-parser` 輸出裡的解析時間。

### 範例：時間炸彈長什麼樣

設定樹有兩個檔。租戶 `db-x` 的 `mysql_replication_lag` 寫 10，到 2027-01-01 為止；根目錄預設值是 30：

```yaml {.confd}
# conf.d/_defaults.yaml
defaults:
  mysql_replication_lag: 30
```

```yaml {.confd}
# conf.d/db-x.yaml
tenants:
  db-x:
    mysql_replication_lag:
      default: "10"
      expires: "2027-01-01T00:00:00Z"
```

以 `LoadDirAt` 在某個時點載入，再以 `ResolveAt` 在某個時點讀出 `db-x` 的 `mysql_replication_lag`：

| 載入時點 | 讀出時點 | 值 | `ValidAt(讀出時點)` |
|---|---|---|---|
| 2026-12-31 | 2026-12-31 | 10 | true |
| 2026-12-31 | 2027-01-02 | 10 | false |
| 2027-01-02 | 2027-01-02 | 30 | true |

第二列說明 `expires:` 在載入時就決定了：載入後才走過到期日，值不會變；`ValidAt` 告訴讀者這份設定已經不代表那一刻，要重新載入（exporter 就是這樣做）。

所以，以固定時點 2026-12-31 比對「值是 10」、卻以真實時鐘載入的測試，會在真實日期走過 2027-01-01 之後開始紅。載入與比對用同一個固定時點就不會：

```go
cfg, _, err := config.LoadDirAt(dir, nil, fixedNow) // 沒有不帶時點的 LoadDir
```

## 後果與已知限制

- **每個呼叫端都要自己決定時點。** repo 外若有程式直接引用 `pkg/config`，也一樣。
- **lint 只管 `pkg/config`。** 其他套件的程式與測試仍能讀真實時鐘，因為組合根本來就要讀；那裡的時間炸彈只能靠時鐘位移測試。
- **`ConfigManager` 沒換時鐘就是真實時鐘。** 這讓 exporter 主程式的測試仍可能以真實時鐘載入。若時鐘位移測試在那裡抓到時間炸彈，就改成建構時必須給時鐘。
- **時鐘位移測試是事後抓，只看兩個時點。** 它不在 PR 上跑，而且只抓得到「在那兩個時點之一，載入結果已經與測試比對的值不同」的炸彈。只有一個 `expires:` 的值，到期後結果不再變回來，所以 2080-06-01 之前到期的，下一次週跑就會報；更晚到期的，由往後 398 天那格在到期前約一年報出來。
- **兩個到期之間的窗口不一定抓得到。** 多層各有 `expires:` 時，結果可能變了又變回來。例如租戶值 10 在 2027-01-02 到期、profile（一組可共用的閾值，順位在租戶值之後）的 30 在 2027-01-04 到期、根預設值是 10：以真實時鐘載入的測試只在這兩天之間會紅，而 2028 年與 2080 年載入都得到 10。往後 398 天那格每週往前移一週，所以窗口要在下一次週跑的位移時點之後才結束、而且寬度至少一週，才保證被取樣到。
- **位移上限是 2083-12-31。** Go 的 `httptest` 內建測試憑證在 2084-01-29 到期，推得更遠會讓所有 TLS 測試失敗，與本 repo 的程式無關，所以工具拒絕更晚的目標。上限之後才到期的炸彈抓不到。
- **只有 Go 的 `time.Now()` 會位移。** 核心寫入的檔案修改時間，以及 git、helm、Python 產生的時間戳都是真實時間。因此在位移下，剛寫的檔看起來都像很久沒改；「剛改過的檔要重讀」這個行為改由注入時鐘的單元測試覆蓋。

## 考慮過的替代方案

- **用專用的時點型別取代 `time.Time`。** 例如 `type Instant struct{ t time.Time }`。它擋不住零值：`var x Instant` 一樣寫得出來，仍然需要執行時檢查；多出來的是函式庫與每個呼叫端都要轉換型別。
- **不改 API，只用 lint 禁止呼叫不帶時點的載入函式。** lint 的範圍是寫定的，新的呼叫端（另一個 module、另一種包裝）不在範圍時就漏；沒有這種函式，則每個呼叫端都過不了編譯。
- **以語法形狀找時間炸彈的守衛。** 掃描測試原始碼，找「同一個函式寫了固定時點、又以真實時鐘載入」。它在 PR 上就能擋，也不受到期落在哪一天影響；但看不到跨函式的輔助程式與在別處算出的時點，只是從語法猜。代價是上面「窗口」與「上限之後」兩種炸彈沒有檢查保證攔下。
- **libfaketime。** 它攔截 libc 的時間函式；Go 在 Linux 上不經過 libc 取時間，所以無效。
- **調整 CI 機器的系統時間。** 需要 root，而且影響整台機器：TLS 憑證驗證、快取、git、GitHub 的 token 都依賴正確時間。
- **Linux time namespace。** 只能位移單調時鐘與開機時間，不能位移 `time.Now()` 讀的牆上時間。
- **`testing/synctest`。** 只在 `synctest.Test` 包起來的測試裡換時鐘，要先把每支測試改寫進去；而要找的正是「哪支測試沒想到時間」。
- **禁止 fixture 寫未來日期。** 炸彈不在日期本身，而在載入與比對用了不同的時點；測試還沒到期的行為本來就需要未來日期。

## 實作位置

- 零值檢查：`components/threshold-exporter/app/pkg/config/expiry.go`；零值會 panic 的測試在同目錄的 `must_at_test.go`
- lint：`components/threshold-exporter/app/.golangci.yml`；不准繞過的測試在 `pkg/config/no_clock_nolint_test.go`
- 時鐘位移測試：`.github/workflows/weekly-clock-shift.yaml`、`scripts/ops/go_clock_shift.py`

## 相關

- [test-map.md](../internal/test-map.md)：各入口的時點怎麼給、測試怎麼固定時點
- [#4458](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4458)
