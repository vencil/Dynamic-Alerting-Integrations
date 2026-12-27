---
title: "用 GitHub 或 GitLab 登入，並把修改寫回 Git"
tags: [integration, tenant-api, github, gitlab, sso, gitops]
audience: [platform-engineer, sre]
version: v2.9.0
lang: zh
---

# 用 GitHub 或 GitLab 登入，並把修改寫回 Git

> **Language / 語言：** **中文 (Current)** | [English](./tenant-api-git-platform.en.md)

給安裝 tenant-api（管理介面與它的 API）的平台工程師。tenant-api 和 Git 平台有兩個互不相干的接點：

| 接點 | 做什麼 | 憑證 |
|---|---|---|
| 登入 | 使用者用 GitHub 或 GitLab 帳號登入，帳號所屬的群組決定他能看、能改哪些租戶 | OAuth application |
| 寫回 | 在介面上按下儲存後，開一個 PR（GitLab 是 MR），審核並合併後才生效 | 存取 token |

兩個接點可以用不同的平台，例如用 GitLab 登入、寫回 GitHub。

本頁依 repo 裡的 tenant-api chart 撰寫，它還沒發布；已發布的 2.9.8 沒有這裡用到的參數。發布前，下面的安裝指令要改用 repo 裡的 `./helm/tenant-api`（不帶 `--version`），並自行準備映像，做法見 [chart 的 README](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/helm/tenant-api/README.md)。 <!-- image-caveat: v2.9.0 -->

## 開始前

- 一個放 `conf.d/` 的 Git repo，網址是 `https://`。不能用 git-lfs 或 git-crypt，否則 tenant-api 拒絕啟動。
- 介面的網址，下面以 `https://portal.example.com` 代表，並且要有 TLS：登入的 cookie 只在 HTTPS 下送出。
- 自架的 Git 平台，TLS 憑證要由公開 CA 簽發。chart 沒有掛入私有 CA 的參數。

## 1. 設定登入

### 用 GitLab（gitlab.com 或自架，免費版即可）

在 GitLab 建一個 application。放在群組底下最好（群組的 **Settings → Applications**），不會跟著個人帳號消失。

- **Redirect URI**：`https://portal.example.com/oauth2/callback`
- **Scopes**：`openid`、`profile`、`email`

記下 Application ID 與 Secret，再填 values：

```yaml
oauth2Proxy:
  provider: gitlab
  clientID: "APPLICATION_ID"
  oidcIssuerUrl: "https://gitlab.example.com"   # gitlab.com 填 https://gitlab.com
  scope: "openid profile email"
  redirectUrl: "https://portal.example.com/oauth2/callback"
  createSecret: false
  gitlabGroups: ["acme/sre", "acme/dba"]   # 選用：只有這些群組的人能登入
```

### 用 GitHub（只支援 github.com）

在 GitHub 的 **Settings → Developer settings → OAuth apps** 建一個 app，**Authorization callback URL** 填 `https://portal.example.com/oauth2/callback`，再填 values：

```yaml
oauth2Proxy:
  provider: github
  clientID: "CLIENT_ID"
  redirectUrl: "https://portal.example.com/oauth2/callback"
  createSecret: false
```

組織若限制第三方 OAuth app，要由組織管理員核准，否則讀不到成員身分。chart 沒有 GitHub Enterprise Server 的登入參數；它仍可用在寫回。

### 放憑證

`createSecret: false` 表示 Secret 由你建立；不設的話，chart 會建一份只有佔位文字的。

```bash
kubectl create namespace tenant-api
kubectl -n tenant-api create secret generic oauth2-proxy-secrets \
  --from-literal=OAUTH2_PROXY_CLIENT_SECRET="$OAUTH_SECRET" \
  --from-literal=OAUTH2_PROXY_COOKIE_SECRET="$(openssl rand -hex 16)"
```

## 2. 指派權限

登入成功不等於有權限。沒有任何規則比對得到的人，看不到任何租戶。

