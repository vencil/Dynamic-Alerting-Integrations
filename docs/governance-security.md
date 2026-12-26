---
title: "治理、稽核與安全合規"
tags: [governance, security, audit]
audience: [platform-engineer, security]
version: v2.9.0
lang: zh
---
# 治理、稽核與安全合規

> **Language / 語言：** | **中文（當前）** | [English](./governance-security.en.md)

> 相關文件：[Architecture](architecture-and-design.md) · [GitOps Deployment](integration/gitops-deployment.md) · [Custom Rule Governance](custom-rule-governance.md)

---

## 治理與稽核 (Governance & Audit)

### 自然稽核跡 (Natural Audit Trail)

每個租戶 YAML ⟷ Git 歷史記錄：

```bash
$ git log --follow conf.d/db-a.yaml
commit 5f3e8a2 (HEAD)
Author: alice@db-a-team.com
Date:   2026-02-26

    Increase MariaDB replication_lag threshold from 10s to 15s

    Reason: High load during 6-9pm peak hours
    Ticket: INCIDENT-1234

commit 1a2c5b9
Author: bob@db-a-team.com
Date:   2026-02-20

    Add monitoring for new Redis cluster
    Metric: redis_memory_usage_percent
    Default: 75% warning, 90% critical
```

> **git 稽核 vs 執行期 ConfigMap 稽核**：上面的 git 歷史是**設定來源**的天然稽核跡；但彙整渲染後的跨租戶 ConfigMap 是**執行期**產物，其「叢集內竄改」偵測需要 off-cluster kube-apiserver audit（tamper-evident-from-inside）。operator RBAC 收斂基線 + audit policy 見 [跨租戶 ConfigMap 硬化](cross-tenant-configmap-hardening.md)。

### 權責分離 (Separation of Duties)

| 角色 | 職責範圍 | 可修改 | 無法修改 |
|------|---------|--------|---------|
| **Platform Team** | 全域預設、Rule Pack 維護、enforced routing | `_defaults.yaml`、`_routing_enforced`、`_routing_defaults`、Rule Pack YAML | 租戶覆蓋 |
| **Domain Expert** | 特定 DB 類型的 Rule Pack | `rule-packs/rule-pack-<db>.yaml` | 平台預設、其他 DB |
| **Tenant Team** | 自身閾值、路由、運營模式 | `<tenant>.yaml` 中的閾值三態、`_routing`(含 overrides)、`_silent_mode`、`_state_maintenance`、`_severity_dedup` | 預設值、state_filters、其他 tenant |

Git RBAC（搭配 `.github/CODEOWNERS`）：
```bash
# CODEOWNERS — PR 自動指派 reviewer
conf.d/_defaults.yaml                @<org>/platform-team
conf.d/db-a.yaml                     @<org>/team-db-a
rule-packs/                          @<org>/dba-team
```

詳見 [GitOps 部署指南](integration/gitops-deployment.md) 的 tenant 自助設定範圍。

### API RBAC (v2.5.0+)

tenant-api 透過 `_rbac.yaml` 控制 API 層級的讀寫權限。RBAC Manager 以原子指標（`atomic.Pointer`）熱更新，檔案變更後無需重啟（輪詢間隔為 `reloadInterval`，預設 `30s`）。

⛔ **`_rbac.yaml` 的位置隨部署姿態而異，出貨預設不在 `conf.d/`**：

| 部署姿態 | `--rbac` / `TA_RBAC_PATH` | 實際來源 |
|---------|---------------------------|---------|
| k8s raw manifest | `/etc/rbac/_rbac.yaml` | ConfigMap `rbac-config` |
| Helm chart | `/etc/rbac/_rbac.yaml` | ConfigMap `rbac-config`（內容來自 values 的 `rbac._rbacYaml`） |
| try-local / QUICKSTART | `/conf.d/_rbac.yaml` | `conf.d` 目錄本身 |

