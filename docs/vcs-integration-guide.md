---
title: "VCS 整合指南 — GitHub / GitLab / 自託管實例"
tags: [integration, vcs, github, gitlab, gitops]
audience: [platform-engineer]
version: v2.9.0
lang: zh
---
# VCS 整合指南 — GitHub / GitLab / 自託管實例

> **v2.9.0** | 相關文件：[ADR-301 租戶設定寫回 Git](adr/301-tenant-api-writes-tenant-config-back-to-git.md) · [tenant-api README](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/tenant-api/README.md) · [GitOps 部署指南](integration/gitops-deployment.md)

## 概覽

tenant-api 的 PR write-back 模式讓 Portal UI 和 REST API 的寫入操作自動產生 Git PR/MR，而非直接 commit。這同時支援 GitHub（含 Enterprise Server）和 GitLab（含自託管實例），實現審計可追蹤的變更管理。

### 架構

```
Portal UI / REST API
    ↓ write request
tenant-api (write-back mode)
    ↓ create branch + commit + PR/MR
VCS (GitHub / GitLab)
    ↓ review + merge
GitOps controller (ArgoCD / Flux)
    ↓ deploy
threshold-exporter (hot-reload)
```

## Write-back 模式選擇

| 模式 | 環境變數 | 適用場景 |
|------|---------|----------|
| `direct` | `TA_WRITE_MODE=direct` | 開發環境、單人操作、不需審核 |
| `pr-github` | `TA_WRITE_MODE=pr-github` | GitHub.com 或 GitHub Enterprise Server |
| `pr-gitlab` | `TA_WRITE_MODE=pr-gitlab` | GitLab.com 或自託管 GitLab |

⛔ **這三個值是完整清單，且大小寫敏感。**`pr`（舊的 `pr-github` 別名）自 [#1594](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1594) 起不再接受，會拒絕啟動。不在清單內的值（打錯字、`DIRECT` 這類大小寫變體、`--write-mode=` 明確傳入的空值）會讓 tenant-api **拒絕啟動**，而不是退回 `direct`——因為退回 `direct` 與「刻意選了 `direct`」在執行路徑與啟動日誌上完全相同，一個以為所有寫入都經過審核的部署將收不到任何訊號。判準見[開發規範 §14](internal/dev-rules.md)。環境變數也一樣：`TA_WRITE_MODE=""`（空字串或只有空白）會拒絕啟動；只有完全不設才照預設走 `direct`（[#2491](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2491)）。

前後空白會**先被 trim**（YAML 常見的載體雜訊），trim 之後的結果仍必須逐字等於上表三個值之一——`" pr-github "` 因此被接受，`" pr "` 與 `" pr-guthub "` 則照樣拒絕。⇒ trim 只吸收載體雜訊，不放寬合法值集合本身。

## GitHub 整合

### Token 權限

使用 **Fine-grained Personal Access Token**（推薦）或 Classic PAT：

| 權限 | 用途 |
|------|------|
| `contents:write` | 建立分支、commit 檔案 |
| `pull_requests:write` | 建立和更新 PR |

Classic PAT 需要 `repo` scope。

### 配置

```bash
export TA_WRITE_MODE=pr-github
export TA_GITHUB_TOKEN=ghp_xxxxxxxxxxxx
export TA_GITHUB_REPO=org/config-repo        # owner/repo 格式
export TA_GIT_BASE_BRANCH=main               # 設定 repo 的 base 分支，也是 PR 的目標（預設 main）
```

### GitHub Enterprise Server

額外設定 API URL：

```bash
export TA_GITHUB_API_URL=https://github.internal.example.com/api/v3
```

啟動時自動執行 `ValidateToken()` 驗證連線和權限。

## GitLab 整合

### Token 權限

使用 Project、Group 或 Personal Access Token，需要 `api` scope。

| Token 類型 | 建議場景 |
|-----------|---------|
| Project Access Token | 單一 repo，最小權限 |
| Group Access Token | 多個 repo 共用同一 group |
| Personal Access Token | 開發測試用 |

### 配置

```bash
export TA_WRITE_MODE=pr-gitlab
export TA_GITLAB_TOKEN=glpat-xxxxxxxxxxxx
export TA_GITLAB_PROJECT=infra/alerting-config  # 專案路徑或數字 ID
export TA_GIT_BASE_BRANCH=main                  # 設定 repo 的 base 分支，也是 MR 的目標（預設 main）
```

### 自託管 GitLab

額外設定 API URL：

```bash
export TA_GITLAB_API_URL=https://gitlab.internal.example.com
```

啟動時自動驗證 Token 有效性和專案存取權限。

## Helm 部署範例

chart 以 `writeBack` 設定寫回模式；它沒有預設值，不設就不 render（[#2855](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2855)）。先建好放 token 的 Secret，同一個 token 用來開 PR/MR，也用來認證 `git clone` / `git push`（以環境變數提供給 git 的 credential helper，不寫進 URL、ConfigMap 或磁碟）：

```bash
# FORGE_TOKEN：可推分支、開 PR/MR 的 GitHub／GitLab token
kubectl create namespace tenant-api
kubectl -n tenant-api create secret generic tenant-api-vcs --from-literal=token="$FORGE_TOKEN"
```

```yaml
# values.yaml
gitRepoUrl: "https://github.com/org/config-repo.git"   # 不要把憑證放進 URL
writeBack:
  mode: pr-github            # GitLab：pr-gitlab，並改填 gitlab.project
  baseBranch: main           # 設定 repo 的 base 分支：讀取跟著它，PR/MR 以它為目標
  github:
    repo: org/config-repo
    apiUrl: ""               # GitHub Enterprise 才填
  token:
    secretName: tenant-api-vcs
    secretKey: token
```

> ⚠️ 舊版文件的 `tenantApi.env` / `tenantApi.secretEnv` 寫法 chart 從未讀過，照它設定的部署實際跑的是 `direct`。

## 故障排查

| 症狀 | 可能原因 | 解法 |
|------|---------|------|
| 啟動時 `FATAL: token validation failed` | Token 權限不足或過期 | 確認 Token scope 正確、未過期 |
| PR 建立失敗 `403 Forbidden` | Token 缺少 repo 寫入權限 | GitHub: 需 `contents:write` + `pull_requests:write`；GitLab: 需 `api` scope |
| `FATAL: TA_GITHUB_TOKEN is required` | 未設定環境變數 | 確認 `TA_WRITE_MODE` 和對應 Token 環境變數都已設定 |
| PR 建立成功但 GitOps 未部署 | ArgoCD/Flux 未監聽目標分支 | 確認 GitOps controller 監聽的分支與 `TA_GIT_BASE_BRANCH` 一致 |
| 自託管實例連線逾時 | `*_API_URL` 設定錯誤或網路不通 | 確認 URL 格式正確（含 `/api/v3` for GitHub Enterprise） |

## 相關資源

| 資源 | 相關性 |
|------|--------|
| [ADR-301 租戶設定寫回 Git](adr/301-tenant-api-writes-tenant-config-back-to-git.md) | ⭐⭐⭐ |
| [tenant-api README](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/tenant-api/README.md) | ⭐⭐⭐ |
| [GitOps 部署指南](integration/gitops-deployment.md) | ⭐⭐ |