```yaml
rbac:
  _rbacYaml: |
    groups:
      - name: acme/platform-admins
        tenants: ["*"]
        permissions: [read, write, admin]
      - name: acme/dba
        tenants: ["orders", "billing-*"]
        permissions: [read, write]
```

`name` 要與平台給的群組名稱**一字不差**：

| 登入平台 | 寫法 | 例子 |
|---|---|---|
| GitLab | 群組的完整路徑，不是顯示名稱；上層群組的成員也算在內 | `acme/platform/oncall` |
| GitHub 組織 | 組織帳號 | `acme` |
| GitHub team | 組織帳號、冒號、team 的 slug | `acme:platform-admins` |

依環境、domain 或組織限制範圍的寫法，見[權限設定](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/tenant-api/RBAC.md)。

## 3. 設定寫回

先建一個 token。clone、push 與開 PR 都用它，所以只給放設定的那個 repo：

| 平台 | 用哪種 token | 權限 |
|---|---|---|
| GitHub | fine-grained personal access token，只選那個 repo | Contents 與 Pull requests 都是 Read and write |
| GitLab | Project Access Token | scope `api`，角色要能推分支、開 MR |

gitlab.com 的 Project Access Token 需要付費方案；免費方案改用一個專用帳號的 Personal Access Token（scope 同樣是 `api`），那個帳號只加入放設定的 repo。自架的任何版本都有 Project Access Token。這些 token 都會到期，記得在到期前更換。

```bash
kubectl -n tenant-api create secret generic tenant-api-vcs --from-literal=token="$FORGE_TOKEN"
```

寫回 GitHub：

```yaml
gitRepoUrl: "https://github.com/acme/alerting-config.git"
confDir:
  configSubdir: conf.d
writeBack:
  mode: pr-github
  baseBranch: main
  github:
    repo: acme/alerting-config
    apiUrl: ""          # GitHub Enterprise Server：https://github.example.com/api/v3
  token:
    secretName: tenant-api-vcs
```

寫回 GitLab：

```yaml
gitRepoUrl: "https://gitlab.example.com/acme/alerting-config.git"
confDir:
  configSubdir: conf.d
writeBack:
  mode: pr-gitlab
  baseBranch: main
  gitlab:
    project: acme/alerting-config
    apiUrl: "https://gitlab.example.com"   # 不帶 /api/v4；gitlab.com 留空
  token:
    secretName: tenant-api-vcs
```

`confDir.configSubdir` 是設定在 repo 裡的目錄，`da-tools init` 產生的 repo 就是 `conf.d`。只有設定檔直接放在 repo 根目錄時才刪掉這一段。

tenant-api 只開 PR，不合併。合併後要由你的部署流程把設定送到叢集，見[用 Git 管理設定並自動部署](gitops-deployment.md)。

> `writeBack.mode` 還有一個值 `direct`：修改只留在 pod 裡，不會 push，也送不到叢集。它只用於試用，而且要另設 `writeBack.directAcknowledgeNotDelivered: true`。

## 4. 安裝並確認

再開 Ingress，讓瀏覽器連得到。`portal-tls` 是放 TLS 憑證的 Secret，要先建在同一個 namespace：

```yaml
ingress:
  enabled: true
  className: nginx
  hosts:
    - host: portal.example.com
  tls:
    - hosts: [portal.example.com]
      secretName: portal-tls
```

把以上各段合成一份 `values.yaml` 後安裝：

```bash
helm upgrade --install tenant-api oci://ghcr.io/vencil/charts/tenant-api --version 0.0.0-dev -n tenant-api -f values.yaml
```

裝好後逐項確認：

1. 開介面的網址，會轉到 Git 平台登入，登入後看得到自己有權限的租戶。
2. 看啟動紀錄。repo 是私有的，token 無效時 pod 會停在 `git-clone`；repo 是公開的，pod 會**照常啟動**，只留一行警告，所以要自己查：

    ```bash
    kubectl -n tenant-api logs deploy/tenant-api -c tenant-api | grep 'token validation failed'
    ```

    沒有輸出代表平台認得這個 token。這一步不檢查 token 能不能寫 repo，要靠下一步。

