---
title: "Changelog"
tags: [changelog, releases]
audience: [all]
lang: zh
---
# Changelog

每一版的重點，最新的在最上面。這裡只寫大方向；每一項變更、不相容的地方與升級步驟，看該版的 [GitHub Release](https://github.com/vencil/Dynamic-Alerting-Integrations/releases)，全文是附檔 `CHANGES.md`。修正為主的小版本不另寫一段，直接看 Release。

v2.9.1 與更早的版本不再維護，當時的紀錄留在 git：[v2.x](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/7a524490c1bca86bc6cbbef146b192dee08ba317/CHANGELOG.md)、[v0.x 與 v1.x](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/7a524490c1bca86bc6cbbef146b192dee08ba317/CHANGELOG-archive.md)。

<!-- latest-release: v2027.1.0; builtin-thresholds: c02693024b7e -->

## v2027.1.0

2027-01-01 發布。改用日期版號後的第一版，累積了 v2.9.0 之後的全部變更。從 v2.9.x 升級一定要改設定，步驟見[這一版的說明](https://github.com/vencil/Dynamic-Alerting-Integrations/releases/tag/v2027.1.0)。

- **平台自帶預設閾值。** 新租戶不必先抄一份預設值，沒寫的鍵就用平台值，不要的再關掉；需要你自己決定數字的鍵，預設是關的。
- **涵蓋更多故障。** 資料庫、訊息佇列、JVM 與 Kubernetes 工作負載新增超過 100 條告警，另有新的規則包檢查端點從外面連不連得到。規則包也有自己的 chart，一次裝好。全部告警見[告警參考](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/415ff78ea24b80ee16920620b90af9e58ef64788/rule-packs/ALERT-REFERENCE.md)。
- **管理介面的變更可以走 PR。** 閾值、自訂告警、維護與靜默都能在頁面上改，由 GitHub 或 GitLab 的 PR／MR 審核後生效。
- **維護期間該響的照樣響。** 每條租戶告警都標明維護時要不要擋，固定的每週維護窗由平台自己判斷。
- **登入身分只在 tenant-api 的 pod 裡建立。** 叢集裡其他程式不能再自稱是某個群組。
- **既有規則可以原樣搬進來。** `da-tools migrate` 保留原本的運算式並加上租戶隔離，`da-tools validate` 比對新舊兩邊的告警；分不出租戶的規則（例如節點）留在原處。見[遷移指南](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/415ff78ea24b80ee16920620b90af9e58ef64788/docs/migration-guide.md)。
- **設定量變大也放得下。** `conf.d/` 可以分目錄，並切成多個 ConfigMap 部署。規模與資源的實測見[性能基準](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/415ff78ea24b80ee16920620b90af9e58ef64788/docs/benchmarks.md)。
- **安裝到的就是掃描過的。** 5 個映像與 4 個 chart 用同一個版號一起發布、全部簽章，chart 預設以 digest 拉映像。
