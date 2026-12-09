---
title: "ADR-041: 依時點決定的設定由呼叫端給定時點，設定函式庫不讀真實時鐘"
tags: [adr, architecture, exporter, testing, ci]
audience: [platform-engineers, contributors]
version: v2.10.0
lang: zh
id: ADR-041
tracking_kind: adr
status: accepted
domain: exporter
created_at: 2026-12-05
updated_at: 2026-12-05
---

# ADR-041: 依時點決定的設定由呼叫端給定時點，設定函式庫不讀真實時鐘

> **Language / 語言：** **中文 (Current)** | [English](./041-explicit-instant-for-time-dependent-config.en.md)

## 狀態

✅ **Accepted**（2026-12-05）。下面各件已依序落地：API 變更與 lint 一起落地；時鐘位移測試在其後；它在 main 上第一次通過（往後 398 天與 2080-06-01 兩格皆綠）之後，現有的 go/ast 守衛已刪除。決策各項裡的「目前」指本篇寫下時、落地之前的程式狀態。

## 決策

**threshold-exporter 的設定函式庫（`pkg/config`）裡，結果取決於「現在幾點」的函式一律由呼叫端傳入時點；函式庫自己不讀真實時鐘，沒給時點（零值）就 panic。真實時鐘只在組合根讀一次。另以每週一次的 CI 工作，把 Go 的 `time.Now()` 往未來推，跑全部 Go 測試，抓出還在讀真實時鐘的測試。**

這裡的用語：

- **依時點決定的設定**：設定裡寫了 `expires:` 的閾值值，過了那一刻就當作沒寫，改用下一層的值；下層沒有可用的值（沒寫，或寫的值不被接受）時，到期的值照舊送出。這件事在合併設定樹（載入）時就決定，所以同一棵樹在不同時點載入，得到的設定可能不同。排程時段則是讀出時依傳入的時點判斷，讀出函式（`ResolveAt`）本來就要求時點。
- **組合根**：程式組裝相依物件的入口，也就是 `cmd/*/main.go`、各子命令的進入點、exporter 的 `ConfigManager`、tenant-api 處理請求的入口。只有這裡知道「這次執行代表哪一刻」。
- **時間炸彈**：測試以固定時點比對結果，卻以真實時鐘載入設定。真實時間還沒走到 fixture 裡的某個 `expires:` 時兩邊一致；走過之後兩邊不一致，每次都紅，與當天改了什麼無關。只有一個 `expires:` 時從此一直紅；多層依序到期時，後一次到期可能讓值變回來，測試又轉綠（見下方「兩個到期之間的窗口抓不到」）。

具體分成六件事。

