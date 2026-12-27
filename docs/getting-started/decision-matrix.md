---
title: "選擇部署方式"
tags: [getting-started, decision, operator, configmap]
audience: [platform-engineer]
version: v2.9.0
lang: zh
---
# 選擇部署方式

> **Language / 語言：** **中文 (Current)** | [English](./decision-matrix.en.md)

告警規則與路由有兩種載入方式：直接掛 **ConfigMap**，或交給 **Prometheus Operator**。

| 你的情況 | 選擇 |
|---|---|
| 沒有 kube-prometheus-stack，也不打算裝 | **ConfigMap** |
| 不在 Kubernetes 上（VM、Docker Compose） | **ConfigMap** 這條路：規則與設定都是一般檔案 |
| 已經有，或準備安裝 kube-prometheus-stack | **Operator** |
| 已經有，但只有一個 Prometheus，也沒用 Argo CD 或 Flux | 都可以，選團隊熟悉的 |

兩者的告警規則、閾值與路由內容相同，都由同一套工具產生，以後也能[從 ConfigMap 搬到 Operator](../integration/prometheus-operator-integration.md#從-configmap-模式搬過來)，或退回來。

## 差在哪裡

| | ConfigMap | Operator |
|---|---|---|
| 需要先有 | 任何 Prometheus | kube-prometheus-stack |
| 告警規則 | 掛進 Prometheus 的 ConfigMap | PrometheusRule |
| 告警路由 | 合併進你的 Alertmanager 設定檔 | 寫進 Secret，由 Alertmanager CR 的 `configSecret` 載入 |
| 更新後 | config-reloader 重新載入 | Operator 自動套用 |
| 多個 Prometheus | 要自己分配 ConfigMap | 原生支援 |
| 要先懂 | 掛載與重新載入 | CRD 與 Operator |

⚠️ 同一個 Alertmanager 只能用其中一種方式載入路由。Prometheus 端的規則可以混用。

## 接下來

- 選 ConfigMap：[接上你自己的 Prometheus](../integration/byo-prometheus-integration.md)
- 選 Operator：[Prometheus Operator 整合](../integration/prometheus-operator-integration.md)
- 為什麼有兩條路：[ADR-403](../adr/403-operator-native-integration-path.md)
- 回到部署步驟：[平台工程師指南](for-platform-engineers.md#部署)
