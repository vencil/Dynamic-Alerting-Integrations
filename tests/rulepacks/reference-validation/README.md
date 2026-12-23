# Rule-Pack 告警品質參考驗證（ADR-109）

可重複執行的**參考 fixture**，用來量測 Vibe 出貨的 rule-pack 對人造故障的偵測能力
—— 也就是 [ADR-109](../../../docs/adr/109-fault-injection-validation-of-alert-rules.md)
「製造故障，而非觀察故障」的 catch-rate harness，套用在 Oracle、DB2 與 Linux-on-K8s 上。

## ⚠️ 這些是什麼（以及不是什麼）

- **Vendor-doc 參考函式庫** —— 故障／良性波形 signature，依據公開的 vendor 文件 +
  DBA／SRE 領域知識撰寫。**公開、可提交進版控、可重複使用。**
- **不是客戶案場的波形。** 真實客戶的故障函式庫永遠不會進入這個 repo
  —— 它們從外部路徑載入，並經過 `waveform_score.py --redact`（氣隙式自助服務，
  [#1079](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/1079)）。
  本目錄是其*公開知識*版本的對應物，與 `tests/dx/fixtures/waveform/`
  的玩具型自我測試種子並不相同。
- **盲寫（anti-circularity）。** 每一個值都來自真實的故障行為，絕非從規則門檻反推。
  `oracle-reference-n2` / `db2-reference-n2` 是**第二位獨立作者**（不同模型）——
  能跨作者重現的發現才是穩健的。`negative-*` 全部都是 `must_detect:false` 的良性
  signature（精確度探針）。

## 檔案

| 檔案 | 角色 |
|---|---|
| `oracle-reference.yaml`, `db2-reference.yaml` | 故障函式庫（作者 1） |
| `oracle-reference-n2.yaml`, `db2-reference-n2.yaml` | 故障函式庫（作者 2，獨立撰寫） |
| `k8s-linux-reference.yaml` | Linux-on-K8s 故障函式庫（容器／節點） |
| `negative-oracle.yaml`, `negative-db2.yaml` | 良性函式庫（精確度探針） |
| `candidate-{oracle,db2,k8s}.rules.yaml` | 出貨告警邏輯的 direct-predicate 形式（見各檔標頭） |
| `divergence-ledger.yaml` | candidate ↔ 出貨規則的**宣告式分歧帳本**（sync gate 的輸入，見下節） |
| `outcome-baseline.yaml` | 每條注入序列在本引擎的結果紀錄＋每個漏接／不響告警的原因（見「基線與重跑」） |
| `tolerances.yaml` | ⚠️ **示意性質**的偵測時間上限 —— 並非由客戶 MTTA 推導而來 |

## ⛔ Candidate rules 不是生產規則的 proxy

`candidate-*.rules.yaml` 是出貨告警**謂詞**（門檻 + `for:`）的 direct-predicate 形式。
之所以不直接跑生產規則，是因為生產側的 `max by(tenant)` 聚合會**剝除注入歸因 label**，
使每一次開火都無法歸因（詳見各 candidate 檔標頭）。代價必須講明白：

> **本 harness 量測的是「告警數學」，不是「營運管線」。**
> recording rule 層（聚合方向、向量匹配、rate/ratio 語意）**完全不在量測範圍內**。
> 有人把生產規則的 `max` 誤寫成 `min`、或改壞 `by()` 造成向量不匹配，
> 本 harness 仍會給出 100% PASS。

**這不是假設性風險——已有實例**：`DB2HighSortOverflow` 的 recording rule 直接相除兩個
**累積 counter**（`db2_sort_overflows / db2_total_sorts`），得到的是生命期累積比例而非
近期速率比，長跑 instance 上會逐漸失去敏感度。該缺陷**正好落在本 harness 的盲區**
（ratio 型告警被 defer、且該 signature 是 `must_detect:false` 的良性探針），
最終是由**閱讀程式碼**而非行為式驗證發現的。追蹤於
[#1181](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1181)。

**補償控制**：生產規則的聚合層由另一組 gate 負責——`rule-pack-{oracle,db2}_test.yaml`
的 promtool fixture 與 vmalert parity gate A **是對真規則（含 recording rule 與聚合）測的**。
兩者互補，缺一不可：本 harness 測「門檻對不對」，那組 gate 測「管線接得對不對」。

## Candidate ↔ 出貨規則同步契約（TRK-339 WS4a-1）

candidate 的 `for:` / severity / raw-metric selector 與出貨 pack **逐條鎖定**，由
`tests/rulepacks/test_reference_validation_sync.py` 強制。刻意分歧（direct-predicate
結構、group interval、未鏡射的出貨 alert、內聯的 record 層 matcher）全部宣告在
[`divergence-ledger.yaml`](divergence-ledger.yaml)——條目本身帶 exit-lock：分歧在
現實中消失或改變時 gate 會咬，必須同步移除／更新條目。兩側都不能靜默漂移
（run#1 就是被靜默漂移咬到：candidate `for:` 自創 5m/6m、零 namespace selector，
而當時出貨是 30s/60s/3m + `namespace=~"db-.+"`）。

**注入 namespace 紀律**：K8s 波形一律注入 `namespace: db-ref`（落在 lab 樣本
cadvisor scrape keep-list 的 `namespace=~"db-.+"` 預過濾之內，與實際 lab 抓取路徑一致；
harness 直接寫進 VM、不經抓取，換 namespace 不會在 harness 裡造成 MISS）；`db-ref` 是參考 fixture
識別子，非真實租戶 id。出貨 pack 另以 conf.d 宣告的租戶集合限定 namespace（join，
不是 matcher），candidate 不重現這層（見 ledger 的 `direct-predicate-form`）。

**本目錄（tests/）是唯一 canonical 副本**。`dev/waveform-ref/`（未版控 scratch）只
保留 run 產物（inject 報告 JSON、CATCH-RATE-REPORT 等）；規則與波形 fixture 的重複
副本已於 2026-07-24 移除（該批為 prose 翻譯前的英文原稿，語意層經 parse 比對零分岔）。

## Threshold 注入政策（epic F1 決議）

三段量測、各自的門檻來源與身分——**絕不混用**：

| Run | 注入門檻 | 身分 | 用途 |
|---|---|---|---|
| **run#1** | rule-pack 標頭**文件範例值**（Oracle/DB2 不出貨 `_defaults` —— #1175） | **fidelity-corrected 基線，非校準數據** | 保真度修復（WS4a-1）後重跑；只回答「出貨謂詞邏輯接得對不對」 |
| **run#2** | WS3 產出的**候選 defaults** | 候選值驗證 | 加髒語料變體（2–5% dropout + timestamp jitter，外審 F5）；通過才解 #1196-A／#1175 |
| **run#3** | post-migration 實際生效值 | 遷移後重量測 | WS3 遷移落地後的回歸基線 |

⚠️ **波形庫 ≠ spec（防 Goodhart，外審 F5 決議）**：本函式庫是偵測能力的**抽樣
探針**，不是告警行為的規格書。針對「讓某條波形過」去調規則或門檻＝優化到量測
本身，量測即失效；規則變更的正當性只能來自故障語意（vendor 行為、SRE 領域
知識），波形庫只負責事後量測它。

## 基線與重跑

每支 PR 都跑：CI 的 Lint Rule Packs job 把下列每個函式庫注入 vmsingle、以該引擎的
candidate 重播、評分，逐筆與 [`outcome-baseline.yaml`](outcome-baseline.yaml) 比對
（[`test_reference_validation_baseline.py`](../test_reference_validation_baseline.py)，
#1182）。紀錄的是每條注入序列的結果：有沒有響、響了哪些告警；每個告警名稱記三個數
——第一次開火的時間（`first`）、分成幾段響（`runs`，即解除後又重響 `runs - 1` 次）、
最長一段響了幾秒（`longest`）；以及 must_detect 是命中還是漏接——任何一筆不同都紅，
訊息點名是哪一筆、怎麼變的（新的、消失、提早、延後、重響變多或變少、最長一段變長或
變短、痊癒、壞掉）。

「一段」以讀回網格（30 秒）切：從第一個 firing 樣本到最後一個樣本再加 30 秒；兩段
之間至少有一個樣本不在 firing 才算分開。candidate 每個 group 都以 30 秒評估（測試
斷言這一點），所以只解除一次評估也看得到。同一條 series 有多個同名告警實例時，取各
實例響鈴區間的聯集。例：k8s 的 `slow-leak-oomkill-cycle`（每約 26 分鐘重啟一次），
`ContainerCrashLoop` 記 `{first: 3450, runs: 1, longest: 4950}`——一段響到底；保持時間
改成一小時／(3 − 1) 之前它記 `runs: 3`，每輪解除後下一次重啟再響
（[#4900](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4900)、[#5014](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5014)）。每個漏接與每條在本引擎所有函式庫都不響的 candidate
告警，都要在同一檔寫明原因（`known_false_negatives`／`inert_alerts`）；原因不再成立
的條目也紅。

**改了 candidate、函式庫或注入／評分工具之後**，在本機重跑並重產紀錄：

```sh
REFVAL_REQUIRE=1 REFVAL_BASELINE_OUT=/tmp/outcome-baseline.yaml \
    python3 -m pytest tests/rulepacks/test_reference_validation_baseline.py
```

看 `/tmp/outcome-baseline.yaml` 對現行紀錄的 diff，補上標成 `TODO` 的原因，蓋回
`outcome-baseline.yaml`。**新增函式庫**時，先在紀錄的 `libraries` 加一筆
`<檔名>: {rules: candidate-<engine>.rules.yaml, cases: []}` 再重跑：它的 case 會以
「new case」出現在重產檔裡。CI 那一步失敗時，同一份重產檔以 artifact
`outcome-baseline-regenerated` 上傳。

需要 `vmsingle`（`$REFVAL_VM_URL`，預設 `:8428`，`-retentionPeriod=100y`）＋ `vmalert`
（`$VMALERT` → `PATH` → `/tmp/vm/vmalert-prod`）。

⛔ **本檔不複製一份安裝指令**——版本與 SHA 只能有一份，手抄第二份正是這個 repo
在消滅的病。可執行的配方在 CI workflow 裡，照抄那裡：

| 要裝什麼 | 唯一可執行來源 |
|---|---|
| `vmsingle` 與 `vmalert`（本節用的） | [`ci.yml`](../../../.github/workflows/ci.yml) 的 `Start vmsingle (pinned release tarball) for the reference validation` step（vmalert 取自同 job 已驗證的 vmutils tarball） |
| `vmalert-tool`（⚠️ **本節不需要**，列此僅為指出與上一列 vmalert 同源） | [`ci.yml`](../../../.github/workflows/ci.yml) 的 `Install vmalert-tool (VictoriaMetrics MetricsQL unit-test engine)` step（**同一份** vmutils tarball，同一組 SHA-256） |
| `vmsingle`（Docker image，nightly 用） | [`nightly-vm-replay.yaml`](../../../.github/workflows/nightly-vm-replay.yaml) 的 `Start pinned VictoriaMetrics (vmsingle, -retentionPeriod=100y)` step（digest-pinned image） |

**版本從哪裡讀**：以上每一處都 `. toolchain/victoriametrics.env`，取 `VICTORIAMETRICS_VERSION`
與各產物的 hash——VM 釘版的單一 SSOT（現值見該檔），workflow 自己不寫任何值
（`tests/shared/test_vm_engine_pin.py` 抓副本）。tarball 由
`scripts/ops/_verify_download.sh` 比對 SHA-256，改版號沒改 hash 即 fail；image 的 tag 由
`VICTORIAMETRICS_VERSION` 組出，digest 沒跟著換的話，anchor 的 `test_engine_version_matches_pin`
在改這個檔的 PR 上 fail。bump 程序見
[`backend-compat-baseline.md`](../../../docs/internal/backend-compat-baseline.md)
的「版本 pin 單一 SSOT」條。

**`-replay.rulesDelay` 用 1s**：它只延後讀 recording rule 的規則，而 candidate 沒有
recording rule（測試斷言）；7 個函式庫在 30s、6s、1s 下量到的 312 筆結果逐筆相同。
candidate 加了 recording rule 就要重量。

單看一個函式庫（不比對紀錄）：

```sh
python3 scripts/tools/dx/waveform_compile.py --check <lib>.yaml
python3 scripts/tools/dx/inject_waveform.py --vm-url http://localhost:8428 \
    --rules candidate-<engine>.rules.yaml --rules-delay-s 1 --seed 1 \
    --out /tmp/<lib>-inject.json <lib>.yaml
python3 scripts/tools/dx/waveform_score.py /tmp/<lib>-inject.json --tolerances tolerances.yaml
```

## Findings → 追蹤中的 issue

- [#1174](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1174) —— Oracle/DB2 覆蓋缺口（hard-parse、lock-wait orphan）
- [#1175](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1175) —— ⭐ Oracle/DB2 門檻告警出貨即休眠（沒有 `_defaults` 值）
- [#1176](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1176) —— 文件所載門檻在忙碌工作負載上過度觸發 + deadlock／scale 校準
- [#1177](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1177) —— Linux-on-K8s 覆蓋缺口（oomkill-restart、staleness、flapping）
- [#4875](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4875) —— 時好時壞的故障（`shape_class: flap`）：每段都短於 `for:` 時計時器被重置；結果與漏接原因記在 `outcome-baseline.yaml`

完整報告：[#948](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/948)（ADR-109 RFC SSOT）。