**沒有 open mode：沒有規則就一律拒絕，含讀取**。完全沒有設定 RBAC 路徑（既不帶 `--rbac`、也不設 `TA_RBAC_PATH`）、檔案不存在、或檔內沒有任何規則（群組為空），都 **拒絕所有存取，含讀取**。早期版本在未設 RBAC 路徑時進入 open-read mode（所有已認證使用者可讀、無人可寫），並有 `--rbac-empty-open` / `TA_RBAC_EMPTY_OPEN` 可在空設定下恢復它；兩者都已刪除（[ADR-305](adr/305-tenant-api-establishes-caller-identity-only-inside-its-own-pod.md) §7），部署仍帶著該環境變數時，tenant-api 以「未知 `TA_*` 變數」拒絕啟動。`--rbac=` 或 `TA_RBAC_PATH` 設成空字串則拒絕啟動：模板沒渲染到值是設定錯誤，該在啟動時就看見（[#2491](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2491)）。

**每條規則至少要授予一種權限**：`permissions` 不寫、寫成 null 或空清單，或含 `read`／`write`／`admin` 以外的值（大小寫須相符），整份 `_rbac.yaml` 都是載入錯誤——啟動即失敗，熱更新則保留上一份可用的設定並記 WARN。這類規則不授予任何權限，卻仍算命中呼叫者，先前會讓列表端點列出以 id 讀取時回 403 的租戶。`docs/schemas/rbac.schema.json` 以同一條規則在提交前把關。唯一的差異是清單內的 null 元素（`[read, null]`）：YAML 解碼器會在 loader 看到之前把它丟掉，loader 因此以剩下的值保留這條規則，只有 schema 會拒收。

### RBAC 救援 SOP（Break-Glass Procedure）

當管理員不慎修改 `_rbac.yaml` 導致所有人（包括自己）喪失 API 寫入權限時，依照以下步驟恢復。

**步驟 0（必做）：先確認你的 `_rbac.yaml` 從哪裡來**

```bash
kubectl -n <namespace> get deploy tenant-api -o yaml | grep -A1 -e 'TA_RBAC_PATH' -e '--rbac='
```

顯示檔案路徑，部署用的是哪一個就改哪一個。

⚠️ 出貨的 k8s / Helm 部署讀的是 **ConfigMap `rbac-config`**，不是 git repo 裡的 `conf.d/_rbac.yaml`。對這兩種姿態，編輯 git 的 `conf.d/_rbac.yaml` 不會有任何效果——走情境 A。

**情境 A：來源是 ConfigMap（k8s / Helm 出貨預設）**

```bash
# Helm 部署：改 values 再 upgrade（留下可回溯的變更，優先採用）
vi values.yaml   # rbac._rbacYaml：加回 admin 群組的 write/admin 權限
helm upgrade <release> <chart> -n <namespace> -f values.yaml

# 或直接編輯 ConfigMap（僅限緊急情況，事後須回寫 values / Git）
kubectl edit configmap rbac-config -n <namespace>
```

ConfigMap 更新後**不是即時生效**：kubelet 需先把新內容同步到掛載的 volume，tenant-api 進程內的 config watcher 才會在下一個輪詢週期（`reloadInterval`，預設 `30s`）載入。兩段延遲相加。

**情境 B：來源是 git 管理的 `conf.d`（try-local / QUICKSTART）**

```bash
git clone <repo-url> && cd <repo>
vi conf.d/_rbac.yaml   # 加回 admin 群組的 write/admin 權限
git add conf.d/_rbac.yaml
git commit -m "fix: restore admin RBAC permissions (break-glass)"
git push
```

**⛔ 不要刪除 `_rbac.yaml`**

本節早期版本曾建議「刪掉 `_rbac.yaml` 回到 open-read mode 恢復可見性」。即使在 open-read mode 還存在時，實際行為也與此相反；現在它已刪除（見上方 API RBAC 一節）。刪檔的效果依姿態而異：

- **ConfigMap 來源**：刪掉 git 裡的 `conf.d/_rbac.yaml` 是 no-op——RBAC 不讀那個路徑，權限完全不變。
- **`conf.d` 來源**：檔案消失即空群組集，fail-closed 生效 → **全站 403（含讀取）**，比原本的狀態更糟。

要縮小權限請改內容，不要刪檔。

**預防措施**：建議在 CI 中加入 `_rbac.yaml` 的 pre-merge 檢查——確認至少一個群組擁有 admin 權限，防止意外提交空權限配置。

### 配置驗證與合規

v1.7.0 起，`validate_config.py` 提供一站式配置驗證，涵蓋：

1. **YAML 格式驗證** — 語法正確性
2. **Schema 與鍵的驗證** — validate-config 的 `json_schema` 列依 JSON Schema 檢查值的形狀（定義見 [docs/schemas/](schemas/README.md)）；沒有讀取端讀的 key（拼錯的 key）由 `routes` 列以共用的鍵判決報出（[ADR-205](adr/205-keys-no-reader-reads-are-judged-by-measurement.md)）
3. **路由驗證** — `generate_alertmanager_routes.py --validate` 檢查 receiver 結構 + domain allowlist
4. **Custom Rule Lint** — `lint_custom_rules.py` deny-list 合規檢查
5. **版號一致性** — `bump_docs.py --check` 確認三條版號線同步

```bash
# 一站式驗證（CI 可直接消費 JSON 輸出）
da-tools validate-config --config-dir conf.d/ --json
```

---

## 安全合規 (Security Compliance)

### SAST 自動化測試（7 條規則）

`tests/shared/test_sast.py` 對 `scripts/tools/` 全部 Python 檔案進行 AST 層掃描，**在 CI（`ci.yml`）執行、非 pre-commit hook**——改 `scripts/tools/**` 後本地以 `pytest tests/shared/test_sast.py` 驗證。

| # | 規則 | 偵測方式 | 嚴重度 |
|---|------|---------|--------|
| 1 | `open()` 必須帶 `encoding="utf-8"`；原始碼不得以 UTF-8 BOM 開頭 | BOM 讀 bytes 前綴判定（本檔）；`open()` 的 encoding 由 pre-commit `open-encoding-audit` 判定，只認 builtin `open()`，不在本檔 | High |
| 2 | `subprocess` 禁止 `shell=True` | AST 掃描 subprocess.run/call/Popen keywords | Critical |
| 3 | 寫入檔案需搭配 `os.chmod(0o600)` | 同函式內 write-open + chmod 配對（advisory） | Medium |
| 4 | 禁止不安全的 YAML 讀法；讀 YAML 一律經 `_lib_yaml_strict`（以 PyYAML 的 safe loader 為基底，重複鍵即拒收） | **bandit B506**（`.github/workflows/security-audit.yaml`，hard-fail）；`tests/shared/test_yaml_strict_only.py` 擋下 `_lib_yaml_strict` 以外的 PyYAML 讀取入口；`tests/shared/test_sast.py` 裡的 AST 實作已於 #1643 移除 | Critical |
| 5 | 禁止硬編碼機密（password/token/secret/api_key） | Regex 掃描，排除環境變數引用和 placeholder | High |
| 6 | 禁止危險函式（eval/exec/pickle.load/os.system） | AST 掃描內建函式 + 模組函式 | Critical |
| 7 | 錯誤訊息必須路由到 stderr（`ERROR`/`Error` 開頭的 `print()` 需帶 `file=sys.stderr`） | AST 掃描 print() call 的 args 與 keywords | Medium |

### Go 元件安全

| 檢查 | 說明 |
|------|------|
| ReadHeaderTimeout (G112) | 防 Slowloris 攻擊，`http.Server` 必須設置（目前 3s） |
| 完整 Timeout 套件 | ReadTimeout 5s, WriteTimeout 10s, IdleTimeout 30s, MaxHeaderBytes 8192 |
| G113 | Uncontrolled memory consumption |
| G114 | 禁止使用 `http.Request.RequestURI`（不安全，用 URL.Path） |

### Python 型別系統規範

所有 `_lib_*.py` 子模組須加入完整型別提示（PEP 484）。⚠️ 這是撰寫規範，不是閘門：CI 與 pre-commit 目前都不跑任何 Python 型別檢查器，型別提示的正確性只靠 review。新增工具應在 shared library 層補充型別，新工具檔若涉及檔案 I/O / HTTP 請求應標註返回型別。

### Python SSRF 保護

`_lib_prometheus.py` 中的 `_validate_url_scheme()` 對所有 HTTP 請求做 URL scheme 白名單驗證（僅允許 http/https），搭配 timeout 限制。

### 機密管理 (Secret Management)

| 元件 | 機制 |
|------|------|
| MariaDB | K8s Secret (`mariadb-credentials`) + `.my.cnf` 掛載（`defaultMode: 0400`） |
| Grafana | K8s Secret (`grafana-credentials`) + `secretKeyRef` 引用 |
| Makefile `shell` target | `--defaults-file=/etc/mysql/credentials/.my.cnf`（不在指令中暴露密碼） |
| Helm values | 密碼預設為空字串，必須在安裝時提供：`--set mariadb.rootPassword=$(openssl rand -base64 24)` |

### Container 安全加固

所有容器遵循最小權限原則：

| 容器 | runAsNonRoot | readOnlyRootFilesystem | drop ALL caps | allowPrivilegeEscalation |
|------|:-----------:|:---------------------:|:-------------:|:------------------------:|
| threshold-exporter | ✓ | ✓ | ✓ | ✓ |
| Prometheus | ✓ | ✓ | ✓ | ✓ |
| Alertmanager | ✓ | ✓ | ✓ | ✓ |
| config-reloader | ✓ | ✓ | ✓ | ✓ |
| Grafana | ✓ | ✓ | ✓ | ✓ |
| MariaDB | — | — | ✓ | ✓ |
| mysqld-exporter | — | ✓ | ✓ | ✓ |
| kube-state-metrics | ✓ | ✓ | ✓ | ✓ |

所有 Pod 設定 `seccompProfile: RuntimeDefault`。自建 image 的基底 pin 到哪一層（patch／minor）因元件而異，見下一節。

### Container Image Security

**三層防護策略：**

1. **Base image pin** — 基底 image 寫死版本 tag（不用 `latest` 這種浮動 tag），避免 CI cache 凍結在舊版；threshold-exporter 例外，見下表
2. **Build-time upgrade** — 建置時跑 `apk --no-cache upgrade`，拉最新 point-release 修補
3. **Attack surface reduction** — 拿掉用不到的東西：da-portal 移除 nginx 的 image-filter／xslt 模組，threshold-exporter 用 distroless（沒有 shell 與 package manager）

⚠️ 下表**刻意不寫版本號**——版本以各元件 Dockerfile 的 `FROM` 為準（唯一來源），文件只說明策略。

| Image | 基底（版本見 Dockerfile） | Pin 到哪一層 | 強化重點 |
|-------|------|---------|---------|
| threshold-exporter | distroless static（[Dockerfile](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/threshold-exporter/app/Dockerfile)） | `nonroot` tag，會隨上游移動（非 digest） | 無 shell／apk／libc／openssl，Go 內建 crypto |
| da-tools | python-alpine（[Dockerfile](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/da-tools/app/Dockerfile)） | python patch + alpine minor | `apk upgrade` |
| da-portal | nginx-alpine（[Dockerfile](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/da-portal/Dockerfile)） | nginx minor + alpine minor | `apk upgrade`；移除 image-filter／xslt 模組（連帶移除 libavif／gd／libxml2），libavif 仍在就讓 build 失敗 |
| tenant-api | alpine（[Dockerfile](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/tenant-api/Dockerfile)） | alpine minor | `apk upgrade`；需要 `git`（GitOps 寫入） |
| recipe-preview | python-alpine（[Dockerfile](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/recipe-preview/Dockerfile)） | python patch + alpine minor | `apk upgrade` |

**CI 掃描：** 每個 release job 都在**發布前**執行 Trivy 掃描（CRITICAL + HIGH，`ignore-unfixed`）：image 先只推到候選 tag，掃的是那個 digest；有已修復的高危漏洞時 job 失敗，正式版號 tag（`:v<version>`／`:latest`）、Helm chart、簽章與 GitHub Release 都不會產生。通過後正式 tag 指向**同一個已掃描的 digest**（[#1278](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1278)）。更早的預警來自每晚對同一批 image 的掃描。見 `.github/workflows/release.yaml` 與 `.github/workflows/nightly-image-scan.yaml`。

**企業 Registry 建議：** 定期 rebuild（建議每月或 CVE 公告後 48h 內）。設定 Trivy/Grype 排程掃描已上架 image。

**CVE 追蹤紀錄：**

- **CVE-2025-15467 (openssl, CVSS 9.8)**：CMS AuthEnvelopedData stack buffer overflow → pre-auth RCE。影響 OpenSSL 3.0–3.6。修復：Alpine 3.22 含修補版 `libssl3`。threshold-exporter 不受影響（distroless + Go 內建 crypto）。
- **CVE-2025-48174 (libavif, CVSS 4.5–9.1)**：`makeRoom()` integer overflow → buffer overflow。影響 libavif < 1.3.0。修復：Alpine 3.22 ships libavif >= 1.3.0。da-portal 另外移除 nginx 的 image-filter 模組，連帶移除 libavif（static file server 不需要圖片處理 library），build 時若 libavif 仍在就失敗。threshold-exporter 不受影響（distroless 無 libavif）。
- **CVE-2025-48175 (libavif, CVSS 4.5–9.1)**：`rgbRowBytes` 等乘法 integer overflow。與 CVE-2025-48174 同批修復（libavif >= 1.3.0）。
- **CVE-2026-1642 (nginx, CVSS 5.9)**：SSL upstream injection — MITM 可在 TLS handshake 前注入明文回應。影響 nginx < 1.28.2。修復：da-portal 的 nginx 基底須 ≥ 1.28.2（目前版本見 [Dockerfile](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/da-portal/Dockerfile) 的 `FROM`）。

### NetworkPolicy（Ingress + Egress）

Default deny-all（Ingress + Egress）+ 逐元件白名單：

| 元件 | Ingress 來源 | Egress 目的 |
|------|-------------|------------|
| Prometheus | monitoring namespace (9090) | tenant ns 9104/8080, Alertmanager 9093, kube-state-metrics, VictoriaLogs 9428（/metrics）, DNS, K8s API 6443 |
| Alertmanager | Prometheus (9093) | DNS, webhook HTTPS 443（封鎖 cloud metadata 169.254.169.254） |
| Grafana | monitoring namespace (3000) | Prometheus 9090, VictoriaLogs 9428, 外部 HTTPS 443（grafana.com 外掛安裝；封鎖 cloud metadata 169.254.169.254）, DNS |
| VictoriaLogs（helm） | 9428，只放行 `auth.consumers` 各項的 `from`（Vector：`vector` namespace 且帶其 pod 標籤；Grafana、chargeback-aggregator、federation-gateway／reconciler：同 namespace 的 pod 標籤）與 `networkPolicy.scrapers`（Prometheus）——與 vmauth 授權同一份清單 | 無 |
| federation-gateway（helm） | listenPort（`networkPolicy.allowedNamespaces`，空＝全叢集）；audit metrics 埠（Prometheus 所在 namespace） | DNS, upstream 所在 namespace 的 `upstream.port` |
| chargeback-aggregator（helm） | 無 | DNS, VictoriaLogs 9428 |
| federation-proxy（helm） | listenPort，只放行 federation-gateway 的 pod 標籤（`networkPolicy.gatewaySelector`／`gatewayNamespace`） | DNS, upstream 所在 namespace 的 upstream port（預設 Prometheus 9090） |
| threshold-exporter | Prometheus (8080) | DNS only |
| kube-state-metrics | Prometheus (8080/8081) | K8s API 6443, DNS |
| tenant-api | 4180（oauth2-proxy，全叢集）；**8080 只放行 pod 級白名單**：Prometheus（raw 部署的 `app=prometheus`，以及 Prometheus Operator／kube-prometheus-stack 的 `app.kubernetes.io/name=prometheus`）。8080 只提供 `/health`、`/ready` 與 `/metrics`，API 在 pod 內的 Unix socket 上（[ADR-305](adr/305-tenant-api-establishes-caller-identity-only-inside-its-own-pod.md) §2、§3）。清單以 helm values `networkPolicy.internalPortAllow` 為準，每一組都預設放行、也關不掉（清空 selector 會讓 `helm template` 失敗） | Egress opt-in（`networkPolicy.egress.enabled`，預設 off）；啟用後 DNS + Prometheus 9090 + `extraEgress`（K8s API / git forge） |
| da-portal（純靜態） | listenPort，僅 `allowedNamespaces`（monitoring + `ingress-nginx`〔values 預設；換成你的 ingress controller ns〕；**不含租戶 ns**） | 無（不轉送任何請求，連 DNS 都不需要） |

> ⛔ **8080 不再提供 API（[ADR-305](adr/305-tenant-api-establishes-caller-identity-only-inside-its-own-pod.md) §2、§3；GHSA-3g2h-rf85-5rrv）**：tenant-api 的 API 只在 pod 內 Unix socket 上、經同一個 pod 的 oauth2-proxy 進來；8080 只有 `/health`、`/ready`、`/metrics`（精確比對，其餘 404），帶任何身分 header（`X-Forwarded-Email`、`X-Forwarded-Groups`、oauth2-proxy 設定檔注入的 claim header）的請求一律 400。所以能連到 8080 不再等於能主張任意身分。上表 8080 的 pod 級白名單（只剩 Prometheus）與 `networkPolicy.enabled=false` 的硬失敗仍在（縱深）；舊拓樸轉送身分的 recipe-preview 與 da-portal relay 兩組放行已刪除，values 仍設定它們即拒絕 render——這兩個元件移進 tenant-api 的 pod 之前，CNI 執行 NetworkPolicy 且沒有其他政策放行時，它們經 8080 的連線被丟棄（呼叫端看到逾時）；連線到得了 8080 時（CNI 不執行，或另有政策放行）得到 404／400。tenant-api namespace 另掛 **default-deny-ingress**（`podSelector:{}`，僅 Ingress）。da-portal chart 只剩純靜態部署：沒有 oauth2-proxy、沒有反向代理，`values.schema.json` 拒收 `portal.tenantApiUrl`、`oauth2Proxy` 等已刪除的 key，此限制為 render-time、**不依賴 CNI**。

> ⚠️ **NetworkPolicy 需 CNI 支援才生效（避免安全劇場）**：上表所有 Ingress/Egress 白名單、8080 pod 級限制、default-deny-ingress **全部依賴叢集 CNI 實作 NetworkPolicy**。若 CNI 不支援（基礎版 Flannel、部分雲廠商預設簡易 CNI），K8s API server 仍會「接受」這些物件、`helm install` 也照樣成功，但流量**完全不受限**，形成 *security theater*（看似封鎖、實際全開）。對 tenant-api 而言，ADR-305 之後 8080 只有 probe 與 metrics、帶身分 header 一律 400，所以這裡失守不再等於身分可被冒用；但其他元件的白名單同樣失效。**生產部署務必使用 NetworkPolicy-aware CNI（Calico / Cilium / Antrea）**，並以「實際送一個應被拒的封包」實測 enforcement，不可只看 `helm install` 成功。這也是 tenant-api 改以 L7 拓樸建立身分（[ADR-305](adr/305-tenant-api-establishes-caller-identity-only-inside-its-own-pod.md)：身分只在 pod 內 Unix socket 上、經同一個 pod 的 oauth2-proxy 建立，與 CNI 無關）、而本節的 NetworkPolicy 只當縱深的原因。

> ⚠️ **L4 涵蓋限制（即使 CNI 正確 enforce 仍有結構性繞過面）**：pod 級 NetworkPolicy 是縱深、非信任邊界，以下兩類繞過 L4 防不住。ADR-305 之前它們能讓攻擊者經 8080 主張任意身分；現在 8080 不提供 API、對身分 header 回 400，繞過只剩下打到 probe 與 metrics：
> - **同 namespace label 偽造（lateral movement）**：`podSelector` 盲信 pod label。若 monitoring ns 內某 pod 取得 `patch` / `create pods` 的 RBAC（或某 operator 以使用者輸入為 label 生成物件），攻擊者可自貼 `app=prometheus` 騙過 8080 白名單。
> - **host-network 降維**：NetworkPolicy 只治理 pod netns。`hostNetwork: true` 的 pod（node-exporter / fluentd 等特權 DaemonSet）或被攻破的 node 本身，可從 host netns 直接向 tenant-api Pod IP:8080 發包，多數 CNI 對此 local routing 預設放行 → 繞過規則。

### Portal 安全標頭

portal 的每個回應都帶 X-Frame-Options (DENY)、X-Content-Type-Options (nosniff)、Referrer-Policy、Permissions-Policy、Content-Security-Policy（限制 script/style/connect 來源）、Strict-Transport-Security (HSTS)。三種部署（image 本身、`helm/da-portal`、`helm/tenant-api` 的 portal 容器）的這組標頭只寫在 [`components/da-portal/security-headers.conf`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/da-portal/security-headers.conf)（image 的 nginx 設定以 `include` 載入），快取規則只寫在 [`components/da-portal/nginx.conf`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/da-portal/nginx.conf)；兩個 chart 帶的是測試比對的生成副本。image 的 CSP 不允許 inline script 與 style；chart 的副本暫時保留 `'unsafe-inline'`，因為 chart 可能搭配還有 inline script 的舊版 image，等帶這個檔的 portal 版本發布後改為 include image 內的檔案（[#4984](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4984)）。自訂 nginx 時，location 裡不要加 `add_header`：nginx 會因此不送 server 層的整組安全標頭。

---

> 本文件從 [`architecture-and-design.md`](architecture-and-design.md) 獨立拆分。

## 相關資源

| 資源 | 相關性 |
|------|--------|
| [Custom Rule Governance](./custom-rule-governance.md) | 規則治理模型 |
| [規則生命週期治理（§7 全 tier 視圖）](./custom-rule-governance.md) | 規則生→老→病→死的橫切治理 + 成熟度限制（遷入評估必讀） |
| [GitOps Deployment](integration/gitops-deployment.md) | 部署安全、RBAC |
| [Testing Playbook](./internal/testing-playbook.md) | SAST 測試執行 |
| [跨租戶 ConfigMap 硬化](./cross-tenant-configmap-hardening.md) | operator RBAC 收斂基線 + off-cluster 稽核（PCI Req 7/10 · SOC 2 CC6/CC7）|
