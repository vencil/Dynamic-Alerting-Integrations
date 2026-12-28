---
title: "保護叢集裡的告警設定"
tags: [governance, security, audit, rbac, hardening]
audience: [platform-engineer, security]
version: v2.9.0
lang: zh
---
# 保護叢集裡的告警設定

> **Language / 語言：** **中文（當前）** | [English](./cross-tenant-configmap-hardening.en.md)
>
> 給管理叢集權限的人：平台把全部租戶的告警規則放在同一個 namespace 的 ConfigMap，能改它的人就能影響所有租戶。這頁說明哪些權限不能給、怎麼檢查，以及怎麼發現有人直接修改。

⚠️ 平台不會替你設定這些。操作叢集的人和工具用什麼權限由你決定，這裡提供建議的設定與檢查腳本。以下假設平台裝在 `monitoring`。

## 不要給的權限

操作叢集的帳號，不應該在平台的 namespace 有下列權限：

| 權限 | 給了會怎樣 |
|---|---|
| 新增、修改、刪除 ConfigMap | 直接改掉任何租戶的告警 |
| 修改平台的 Deployment | 不動 ConfigMap，讓元件改讀另一份 |
| 建立 pod，或建立會產生 pod 的物件（Deployment、Job 等） | 用平台元件的 ServiceAccount 執行，取得它的權限 |
| `pods/exec`、`attach`、`portforward`、`ephemeralcontainers` | 進到執行中的元件，取走憑證或干擾它 |
| 修改 Role、RoleBinding、ClusterRole、ClusterRoleBinding | 替自己加上任何權限 |
| 修改 ValidatingAdmissionPolicy 與它的 Binding | 關掉其他防護。用准入政策保護設定時，這一條必須先做到 |

Kubernetes 的 RBAC **只能允許，不能拒絕**。一個帳號的權限是所有綁定的總和，所以要確認的是「沒有任何一個 Role 給了它」，只看一份 Role 不夠。

## 建議的 Role

只能讀 ConfigMap：

```yaml
apiVersion: rbac.authorization.k8s.io/v1
kind: Role
metadata:
  name: tenant-operator-baseline
  namespace: monitoring
rules:
  - apiGroups: [""]
    resources: ["configmaps"]
    verbs: ["get", "list", "watch"]
```

這個帳號有自己的 ConfigMap 要改時，另外加一條，並指定名稱：

```yaml
  - apiGroups: [""]
    resources: ["configmaps"]
    resourceNames: ["my-operator-own-config"]
    verbs: ["get", "update", "patch"]
```

⛔ 不要加 `create` 或 `deletecollection`：`resourceNames` 限制不了這兩個，給了就等於對整個 namespace 有效。

## 檢查實際的權限

在 repo 裡執行 [`verify_operator_rbac.sh`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/scripts/ops/verify_operator_rbac.sh)。它向叢集查詢這個帳號實際的權限，不會修改任何東西：

```bash
scripts/ops/verify_operator_rbac.sh \
  --operator-sa my-operators:tenant-operator \
  --platform-ns monitoring \
  --deployments "federation-gateway vector tenant-api"
```

- 有上表的任何一項權限時，會印出 `VIOLATION:`，結束碼 1。連不上叢集或沒有權限查詢時也是 1，不會誤報通過。
- `--deployments` 要填叢集裡實際的名稱。Helm 安裝的名稱可能帶有 release 名稱。
- 建議排程定期執行，因為之後新增的綁定也會改變結果。

它只看得到經過 Kubernetes API 的權限，看不到能登入節點或直接存取 etcd 的人。

## 發現直接的修改

權限收緊之後，還要能知道有沒有人改過。做法是把 API server 的稽核紀錄送到**叢集外**：放在叢集裡的紀錄，可能被同一個人刪掉。

### 1. 記錄哪些操作

自己管理 control plane 時，把這份政策放到 API server 的 `--audit-policy-file`：

```yaml
apiVersion: audit.k8s.io/v1
kind: Policy
omitStages:
  - RequestReceived
rules:
  - level: Metadata
    namespaces: ["monitoring"]
    verbs: ["create", "update", "patch", "delete", "deletecollection"]
    resources:
      - group: ""
        resources: ["configmaps"]
  - level: Metadata
    verbs: ["create", "update", "patch", "delete"]
    resources:
      - group: "admissionregistration.k8s.io"
        resources: ["validatingadmissionpolicies", "validatingadmissionpolicybindings"]
  - level: None
```

`Metadata` 只記錄誰、什麼時候、改了哪個物件，不記內容。要連內容一起記就改成 `Request`，但紀錄裡會有設定內容，要另外保護。

⚠️ 最後一條 `level: None` 表示其他操作都不記錄。已經有稽核政策時，只把前兩條加進去，不要整份取代。

### 2. 送到叢集外

| 平台 | 怎麼開 | 紀錄在哪裡 |
|---|---|---|
| EKS | control plane logging 開啟 `audit` | CloudWatch Logs |
| GKE | 管理操作預設就有；讀取資料要另外開 | Cloud Logging |
| AKS | diagnostic settings 開啟 `kube-audit` | Log Analytics 或 Event Hub |
| 自己管理 | `--audit-log-path` 或 `--audit-webhook-config-file` | 你的 log 系統 |

EKS 與 GKE 通常不能自訂稽核政策，請在 log 系統裡用查詢篩選。

### 3. 設定告警

平時只有部署工具會改這些 ConfigMap，其他帳號改了就該通知。以 LogQL 為例：

```logql
{job="kube-audit"}
  | json
  | objectRef_namespace="monitoring"
  | objectRef_resource="configmaps"
  | verb=~"create|update|patch|delete|deletecollection"
  | user_username!~"system:serviceaccount:(gitops|ci-deployer):.*"
```

把最後一行換成你的部署工具使用的帳號。平台不附這條告警，因為每個環境的紀錄位置與欄位名稱都不同。

## 還要注意

- **抓取標籤**：租戶替自己的 Service 貼上 `dynamic-alerting.io/scrape: platform`，不必改 ConfigMap 就能影響其他租戶。擋法見 [BYO Prometheus](integration/byo-prometheus-integration.md)。
- **已經進到 pod 裡的人**：RBAC 只能減少這種機會。要偵測 pod 裡的行為，需要 Falco、Tetragon 這類工具。

## 對應的合規項目

| 框架 | 限制權限 | 稽核紀錄 |
|---|---|---|
| CIS Kubernetes Benchmark | 5.1 | 1.2、3.2 |
| NIST SP 800-53 | AC-6 | AU-2、AU-3、AU-6、AU-12 |
| PCI DSS v4.0 | Req 7 | Req 10 |
| SOC 2 | CC6.1 | CC7.2 |

## 相關

- [治理與安全](governance-security.md)：誰能改什麼、NetworkPolicy
- [tenant-api 的權限設定](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/tenant-api/RBAC.md)：經 API 修改的權限，和這頁的叢集權限是兩回事
