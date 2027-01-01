# 告警品質參考驗證（ADR-109）

> 注入人造的故障波形，量 Oracle、DB2 與 Kubernetes 的告警抓得到多少、誤報多少。設計見 [ADR-109](../../../docs/adr/109-fault-injection-validation-of-alert-rules.md)。

每支 PR 都跑：CI 的 Lint Rule Packs job 重播全部波形，逐筆與 [`outcome-baseline.yaml`](outcome-baseline.yaml) 比對，任何一筆不同就失敗，並指出是哪一筆、怎麼變的。

## 檔案

| 檔案 | 用途 |
|---|---|
| `oracle-reference.yaml`、`db2-reference.yaml`、`k8s-linux-reference.yaml` | 故障波形 |
| `oracle-reference-n2.yaml`、`db2-reference-n2.yaml` | 另一位作者獨立撰寫的故障波形；兩份都出現的發現才可信 |
| `negative-oracle.yaml`、`negative-db2.yaml` | 正常波形，用來量誤報 |
| `candidate-{oracle,db2,k8s}.rules.yaml` | 受測的告警規則，見下一節 |
| `divergence-ledger.yaml` | 受測規則與出貨規則之間，允許存在的差異 |
| `outcome-baseline.yaml` | 每條波形的結果，以及每個漏接與不響的原因 |
| `tolerances.yaml` | 偵測時間上限。只是示意，不是從客戶需求推導的 |

## ⛔ Candidate rules 不是生產規則的 proxy

`candidate-*.rules.yaml` 只取出貨告警的門檻與 `for:`，不含前面的聚合。生產規則會先聚合到租戶，把辨識波形的標籤去掉，就分不出是哪一條波形觸發的。

所以這裡量的是**門檻對不對**，不是整條管線接得對不對。把生產規則的 `max` 誤寫成 `min`，這裡仍會全部通過。管線由 `rule-pack-{oracle,db2}_test.yaml` 的 promtool 測試與 vmalert 比對負責，兩者缺一不可。

受測規則與出貨規則的 `for:`、嚴重度與指標選擇條件逐條鎖定（`test_reference_validation_sync.py`）。刻意的差異寫在 `divergence-ledger.yaml`，差異消失了條目也要移除，否則測試失敗。

## 寫波形的規則

- **值要來自真實的故障行為**，不能從告警門檻反推，否則只是在測自己。
- **不要為了讓某條波形通過而調整規則或門檻**。波形是抽樣檢查，不是告警的規格。
- **不放客戶的波形**。客戶的從外部路徑載入，並用 `waveform_score.py --redact` 處理。
- **Kubernetes 波形的 namespace 用 `db-ref`**，這是測試用的名稱。

## threshold 注入政策

門檻目前用 rule pack 標頭裡的文件範例值，所以結果只回答「規則邏輯對不對」，不代表門檻適合真實環境。用候選預設值與上線後實際值重跑是後續的階段，三種結果不要混在一起看。

## 基線與重跑

改了受測規則、波形或工具之後，重跑並產生新的紀錄：

```sh
REFVAL_REQUIRE=1 REFVAL_BASELINE_OUT=/tmp/outcome-baseline.yaml \
    python3 -m pytest tests/rulepacks/test_reference_validation_baseline.py
```

1. 比對 `/tmp/outcome-baseline.yaml` 與現有紀錄，確認每一筆變化都是你要的。
2. 把標成 `TODO` 的原因補上，再覆蓋 `outcome-baseline.yaml`。

CI 失敗時，同一份新紀錄會以 artifact `outcome-baseline-regenerated` 上傳。

**新增波形檔**：先在紀錄的 `libraries` 加 `<檔名>: {rules: candidate-<engine>.rules.yaml, cases: []}`，再重跑。

每個告警記三個數：`first` 是第一次觸發的秒數，`runs` 是分成幾段響，`longest` 是最長一段的秒數。時間以 30 秒為一格，中間至少一格沒響才算分開的兩段。

### 需要的工具

要有 `vmsingle`（`$REFVAL_VM_URL`，預設 `:8428`，以 `-retentionPeriod=100y` 啟動）與 `vmalert`（依序找 `$VMALERT`、`PATH`、`/tmp/vm/vmalert-prod`）。安裝指令照抄 CI 的這幾步，版本與 SHA-256 在 `toolchain/victoriametrics.env`：

| 要裝什麼 | 唯一可執行來源 |
|---|---|
| `vmsingle` 與 `vmalert`（本節用的） | [`ci.yml`](../../../.github/workflows/ci.yml) 的 `Start vmsingle (pinned release tarball) for the reference validation` step（vmalert 由它呼叫的 `scripts/ops/install_vmutils.sh` 從 vmutils tarball 安裝） |
| `vmalert-tool`（本節不需要，只是和上一列同一份來源） | [`ci.yml`](../../../.github/workflows/ci.yml) 的 `Install vmalert-tool (VictoriaMetrics MetricsQL unit-test engine)` step（**同一份** vmutils tarball，同一組 SHA-256） |
| `vmsingle`（Docker image，nightly 用） | [`nightly-vm-replay.yaml`](../../../.github/workflows/nightly-vm-replay.yaml) 的 `Start pinned VictoriaMetrics (vmsingle, -retentionPeriod=100y)` step（digest-pinned image） |

### 只看一個波形檔

```sh
python3 scripts/tools/dx/waveform_compile.py --check <lib>.yaml
python3 scripts/tools/dx/inject_waveform.py --vm-url http://localhost:8428 \
    --rules candidate-<engine>.rules.yaml --rules-delay-s 1 --seed 1 \
    --out /tmp/<lib>-inject.json <lib>.yaml
python3 scripts/tools/dx/waveform_score.py /tmp/<lib>-inject.json --tolerances tolerances.yaml
```

`--rules-delay-s 1` 只適用於沒有 recording rule 的受測規則；加了就要重新量這個值。

## 目前的發現

漏接與不響的原因都記在 `outcome-baseline.yaml` 的 `known_false_negatives` 與 `inert_alerts`；整體報告見 [#948](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/948)。
