---
title: "升級平台版本與退回設定"
tags: [integration, upgrade, rollback, operations]
audience: [platform-engineer, sre]
lang: zh
---

# 升級平台版本與退回設定

> **Language / 語言：** **中文 (Current)** | [English](./upgrade-and-rollback.en.md)

| 你要做的事 | 看這節 |
|---|---|
| 升級 da-tools、threshold-exporter、規則包或 tenant-api | [升級平台版本前的檢查](#升級平台版本前的檢查) |
| 從 v2.9.0 或更早的版本升級 | 先做上面的檢查，再看[內建閾值的升級順序](#內建閾值的升級順序) |
| 合併了一批設定後出問題，要整批退回 | [整批退回設定](#整批退回設定) |

## 升級平台版本前的檢查

新版讀 `conf.d/` 的方式可能和舊版不同。例如沒加引號的 `yes`，舊版當成布林，新版當成字串。先在 CI 上對自己的 `conf.d/` 做前四項檢查，再升級；有用 tenant-api 的，再做第 5 項。

### 1. 新版接不接受你的設定

用**新版**的 da-tools 映像執行：

```bash
{ da-tools guard defaults-impact --config-dir conf.d/ || [ $? -eq 4 ]; } &&
  da-tools generate-routes --config-dir conf.d/ --validate --strict
```

兩個都通過才升級。`guard` 的結束碼：

| 結束碼 | 意思 | 該做什麼 |
|---|---|---|
| 0 | 沒有問題 | 繼續 |
| 1 | 設定有錯 | 照報告修好 |
| 3 | 有新版讀不了的檔，報告會列出 | 修好或移走，否則升級後那些檔裡的設定都不生效 |
| 4 | 通知路由要由 `generate-routes` 檢查 | 繼續，上面第二個指令就是在檢查它 |

### 2. 通知路由有沒有變

用新舊兩版映像各產生一次，再比對：

```bash
rm -f routes-current.yaml routes-new.yaml   # 不要比到上次留下的檔
# 目前版本的映像
da-tools generate-routes --config-dir conf.d/ --output-configmap -o routes-current.yaml
# 新版的映像
da-tools generate-routes --config-dir conf.d/ --output-configmap -o routes-new.yaml

diff -u routes-current.yaml routes-new.yaml
```

兩個檔都要有產生。少一個就是那一版沒有輸出，不算「沒有變」。

⚠️ 輸出可能含有 webhook 網址。在 CI 裡用 `diff -q` 只看有沒有不同，完整差異到有權限控管的地方看，也不要把這兩個檔上傳成公開的產物。

### 3. 閾值有沒有變

用新舊兩版 threshold-exporter 各讀一次同一份設定：

```bash
docker run -d --name exp-current -p 18080:8080 -v "$PWD/conf.d:/conf.d:ro" \
  ghcr.io/vencil/threshold-exporter:<目前版本> -config-dir /conf.d
docker run -d --name exp-new -p 18081:8080 -v "$PWD/conf.d:/conf.d:ro" \
  ghcr.io/vencil/threshold-exporter:<新版本> -config-dir /conf.d

thresholds() {
  curl -sf --retry 30 --retry-delay 1 --retry-all-errors "http://127.0.0.1:$1/metrics" -o "$2.prom" \
    || { echo "no answer from the $2 exporter"; return 1; }
  grep '^user_threshold{' "$2.prom" | sort > "$2.txt"
  [ -s "$2.txt" ] || { echo "no thresholds from the $2 exporter"; return 1; }
}
if thresholds 18080 current && thresholds 18081 new && diff current.txt new.txt; then
  echo "thresholds unchanged"
fi
docker rm -f exp-current exp-new
```

印出 `thresholds unchanged` 才是沒有變；`no answer from …` 是 exporter 沒有起來，用 `docker logs` 查原因；`no thresholds from …` 是一個閾值都沒讀到，先確認 `conf.d` 有掛對。`>` 開頭是新版多出或改變的閾值，`<` 開頭是少掉或改變前的。多出閾值不一定會多出告警，還要對應的規則包與指標都在。

### 4. 靜音還對不對得上

告警改名或 label 改變後，原本的靜音會失效，被靜音的告警會重新開始通知：

```bash
amtool silence query --alertmanager.url=http://localhost:9093 -o json > silences.json
da-tools silencer-drift-check --silences-file silences.json --rule-source new-rule-packs/
```

列出來的靜音要照新的名稱或 label 重建，見 [`silencer-drift-check`](../cli-reference.md#silencer-drift-check)。

### 5. tenant-api 的權限設定還能不能用

新版 tenant-api 拒絕讀不懂的權限設定（`_rbac.yaml`），也會把沒有標 `environment` 或 `domain` 的租戶，排除在有限制這兩項的規則之外。升級前用你的 values 與**新版** chart 產生實際會部署的設定，再用**新版**的映像檢查：

```bash
check() {
  docker run --rm -v "$PWD:/work:ro" -w /work \
    ghcr.io/vencil/tenant-api:<新版> config check "$@"
}
helm template tenant-api oci://ghcr.io/vencil/charts/tenant-api --version <新版> \
  -n tenant-api -f values.yaml --show-only templates/configmap-rbac.yaml \
  --show-only templates/configmap-oauth2-proxy.yaml > rendered.yaml &&
  yq -r '.data["_rbac.yaml"] | select(. != null)' rendered.yaml > new-rbac.yaml &&
  yq -r '.data["oauth2-proxy.yaml"] | select(. != null)' rendered.yaml > new-oauth2-proxy.yaml &&
  check --kind rbac --oauth2-proxy-config new-oauth2-proxy.yaml new-rbac.yaml &&
  check --kind scope --config-dir conf.d --rbac new-rbac.yaml --oauth2-proxy-config new-oauth2-proxy.yaml
```

兩個都是 0 才升級。不是 0 時看輸出：

| 輸出 | 意思 | 該做什麼 |
|---|---|---|
| 第一個指令的 `problem` | 新版讀不了權限設定 | 照訊息改 values 的 `rbac._rbacYaml` |
| `findings`，`reason` 是 `unlabeled` | 這條規則會看不到這個租戶 | `axis` 是 `environment` 或 `domain`：在租戶檔補上標記。是 `org`：在 `conf.d/_tenant_orgs.yaml` 補上租戶所屬的組織 |
| `findings`，`reason` 是 `metadata_unknown` | 讀不出這個租戶的標記 | 修好租戶檔；平台根目錄的檔讀不了時先修那些檔 |
| `config_problems` | 新版讀不了權限設定、組織對應或租戶清單，這時 `findings` 是空的 | 照訊息修 `source` 指的那一項 |
| 只有錯誤訊息，結束碼 2 | 檔案打不開或參數不對，還沒有檢查 | 修好再跑一次 |

規則的寫法見 [RBAC](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/tenant-api/RBAC.md)。

## 內建閾值的升級順序

v2.9.0 之後的 exporter 內建了平台的預設閾值，`conf.d/` 沒寫的鍵也會生效。從 v2.9.0 或更早的版本升級，照這個順序：

**第 1 步：看會多出什麼。** 做完上面的檢查 3，再用新版 da-tools 預覽：

```bash
da-tools migrate-builtin-defaults --config-dir conf.d
```

它會列出哪些鍵你目前用舊寫法關掉（根目錄的 `null`，或 `optional_overrides:`），升級後會重新生效。

**第 2 步：在同一個變更裡升級並改設定。** 這三件事要一起部署：

- 升級 threshold-exporter、平台規則包與 tenant-api。同一份 `conf.d/` 供給多個叢集時，所有叢集一起升。
- CI 換成新版 da-tools。
- 不要的閾值改寫成 `disable`：全平台都不要，寫在根目錄 `_defaults.yaml` 的 `defaults:`；只有某個租戶不要，寫在它的檔案。

⚠️ **不能拆開做。** 舊版 exporter 讀到根目錄的 `disable`，會丟掉整份 `_defaults.yaml`，所有租戶的預設閾值一起消失。反過來先升級、晚點才改設定，不要的告警會先響。

照 [GitOps 部署](gitops-deployment.md#先懂切片)用切片時，同一次升級換映像與切片清單就可以：還沒換掉的舊 Pod 照讀舊切片。自己掛 ConfigMap 時，**不要直接改原本那一份**，舊 Pod 被換掉之前可能就讀到新內容。把新設定放進另一個名稱的 ConfigMap，和新映像在同一次部署換過去。

**第 3 步：全部升級完，才刪掉重複的預設值。** `conf.d/` 裡和內建值相同的那些鍵可以刪了。先確認每個叢集的 exporter 都已升級，並取得摘要：

```promql
da_config_builtin_defaults_info
```

再執行，每個叢集的 `digest` 都要在同一條指令裡給：

```bash
da-tools migrate-builtin-defaults --config-dir conf.d --apply \
  --exporter-digest <DIGEST_A> --exporter-digest <DIGEST_B>
```

⚠️ **不能提前。** 舊版 exporter 沒有內建值，那些鍵會直接沒有閾值，告警不響也不報錯。平台規則包的 `BuiltinDefaultsDigestMismatch` 會在有 exporter 沒升到時提醒你。

**要退回舊版時**，在同一個變更裡做三件事：換回舊映像、把第 3 步刪掉的鍵放回去、把根目錄的 `disable` 改回舊寫法。

## 整批退回設定

給這種情況：一次合併了好幾個改 `conf.d/` 的 PR，部署後大量誤報，想回到合併之前。

**1. 用一個 PR 一次退回全部。** `<好的 commit>` 是那一批合併之前的最後一個 commit。這個指令把整個 `conf.d/` 還原成當時的樣子，不動其他檔案：

```bash
git switch -c rollback-confd
git restore --source <好的 commit> --staged --worktree -- conf.d
git commit -m "roll back conf.d"
```

⚠️ 不要在 GitHub 上逐個按 Revert。每合併一個就會部署一次，中間可能是「預設值已退回、租戶設定還沒」，又引發一波誤報。

**2. 看有沒有退回了不該退的。** 那一批之後的其他設定變更也會一起退回。先列出有哪些：

```bash
git log --oneline <好的 commit>..origin/main -- conf.d
```

要保留的，在同一個 PR 裡改回來。改完再確認哪些租戶的設定和之前不同，應該只有你保留的那些：

```bash
git worktree add ../conf-before <好的 commit>
da-tools tenant-verify --all --json --conf-d ../conf-before/conf.d > ../before.json
da-tools tenant-verify --all --json --conf-d conf.d > ../after.json
diff ../before.json ../after.json || true   # 有差異是正常的
git worktree remove ../conf-before
```

`tenant-verify` 的結束碼不是 0 時，先照訊息修好（例如同一個租戶寫在兩個檔），見 [`tenant-verify`](../cli-reference.md#tenant-verify)。

**3. 合併、部署，再確認生效**，做法見 [GitOps 部署](gitops-deployment.md#3-部署)。最後檢查 Alertmanager，把處理期間加的靜音解除。

只要退回一個租戶時，先看它的檔案裡有沒有別的租戶。沒有，就把上面的 `conf.d` 換成那個檔案的路徑；有的話不要還原整個檔，只手動改回這個租戶的那一段，否則別的租戶也會跟著退回。事故中等不了審查，見[緊急修改](gitops-deployment.md#緊急修改)。
