---
title: "ADR-109: 告警規則的故障注入驗證：遷移驗證，也是出貨 rule pack 的回歸量測"
tags: [adr, migration, victoriametrics, validation]
audience: [platform-engineers, contributors]
version: v2.9.0
lang: zh
id: ADR-109
tracking_kind: adr
status: accepted
domain: rule-packs
created_at: 2026-07-04
updated_at: 2026-12-25
---
# ADR-109: 告警規則的故障注入驗證：遷移驗證，也是出貨 rule pack 的回歸量測

> **Language / 語言：** **中文 (Current)** | [English](./109-fault-injection-validation-of-alert-rules.en.md)

## 狀態

**Accepted**（2026-07-19）

## 決策摘要

要知道一組告警規則「該叫的時候會不會叫」，就對它注入已知故障的指標波形，量它接住多少（catch-rate）。對照答案是**製造**的：波形由沒看過規則的人依真實故障行為寫出，不可從規則閾值反推。這套方法有兩個用途：把告警從別的系統搬過來時驗證新規則，以及在每支 PR 上量測出貨的 Oracle、DB2、Kubernetes rule pack 有沒有變差。就算全部接住，結論也只涵蓋注入過的故障，不能單獨當作「可以切換」的依據。

## 名詞

- **來源系統**：要退役的舊告警系統，例如 Splunk 的 scheduled search（排程執行一段查詢、結果符合條件就發告警；存下來的設定叫 **saved-search**）。
- **VM**：VictoriaMetrics，時序資料庫；**vmsingle** 是它的單機版。**vmalert** 是它的規則評估元件，`vmalert -replay` 對一段已寫入的資料重跑規則，把開火結果寫回資料庫。
- **`ALERTS`**：規則開火時寫進時序資料庫的指標，每條開火中的告警一條 series，還沒經過 Alertmanager 的分組、抑制與靜音。
- **catch-rate**：注入的必叫故障中，規則接住的比例。**漏報（FN）** 是該叫沒叫，**誤報（FP）** 是不該叫卻叫了。
- **波形**：某個指標在某種故障下的時間序列形狀，例如表空間在半小時內從 42% 爬到 96%。**波形庫**是一組這樣的描述，寫成 YAML。
- **變體**：同一個故障產生的一種波形，例如疊加雜訊的那一種。**fan-out** 是同一個故障同時出現在多條 series 上。
- **SME**：領域專家，例如 DBA。
- **DTW（dynamic time warping）**：比對兩條時間序列形狀是否相似的演算法，容許時間軸伸縮。
- **passive soak**：新規則接上真實流量、只觀察不接管告警的並行期。

## 背景

告警從排程查詢系統搬到 VM 時，遷移方常拿不到兩樣東西：來源規則原文（常被視為敏感資料）與來源系統的歷史開火紀錄。兩樣都缺時，新規則沒有獨立的對照答案：

- **拿新規則驗新規則是循環論證。** 靜態檢查找得到語法差異、沒有接收者的路由，證明不了規則接得住故障。
- **追求與舊系統完全一致是錯的目標。** 舊閾值配合舊系統的取樣方式調出來，排程間隔、跳過的排程、索引延遲都內化在數字裡；取樣更精確的規則去對齊它，會造成大量誤報。

平台自己出貨的 rule pack 有同樣的問題：語法檢查與單元測試只證明規則照寫的方式運作，不證明它對真實的故障樣貌會響；改一個 `for:` 或一段運算式，也看不出偵測能力變好還是變壞。

兩邊的出路相同：對照答案觀測不到，但可以製造。注入已知故障，看規則有沒有偵測到，是混沌工程的做法。

## 決策

### 1. 驗證「接不接得住」，不驗「是否等價」

驗證的問題是「這組規則有沒有接住該接的故障」，不是「是否逐條等於舊規則」。同一套工具（`waveform_compile.py`、`inject_waveform.py`、`waveform_score.py`）用在兩處，判定方式不同：