1. **API 層必填時點。** `pkg/config` 只保留帶時點的載入函式：`LoadDirAt`、`LoadDirReportAt`、`LoadDirReportWrittenAt`、`LoadDirFromScanAt`；不帶時點的 `LoadDir`、`LoadDirReport`、`LoadDirReportWritten`、`LoadDirFromScan` 刪除。其中 `LoadDirReport` 原本沒有帶時點的對應版本，新增 `LoadDirReportAt` 取代它。舊名一刪，所有舊呼叫點編譯失敗，遷移由編譯器逐一指出，不靠人記得。合併設定的各個入口（整棵樹的建構、單檔模式、逐租戶合併、exporter 重載時的全量合併）在時點為零值時呼叫同一個檢查、panic 並說明「呼叫端沒給時點」，不再改用 `time.Now()`。逐租戶合併目前有三個匯出的包裝函式，最後都以零值呼叫它（tenant-api 讀取與寫入租戶時用）；它們的簽名加上時點參數、不留零值退路，tenant-api 在請求入口取一次時點傳進去。
2. **`pkg/config` 不准讀真實時鐘，由 lint 擋。** threshold-exporter 的 golangci-lint 設定加上 forbidigo（禁止呼叫指定識別字的 linter），開 `analyze-types`（依型別解析，`import t "time"` 這種別名一樣抓得到），禁止 `time.Now`、`time.Since`、`time.Until`，範圍是 `pkg/config` 底下全部檔案，測試檔也算。另有一支測試在 `pkg/config` 出現 `nolint:forbidigo` 註解時失敗，不讓註解繞過。目錄掃描目前讀真實時鐘的地方（掃描耗時與完成時間的指標、「最近幾秒內改過的檔要重讀」的 mtime 判斷；mtime 是檔案系統記錄的最後修改時間）改由掃描選項注入時鐘；`pkg/config` 測試裡直接讀時鐘的地方改用注入的時鐘或固定時點。
3. **真實時鐘只在組合根讀，而且一次執行只讀一次。** da-guard（讀整棵設定樹、回報問題與實際送出值的命令列工具，與 exporter 共用 `pkg/config`）每個子命令在進入點取一次時點，載入與之後的每個判斷都用它。`severity-dedup` 子命令目前以不帶時點的 `LoadDirFromScan` 載入，改用 `LoadDirFromScanAt`。目前 `compile-custom-alerts` 載入時傳零值（等於函式庫自己讀時鐘），之後判斷 `/metrics` 能不能產生時又讀一次時鐘，兩個時點不同，違反這一條，隨第 1 件事一起改，並補測試。
4. **exporter 的 `ConfigManager` 保留預設的真實時鐘。** `NewConfigManager*` 的簽名不變，建構時裝真實時鐘，測試用 `SetClock` 換成假時鐘。管理器自己是組合根：重載時讀它的時鐘，再把時點傳給函式庫。這表示 `package main` 的測試可以不換時鐘就建管理器、以真實時鐘載入；這類時間炸彈由第 5 件事抓。**改為建構時必填時鐘的觸發條件：第 5 件事在 `package main` 抓到一個時間炸彈。**
5. **每週一次的時鐘位移行為測試。** 新的 CI workflow 以 repo 裡的一支腳本複製一份 Go 的 GOROOT（Go 工具鏈的安裝目錄，標準函式庫的原始碼就在裡面，測試編譯時從這裡編進去）。複本由腳本自己建在 `$TMPDIR` 底下的新目錄並印出路徑，沒有指定輸出路徑的選項。腳本在複本的 `src/time/time.go` 的 `Now()` 裡、`sec, nsec, mono := runtimeNow()` 的下一行加上 `sec += <位移秒數>`。測試以 `GOTOOLCHAIN=local`、複本的 `bin` 排在 `PATH` 最前面、`GOROOT` 指向複本來跑。目標日期晚於 2083-12-31 時腳本拒絕（見「後果與已知限制」）。
   - 矩陣兩格：往後 398 天（一年多一點，跨過年、月、星期的邊界；Debian 的 reproducible-builds 測試在 amd64 與 arm64 上，兩次建置的時鐘就相差 398 天），以及固定的 2080-06-01。既有測試裡寫 2098、2099 年 `expires:` 的 fixture，在 2080 那格還沒到期，不會紅，不需要先改。
   - 範圍是 repo 裡全部 Go module，清單由 `go.mod` 檔推出，不手寫；`go test -timeout 60m`（da-guard 的單一套件本機實測 275 到 506 秒，後者是在時鐘位移下跑的，已接近 `go test` 預設的 10 分鐘，所以放寬到 60 分鐘；CI runner 上的耗時沒有量）。
   - 改寫 `time.go` 的腳本放在 repo 裡、有自己的測試：找不到要插入的那一行（Go 升版改了 `Now()` 的寫法）就失敗，不靜默地以沒位移的時鐘跑完全部測試。workflow 在跑測試前先跑一個小程式，斷言 `time.Now()` 確實落在預期的位移後日期，並檢查 `PATH` 上第一個 `go` 是複本自己的。
   - 只位移牆上時間的秒數；`mono`（單調時鐘讀數）不動。所以兩端都來自 `time.Now()` 的 `time.Since`，以及計時器與逾時（它們走單調時鐘），量的仍是真實經過的時間；一端不是 `time.Now()` 的就不成立，例如目錄掃描以 `time.Since` 量檔案 mtime 到現在多久，核心寫入的 mtime 沒有位移，量出來多了整段位移（見「後果與已知限制」）。
6. **現有的 go/ast 守衛在第 5 件事第一次通過之後退役。** threshold-exporter 原有一支以語法形狀找時間炸彈的測試（`loaddir_wallclock_guard_test.go`，已刪除），檢查 `pkg/config` 以外的測試：同一個函式裡寫了固定時點、又呼叫了不帶時點的載入函式，或建了管理器卻沒換時鐘。第 1 件事落地後前一半自然消失；後一半（真實時鐘的管理器）第 2 件事的 lint 管不到。退役條件是時鐘位移測試在 main 上第一次兩格皆通過，不是位移測試能完全取代守衛：兩個到期之間的窗口它不一定抓得到（只有某次週跑的位移時點落在窗口內才會紅，條件見「後果與已知限制」），2083-12-31 上限之後才到期的則一定抓不到。這兩種形狀是接受的例外：守衛刪除後，PR 上沒有檢查攔截它們，事後也只有前者可能被週跑碰巧取樣到；見「後果與已知限制」。

不受這些規則管的：

- **「還沒決定時點」的零值哨兵。** 解析時以零值表示「這份設定沒有已決定的時點，用讀取時傳入的時點」，它不讀時鐘，不是零值改讀時鐘的退路，保留；lint 或新規則要求時，可以改名讓它與「沒給時點」分得開。
- **與 `expires:` 無關的時間戳。** 例如 `da-parser` 在輸出裡記錄解析時間（`ParsedAt`），不參與任何設定決定。

