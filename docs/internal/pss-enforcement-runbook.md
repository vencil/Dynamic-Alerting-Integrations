---
title: "Pod Security Standards Enforcement Runbook"
tags: [internal, runbook, security, k8s, admission]
audience: [platform-engineer, sre, maintainers]
version: v2.9.0
lang: zh
---

# Pod Security Standards（PSS）Enforcement Runbook

我們的 namespace 都強制 `restricted`：帶 `hostNetwork`、`NET_RAW` 等高權限的 pod 建不起來。這頁說明部署被擋怎麼查、CI 閘門怎麼過、客戶叢集怎麼開啟。

| 我要 | 跳到 |
|---|---|
| Deployment 卡住，懷疑被 PSS 擋 | [§3.1](#31-部署成功但-pod-沒起來) |
| 在 restricted namespace 裡除錯 | [§3.2](#32-用-kubectl-debug-檢修) |
| `Go Tests — Pod Security gate` 紅了、要新增 chart 或例外 | [§0.1](#01-ci-閘門每個出貨的-pod-都過得了它宣告的等級) |
| 在一個新的叢集或 namespace 開啟 | [§1](#1-step-0--探測非破壞隨時可跑) → [§2](#2-step-1--warnaudit-soak新-namespace-與客戶叢集) → [§3](#3-step-23--flip-enforce) |

## 0. 現況：實驗叢集全部 enforce

所有 namespace 都 enforce `restricted`，只有 `vector` 是例外（`privileged`）：Vector 要掛 3 個 hostPath，連 baseline 都不允許（[平台日誌 runbook §1.1](platform-log-aggregation-runbook.md)）。

- **等級寫在哪**：`k8s/00-namespaces/*.yaml`。不要在文件裡另列一張表，`tests/pss` 的 `TestLabNamespacesEnforce` 會檢查等級與 chart 宣告一致、`enforce-version` 等於 kind node image 的 minor。
- **`warn`／`audit` 刻意不帶版本**：它們要在新標準被強制之前先提醒。
- **需要的 Kubernetes 版本**：1.23 以上（1.25 起 GA）。namespace 不用自己加 `kubernetes.io/metadata.name`，Kubernetes 會自動加。

### 0.1 CI 閘門：每個出貨的 pod 都過得了它宣告的等級

客戶的 namespace 由客戶自己設定，所以我們保證的是：**出貨的每個 pod 都能在 `restricted` 下跑**。CI 的 `Go Tests — Pod Security gate`（`tests/pss`）用 Kubernetes 自己的 PodSecurity 函式庫判定。

本地跑：`make dc-go-test MOD=pss`，或在有 Go 與 helm 的環境 `cd tests/pss && PSS_REQUIRE_HELM=1 go test ./...`。

**判定範圍**：

- 每個 chart 的預設值，加上 `helm/<chart>/ci/*.yaml` 的每一份。
- `k8s/` 底下每個帶 pod 的 manifest。
- 執行時才建的 pod：`scripts/**/*.sh` 裡的 manifest、`docs/internal/**` 與 `components/*/README.md` 裡的 `kubectl run`／`kubectl debug`、`docs/internal/examples/**`。

**常見的紅燈與處理**：

| 情況 | 做法 |
|---|---|
| 新的 chart 真的需要更高權限 | 在 `Chart.yaml` 加 `annotations: {dynamic-alerting.io/pod-security-level: <level>}`，並給它專屬的 namespace。這是宣告例外的唯一地方 |
| 某個選配設定跑不了 restricted | 在 `ci/` 放一份 `pss-needs-privileged-*.yaml`。測試會要求它**確實**違反 restricted，哪天合規了就要刪 |
| 新增 `if`／`with`／`range` 分支 | 在某份 `ci/*.yaml` 把它打開；寫在 `not` 後面的，還要有一份是關的。`fail`／`required` 防呆中會走進 `fail` 的那一側不算 |
| chart 用預設值渲染不出來 | 列進測試的 `defaultsDoNotRender`，錯誤訊息要對得上；能渲染了就要移出 |
| 文件裡的 `kubectl run` 被擋 | 用 `--overrides` 補上 restricted 的 `securityContext`；`--` 後面還有參數時加 `--override-type=strategic`，否則參數會被蓋掉 |

`ci/` 不會出貨：chart 的 `.helmignore` 排除它，`tests/lint/test_chart_package_contents_at_pr.py` 會檢查。

**它判不到的**：`eq .Values.mode "x"` 這類分支只判到值檔選中的那幾個；以 `$var :=` 以外的方式取別名、或在 `with` 裡以 `.` 讀的 `.Values`；用變數組出來的指令（`K=kubectl; $K run …`）；客戶叢集的 mutating webhook（例如 Istio 加的 init container）。

## 1. Step 0 — 探測（非破壞，隨時可跑）

```sh
# 只問 apiserver「如果強制，誰會違規」，不會真的加 label
kubectl label --dry-run=server --overwrite ns --all \
  pod-security.kubernetes.io/enforce=restricted
```

預期只有 Vector DaemonSet。出現別的，先修好或移到專屬 namespace，**不要急著開豁免**。

## 2. Step 1 — warn+audit soak（新 namespace 與客戶叢集）

先只開 `warn` 與 `audit`，觀察**至少 8 天**再強制。違規只在 **pod 建立時**才會被檢查，長時間沒重啟的 Deployment 不會觸發，所以觀察期要涵蓋所有會建新 pod 的排程（週期性工作、手動作業），以及至少一次正常部署。

看這三個地方：

- `kubectl apply`／rollout 的輸出（含 CI 部署日誌）：`Warning: would violate PodSecurity ...`
- apiserver 稽核日誌的 `pod-security.kubernetes.io/audit-violations`
- 對單一 namespace 重跑 §1 的指令（把 `ns --all` 換成 `ns monitoring`）

整個觀察期沒有非預期的違規，才進下一步。

## 3. Step 2→3 — flip enforce

把 `enforce` 改成 `restricted`，並遵守兩條規則：

1. ⛔ **不可整個 `monitoring` 豁免**，那會連 Prometheus、Grafana 一起失去保護。需要更高權限的工作負載搬到專屬 namespace（照 `vector` 的做法）。
2. **`enforce-version` 要釘版本**，否則升級 Kubernetes 的當下可能突然開始擋 pod。

### 3.1 部署成功，但 pod 沒起來

違規是在 **ReplicaSet 建 pod** 時才被擋，所以 `kubectl apply` 會成功，rollout 卻一直不前進，Deployment 狀態只看得到逾時。這樣查：

```sh
kubectl get events -n <ns> --field-selector reason=FailedCreate
kubectl describe rs <rs> -n <ns>     # 找 "violates PodSecurity"
```

### 3.2 用 `kubectl debug` 檢修

restricted namespace 裡要加 `--profile=restricted`，否則會被擋。需要高權限的檢修（strace、抓封包）到 node 層或 `vector` namespace 做，不要臨時拿掉應用 namespace 的 label；真的不得已，要留下紀錄並在事後恢復。

## 4. Cluster-default（自管叢集的選配）

讓**以後新建、忘了加 label 的 namespace** 至少落在 baseline：

```yaml
# ⚠️ 這是 kube-apiserver 的 --admission-control-config-file，不是叢集內的資源：
# 不能 kubectl apply，也不隨本 repo 出貨；EKS／GKE／AKS 碰不到 apiserver flags。
apiVersion: apiserver.config.k8s.io/v1
kind: AdmissionConfiguration
plugins:
  - name: PodSecurity
    configuration:
      apiVersion: pod-security.admission.config.k8s.io/v1
      kind: PodSecurityConfiguration
      defaults:
        enforce: baseline
        audit: restricted
        warn: restricted
      exemptions:
        namespaces: [kube-system]
```

本 repo 自己的 namespace 靠 `check_k8s_manifests.py` 提醒每個 manifest 都要帶 `warn` 與 `audit`（只警告，不擋），加上 §0 的測試檢查 `enforce`。

## 5. 它擋不住什麼

PSS 擋的是「在有標記的 namespace 裡，要求高權限的 pod」。它不是節點或網路層的控制：

- 沒標記或被豁免的 namespace，pod 仍可排到同一個節點上竊聽未加密的流量。
- cluster-admin 與高權限 controller 不受限。

要完全擋住同節點竊聽，需要隔離 node pool，或傳輸加密。
