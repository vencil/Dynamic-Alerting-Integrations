---
title: "Version-Aware Thresholds — 版本感知閾值使用攻略"
tags: [scenarios, version-aware, threshold, rolling-upgrade, kubernetes, lifecycle]
audience: [tenant-admins, platform-engineers, sre]
version: v2.9.0
lang: zh
---

# Version-Aware Thresholds — 版本感知閾值使用攻略

> **這份在講什麼**：app 做滾動升版時，新舊版本會同時在跑，但你想給 **v2 設更嚴的閾值**、v1 維持原樣，且升版完成後 cutover 自動發生。本攻略教租戶怎麼宣告、教平台維運怎麼確保它真的生效。
>
> 設計決策與取捨見 [ADR-102](../adr/102-version-aware-thresholds-via-a-version-label.md)。

## 這份是寫給誰的？（先對號入座）

| 你是 | 你要看 |
|---|---|
| **租戶 / 應用團隊**（要設版本專屬閾值） | §1–§5：宣告語法、滾動行為、動態降級、⛔ 適用範圍、自查是否生效 |
| **平台維運 / SRE**（收到 `VersionAwareThresholdInert` 告警，或要讓功能生效） | [§For Platform Operators](#for-platform-operators-ksm-allowlist-remediation)：KSM allowlist 搶修 |

---

## 1. 宣告一個版本專屬閾值（租戶）

在你**平常管理閾值的地方**（da-portal 的 Tenant Manager「閾值」視窗按「加上版本閾值」／`PUT /api/v1/tenants/{id}`／GitOps，最終落到 `conf.d/<tenant>.yaml`），用 **dimensional `version` label** 語法新增閾值 key——寫法和既有閾值一樣，只是 key 帶上 `{version="..."}`。下例：v1 維持 80、v2 收緊到 60：

```yaml
tenants:
  db-a:
    container_cpu{version="v1"}: "80"
    container_cpu{version="v2"}: "60"      # 新版收緊
    container_memory{version="v2"}: "50:critical"   # 也支援 值:severity
```

- 透過 tenant-api 寫入時，無效的 `version`（大寫、regex、空、保留字 `default`），或寫在平台沒宣告 `version` 維度的 metric 上，會在**寫入當下被拒絕並回錯誤**（不是事後才發現）。
- 不需要時把**你自己寫的**那個鍵移除，不要寫 `disable`：`disable` 關不掉版本閾值的告警，那個版本會改用不分版本的閾值繼續比對。移除後，平台若也設了這個版本的閾值，會恢復成平台的值；想改用不分版本的閾值，這時才寫 `disable`。
- 字元集：`^[a-z0-9][a-z0-9._-]*$`（對齊 `app.kubernetes.io/version` 實務值）。
- **怎麼知道生效**：v2 pod 超標時，告警會帶上你宣告的 `version="v2"` label，on-call 一眼可辨版本。⚠ 前提是平台已正確設定 KSM（見 §4 與平台搶修段）——否則閾值靜默失效。

## 2. 滾動升版時會怎樣（emergent cutover）

cutover 不是你按一個鈕，而是 **emergent**：pod 升到 v2 後，它的 metric 自動帶 `version="v2"`，就 join 到 v2 的閾值。滾動期間 v1/v2 pod 並存，**各自比各自版本的閾值**——v1 pod 比 80、v2 pod 比 60，互不干擾。升完版 v1 pod 消失，v1 閾值自然不再觸發。你不需要在升版那一刻同步改 config。

## 3. 動態降級（沒設版號的版本怎麼辦）

如果某個跑著的版本（例如 v3）你**沒有**宣告專屬閾值，它**自動 fallback 到未版號 / `version="default"` 的閾值**——不會出現「新版上線但沒人盯」的 silent gap。而且告警會**保留 metric 的真實版號**（`version="v3"`），on-call 一眼看出是哪個版本在燒。

## 4. ⛔ 適用範圍（Phase 1 Pilot — 很重要，先看）

哪些 metric 吃 `version` label，由平台在根 `_defaults.yaml` 的 `dimensions:` 宣告（清單由門檻登錄表生成，測試對照 rule pack 是否真的依 `version` 分組）。出貨時**只有兩個**：

- ✅ `container_cpu`、`container_memory`
- ❌ 其他任何 metric 寫 `{version="..."}` **不會送出**。多數（`redis_*`、`pg_*`、`mysql_*`…）的 rule 不依 `version` 分組，寫了也不會依版本生效；`container_cpu_throttle` 的 rule 雖然依 `version` 分組與比對，但它沒有宣告 `version` 維度，所以同樣不送出版本列，一律走 `version="default"` 的門檻。共用判決把它讀成 `unread`（`dimension_undeclared`；metric 拼錯或平台沒宣告時是 `no_row`），tenant-api 寫入時擋下；例外是值寫 `disable` 的報 `disable_noop`（警告），Policy-as-Code 規則指名的讀成 `read`，兩者同樣不送出。

> **silent-inert 風險（務必知道）**：版本感知靠 kube-state-metrics 暴露 pod 的版號 label。**若平台的 KSM 完全沒開 allowlist，或開了但漏列版本 label，你宣告的版本閾值會靜默失效**（所有 pod 被當成 `default`，不帶版本的閾值照常）。兩種情況都**不會通知你這個租戶**（可用 §5 的端點自查）。所以：
>
> 1. 第一次採用版本閾值前，**先與平台團隊確認 KSM 已設定**（見下方平台段）。
> 2. 平台側有 runtime 安全網 `VersionAwareThresholdInert` 告警會在誤配時通知平台團隊。它只看容器 CPU 的版本閾值：只對 memory 設版本閾值時，誤配不會有這條告警。

## 5. 租戶如何自查（版本閾值有沒有生效）

`GET /api/v1/tenants/{id}/versions`（對該租戶有讀取權限即可；需要部署設了 Prometheus 位址——tenant-api chart 的 `tenantApi.prometheusUrl`，即 `--federation-prometheus-url`；沒設回 503；Prometheus 前面有 NetworkPolicy 時也要放行 tenant-api 的 namespace）回答三件事：你的版本閾值哪些真的送出了、你的 Pod 現在跑哪些版本、版本資料本身在不在。只回版本字串與原因碼，不回時序資料。Tenant Manager 的「閾值」視窗在你有版本閾值、或正要新增時，會直接把結果寫在畫面上；沒設位址時它只會說「無法判斷」，版本打錯也不會有提示。

```json
{
  "metrics":  ["container_cpu"],
  "declared": ["v2", "v3"],
  "observed": ["v1", "v2"],
  "orphaned": ["v3"],
  "missing":  ["v1"],
  "version_data": "present",
  "truncated": false
}
```

- `declared`：exporter **實際送出**的版本閾值的版本（從 Prometheus 的 `user_threshold` 讀，不是重讀 conf.d）。寫在設定裡卻沒出現在這裡的鍵不會生效，原因看 `GET /api/v1/tenants/{id}/effective` 的 `not_served`。
- `observed`：你的 Pod 現在帶的版本，取自版本感知告警實際比對的那組序列；沒有版本 label 的 Pod 不列（它們比 default 閾值）。
- `orphaned`：寫了閾值、但沒有 Pod 在跑的版本（通常是升完版忘了刪的舊閾值）。`missing`：在跑、但沒有自己閾值的版本（會退回 default，這可能正是你要的；沒宣告任何版本閾值時一律為空）。
- `version_data` 決定上面兩組能不能判讀，只有 `present` 時才計算 `orphaned`／`missing`，其他情況兩者都是 `[]`，不要讀成「沒有孤兒」：

| `version_data` | 意思 | 你該做什麼 |
|---|---|---|
| `present` | 至少一個 Pod 帶版本 label | 看 `orphaned`／`missing` |
| `no_pods` | 這個租戶目前沒有任何 Pod 序列 | 確認工作負載在跑、namespace 對得上 |
| `pod_labels_absent` | Pod 在跑，但 kube-state-metrics 沒送任何 Pod label（allowlist 沒開） | 找平台團隊，見下方平台段；這時版本閾值**全部不生效**，CPU／記憶體告警改用沒有指定版本的閾值 |
| `pods_unversioned` | 有 Pod label，但沒有 Pod 帶 `app.kubernetes.io/version`（或 allowlist 沒列這個 label） | 在 Pod template 加上 `app.kubernetes.io/version`；仍是這個值就找平台確認 allowlist |
| `prometheus_unavailable` | 查詢 Prometheus 失敗 | 稍後重試；這時所有清單都是空的、不代表任何結論 |

---

## For Platform Operators: KSM Allowlist Remediation

> **此段為平台維運 / SRE。** 若你是被 `VersionAwareThresholdInert` 告警導到這裡：**這不是租戶的 YAML 寫錯，是 kube-state-metrics 沒暴露 pod 版號 label**，導致那個 kube-state-metrics 所在叢集的版本感知閾值靜默失效（只有一個叢集時，就是整個平台）。以下是搶修步驟。標題保持英文 + 穩定，因為告警的 `runbook_url` 直連此 anchor（勿改名）。
>
> **多個叢集時**：每個叢集有自己的 kube-state-metrics。在收了各叢集資料的 Prometheus 上，這條告警對「設了版本閾值的租戶有 Pod、卻完全沒有 Pod label 資料」的每個叢集各發一則，告警的 `da_cluster` 與 annotation 指出要修的是哪個叢集的 KSM；別的叢集設好了不會讓它不響，只跑其他租戶的叢集不會響（[ADR-401](../adr/401-multi-cluster-deployment.md)「多叢集同租戶」）。
>
> **它不響的一種情況**：設了版本閾值的租戶全都沒有任何 Pod（沒有 `kube_pod_info` 序列；不分 phase，Pending 或已結束但還沒刪掉的 Pod 也算有）。即使別的租戶有 Pod、KSM 也沒暴露 pod label，告警也不響（以前會響）；那個租戶的第一個 Pod 出現後才會響。

### 根因

ADR-102 §2 的版號注入靠 `kube_pod_labels{label_app_kubernetes_io_version="..."}`。但 **kube-state-metrics 預設不暴露任何 pod label**（`kube_pod_labels` 連 series 都沒有），必須用 `--metric-labels-allowlist` 顯式開啟。真叢集實證：預設 KSM → 零 version label。這時規則改從 KSM 一定會送的 `kube_pod_info` 取得 Pod，一律當成沒有版本（`default`）：CPU／記憶體告警仍以沒有指定版本的閾值判斷，只有版本閾值不生效。

### 搶修（k8s）

確認並修正 KSM 部署的 args：

```bash
# 1. 看 KSM 現在有沒有 allowlist
kubectl -n monitoring get deploy kube-state-metrics -o jsonpath='{.spec.template.spec.containers[0].args}'

# 2. 沒有 app.kubernetes.io/version 的話，補上（本 repo 的 deployment 已內建此 arg）
#    args 應包含：
#    --metric-labels-allowlist=pods=[app.kubernetes.io/version]

# 3. 驗證修好（應看到 label_app_kubernetes_io_version="vN"）
kubectl -n monitoring port-forward svc/kube-state-metrics 8080:8080 &
curl -s localhost:8080/metrics | grep -E 'kube_pod_labels\{.*label_app_kubernetes_io_version'
```

repo 內 `k8s/03-monitoring/deployment-kube-state-metrics.yaml` 已內建此 arg，並有 static lint `check_ksm_version_allowlist.py` 在 CI 攔截誤配。可重現的真叢集驗證腳本見 repo 的 `tests/manual/rulepack-e2e/run.sh`。

### 已知邊界

`VersionAwareThresholdInert` 抓的是「KSM 完全沒暴露 pod label」。若 allowlist 設了但**只含別的 label**（沒有 `app.kubernetes.io/version`），runtime sentinel 不會 fire。repo 的 static lint `check_ksm_version_allowlist.py` 只檢查本 repo `k8s/` 底下的 manifest；你自己部署的 KSM（例如 kube-prometheus-stack 帶的那一個）沒有東西替你擋，部署後在 Prometheus 查 `count(kube_pod_labels{label_app_kubernetes_io_version!=""})`：KSM target 是 up、`kube_pod_labels` 查得到，Pod 也確實掛了這個 label，這條卻查不到結果，就是 allowlist 沒含它。