3. 在介面上改一個閾值並儲存，確認 repo 出現新的 PR，內容只有那一個租戶。

## 移除一個人的權限要多久

群組在登入時讀取，存進登入 cookie。把人移出群組後，他手上的 cookie 還帶著舊的群組，直到 cookie 到期。預設是 7 天；要縮短，就在第 1 步的 `oauth2Proxy` 區塊裡加上 `cookieExpire`（不要另寫一個 `oauth2Proxy`，後面那個會整段蓋掉前面的）：

```yaml
oauth2Proxy:
  cookieExpire: "4h"
```

GitLab 另有 `cookieRefresh`（例如 `1h`，要比 `cookieExpire` 短），登入期間定期重讀群組。但 cookie 的期限也會跟著往後延，GitLab 若在更新時不給新的身分資料，舊群組就會**一直有效**。所以先在測試環境把一個帳號移出群組，等過一個 `cookieRefresh`，確認權限真的消失才使用。GitHub 登入不會重讀群組，只設 `cookieExpire`。

這是已接受的限制，理由見 [ADR-305](../adr/305-tenant-api-establishes-caller-identity-only-inside-its-own-pod.md)。

## 從 2.9.8 或更早的版本升級

舊版直接相信請求帶來的群組：叢集裡連得到它 8080 port 的程式，都能自稱任何群組。新版只接受同一個 pod 裡登入元件送來的身分，8080 上不再有 API。舊版 chart 附的 NetworkPolicy 只放行監控用的程式，但有些網路外掛會接受 NetworkPolicy 卻不執行。還沒升級前，從別的 pod 實際連一次，確認真的被擋。

## 疑難排解

| 症狀 | 原因與處理 |
|---|---|
| 登入時平台說 redirect URI 不符 | application 裡填的網址與 `redirectUrl` 要一字不差，包含 `https` 與結尾的 `/oauth2/callback` |
| 一直被要求重新登入 | 介面沒有走 HTTPS，瀏覽器不送 cookie。補上 TLS；只有測試時才設 `cookieSecure: false` |
| 在 GitLab 登入成功，回來卻是錯誤頁 | 帳號的 email 還沒在 GitLab 驗證，登入元件會拒絕 |
| 登入後沒有任何租戶 | 群組名稱對不上，見[第 2 步](#2-指派權限)的寫法。`GET /api/v1/me` 會列出你帶著哪些群組 |
| 登入後出現 `431` 或 `400`，說 header 太大 | 帳號所屬的群組太多。調高 Ingress 的 header 上限；ingress-nginx 是 `large-client-header-buffers` 與 `proxy-buffer-size` |
| pod 起不來，`git-clone` 失敗 | token 讀不到 repo、`gitRepoUrl` 寫錯，或憑證由私有 CA 簽發 |
| 紀錄有 `FATAL: TA_GITHUB_TOKEN is required` 或 `TA_GITLAB_TOKEN` | `tenant-api-vcs` 裡的 `token` 是空的（repo 是私有的話，會先停在 `git-clone`） |
| 儲存時回 `403`，代碼是 `FORBIDDEN` | 你對這個租戶沒有寫入權限，見[第 2 步](#2-指派權限) |
| 儲存時回 `403`，代碼是 `FORGE_FORBIDDEN` | token 沒有開 PR 的權限，見[第 3 步](#3-設定寫回) |
| 儲存時回 `503`，代碼是 `GIT_PUSH_FAILED` | 分支推不上去：token 失效、不能推分支，或連不到 Git 平台 |
| 儲存時回 `503`，代碼是 `FORGE_UNAVAILABLE` | Git 平台太慢或連不到，稍後再試 |
| 儲存時回 `503`，代碼是 `UPSTREAM_ERROR` | 多半是開 PR 失敗，先檢查 `github.repo` 或 `gitlab.project`；細節在 `tenant-api` 容器的紀錄 |
| PR 已合併，閾值沒變 | 部署流程沒有監看 `baseBranch` 這條分支，或還沒跑完，見[確認已生效](gitops-deployment.md#4-確認已生效) |