| | 遷移驗證 | 出貨 rule pack 的回歸量測 |
|---|---|---|
| 受測規則（下稱候選規則） | 遷移方轉換後的規則 | `candidate-{oracle,db2,k8s}.rules.yaml`：出貨告警的條件直接寫在原始指標上的版本 |
| 波形 | 遷移方的 SME 提供，不進 repo | `tests/rulepacks/reference-validation/` 的故障庫與良性庫，依公開的廠商文件與領域知識撰寫 |
| 何時跑 | 切換前，在遷移方的隔離環境 | 每支 PR，CI 的 `Lint Rule Packs` 工作 |
| 判定 | 漏報為 0 才通過 | 每條注入序列的結果要與 `outcome-baseline.yaml` 逐筆相同，不同就失敗；已知的漏接留在紀錄裡並寫明原因 |

回歸量測不要求漏報為 0，因為它問的是「這次改動有沒有改變偵測行為」。已知漏接不再發生時，留著的原因條目也會讓測試失敗，紀錄因此不會過期。

漏報是硬門檻，誤報是軟門檻。計分器不計算誤報；回歸量測把良性庫的每條序列也記進紀錄，良性波形多響了哪條告警，一樣會被指出來。

代價是**無法證明新舊一模一樣**；變更管理若硬性要求證明等價，這條路滿足不了。**合規類告警不在 catch-rate 範圍內**：catch-rate 證明不了「沒有產生新的盲區」，稽核日誌、SOC 2、PCI 這類告警所對應的故障類別（波形的 `fault_class`，不是告警名稱）在容差檔的 `carve_outs` 列出、排除在分母外，改由兩個人各自審查規則邏輯。

### 2. 對照答案用製造的：注入故障波形

把故障會產生的指標波形寫進一台隔離的 VM，對候選規則重跑，記錄哪些告警開火、何時開火。

**波形不可從規則閾值反推。** 先看閾值、再造一條會踩過它的波形，「規則踩了、所以通過」毫無資訊。所以波形參數由**沒有參與撰寫或轉換規則的人**，在沒看過規則的情況下提供；波形庫的 `independent_of_rule_conversion` 不是 `true` 時，編譯器拒收。

**波形要帶真實的雜訊與時間軸擾動。** 乾淨波形會高估 catch-rate：貼近閾值震盪的訊號會不斷讓 `for:`（條件要連續成立多久才開火）的計時歸零，單一 series 也驗不到多 series 的行為。所以每個故障除了原波形，一律再產生三種變體：疊加日常雜訊；故障期間掉回正常水位的震盪；多 series 同時出現（fan-out）。SME 說不會掉回時仍然產生震盪，但只當探針：回報結果、不影響判定。布林指標沒有雜訊可加，前兩種換成反覆跳動與故障一開始資料就停止。波形庫還能宣告時間戳抖動、漏抓、尾端停止回報，因為排程查詢與串流評估的差異多半出在時間軸上。

**SME 填問卷，不必懂取樣。** 範本 `scripts/tools/dx/waveform_pack_template.yaml` 問的是正常水位、故障水位、惡化多快、持續多久、日常抖動多大、會不會暫時掉回、故障當下還有沒有數據、半夜發生要不要被叫醒。非布林指標沒填日常抖動，編譯器退回給 SME。

代價：製造的答案只涵蓋注得出來的已知故障，碰不到長尾（見第 8 節）。

### 3. 沿用 vmalert 重放設施，不做真故障注入

寫入、重放與查詢沿用既有的測試設施 `tests/rulepacks/vm_harness.py`，不用 chaos-mesh（Kubernetes 上的故障注入工具）讓真的元件出故障。好處是影響範圍小、可重現；代價是涵蓋不到 exporter 層的失效：故障時 exporter 到底有沒有送出那個指標。

時間比對只做「時間窗內的事件集合比對」，不做事件關聯引擎。比對的誤判多到需要一直加規則時，停止優化自建的比對，改評估現成平台。

### 4. 三個平面，各用各的方法

| 平面 | 問的問題 | 方法 | 誰負責 |
|---|---|---|---|
| 決策 | 故障有沒有被叫出來 | 注入波形，看該響的有沒有響、不該響的有沒有響 | 本篇 |
| 資料 | 指標有沒有被忠實重現 | DTW | 遷移方自管 |
| 內容 | annotation 與標籤有沒有正確渲染 | promtool 與 vmalert-tool 的規則單元測試 | 既有測試 |

告警是離散事件，指標是連續訊號；DTW 比對形狀，回答不了「該叫的有沒有叫」。內容平面也不能省：接住了但 annotation 渲染錯，維運上一樣是災難。

