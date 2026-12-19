---
section: Fixed
topic: helm
issues: [5021]
created: 2026-12-19T14:42:49+00:00
---
- **victorialogs chart 的 appVersion 追上實際部署的映像（helm；chart 0.7.6；[#5021](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5021)）**：`Chart.yaml` 的 `appVersion` 一直寫 `v1.50.0`，`values.yaml` 部署的 `victoriametrics/victoria-logs` 早已是 `v1.56.0`，`helm list`／`helm show chart` 回報的版本因此是錯的。只改 metadata，渲染結果不變。新測試 `tests/helm/test_third_party_chart_app_version.py` 要求第三方 chart（victorialogs、federation-proxy）的 `appVersion` 等於 `image.tag`，其餘第三方 chart 須明列由什麼綁住、未分類的新 chart 一律紅。
