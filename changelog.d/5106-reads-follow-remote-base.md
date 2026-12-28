---
section: Changed
topic: tenant-api
issues: [5106]
breaking: true
created: 2026-12-25T03:00:00+00:00
---
- **PR 模式：合併後不必重啟 tenant-api 就讀得到新值；base 分支只剩一個設定（⚠️ breaking）（[#5106](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5106)）**：tenant-api 定時（`tenantApi.reloadInterval`，預設 30 秒）與每次寫入時把服務中的工作目錄同步到遠端 base，`_tenant_orgs.yaml` 的變更合併後也自動生效。約 20 分鐘同步不到時告警 `TenantApiBaseSyncStale`。chart 的 `writeBack.github.targetBranch`／`writeBack.gitlab.targetBranch` 與 `TA_GITHUB_BASE_BRANCH`／`TA_GITLAB_TARGET_BRANCH` 移除：改設 `writeBack.baseBranch`（`TA_GIT_BASE_BRANCH`），留著舊鍵會渲染失敗，留著舊環境變數會拒絕啟動。PR 模式的 pod 重啟時不再 `git pull`，連不上 Git 平台也能啟動；容器加上 startupProbe。