### 5. 時間容差逐告警類別訂，先鎖預設天花板

故障結束後多久內開火還算接住，依告警類別訂，不用一個全域的時間窗。容差很容易被操弄：把 5 分鐘放寬到 15 分鐘，漏報就變成「晚但接住」。所以先依嚴重度訂好**天花板矩陣**，數值由該案的服務水準目標（SLO）與平均回應時間（MTTA）推出，並在看到任何差異**之前**鎖定；只有預設值不適用的類別才另外協商，訂容差的人不能是執行遷移的工程師；每筆例外都留下理由與核准人。

容差檔就是這個形狀：`defaults` 是嚴重度對天花板的矩陣，`overrides` 是逐類例外，每筆必帶 `justification` 與 `approved_by`。例外超過它宣告的嚴重度的天花板時，計分器以結束碼 2 拒絕。開火晚於天花板一律算漏報。

### 6. 用 saved-search 的排程設定預測誤報

這一節只適用於從 Splunk 遷移，由人做，repo 裡沒有對應的工具。saved-search 的排程（`cron_schedule`）、去重（`alert.suppress`）、嚴重度（`alert.severity`）、查詢時間窗（`dispatch.earliest_time`／`dispatch.latest_time`）與查詢本身是分開的欄位，查詢不能提供時仍可能要得到。用它們預測新規則會在哪裡大量誤報，據此決定哪些規則要重訂閾值；閾值不照搬舊系統，在並行期重新訂。代價：看不到查詢，只能預測傾向，不能精算。

### 7. 範圍：只量規則開火層

**量測點是 `ALERTS`，不是通知送達。** Alertmanager 的分組、抑制、靜音若設錯，可能 catch-rate 100%、值班卻收不到通知。這套工具不宣稱驗證了通知送達，也不驗波形是否忠實重現（資料平面由遷移方用 DTW 自管），它**假設**指標會如實送出。

**對帳單位：門檻以（故障, 變體）計。** 每個故障的每個必叫變體各算一個，fan-out 的每條 series 也各算一個，任何一個沒接住就不通過。只按故障計會讓乾淨的原波形蓋掉其他變體的漏接。

計分器另外揭露兩組數字，都不影響判定：

- **按「故障事件 × 告警類別」計的接住比率。** 事件是一份報告裡一次注入的故障，含它的全部變體；類別是歸因到它的告警名稱，在容差內外開火都算。某類別在該事件的任一變體上於容差內開火，這個配對就算接住；完全沒有告警的事件算一個沒接住的配對。只計有計分的必叫變體。它貼近來源系統「一次查詢一個告警」的口徑，方便和遷移方對照。
- **每條 series 的告警數**，與注入的 fan-out series 數。大於 1 代表同一條 series 觸發了多筆告警（例如 warning 與 critical 都響），收斂要靠抑制規則。

把多條 series 聚合成一筆的規則會拿掉區分 series 的標籤，告警歸不回是哪個故障。報告裡有這種告警時，沒接住的必叫變體記為**判不出來（indeterminate）**，整體判定不會是通過。確認是固定雜訊的告警可以寫進容差檔的 `ignored_unattributed`，這些變體就改記為漏報。

### 8. 防止誤判可以切換的護欄

最嚴重的失效是：報告說「守住了」→ 遷移方退役來源系統（不可逆）→ 真的故障漏掉。四道護欄：

1. **漏報為 0 是硬門檻，但只針對注入的故障。** 對沒注入的長尾零保證，不要讀成「生產環境零漏報」。它的效力依賴第 5 節的天花板。
2. **永不宣稱等價，沒驗的範圍要明列。** 每份報告都帶範圍聲明，JSON 報告的 `scope.not_covered` 逐項列出沒涵蓋的部分；從分母排除的變體也都計數列出。
3. **注入與 passive soak 都通過之前，不得判定「可以切換」。** passive soak 還沒有工具，所以這套工具單獨給不出這個結論，這是刻意的。
4. **不准把「工具壞了」當成「接住了」或「沒接住」。** vmalert 不存在、VM 連不上、注入的樣本不在場，一律以結束碼 2 停下；每次重放另帶一條必定開火的規則，證明整條鏈路是通的。