### 範例：時間炸彈長什麼樣

設定樹兩個檔，租戶 `db-x` 的 `mysql_replication_lag` 寫 10、到 2027-01-01 為止，根目錄預設值是 30：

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

以 `LoadDirAt` 在不同時點載入、再以 `ResolveAt` 在某個時點讀出 `db-x` 的 `mysql_replication_lag`（2026-12-05 在 head 上以一支暫時的測試量得）：

| 載入時點 | 讀出時點 | 值 | `ValidAt(讀出時點)` |
|---|---|---|---|
| 2026-12-31 | 2026-12-31 | 10 | true |
| 2026-12-31 | 2027-01-02 | 10 | false |
| 2027-01-02 | 2027-01-02 | 30 | true |

第二列說明 `expires:` 是在載入時決定的：載入後才讀，值不會變，`ValidAt` 告訴讀者這份設定已經不代表那一刻，要重新載入（exporter 就是這樣做）。所以一支以固定時點 2026-12-31 比對「值是 10」、卻以真實時鐘載入的測試，在真實日期走過 2027-01-01 之後載入得到 30，從此每次都紅。

這條決策之後，測試只能這樣寫，零值時點在執行時 panic：

```go
cfg, _, err := config.LoadDirAt(dir, nil, fixedNow) // 不帶時點的 LoadDir 不存在
```

### 範例：時鐘位移的探針

在 GOROOT 複本的 `Now()` 加上一行 `sec += 398 * 86400` 之後，以那份 GOROOT 執行只印 `time.Now().UTC()` 的小程式（2026-12-05 實測）：

```text
$ date -u +%FT%TZ
2026-12-05T13:14:48Z
$ GOTOOLCHAIN=local GOROOT=<複本> <複本>/bin/go run .
2028-01-07T13:14:49Z
```

## 後果與已知限制

- **對 `pkg/config` 的呼叫端是 breaking change。** 不帶時點的載入函式消失，逐租戶合併的包裝函式多一個時點參數。repo 內的呼叫端（da-guard、exporter、tenant-api）一起改；repo 外若有程式直接引用 `pkg/config`，要跟著改。
- **lint 只管 `pkg/config`。** 函式庫以外的程式與測試（`package main`、da-guard、tenant-api）仍能讀真實時鐘：組合根本來就要讀。這些地方的時間炸彈交給時鐘位移測試，它能抓到的範圍有限，見下面三條；在位移測試第一次通過之前也由 go/ast 守衛擋一部分。
- **時鐘位移測試是事後抓，而且只看兩個時點。** 它每週跑一次、不在 PR 上跑。每一格只在一個時點載入：往後 398 天那格看「該次週跑日期加 398 天」，2080 那格固定看 2080-06-01。某次週跑只抓得到「在它兩個時點之一，載入結果已經和測試比對的值不同」的炸彈；到期晚於兩個時點的，該次抓不到。只有一個 `expires:` 的值，到期後結果就一直不同，所以 2080-06-01 當天或之前、或在該次週跑後 398 天內到期的，該次就會報出來。往後 398 天那格的時點每週往前移一週，所以更晚到期的，會由第一次落在到期前 398 天內的週跑報出來，比一般 CI 變紅早約一年；但前提是那個時點沒超過位移上限（見下方「位移上限是 2083-12-31」）：上限不變的話，2083-12-31 之後才到期的，兩格都抓不到。
- **兩個到期之間的窗口抓不到。** 多層各有 `expires:` 時，結果可能變了又變回來。例如租戶值 10 在 2027-01-02 到期、profile 值 30 在 2027-01-04 到期、根預設值是 10：以 2026-12-31 比對 10、卻以真實時鐘載入的測試，一般 CI 在 2027-01-02 到 2027-01-04 之間載入得到 30 而紅，之後又得到 10 而綠；2026-12-05 跑的兩格（2028-01-07 與 2080-06-01）都已經過了兩次到期，得到的都是 10，不會報（2026-12-05 在 head 上以一支暫時的測試量得）。往後 398 天那格的時點每週往前移一週，所以窗口要在「第一次週跑加 398 天」之後才結束、而且寬度至少一週，才保證會被某次週跑取樣到。這牽動決策第 6 件事：go/ast 守衛依語法形狀判斷、不看到期落在哪一天，它攔得到的窗口型炸彈，位移測試不一定抓得到；就這種形狀而言，位移測試跑過不代表它涵蓋了守衛涵蓋的範圍。
- **位移上限是 2083-12-31。** Go 的 `httptest` 內建測試憑證在 2084-01-29 到期，位移超過就讓所有 TLS 測試失敗，與本 repo 的程式無關，所以腳本拒絕更晚的目標。（更遠到 2157 年之後，牆上時間的秒數放不進同時保存單調時鐘讀數的欄位，Go 1.26 會改傳回沒有單調讀數的 `Time`；這不會壞，2083 的上限也離它很遠。）
- **核心寫入的 mtime 不跟著位移。** 測試寫檔時，mtime 由核心以真實時間記錄，與位移後的 `time.Now()` 相差整段位移，目錄掃描看這些檔一律是「很久沒改」，它們不會走到「最近幾秒內改過的檔要重讀」那一支。測試自己用 `os.Chtimes` 把 mtime 設成取自 `time.Now()` 的值時，那個值已經位移，這一支照樣走得到（例如 `config_tree_scan_test.go` 的 `TestScanDirTree_YoungFileIsReadDespiteMatchingStat`）。位移測不到的是「剛寫的檔被當成最近改過」這件事，這由注入時鐘的單元測試覆蓋。
- **只有 Go 的 `time.Now()` 會位移。** 其他行程產生的時間戳仍是真實時間：git commit 時間，以及 helm、Python 子行程蓋的時間戳；核心寫入的檔案 mtime 也一樣（見上）。Python 寫的工具與測試、以及 Prometheus 規則測試，不受這個位移影響，不在範圍。
- **`ConfigManager` 的預設真實時鐘是刻意留下的。** 它讓 `package main` 的測試仍可能以真實時鐘載入；觸發條件見決策第 4 件事。

