---
section: Added
topic: dx
issues: [4875, 1090, 5023]
created: 2026-12-16T00:06:48+00:00
---
- **波形 pack 新增時好時壞的故障形狀 `shape_class: flap`（dx；[#4875](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4875)）**：SME 欄 `flap_detail` 給每次發作維持多久（`high_duration`）與多久發作一次（`period`）；故障期間每個 period 的前 `high_duration` 在故障水位、其餘回到正常，每次發作在一個取樣內到達故障水位。`waveform_compile.py --check` 對 flap 缺 `flap_detail` 退回 SME，`high_duration` 不短於 `period`、`period` 長於 `hold_duration`、或其他形狀帶了 `flap_detail` 都擋下；`--render-readback` 多一行發作節奏，回讀圖每欄取區間內離正常水位最遠的樣本、必要時加寬，每次發作都畫得出來（[#5023](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5023)）。用來量 `for:` 在每段故障都短於它時會不會被重置。