### 範例一：注入一個磁碟爬滿的故障

波形庫（工具自測用的假指標，所以指令帶 `--allow-selftest`）：

```yaml {.quote src="tests/dx/fixtures/waveform/selftest_disk_used_percent.yaml"}
  - description: "自測用：磁碟空間在半小時內從常態爬升到近滿，並持續兩小時"
    # ...
    normal_level: 42
    fault_level: 96
    onset_duration: 30m
    hold_duration: 2h
    typical_wobble: 1.5
    dips_back: false
    agent_keeps_reporting: true
    must_detect: true
    metric: selftest_disk_used_percent
```

候選規則是 `selftest_disk_used_percent > 80`、`for: 2m`、`severity: warning`。在有隔離 vmsingle（`-retentionPeriod=100y`）與 vmalert 的環境執行：

```bash
python3 scripts/tools/dx/inject_waveform.py --allow-selftest \
    --rules tests/dx/fixtures/waveform/rules/selftest_disk.rules.yaml \
    --rules-delay-s 30 --seed 1 --out inject.json \
    tests/dx/fixtures/waveform/selftest_disk_used_percent.yaml
python3 scripts/tools/dx/waveform_score.py inject.json \
    --tolerances tests/dx/fixtures/waveform/tolerances/selftest_tolerances.yaml
```

注入的輸出（節錄）。一個故障產生六條 series，五條必叫；震盪那條是探針，因為 SME 說不會掉回：

```text
  [must_detect]   sig0 disk-fill base                      FIRED @+1680s (SelftestDiskUsedHigh)
  [must_detect]   sig0 disk-fill noise                     FIRED @+1680s (SelftestDiskUsedHigh)
  [probe]         sig0 disk-fill oscillation               FIRED @+1680s (SelftestDiskUsedHigh)
  [must_detect]   sig0 disk-fill fanout/f01                FIRED @+1680s (SelftestDiskUsedHigh)
  [must_detect]   sig0 disk-fill fanout/f02                FIRED @+1680s (SelftestDiskUsedHigh)
  [must_detect]   sig0 disk-fill fanout/f03                FIRED @+1680s (SelftestDiskUsedHigh)
  未歸因 alerts: 0
```

計分的輸出（結束碼 0；省略 `reason:` 與 `scope:` 兩行）：

```text
verdict: PASS  (catch 5/5 = 100.0%, FN=0)
  must_detect 總數 5 = scored 5 + indeterminate 0 + carve-out 0（守恆）；probe/informational 不入分母 1 筆
  ⚠️ early-onset 過敏開火 5 筆（規則在 onset 段就開火、遮蔽過度敏感；只揭露不 gate）
  每條 series 的告警數: p50=1 p90=1 max=1；注入的 fan-out series 數: 3（只揭露不 gate）
  按事件計（故障事件 × 告警類別）: 1/1 = 100.0%（只揭露不 gate）
```

early-onset 是規則在故障還在爬升時就開火，可能過度敏感。把閾值改成 `> 99`（高於故障水位 96），計分變成 `verdict: FAIL  (catch 0/5 = 0.0%, FN=5)`，結束碼 1。

### 範例二：出貨 rule pack 的回歸紀錄

`outcome-baseline.yaml` 為每條注入序列記一筆：有沒有響、響了哪些告警、每個告警第一次開火的時間（`first`，秒）、分成幾段響（`runs`）、最長一段多久（`longest`，秒），必叫的另記接住（`hit`）或漏報（`fn`）。DB2 的兩筆：

```yaml {.quote src="tests/rulepacks/reference-validation/outcome-baseline.yaml"}
    - {fault_class: bufferpool-thrash-fullscan, occurrence: 0, variant: base, series: null, expects: must_detect, fired: true, alerts: {DB2LowBufferpoolHitRatio: {first: 990, runs: 1, longest: 3390}}, status: hit}
    # ...
    - {fault_class: exporter-staleness-connection-leak, occurrence: 0, variant: base, series: null, expects: must_detect, fired: false, alerts: {}, status: fn, fn_reason: no_fire}
```

