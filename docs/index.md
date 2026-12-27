---
title: "Dynamic Alerting Platform — 首頁"
description: "建在 Prometheus 上的多租戶告警平台：一套告警規則服務所有租戶，每個租戶只用一個 YAML 檔寫自己的閾值"
tags: [home, overview]
audience: [all]
version: v2.9.0
lang: zh
---
# Dynamic Alerting Platform

> **Language / 語言：** **中文 (Current)** | [English](./index.en.md)

<!-- 這是 MkDocs 站台首頁。GitHub repo README 見 ../README.md -->

<!-- Language switcher is provided by mkdocs-static-i18n header. -->

> **一套告警規則管所有租戶：新增租戶只加一個 YAML 檔，不加規則。**

給 Prometheus 使用者的多租戶告警平台。平台維護規則，租戶只填數字，不碰 PromQL。

**先看它運作**：[在本機試用](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/try-local/README.md)，只需要 Docker，會看到一個告警真的觸發。

---

## 依角色開始

<div class="grid cards" markdown>

- **:material-account-multiple: 租戶**

    調閾值、設通知、開維護模式。[**開始 →**](getting-started/for-tenants.md)

- **:material-rocket: 平台工程師**

    部署、接上監控、日常維運。[**開始 →**](getting-started/for-platform-engineers.md)

- **:material-database: 領域專家（DBA）**

    看懂、調整、新增告警規則。[**開始 →**](getting-started/for-domain-experts.md)

- **:material-chart-line: 決策者**

    解決什麼問題、適不適合你。[**開始 →**](getting-started/for-decision-makers.md)

</div>

不確定從哪開始？用[入門精靈](https://vencil.github.io/Dynamic-Alerting-Integrations/assets/jsx-loader.html?component=../getting-started/wizard.jsx)回答兩個問題。

---

## 它怎麼運作

```mermaid
graph LR
    T([租戶]) -->|填閾值| C[(conf.d<br/>YAML／Git)]
    C --> E[threshold-exporter]
    E -->|閾值指標| P[Prometheus]
    R([領域專家]) -->|維護規則| K[Rule Pack]
    K --> P
    P -->|告警| A[Alertmanager]
    A -->|通知| T
```

傳統做法每個租戶一套規則，100 個租戶各 50 條就是 5,000 條。這裡每條規則用 Prometheus 的 `group_left` 一次比對所有租戶的閾值，所以規則數量不隨租戶增加。

用實際數字走一遍：[一個閾值的旅程](adr/threshold-journey.md)。實測效能：[基準測試](benchmarks.md)。

---

## 依目的找文件

| 我想要 | 看這裡 |
|---|---|
| 接上既有的監控 | [整合指南](integration/README.md) |
| 從 Git 自動部署設定 | [GitOps 部署](integration/gitops-deployment.md)、[Git 平台登入與寫回](integration/tenant-api-git-platform.md) |
| 把既有告警規則搬進來 | [遷移指南](migration-guide.md) |
| 查有哪些告警 | [Rule Packs](rule-packs/README.md)、[告警參考](rule-packs/ALERT-REFERENCE.md) |
| 設計好的告警 | [該對什麼告警](alerting-design-fundamentals.md)、[該設多嚴](alerting-slo-error-budget.md)、[響了之後做什麼](alerting-best-practices.md) |
| 動手練習 | [動手實驗](getting-started/hands-on-lab.md)、[互動工具](interactive-tools.md) |
| 管理很多租戶 | [把 conf.d 分成目錄](integration/conf-d-directories.md)、[租戶上線到下架](integration/tenant-lifecycle.md) |
| 查命令與名詞 | [CLI 參考](cli-reference.md)、[術語表](glossary.md) |
| 了解設計與安全 | [架構與設計](architecture-and-design.md)、[治理與安全](governance-security.md) |
| 解決問題 | [故障排查](troubleshooting.md) |