## 考慮過的替代方案

- **用一個專用的時點型別取代 `time.Time`。** 例如 `type Instant struct{ t time.Time }`，由建構函式產生。它擋不住零值：`var x Instant` 或 `Instant{}` 一樣寫得出零值、傳得進去，未匯出的欄位只擋得住呼叫端從外面填欄位，所以仍然需要執行時的檢查。它換來的是讀者看型別就知道要給時點；代價是函式庫與每個呼叫端都要在 `time.Time` 與新型別之間轉換。既然零值兩種做法都要靠執行時檢查，`time.Time` 加上 panic 與 lint 得到的保證相同。
- **不改 API，只加 lint。** 保留不帶時點的載入函式，靠 lint 禁止在測試裡呼叫它。lint 的範圍由路徑或規則寫定，新的呼叫端（另一個 module、另一種包裝）不在範圍時就漏；刪掉函式則讓每個呼叫端都過不了編譯，沒有範圍可漏。
- **libfaketime。** 以 `LD_PRELOAD` 攔截 libc 的時間函式。Go 在 Linux 上不經過 libc 取時間（runtime 直接經 vDSO 呼叫 `clock_gettime`；vDSO 是核心映射進每個行程、讓取時間不必進核心的一小段程式碼），所以對 Go 無效。
- **調整 CI runner 的系統時間。** 需要 root，影響整台機器：TLS 憑證驗證、快取、git、GitHub 的 token 都依賴正確時間，跑到一半就會壞；也無法在同一台機器上平行跑兩種位移。
- **Linux time namespace。** 只能位移 `CLOCK_MONOTONIC` 與 `CLOCK_BOOTTIME`，不能位移 `CLOCK_REALTIME`，而 `time.Now()` 的牆上時間讀的是後者。
- **`testing/synctest`。** 只在 `synctest.Test` 包起來的測試裡換時鐘，起點固定在 2000-01-01；要抓既有的時間炸彈，就得先把每支測試改寫進去，而要找的正是「哪支測試沒想到時間」。
- **禁止 fixture 寫未來日期。** 炸彈不在日期本身，而在載入與比對用了不同的時點；以固定時點載入的測試寫 2099 年完全正確，而測試 `expires:` 還沒到期的行為本來就需要未來日期。
- **把 go/ast 守衛當成長期做法。** 它以語法形狀猜「這個函式有固定時點、又以真實時鐘載入」，看不到跨兩層以上的輔助函式、在別處算出的時點、以 `GetConfig()` 讀出再比對的管理器，以及 `pkg/config` 自己的測試。判斷應該在型別與執行時，而不是在語法上猜。

## 實作位置

- 載入函式：`components/threshold-exporter/app/pkg/config/loaddir.go`；零值改讀時鐘的幾處：同目錄的 `expiry.go`、`merge_tenant.go`、`flat_build.go`；目錄掃描讀時鐘的地方：`tree_scan.go`。
- lint 設定：`components/threshold-exporter/app/.golangci.yml`（forbidigo 的寫法參照 `components/tenant-api/.golangci.yml`）。
- 組合根：`components/threshold-exporter/app/config.go`（`ConfigManager`）、`components/threshold-exporter/app/cmd/*/`。
- 已退役（刪除）的守衛：`components/threshold-exporter/app/loaddir_wallclock_guard_test.go`。

## 相關

- [#4458](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4458)
