---
title: "Fault-Waveform 擷取與轉譯 SOP"
tags: [internal, sop, migration, validation, rule-packs]
audience: [platform-engineer, maintainers]
version: v2.9.0
lang: zh
---

# Fault-Waveform 擷取與轉譯 SOP

從領域專家（SME，例如 DBA）問出「故障發生時指標長什麼樣子」，寫成波形檔，用來測試告警規則接不接得住。

**最大的風險是自己考自己**：波形若是從規則的閾值反推出來的，規則當然接得住，結果沒有意義。下面的治理規則都在防這件事。為什麼用注入波形來驗證，見 [ADR-109](../adr/109-fault-injection-validation-of-alert-rules.md)。

| 步驟 | 做什麼 |
|---|---|
| 1. [訪談](#1-訪談) | 照範本的問句問 SME，或請 SME 直接填 |
| 2. [簽核](#2-盲寫治理全部強制) | SME 看波形圖確認「這就是我說的故障」 |
| 3. [編譯](#3-驗證簽核與編譯) | 驗證並產出注入素材 |
| 4. 注入與計分 | 見 [air-gap 自助驗證 runbook §4](airgap-self-service-runbook.md#4-跑--判讀) |

## 1. 訪談

範本是 `scripts/tools/dx/waveform_pack_template.yaml`，每個欄位上面就是可以照唸的問句。

- **SME 不會寫 YAML**（多數情況）：平台工程師照問句訪談，把回答轉成 YAML。
- **SME 願意寫 YAML**：SME 直接填，平台工程師只補平台欄。

範本把欄位分成「SME 語意欄」與「平台欄」。驗證工具的錯誤也分兩種：「退回 SME」才需要再去問 SME；「平台補填」自己補，不要拿去煩 SME。

訪談時注意：

- 數值用**原生單位**與**真實幅度**：問「故障時真的會到多少」，不是「警戒線是多少」。
- 故障值可以高於、也可以低於正常值（例如命中率下降）。
- 「壞掉的當下，監控數據還在不在？」對應 `agent_keeps_reporting`。
- 「半夜發生，你想不想被叫醒？」對應 `must_detect`，它決定這個故障算不算進成績。

## 2. 盲寫治理（全部強制）

1. **轉譯的人不能是寫或轉換這批規則的人。** `independent_of_rule_conversion: true` 就是這條的聲明，填 `false` 過不了驗證。
2. **SME 要回讀簽核。** 跑 `--render-readback`，把波形圖與摘要拿給 SME 確認後，才把 `readback_signed_off` 改成 `true`。這是在防轉譯的人不自覺地把自己的預期放進去。
3. **簽核前，SME 不能看到規則、閾值或 rule pack 文件。**
4. **注入時用的閾值取自出貨的 `_defaults.yaml`，而且要在拿到任何波形之前就提交。** 看過波形再挑閾值，等於從另一頭繞回自己考自己。

`source` 欄只有 real-incident、vendor-doc、expert-experience 三種根據可選，刻意沒有「從規則推導」。

**資料歸屬**：客戶的波形檔**不進 repo**，工具直接讀外部路徑。repo 裡只有工具、schema、範本與自測用的 `selftest_*`（`tests/dx/fixtures/waveform/`）。自測檔要加 `--allow-selftest` 才編得過；計分工具不會擋它，所以**不要拿自測檔的結果當成績**。

## 3. 驗證、簽核與編譯

```bash
# 驗證（0=過、1=違規、2=呼叫或環境錯）
python3 scripts/tools/dx/waveform_compile.py --check pack.yaml

# 產生給 SME 看的波形圖與摘要
python3 scripts/tools/dx/waveform_compile.py --render-readback pack.yaml

# 編譯（同版本＋同 seed，輸出完全相同）
python3 scripts/tools/dx/waveform_compile.py --compile --out out/ --seed 1 pack.yaml
```

每個波形檔產出三個檔：

| 檔 | 用途 |
|---|---|
| `<id>.vm.txt` | **計分以此為準**，注入 VictoriaMetrics |
| `<id>.promtool.yaml` | 只供對照 Prometheus 的行為，**不可拿來計分**。它表達不了取樣時間抖動，遇到時會在檔頭註明 |
| `<id>.metadata.json` | 產生了哪些變體、做了哪些自動調整、seed |

⚠️ 一次給多個波形檔時，中途失敗不會清掉前面已產出的檔。先確認 exit code 是 0 再用；一次編一個比較好，也方便逐一簽核。

## 4. 編譯器自動加的變體

除了 SME 描述的波形，編譯器一定會再產生疊加雜訊、震盪、多條 series 等變體，不能關掉。

- **SME 描述過的行為**：照 `must_detect` 計分，漏接就算失敗。
- **SME 沒提、編譯器硬加的探測**（例如 SME 說不會震盪，仍測一次全深度震盪）：標成 `probe`，漏接**不算失敗**，但會列在報告裡，提醒這條告警在這種情況下可能不可靠。

所有自動調整都記在 metadata 的 `auto_adjustments`。

工具的測試在 `tests/dx/test_waveform_compile.py`。