第二筆是已知漏接，原因寫在同檔的 `known_false_negatives`。改了候選規則或波形庫，開火時間、段數或接住與否只要有一項不同，CI 就點名是哪一筆，並上傳重產的紀錄供審閱。重產步驟見 [`reference-validation/README.md`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/tests/rulepacks/reference-validation/README.md)。

## 後果與已知限制

- **只涵蓋已知故障。** 長尾要靠還沒建的 passive soak。
- **回歸量測只有 Oracle、DB2 與 Kubernetes 三個 rule pack。** 其他 rule pack 沒有波形庫。Kubernetes 只有故障庫、沒有良性庫，所以它的規則變得過度敏感時，多半不會被指出來。
- **回歸量測不經過出貨規則的 recording rule（預先計算並存成新序列的查詢）。** 出貨規則先以 `max by(tenant)` 之類聚合，歸因標籤會消失，所以改測直接寫在原始指標上的候選規則。聚合寫錯時它照樣通過；那一層由 rule pack 自己的 promtool 測試與 vmalert 對照測試負責。
- **候選規則可能與出貨規則漂開。** `for:` 與嚴重度由 `test_reference_validation_sync.py` 逐條鎖定，刻意的差異寫在 `divergence-ledger.yaml`。selector 只按指標比對：候選規則不得少掉整個 rule pack 讀該指標時一律帶著的條件，也不得多出 rule pack 從未用過的條件；出貨規則只改其中一處 selector 時不一定會被指出來。閾值的數字不在鎖定範圍。
- **波形庫不是規格。** 為了讓某條波形通過去調規則，量測就失效；改規則的理由只能來自故障本身。
- **波形庫會隨標籤變動過時。** 標籤變了，selector 不再匹配，原本會開火的故障不再開火，測試失敗。紀錄裡本來就不開火的故障沒有這層保護，標籤過時了結果也不變。
- **要備好隔離的 vmsingle 與 vmalert。** 同一台 vmsingle 不能同時跑兩個注入。
- **遷移導入前要和遷移方一起補齊三件事：**哪些告警屬於合規類；指標保存多久；故障時 exporter 送不出指標是不是真實風險。

### 延後的工作與觸發條件

| 工作 | 觸發條件 |
|---|---|
| 重放真實事件 | 拿得到事件紀錄，且指標保存期涵蓋事件的時間窗 |
| passive soak | 取得來源系統退役前重疊期的環境授權 |
| chaos-mesh 真故障注入 | 確認 exporter 送不出指標是真實風險，或取得 staging 授權 |
| 把遷移驗證做成產品 | 出現第二個同類型的遷移案 |
| 自動化重訂閾值 | saved-search 設定到手，且並行期首次出現大量誤報 |

## 考慮過的替代方案

- **驗證轉換前後等價**：需要舊規則或舊開火紀錄，兩者常拿不到；對齊舊閾值也會帶進舊系統的取樣偏差。
- **只做靜態檢查**：找得到規則自身的缺陷，證明不了它接得住故障。
- **用 chaos-mesh 讓真元件出故障**：涵蓋得到 exporter 層，但影響範圍大、需要授權，所以延後。
- **全域固定的時間窗**：一個數字套不了所有告警，不是太嚴就是被放寬成洗綠的工具。
- **用 DTW 回答決策問題**：形狀相似不等於該叫的都叫了。
- **注入時疊加現場拓撲**：會破壞可重現性。
- **回歸量測只比 catch-rate 總數**：注入的故障增加時會被稀釋，也看不出是哪一筆變了，所以改成逐筆比對。

## 相關

- 工具：`scripts/tools/dx/` 的 `waveform_compile.py`（驗證、回讀、產生注入資料）、`inject_waveform.py`（注入與重放）、`waveform_score.py`（計分）；格式 [`waveform-pack.schema.json`](../schemas/waveform-pack.schema.json)、[`waveform-tolerances.schema.json`](../schemas/waveform-tolerances.schema.json)
- 回歸量測：`tests/rulepacks/test_reference_validation_baseline.py`、`tests/rulepacks/reference-validation/`
- [故障波形擷取與轉譯 SOP](../internal/waveform-elicitation-sop.md)、[Air-gap 自助驗證 runbook](../internal/airgap-self-service-runbook.md)
- 論文 [Validating Alerts in Cloud-Native Observability](https://arxiv.org/abs/2510.23970)；設計討論 [#948](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/948)
