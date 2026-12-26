---
title: "Air-gap 自助遷移驗證 runbook"
tags: [internal, runbook, migration, validation, air-gap]
audience: [platform-engineer, maintainers]
version: v2.9.0
lang: zh
---

# Air-gap 自助遷移驗證 runbook

客戶環境隔離、資料不能外流、我方也不能到場時，讓客戶的領域專家（SME）自己驗證新的告警規則接不接得住故障。

做法是把工具送進去，而不是把資料拿出來：SME 在自己的環境寫故障波形、注入、看結果，波形、規則與觀測資料都不離開。報告是客戶自己的決策依據，出關最多一份去識別化的摘要，也可以什麼都不出。方法本身見 [ADR-109](../adr/109-fault-injection-validation-of-alert-rules.md)。

| 階段 | 誰 | 章節 |
|---|---|---|
| 打包並送進去 | 我方 | [§1](#1-離線-bundle) |
| 資安審查 | 客戶 | [§2](#2-給客戶資安的不連外聲明) |
| 寫波形、跑、判讀 | 客戶 SME | [§3](#3-sme-自己寫波形)、[§4](#4-跑--判讀)、[§5](#5--範本描述不了的故障) |
| 決定帶什麼出來 | 雙方 | [§6](#6-帶什麼出來三選一) |

⛔ §4 的「不是安全保證」與 §5 是必讀，不能跳過。

## 1. 離線 bundle

| 類別 | 內容 |
|---|---|
| Python 工具 | `scripts/tools/dx/` 的 `waveform_compile.py`、`inject_waveform.py`、`waveform_score.py`、`_waveform_lib.py`；`scripts/tools/_lib_*.py` 全部；`tests/rulepacks/vm_harness.py`。保留原本的目錄結構 |
| 讀規則檔的 binary | `da-read`（由 `components/da-read` 建置），放進 `PATH` 或用 `DA_READ_BINARY` 指定。沒有它，`inject_waveform.py` 讀不了候選規則 |
| VictoriaMetrics | 釘版的 `victoria-metrics` 與 `vmutils`（vmalert）靜態 binary，附 SHA-256。版本見 `toolchain/victoriametrics.env` |
| schema 與範本 | `docs/schemas/waveform-pack.schema.json`、`waveform-tolerances.schema.json`、`scripts/tools/dx/waveform_pack_template.yaml`、容差矩陣範本 |
| 自測檔 | `tests/dx/fixtures/waveform/selftest_*.yaml`，只用來確認工具能動 |
| 文件 | 本頁與[擷取 SOP](waveform-elicitation-sop.md) |

### 怎麼安裝 Python 依賴：先問清楚平台

`jsonschema` 依賴 `rpds-py`，那是編譯過的 Rust 擴充，跟作業系統、glibc、CPU 架構綁在一起。**不知道對方機器的規格就打包一堆 `.whl`，幾乎一定裝不起來。**

先問：作業系統與 glibc 版本、CPU 架構、有沒有 docker／podman。再選：

| 交付方式 | 優點 | 缺點 |
|---|---|---|
| OCI image tarball（`docker save` → `docker load`） | 最可靠，不受環境差異影響 | 較難逐行審查；對方要有容器環境 |
| 在相同平台上建好的整個 venv | 保留 Python 可逐行審查 | 要先知道確切平台 |
| 一堆 `.whl` 加 `pip install --no-index` | 最輕 | 只有確定平台、每個 wheel 架構都對得上時才能用 |

最後起一台隔離的 vmsingle，帶 `-retentionPeriod=100y -httpListenAddr=:8428`。少了保留期設定，測試樣本會被靜默丟掉。

## 2. 給客戶資安的不連外聲明

工具不會連到外部。所有網路呼叫都在 `vm_harness.py`，只連本機的 VictoriaMetrics（預設 `localhost:8428`）。客戶可以自己驗證：

```bash
grep -nE "urlopen|urllib|http|socket|requests" \
  scripts/tools/dx/waveform_compile.py scripts/tools/dx/waveform_score.py \
  scripts/tools/dx/inject_waveform.py tests/rulepacks/vm_harness.py
```

輸出應該只有 `import` 行、例外處理，以及目標是 `localhost:8428` 或 `{base_url}/...` 的行，沒有任何外部主機。只掃 bundle 裡的這幾支；用 `dx/*.py` 會掃到不相干的工具。也可以在沒有對外網路的網段執行來佐證。

## 3. SME 自己寫波形

照[擷取 SOP](waveform-elicitation-sop.md) 填範本，每個欄位上面就是問句。

⛔ **回讀確認不能跳過**：沒有我方複核時，這是唯一能發現「寫出來的不是我要的故障」的關卡。

```bash
python3 scripts/tools/dx/waveform_compile.py --render-readback pack.yaml
```

它印出波形圖與中文摘要，由 SME 自己確認，再把 `readback_signed_off` 改成 `true`。

## 4. 跑 + 判讀

```bash
python3 scripts/tools/dx/inject_waveform.py pack.yaml --rules <候選規則路徑> --out inject.json
python3 scripts/tools/dx/waveform_score.py inject.json --tolerances tol.yaml --json
```

- `--out` 存成檔案；`--json` 只印在畫面上。
- 同一台 vmsingle **不要同時跑兩個注入**。

| 結果 | 意思 | exit code |
|---|---|---|
| **PASS** | 注入的必叫故障全部接住 | 0 |
| **FAIL** | 至少一個必叫故障沒接住 | 1 |
| **INDETERMINATE** | 判斷不出來：聚合規則把標籤拿掉了，無法確定是哪個故障觸發。要人工看 | 1 |
| （沒有結果） | 工具或環境出錯，看 stderr | 2 |

報告還會列出不影響結果、但值得調規則的訊號：

| 欄位 | 意思 |
|---|---|
| `early_onset_fire` | 故障還沒成形就叫，規則可能太敏感 |
| `flapping_suspected` | 告警忽響忽停 |
| `alerts_per_series` | 每條 series 同時觸發幾筆告警 |
| `episode_class_catch_rate` | 以「故障事件 × 告警」計的接住比率 |

⚠️ **PASS 不是安全保證。** 它只涵蓋注入過的故障，不能單獨當作切換的依據。

## 5. ⛔ 範本描述不了的故障

範本只有五種基本形狀：ramp、spike、plateau、step、flap（時好時壞）。真實故障若是多階段、狀態機式的，**不要硬套相近的形狀**：那會做出「踩得到閾值、但不像真故障」的波形，接住了也沒有意義。

改為標成「工具範圍外」，走人工審查並留下紀錄，不要算進成績。

## 6. 帶什麼出來（三選一）

1. **去識別化報告**（首選）：

   ```bash
   python3 scripts/tools/dx/waveform_score.py <報告> --tolerances tol.yaml --redact --out egress.json
   ```

   只有結果、計數、比率與範圍聲明；告警名、指標名、標籤、路徑、核准人等全部移除。出關前請對方資安看過一遍。

   ⚠️ 它只供我方了解整體狀況，**不能當客戶內部的稽核佐證**，因為核准軌跡已被移除。客戶的合規單位要在隔離環境內看沒加 `--redact` 的完整報告。
2. **人工簽署聲明**（報告也不能出關時）：不可以只簽「PASS」，因為只跑自測檔也能得到 PASS。
   - 必填四個數字：`must_detect_total`、`scored_denominator`、`indeterminate`、`carved_out`。
   - 雙方事前要議定關鍵告警的預期數量，實際數字符合才算數。
3. **什麼都不出**：純粹給客戶自己決策。

## 7. 這套方法的限制

沒有我方支援、資料又不外流，我們就看不到工具沒料到的失效方式。工具只能擋住它已知的錯誤類型；這是方法本身的限制，不是設定能解決的。
