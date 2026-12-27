# da-tools (v0.0.0-dev)

<!-- 標題版號、映像 tag 與 build.sh 的版號由 bump_docs.py 在發版時更新。 -->

> 平台的命令列工具箱：檢查 conf.d、匯入既有規則、產生 Alertmanager 路由、診斷租戶。全部包在一個容器映像裡，不必 clone repo 或裝 Python。

| 你想要 | 看這裡 |
|---|---|
| 2 分鐘內看它擋下一份壞設定 | [QUICKSTART](app/QUICKSTART.md) |
| 知道該用哪個命令 | [命令](#命令) |
| 查某個命令的旗標、輸出、結束碼 | [CLI 參考](../../docs/cli-reference.md) |
| 安裝到離線環境、驗證簽章 | [安裝指南](../../docs/migration-toolkit-installation.md) |
| 照角色一步步上手 | [平台工程師](../../docs/getting-started/for-platform-engineers.md)、[領域專家](../../docs/getting-started/for-domain-experts.md)、[租戶](../../docs/getting-started/for-tenants.md) |
| 改這個元件的程式 | [自己 build](#自己-build) |

## 怎麼執行

版號請填 [Releases](https://github.com/vencil/Dynamic-Alerting-Integrations/releases) 上的；原始碼裡 `-dev` 結尾的是佔位值，映像庫沒有。

⚠️ 目前請填 v2.9.0；v2.9.1 沒有發布映像。 <!-- image-caveat: v2.9.0 -->

讀檔案的命令，把 conf.d 掛進容器：

```bash
docker run --rm -v $(pwd)/conf.d:/data/conf.d:ro \
  ghcr.io/vencil/da-tools:v0.0.0-dev \
  validate-config --config-dir /data/conf.d
```

查 Prometheus 的命令，給它位址：

```bash
docker run --rm --network=host \
  -e PROMETHEUS_URL=http://localhost:9090 \
  ghcr.io/vencil/da-tools:v0.0.0-dev \
  diagnose db-a
```

- **`localhost` 是容器自己**：Linux 加 `--network=host`；Docker Desktop 用 `http://host.docker.internal:9090`；叢集內用 Service 名稱。
- **要寫檔的命令**加 `--user $(id -u):$(id -g)`，否則容器的使用者（uid 10001）可能寫不進掛載的目錄。
- **說明文字的語言**：加 `-e DA_LANG=zh` 或 `en`。
- **結束碼**：`0` 沒問題，`1` 檢查發現問題，`2` 用法或環境錯誤、沒有得到結論。少數命令另有其他碼，見 [CLI 參考](../../docs/cli-reference.md)。
- ⛔ **v2.9.0 映像的 `tenant-verify` 相反**：`2` 是不一致，`1` 是用法錯誤。 <!-- image-caveat: v2.9.0 -->

只需要 `guard` 與 `parser`、又不想跑容器時，可以[下載單一執行檔](../../docs/migration-toolkit-installation.md)；其他命令沒有單一執行檔，不用容器時從 repo 執行 `python3 components/da-tools/app/entrypoint.py <命令>`。

## 命令

⚠️ `validate` 與 `validate-config` 是兩個命令：前者比對新舊規則觸發的告警，後者檢查設定檔。

⚠️ v2.9.0 映像還沒有 `threshold-govern`、`explain-keys`、`generator-service`、`compile-custom-alerts`、`migrate-credentials`、`migrate-builtin-defaults`。 <!-- image-caveat: v2.9.0 -->

<!-- DATOOLS_STAGES_START -->
<!-- 由 scripts/tools/dx/generate_datools_command_docs.py 從 components/da-tools/app/entrypoint.py 的 STAGES／COMMANDS／CORE_COMMANDS 產生；要改分組或用途，改那張表後跑 --generate，不要直接改這裡。 -->

### 先學這幾個

`da-tools --help` 只列這些；全部命令用 `da-tools --help --all`。

**租戶**

| 命令 | 用途 |
|------|------|
| [`validate-config`](../../docs/cli-reference.md#validate-config) | 一站式配置驗證 (YAML + schema + routing + policy) |
| [`check-alert`](../../docs/cli-reference.md#check-alert) | 查詢租戶的告警觸發狀態 |
| [`explain-route`](../../docs/cli-reference.md#explain-route) | 路由合併管線除錯器 (四層展開 + 設定檔擴展) |
| [`baseline`](../../docs/cli-reference.md#baseline) | 觀察指標並建議閾值 |
| [`backtest`](../../docs/cli-reference.md#backtest) | 根據歷史資料回測閾值變更 |
| [`alert-quality`](../../docs/cli-reference.md#alert-quality) | 警報品質評估 (震盪/閒置/延遲分析) |

**平台**

| 命令 | 用途 |
|------|------|
| [`init`](../../docs/cli-reference.md#init) | 在客戶 repo 初始化 Dynamic Alerting 整合骨架 (CI/CD + conf.d + Kustomize) |
| [`onboard`](../../docs/cli-reference.md#onboard) | 分析現有 Alertmanager/Prometheus 配置以供遷移 |
| [`scaffold`](../../docs/cli-reference.md#scaffold) | 互動式生成租戶配置 |
| [`validate-config`](../../docs/cli-reference.md#validate-config) | 一站式配置驗證 (YAML + schema + routing + policy) |
| [`guard`](../../docs/cli-reference.md#guard) | 驗證 conf.d/ 樹是否安全 (schema + cardinality；路由交給 generate-routes) 子命令: defaults-impact / served-values / effective / confd-split |
| [`config-diff`](../../docs/cli-reference.md#config-diff) | GitOps PR 審查的目錄級配置差異 |
| [`generate-routes`](../../docs/cli-reference.md#generate-routes) | 租戶 YAML → route/receiver/inhibit 合併進 Alertmanager 設定 |
| [`offboard`](../../docs/cli-reference.md#offboard) | 租戶配置預檢和移除 |

### 全部命令

每個命令一行的用途見 `da-tools --help --all`；點命令名看完整說明。

| 階段 | 你想做什麼 | 用哪些命令 |
|------|------------|------------|
| **Discover** | 認識客戶現有環境，盤點待遷移範圍 | [`blind-spot`](../../docs/cli-reference.md#blind-spot)、[`onboard`](../../docs/cli-reference.md#onboard)、[`parser`](../../docs/cli-reference.md#parser) |
| **Onboard** | 建立新租戶、bootstrap CI/CD | [`migrate`](../../docs/cli-reference.md#migrate)、[`scaffold`](../../docs/cli-reference.md#scaffold)、[`grafana-import`](../../docs/cli-reference.md#grafana-import)、[`init`](../../docs/cli-reference.md#init) |
| **Validate** | commit／PR 前驗 schema、路由、基數、政策 | [`lint`](../../docs/cli-reference.md#lint)、[`analyze-gaps`](../../docs/cli-reference.md#analyze-gaps)、[`validate-config`](../../docs/cli-reference.md#validate-config)、[`config-diff`](../../docs/cli-reference.md#config-diff)、[`drift-detect`](../../docs/cli-reference.md#drift-detect)、[`evaluate-policy`](../../docs/cli-reference.md#evaluate-policy)、[`opa-evaluate`](../../docs/cli-reference.md#opa-evaluate)、[`guard`](../../docs/cli-reference.md#guard) |
| **Cutover** | 影子監控 → 正式切換 | [`validate`](../../docs/cli-reference.md#validate)、[`backtest`](../../docs/cli-reference.md#backtest)、[`cutover`](../../docs/cli-reference.md#cutover)、[`shadow-verify`](../../docs/cli-reference.md#shadow-verify) |
| **Operate** | 日常健康檢查、噪音治理、容量預測 | [`check-alert`](../../docs/cli-reference.md#check-alert)、[`diagnose`](../../docs/cli-reference.md#diagnose)、[`batch-diagnose`](../../docs/cli-reference.md#batch-diagnose)、[`alert-quality`](../../docs/cli-reference.md#alert-quality)、[`alert-correlate`](../../docs/cli-reference.md#alert-correlate)、[`cardinality-forecast`](../../docs/cli-reference.md#cardinality-forecast) |
| **Tune** | 觀測 baseline、推薦閾值、改 conf.d | [`baseline`](../../docs/cli-reference.md#baseline)、[`patch-config`](../../docs/cli-reference.md#patch-config)、[`threshold-recommend`](../../docs/cli-reference.md#threshold-recommend)、[`threshold-govern`](../../docs/cli-reference.md#threshold-govern)、[`explain-route`](../../docs/cli-reference.md#explain-route)、[`explain-keys`](../../docs/cli-reference.md#explain-keys) |
| **GitOps** | 產生合併後的 Alertmanager 設定、快照比對 | [`generate-routes`](../../docs/cli-reference.md#generate-routes)、[`config-history`](../../docs/cli-reference.md#config-history)、[`gitops-check`](../../docs/cli-reference.md#gitops-check)、[`state-reconcile`](../../docs/cli-reference.md#state-reconcile)、[`generator-service`](../../docs/cli-reference.md#generator-service)、[`compile-custom-alerts`](../../docs/cli-reference.md#compile-custom-alerts)、[`tenant-verify`](../../docs/cli-reference.md#tenant-verify) |
| **Migrate** | ConfigMap → Operator CRD、edge／central 拆分 | [`rule-pack-diff`](../../docs/cli-reference.md#rule-pack-diff)、[`silencer-drift-check`](../../docs/cli-reference.md#silencer-drift-check)、[`operator-generate`](../../docs/cli-reference.md#operator-generate)、[`operator-check`](../../docs/cli-reference.md#operator-check)、[`runtime-audit`](../../docs/cli-reference.md#runtime-audit)、[`migrate-to-operator`](../../docs/cli-reference.md#migrate-to-operator)、[`migrate-credentials`](../../docs/cli-reference.md#migrate-credentials)、[`rule-pack-split`](../../docs/cli-reference.md#rule-pack-split) |
| **Decommission** | 下架租戶、棄用指標 | [`offboard`](../../docs/cli-reference.md#offboard)、[`deprecate`](../../docs/cli-reference.md#deprecate)、[`migrate-builtin-defaults`](../../docs/cli-reference.md#migrate-builtin-defaults) |
| **Bridge** | 整合外部 Alertmanager／Federation／通知 | [`test-notification`](../../docs/cli-reference.md#test-notification)、[`byo-check`](../../docs/cli-reference.md#byo-check)、[`federation-check`](../../docs/cli-reference.md#federation-check)、[`fed-key`](../../docs/cli-reference.md#fed-key) |
<!-- DATOOLS_STAGES_END -->

## 常見用法

| 我要… | 命令 | 步驟 |
|---|---|---|
| 在 PR 擋下壞設定 | `validate-config`、`guard defaults-impact` | [CI 整合](../../docs/getting-started/for-platform-engineers.md) |
| 產生 Alertmanager 設定 | `generate-routes --output-configmap` | [GitOps 部署](../../docs/integration/gitops-deployment.md) |
| 接上自己的 Prometheus | `diagnose`、`baseline` | [帶你自己的 Prometheus](../../docs/integration/byo-prometheus-integration.md) |
| 匯入既有告警規則 | `migrate`，再用 `validate` 比對 | [`migrate`](../../docs/cli-reference.md#migrate)、[影子監控](../../docs/shadow-monitoring-sop.md) |
| 確認回復到先前的設定 | `tenant-verify` | [緊急回復](../../docs/scenarios/incremental-migration-playbook.md#emergency-rollback-procedures緊急退版程序) |

在叢集裡定期跑，用 Kubernetes Job 或 CronJob，把命令放進 `args`：

```yaml
containers:
  - name: da-tools
    image: ghcr.io/vencil/da-tools:v0.0.0-dev
    env:
      - {name: PROMETHEUS_URL, value: "http://prometheus.monitoring.svc.cluster.local:9090"}
    args: ["check-alert", "MariaDBHighConnections", "db-a"]
```

## 自己 build

需要 Python 3、Go（版本見 [`go.mod`](../threshold-exporter/app/go.mod)）與 Docker：

```bash
cd components/da-tools/app
./build.sh          # 產生 da-tools:dev
./build.sh 0.0.0-dev    # 只改映像 tag；程式回報的版本仍讀 VERSION 檔
```

- **新增命令**：在 [`app/entrypoint.py`](app/entrypoint.py) 的 `COMMANDS` 加一列，再跑 `python3 scripts/tools/dx/generate_datools_command_docs.py --generate`。命令用到的模組會自動打包進映像；要帶資料檔，在該模組宣告 `SHIPS_WITH`。
- **內含的 Go 執行檔**列在 [`app/go-binaries.txt`](app/go-binaries.txt)。工具依序找：`--<名稱>-binary` 旗標、`DA_<名稱>_BINARY` 環境變數、`$PATH`。
- **映像另含 `amtool`**，供 `explain-route --trace` 使用。⚠️ v2.9.0 映像不內含 `amtool` <!-- image-caveat: v2.9.0 -->
- **發版**：與其他元件一起、共用一個版號，見 [GitHub Release 操作手冊](../../docs/internal/github-release-playbook.md)。
