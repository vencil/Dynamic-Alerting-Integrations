---
title: "整合指南導覽 — 依你現有的監控架構選讀"
tags: [integration, navigation]
audience: [platform-engineer, sre, devops]
lang: zh
---

# 整合指南導覽

> **Language / 語言：** **中文（當前）** | [English](./README.en.md)

把平台接進你現有的環境。先依現況選一條路，再照那一頁做。

> **不確定選哪條？** [部署決策](../getting-started/decision-matrix.md)會依你的 Prometheus 與 GitOps 狀況給建議。

## 接上監控與通知

| 你的現況 | 看這一頁 |
|---|---|
| 自己管理 Prometheus 與 Alertmanager | [接上你自己的 Prometheus](byo-prometheus-integration.md)，再看 [接上你自己的 Alertmanager](byo-alertmanager-integration.md) |
| 用 Prometheus Operator（kube-prometheus-stack） | [Prometheus Operator 整合](prometheus-operator-integration.md) |
| 用 VictoriaMetrics | [VictoriaMetrics 整合](victoriametrics-integration.md) |
| 有多個叢集 | [多個叢集：集中管理告警](federation-integration.md) |

## 部署與維運

| 你想做的事 | 看這一頁 |
|---|---|
| 用 Git 管理設定，由 Argo CD 或 Flux 部署 | [GitOps 部署](gitops-deployment.md)；用 Prometheus Operator 的話，規則與路由看[這一節](prometheus-operator-integration.md#放進-argo-cd-或-flux) |
| 租戶變多，或不同團隊、地區要不同的預設值 | [把 conf.d 分成目錄](conf-d-directories.md) |
| 升級平台版本，或整批退回設定 | [升級平台版本與退回設定](upgrade-and-rollback.md) |
| 接一個新租戶，或移除租戶 | [租戶上線到下架](tenant-lifecycle.md) |
| 滾動升版時，新舊版本用不同的 CPU、記憶體閾值 | [依版本設不同的閾值](version-aware-thresholds.md) |
| 自訂告警要看錯誤碼、多個實例，或指標會消失 | [自訂告警的常見寫法](custom-alert-patterns.md) |
| 磁碟快滿、磁碟讀寫異常、網址連不到時要告警 | [磁碟與端點告警](infrastructure-and-endpoint-alerts.md) |
| 應用沒有埋點，也要對請求錯誤率與延遲告警（試用） | [用 eBPF 看請求錯誤與延遲](ebpf-request-metrics.md) |
| 設定告警送給誰、憑證放哪裡 | [通知路由與收件者](notification-routing.md) |
| 決定 threshold-exporter 要多少資源 | [chart README](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/helm/threshold-exporter/README.md#要給多少記憶體與-cpu) |
| 確認告警平台自己掛掉時有人知道 | [平台自己的告警](alerting-plane-self-liveness.md) |
| 用既有的合成探測驗證通知送得出去 | [平台自己的告警 § 合成探測](alerting-plane-self-liveness.md#4-用你的合成探測驗證通知管線) |
| 告警沒來、設定沒生效 | [故障排查](../troubleshooting.md) |

## 租戶存取與平台登入

| 你想做的事 | 看這一頁 |
|---|---|
| 租戶把自己的指標拉回自家 Prometheus，或查平台上與自己有關的存取紀錄 | [租戶取回自己的指標與日誌](tenant-federation.md) |
| 用 GitHub 或 GitLab 登入管理介面，並讓修改變成 PR，審核後才生效 | [Git 平台登入與寫回](tenant-api-git-platform.md) |

從別的監控系統搬過來，先看[遷移指南](../migration-guide.md)。
