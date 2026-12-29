---
title: "治理與安全"
tags: [governance, security, audit]
audience: [platform-engineer, security]
lang: zh
---
# 治理與安全

> **Language / 語言：** **中文（當前）** | [English](./governance-security.en.md)
>
> 給平台團隊與資安人員：誰能改什麼、怎麼查是誰改的、平台預設擋住哪些連線，以及權限設定出問題時怎麼救回來。

| 我想知道 | 看哪裡 |
|---|---|
| 誰能改哪些設定 | [誰能改什麼](#誰能改什麼) |
| 某個設定是誰、什麼時候改的 | [查改動紀錄](#查改動紀錄) |
| 所有人都被擋在 tenant-api 外面，怎麼辦 | [權限設定改壞了](#權限設定改壞了) |
| 收到 tenant-api 設定沒有生效的告警 | [設定沒有生效的告警](#設定沒有生效的告警) |
| 哪些元件之間可以連線 | [NetworkPolicy](#networkpolicy) |
| 上線前自己要做的安全設定 | [平台工程師指南](getting-started/for-platform-engineers.md#正式環境安全) |

## 誰能改什麼

| 角色 | 負責的檔案 | 能改 |
|---|---|---|
| 平台團隊 | `_defaults.yaml`、`_` 開頭的平台檔、Rule Pack | 全部租戶的預設值、強制通知、共用規則 |
| 領域專家 | 自己領域的 Rule Pack | 該領域的規則 |
| 租戶 | 自己的 `<租戶>.yaml` | 自己的閾值、通知路由、靜音與維護時段 |

設定從兩個地方改，各自控管：

- **直接改 Git**：由 Git 平台控管。用 CODEOWNERS 指定誰要審查，並把分支設成一定要審查才能合併：

  ```text
  conf.d/_defaults.yaml    @<org>/platform-team
  conf.d/shop-a.yaml       @<org>/team-shop
  rule-packs/              @<org>/dba-team
  ```

- **經過 tenant-api 或 Tenant Manager**：由 `_rbac.yaml` 控管，寫法見 [tenant-api 的權限設定](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/tenant-api/RBAC.md)。沒有這份檔、或裡面沒有規則時，拒絕所有人。

另外，能改叢集裡 ConfigMap 的人可以繞過這兩者。怎麼收緊見[保護叢集裡的告警設定](cross-tenant-configmap-hardening.md)。

## 查改動紀錄

設定都在 Git，每次修改都是一筆紀錄。經 tenant-api 的修改，commit 的作者就是登入的使用者。

```bash
git log --follow -p -- conf.d/shop-a.yaml
```

Git 查不到有人直接改叢集裡的 ConfigMap。要偵測這種修改，請[把 API server 的稽核紀錄送到叢集外](cross-tenant-configmap-hardening.md)。

## 權限設定改壞了

`_rbac.yaml` 改錯，可能讓所有人（包括管理員）都不能用 tenant-api。用 Helm 部署時，照這個順序救回來：

1. 在你的 values 檔把管理員群組加回 `rbac._rbacYaml`。
2. 把同樣的內容存成 `_rbac.yaml`，在執行中的 tenant-api 裡檢查，結束碼 0 才部署。pod 起不來時略過檢查，直接部署：

   ```bash
   kubectl -n <namespace> exec -i deploy/tenant-api -c tenant-api -- tenant-api config check --kind rbac - < _rbac.yaml
   helm upgrade <release> <chart> -n <namespace> -f values.yaml
   ```

3. 等一到兩分鐘。Kubernetes 要先更新掛載的檔案，tenant-api 再重新讀取（預設每 30 秒一次），不必重啟。最後請管理員實際登入確認：檢查只保證檔案讀得了，不保證群組名稱寫對。

來不及走部署流程時，可以用 `kubectl edit configmap rbac-config -n <namespace>` 直接改。事後要把同樣的修改寫回 values，否則下次部署會被蓋掉。

⛔ **不要刪除 `_rbac.yaml`。** 沒有這份檔就拒絕所有人，連讀取都不行。

不是用 Helm 部署、或不確定讀的是哪個檔時，先查路徑：

```bash
kubectl -n <namespace> get deploy tenant-api -o yaml | grep -A1 -e 'TA_RBAC_PATH' -e '--rbac='
```

## 設定沒有生效的告警

tenant-api 讀到壞掉的設定時，會繼續用上一份正確的，並發出告警。

| 告警 | 意思 | 怎麼辦 |
|---|---|---|
| `TenantApiConfigReloadStale` | 最近一次重新載入失敗，剛改的設定沒有生效 | 在 tenant-api 的 log 找 `config reload failed`。`parse` 錯誤是內容寫錯，修正它；`read` 錯誤是讀取失敗，重新部署或重啟 pod |
| `TenantApiConfigReloadFailing` | 同上，而且一直失敗 | 同上。修好後最多約 15 分鐘才會停止告警 |
| `TenantApiPolicyUnavailable` | 負責檢查寫入的容器或它的 policy 檔不能用，**修改 conf.d 的寫入都回 503**，讀取正常 | 看 503 回應的 `reason`，再修正 policy 的 ConfigMap 或那個容器 |

告警的 `component` 標籤說明是哪一種設定。`RBAC` 是權限，`tenantorg` 是租戶與組織的對應，`groups`、`views`、`federation-policy` 是群組、檢視與聯邦設定。

## 平台預設的防護

| 項目 | 預設 |
|---|---|
| 登入 | tenant-api 只接受同一個 pod 裡 oauth2-proxy 轉來的請求，其他元件不能冒用使用者身分（[ADR-305](adr/305-tenant-api-establishes-caller-identity-only-inside-its-own-pod.md)） |
| 憑證 | 通知用的憑證放在 [Secret](integration/notification-routing.md#憑證放在-secret)，直接寫在設定裡會被拒絕 |
| 容器權限 | 除了 Vector，所有 chart 都符合 Pod Security 的 `restricted` |
| 映像 | 基底寫死版本、建置時更新系統套件。發布前先掃描，有已經可以修的高風險漏洞就不發布；之後每晚再掃一次。例外是包在上游執行檔裡、上游還沒出修正版的漏洞：逐筆登記原因與到期日後才放行，清單在映像原始碼目錄的 `.trivyignore.yaml` |
| portal | 每個回應都帶[安全標頭](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/da-portal/security-headers.conf)，不允許頁面內嵌的 script 與 style |

⚠️ 自訂 portal 的 nginx 設定時，不要在 `location` 裡寫 `add_header`：nginx 會因此不送出整組安全標頭。

自己重新打包映像時，請定期重新建置並掃描，才拿得到基底的修補。

## NetworkPolicy

預設全部拒絕，只放行需要的連線：

| 元件 | 誰可以連進來 | 它可以連到 |
|---|---|---|
| Prometheus | `monitoring` namespace | 抓取目標、Alertmanager、Kubernetes API |
| Alertmanager | Prometheus | 外部 HTTPS（通知） |
| Grafana | `monitoring` namespace | Prometheus、VictoriaLogs、外部 HTTPS |
| threshold-exporter | 預設不限制來源，[可以收緊](integration/byo-prometheus-integration.md#限制誰能連-exporter) | DNS |
| tenant-api | 4180 是登入入口，全叢集可連；8080 只有健康檢查與指標，只放行 Prometheus（`app=prometheus` 或 `app.kubernetes.io/name=prometheus`） | 預設不限制，用 `networkPolicy.egress.enabled` 收緊 |
| da-portal | `networkPolicy.allowedNamespaces` 列出的 namespace | 無 |

其他 chart 各自的設定在該 chart 的 `networkPolicy`。

⚠️ **NetworkPolicy 要叢集的網路外掛（CNI）支援才有效。** Calico、Cilium、Antrea 支援；基本版 Flannel 不支援，而且不會有任何錯誤訊息，看起來裝好了，其實全部放行。上線前請實際試一條應該被擋的連線：

```bash
kubectl run np-test --rm -it --restart=Never -n default --image=busybox -- \
  wget -T 5 -qO- http://tenant-api.tenant-api.svc:8080/metrics
```

逾時代表有擋住；印出指標代表沒有生效。

NetworkPolicy 擋不住兩種人：能在 `monitoring` 建立 pod 的人（可以替 pod 貼上一樣的標籤），以及使用 `hostNetwork` 的 pod。這兩種權限只給信任的對象。

## 相關

- [保護叢集裡的告警設定](cross-tenant-configmap-hardening.md)：限制誰能改 ConfigMap，以及偵測直接的修改
- [自訂規則治理](custom-rule-governance.md)：自己寫的規則怎麼審查
- [Tenant API：寫入規則與錯誤處理](api/tenant-api-hardening.md)
