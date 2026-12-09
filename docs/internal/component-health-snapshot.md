---
title: "Component Health Snapshot (v2.7.0 Phase .a baseline)"
tags: [internal, component-health, design-tokens, playwright]
audience: [maintainer, ui-engineer]
version: v2.10.0
lang: zh
---
# Component Health Snapshot (v2.7.0 Phase .a baseline)

> **Snapshot 時點**：2026-04-17（Phase .a 完成，A-4 同一批次採集）
> **verified-at-version**: v2.7.0-final
> **下一次 refresh**：v2.8.0 Phase .a 或 tier-1 新工具加入時
>
> 本檔原屬 `benchmark-v2.7.0-baseline.md §2`，v2.7.1 doc-hygiene 拆分後獨立（與效能數據分離，後者合併進 [`docs/benchmarks.md`](../benchmarks.md)）。

## Tier 分佈

| Tier | Count | 佔比 |
|:-----|------:|-----:|
| Tier 1 (≥7) | 11 | 29% |
| Tier 2 (4-6) | 24 | 63% |
| Tier 3 (≤3) | 3 | 8% |
| **Total** | **38** | 100% |

## Design Token Migration 狀態

本快照不再手寫分組規則或分組數字。遷移進度以每檔的 Tailwind 色票計數為準，記在 ESLint 的 bulk suppressions [`tools/portal/eslint-suppressions.json`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/tools/portal/eslint-suppressions.json)，由 `da/no-tailwind-palette` 與 `eslint-suppressions-diff` 守住只降不升；`scan_component_health.py` 的 `token_group` 只是參考訊號，分組規則以 `classify_token_group()` 為準。決策與終態見 [ADR-013](../adr/013-component-health-token-density-metric.md)。

## Playwright E2E 覆蓋

| 層級 | 有 spec | 無 spec | 覆蓋率 |
|:-----|--------:|--------:|-------:|
| Tier 1 | 4 | 7 | 36% |
| Tier 2 | 0 | 24 | 0% |
| Tier 3 | 0 | 3 | 0% |
| **Total** | **4** | **34** | **11%** |

## 品質指標

| 指標 | 數值 | 備註 |
|:-----|-----:|:-----|
| Hardcoded hex colors | 見 suppressions | ESLint `da/no-hardcoded-hex` 的每檔計數，記在 `tools/portal/eslint-suppressions.json`（#4404）|
| Hardcoded px values | 見 suppressions | ESLint `da/no-hardcoded-px` 的每檔計數；layout px 以 `eslint-disable-next-line` 帶理由豁免 |
| i18n coverage avg | >90% | Tier 1 平均 97%+ |

> **#444 Phase 2 順序紀錄（historical）**：token 遷移與 Option C ESM refactor 的撞車區
> （`tenant-manager/components/` 6 檔 + `useSavedViews`）依「結構先於樣式」決議——Option C
> 先 merge、token 遷移後做（在穩定 ESM 結構上批次處理，避免 epic merge conflict）。實際執行時
> Option C 已完成，token 遷移（#727/#730）在其上順利進行，無 conflict。

## 相關資源

- [`component-health-snapshot.json`](./component-health-snapshot.json)（即時資料 SSOT，由 `component-health.jsx` dashboard 消費）
- [`tool-registry.yaml`](../assets/tool-registry.yaml)（互動工具 SOT）
- [Benchmark Playbook §Engineering Reference Benchmarks](./benchmark-playbook.md#engineering-reference-benchmarks)（效能層面 — 工具鏈 micro-bench 自 v2.8.0 起 owned by Playbook）
