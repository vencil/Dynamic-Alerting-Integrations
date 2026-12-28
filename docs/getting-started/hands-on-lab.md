---
title: "動手實驗：從零到生產告警"
tags: [scenario, hands-on, lab, adoption, tutorial]
audience: [platform-engineer, tenant]
version: v2.9.0
lang: zh
---

# 動手實驗：從零到生產告警

> **Language / 語言：** **中文 (Current)** | [English](./hands-on-lab.en.md)

用命令列把一份告警設定從產生、驗證走到 Alertmanager 設定檔，並看懂改動會影響誰。約 30 分鐘，只需要 Docker，不用 Kubernetes。

- 想先看產品跑起來的樣子：走 [try-local](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/try-local/README.md)，用瀏覽器看畫面與真實告警。
- 已經熟悉命令：每一步都可以單獨執行，直接跳到[步驟 3](#步驟-3驗證設定)之後的指令即可。

> ⚠️ 本頁輸出以最新原始碼為準。目前的 `:latest` 映像是 v2.9.0，比本頁舊：步驟 1 少產生 `da-render.yaml`、`environments/` 與 `kustomize/base/rendered/`；步驟 3 列出的檢查較少，還會把幾個閾值鍵列為不認得；步驟 5 的欄位順序與步驟 6 的報告格式不同；步驟 4 的 `--output-alertmanager` 與步驟 8 的 `--strict` 要等下一版才有。 <!-- image-caveat: v2.9.0 -->

## 準備

建立工作目錄，並定義一個 `da-tools` 函式，之後的指令都用它。函式只在目前的終端機有效，請一直待在 `~/da-lab`。

```bash
mkdir -p ~/da-lab && cd ~/da-lab

da-tools() {
  docker run --rm --user "$(id -u):$(id -g)" -v "$(pwd):/workspace" -w /workspace \
    ghcr.io/vencil/da-tools:latest "$@"
}
```

## 步驟 1：產生專案骨架

```bash
da-tools init --ci github --deploy kustomize \
  --tenants prod-mariadb,prod-redis,prod-kafka,staging-pg,prod-oracle \
  --rule-packs mariadb,redis,kafka,jvm,postgresql,oracle,db2,kubernetes \
  --non-interactive
```

看看產生了什麼：

```bash
find . -type f | sort
```

```text {.quote src="tests/fixtures/hands-on-lab/expected/init-files.txt"}
./.da-init.yaml
./.github/workflows/dynamic-alerting.yaml
./.pre-commit-config.da.yaml
./conf.d/_defaults.yaml
./conf.d/prod-kafka.yaml
./conf.d/prod-mariadb.yaml
./conf.d/prod-oracle.yaml
./conf.d/prod-redis.yaml
./conf.d/staging-pg.yaml
./da-render.yaml
./environments/prod/values.yaml
./kustomize/base/README.md
./kustomize/base/kustomization.yaml
./kustomize/base/rendered/configmaps.yaml
./kustomize/base/rendered/custom-alert-rules.yaml
./kustomize/base/rendered/values.yaml
./kustomize/overlays/dev/kustomization.yaml
./kustomize/overlays/prod/kustomization.yaml
```

你之後只需要改 `conf.d/`：一個租戶一個檔，`_defaults.yaml` 放平台預設值。其餘是 CI 流程與部署用的檔案。

## 步驟 2：放進範例設定

下載五個租戶的範例，蓋過剛才產生的 `conf.d/`：

```bash
curl -sL https://github.com/vencil/Dynamic-Alerting-Integrations/archive/refs/heads/main.tar.gz \
  | tar xz --strip-components=4 Dynamic-Alerting-Integrations-main/tests/fixtures/hands-on-lab/conf.d
```

| 檔案 | 示範什麼 |
|---|---|
| `prod-mariadb.yaml` | 自己寫閾值與通知方式 |
| `prod-redis.yaml` | 通知方式引用平台的 routing profile |
| `prod-kafka.yaml` | 一個租戶用兩個 Rule Pack |
| `staging-pg.yaml` | 維護模式與靜音 |
| `prod-oracle.yaml` | 受業務領域的合規約束 |
| `_routing_profiles.yaml` | 平台：可引用的通知設定 |
| `_domain_policy.yaml` | 平台：哪些租戶不能用哪些通知管道 |

打開 `prod-mariadb.yaml`。閾值是 `鍵: "值"`，加上 `_critical` 就是第二道門檻；底線開頭的是控制設定：

```yaml {.quote src="tests/fixtures/hands-on-lab/conf.d/prod-mariadb.yaml"}
tenants:
  prod-mariadb:
    mysql_connection_usage_percent: "85"
    mysql_connection_usage_percent_critical: "95"
    mysql_threads_running: "40"
    container_cpu: "75"
    container_memory: "80"

    _routing:
      receiver:
        type: slack
        api_url: {secret: {key: slack-api-url}}
      group_by: [alertname, severity]
      group_wait: "30s"
      repeat_interval: "4h"

    _metadata:
      owner: ecommerce-team
      tier: production
```

所有內容都在 `tenants:` → 租戶名稱這兩層底下。少了這兩層，步驟 3 會是 FAIL。

## 步驟 3：驗證設定

```bash
da-tools validate-config --config-dir conf.d | grep -E '^\[|Total|Result'
```

```text {.quote src="tests/fixtures/hands-on-lab/expected/validate-config.txt"}
[PASS] yaml_syntax
[PASS] yaml_quoting
[PASS] json_schema
[PASS] routes
[PASS] profiles
[PASS] policy_dsl
[PASS] tenant_uniqueness
[PASS] tenant_file_name
[PASS] root_defaults
[PASS] guard_errors
[PASS] no_alert
[PASS] platform_defaults
[PASS] tier_inversion
  Total: 13 checks | 13 pass | 0 warn | 0 fail
  Result: PASS
```

拿掉 `| grep …` 可以看每一項的細節。只有 FAIL 會讓結束碼不是 0，所以 CI 直接執行這個命令就能當關卡。

**想一想**：把某個 `group_wait` 改成 `"2s"` 再驗證一次，會發生什麼事？（`routes` 變成 WARN，實際用 5s：允許範圍是 5s 到 5m，超出的值會被拉回來。）

## 步驟 4：產生 Alertmanager 設定

```bash
da-tools generate-routes --config-dir conf.d --output-alertmanager -o alertmanager.yml
```

```text {.quote src="tests/fixtures/hands-on-lab/expected/generate-routes.txt"}
Found 5 tenant(s) with routing config: prod-kafka, prod-mariadb, prod-oracle, prod-redis, staging-pg
# ...
Written to alertmanager.yml (5 routes, 5 receivers, 2 inhibit rules)
```

兩行 WARN 在這裡是正常的：沒有給你自己的 Alertmanager 設定，所以用內建範本，它的預設 receiver 沒接任何通知管道。正式使用時加上 `--base-config`，見[接上你自己的 Alertmanager](../integration/byo-alertmanager-integration.md#2-產生合併後的設定)。

打開 `alertmanager.yml`，每個租戶各有一條路由：

| 租戶 | 通知管道 | group_wait | repeat_interval | 來自 |
|---|---|---|---|---|
| prod-kafka | pagerduty | 1m | 12h | 租戶自己的 `_routing` |
| prod-mariadb | slack | 30s | 4h | 租戶自己的 `_routing` |
| prod-oracle | pagerduty | 30s | 1h | profile `domain-finance-tier1` |
| prod-redis | slack | 30s | 4h | profile `team-sre-apac` |
| staging-pg | email | 5m | 24h | 租戶自己的 `_routing` |

**想一想**：找到 `inhibit_rules`。它讓同一件事已經發出 critical 時，不再送 warning。

## 步驟 5：看一個租戶的通知設定從哪來

```bash
da-tools explain-route --config-dir conf.d --tenant prod-redis
```

輸出依序列出四層，後面的蓋過前面的，最後是合併結果（節錄）：

```text {.quote src="tests/fixtures/hands-on-lab/expected/explain-route.txt"}
── Layer 1: _routing_defaults ──
   Source: _defaults.yaml / _routing_defaults key
# ...
   receiver:
     type: webhook
# ...
── Layer 2: routing_profiles ──
   Source: _routing_profiles.yaml → team-sre-apac
# ...
     type: slack
   repeat_interval: 4h

── Layer 3: tenant _routing ──
   Source: prod-redis.yaml → _routing
   (empty)

── Layer 4: _routing_enforced ──
   Source: _defaults.yaml → _routing_enforced
   (empty)

── Final merged result: ──
# ...
     type: slack
   repeat_interval: 4h
```

prod-redis 自己沒寫 `_routing`，所以 slack 來自第 2 層的 profile。第 4 層是平台強制附加的通知，例如讓 NOC 一律收到副本；這裡沒有設定。

## 步驟 6：改動之前，先看會影響誰

把 MariaDB 的連線閾值從 85 降到 75，和原本的比對：

```bash
cp -r conf.d conf.d.new
sed 's/usage_percent: "85"/usage_percent: "75"/' conf.d/prod-mariadb.yaml > conf.d.new/prod-mariadb.yaml
da-tools config-diff --old-dir conf.d --new-dir conf.d.new
```

```text {.quote src="tests/fixtures/hands-on-lab/expected/config-diff.txt"}
## Threshold Changes

| Metric | Before | After | Change | Affected Alerts | Tenants |
|--------|--------|-------|--------|-----------------|---------|
| mysql_connection_usage_percent | 85 | 75 | tighter | MariaDBHighConnections, MariaDBSystemBottleneck | tenant `prod-mariadb` |

---
Summary: 1 tenant(s) changed, 1 metric change(s)
```

有差異時結束碼是 1。CI 會把這份報告貼到 PR 上，審查的人一眼看到哪個租戶、哪些告警受影響。

## 步驟 7：維護模式與靜音

`staging-pg` 同時設了這兩種狀態，到期都會自動恢復：

| 設定 | 告警會觸發嗎 | 通知會送出嗎 | 適合 |
|---|---|---|---|
| `_state_maintenance` | 大多不會，少數照響 | 只送照響的 | 計畫內維護 |
| `_silent_mode` | 會，查得到紀錄 | 不會（這裡只擋 warning） | 想保留紀錄但先別吵 |

它們在執行期間才生效。啟動 threshold-exporter 讀這份設定，看它對外輸出的狀態：

```bash
docker run --rm -d --name da-lab-exporter --user "$(id -u):$(id -g)" \
  -p 8080:8080 -v "$(pwd)/conf.d:/data/conf.d:ro" \
  ghcr.io/vencil/threshold-exporter:latest --config-dir /data/conf.d
sleep 3

curl -s localhost:8080/metrics | grep -E '^user_(state_filter\{filter="maintenance"|silent_mode)'
```

```text {.quote src="tests/fixtures/hands-on-lab/expected/metrics.txt"}
user_silent_mode{target_severity="warning",tenant="staging-pg"} 1
user_state_filter{filter="maintenance",severity="info",tenant="staging-pg"} 1
```

刪掉 `conf.d/staging-pg.yaml` 裡 `_state_maintenance` 那兩行，等一分鐘再執行一次 `curl`：維護那一行消失，不用重啟（exporter 每 30 秒檢查一次設定）。做完後停掉它：

```bash
docker stop da-lab-exporter
```

完整的行為對照見[靜默還是維護](../design/tenant-reserved-keys.md#靜默還是維護)。

## 步驟 8：擋下不合規的通知管道

`_domain_policy.yaml` 規定金融領域的租戶不能用 Slack。故意違反一次：

```bash
cat >> conf.d/prod-oracle.yaml <<'EOF'

    _routing:
      receiver:
        type: slack
        api_url: {secret: {key: slack-api-url}}
EOF
da-tools generate-routes --config-dir conf.d --validate --strict; echo "exit $?"
```

輸出裡會有這一行 ERROR，最後一行是結束碼：

```text {.quote src="tests/fixtures/hands-on-lab/expected/strict.txt"}
  ERROR: domain_policy 'finance', tenant 'prod-oracle': receiver type 'slack' is forbidden — fix: domain forbids ['slack', 'webhook']; switch the tenant's receiver.type to a compliant type or amend the domain policy
# ...
exit 1
```

不加 `--strict` 時只是 WARN。CI 用 `--validate --strict`，所以這種改動合併不了。

## 清理

```bash
cd ~ && rm -rf ~/da-lab
```

## 下一步

- 部署到叢集：[GitOps 部署](../integration/gitops-deployment.md)
- 租戶從加入到下線：[租戶生命週期](../integration/tenant-lifecycle.md)
- 每個命令的完整說明：[CLI 參考](../cli-reference.md)
- 一個閾值怎麼變成通知：[一個閾值的旅程](../adr/threshold-journey.md)
