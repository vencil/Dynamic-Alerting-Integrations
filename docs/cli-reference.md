---
title: "da-tools CLI Reference"
tags: [cli, reference, da-tools, tools]
audience: [platform-engineer, sre, devops, tenant]
lang: zh
---

# da-tools CLI Reference

> **Language / 語言：** **中文 (Current)** | [English](./cli-reference.en.md)
>
> **受眾**：Platform Engineers、SREs、DevOps、Tenants
> **容器映像**：`ghcr.io/vencil/da-tools:v0.0.0-dev`

da-tools 是平台的命令列工具，用來檢查、搬移與操作設定。它以容器映像提供，不用另外安裝。

- **第一次用**：先看[怎麼執行](#怎麼執行)。
- **找命令**：從下面的角色表開始，其他命令依階段列在[命令詳解](#命令詳解)。
- **寫進 CI 前**：先看[結束碼](#結束碼)。

## 依角色找常用命令

<!-- DATOOLS_CORE_START -->
| 你的角色 | 你最常用的命令 |
|---|---|
| **租戶** | [`validate-config`](#validate-config) · [`check-alert`](#check-alert) · [`explain-route`](#explain-route) · [`baseline`](#baseline) · [`backtest`](#backtest) · [`alert-quality`](#alert-quality) |
| **平台** | [`init`](#init) · [`onboard`](#onboard) · [`scaffold`](#scaffold) · [`validate-config`](#validate-config) · [`guard`](#guard) · [`config-diff`](#config-diff) · [`generate-routes`](#generate-routes) · [`offboard`](#offboard) |
<!-- DATOOLS_CORE_END -->

---

## 怎麼執行

--8<-- "docs/includes/docker-usage-pattern.md"

確認可以用，並看某個命令的說明：

```bash
da-tools --version
da-tools <command> --help
```

---

## 所有命令的共同規則

### 選項的寫法

- 每個命令都支援 `--help`。映像版本用 `da-tools --version` 看。
- 選項要寫全名，不能縮寫：`--red` 不等於 `--redact`。
- 位址要以 `http://` 或 `https://` 開頭。少了開頭、有空白或埠號不是數字，都以 `2` 結束，不會做任何事。
- 會查 Prometheus 的命令，沒給 `--prometheus` 時用環境變數 `PROMETHEUS_URL`，再沒有就用 `http://localhost:9090`。`operator-check` 與 `runtime-audit` 例外：沒給就不查 Prometheus。

### 結束碼

| 代碼 | 意義 |
|---|---|
| `0` | 完成，沒有發現問題 |
| `1` | 跑完了，但發現問題 |
| `2` | 沒有完整的答案：參數或輸入有問題、連不上、輸出寫不出去，或工具本身出錯 |

各命令的章節說明它自己的 `1` 與 `2` 是什麼情況，少數命令還有其他代碼。

- CI 裡不要把 `1` 和 `2` 當成同一件事。`2` 可能是命令名稱打錯或映像太舊，根本沒有檢查。
- ⚠️ `2` 不代表什麼都沒做。會寫檔或呼叫 API 的命令可能做到一半才失敗，重跑前先看 stderr 列出哪些已經做了。
- 接管線時（例如 `| head`），讀的一方先關掉也會是 `2`。

### JSON 輸出

有 `--json` 的命令會把結果寫到標準輸出，訊息寫到 stderr。先看結束碼再讀 JSON：結束碼是 `2` 時標準輸出通常是空的，錯誤原因在 stderr 以 `ERROR:` 開頭的那一行。少數命令在 `2` 時仍會輸出已經查到的部分，並標出哪些沒查到。

### 輸出檔

- 多數寫檔的選項給 `-` 就是寫到標準輸出。要給目錄的選項不接受 `-`。
- 多數輸出檔只有你自己讀得到（權限 `0600`），因為內容可能有憑證。要給別的使用者或容器讀時，請自己改權限。

### conf.d 裡有讀不了的檔

讀 conf.d 的命令會先檢查整個目錄。只要有一個檔或目錄讀不了，就在 stderr 逐一列出 `ERROR: <路徑>: <原因>`，以 `2` 結束，什麼都不寫。這是為了避免少讀一個檔，卻看起來一切正常。

| 常見原因 | 處理 |
|---|---|
| YAML 語法錯誤，或同一個鍵寫了兩次 | 修正那個檔 |
| 一個檔裡有多份文件（用 `---` 分隔） | 拆成多個檔 |
| 壞掉的符號連結，或連到目錄的符號連結 | 刪掉，或換成實際的檔案 |
| 目錄的名稱像設定檔，例如 `x.yaml/` | 改名 |
| 沒有讀取權限 | 修正權限 |

- `--config-dir` 要給 conf.d 的根目錄。給子目錄時，只會檢查那個子目錄。
- `scaffold`、`onboard`、`migrate` 寫進已經存在的目錄前，也會先做同樣的檢查。
- 負責判斷設定對不對的命令用自己的結束碼回報，例如 `validate-config` 是 `1`、`guard` 是 `3` 或 `4`。

---

## 命令詳解

### Discover — 認識客戶現有環境，盤點待遷移範圍

#### blind-spot

比對 Prometheus 正在抓取的 exporter 與租戶的設定，找出叢集裡有、但沒有任何租戶宣告的 exporter 種類。適合在遷移完成後定期執行。

```bash
da-tools blind-spot --config-dir <DIR> [options]
```

<!-- DATOOLS_ARGS_START -->

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--prometheus <URL>` | Prometheus 的位址 | `$PROMETHEUS_URL`，否則 `http://localhost:9090` |
| `--config-dir <DIR>` | 要檢查的 conf.d 目錄 | 必填 |
| `--json-output` | 輸出 JSON | — |
| `--exclude-jobs <LIST>` | 不檢查的 job 名稱，以逗號分隔 | — |

<!-- DATOOLS_ARGS_END -->

租戶用 `_expected_exporters` 宣告自己有哪些 exporter，寫法見[宣告有哪些 exporter](design/tenant-reserved-keys.md#宣告有哪些-exporter)。只設定閾值不算宣告。

結果分成四類：

| 類別 | 意義 | 怎麼處理 |
|---|---|---|
| Covered | 至少一個租戶宣告了這種 exporter | |
| Blind Spots | 叢集裡有，但沒有租戶宣告 | 確認屬於哪個租戶，補上宣告 |
| Unrecognized | 從 job 名稱看不出種類 | 人工確認；不需要監控的用 `--exclude-jobs` 排除 |
| Unknown Declarations | 有租戶宣告了工具不認得的種類 | 工具與 `da-guard` 版本不同，換成同一版 |

⚠️ 種類是從 job 名稱推斷的，只認得資料庫類。正在執行的 `nginx`、`jvm` exporter 一律列在 Unrecognized，不會被報成盲區。

```bash
da-tools blind-spot --prometheus http://prometheus:9090 --config-dir ./conf.d
da-tools blind-spot --config-dir ./conf.d --exclude-jobs node-exporter,kube-state-metrics
```

`--json-output` 每一筆的 `kind` 是種類，`status` 是 `covered`、`blind_spot`、`unknown_declaration` 或 `unrecognized`。

| 代碼 | 說明 |
|---|---|
| `0` | 完成，不論有沒有盲區 |
| `2` | 參數錯誤、連不上 Prometheus，或 `--config-dir` 裡有[讀不了的檔或目錄](#confd-裡有讀不了的檔) |

`--config-dir` 底下有無法列出內容的目錄（例如 `lost+found`）也會以 `2` 結束。請把 `--config-dir` 指到不含它的目錄；`.` 開頭的目錄不受影響。

---

#### onboard

分析現有的 Alertmanager 設定、告警規則與抓取設定，產出遷移到本平台的建議檔。不會修改輸入的檔案。

```bash
da-tools onboard [--alertmanager-config <FILE>] [--rule-files <PATH>...] [--scrape-config <FILE>] [options]
```

三種輸入至少給一種：

| 輸入 | 分析內容 |
|---|---|
| Alertmanager 設定 | 每個租戶的通知路由 |
| 告警規則 | 哪些規則能自動轉換、建議的預設閾值，逐租戶複製的告警其實是幾種、能不能共用，以及規則本身的錯誤 |
| 抓取設定 | 哪些 job 還沒有對應到租戶，以及建議的 `relabel_configs` |

<!-- DATOOLS_ARGS_START -->

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--alertmanager-config <FILE>` | Alertmanager 設定檔，或含有它的 ConfigMap | — |
| `--rule-files <PATH>...` | 告警規則檔或目錄，可給多個，也可重複給 | — |
| `--exclude <GLOB>` | 略過符合的規則檔，可重複給。樣式不含 / 時比對檔名；含 / 時比對相對於所給目錄的路徑，直接給的檔則比對所給的路徑 | — |
| `--scrape-config <FILE>` | Prometheus 設定檔，或含有它的 ConfigMap | — |
| `--da-crdecode-binary <PATH>` | da-crdecode 執行檔 | `$DA_CRDECODE_BINARY`，否則 PATH |
| `--da-read-binary <PATH>` | da-read 執行檔 | `$DA_READ_BINARY`，否則 PATH |
| `--tenant-label <NAME>` | 現有設定用哪個 label 分辨租戶 | `tenant` |
| `--share-rules` | 把各租戶相同的告警規則合成一套共用規則，閾值移到 conf.d，要搭配 `--rule-files` 與 `--tenant-label` namespace | — |
| `--config-dir <DIR>` | conf.d 目錄，`--share-rules` 用來查 namespace 屬於哪個租戶，兩者不同名就要給 | 同名 |
| `--keep <FILE>` | 留在原規則、不共用的告警清單（YAML），每項有 namespace 與 alert，可加 severity；namespace 寫 \* 代表全部 | — |
| `--drop <NAMESPACE[/ALERT]>` | `-o` 上次共用、這次的規則裡已經沒有的告警，確定要結束時才給，可重複給；namespace 寫 \* 代表全部 | — |
| `-o, --output-dir <DIR>` | 輸出目錄 | `onboard_output` |
| `--dry-run` | 只印出摘要，不寫檔 | — |
| `--json` | 把報告以 JSON 印到標準輸出；其他檔照寫，但不寫 `onboard-hints.json` | — |

<!-- DATOOLS_ARGS_END -->

**輸入檔**

- Alertmanager 與 Prometheus 設定可以給原始檔，也可以給 ConfigMap。ConfigMap 裡的鍵名必須分別是 `alertmanager.yml` 與 `prometheus.yml`。
- 兩種設定都用原廠的載入程式讀取。Alertmanager 或 Prometheus 不接受的設定，這裡也會拒絕。
- `--rule-files` 給目錄時會往下找所有 `*.yaml`、`*.yml`，每個檔都必須是規則檔或 Kubernetes 資源。其他檔請用 `--exclude` 排除。
- `--rule-files` 不展開萬用字元，請直接給目錄，或讓 shell 展開。

**輸出檔**

都在 `--output-dir` 底下，只產生有給的輸入所對應的檔：

| 路徑 | 內容 |
|---|---|
| `phase1-routing/routing-summary.csv` | 每個租戶路由的通知方式與時間設定 |
| `phase2-rules/migration-plan.csv` | 每條規則的指標、閾值，以及能否自動轉換 |
| `phase2-rules/rule-checkup.csv` | 每種告警能不能共用，以及規則本身的問題 |
| `.onboard/conf.d/<tenant>.yaml` | 可併入租戶檔的路由設定 |
| `.onboard/conf.d/_defaults.yaml` | 由規則推得的預設閾值 |
| `.onboard/scrape-analysis.yaml` | 每個 job 是否對應到租戶，以及有沒有設定叢集名稱 |
| `.onboard/<job>-relabel-suggestion.yaml` | 建議的 `relabel_configs` |
| `onboard-hints.json` | 給 [`scaffold --from-onboard`](#scaffold) 使用的租戶清單 |

`.onboard/conf.d/` 是草稿，平台不會讀取，請先檢查再併入正式的 `conf.d/`：

```bash
da-tools validate-config --config-dir onboard_output/.onboard/conf.d
```

合併前請確認：

- `migration-plan.csv` 標為 `complex` 的規則，閾值也會寫進 `_defaults.yaml`，請逐條核對。標為 `unparseable` 的規則需要人工處理。
- `platform_alerts` 欄列出平台已有、讀同一個指標的告警。先看有沒有現成的可用。
- `onboard-hints.json` 會把找到的所有資料庫種類都掛到每個租戶上，請刪掉租戶沒有用到的。

**逐租戶複製的告警有幾種**

分析告警規則時，摘要會多一行：

```text
Per-tenant copies: 120 alert rule(s) name a tenant and follow 6 distinct pattern(s); 8 name no tenant; 3 could not be compared
```

意思是：寫明租戶的 120 條告警其實只有 6 種，每一種都可能改寫成一條共用規則，各租戶只填自己的閾值；哪幾種可以，看下一節。這不代表平台已經有這 6 條。

- **同一種**：運算式、嚴重度、`for` 與 `keep_firing_for` 都相同，只差租戶和閾值。`==`、`!=` 右邊的數字不算閾值。同一個租戶有兩條同種的告警，就算兩種。
- **沒寫租戶**：可能本來就是共用的，或用別的 label 分辨租戶。後者請給 `--tenant-label`。
- **無法比較**：一條規則混了不同租戶，或把多個租戶加總。
- **種數可能偏多**：各租戶的規則若連 `instance`、`job` 等條件也不同，會算成不同種。閾值不在最外層時（例如 `a > 1 or b > 2`），閾值不同也算不同種。

第二行說明這幾種裡，有幾種和平台告警讀同一個指標、幾種的運算式要人工核對。`priority` 之類的其他標籤在同一種裡不一致時，會再列出來。每條規則屬於哪一種，見 `migration-plan.csv` 的 `pattern` 欄：`no-tenant` 是沒寫租戶，`not-compared` 是無法比較。`--json` 的計數在 `phases.phase2.summary.alert_patterns`。

**能不能共用，規則有沒有錯**

同一套規則（例如同一份 Helm chart）裝給很多租戶時，摘要會接著列出兩段。輸入可以是 `helm template` 的輸出，或從叢集匯出的 `PrometheusRule`：

```bash
kubectl get prometheusrules,podmonitors,servicemonitors -A -o yaml > rules.yaml
da-tools onboard --rule-files rules.yaml --tenant-label namespace --dry-run
```

`Shared rules` 說每一種告警能不能改成一條共用規則：

| 結果 | 意思 |
|---|---|
| `yes` | 可以，改成依租戶分組就行 |
| `check` | 可以，但要先確認一件事，會列出是哪一件：某個沒寫租戶條件的指標是不是真的不分租戶（例如節點資訊），或 `on(...)` 配對會不會有重複的資料。後者只要一個租戶有重複，共用規則就對所有租戶都失效 |
| `by-hand` | 不能直接改，會附原因，例如 `absent()` 說不出是哪個租戶的資料不見，或同一個租戶裝了不只一份 |
| `fix-first` | 規則漏了租戶條件，現在就會對所有租戶的資料告警，要先修 |

`Problems in the rules` 列出規則本身的問題。同一個問題只列一次，並附份數與租戶：

| 問題 | 意思 |
|---|---|
| `reads-every-tenant` | 運算式沒有限定租戶，每一份都會對別人的資料告警 |
| `metric-without-tenant` | 同一條規則裡，有的指標寫了租戶條件，有的沒寫 |
| `regex-never-matches` | 正規式的 `$` 後面還有字，永遠比對不到 |
| `duplicate-alert` | 同一個租戶有兩條告警的條件完全相同 |
| `several-installs` | 同一個租戶裝了不只一份，共用規則分不出是哪一份 |
| `several-kinds` | 同名的告警在各租戶不一樣，會說差在哪個條件。常見原因是安裝名稱寫進了 `pod` 條件 |
| `honor-labels` | 抓取設定保留應用程式自己的標籤，應用程式就能冒充別的租戶 |

抓取設定（`--scrape-config`）裡有 `honor_labels: true` 的 job 也會列出來。Prometheus 不接受的規則會連同原因報成錯誤，結束碼是 `2`；同一個物件或規則檔裡的其他規則也不會被分析。

這些都是提醒，不影響結束碼。完整清單在 `phase2-rules/rule-checkup.csv`，`--json` 在 `phases.phase2.summary.checkup`。

⚠️ 這裡只看規則怎麼寫，沒有拿資料比對新舊告警是否一致。

**合成一套共用規則**

體檢之後，加上 `--share-rules` 就會把各租戶相同的告警規則合成一套（[ADR-112](adr/112-existing-alert-rules-are-compiled-into-one-shared-set-keyed-by-namespace.md)）：

```bash
da-tools onboard --rule-files rules.yaml --tenant-label namespace --share-rules -o shared_output
```

| 路徑 | 內容 |
|---|---|
| `phase2-rules/shared-rules.yaml` | 所有租戶共用的規則檔，Prometheus 可直接載入 |
| `phase2-rules/shared-rules.csv` | 每條共用規則的閾值鍵與預設值，以及每條原規則的去留 |
| `.onboard/conf.d/_defaults.yaml` | 規則原本的閾值，多數租戶用的那個數字當預設值 |
| `.onboard/conf.d/<tenant>.yaml` | 數字和預設值不同的租戶，各自的覆寫 |

告警名稱、`for` 與其他標籤都不變，每條告警多了 `namespace`、`tenant` 與 `da_migrated`。說明文字裡寫死的 namespace 名稱會換成告警自己的。最外層是 `>`、`>=`、`<`、`<=` 某個數字的規則，閾值改由 conf.d 供給，鍵由 `migrated_`、嚴重度與告警名組成，實際的鍵見 `shared-rules.csv`；其他規則只共用，不能調整。

`shared-rules.csv` 的 `result` 欄說明每一列是什麼。原規則各佔一列，有嚴重度、租戶、namespace、來源與運算式，被取代的還有它的閾值鍵；`tenant` 空白的不屬於單一租戶：

| `result` | 意思 |
|---|---|
| `shared` | 一條共用規則 |
| `replaced` | 已由共用規則取代的原規則。切換這個租戶之後刪掉 |
| `kept` | 必須留下的原告警，`detail` 是原因 |
| `recording` | 原本的 recording rule，不會轉換。`detail` 列出留下的規則裡有誰在讀它；沒有的話，確認沒有儀表板或其他檔案在用才能刪 |

- **不能轉換的規則留在原處**，不影響其他規則。例如 `absent()`、同一個 namespace 裝了不只一份、讀同一批檔裡的 recording rule、讀 `ALERTS`、只有部分指標寫了租戶條件，或子查詢裡有 `or vector(0)`。
- **漏了租戶條件的規則會補上**，行為因此改變：原本每一份都會對所有租戶的資料告警，之後各看各的。`shared-rules.csv` 的 `detail` 會以 `changed:` 標出。
- **同名的告警可能有好幾條**，例如 chart 有新舊版本，或安裝名稱取不出來時。每條只套用到適用的 namespace。`promtool check rules` 會提醒告警重複，不必處理。
- **各租戶的安裝名稱不同也能合成一條**，例如 `pod=~"pg-[0-9]+"` 與 `pod=~"orders-[0-9]+"`。名稱從規則物件名、群組名或規則的標籤得知，寫進規則檔的租戶清單；告警文字或標籤用到名稱時，告警會多一個 `migrated_install` 標籤。從資料看不出名稱到哪裡為止的條件（例如名稱 `pg-1` 配 `-[0-9]+.*`）不轉換，那個租戶自己留一條。
- **指標本身帶有 `tenant` 標籤時**，告警的 `tenant` 是 namespace 所屬的租戶，指標原本的值改放在 `migrated_tenant`，說明文字也跟著改讀它；看不出讀的是不是這個標籤的規則不轉換。路由或儀表板用到原本的值時，要改看 `migrated_tenant`。
- **說明文字裡寫死的閾值不會跟著改**，例如「超過 80%」。之後調整閾值前，先改掉這種文字。
- namespace 和租戶 ID 不同名時，用 `--config-dir` 給正式的 conf.d，從 `namespace_tenants` 查出屬於誰。宣告給不存在的租戶的 namespace 不會轉換。
- **租戶與 namespace 的對應、安裝名稱都寫死在規則檔裡**。之後把 namespace 換給別的租戶，或用別的名稱重裝 chart 時，都要重跑；只改 conf.d 不會生效。
- **要讓某條規則留在舊的**，例如比對無法證明它，把它寫進 `--keep` 的檔案，重跑後那條共用規則就不再看這個 namespace。檔案放進版本控制，之後每次重跑和 `verify-shared-rules` 都給同一份。列了卻對不到任何告警時不會產出：

  ```yaml
  - {namespace: shop-003, alert: HighConnections}
  - {namespace: "*", alert: DiskFull, severity: warning}   # 所有 namespace
  ```

- **只退回一個 namespace 的一條規則**：先載回舊的那條，等它跑滿自己的 `for`，再加進 `--keep`、重跑並載入新的共用規則。載回的規則從零計時，太早換掉共用規則，中間兩邊都不會響。等待期間兩邊都會通知。
- **加入或留下某個 namespace 的規則，不影響其他租戶已經並行的時間**。例外是規則的寫法因此改變，那條告警的時間就重新算：第一個安裝名稱不同的 namespace 加入或離開，或有租戶帶著第二條同名同嚴重度的告警加入，使閾值鍵多出尾碼。
- **同名、不同嚴重度的告警**（例如 warning 與 critical 各一條），切換後，共用的那條不能再壓制另一條，因為 [`generate-routes`](#generate-routes) 要求 `inhibit_rules` 的來源排除 `da_migrated`。用 `--keep` 留下的原規則仍然可以。`detail` 會點名這些告警。
- 不能和 `--alertmanager-config` 一起給，因為兩者都會寫租戶檔。請分兩次執行，各用一個輸出目錄。
- **重跑要給全部的原規則，包含已經切換的租戶**。把原規則檔放進版本控制當正本，不要從叢集重新匯出：切換後 chart 的規則已經關掉，匯出的檔裡沒有它們。工具會和 `-o` 裡上次的 `shared-rules.csv` 比對。上次共用的告警這次從輸入消失，或變成不能共用（例如同一個 namespace 多裝了一份），就以 `2` 結束、不寫任何檔。確定要結束的用 `--drop <namespace>` 或 `--drop <namespace>/<告警>`；要改回原規則的寫進 `--keep`，並先載回原規則。換一個空的 `-o` 就沒有得比，所以這個目錄也要留著。
- **重跑後某個租戶不再有閾值覆寫時**，工具會說 `.onboard/conf.d/` 裡有它不寫的檔並結束。這個目錄只是草稿，刪掉再重跑。
- **每次重跑後**，新產生的 `.onboard/conf.d/` 與 `shared-rules.yaml` 要照下面的順序一起上線；你調過的閾值以正式的 conf.d 為準，不要被草稿蓋掉。這次沒有任何規則能共用時，不會產生新的 `shared-rules.yaml`，舊檔會留著並出現警告：刪掉它，並從 Prometheus 卸下已載入的共用規則，再載回原規則。
- 重跑時若租戶多了同名的告警，閾值鍵會加上尾碼；已有尾碼的，在第一次加入安裝名稱不同的租戶時會換一個；chart 改了告警的嚴重度，鍵也跟著換。工具會警告哪個鍵改成哪個；租戶寫在舊鍵上的數字不會再生效，載入新的規則檔之前先改到新的鍵。用 `--keep` 留下規則不會改變別人的鍵。
- 有任何一個規則檔讀不了就不產出，因為少了的租戶不會有告警。

⚠️ 上線的順序：

1. 先把 `.onboard/conf.d/` 併入正式的 conf.d，跑 [`guard defaults-impact`](#guard) 再部署，然後才載入 `shared-rules.yaml`。順序反過來，沒有閾值的告警會被當成停用。新的預設值會套用到所有租戶；`guard` 報 `cardinality_exceeded` 時，先調高 `max_metrics_per_tenant`，否則連沒有遷移的租戶都可能少掉閾值。
2. 載入之前，先讓 Alertmanager 把共用規則的告警送到不通知任何人的接收端，否則同一件事會通知兩次。每條共用告警都帶 `da_migrated: "true"`，[`generate-routes`](#generate-routes) 產生的設定已有這條路由。設定不是由它產生時，自己加在 `routes` 的最前面：

   ```yaml
   route:
     routes:
       - matchers: ['da_migrated="true"']
         receiver: migrated-alerts-shadow
   receivers:
     - name: migrated-alerts-shadow
   ```

3. 留在原處、又讀 `ALERTS` 的規則，並行期間會同時看到新舊兩份告警，用 `count()` 的會多算一次。載入前先在它們的 `ALERTS` 條件加上 `da_migrated=""`，只看舊的。移除某個租戶的舊規則時，讀那個租戶告警的規則要拿掉這個條件，否則讀不到共用規則的告警；同時讀好幾個租戶的，第一個租戶移除時就拿掉，其他租戶在移除前會多算一次。每次改完都重跑 `onboard --share-rules`，否則 `verify-shared-rules` 會說報告與規則檔不符。它不檢查留在原處的規則。
4. 替規則評估失敗設告警，例如平台規則包的 `PrometheusRuleEvaluationFailing`。共用規則出錯時，所有租戶都收不到那條告警。

這個指令不比對新舊告警。載入前用 [`verify-shared-rules`](#verify-shared-rules) 比對；載入後舊規則先不要移除，並行幾天，再用它的 `--running` 比對一次。

**叢集名稱**

多叢集時，每台 Prometheus 都要設定 `global.external_labels.da_cluster`（見 [ADR-401](adr/401-multi-cluster-deployment.md)）。分析抓取設定時會回報狀態，不影響結束碼：

| `cluster_identity.status` | 意義 |
|---|---|
| `set` | 已設定 |
| `missing` | 檔案有 `global`，但沒有設定，請補上 |
| `unknown` | 檔案沒有 `global`，看不出來。用 [`byo-check`](#byo-check) 檢查實際的 Prometheus |

**範例**

```bash
# 只分析 Alertmanager
da-tools onboard --alertmanager-config ./alertmanager.yml -o onboard_output

# 加上整個目錄的規則檔，先看結果不寫檔
da-tools onboard --alertmanager-config ./alertmanager.yml --rule-files ./rules/ --dry-run
```

| 代碼 | 說明 |
|---|---|
| `0` | 至少一種分析有結果 |
| `1` | 沒有任何結果，例如抓取設定裡沒有 `scrape_configs` |
| `2` | 沒給輸入或參數錯誤、輸入檔讀不了、租戶名稱不合法，或輸出目錄寫不進去 |

輸出目錄的 `.onboard/conf.d/` 若留有這次沒找到的租戶檔，也會以 `2` 結束，避免新舊混在一起。請換一個輸出目錄，或先清掉舊檔。

---

#### parser

讀取 `PrometheusRule` YAML，判斷每條規則能不能在原版 Prometheus 上執行，或用到了 VictoriaMetrics 專屬的函數。結果是 JSON。

```bash
da-tools parser <subcommand> [options]
```

| 子命令 | 用途 |
|---|---|
| `import` | 分析規則檔 |
| `allowlist` | 列出 VictoriaMetrics 專屬的函數 |

這個命令需要 `da-parser` 執行檔，依序找 `--da-parser-binary <path>`、環境變數 `$DA_PARSER_BINARY`、`$PATH`。da-tools 映像已內建。

**`import`**

| 參數 | 說明 | 預設值 |
|---|---|---|
| `--input <path>` | 規則檔；`-` 表示標準輸入 | （必填） |
| `--output <path>` | 結果寫到哪裡 | `-`（標準輸出） |
| `--validate-strict-prom` | 用 Prometheus 自己的解析器再檢查一次 | 開 |
| `--fail-on-non-portable` | 有規則不能在 Prometheus 上執行時，結束碼是 1 | 關 |
| `--fail-on-ambiguous` | 有規則無法解析時，結束碼是 1 | 關 |
| `--generated-by <text>` | 寫進結果的產生者名稱，例如 CI 的 job ID | `da-parser@<version>` |

**`allowlist`**

| 參數 | 說明 | 預設值 |
|---|---|---|
| `--format text\|json` | 輸出格式 | `text` |

每條規則最常看的欄位：

| 欄位 | 內容 |
|---|---|
| `dialect` | `prom`（標準 PromQL）、`metricsql`（用到 VictoriaMetrics 專屬語法）或 `ambiguous`（無法解析） |
| `prom_compatible` | Prometheus 的解析器是否接受 |
| `vm_only_functions` | 用到的 VictoriaMetrics 專屬函數 |
| `analyze_error`、`strict_prom_error` | 解析失敗的原因 |
| `source_rule_id` | 規則在來源檔的位置 |

```bash
# 要求所有規則都能在原版 Prometheus 上執行
da-tools parser import --input prom-rules.yaml --fail-on-non-portable

# 檢查 Helm 產生的規則
helm template <CHART> | da-tools parser import --input -
```

| 代碼 | 說明 |
|---|---|
| `0` | 分析完成，沒有觸發失敗條件 |
| `1` | 觸發了 `--fail-on-non-portable` 或 `--fail-on-ambiguous` |
| `2` | 參數錯誤、檔案讀不了或格式錯誤，或找不到 `da-parser` |

---

### Onboard — 建立新租戶、bootstrap CI/CD

#### migrate

把一個租戶現有的 Prometheus 規則搬進平台。規則的條件不變，只加上租戶條件、label 與到期日；搬過來的告警先不通知，比對過再切換。

```bash
da-tools migrate <input_file> --tenant <ID> --owner <OWNER> --expiry <YYYY-MM-DD> [options]
```

<!-- DATOOLS_ARGS_START -->

**參數**

| 參數 | 說明 |
|------|------|
| `<input_file>` | 這個租戶現有的 Prometheus 規則檔 |

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `-o, --output-dir <DIR>` | 輸出目錄 | `migration_output` |
| `--tenant <ID>` | 這些規則屬於哪個租戶 | 必填 |
| `--config-dir <DIR>` | conf.d 目錄，用來查租戶有哪些 namespace。租戶的 namespace 與租戶 ID 不同名時要給 | 同名 |
| `--owner <OWNER>` | 負責人，寫進每條告警。不可以含 {{ | 必填 |
| `--expiry <YYYY-MM-DD>` | 到期日，必須晚於今天。到期前 14 天開始發出提醒告警 | 必填 |
| `--dry-run` | 只印報告，不寫檔 | — |
| `--policy <FILE>` | 檢查產出規則用的政策檔 | 內建政策 |

<!-- DATOOLS_ARGS_END -->

改了什麼、什麼情況會被拒絕、報告怎麼看，見[遷移引擎](migration-engine.md)；完整步驟見[遷移指南](migration-guide.md#原樣搬規則)。

產出的檔案都在 `-o` 底下：

| 檔案 | 用途 |
|---|---|
| `.migration/migrated/<tenant>/rules.yml` | 規則檔，由抓取原始指標的那台 Prometheus 載入 |
| `.migration/mapping/<tenant>.yaml` | 新舊規則的對照，交給 [`validate`](#validate) 比對 |
| `migration-report-<tenant>.txt` | 報告 |

- 只要有一條規則被拒絕，就一個檔都不寫。
- 輸入檔裡沒有告警時，只印報告、不寫檔，結束碼是 `0`。
- `-o` 指到使用中的 conf.d 也不會影響服務：平台不讀 `.` 開頭的目錄。

```bash
da-tools migrate ./legacy-rules.yml --tenant shop --owner team-db --expiry 2027-03-31 --dry-run
da-tools migrate ./legacy-rules.yml --tenant shop --owner team-db --expiry 2027-03-31 -o migration_output/
```

| 代碼 | 說明 |
|---|---|
| `0` | 完成 |
| `2` | 參數或輸入檔有問題、有規則被拒絕、產出的規則沒通過檢查，或寫不進輸出目錄 |

---

#### scaffold

產生新租戶的設定檔草稿。不帶參數執行會逐步詢問。

```bash
da-tools scaffold
da-tools scaffold --tenant <ID> --db <LIST> [options]
da-tools scaffold --from-onboard <FILE> [options]
```

<!-- DATOOLS_ARGS_START -->

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--tenant <ID>` | 租戶 ID，不給就會詢問 | — |
| `--db <LIST>` | 要監控的種類，以逗號分隔，例如 mariadb,redis。不給就會詢問 | — |
| `-o, --output-dir <DIR>` | 輸出目錄 | `scaffold_output` |
| `--catalog` | 列出支援的 exporter 後結束 | — |
| `--non-interactive` | 不詢問，缺少 `--tenant` 或 `--db` 就結束 | — |
| `--namespaces <LIST>` | 這個租戶使用的 namespace，以逗號分隔，用來產生建議的抓取設定 | — |
| `--routing-profile <NAME>` | 引用這個路由設定範本 | — |
| `--topology {1:1\|N:1}` | 一個租戶對應一個 namespace（1:1）還是多個（N:1，要搭配 `--namespaces`） | `1:1` |
| `--silent-mode {warning\|critical\|all\|disable}` | 哪些嚴重度只記錄、不通知；disable 等於不設 | — |
| `--severity-dedup {enable\|disable}` | critical 觸發時是否壓掉同一個 warning 的通知 | `enable` |
| `--routing-receiver <ADDR>` | 通知要送到哪裡：網址，或以逗號分隔的 email | — |
| `--routing-receiver-type {webhook\|email\|slack\|teams\|rocketchat\|pagerduty}` | 通知方式 | `webhook` |
| `--routing-smarthost <HOST:PORT>` | 寄 email 用的 SMTP 伺服器，例如 smtp.example.com:587 | — |
| `--routing-group-by <LIST>` | 依哪些 label 合併通知，以逗號分隔 | — |
| `--routing-group-wait <DURATION>` | 第一次通知前等多久，5s 到 5m | — |
| `--routing-group-interval <DURATION>` | 同一組有新告警時，隔多久再通知，5s 到 5m | — |
| `--routing-repeat-interval <DURATION>` | 告警沒解除時，隔多久重複通知，1m 到 72h | — |
| `--profile <NAME>` | 引用這個設定檔範本（profile），另外指定的選項會蓋過它 | — |
| `--from-onboard <FILE>` | 讀 onboard 產生的 `onboard-hints.json`，一次產生所有租戶 | — |

<!-- DATOOLS_ARGS_END -->

- `--db` 可用的名稱用 `da-tools scaffold --catalog` 查。`kubernetes` 會自動加入，不用寫。
- `--profile`、`--topology`、`--silent-mode`、`--severity-dedup` 與 `--routing-*` 只在同時給了 `--tenant` 和 `--db` 時有作用。

產出的檔案都在 `-o` 底下：

| 檔案 | 用途 |
|---|---|
| `.scaffold/conf.d/<tenant>.yaml` | 租戶設定 |
| `.scaffold/conf.d/_defaults.yaml` | 根目錄的預設設定範本 |
| `relabel_configs-<tenant>.txt` | 建議的抓取設定，有給 `--namespaces` 時才有 |
| `scaffold-report.txt` | 摘要 |

草稿放在 `.` 開頭的目錄，平台不會讀。檢查與套用：

1. 執行 `da-tools validate-config --config-dir <輸出目錄>/.scaffold/conf.d`。
2. 把租戶檔複製進自己的 conf.d。
3. 把 `_defaults.yaml` 的內容合併進根目錄的 `_defaults.yaml`。

用 `--profile` 時，先把定義它的 `_profiles.yaml` 複製進 `<輸出目錄>/.scaffold/conf.d/`，否則會因為找不到這個 profile 而拒絕。

草稿目錄裡留有其他租戶的檔案時也會拒絕。請移除它，或換一個 `-o`。

```bash
da-tools scaffold --tenant shop --db mariadb,redis
da-tools scaffold --tenant shop --db redis --topology N:1 --namespaces shop-web,shop-api
```

| 代碼 | 說明 |
|---|---|
| `0` | 完成 |
| `2` | 參數有問題、不支援的 `--db`、租戶 ID 不合法、產生的設定沒通過檢查，或寫不進輸出目錄。寫檔途中失敗時，前面的檔可能已經寫好，看訊息裡的檔名 |

---

#### grafana-import

把 Grafana dashboard 的 JSON 檔放進叢集：建立 ConfigMap 並加上 `grafana_dashboard=1` label，由 Grafana 的 sidecar 自動載入。需要 `kubectl`。

```bash
da-tools grafana-import (--dashboard <FILE> | --dashboard-dir <DIR> | --verify) [options]
```

<!-- DATOOLS_ARGS_START -->

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--dashboard <FILE>` | 匯入一個 dashboard JSON 檔 | — |
| `--dashboard-dir <DIR>` | 匯入這個目錄裡所有的 .json 檔，不含子目錄 | — |
| `--name <NAME>` | ConfigMap 名稱，只用於 `--dashboard`。不給就從檔名產生 | — |
| `--namespace <NS>` | Grafana 所在的 namespace | `monitoring` |
| `--dry-run` | 只印出會執行的 kubectl 指令 | — |
| `--verify` | 檢查叢集裡已有的 dashboard | — |
| `--json` | 輸出 JSON | — |

<!-- DATOOLS_ARGS_END -->

- 檔案會先全部讀過，任何一個讀不了就一個都不匯入。內容不是合法 JSON 的檔會跳過，其他的照常匯入，結束碼是 2。
- 匯入到一半 `kubectl` 沒有回應時會停下，報告會列出已套用的與還沒處理的。
- 報告寫 `its label is NOT confirmed` 時，ConfigMap 已建立但 label 可能沒加上，sidecar 不會載入。重跑一次即可。

```bash
da-tools grafana-import --dashboard overview.json --dry-run
da-tools grafana-import --dashboard-dir ./dashboards --namespace monitoring
da-tools grafana-import --verify --namespace monitoring
```

| 代碼 | 說明 |
|---|---|
| `0` | 完成 |
| `1` | `--verify` 找到內容不是合法 JSON 的 dashboard |
| `2` | 參數有問題、檔案讀不了、內容不是合法 JSON，或 `kubectl` 執行失敗 |

---

#### init

在你的 Git repo 產生接入平台需要的檔案：conf.d、CI pipeline、部署設定與 commit 前檢查。不帶參數執行會逐步詢問。

```bash
da-tools init [options]
```

<!-- DATOOLS_ARGS_START -->

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--ci {github\|gitlab\|both}` | CI 平台 | `both` |
| `--tenants <LIST>` | 租戶 ID，以逗號分隔。給了其他選項卻沒給它時，在終端機上會詢問，否則以錯誤結束 | — |
| `--rule-packs <LIST>` | 要用的規則包，以逗號分隔 | `mariadb,kubernetes` |
| `--deploy {kustomize\|helm}` | 部署方式 | `kustomize` |
| `--custom-alert-rules {configmap\|none}` | 是否產生自訂告警的規則 ConfigMap。用 Prometheus Operator，或規則放不進一個 ConfigMap 時選 none | `configmap` |
| `-o, --output-dir <DIR>` | 輸出目錄 | `.` |
| `--non-interactive` | 不詢問，缺少 `--tenants` 就結束 | — |
| `--force` | 覆蓋已有的檔案，包括手動改過的租戶設定，沒有備份 | — |
| `--dry-run` | 只列出會產生、覆蓋與刪除哪些檔案，不寫檔 | — |
| `--namespace <NS>` | 監控元件所在的 namespace | `monitoring` |
| `--da-tools-image <IMAGE>` | 產生的 CI 使用的 da-tools 映像，與執行 init 的版本相同 | `ghcr.io/vencil/da-tools:v0.0.0-dev` |
| `--config-source {configmap\|git}` | 設定來源，目前只支援 configmap | `configmap` |

<!-- DATOOLS_ARGS_END -->

產生哪些檔案、怎麼選部署方式、怎麼部署，見[用 Git 管理設定並自動部署](integration/gitops-deployment.md)。

**目錄裡已經有檔案時**

| 情況 | 結果 |
|---|---|
| 已經用 init 產生過（有 `.da-init.yaml`） | 拒絕，除非加 `--force` |
| 不是 init 產生的檔案，但路徑相同 | 拒絕，除非加 `--force` |
| 租戶可能已由 conf.d 的其他檔案宣告 | 不產生那個租戶的檔案並列出，其餘照做 |
| 根目錄的預設設定用了其他檔名，例如 `_defaults.yml` | 不產生 `_defaults.yaml` 並列出，其餘照做 |
| 同一個租戶會有兩份宣告，或兩種檔名的預設設定同時存在 | 拒絕，加 `--force` 也一樣。先合併成一份 |
| 要覆寫的租戶檔還宣告了不在 `--tenants` 裡的租戶 | 拒絕，加 `--force` 也一樣。把那個租戶移到自己的檔案，或加進 `--tenants` |
| 路徑只有大小寫不同，例如 `Conf.D/` | 拒絕，加 `--force` 也一樣。先改名 |
| conf.d 切不成 ConfigMap（只有 `--deploy kustomize`） | 拒絕，並列出原因 |

拒絕時不會寫任何檔案。

⛔ `--force` 會覆蓋所有產生過的檔案，包括每個租戶的設定，**沒有備份**。這次不再產生的舊檔案，沒改過的會刪除，改過的會保留。先用 `--dry-run` 看會動到哪些檔案。唯一不會覆蓋的是根目錄的 `.gitlab-ci.yml`。

```bash
da-tools init --ci github --tenants shop,payments --rule-packs mariadb,redis,kubernetes --non-interactive
da-tools init --ci both --tenants shop --dry-run
```

| 代碼 | 說明 |
|---|---|
| `0` | 完成，包括跳過部分檔案的情況 |
| `1` | 依上表拒絕，沒有寫任何檔案 |
| `2` | 參數有問題、給了選項卻沒給 `--tenants`，或 conf.d 裡有[讀不了的檔或目錄](#confd-裡有讀不了的檔) |

---

### Validate — commit／PR 前驗 schema、路由、基數、政策

#### lint

檢查租戶自訂的 Prometheus 規則檔是否符合平台政策。規則上線前，放在 CI 裡擋不合規的寫法。政策的內容見[自訂規則治理](custom-rule-governance.md#檢查的政策)。

```bash
da-tools lint <path...> [options]
da-tools lint --rule-pack-dir <DIR> [options]
```

<!-- DATOOLS_ARGS_START -->

**參數**

| 參數 | 說明 |
|------|------|
| `[<PATH>...]` | 規則檔或目錄，可給多個。目錄底下照 &lt;目錄&gt;/&lt;租戶&gt;/ 放 |

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--rule-pack-dir <DIR>` | 改為檢查 rule-packs 目錄裡的 Rule Pack。不能與路徑或 `--exclude` 一起用 | — |
| `--policy <FILE>` | 自己的政策檔，逐鍵蓋過內建政策 | 內建政策 |
| `--config-dir <DIR>` | conf.d 目錄，用來查租戶有哪些 namespace。租戶的 namespace 與租戶 ID 不同名時要給。不能與 `--rule-pack-dir` 一起用 | 同名 |
| `--ci` | 有 ERROR 時結束碼是 1，一個檔都沒選到時是 2。沒帶時兩者都是 0 | — |
| `--exclude <GLOB>` | 不讀符合的檔，可重複指定。不含 / 時比對檔名，含 / 時比對相對於所給目錄的路徑 | — |
| `--migrated` | 檢查的是 migrate 的產出，告警可以帶 `da_migrated`。不能與 `--rule-pack-dir` 一起用 | — |

<!-- DATOOLS_ARGS_END -->

規則檔照 `<目錄>/<租戶>/` 放，目錄名就是這些規則所屬的租戶。接受三種檔：Prometheus 規則檔、含規則的 ConfigMap、PrometheusRule。

**檢查什麼**

| 項目 | 要求 |
|------|------|
| 租戶隔離 | 每個 selector 都寫 `tenant="<租戶>"`。指標本身沒有 `tenant` label 時（例如 kube-state-metrics），改寫 `namespace="<租戶的 namespace>", tenant=""`。namespace 與租戶 ID 不同名時要帶 `--config-dir` |
| 保留 `tenant` | 告警的結果要帶著 `tenant`，不能被 `sum()`、`without(tenant)` 之類的寫法丟掉 |
| 必備欄位 | 政策要求的 label，以及 `owner` 與 `expiry` 兩個 annotation。`expiry` 寫成 `YYYY-MM-DD` |
| 查詢成本 | 不用政策禁止的函式；查詢的時間範圍與規則群組的執行間隔不超過上限 |
| `da_migrated` | 不能自己寫這個 label。它是 `migrate` 產出的告警專用的 |

`--rule-pack-dir` 檢查的是平台的 Rule Pack，不屬於任何租戶，所以不檢查租戶隔離、`owner` 與 `expiry`。

**哪些檔會被讀**

- 給目錄時，讀底下所有的 `*.yaml` 與 `*.yml`，不讀名稱以 `.` 開頭的檔與目錄，也不跟進指向目錄的 symlink。
- 目錄裡有不是規則的 YAML（例如 `Chart.yaml`、Helm 範本）時會報 `ERROR`，請用 `--exclude` 排除。
- ConfigMap 裡的規則如果連 YAML 都解不開（例如用 tab 縮排），會被當成一般文字略過，不會報錯。

**範例**

```bash
# 接進 CI 一定要帶 --ci
da-tools lint rule-packs/custom/ --ci

# 目錄裡混有 Helm 範本
da-tools lint my-rules/ --exclude 'templates/*' --ci
```

**結束碼**

| 代碼 | 說明 |
|------|------|
| `0` | 沒有 `ERROR`。⚠️ 沒帶 `--ci` 時，有 `ERROR` 也是 `0` |
| `1` | 帶 `--ci`，而且有 `ERROR` |
| `2` | 沒有檢查：參數錯誤、路徑或政策檔不能用，或帶 `--ci` 卻一個檔都沒選到 |

---

#### analyze-gaps

逐一列出租戶的 `custom_` 指標，以及哪些平台告警讀同一個原始指標。用來判斷自訂的閾值能不能改用平台的告警。

```bash
da-tools analyze-gaps (--config-dir <DIR> | --tenant-config <FILE>) [options]
```

<!-- DATOOLS_ARGS_START -->

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--config-dir <DIR>` | conf.d 根目錄。與 `--tenant-config` 擇一 | — |
| `--tenant-config <FILE>` | 單一租戶檔。只讀這個檔寫的值，不套用繼承 | — |
| `-o, --output <FILE>` | 另外把 JSON 報告寫到這個檔 | — |
| `--json` | stdout 只印 JSON | — |
| `--at <RFC3339>` | 以這個時間判斷 expires 過期了沒，RFC 3339 格式。只用在 `--config-dir` | 現在 |

<!-- DATOOLS_ARGS_END -->

**兩種讀法**

| 參數 | 說明 |
|------|----------|
| `--config-dir` | exporter 一整天實際送出的閾值，含繼承來的。沒有送出的不列，例如整天 `disable` 或平台沒有宣告的 key |
| `--tenant-config` | 這一個檔寫了什麼，不套用繼承 |

**怎麼看結果**

| `coverage` | 意思 | 接著做什麼 |
|------------|------|------------|
| `read` | 有平台告警讀這個指標，報告會列出告警名稱、平台的 key、單位與預設值 | 比較單位與數值，合適就改用平台的 key |
| `pack-only` | 名稱符合某個 Rule Pack 的前綴，但沒有平台告警讀它 | 保留自訂規則 |
| `none` | 不屬於任何 Rule Pack | 保留自訂規則 |

⚠️ 搬數字前先看單位：自訂的值可能是次數，平台的 key 可能是百分比。

**範例**

```bash
da-tools analyze-gaps --config-dir conf.d/
da-tools analyze-gaps --tenant-config conf.d/db-a.yaml --json
```

**結束碼**

| 代碼 | 說明 |
|------|------|
| `0` | 列出完成，沒有 `custom_` 指標也算 |
| `2` | 沒有結果：參數錯誤、輸入不能用（conf.d 的問題見[共用的拒絕](#confd-裡有讀不了的檔)）、報告寫不出去，或讀不到平台的 Rule Pack |

---

#### validate-config

一次檢查整份 conf.d：檔案讀不讀得了、欄位合不合規定、路由能不能用、每個設定有沒有元件會讀。適合放在 CI 裡，合併前擋下有問題的設定。

```bash
da-tools validate-config --config-dir <DIR> [options]
```

<!-- DATOOLS_ARGS_START -->

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--config-dir <DIR>` | conf.d 根目錄 | 必填 |
| `--policy <PATH>` | 部署端的 policy 檔，各命令共用同一份。沒給時不套用 receiver 網域的允許清單 | — |
| `--lint-policy <FILE>` | 自訂規則的政策檔，與 `--rule-packs` 一起用 | 內建政策 |
| `--rule-packs <DIR>` | 同時檢查這個目錄裡的 Rule Pack | — |
| `--json` | 輸出 JSON | — |
| `--policy-dsl <FILE>` | 另外再套用這個檔的規則，寫在頂層的 policies 之下 | 只用 `_defaults.yaml` 的 `_policies` |
| `--strict` | 路由檢查加上 `--strict`，部分警告會變成不通過，見 generate-routes | — |

<!-- DATOOLS_ARGS_END -->

`--config-dir` 要指向 conf.d 的根目錄。只給子目錄時，租戶繼承不到根目錄的預設值，結果會不對。

它需要 da-guard 與 da-read，da-tools 映像已內建。從原始碼執行時，先跑 `make da-guard-build da-read-build`，再把 `$DA_GUARD_BINARY` 與 `$DA_READ_BINARY` 指到 `.build/` 底下的執行檔。

**檢查什麼**

報告裡每一項是 `PASS`、`WARN` 或 `FAIL`。不是 `PASS` 的項目會附上建議的處理方式。

| 檢查項目 | 什麼情況不會通過 |
|------|------|
| `yaml_syntax` | 檔案不是合法的 YAML、不是 UTF-8，或最外層不是「鍵: 值」的形式 |
| `yaml_quoting` | 該是字串的值沒加引號，被讀成數字、布林或日期。閾值也是字串，要寫成 `"70"`。布林欄位寫成 `yes`、`no` 時是 `WARN`，請改成 `true`、`false` |
| `json_schema` | 欄位名稱、型別或值不符合 [JSON Schema](schemas/README.md) |
| `routes` | `generate-routes --validate` 不通過，見 [`generate-routes`](#generate-routes)；或有設定沒有作用，見下方「沒有作用的設定」 |
| `custom_rules` | 自訂規則不符合平台政策，見 [`lint`](#lint)。有給 `--rule-packs` 才檢查 |
| `profiles` | profile 裡寫了路由設定。`_profile` 指向不存在的 profile，或寫在 `_defaults.yaml` 裡時是 `WARN` |
| `policy_dsl` | 違反 `_policies` 或 `--policy-dsl` 的規則，寫法見 [`evaluate-policy`](#evaluate-policy) |
| `tenant_uniqueness` | 同一個租戶寫在兩個檔裡。exporter 會拒絕載入整份 conf.d，**所有租戶**都會失去告警 |
| `tenant_file_name` | 租戶檔的檔名不是 `<租戶 ID>.yaml`，或一個檔寫了多個租戶 |
| `root_defaults` | 根目錄 `_defaults.yaml` 的 `defaults:` 裡有巢狀的值、空值或路由設定。`defaults:` 只放閾值，路由預設寫在 `_routing_defaults:` |
| `guard_errors` | da-guard 回報 `error`，例如 exporter 讀不懂的閾值。各種問題的意思見 [`guard`](#guard) |
| `no_alert` | 閾值有送出，但平台的告警都沒用到它，通常是名稱拼錯。最多是 `WARN`；只有你自己的規則會用到時可以不理 |
| `platform_defaults` | 只是說明，列出平台預設啟用的閾值在這份 conf.d 裡怎麼處理，見下方「平台預設的閾值」 |
| `tier_inversion` | 租戶實際拿到的 critical 閾值沒有比 warning 嚴格，warning 會一直被靜音 |

- **到期後的結果也會判**：`tier_inversion` 與 `policy_dsl` 除了判現在，也判每個閾值的 `expires` 到期之後（最近的 100 個到期時刻，超過會寫明從哪一刻起沒判）。那時才會出錯的，訊息會寫 `after the expires: at … passes`。
- **沒檢查不等於通過**：`no_alert`、`platform_defaults`、`tier_inversion` 判斷不了時是 `WARN`，並寫 `not checked`。
- 有檔案讀不了時，先修那些檔。其他項目的結果不包含它們，可能會跟著改變。

**沒有作用的設定**

`routes` 裡以 `key verdict:` 開頭的行，每一行指出一個檔案裡的一個鍵。有 `error` 就不通過，`warning` 是 `WARN`，`notice` 只供參考。要看某個租戶的每個鍵由誰讀，用 [`explain-keys`](#explain-keys)。

| 種類 | 意思 | 怎麼處理 |
|------|------|------|
| `unread` | 沒有元件會讀這個鍵 | 拼錯就更正。該由平台提供的閾值，在根目錄的 `defaults:` 或 `optional_overrides:` 宣告。都不是才刪除 |
| `value_unread` | 鍵有人讀，但值讀不懂 | 改值，不要改鍵 |
| `schedule_unread` | 這個鍵不支援依時段變化 | 拿掉時段與到期時間 |
| `dead_entry` | 排程裡有一段永遠輪不到 | 刪掉那一段，或調整順序 |
| `series_collision` | 同一租戶的兩個鍵產生同一條指標，會讓 `/metrics` 對所有租戶失效。在這裡改由 `guard_errors` 回報，名稱是 `metrics_not_gatherable` | 只留一個 |
| `disable_noop` | `disable` 沒有關掉任何東西 | 通常是鍵拼錯 |
| `disable_cascade` | 同一組的主要閾值已經關掉，這一行沒有作用 | 刪掉這一行，或重新開啟主要閾值 |
| `profile_not_judged` | 沒有租戶使用這個 profile，無法判斷 | 不必處理 |

⚠️ 分散在多個 repo 時，要驗組裝好的 conf.d。只驗其中一隊的目錄會缺少根目錄的平台設定，閾值會被報成 `unread`。

**平台預設的閾值**

`platform_defaults` 逐一列出平台預設啟用的閾值。第一行的摘要代表這份 da-tools 帶的預設值版本，與 exporter 的摘要相同，兩邊的預設值才一致。

| 狀態 | 意思 |
|------|------|
| `builtin` | 根目錄沒有寫，用平台的值。後面是實際拿到這個值的租戶數 |
| `overridden` | 根目錄寫了自己的數字。與平台的值相同時會標明是複製品，可以用 [`migrate-builtin-defaults`](#migrate-builtin-defaults) 刪除 |
| `opted_out` | 根目錄寫了 `disable`，整個平台預設不啟用 |

以 `pack` 開頭的行列出平台沒有提供預設值的閾值。`0/N` 表示沒有租戶設定它，相關的告警不會響。

**子目錄裡的設定**

各項檢查都會讀子目錄，只有 `_policies` 例外：它只從根目錄的 `_defaults.yaml` 讀。所以子目錄裡有 `_defaults.yaml` 時，`policy_dsl` 會是 `WARN` 並列出沒讀的檔，這是正常的。

**範例**

```bash
da-tools validate-config --config-dir conf.d

# CI：連同部署端 policy 一起檢查，結果輸出成 JSON
da-tools validate-config --config-dir conf.d --policy policy.yaml --strict --json
```

**JSON 輸出**

`--json` 輸出一個陣列，每個元素是一項檢查。

| 鍵 | 型別 | 何時出現 | 意思 |
|----|------|------|------|
| `check` | string | 一定有 | 檢查項目 |
| `status` | string | 一定有 | `pass`、`warn` 或 `fail` |
| `details` | string[] | 一定有 | 明細，可能是空的 |
| `caller_error` | bool | 一定有 | 問題出在參數、環境或目錄結構，不是設定的內容 |
| `unusable_files` | string[] | `yaml_syntax` 有讀不了的檔 | 讀不了的檔 |
| `skipped_unusable_files` | string[] | 其他項目，有讀不了的檔 | 這一項沒有涵蓋的檔 |
| `skipped_nested_files` | string[] | 有子目錄的檔沒讀 | 沒讀的檔 |
| `suggested_action` | string | `status` 不是 `pass` | 建議的處理方式 |
| `docs_link` | string | 與 `suggested_action` 一起 | 說明頁的網址 |

不一定有的鍵在條件不成立時不會出現，讀取時要先確認鍵存在。

**結束碼**

| 代碼 | 說明 |
|------|------|
| `0` | 沒有 `FAIL`。可能有 `WARN`，請看 `Result:` 那一行 |
| `1` | 有 `FAIL`，或 conf.d 裡有檔案讀不了 |
| `2` | 不是設定內容的問題：參數、路徑或 policy 檔不能用，conf.d 裡沒有設定檔，找不到 da-guard 或 da-read，或路由產生器不接受這種目錄結構 |

一開始就無法執行時（例如路徑不存在、找不到 da-guard），不會輸出報告，`--json` 的 stdout 是空的，原因在 stderr。其他結束碼 `2` 仍會輸出報告，`caller_error` 是 `true` 的項目就是原因。

---

#### config-diff

比較兩份 conf.d 實際產生的結果，列出每個變更影響哪些租戶。適合放在 PR 的 CI，讓審查的人看到改一行平台預設會動到誰。

```bash
da-tools config-diff --old-dir <DIR> --new-dir <DIR> [options]
```

<!-- DATOOLS_ARGS_START -->

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--old-dir <DIR>` | 變更前的 conf.d。不存在或沒有設定檔時當成第一次匯入 | 必填 |
| `--new-dir <DIR>` | 變更後的 conf.d | 必填 |
| `--at <TIME>` | 以這個時間讀排程、靜默與維護時段，RFC 3339 格式，兩邊共用 | 現在 |
| `--json-output` | 輸出 JSON | — |
| `--format {markdown\|json}` | 輸出格式 | `markdown` |

<!-- DATOOLS_ARGS_END -->

它比的是結果，不是檔案文字：exporter 會送出的閾值與設定，以及完整的 Alertmanager 設定。所以改 `_defaults.yaml` 之類的平台檔，也會列出受影響的租戶；只改註解或排版則不算變更。

在 CI 裡，`--at` 建議給 base commit 的時間（`git show -s --format=%cI <base>`），重跑時結果才會一樣。

**怎麼看閾值表**

| 分類 | 意思 | 影響 |
|------|------|------|
| `tighter` | 閾值變低 | 告警可能變多 |
| `looser` | 閾值變高 | 告警可能變少 |
| `added` | 開始送出這個閾值 | 告警開始有作用 |
| `removed` | 不再送出這個閾值 | 告警失去作用 |
| `toggled` | 在啟用與 `disable` 之間切換 | 告警打開或關閉 |
| `modified` | 其他改變，例如排程 | 要由人看 |

- 值後面標 `(not served)` 表示檔案有寫，但 exporter 沒有送出。
- 「`disable` With No Effect」一節列出沒有關掉任何東西的 `disable`，常見原因是 key 拼錯。
- 「Custom Alert Changes」標 **DISABLED (alert silenced)** 的，是被 `disable` 關掉的自訂告警。
- 收件者的憑證只顯示有沒有變，內容一律遮住。改寫過的副本（例如 URL 編碼）遮不到，不要把憑證寫在別的欄位。

`--format json` 的頂層有 `schema`（目前是 `da-tools.config-diff/v1`）、`exit_code` 與各類變更的清單。每筆變更都帶受影響的 `tenants`。

**範例**

```bash
da-tools config-diff --old-dir base/conf.d --new-dir conf.d --at 2026-10-10T03:00:00Z
```

**結束碼**

| 代碼 | 說明 |
|------|------|
| `0` | 沒有變更 |
| `1` | 有變更，或有要由人看的平台設定，或 base 的設定壞了而無法比較 |
| `2` | 沒有結果：PR 的 conf.d 不能用、工具本身失敗，或參數錯誤 |

⚠️ `1` 表示「有變更」，不是失敗。CI 步驟要這樣接，否則每支有變更的 PR 都會失敗：

```bash
rc=0
da-tools config-diff --old-dir base/conf.d --new-dir conf.d > report.md || rc=$?
[ "$rc" -le 1 ] || exit "$rc"
```

##### config-diff 的平台設定

`_` 開頭的檔裡，每個有變的頂層 key 都會列在「Platform Settings」，依能不能看出影響分組：

| 報告的分組 | 意思 | 結束碼 |
|---|---|---|
| `Rendered` | 有影響，內容在報告的其他段落 | `1` |
| `Changed, no effect on the renders that read it` | 確定沒有影響，例如每個租戶都自己覆寫了這個預設值 | 不影響 |
| `Changed, but the renders show no difference` | 比不出影響，請自己看。這個 key 有一部分內容不在比較範圍 | `1` |
| `Not read where it is written` | 寫在沒有元件會讀的位置，例如把 `defaults` 寫在 `_platform.yaml` | `1` |
| `Not compared` | 不在比較範圍，請自己看。例如 `max_metrics_per_tenant`，或 tenant-api 的 `groups` | `1` |
| `Checked by CI, not compared` | 由別的檢查負責：`_policies` 由 `validate-config`，`domain_policies` 由 `generate-routes --validate --strict` | 不影響 |

只有一部分在比較範圍的 key：`optional_overrides`、`dimensions`、`state_filters`（其中的 `reasons`）、`_routing_defaults`（其中的 `routes`）。這樣分組的理由見 [ADR-204](adr/204-config-diff-compares-rendered-output.md)。

##### config-diff 渲染失敗時的結束碼

| 情況 | 結束碼 | 報告 |
|---|---|---|
| PR 的設定壞了 | `2` | 壞掉的部分寫「not computed」，其餘照常比較 |
| PR 沒有 conf.d，或裡面沒有設定檔 | `2` | 不輸出 |
| base 的設定壞了 | `1` | 該部分整個寫「not compared」，不會擋下修好它的 PR |
| base 沒有 conf.d，或裡面沒有設定檔 | `1` | 當成第一次匯入，所有租戶都算新增 |
| 任一邊的目錄存在但讀不到 | `2` | 不輸出 |
| 工具失敗，例如找不到 da-guard | `2` | 寫「not computed」 |

---

#### drift-detect

比較多個 conf.d 目錄，找出不一致的檔案。適合檢查應該相同的叢集或分支有沒有走樣。也能比較一個目錄與叢集上的 PrometheusRule。

```bash
da-tools drift-detect --dirs <DIR1>,<DIR2>[,...] [options]
```

<!-- DATOOLS_ARGS_START -->

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--dirs <LIST>` | 要比較的目錄，以逗號分隔。configmap 模式至少 2 個，operator 模式恰好 1 個 | 必填 |
| `--mode {configmap\|operator}` | configmap：比較多個目錄；operator：比較一個目錄與叢集上的 PrometheusRule | `configmap` |
| `--labels <LIST>` | 報告上每個目錄的名稱，以逗號分隔，順序與數量同 `--dirs` | dir-1,dir-2,… |
| `--ignore-prefix <LIST>` | 檔名以這些字開頭時，不一致算預期內，以逗號分隔 | `_cluster_,_local_` |
| `--kubeconfig <FILE>` | kubeconfig 的路徑。只用在 operator 模式 | — |
| `--context <NAME>` | Kubernetes context 的名稱。只用在 operator 模式 | — |
| `--namespace <NAME>` | PrometheusRule 所在的 namespace。只用在 operator 模式 | `monitoring` |
| `--json` | 輸出 JSON | — |
| `--markdown` | 輸出 Markdown | — |
| `--ci` | 有預期外的不一致時，結束碼是 1 | — |

<!-- DATOOLS_ARGS_END -->

- 比的是檔案內容，連註解不同也算不一致。要看對告警的影響，請用 [`config-diff`](#config-diff)。
- 子目錄也會比較，檔案以相對路徑對應。檔案搬到別的子目錄，算一個消失、一個新增。
- 各叢集本來就不同的設定，放在 `_cluster_` 或 `_local_` 開頭的檔裡，就會算預期內。
- 目錄以逗號直接相接，不要加空白。

**範例**

```bash
# 在 CI 比較兩個叢集
da-tools drift-detect --dirs cluster-a/conf.d,cluster-b/conf.d --labels prod-a,prod-b --ci

# 比較本機目錄與叢集上的 PrometheusRule
da-tools drift-detect --mode operator --dirs rules/ --namespace monitoring
```

operator 模式以檔名對應 PrometheusRule 的名稱：`foo.yaml` 對應名為 `foo` 的 PrometheusRule。

**結束碼**

| 代碼 | 說明 |
|------|------|
| `0` | 一致，或只有預期內的不一致。⚠️ 沒帶 `--ci` 時，有預期外的不一致也是 `0` |
| `1` | 帶 `--ci`，而且有預期外的不一致 |
| `2` | 沒有比較：參數錯誤、目錄不能用（見[共用的拒絕](#confd-裡有讀不了的檔)）、找不到 da-guard，或 operator 模式下 `kubectl` 失敗 |

---

#### evaluate-policy

用你寫的規則檢查租戶設定，例如「連線數的閾值不得高於 90」「每個租戶都要寫負責人」。不需要安裝別的東西；已經在用 OPA 的話，見 [`opa-evaluate`](#opa-evaluate)。

```bash
da-tools evaluate-policy --config-dir <conf.d> [options]
```

<!-- DATOOLS_ARGS_START -->

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--config-dir <DIR>` | conf.d 根目錄 | 必填 |
| `--policy <FILE>` | 另外再套用這個檔的規則，寫在頂層的 policies 之下 | 只用 `_defaults.yaml` 的 `_policies` |
| `--json` | 輸出 JSON | — |
| `--ci` | 有 error 級違規時，結束碼是 1 | — |

<!-- DATOOLS_ARGS_END -->

**怎麼寫規則**

寫在 conf.d 根目錄 `_defaults.yaml` 的 `_policies`，或另一個檔的 `policies`，用 `--policy` 指定。兩邊都有時，全部都會檢查：

```yaml
policies:
  - name: connection-cap
    target: mysql_connection_usage_percent
    operator: lte
    value: 90
    severity: error
  - name: owner-required
    target: _metadata.owner
    operator: required
    severity: warning
```

| 欄位 | 說明 |
|------|------|
| `target` | 檢查哪個 key。巢狀欄位用 `.`，例如 `_metadata.owner`；頂層 key 可以用 `*`，例如 `mysql_*` |
| `operator` | 見下表。沒寫時是 `required` |
| `value` | 比較的值。`required` 與 `forbidden` 不能寫，其他一定要寫 |
| `severity` | `error` 或 `warning`。沒寫時是 `error` |
| `when` | 只在這個條件成立時檢查，同樣寫 `target`、`operator`、`value` |
| `exclude_tenants` | 不檢查的租戶，寫成清單 |

| 運算子 | 要求 |
|--------|------|
| `required`、`forbidden` | 有值、沒有值 |
| `equals`、`not_equals` | 等於、不等於 |
| `gte`、`lte`、`gt`、`lt` | 比大小，可以是數字或時長（`5m`） |
| `one_of` | 是清單裡的其中一個 |
| `matches` | 符合正規表示式 |
| `contains` | 包含這段文字 |

任何一條規則寫錯，整份都不會評估，並列出每一條錯在哪裡。

**規則讀到的是哪個值**

- **閾值**：exporter 一整天實際送出的數字，含繼承與排程。任何時段違規就算違規，什麼時候執行結果都一樣。整天沒有送出的 key 當成沒有。
- **`_routing`**：合併平台預設與 routing profile 之後的結果。
- **其他 `_` 開頭的 key**：租戶寫的值加上繼承。exporter 自己補的預設值不算有寫，不認得的 key 也不會檢查。

**值是清單時**（例如 `_metadata.tags`、`_expected_exporters`）

- 規則本身要求每個元素都符合。`one_of: [prod]` 遇到 `[prod, other]` 是違規。
- `when` 只要有一個元素符合就成立；`not_equals` 例外，要全部都不等於。
- 要求「清單裡至少有 `prod`」時，兩者一起用：

```yaml
policies:
  - name: need-prod-tag
    target: _metadata.tags
    operator: equals
    value: prod
    when: {target: _metadata.tags, operator: not_equals, value: prod}
```

沒寫 `tags` 的租戶不會被這條規則檢查；要一併擋下，另加一條 `required`。

**範例**

```bash
da-tools evaluate-policy --config-dir conf.d/ --ci
da-tools evaluate-policy --config-dir conf.d/ --policy policies/production.yaml --ci
```

**結束碼**

| 代碼 | 說明 |
|------|------|
| `0` | 沒有 `error` 級違規，或沒有任何規則。⚠️ 沒帶 `--ci` 時，有違規也是 `0` |
| `1` | 帶 `--ci`，而且有 `error` 級違規 |
| `2` | 沒有評估：參數錯誤、規則寫錯、規則檔或 conf.d 不能用（見[共用的拒絕](#confd-裡有讀不了的檔)），或找不到 da-guard |

---

#### opa-evaluate

把租戶設定轉成 OPA 的輸入，交給你的 OPA 政策判斷。適合已經用 OPA 管理政策的團隊；只需要簡單規則時，用 [`evaluate-policy`](#evaluate-policy)。

```bash
da-tools opa-evaluate --config-dir <conf.d> (--opa-url <URL> | --policy-path <FILE>) [options]
```

<!-- DATOOLS_ARGS_START -->

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--config-dir <DIR>` | conf.d 根目錄 | 必填 |
| `--opa-url <URL>` | OPA server 的網址，例如 `http://localhost:8181`。給了就不用本機的 opa | — |
| `--opa-binary <PATH>` | 本機 opa 執行檔的路徑 | `opa` |
| `--policy-package <NAME>` | 政策的 package，讀其中的 violations | `dynamic_alerting.policy` |
| `--policy-path <FILE>` | .rego 檔的路徑，給本機的 opa 用 | — |
| `--json` | 輸出 JSON | — |
| `--ci` | 有 error 級違規時，結束碼是 1 | — |
| `--dry-run` | 只印出 OPA 的輸入，不呼叫 OPA | — |
| `--at <RFC3339>` | 以這個時間判斷 expires 過期了沒，RFC 3339 格式 | 現在 |

<!-- DATOOLS_ARGS_END -->

da-tools 映像不含 `opa`，在容器裡請用 `--opa-url`。網址要直接指到 OPA，不會跟隨轉址。

**政策要回傳什麼**

工具讀 `<package>.violations`。每一筆是一個物件，欄位是 `msg`、`severity`、`tenant`、`field`。`severity` 是 `warning` 時算警告，其他值或沒寫都算 `error`。

**OPA 收到的輸入**

| 欄位 | 內容 | 用途 |
|------|------|------|
| `input.served` | 每個租戶一整天實際送出的閾值，每個 key 是一串時段：`{"from", "to", "value", "severity"}` | 判斷閾值的數字 |
| `input.unserved` | 有設定、但整天都沒有送出的閾值 | 找出沒有作用的設定 |
| `input.tenants` | 租戶寫的值加上繼承 | 判斷 `_metadata` 等其他設定 |
| `input.defaults` | 根目錄 `_defaults.yaml` 的內容，閾值在 `input.defaults.defaults` | 判斷平台預設 |

- 某個時段沒有送出時，`value` 是 `null`。比大小前要先排除它，因為 Rego 把 `null` 排在所有數字之前。
- `input.tenants` 的 `_routing` 沒有套用平台預設。要檢查最後的路由，請用 `evaluate-policy`。
- 想看完整的輸入，用 `--dry-run`。

**政策範例**

任何時段的閾值高於 90：

<!-- rego-example: served-over-threshold -->
```rego
package vibe.examples.served_over_threshold

import rego.v1

violations contains v if {
	some t, keys in input.served
	some seg in keys.mysql_connection_usage_percent
	seg.value != null
	seg.value > 90
	v := {
		"msg": sprintf("mysql_connection_usage_percent is over 90 in %s-%s UTC", [seg.from, seg.to]),
		"severity": "error",
		"tenant": t,
		"field": "mysql_connection_usage_percent",
	}
}
```

任何時段的閾值低於 50：

<!-- rego-example: served-under-floor -->
```rego
package vibe.examples.served_under_floor

import rego.v1

violations contains v if {
	some t, keys in input.served
	some seg in keys.mysql_connection_usage_percent
	seg.value != null
	seg.value < 50
	v := {
		"msg": sprintf("mysql_connection_usage_percent is under 50 in %s-%s UTC", [seg.from, seg.to]),
		"severity": "error",
		"tenant": t,
		"field": "mysql_connection_usage_percent",
	}
}
```

有設定但從來沒有送出：

<!-- rego-example: configured-never-served -->
```rego
package vibe.examples.configured_never_served

import rego.v1

violations contains v if {
	some t, keys in input.unserved
	some k, _ in keys
	v := {
		"msg": sprintf("%s is configured but never served", [k]),
		"severity": "warning",
		"tenant": t,
		"field": k,
	}
}
```

**範例**

```bash
da-tools opa-evaluate --config-dir conf.d/ --opa-url http://localhost:8181 --ci

# 先看 OPA 會收到什麼
da-tools opa-evaluate --config-dir conf.d/ --dry-run
```

**結束碼**

| 代碼 | 說明 |
|------|------|
| `0` | 沒有 `error` 級違規。⚠️ 沒帶 `--ci` 時，有違規也是 `0` |
| `1` | 帶 `--ci`，而且有 `error` 級違規 |
| `2` | 沒有評估：參數錯誤、conf.d 不能用（見[共用的拒絕](#confd-裡有讀不了的檔)）、連不到 OPA 或它執行失敗、找不到 `<package>.violations`，或回傳的格式不對 |

---

#### guard

檢查整棵 `conf.d/` 的閾值設定是否真的會生效，並可列出每個租戶實際拿到的值。結果取自 exporter 自己的載入程式，與正式環境一致。

不檢查路由與 domain policy；那部分用 [`generate-routes`](#generate-routes)，兩個命令都要跑：

```bash
da-tools guard defaults-impact --config-dir conf.d/
da-tools generate-routes --config-dir conf.d/ --validate --strict
```

**子命令**

| 子命令 | 用途 |
|---|---|
| `defaults-impact` | 檢查閾值設定，輸出 Markdown 或 JSON 報告 |
| `served-values` | 列出 exporter 在 `/metrics` 對每個租戶實際送出的值（JSON） |
| `effective` | 列出每個租戶合併後的設定，以及每個值來自哪個檔（JSON） |
| `confd-split` | 把 `conf.d/` 切成不可變的 ConfigMap，用法見 [GitOps 部署](integration/gitops-deployment.md#不用-init自己切設定) |

想知道某個鍵有沒有作用，用 [`explain-keys`](#explain-keys) 比較快。

這個命令需要 `da-guard` 執行檔，依序找 `--da-guard-binary <path>`、環境變數 `$DA_GUARD_BINARY`、`$PATH`。da-tools 映像已內建。

**`defaults-impact`**

| 參數 | 說明 | 預設值 |
|---|---|---|
| `--config-dir <path>` | `conf.d/` 根目錄 | （必填） |
| `--scope <path>` | 只檢查這個子目錄的租戶。相對路徑從 `--config-dir` 算起，不是目前的工作目錄 | 整棵樹 |
| `--required-fields <a,b,c>` | 每個租戶都必須有值的欄位，以逗號分隔，可用點號表示層級。不接受路由的鍵 | 空 |
| `--cardinality-limit <n>` | 每個租戶最多可產生幾列閾值；`0` 表示不檢查 | 根目錄 `_defaults.yaml` 的 `max_metrics_per_tenant`（沒寫為 500） |
| `--cardinality-warn-ratio <r>` | 達到上限的幾成就警告 | 0.8 |
| `--baseline-config-dir <path>` | 變更前的同一棵樹。`max_metrics_per_tenant` 被調高或關閉時，報告開頭會提示；不影響結束碼 | 空 |
| `--format md\|json` | 報告格式 | md |
| `--output <path>` | 把報告寫到檔案；上層目錄必須已存在 | stdout |
| `--warn-as-error` | 有警告也算失敗 | 關 |

| 代碼 | 說明 |
|---|---|
| 0 | 沒有錯誤（可能有警告） |
| 1 | 有錯誤，或加了 `--warn-as-error` 時有警告。依報告修正 |
| 2 | 參數或路徑錯誤、找不到 `da-guard`、同一個租戶在兩個檔宣告，或檔名不是合法的 UTF-8。原因見 stderr |
| 3 | 有設定檔 exporter 讀不了，會整份略過。先修好報告點名的檔再重跑，其他結果不完整 |
| 4 | 閾值沒有錯誤，但樹上有路由或 domain policy，這個命令不判斷。改用上面的 `generate-routes` 檢查 |

同時符合多種情況時，優先順序是 3、1、4。設定裡有路由是常態，所以 CI 通常把 4 當成「接著跑 `generate-routes`」，不要當成失敗。

JSON 報告的 `undetermined` 列出造成結束碼 4 的檔案與鍵；`reason` 是 `routing_key`、`domain_policy`、`routing_profiles_file`、`unreadable_outside_run`、`invalid_tenant_id`、`duplicate_tenant` 之一。

**檢查項目：租戶設定**

| Finding kind | 嚴重度 | 意義與修法 |
|---|---|---|
| `missing_required` | error | 租戶沒有 `--required-fields` 要求的欄位，或值是 null |
| `redundant_override` | warn | 租戶寫的值與繼承來的相同，可以刪掉 |
| `cardinality_exceeded` | error | 租戶的閾值列數超過上限。超過 `max_metrics_per_tenant` 的部分，exporter 不會送出 |
| `cardinality_warning` | warn | 閾值列數接近上限 |
| `value_not_served` | error | exporter 沒有照寫的值送出。訊息開頭是原因代號（見下方 `effective` 的原因表），例如值不是數字、嚴重度後綴不是 `warning`／`critical`、時段格式錯誤 |
| `schedule_null_value` | error | 有時段覆寫的排程裡寫了 null |
| `custom_alert_duplicate_series` | error | `_custom_alerts` 有兩項形狀與嚴重度都相同，會互相衝突，請刪掉一項 |
| `custom_alert_rejected` | error | `_custom_alerts` 有一項的欄位不合法，這條告警永遠不會觸發 |
| `custom_alert_over_cap` | error | 租戶自己的 `_custom_alerts` 超過每租戶 20 列 |
| `metrics_not_gatherable` | error | 兩個鍵產生同一條指標，會讓 `/metrics` 對**所有租戶**回 500 |

**檢查項目：`_defaults.yaml`**

| Finding kind | 嚴重度 | 意義與修法 |
|---|---|---|
| `root_defaults_unwrapped` | error | 根目錄的檔沒有 `defaults:`，寫在頂層的閾值不會生效。請移到 `defaults:` 底下 |
| `defaults_toplevel_ignored` | error | 已有 `defaults:`，但閾值之類的鍵寫在它外面，不會生效。閾值請移到 `defaults:` 底下，其他的鍵照訊息裡的修法處理（`_routing_defaults`、`max_metrics_per_tenant` 這類本來就寫在頂層的不受影響） |
| `root_default_refused` | error | 根目錄 `defaults:` 的值不是數字，這一行等於沒寫：有平台內建值的閾值改用內建值，沒有的就不會送出 |
| `root_defaults_reserved_key` | error | 根目錄 `defaults:` 只能放閾值，`_` 開頭的鍵不會生效。請寫到租戶自己的檔 |
| `root_defaults_critical_key` | warn | 根目錄寫了 `<key>_critical`，但 `<key>` 本身沒有值，所以不會送出 |
| `root_default_null_undeclared` | warn | 租戶設了某個閾值，但根目錄把它寫成 null，等於沒宣告，不會送出 |
| `root_optional_builtin` | error | 想用 `optional_overrides:` 關掉平台預設的閾值，這樣關不掉。要對所有租戶關閉，請在 `defaults:` 寫 `disable` |
| `root_disable_family_value` | error | `<key>` 寫了 `disable`，卻又給 `<key>_critical` 或 `<key>{…}` 值，兩者矛盾 |
| `root_dimensions_critical_base` | error | `dimensions:` 只能宣告 `<key>`，不能宣告 `<key>_critical` |
| `namespace_tenants_unread` | error | `namespace_tenants:` 有一列 exporter 不讀，該 namespace 不屬於任何租戶。namespace 名稱與租戶 ID 要合法，租戶要先在 conf.d 宣告 |
| `namespace_tenants_displaced` | warn | 與某個租戶同名的 namespace 給了別的租戶，前者因此沒有自己的 namespace。請在 `namespace_tenants:` 為它加一列 |
| `clusters_unread` | error | `clusters:` 有一項 exporter 不讀：不是合法的叢集 ID，或與前面重複。請寫該叢集的 `da_cluster` |
| `expected_exporter_cluster_undeclared` | error | `_expected_exporters` 的 `種類@叢集` 寫了 `clusters:` 沒列的叢集。請改正叢集名稱，或請平台把它加進 `clusters:`；`clusters:` 沒寫時不檢查 |
| `subtree_default_undeliverable` | error | 子目錄設了根目錄沒宣告的閾值，不會送出。請在根目錄的 `defaults:` 或 `optional_overrides:` 宣告；`<key>_critical` 則需要 `<key>` 在根目錄有值 |
| `subtree_default_reserved_key` | error | 子目錄的 `_defaults.yaml` 寫了 `_` 開頭的鍵，不會生效。請寫到租戶自己的檔 |

看到 `unregistered_finding_kind` 代表 `da-guard` 本身有錯，請回報。

**Routing 檢查（由 `generate-routes` 回報）**

`guard` 不會報這些，列在這裡供查詢名稱：

| Finding kind | 嚴重度 | 意義與修法 |
|---|---|---|
| `invalid_route_entry` | error | `routes` 有條目格式不對，不會產生路由 |
| `routing_value_not_string` | error | 比對的值被 YAML 讀成數字或布林值，請加引號 |
| `routing_group_by_invalid` | error | `group_by` 有空字串、重複的 label 或非字串，或把 `...` 和其他 label 混用 |
| `domain_policy_violation` | error | 通知目的地違反 domain policy |
| `critical_escalation_missing` | error | domain policy 要求 critical 告警要能升級，但沒有送到任何升級用的目的地 |
| `critical_escalation_leak` | warn | 有升級路徑，但部分 critical 告警會先被其他目的地收走 |
| `unknown_routing_profile` | error | `_routing_profile` 指定的 profile 不存在 |
| `domain_policy_unusable` | error | domain policy 格式不對，或寫在 `_domain_policy.yaml` 以外的檔 |
| `routing_profiles_unusable` | warn | `routing_profiles:` 格式不對，裡面的 profile 都不會套用 |
| `routing_defaults_routes_ignored` | error | `_routing_defaults` 不能放 `routes`；請寫在 profile 或租戶檔 |
| `routing_key_ignored` | error | 路由設定裡有不認得的鍵，通常是拼錯 |
| `routing_not_mapping` | error | 租戶的 `_routing` 格式不對，這個租戶不會有路由 |
| `severity_dedup_invalid` | error | `_severity_dedup` 的值讀不懂，或寫成了排程 |
| `routing_profile_invalid` | error | `_routing_profile` 必須是一個 profile 名稱 |
| `invalid_tenant_id` | error | 租戶 ID 只能用小寫英數與 `-`，1–63 個字元，首尾必須是英數 |
| `routing_defaults_not_mapping` | error | `_routing_defaults` 格式不對，這一層不會套用 |
| `routing_enforced_match_invalid` | error | `_routing_enforced` 的 `match` 必須是字串清單，否則不會產生這條路由 |
| `routing_enforced_match_migrated` | warn | `match` 用了只有遷移中的告警才有的 `da_migrated`，會漏掉其他告警 |
| `routing_enforced_match_alert_source` | warn | `match` 用 `alert_source` 是否為空來分辨租戶告警，但租戶告警現在帶有 `alert_source="tenant"` |
| `routing_in_unread_location` | error | 路由的鍵寫在不會被讀取的位置，例如 `defaults:` 或閾值 profile。共用設定請寫成 `_routing_profiles.yaml` 的 profile，再由租戶用 `_routing_profile` 指定；`_severity_dedup` 寫在租戶自己的檔 |
| `routing_enforced_below_root` | error | `_routing_enforced` 只能寫在根目錄 |
| `routing_defaults_null_below_root` | error | 子目錄的 `_routing_defaults` 不能把 `receiver` 或 `overrides` 寫成 null |
| `routing_profile_duplicate` | error | 兩個檔定義了同名的 routing profile |
| `domain_policy_out_of_scope` | error | 子目錄的 domain policy 指定了該子目錄以外的租戶，不會套用 |

**`served-values`**

| 參數 | 說明 | 預設值 |
|---|---|---|
| `--config-dir <path>` | `conf.d/` 根目錄 | （必填） |
| `--at <RFC3339>` | 以這個時間點判斷排程時段、`expires` 與靜默期限 | 現在 |
| `--tenant <id>` | 只列這個租戶，可重複 | 全部租戶 |
| `--schedules` | 另外列出每個閾值一整天（UTC）各時段的值 | 關 |
| `--schedules-only` | 只列各時段的值；不能與 `--schedules`、`--disable-effects` 併用 | 關 |
| `--disable-effects` | 另外標出每個 `disable` 是否真的改變了結果 | 關 |
| `--config-facts` | 只列與時間無關的設定（自訂告警、`_metadata`、路由等）；只能搭配 `--config-dir` 與 `--tenant` | 關 |

每個租戶最常用的欄位：

| 欄位 | 內容 |
|---|---|
| `values` | 送出的閾值，以及 `_` 開頭的設定被讀成什麼 |
| `severities` | 每個閾值的嚴重度 |
| `series` | 每個閾值在 `/metrics` 上的名稱與 label |
| `unserved` | 寫了或繼承了，但沒有送出的鍵 |
| `dropped` | label 不合法而被丟掉的鍵與原因 |
| `keys` | 每個鍵有沒有被 exporter 讀取；沒有時附原因 |
| `schedules` | 各時段的值（加了 `--schedules` 才有） |

**`effective`**

| 參數 | 說明 | 預設值 |
|---|---|---|
| `--config-dir <path>` | `conf.d/` 根目錄 | （必填） |
| `--tenant <id>` | 只列這個租戶，可重複 | 全部租戶 |
| `--overlay <rel-path>=<file>` | 假設 `<rel-path>` 的內容換成 `<file>`，用來在寫入前試算；不改動磁碟，一次只能給一個。這時輸出的 `config_hash` 是 `null` | 無 |

每個租戶最常用的欄位：

| 欄位 | 內容 |
|---|---|
| `effective_config` | 合併後的設定，值照原文 |
| `key_sources` | 每個鍵來自哪一層（`builtin`、`defaults`、`platform`、`profile`、`tenant`）與哪個檔 |
| `profile` | 套用的 profile 名稱 |
| `defaults_chain` | 依序套用的 `_defaults.yaml` |
| `not_served` | 上面有列、但 `/metrics` 不會照著送出的鍵，附 `reason` 與檔案 |
| `dead_entries` | 排程中被其他時段完全蓋住、永遠用不到的條目 |

⚠️ `not_served` 不包含已過期（`expires`）的設定。要確認某一刻實際送出的值，看 `served-values`。

`reason` 是封閉集合：

| 原因 | 意義 |
|---|---|
| `parse_failed` | 整個檔讀不了 |
| `root_defaults_unwrapped` | 根目錄 `_defaults.yaml` 沒有 `defaults:` |
| `root_default_refused` | 根目錄的預設值不是數字 |
| `root_defaults_reserved` | `_` 開頭的鍵寫在根目錄 `defaults:` |
| `root_null_undeclared` | 根目錄把這個鍵寫成 null |
| `undeliverable` | 子目錄設了根目錄沒宣告的鍵 |
| `value_rejected` | 子目錄的值格式不對，或寫了 `_` 開頭的鍵 |
| `value_unparsed` | 租戶的值讀不懂，改送平台預設值 |
| `value_unparsed_dropped` | 值讀不懂，也沒有預設值可用，不送出 |
| `window_invalid` | 排程的 `window` 不是有效的 UTC `HH:MM-HH:MM`，這個時段不會生效 |
| `spelling_duplicate` | 同一層把同一個閾值用兩種寫法各寫一次 |
| `unregistered` | 不認得的 `_` 開頭的鍵 |
| `unconsumed` | 沒有任何地方讀這個閾值，通常是拼錯或根目錄沒宣告 |
| `profile_not_filled` | profile 寫了根目錄只在 `optional_overrides:` 宣告的鍵；請寫在租戶自己的檔 |
| `base_disabled` | `<key>` 在某些時段被停用，所以 `<key>_critical` 或 `<key>{…}` 也跟著不送 |

`value_not_served` 只報其中五種：`value_unparsed`、`value_unparsed_dropped`、`window_invalid`、`value_rejected`、`spelling_duplicate`。

**`served-values` 與 `effective` 的結束碼**

| 代碼 | 說明 |
|---|---|
| 0 | 成功 |
| 2 | 參數錯誤，或整棵樹無法載入（例如同一個租戶在兩個檔宣告）；`served-values` 在 `/metrics` 會回 500 時也是 |
| 3 | 有檔案讀不了。JSON 照樣輸出，檔名列在 `parse_failed` 或 `unreadable` |

**確認 Pod 已載入這份設定**

`defaults-impact` 的 JSON 報告、`served-values` 與 `effective` 都有 `config_hash`，代表這次讀到的整棵樹。它與 exporter 指標 `da_config_info` 的 `config_hash` 相同時，表示 Pod 載入的就是這份設定。檔名、位置與內容任一不同，值就不同。加了 `--overlay` 時它是 `null`，不能拿來比對。

如果 `conf.d/` 的檔案用 CRLF 換行，經 `confd-split` 部署後值會不同，因為切片時會轉成 LF。

**範例**

```bash
# 每個租戶都必須有 mysql_connection_usage_percent
da-tools guard defaults-impact --config-dir conf.d/ --required-fields mysql_connection_usage_percent

# CI：只檢查變更的子目錄，輸出 JSON
da-tools guard defaults-impact --config-dir conf.d/ --scope db/ --format json --output guard-report.json

# 某個時間點，一個租戶實際拿到的值
da-tools guard served-values --config-dir conf.d/ --tenant <TENANT> --at 2026-07-01T03:00:00Z

# 寫入前先試算草稿的效果
da-tools guard effective --config-dir conf.d/ --tenant <TENANT> --overlay <TENANT>.yaml=draft.yaml
```

**內部子命令**

`da-guard` 還有一些只給平台工具呼叫的子命令，`da-tools guard` 不會轉發，格式也可能隨版本改變：

| 子命令 | 使用者 |
|---|---|
| `write` | 所有會修改 `conf.d/` 的工具；整批檢查通過才寫入 |
| `parse-tree` | 讀取 `conf.d/` 的工具 |
| `key-verdict` | `explain-keys`、`validate-config`、`generate-routes` |
| `key-refs` | `deprecate` |
| `threshold-values` | 比對閾值的檢查工具 |
| `compile-custom-alerts` | [`compile-custom-alerts`](#compile-custom-alerts) |

用法看 `da-guard <子命令> -h`，格式定義在 [`cmd/da-guard`](https://github.com/vencil/Dynamic-Alerting-Integrations/tree/main/components/threshold-exporter/app/cmd/da-guard) 的原始碼。

---

### Cutover — 影子監控 → 正式切換

#### validate

比對一個租戶搬移前後的告警：舊規則與 [`migrate`](#migrate) 產出的規則，在同一段時間內響的是不是同一批。用來判斷能不能切換。

```bash
da-tools validate --mapping <FILE> [options]
```

<!-- DATOOLS_ARGS_START -->

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--mapping <FILE>` | migrate 產出的對照檔 .migration/mapping/&lt;tenant&gt;.yaml | 必填 |
| `--prometheus <URL>` | 載入新規則的 Prometheus | `$PROMETHEUS_URL`，否則 `http://localhost:9090` |
| `--legacy-prometheus <URL>` | 載入舊規則的 Prometheus | 與 `--prometheus` 相同 |
| `-o, --output-dir <DIR>` | 輸出目錄 | `validation_output` |
| `--watch` | 持續比對，直到跑完 `--rounds` | — |
| `--interval <SEC>` | 每輪間隔幾秒，不能小於規則的評估間隔 | `60` |
| `--rounds <N>` | 最多比對幾輪 | `10` |
| `--auto-detect-convergence` | 連續一致的輪數夠了就停止，並寫出 cutover 要用的結果檔 | — |
| `--stability-window <N>` | 連續幾輪一致才算夠 | `5` |
| `--convergence-output <FILE>` | 上述結果檔的路徑 | 輸出目錄下的 `cutover-readiness.json` |

<!-- DATOOLS_ARGS_END -->

怎麼啟動比對、怎麼看懂不一致，見[影子比對與切換](shadow-monitoring-sop.md)。

- 不加 `--watch` 只比一次。
- 要產生 `cutover` 需要的 `cutover-readiness.json`，必須同時加 `--watch` 與 `--auto-detect-convergence`。
- 比對的是每一輪之間響過的告警，不是當下那一刻，所以 `--interval` 不能小於規則的評估間隔。
- `validation-report.csv` 只保留最近一輪的結果。

```bash
da-tools validate --mapping migration_output/.migration/mapping/shop.yaml
da-tools validate --mapping migration_output/.migration/mapping/shop.yaml --watch --interval 60 --rounds 1440 --auto-detect-convergence
```

| 代碼 | 說明 |
|---|---|
| `0` | 這一輪一致；加了 `--auto-detect-convergence` 時是已連續一致 |
| `1` | 有不一致，或有無法判斷的項目；加了 `--auto-detect-convergence` 時是跑完仍沒有連續一致 |
| `2` | 參數或對照檔有問題、Prometheus 查詢失敗、規則沒有載入，或加上租戶條件後選不到資料。`--watch` 遇到後兩種會直接停止；查詢失敗則繼續下一輪，以最後一輪為準 |

---

#### backtest

用 Prometheus 的歷史資料估計改閾值的影響：在過去一段時間裡，新舊閾值各有多少時間點會超標。

```bash
# 比對兩份 conf.d
da-tools backtest --config-dir <NEW_DIR> --baseline <OLD_DIR> [options]

# 只試一個值
da-tools backtest --tenant <ID> --metric <KEY> --old-value <V> --new-value <V> [options]
```

<!-- DATOOLS_ARGS_START -->

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--config-dir <DIR>` | 改動後的 conf.d，要搭配 `--baseline` | — |
| `--tenant <ID>` | 只試一個值時的租戶，要搭配 `--metric` | — |
| `--baseline <DIR>` | 改動前的 conf.d | — |
| `--metric <KEY>` | 閾值的鍵，搭配 `--tenant` | — |
| `--old-value <VALUE>` | 改動前的值，搭配 `--tenant` | — |
| `--new-value <VALUE>` | 改動後的值，搭配 `--tenant` | — |
| `--prometheus <URL>` | Prometheus 的位址 | `$PROMETHEUS_URL`，否則 `http://localhost:9090` |
| `--lookback <DURATION>` | 往回看多久，例如 7d、24h、30m | `7d` |
| `--skip-if-unavailable` | 連不上 Prometheus 時以 0 結束 | — |
| `-o, --output <FILE>` | 另外把 JSON 報告寫到檔案 | — |
| `--json` | 只印出 JSON | — |
| `--markdown-output <FILE>` | 另外把 Markdown 報告寫到檔案，適合貼到 PR | — |

<!-- DATOOLS_ARGS_END -->

- 比對兩份 conf.d 時，看的是每個租戶實際生效的值，所以改 `_defaults.yaml` 或 profile 也會算進去。
- 只試一個值時不讀 conf.d。`--old-value` 與 `--new-value` 至少給一個，寫法和 conf.d 相同，例如 `70` 或 `70:critical`。

要取得改動前的 conf.d，可以從上一個 commit 取出到另一個目錄：

```bash
mkdir base && git archive HEAD~1 conf.d | tar -x -C base
da-tools backtest --config-dir conf.d --baseline base/conf.d
```

**風險怎麼判定**

| 風險 | 情況 |
|---|---|
| `HIGH` | 原本不會超標、改了之後會；超標次數變化超過 50%；新啟用的閾值有超過 10% 的時間超標；或新值寫錯，告警會停掉 |
| `MEDIUM` | 超標次數變化超過 20%；停用閾值；或新啟用的閾值有超標，但不超過 10% |
| `LOW` | 其他，包括新舊都不會超標 |
| `UNKNOWN` | 沒有估計，報告會寫原因 |

以下情況不會估計，也不影響結束碼：

- 這段時間沒有資料。
- 沒有平台告警使用這個閾值。
- 閾值帶有 `{...}` 條件，或同一條告警還有帶條件的閾值。
- 自訂告警（`_custom_alerts`）。只會列出哪些租戶有變更。

**看結果時要注意**

- 估計的是「超標的時間點」，不是告警次數。告警的 `for`、維護時段與其他條件都沒有算進去。
- Prometheus 裡有同一個租戶在多個叢集的資料時，每個叢集分開估計，整體取最糟的那個。
- 出現 `series at the same time that differ only in` 時，通常是查到沒有去重的 HA Prometheus。請改查會去重的端點，例如 Thanos Query。
- 結束碼是 `2` 時不要讀 `-o` 與 `--markdown-output` 的檔案，裡面可能是上一次的結果。

| 代碼 | 說明 |
|---|---|
| `0` | 完成，沒有 `HIGH` |
| `1` | 至少一項是 `HIGH`，合併前請先確認 |
| `2` | 參數有問題、[conf.d 讀不了](#confd-裡有讀不了的檔)、寫不進輸出檔、連不上 Prometheus，或有任何一項查詢失敗 |

`--skip-if-unavailable` 只把「連不上 Prometheus」改成 `0`，其他錯誤不變。

---

#### cutover

比對一致後切換一個租戶：把 `_routing_migrated: active` 寫進租戶的設定檔，讓搬過來的告警開始通知。

```bash
da-tools cutover --readiness-json <FILE> --tenant <ID> --config-dir <DIR> [options]
```

<!-- DATOOLS_ARGS_START -->

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--readiness-json <FILE>` | validate 產出的 `cutover-readiness.json` | 必填 |
| `--tenant <ID>` | 要切換的租戶 | 必填 |
| `--config-dir <DIR>` | conf.d 的根目錄，會寫入租戶的檔案 | 必填 |
| `--prometheus <URL>` | Prometheus 的位址 | `$PROMETHEUS_URL`，否則 `http://localhost:9090` |
| `--namespace <NS>` | 比對 Job 與 Alertmanager 所在的 namespace | `monitoring` |
| `--dry-run` | 只印出會執行的指令與會寫入的檔案 | — |
| `--force` | 還沒一致也照樣切換 | — |
| `--json-output` | 另外印出 JSON 報告 | — |

<!-- DATOOLS_ARGS_END -->

依序做這些事：

1. 確認 `--readiness-json` 屬於這個租戶，而且已經一致。
2. 刪除名為 `shadow-monitor` 的比對 Job。沒有就略過。
3. 把 `_routing_migrated: active` 寫進宣告這個租戶的檔案。
4. 印出接下來要由你做的事與指令。
5. 確認 Prometheus 查得到這個租戶的閾值。

⚠️ 它**不會**套用路由，也不會移除舊規則。順序與回退方式見[影子比對與切換](shadow-monitoring-sop.md#4-切換)。

- `--config-dir` 要給 conf.d 的根目錄，不是子目錄。
- 找不到租戶的檔案、有兩個檔案宣告同一個租戶，或設定檔不能改時，什麼都不會做。
- 執行到一半失敗時，報告會列出已經完成的步驟。

```bash
da-tools cutover --readiness-json cutover-readiness.json --tenant shop --config-dir conf.d --dry-run
da-tools cutover --readiness-json cutover-readiness.json --tenant shop --config-dir conf.d
```

| 代碼 | 說明 |
|---|---|
| `0` | 完成 |
| `1` | 還沒一致、叢集拒絕了某個步驟，或查不到這個租戶的閾值 |
| `2` | 參數或輸入檔有問題、[conf.d 讀不了](#confd-裡有讀不了的檔)或不能寫，或連不上叢集或 Prometheus |

---

#### shadow-verify

檢查影子比對的三個階段：開始前、進行中、切換前。

```bash
da-tools shadow-verify <phase> [options]
```

<!-- DATOOLS_ARGS_START -->

**參數**

| 參數 | 說明 |
|------|------|
| `{preflight\|runtime\|convergence\|all}` | 要檢查的階段 |

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--mapping <FILE>` | migrate 產出的對照檔 .migration/mapping/&lt;tenant&gt;.yaml | — |
| `--report-csv <FILE>` | validate 產出的 `validation-report.csv` | — |
| `--readiness-json <FILE>` | validate 產出的 `cutover-readiness.json` | — |
| `--prometheus <URL>` | Prometheus 的位址 | `$PROMETHEUS_URL`，否則 `http://localhost:9090` |
| `--alertmanager <URL>` | Alertmanager 的位址 | `http://localhost:9093` |
| `--json` | 輸出 JSON | — |

<!-- DATOOLS_ARGS_END -->

| 階段 | 檢查什麼 | 需要的檔案 |
|---|---|---|
| `preflight` | 搬過來的規則已經載入，而且不會通知任何人 | `--mapping` |
| `runtime` | 有沒有不一致或無法判斷的告警、是否涵蓋所有租戶 | `--report-csv` |
| `convergence` | 能不能切換，以及最近一輪有沒有不一致 | `--report-csv`、`--readiness-json` |
| `all` | 以上全部 | 以上全部 |

⚠️ 沒給檔案的項目會**略過**，整體仍可能是 PASS。看結果時請確認沒有被略過的項目。

```bash
da-tools shadow-verify preflight --mapping migration_output/.migration/mapping/shop.yaml
da-tools shadow-verify runtime --report-csv validation_output/validation-report.csv
da-tools shadow-verify convergence --report-csv validation_output/validation-report.csv --readiness-json validation_output/cutover-readiness.json
```

| 代碼 | 說明 |
|---|---|
| `0` | 沒有失敗的項目 |
| `1` | 至少一項失敗 |
| `2` | 參數或檔案有問題、Prometheus 查詢失敗，或讀不到你指定的 `--alertmanager` |

---

#### verify-shared-rules

比對 [`onboard --share-rules`](#onboard) 產出的共用規則與原本各租戶的規則，確認告警結果相同（[ADR-112](adr/112-existing-alert-rules-are-compiled-into-one-shared-set-keyed-by-namespace.md)）。只向 Prometheus 查各租戶現有的序列，比對在本機用 `promtool` 進行，不修改任何檔案。共用規則載入後，改用 `--running` 比對[兩邊實際的表現](#並行期間的比對)。

```bash
da-tools verify-shared-rules --rule-files <PATH>... --onboard-dir <DIR> [--prometheus <URL> | --series <FILE>] [options]
```

<!-- DATOOLS_ARGS_START -->

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--rule-files <PATH>...` | 原本的告警規則檔或目錄，與 onboard 讀的相同，可給多個 | 必填 |
| `--exclude <GLOB>` | 略過符合的規則檔，可重複給，與 onboard 的 `--exclude` 相同 | — |
| `--keep <FILE>` | 留在原規則、不共用的告警清單（YAML），每項有 namespace 與 alert，可加 severity；namespace 寫 \* 代表全部 | — |
| `--onboard-dir <DIR>` | onboard `--share-rules` 的輸出目錄（它的 `-o`） | 必填 |
| `--series <FILE>` | 改從檔案讀各租戶的序列，不連 Prometheus：Prometheus 即時查詢的回應，或標籤清單（JSON） | — |
| `--prometheus <URL>` | 從哪個 Prometheus 讀各租戶現有的序列 | `$PROMETHEUS_URL`，否則 `http://localhost:9090` |
| `--config-dir <DIR>` | 已併入閾值的 conf.d 目錄，namespace 與租戶不同名就要給 | onboard 寫的草稿 |
| `--running <DURATION>` | 共用規則已與原本的規則一起載入時，改為比對兩者在 Prometheus 裡最近這段時間的表現，例如 7d | — |
| `--json` | Output as JSON (for CI integration) | — |

<!-- DATOOLS_ARGS_END -->

`PATH` 上要有 `promtool`；da-tools 映像已內含。

每條要換成共用規則的原規則會得到一個結果。沒換掉的只計入 `kept`，不比對：

| 結果 | 意思 |
|---|---|
| `proved` | 用清單裡真實的標籤測到會響，也測到有資料時不響，過程中每分鐘新舊都一致 |
| `assumed` | 同上，但清單缺某些序列，用假設的標籤補上。切換前加 `--json`，確認每條規則的 `assumed_series` 符合實際；文字輸出只列標籤名，不列值 |
| `unproved` | 測不出來，會附原因。用 [`onboard --keep`](#onboard) 讓這條規則留在舊的 |
| `different` | 新舊不一致，先修正 |

本來就會變的行為與切換前要知道的風險另外列出。

- **輸入要和產生時相同**：工具會用同一份原規則與同一份 `--keep` 重新產生一次，`shared-rules.yaml` 與 `shared-rules.csv` 有任何差別都算不一致。改過原規則或升級過 da-tools，就先重跑 `onboard --share-rules`。
- **連不到 Prometheus 或它要登入**：先把即時查詢的回應存成檔案，再用 `--series` 讀（範例在下面）。要查每個租戶的全部序列，不要只查規則讀得到的；共用規則多讀了什麼，要靠其他序列才看得出來。不要用 `/api/v1/series`，它會列出已經消失的 pod。
- **在平常的時候跑**：只讀得到當下有的序列。服務停著時缺少的序列會改用假設的標籤，結果可能從 `proved` 變成 `assumed`，也可能看不出共用規則多讀了資料。某個 namespace 一筆序列都沒有時，報告會點名。
- **查執行規則的那個 Prometheus**：Thanos 這類合併多份資料的查詢端，要先去除重複。同一個 pod 出現兩次，會讓按數量判斷的規則誤列為 `proved`。回應註明資料不完整時，工具會拒絕比對。
- **測得到的以清單為限**：例如每組只有一筆序列時，`max` 與 `sum` 的結果相同，資料分不出來。一個條件符合超過 40 筆序列時只取 40 筆，會另外列出。回看好幾天的規則可能太大而跑不動，列為 `unproved`。
- **租戶很多時**：時間大致隨要比對的規則條數成長，4 核的機器上 1,000 個租戶、每個租戶 18 條約需一小時，記憶體最多用到約 4 GB。核心越多跑得越快，記憶體也用得越多，因為同時跑的 `promtool` 變多。進度印在 stderr。想先抽查，可以只拿幾個租戶的規則檔另外跑一次 `onboard --share-rules` 再比對。
- **conf.d 停用的告警**：用 `--config-dir` 時，某個租戶把閾值設成 `disable` 的規則列為 `unproved` 並註明，不算不一致。

```bash
da-tools verify-shared-rules --rule-files rules.yaml --onboard-dir shared_output --prometheus http://prometheus:9090

# 先存檔再比對
curl -sG http://prometheus:9090/api/v1/query --data-urlencode 'query={namespace=~"shop-.*"}' > series.json
da-tools verify-shared-rules --rule-files rules.yaml --onboard-dir shared_output --series series.json
```

##### 並行期間的比對

共用規則和原本的規則在同一座 Prometheus 並行幾天後，執行一次：

```bash
da-tools verify-shared-rules --rule-files rules.yaml --onboard-dir shared_output \
  --config-dir conf.d/ --prometheus http://prometheus:9090 --running 7d
```

先查部署：兩邊的規則都已載入、內容與檔案相同、沒有評估錯誤，每個租戶的閾值都在。再查這段時間：在告警響過的時段，把兩邊的運算式在相同的時刻重算，逐租戶比對；共用規則的條件成立時，也要真的有告警。

| 結果 | 意思 |
|---|---|
| `same` | 這段時間響過，兩邊相同 |
| `quiet` | 兩邊都沒有響過。規則已載入、有在評估、閾值正確，但是否等價要看離線比對的結果 |
| `not_compared` | 沒有比對，會附原因，例如 conf.d 停用、租戶已經切換、原本的規則自己評估失敗，或原本的告警沒說是哪個 namespace，而它響的時候共用規則沒有任何租戶響 |
| `different` | 沒載入、現在沒有在評估、缺閾值，或兩邊不一致，先修正 |

- **看 `To know before switching`**：共用規則只漏響一兩次、兩邊的條件成立卻都沒有響、租戶清單有一段時間沒有記錄，都列在這裡。這些不算失敗，切換前逐項看過。
- **看實際比對了多久**：只算目前這一版共用規則確實在跑的時間。改過某條規則的內容，那條就從載入新檔重新算起；新加入的 namespace 從自己加入時算起，不影響其他租戶；namespace 換了租戶，就從換過去之後算起；`Time compared` 是其中最短的一條。時間不夠不算失敗，由你決定要不要再等。
- **`--config-dir` 給正式的 conf.d**：用來核對 Prometheus 裡的閾值，也用來認出已經寫了 `_routing_migrated: active` 的租戶。這些租戶不再要求原本的規則還在，但共用規則必須有在替它們評估，否則就是 `different`。所以還有其他租戶要切換時，原本的規則檔要留著。原本的規則還載入著就照樣比對，並提醒兩邊都會通知。
- **調過閾值的期間不比對**：原本的規則不會跟著變。
- **修正後縮短期間再執行**：目前這一版共用規則開始跑之後，期間內只要曾經評估失敗，結束碼就是 1，現在恢復了也一樣；給修正之後的時間，例如 `--running 1h`。這要靠 Prometheus 抓取自己的指標；沒有抓取時查不到過去的失敗，會列在 `To know before switching`，不影響結束碼。
- **Prometheus Operator 設了 `enforcedNamespaceLabel` 時**：它會把每條規則限制在 `PrometheusRule` 所在的 namespace，共用規則因此失效。把共用規則的物件列進 `excludedFromEnforcement`；`onboard` 與這裡的 `--rule-files` 都改讀 Prometheus 實際載入的規則檔（名稱以 `-rulefiles-` 加數字結尾的 ConfigMap），不要讀 `PrometheusRule`。
- **兩座 Prometheus 互為備援時各執行一次**：`--prometheus` 直接指向每一座，不要指向合併後的查詢端。
- **保留時間要夠長**：給的期間比 Prometheus 保留的資料長時，只比對得到有資料的部分。
- **告警很多時**：時間隨告警響過的時段與原規則條數成長，每條原規則各查一次，最多同時 8 個查詢。

| 代碼 | 說明 |
|---|---|
| `0` | 沒有不一致。仍可能有 `assumed`、`unproved` 或 `not_compared`，請看結果 |
| `1` | 有不一致，或共用規則評估失敗 |
| `2` | 參數或檔案有問題，或無法比對，例如沒有 `promtool`、Prometheus 沒有回應 |

---

### Operate — 日常健康檢查、噪音治理、容量預測

#### check-alert

查某個租戶的某條告警現在是 `firing`、`pending` 還是 `inactive`。適合接上自己的 Prometheus 之後驗證告警有沒有觸發。

```bash
da-tools check-alert <alert_name> <tenant> [options]
```

<!-- DATOOLS_ARGS_START -->

**參數**

| 參數 | 說明 |
|------|------|
| `<alert_name>` | 告警名稱，例如 MariaDBHighConnections |
| `<tenant>` | 租戶 ID |

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--prometheus <URL>` | Prometheus Query API URL | `$PROMETHEUS_URL`，否則 `http://localhost:9090` |
| `--json` | 輸出 JSON。本來就只輸出 JSON，這個旗標只為相容而保留 | 一律開啟 |

<!-- DATOOLS_ARGS_END -->

**輸出**

```json
{
  "alert": "MariaDBHighConnections",
  "tenant": "db-a",
  "state": "firing",
  "details": [{"state": "firing", "activeAt": "2026-03-12T10:30:00Z"}]
}
```

**範例**

```bash
da-tools check-alert MariaDBHighConnections db-a
```

**結束碼**

| 代碼 | 說明 |
|------|------|
| `0` | 查到狀態，不論是哪一種 |
| `2` | 參數錯誤，或 Prometheus 連不上、回應格式不對；原因在 stderr，stdout 是空的 |

---

#### diagnose

快速檢查一個租戶：MariaDB 的 Pod 是否在執行、exporter 是否回報正常、目前是不是維護或靜音模式。加上 `--config-dir`，還會列出租戶綁的 profile 與每個值來自哪一層。

```bash
da-tools diagnose <tenant> [options]
```

<!-- DATOOLS_ARGS_START -->

**參數**

| 參數 | 說明 |
|------|------|
| `<tenant>` | 租戶 ID |

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--prometheus <URL>` | Prometheus Query API URL | `$PROMETHEUS_URL`，否則 `http://localhost:9090` |
| `--config-dir <PATH>` | 租戶配置目錄。給了才會列出租戶綁的 profile 與每個值的來源 | — |
| `--show-inheritance` | 只印每個值的來源，不做健康檢查（需要 `--config-dir`） | — |
| `--cluster <DA_CLUSTER>` | 目前的 kubectl context 是哪個叢集（`da_cluster` 的值）。租戶跨多個叢集時，給了它才檢查 Pod；值必須是該租戶用到的叢集 | — |
| `--json` | 輸出 JSON。本來就只輸出 JSON，這個旗標只為相容而保留 | 一律開啟 |

<!-- DATOOLS_ARGS_END -->

**哪些租戶會做 Pod 與 exporter 檢查**

這兩項是為 MariaDB 寫的，只有在租戶的 `_expected_exporters` 宣告了 `mariadb` 時才做。其他租戶的 `status` 是 `unchecked`，略過的項目與原因列在 `skipped`。

| 檢查 | 看什麼 | 需要什麼 |
|------|--------|----------|
| Pod | 租戶的 exporter 所在 namespace 裡，`app=mariadb` 的 Pod 是否都在執行 | `kubectl` 與叢集存取權；da-tools 映像不含 `kubectl` |
| exporter | `tenant-exporters` 這個 job 的 `mysql_up` 是不是 1，逐叢集判定 | Prometheus |

**租戶跨多個叢集時**

Pod 檢查只看得到目前 kubectl context 的那個叢集，所以要用 `--cluster` 告訴工具那是哪一個；沒給就略過 Pod 檢查，並在 `pod_check` 說明。exporter 檢查不受影響，每個叢集的結果列在 `exporter_clusters`。

**輸出**

沒有問題時：

```json
{"status": "healthy", "tenant": "db-a"}
```

有問題時，`issues` 列出原因，`recent_logs` 是最近的錯誤 log：

```json
{"status": "error", "tenant": "db-a", "issues": ["Exporter absent in edge-a"], "recent_logs": [], "exporter_clusters": [{"cluster": "edge-a", "declared": true, "state": "absent"}, {"cluster": "edge-b", "declared": true, "state": "up"}]}
```

其他欄位只在用得到時出現：

| 欄位 | 什麼時候有 |
|------|------------|
| `operational_mode` | 租戶在維護或靜音模式；查不到時是 `unknown` |
| `profile`、`inheritance_chain` | 給了 `--config-dir`；`profile` 要租戶有設才出現 |
| `skipped` | 略過了 Pod 與 exporter 檢查 |
| `pod_namespaces` | Pod 不是只在與租戶同名的 namespace 裡找 |
| `recent_logs_error` | 讀 log 逾時 |

**每個值的來源**：`inheritance_chain` 的 `resolved` 是 exporter 實際送出的值，`chain` 是每個值寫在哪一層。兩者不同時，以 `resolved` 為準。

**範例**

```bash
# 健康檢查，順便看設定來源
da-tools diagnose db-a --config-dir ./conf.d

# 只看設定來源
da-tools diagnose db-a --config-dir ./conf.d --show-inheritance

# 租戶跨多個叢集，目前的 kubectl context 是 edge-b
da-tools diagnose db-a --cluster edge-b
```

**結束碼**

| 代碼 | 說明 |
|------|------|
| `0` | `status` 是 `healthy` 或 `unchecked` |
| `1` | `status` 是 `error`：Pod 不在或沒在執行、exporter 回報異常，或宣告的叢集沒有 exporter |
| `2` | 沒辦法檢查完：參數錯誤、Prometheus 查詢失敗、缺少 `kubectl` 或它沒有回應、`--cluster` 不是該租戶的叢集、`--config-dir` 讀不了或裡面沒有這個租戶（見[共用的拒絕](#confd-裡有讀不了的檔)） |

Prometheus 查詢失敗時 stdout 仍有一份 `status: error` 的 JSON；其他結束碼 `2` 的 stdout 是空的，原因在 stderr。

---

#### batch-diagnose

對所有租戶做一次 [`diagnose`](#diagnose)，產出一份報告。適合遷移完成後的定期健檢。

```bash
da-tools batch-diagnose [options]
```

<!-- DATOOLS_ARGS_START -->

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--tenants <LIST>` | 只檢查這些租戶，以逗號分隔；每個都必須在 ConfigMap 裡 | 全部租戶 |
| `--prometheus <URL>` | Prometheus Query API URL | `$PROMETHEUS_URL`，否則 `http://localhost:9090` |
| `--workers <N>` | 同時檢查幾個租戶 | `5` |
| `--timeout <SEC>` | 每個租戶最多檢查幾秒，可帶小數；逾時的租戶記為 error | `60` |
| `--namespace <NS>` | threshold-exporter 所在的 namespace | `monitoring` |
| `--deployment <NAME>` | threshold-exporter 的 Deployment 名稱；讀的是它掛載的 ConfigMap | `threshold-exporter` |
| `-o, --output <FILE>` | 另外把 JSON 報告寫到這個檔；螢幕照樣印報告，不接受 `-` | — |
| `--dry-run` | 只列出會檢查哪些租戶，不檢查 | — |
| `--json` | 只印 JSON，不印文字報告 | — |

<!-- DATOOLS_ARGS_END -->

**租戶從哪裡來**：讀 threshold-exporter 的 Deployment 目前掛載的 ConfigMap，所以報告反映叢集裡的設定，不是你手上的檔案。執行者需要能 `get` 這個 Deployment 與它掛載的 ConfigMap。剛改完 ConfigMap 時，exporter 可能要約一分鐘才載入。

**輸出**：每個租戶的檢查結果，加上摘要。`unchecked` 的租戶另外計數，不影響 `health_score`；全部租戶都是 `unchecked` 時，`health_score` 是 `null`。

**範例**

```bash
# 先看會檢查哪些租戶
da-tools batch-diagnose --dry-run

# 只檢查三個租戶，另存一份 JSON
da-tools batch-diagnose --tenants db-a,db-b,db-c --output report.json
```

**結束碼**

| 代碼 | 說明 |
|------|------|
| `0` | 所有租戶都是 `healthy` 或 `unchecked`；`--dry-run` 也是 |
| `1` | 至少一個租戶有問題 |
| `2` | 沒辦法檢查完：參數錯誤、讀不到 ConfigMap 或裡面的設定無法載入、`--tenants` 有不存在的租戶、Prometheus 查詢失敗、缺少 `kubectl`、有租戶逾時，或報告檔寫不進去。同時有租戶出問題時，仍以 `2` 為準 |

租戶跨多個叢集時，這個命令不做 Pod 檢查；要查就對那個租戶單獨跑 `diagnose --cluster`。

---

#### alert-quality

從 Prometheus 的告警紀錄找出品質不好的告警：太吵、太久沒響，或響了很快又恢復。每條告警評為 GOOD、WARN 或 BAD，再換算成租戶分數。

```bash
da-tools alert-quality [options]
```

<!-- DATOOLS_ARGS_START -->

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--prometheus <URL>` | Prometheus Query API URL | `$PROMETHEUS_URL`，否則 `http://localhost:9090` |
| `--period <DURATION>` | 往回看多久的告警紀錄 | `30d` |
| `--tenant <TENANT>` | 只看這個租戶 | — |
| `--json` | 輸出 JSON | — |
| `--markdown` | 輸出 Markdown | — |
| `--ci` | CI 模式：有 BAD 告警，或分數低於 `--min-score`，就以結束碼 1 結束 | — |
| `--min-score <SCORE>` | `--ci` 接受的最低分數 | `0` |

<!-- DATOOLS_ARGS_END -->

**怎麼評分**

| 指標 | WARN | BAD |
|------|------|-----|
| 觸發次數（換算成 30 天） | 10 次以上 | 20 次以上 |
| 距離上次觸發 | 14 天以上 | — |
| 平均多久恢復 | 超過 24 小時 | 不到 5 分鐘 |

任一項 BAD，或兩項以上 WARN，這條告警就是 BAD。租戶分數是所有告警的平均：GOOD 100 分、WARN 50 分、BAD 0 分。

**範例**

```bash
# 單一租戶，輸出 Markdown
da-tools alert-quality --prometheus http://prometheus:9090 --tenant db-a --markdown

# CI：有 BAD 告警或低於 60 分就失敗
da-tools alert-quality --prometheus http://prometheus:9090 --ci --min-score 60
```

**結束碼**

| 代碼 | 說明 |
|------|------|
| `0` | 報告已產生；有 `--ci` 時代表達標 |
| `1` | 有 `--ci`，且有 BAD 告警或分數低於 `--min-score` |
| `2` | 參數錯誤或 Prometheus 查詢失敗；不印報告，原因在 stderr |

---

#### alert-correlate

把時間相近的告警歸成一群，算出彼此的關聯分數，並推測哪一條是根因。可以查線上的告警，也可以分析存下來的 JSON 檔。

```bash
da-tools alert-correlate [options]
```

<!-- DATOOLS_ARGS_START -->

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--prometheus <URL>` | Prometheus Query API URL | `$PROMETHEUS_URL`，否則 `http://localhost:9090` |
| `-i, --input <FILE>` | 改從 JSON 檔讀告警，不查線上：告警陣列，或存下來的 Prometheus `/api/v1/alerts` 回應 | — |
| `--window <DURATION>` | 多近的告警算同一群，例如 5m；要帶單位 | `5m` |
| `--lookback <DURATION>` | 只看這段時間內開始的告警；用 `--input` 時不套用 | `24h` |
| `--alertmanager <URL>` | Alertmanager URL。沒給時，`--prometheus` 的埠是 9090 就試同主機的 9093，否則改讀 Prometheus 的告警 | — |
| `--min-score <SCORE>` | 關聯分數低於這個值就不列為相關 | `0.3` |
| `--json` | 輸出 JSON | — |
| `--markdown` | 輸出 Markdown | — |
| `--ci` | CI 模式：有含 critical 告警的群組就以結束碼 1 結束 | — |

<!-- DATOOLS_ARGS_END -->

**怎麼算關聯分數**：時間重疊占 40%、namespace 相同占 30%、告警名稱前綴相同占 20%、嚴重度相同占 10%。

**範例**

```bash
# 分析目前的告警
da-tools alert-correlate --prometheus http://prometheus:9090

# 分析存下來的檔案，15 分鐘內算同一群
da-tools alert-correlate --input alerts.json --window 15m
```

**結束碼**

| 代碼 | 說明 |
|------|------|
| `0` | 分析完成；有 `--ci` 時代表沒有含 critical 告警的群組 |
| `1` | 有 `--ci`，且某個群組含 critical 告警。一個群組至少有兩條告警，單獨一條 critical 不算 |
| `2` | 參數錯誤、讀不到 Prometheus 或指定的 `--alertmanager`，或 `--input` 的檔案讀不了 |

---

#### cardinality-forecast

用過去的成長趨勢，預測每個租戶的時序數量什麼時候會碰到上限。

```bash
da-tools cardinality-forecast [options]
```

<!-- DATOOLS_ARGS_START -->

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--prometheus <URL>` | Prometheus Query API URL | `$PROMETHEUS_URL`，否則 `http://localhost:9090` |
| `--lookback <DURATION>` | 往回看多久來估成長趨勢，例如 4h、30d；要帶單位 | `30d` |
| `--limit <N>` | 每個租戶的時序數上限 | `500` |
| `--warn-days <N>` | 預測在幾天內觸頂就算 critical | `7` |
| `--tenant <TENANT>` | 只看這個租戶 | — |
| `--json` | 輸出 JSON | — |
| `--markdown` | 輸出 Markdown | — |
| `--ci` | CI 模式：有 critical 風險就以結束碼 1 結束 | — |

<!-- DATOOLS_ARGS_END -->

**風險等級**

| 等級 | 條件 |
|------|------|
| `critical` | 已達上限，或預測在 `--warn-days` 天內觸頂 |
| `warning` | 預測在 `--warn-days` 的三倍天數內觸頂，或已達上限的 80% |
| `safe` | 其他情況 |

**範例**

```bash
# 自訂上限與預警天數
da-tools cardinality-forecast --prometheus http://prometheus:9090 --limit 1000 --warn-days 14

# CI：有 critical 風險就失敗
da-tools cardinality-forecast --prometheus http://prometheus:9090 --ci
```

**結束碼**

| 代碼 | 說明 |
|------|------|
| `0` | 報告已產生；有 `--ci` 時代表沒有 critical 風險 |
| `1` | 有 `--ci`，且有 critical 風險 |
| `2` | 參數錯誤、Prometheus 查詢失敗，或沒有任何基數資料；原因在 stderr |

### Tune — 觀測 baseline、推薦閾值、改 conf.d

#### baseline

觀測一個租戶一段時間，印出 p50、p90、p95、p99 等統計，並建議閾值。適合新的 MariaDB 剛接進來、還沒有歷史資料的時候；已經有幾天資料時改用 [`threshold-recommend`](#threshold-recommend)。

```bash
da-tools baseline --tenant <name> [options]
```

<!-- DATOOLS_ARGS_START -->

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--tenant <NAME>` | 租戶 ID | 必填 |
| `--prometheus <URL>` | Prometheus Query API URL | `$PROMETHEUS_URL`，否則 `http://localhost:9090` |
| `--duration <SECONDS>` | 觀測多久，正整數秒；不得小於 `--interval` | `600` |
| `--interval <SECONDS>` | 每隔幾秒採樣一次，正整數 | `15` |
| `--metrics <LIST>` | 只觀測這些指標，逗號分隔 | 全部 |
| `-o, --output-dir <DIR>` | CSV 寫到哪個目錄，不存在會建立 | `baseline_output` |
| `--dry-run` | 只列出要觀測的指標與查詢，不採樣 | — |

<!-- DATOOLS_ARGS_END -->

**觀測哪些指標**

| 指標 | 單位 | 怎麼用 |
|------|------|--------|
| `connections` | 佔 `max_connections` 的 %，取最滿的 instance | 對照 `mysql_connection_usage_percent` 的平台預設 |
| `cpu` | 佔 limit 的 %，取最高的容器 | 對照 `container_cpu` 的平台預設 |
| `memory` | 佔 limit 的 %，取最高的容器 | 對照 `container_memory` 的平台預設 |
| `slow_queries` | 每秒次數，取最高的叢集 | 建議 `mysql_slow_queries_rate` 的值 |
| `disk_io` | KiB/s | 只供參考，沒有對應的告警 |

- 前三項不會算出新的閾值，只告訴你平台預設合不合用。p99 已經到達預設值時，該做的是加大資源上限，輸出會寫要加大幾倍。
- `cpu`、`memory`、`disk_io` 查的是**租戶的 namespace**，開始前先向 Prometheus 問 threshold-exporter 送出的對照（`namespace_tenants:`）。查不到時假設與租戶 ID 同名，並印出提醒；同名的 namespace 已宣告給別的租戶時，不觀測這三項。
- `cpu` 與 `memory` 需要 kube-state-metrics；沒設 limit 的容器量不到。

**輸出**：摘要印在 stdout，`--output-dir` 裡另有兩個 CSV：`baseline-<tenant>-timeseries.csv` 是每次採樣的值，`baseline-<tenant>-summary.csv` 是每個指標的統計與建議。有採樣失敗或值不是數字的，寫在 `note` 欄。

**範例**

```bash
# 觀測 30 分鐘，每 30 秒採樣一次
da-tools baseline --tenant db-a --duration 1800 --interval 30 -o baseline_out
```

**結束碼**

| 代碼 | 說明 |
|------|------|
| `0` | 每次採樣都查到了 |
| `2` | 參數錯誤、輸出目錄寫不進去，或有採樣查詢失敗。查詢失敗時摘要與 CSV 照樣產出，只是資料不完整 |

---

#### patch-config

改本機 conf.d 裡一個租戶的一個 key，不必手改 YAML。它不連叢集：改完照平常的流程審查、提交、部署。

```bash
da-tools patch-config --config-dir <conf.d> <tenant> <metric_key> <value> [--diff] [--json]
```

<!-- DATOOLS_ARGS_START -->

**參數**

| 參數 | 說明 |
|------|------|
| `<tenant>` | 租戶 ID |
| `<metric_key>` | 要改的 key，例如 `mysql_connection_usage_percent` |
| `<value>` | 新的值；`default` 刪掉租戶自己寫的值，`disable` 停用這個告警 |

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--config-dir <DIR>` | conf.d 根目錄，含子目錄 | 必填 |
| `--diff` | 只預覽會改哪個檔、寫入什麼，不寫檔 | — |
| `--json` | stdout 只印一份 JSON，其他訊息走 stderr | — |

<!-- DATOOLS_ARGS_END -->

**會改哪個檔**

- 改的是宣告了這個租戶的那個檔，在子目錄裡也找得到。
- 沒有檔宣告這個租戶時，會在根目錄新建 `<tenant>.yaml`。值是 `default` 時則什麼都不做。
- 只改指定的值，註解與其他值照原樣保留，縮排與空行可能重排。

**什麼時候會拒絕**：兩個檔宣告同一個租戶、有檔案讀不了、`--config-dir` 是空的，或改完之後設定無法載入。拒絕時什麼都不寫。

**輸出**：`--json` 的 `changed` 表示會不會改動、`written` 表示有沒有寫檔，`affected_alerts` 是用到這個 key 的告警。`--diff` 不會顯示目前生效的值；要看請用 [`diagnose --config-dir`](#diagnose)。

**範例**

```bash
# 先預覽，再寫入
da-tools patch-config --config-dir conf.d --diff db-a mysql_connection_usage_percent 90
da-tools patch-config --config-dir conf.d db-a mysql_connection_usage_percent 90
git diff conf.d/
```

**結束碼**

| 代碼 | 說明 |
|------|------|
| `0` | 已寫入、本來就是這個值，或只是預覽 |
| `2` | 參數錯誤或被拒絕，沒有寫入。訊息說寫到一半停下時例外，請先看 `git diff` |

---

#### threshold-recommend

依 Prometheus 的歷史資料，為租戶自己寫的每個閾值提出建議值。它不改任何檔案；只想看偏離最多的，用 [`threshold-govern`](#threshold-govern)。

```bash
da-tools threshold-recommend --config-dir <conf.d> [options]
```

<!-- DATOOLS_ARGS_START -->

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--config-dir <DIR>` | conf.d 根目錄。除了 `--generate-observed-map` 都要給 | — |
| `--generate-observed-map` | 平台維護者用：改了 rule pack 之後，重新產生 key 與觀測指標的對照表 | — |
| `--prometheus <URL>` | Prometheus Query API URL | `$PROMETHEUS_URL`，否則 `http://localhost:9090` |
| `--tenant <NAME>` | 只分析這個租戶 | 全部 |
| `--lookback <DURATION>` | 回溯期間。下界 key（告警條件是 `<`）建議用 14d | `7d` |
| `--min-samples <N>` | 信心等級 MEDIUM 與 HIGH 至少要有的樣本數，不得小於 100 | `100` |
| `--dry-run` | 只列出要分析的 key，不查 Prometheus；加 `--json` 可看到查詢語句 | — |
| `--json` | 輸出 JSON | — |
| `--markdown` | 輸出 Markdown 表格 | — |
| `--export-patch` | 輸出可以併進租戶檔的 YAML 片段，只含值得改的 key | — |

<!-- DATOOLS_ARGS_END -->

**哪些 key 會有建議**

只分析租戶檔自己寫的 key。繼承來的值只列出目前值與來源檔，要改就去改那個檔。

有些 key 不會給建議值，而是請你自己判斷，原因寫在輸出裡。常見的有：

- 目前的值是 `0`，也就是任何大於 0 的值都告警。
- 值寫成排程，或帶 `expires:`。
- 期間內沒有可用的數值。

**建議值怎麼算**

| 告警條件 | 算法 |
|----------|------|
| 大於閾值才告警（`>`） | 依 P95 判斷該收緊還是放寬。收緊時一次最多降到一半，而且不會讓原本沒響的時段開始響；放寬時取 P99。變動不到 5% 視為不用改 |
| 小於閾值才告警（`<`），例如命中率 | 依每天的 P5 計算，需要至少 5 個完整的 UTC 日，所以建議 `--lookback 14d`。只會自動建議收緊；要放寬一律由你決定。變動幅度以「沒達標的比率」計算，標成 `% miss` |

`>` 的 key 收緊幅度很大時，要分幾輪做，每輪之後重新執行一次。

**信心等級**

| 等級 | 條件 |
|------|------|
| HIGH | 至少 1000 個樣本，且不少於 `--min-samples` |
| MEDIUM | 不少於 `--min-samples` |
| LOW | 樣本更少；或 `>` 的 key，資料涵蓋不到 24 個不同的小時 |

LOW 的建議只供參考，不會寫進 `--export-patch` 的值。

**租戶跨多個叢集**

一個閾值會用在租戶的所有叢集，所以工具逐叢集計算，再取最保守的值：`>` 取最高的，`<` 取最低的。如果這個值會讓另一個叢集開始告警，就調整它或不給建議，並寫明是哪個叢集。

叢集以 `da_cluster` label 區分。同一個叢集同時回了兩份資料時（通常是 Prometheus 兩個副本沒去重），這個 key 算沒查到，請改查會去重的端點。

**套用建議**

1. 用 `--export-patch` 輸出 YAML 片段，每行註明原本的值與來源檔。
2. 看過之後，把要的值併進租戶檔。
3. 套用前用 [`backtest`](#backtest) 比較新舊閾值會響幾次。

**範例**

```bash
# 所有租戶
da-tools threshold-recommend --config-dir conf.d/ --prometheus http://prometheus:9090

# 一個租戶，看 14 天，輸出可以併進檔案的片段
da-tools threshold-recommend --config-dir conf.d/ --prometheus http://prometheus:9090 --tenant db-a --lookback 14d --export-patch
```

**結束碼**

| 代碼 | 說明 |
|------|------|
| `0` | 分析完成，不論有沒有建議 |
| `2` | 參數錯誤、conf.d 有問題（見[共用的拒絕](#confd-裡有讀不了的檔)），或有 key 沒查到。部分沒查到時，報告照樣印出，`--json` 的 `status` 是 `partial`；全部沒查到時，`--json` 不輸出 |

---

#### threshold-govern

列出偏離實際負載、值得調整的閾值：哪個租戶、哪個 key、目前值、建議值與要改的檔。它用 [`threshold-recommend`](#threshold-recommend) 的建議，只留下變動夠大、信心夠高的。它不改任何檔案，適合定期執行。

```bash
da-tools threshold-govern --config-dir <conf.d> [options]
```

<!-- DATOOLS_ARGS_START -->

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--config-dir <DIR>` | conf.d 根目錄 | 必填 |
| `--prometheus <URL>` | Prometheus Query API URL | `$PROMETHEUS_URL`，否則 `http://localhost:9090` |
| `--tenant <NAME>` | 只分析這個租戶 | 全部 |
| `--lookback <DURATION>` | 回溯期間。下界 key（告警條件是 `<`）建議用 14d | `7d` |
| `--min-samples <N>` | 信心等級 MEDIUM 與 HIGH 至少要有的樣本數，不得小於 100 | `100` |
| `--min-delta-pct <PCT>` | 變動幅度至少要這麼多百分比才列出，不得小於 5 | `25.0` |
| `--json` | 輸出 JSON | — |

<!-- DATOOLS_ARGS_END -->

**報告分成幾段**

| 段落 | 內容 |
|------|------|
| 每個租戶的表 | 變動達到 `--min-delta-pct`，且信心是 HIGH 或 MEDIUM 的 key |
| 人工審查 | 工具不給建議、要你自己判斷的 key，附原因 |
| 被某個叢集擋下 | 建議值會讓其中一個叢集開始告警的 key |
| 沒查到 | 查詢失敗的 key。有這一段時報告不完整 |

繼承來的 key 不列入表中，只另外列出。

`--json` 把第一段放在 `plans`，每筆 `changes` 的 `new_value` 是要寫進租戶檔的值。

**`--min-delta-pct` 對兩種 key 的意思不同**：告警條件是 `>` 的 key 比的是閾值本身，`<` 的 key 比的是沒達標的比率。以 0.95 的下限為例，25% 只等於閾值移動約 1.3%。

**範例**

```bash
da-tools threshold-govern --config-dir conf.d/ --prometheus http://prometheus:9090 --lookback 14d
```

**結束碼**

| 代碼 | 說明 |
|------|------|
| `0` | 報告完整，不論有沒有列出閾值 |
| `2` | 參數錯誤、conf.d 有問題（見[共用的拒絕](#confd-裡有讀不了的檔)），或有 key 沒查到 |

---

#### explain-route

看一個租戶的通知最後會送到哪裡，以及每個設定來自哪一層。適合通知沒送到預期的地方時使用。

```bash
da-tools explain-route --config-dir <conf.d> [--tenant <name>] [options]
da-tools explain-route --config-dir <conf.d> --tenant <name> --trace [--alertname <name>] [--severity <level>] [--label <key=value>]
```

<!-- DATOOLS_ARGS_START -->

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--config-dir <DIR>` | conf.d 根目錄 | 必填 |
| `--tenant <NAME>` | 只看這個租戶，可重複指定 | 全部 |
| `--show-profile-expansion` | 改為列出每個 routing profile 的內容與引用它的租戶 | — |
| `--trace` | 追蹤一則告警會送到哪個 receiver。需要 `--tenant`，且 PATH 上有 amtool | — |
| `--alertname <NAME>` | 要追蹤的告警名稱（只能與 `--trace` 併用） | `GenericAlert` |
| `--severity <LEVEL>` | 要追蹤的告警嚴重度（只能與 `--trace` 併用） | `warning` |
| `--label <KEY=VALUE>` | 要追蹤的告警帶的其他 label，可重複指定（只能與 `--trace` 併用） | — |
| `--base-config <PATH>` | 追蹤時用你自己的 Alertmanager 設定當底，它原有的路由會保留（只能與 `--trace` 併用） | 內建的最小設定 |
| `--json` | 輸出 JSON | — |
| `--policy <PATH>` | 部署端的 policy 檔，各命令共用同一份。沒給時不套用 receiver 網域的允許清單 | — |

<!-- DATOOLS_ARGS_END -->

**兩種看法**

- **看合併結果**（預設）：依序列出平台預設、routing profile、租戶自己的 `_routing`，最後是合併結果與實際產生的子路由。沒有產生的子路由會附原因。平台強制的路由（`_routing_enforced`）是另外多送一份，不會取代租戶的 receiver，所以只列出、不併進結果。
- **追蹤一則告警**（`--trace`）：由 `amtool` 判斷這則告警會送到哪個 receiver。

**追蹤時的注意事項**

- 子路由比對的 label 不是 `alertname`、`severity`、`tenant` 時，要用 `--label` 帶進來，例如 `--label metric_group=...`，否則追蹤不到那條子路由。
- 會列出生效的抑制規則，但不判斷告警會不會被抑制，因為那要看當下還有哪些告警在響。
- 部署端有 policy 檔時，請加上 `--policy`，否則被它拒絕的 receiver 在這裡看起來仍然可用。

**範例**

```bash
# 看一個租戶的合併結果
da-tools explain-route --config-dir conf.d/ --tenant db-a

# 看每個 routing profile 被誰引用
da-tools explain-route --config-dir conf.d/ --show-profile-expansion

# 追蹤一則告警，子路由用 metric_group 比對
da-tools explain-route --config-dir conf.d/ --tenant db-a --trace --alertname HighConnectionCount --label metric_group=mysql_connection_usage_percent
```

**結束碼**

| 代碼 | 說明 |
|------|------|
| `0` | 列出或追蹤完成 |
| `2` | 參數錯誤、租戶不存在、conf.d 有問題（見[共用的拒絕](#confd-裡有讀不了的檔)）、policy 檔不能用，或 `--trace` 時沒有 `amtool` |

---

#### explain-keys

逐一列出租戶的每個 key 來自哪個檔、有沒有元件會用到它。適合懷疑某個設定沒有作用時使用，也可以把結果存下來，在自己的 CI 裡比對。

```bash
da-tools explain-keys --config-dir <conf.d> [options]
```

<!-- DATOOLS_ARGS_START -->

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--config-dir <DIR>` | conf.d 根目錄 | 必填 |
| `--tenant <NAME>` | 只看這個租戶，可重複指定 | 全部 |
| `--at <TIME>` | 以這個時間判斷 `expires:` 過期了沒，RFC 3339 格式 | 現在 |
| `--assert <FILE>` | 與這份預期結果比對，格式同 `--json`；有不同時結束碼是 1 | — |
| `--json` | 輸出 JSON | — |
| `--da-guard-binary <PATH>` | da-guard 執行檔的路徑 | `$DA_GUARD_BINARY`，再找 `$PATH` |
| `--timeout <SECONDS>` | 每次執行 da-guard 最多等幾秒 | `600` |

<!-- DATOOLS_ARGS_END -->

**輸出欄位**

| 欄位 | 說明 |
|------|------|
| `key` | 設定的 key |
| `source` | 值寫在哪個檔。`—` 表示用的是內建預設 |
| `read_by` | 哪些元件會用到它 |
| `verdict` | `read` 表示有元件會用到，`unread` 表示沒有，也就是設定沒有作用 |
| `severity` | 問題的等級 |
| `disable` | 值是 `disable` 時，它實際關掉了什麼 |

表格之後的 `Findings` 是問題清單。同一個檔造成的同一個問題只列一次，並附上受影響的租戶。`--json` 的格式與 `da-guard key-verdict` 相同，完整欄位看 `da-guard key-verdict -h`。

判斷涵蓋一整天：一個 key 在一天中任何時段有用到就算有用到。要看某一刻實際送出的值，請用 [`da-guard served-values --at`](#guard)。

**在 CI 裡比對**

1. 用 `--json` 存一份預期結果。
2. 需要的話刪掉不想比對的租戶與欄位。每個 key 只比對檔案裡有寫的欄位，但留下的租戶必須列出它全部的 key。
3. 在 CI 執行 `--assert <file>`。預期結果裡有會過期的設定時，再用 `--at` 固定時間。

**範例**

```bash
da-tools explain-keys --config-dir conf.d/ --tenant db-a

# 存一份預期結果，之後在 CI 比對
da-tools explain-keys --config-dir conf.d/ --tenant db-a --json > expected.json
da-tools explain-keys --config-dir conf.d/ --assert expected.json
```

**結束碼**

| 代碼 | 說明 |
|------|------|
| `0` | 列出完成；有 `--assert` 時表示結果相符 |
| `1` | 與 `--assert` 的預期結果不同，差異印在 stderr |
| `2` | 參數錯誤、租戶不存在、conf.d 有問題（見[共用的拒絕](#confd-裡有讀不了的檔)）、預期檔不能用，或找不到 da-guard |

---

### GitOps — 產生合併後的 Alertmanager 設定、快照比對

#### generate-routes

讀 conf.d 裡各租戶的通知設定，和你自己的 Alertmanager 設定合併，產生完整的 `alertmanager.yml`。租戶的通知怎麼寫，見[通知路由與收件者](integration/notification-routing.md)；整個接入流程見[接上你自己的 Alertmanager](integration/byo-alertmanager-integration.md)。

```bash
da-tools generate-routes --config-dir <conf.d> --validate|--output-alertmanager|--output-configmap|--apply [options]
```

**先選一種模式（恰好一個）**

| 做什麼 | 模式 | 你的設定從哪來 |
|--------|------|----------------|
| 只檢查 conf.d，不產出。放在 CI，和 `--strict` 一起用 | `--validate` | 不讀你的設定，用內建範本 |
| 產出 `alertmanager.yml` | `--output-alertmanager` | `--base-config` |
| 產出 Kubernetes ConfigMap，適合走 Git 部署 | `--output-configmap` | `--base-config` |
| 直接改叢集上的 ConfigMap 並重新載入 Alertmanager | `--apply` | ConfigMap 裡的 `alertmanager.base.yml` |

<!-- DATOOLS_ARGS_START -->

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--config-dir <DIR>` | conf.d 根目錄 | 必填 |
| `-o, --output <FILE>` | 寫到哪個檔，整份取代。只用在 `--output-alertmanager`、`--output-configmap` | `stdout` |
| `--dry-run` | 只印出結果，不寫檔。只用在 `--output-alertmanager`、`--output-configmap` | — |
| `--validate` | 模式：只檢查 conf.d，不產出 | — |
| `--strict` | 網域政策、會漏送通知等警告也當成錯誤，以 1 結束。CI 請一律加上；不含明文憑證，那只有 `--validate` 會擋 | — |
| `--apply` | 模式：直接更新叢集上的 ConfigMap，並重新載入 Alertmanager | — |
| `--output-configmap` | 模式：產出 Kubernetes ConfigMap | — |
| `--output-alertmanager` | 模式：產出 `alertmanager.yml` | — |
| `--base-config <FILE>` | 你自己的 Alertmanager 設定，不能是本工具的輸出。只用在 `--output-alertmanager`、`--output-configmap` | 內建範本 |
| `--namespace <NAME>` | ConfigMap 所在的 namespace。只用在 `--output-configmap`、`--apply` | `monitoring` |
| `--configmap <NAME>` | ConfigMap 的名稱。只用在 `--output-configmap`、`--apply` | `alertmanager-config` |
| `--policy <PATH>` | 部署端的 policy 檔，各命令共用同一份。沒給時不套用 receiver 網域的允許清單 | — |
| `--secret-mount-root <PATH>` | Alertmanager 容器掛載 Secret 的目錄，收件者的 secretRef 會改寫成這裡的檔案路徑 | `/etc/alertmanager/secrets` |
| `--secret-mounts-out <PATH>` | 另外列出產物會讀哪些 Secret，寫成 JSON，只有名稱沒有內容。只用在 `--output-alertmanager`、`--output-configmap` | 不寫 |
| `--yes` | 不要求確認。只用在 `--apply` | — |
| `--show-loader-reason` | Alertmanager 的載入器拒收時，印出它的理由。理由可能帶出設定值，只在自己的電腦上除錯時用，不要用在別人看得到的地方，例如 CI | — |
| `--findings-json <PATH>` | 另外把印出的問題寫成 JSON | 不寫 |

<!-- DATOOLS_ARGS_END -->

`-o`、`--dry-run`、`--base-config`、`--namespace`、`--yes` 這類選項只有部分模式會讀，用錯模式會以 `2` 結束，不會悄悄忽略。

**怎麼合併**

- `--base-config` 是**來源**，由你維護；輸出是**產物**。改設定就改來源或 conf.d 再跑一次，不要改產物，也不要拿產物當來源（會被拒收）。
- 路由順序是：平台路由 → 你的路由 → 租戶路由。你的路由攔下租戶告警又沒寫 `continue: true` 時，租戶就收不到。
- 你可以在來源裡定義 `watchdog-heartbeat`、`custom-alerts-firehose` 等平台收件者，工具會用你的定義。名稱以 `tenant-` 或 `platform-enforced` 開頭的收件者保留給工具產生。
- 「critical 響了就不送同一件事的 warning」的抑制規則，以及租戶靜音的三條抑制規則，都由工具產生，不要自己寫一份。你自己告警用的通用規則，目標要寫 `alert_source=""`，見 [ADR-103](adr/103-notification-layer-inhibition-for-severity-dedup-and-tenant-silence.md#嚴重度去重)。
- 平台強制通知（`_routing_enforced`）的收件者若用了 `{{tenant}}`，你的路由與租戶路由會多包一層，告警分組的識別值跟著改變。第一次載入時，正在響的告警會再通知一次。

**`--apply` 怎麼寫入**

- 只改 `alertmanager.yml` 與 `alertmanager.base.yml` 兩個 key，其他內容保留。
- 第一次執行時，把現有的 `alertmanager.yml` 當成來源。它若已經是產物，會拒絕執行：先把你自己的設定放進 `alertmanager.base.yml`。
- 這兩個 key 由 Argo CD、Flux、Helm 等工具管理時會拒絕執行，請改它們讀的來源。
- conf.d 裡沒有任何租戶時什麼都不套用，避免 `--config-dir` 給錯而清掉路由。
- 重新載入失敗時以 `2` 結束，但 ConfigMap **已經改了**。

**什麼問題會擋下來**

| 問題 | 哪些模式會擋 |
|------|--------------|
| 有檔讀不了、租戶 ID 不合法或重複、欄位型別錯誤（例如 `send_resolved: "yes"`）、路由裡寫了 `*_file` 欄位、網域政策寫錯 | 全部。什麼都不產出 |
| Alertmanager 自己的設定載入器拒收 | 全部 |
| 路由裡有工具不讀的鍵或拼錯的鍵、時長寫法錯誤、收件者寫錯、設定裡有明文憑證 | 只有 `--validate` |
| 違反網域政策、你的設定沒接上心跳收件者、會叫醒人的自訂告警沒有路由可送、你的抑制規則來源是任何告警卻沒有限定目標 | 加了 `--strict` 才擋 |

⛔ 第三列在其他模式只印 `WARN` 或 `ERROR`，通常仍會產出：收件者寫錯的租戶會被略過、明文憑證會原樣寫進產物。只有略過之後什麼都不剩時，才會以 `1` 結束。所以產出之前一定要先跑 `--validate --strict`。

**常見的 `WARN`**

| 內容 | 意思與處理 |
|------|------------|
| `the root route's receiver … has no integration` | 沒有路由接走的告警不會通知任何人。替最上層的收件者接上通知方式 |
| `'watchdog-heartbeat' receiver has no integration` | 監控整個掛掉時沒有人會知道，見[設定外部心跳](integration/alerting-plane-self-liveness.md#1-設定外部心跳) |
| `page-mode custom alert(s) … get no delivery route` | 這個租戶有自訂告警，但沒有 `_routing`，告警送不出去 |
| `… is ignored`、`is not read …` | 寫了但沒有作用，多半是寫錯位置或拼錯 |
| `its source takes any alert`、`its source names an alert` | 你的抑制規則可能讓租戶的告警壓下平台或別的租戶的通知。照訊息在規則裡加一行 |
| `alert_source` 的 matcher | 你的設定還用舊寫法 `alert_source=""`，已經比對不到租戶告警。改法見[接收平台的其他告警](integration/alerting-plane-self-liveness.md#3-接收平台的其他告警) |

**給程式讀的結果**：`--findings-json` 把這次印出的問題寫成 JSON，每一種結束都會寫。每筆有 `kind`（固定代號）、`severity`、`blocks`（`always`、`strict`、`validate`、`never`，表示何時會擋）、`tenant`、`file`、`field` 與 `message`。

**範例**

```bash
# CI：檢查整棵 conf.d
da-tools generate-routes --config-dir conf.d --validate --strict

# 先預覽，再產出
da-tools generate-routes --config-dir conf.d --output-alertmanager --base-config alertmanager.base.yml --dry-run
da-tools generate-routes --config-dir conf.d --output-alertmanager --base-config alertmanager.base.yml -o alertmanager.yml
```

ConfigMap 要用 `kubectl apply --server-side` 套用；設定很大時，一般的 `kubectl apply` 會超過 annotation 的大小上限。

**結束碼**

| 代碼 | 說明 |
|------|------|
| `0` | 成功 |
| `1` | 設定有問題，見上面的表。沒有寫檔，也沒有套用 |
| `2` | 沒辦法執行：沒給模式、選項用在不讀它的模式、`--policy` 或 `--base-config` 不能用、找不到 da-guard 或 da-read、輸出寫不進去、叢集操作失敗。另有兩種設定問題也回 `2`：子目錄寫了 `_routing_enforced`，以及同名的 routing profile 定義在兩個檔 |

---

#### config-history

替 conf.d 拍快照、比較兩次之間改了什麼，不需要 Git。快照放在 conf.d **旁邊**的 `.da-history/`。

```bash
da-tools config-history --config-dir <conf.d> snapshot|log|show|diff
```

<!-- DATOOLS_ARGS_START -->

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--config-dir <DIR>` | conf.d 根目錄，寫在子命令之前 | 必填 |

**選項：`snapshot`**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `-m, --message <TEXT>` | 這次快照的說明 | — |

**選項：`log`**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--limit <N>` | 只列最近 N 筆 | 全部 |

**參數：`show`**

| 參數 | 說明 |
|------|------|
| `<id>` | 快照編號，見 log |

**參數：`diff`**

| 參數 | 說明 |
|------|------|
| `<id_a>` | 較舊的快照編號 |
| `<id_b>` | 較新的快照編號 |

<!-- DATOOLS_ARGS_END -->

**行為**

- 快照包含整棵 conf.d 的設定檔，子目錄也算；內容沒變就不建立新快照。
- `log`、`show`、`diff` 只讀 `.da-history/`，所以 conf.d 刪掉之後仍查得到歷史。
- 歷史跟著上層目錄走，不看 conf.d 叫什麼名字。`--config-dir` 打錯成旁邊不存在的目錄時，讀到的仍是同一份歷史，stderr 會以 `WARN:` 提醒。
- `.da-history/` 會留下設定檔的完整副本，請決定要不要加進 `.gitignore`。

**範例**

```bash
da-tools config-history --config-dir conf.d/ snapshot -m "調整 MariaDB 閾值"
da-tools config-history --config-dir conf.d/ log --limit 5
da-tools config-history --config-dir conf.d/ diff 1 2
```

**結束碼**

| 代碼 | 說明 |
|------|------|
| `0` | 完成，包含「沒有變更，不建立快照」 |
| `2` | 參數錯誤、找不到指定的快照、目錄不能用、找不到 da-guard，或 conf.d 有檔讀不了（[逐條點名](#confd-裡有讀不了的檔)）。什麼都不寫 |

訊息說 `.da-history/snap-<id>/` 裡有 `left by a snapshot that did not finish` 的檔時，是上一次快照寫到一半留下的：移走該目錄再重跑。其他點名這個路徑的訊息（例如不是目錄、列不出內容）是別的問題，先看清楚裡面是什麼，不要直接刪。

---

#### gitops-check

檢查本機的 conf.d 能不能用：根目錄有沒有 `_defaults.yaml`、每個檔讀不讀得了，並列出租戶檔數與閾值數。只讀，不連叢集。

```bash
da-tools gitops-check local --dir <conf.d> [--json]
```

<!-- DATOOLS_ARGS_START -->

**選項：`local`**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--dir <DIR>` | conf.d 根目錄 | 必填 |
| `--json` | 以 JSON 輸出 | — |

<!-- DATOOLS_ARGS_END -->

它只看結構。值對不對、鍵名有沒有拼錯，用 [`validate-config`](#validate-config)。

**結束碼**

| 代碼 | 說明 |
|------|------|
| `0` | 通過 |
| `1` | 根目錄沒有 `_defaults.yaml` |
| `2` | 沒有結論：參數錯誤、目錄不能用、找不到 da-guard，或 conf.d 有檔讀不了（[逐條點名](#confd-裡有讀不了的檔)）。stdout 是空的，原因在 stderr |

---

#### state-reconcile

整理 `.da/` 目錄：檢查 `.da/state/*.json` 的 `schema_version`，再依這些檔重建 `.da/manifest.json`。

```bash
da-tools state-reconcile [--dry-run [--ci]] [--json]
```

<!-- DATOOLS_ARGS_START -->

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--state-dir <DIR>` | state 檔的目錄，每個叢集一個檔 | `.da/state` |
| `--manifest-path <FILE>` | 要重建的 manifest 檔 | `.da/manifest.json` |
| `--dry-run` | 只列出會改什麼，不寫入 | — |
| `--ci` | 搭配 `--dry-run`：需要改動時以 1 結束。單獨使用仍會寫入 | — |
| `--json` | 以 JSON 輸出 | — |

<!-- DATOOLS_ARGS_END -->

- `--ci` 要和 `--dry-run` 一起用。單獨給 `--ci` 仍會寫入。
- 沒給 `--state-dir` 而 `.da/state` 不存在時，當成沒有任何 state 檔，重建出空的 manifest，並印出警告。

**範例**

```bash
# 先看會改什麼
da-tools state-reconcile --dry-run

# CI：需要改動就失敗
da-tools state-reconcile --dry-run --ci
```

**結束碼**

| 代碼 | 說明 |
|------|------|
| `0` | 已經一致，或已寫入更新 |
| `1` | 有 state 檔不是合法 JSON、缺 `schema_version` 或版本無法升級；或 `--dry-run --ci` 發現需要改動 |
| `2` | 參數錯誤、目錄或檔案讀不到，或既有的 manifest 讀不懂。什麼都不寫 |

---

#### generator-service

tenant-api 旁邊的常駐服務。tenant-api 每次寫入 conf.d 之前，都問它「套用這筆寫入之後，整棵 conf.d 還產得出合法的告警路由嗎」。tenant-api chart 會自動部署它，**平常不需要自己執行**；這一節供你調整資源、看懂它的狀態與指標。

```bash
da-tools generator-service --socket <path> --repo <git repo> --config-subdir conf.d --work-dir <dir> [--policy <FILE>]
```

<!-- DATOOLS_ARGS_START -->

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--socket <FILE>` | 監聽的 Unix socket。已有舊的 socket 時會換掉 | 必填 |
| `--repo <DIR>` | git repo 的根目錄，唯讀即可 | 必填 |
| `--config-subdir <PATH>` | conf.d 在 repo 裡的相對路徑，. 表示 repo 根目錄 | 必填 |
| `--work-dir <DIR>` | 暫存目錄，必須是私有目錄，不存在會建立 | 必填 |
| `--policy <FILE>` | 部署端的 policy 檔，每次判定都重讀 | — |
| `--git <PATH>` | git 執行檔 | `git` |
| `--da-guard-binary <PATH>` | da-guard 執行檔 | `$DA_GUARD_BINARY`，否則 PATH 上的 da-guard |
| `--max-judgement-seconds <SECONDS>` | 一筆請求的時間上限，含排隊 | `20.0` |
| `--deadline-reserve-seconds <SECONDS>` | 從呼叫端的期限裡留給呼叫端自己的時間 | `5.0` |
| `--memory-limit-bytes <BYTES>` | 每個判定子程序的記憶體上限 | `201326592` |
| `--cache-max-bytes <BYTES>` | 最新的樹以外的解析快取最多保留多少 | `33554432` |
| `--max-queue <N>` | 最多幾筆請求排隊，超過回 busy | `32` |
| `--max-body-bytes <BYTES>` | 單一請求內容的大小上限，超過回 413 | `4194304` |
| `--read-timeout-seconds <SECONDS>` | 接收請求標頭的時間上限，內容另計同樣的時間 | `10.0` |
| `--max-result-bytes <BYTES>` | 一次判定的結果大小上限，1024 到 16777216 | `16777216` |
| `--max-cache-transfer-bytes <BYTES>` | 一次判定最多新增多少解析快取 | `67108864` |
| `--max-connections <N>` | 同時連線數上限，超過回 busy | `40` |
| `--max-inflight-body-bytes <BYTES>` | 處理中與排隊中的請求內容總量上限，不得小於 `--max-body-bytes` | `4194304` |
| `--max-writes <N>` | 單一請求的寫入筆數上限，超過回 400 | `10000` |
| `--warm-ref <REF>` | 啟動時先讀進快取的 commit，空字串表示不讀 | `HEAD` |
| `--warm-seconds <SECONDS>` | 一次預先讀取的時間上限 | `300.0` |
| `--self-check-seconds <SECONDS>` | 自檢沒通過時，隔多久再試 | `30.0` |
| `--self-check-timeout-seconds <SECONDS>` | 自檢中每個程式的時間上限 | `60.0` |

<!-- DATOOLS_ARGS_END -->

**怎麼運作**

- 只監聽 Unix socket，不開網路埠；連線的程序必須和它是同一個使用者（uid）。
- 設定檔從 git 物件讀，不讀工作目錄，所以 `--repo` 唯讀掛載即可。
- 一次只判一筆，其餘排隊；排隊時間算在期限內。每筆判定在自己的子程序裡執行，受記憶體上限約束。
- 檔案解析結果會快取，沒變的檔不必重新解析；但每次判定仍要讀出並寫入整棵樹，租戶越多越久。啟動時會先讀一次 `--warm-ref` 的樹。
- `--work-dir` 必須是私有目錄：只有執行身分能讀寫，也不能是 symlink。啟動時會清空其中的 `jobs/`。

寫入被擋下時 API 使用者會看到什麼，見 [Tenant API：收到錯誤時](api/tenant-api-hardening.md#收到錯誤時)。

**端點**

| 端點 | 用途 |
|------|------|
| `POST /v1/validate` | tenant-api 送來一筆寫入，回答 `pass`、`findings`（設定有問題）或 `rejected`（這筆判不了，`reason` 寫原因）。服務自己不能判定時回 503 |
| `GET /v1/status` | 是否就緒（`ready`）、policy 檔能不能用、各程式版本、最近一次自檢的結果 |
| `GET /metrics` | Prometheus 指標 |

**沒有就緒時怎麼查**

服務啟動後，以及工具出錯後，會自檢一輪：先確認 git 讀得到 `--repo`，再讓 da-guard、da-read、da-crdecode 各跑一次內建自檢。全部通過才會就緒；沒通過就每隔 `--self-check-seconds` 再試。

`/v1/status` 的 `self_check` 裡，`failures` 的 `reason` 為 `not_found`、`not_executable`、`exec_failed`、`timed_out`、`signalled`、`unexpected_exit`、`bad_output`、`failed`、`internal_error` 或 `repo_unreadable`（git 讀不了 `--repo`），程式與 git 的 stderr 只寫在容器的 log。

**支援規模**

chart 的預設資源與期限支援的 conf.d 規模是 **2500 個租戶**。更大的樹要調高 chart 的 `generator.resources`。判定的記憶體上限（`--memory-limit-bytes`）由 chart 依容器記憶體算出，會跟著變大：先扣 128Mi 給常駐程序，剩下的一半，例如 1Gi 是 448Mi。不用 chart 時，兩者要自己一起調。

| 告警 | 意思 | 怎麼辦 |
|------|------|--------|
| `GeneratorTreeNearSupportedSize` | 租戶數超過支援規模的 80% | 在超過之前，照上一段調高 `generator.resources` |
| `GeneratorJudgementNearDeadline` | 最近一次判定用掉一半以上的時間 | 多給 CPU；用 `da_generator_queue_depth` 看是不是寫入在排隊 |
| `GeneratorJudgementMemoryNearLimit` | 判定的記憶體接近上限 | 照上一段調高 `generator.resources` 的記憶體 |

**其他常看的指標**

| 指標 | 內容 |
|------|------|
| `da_generator_judgements_total`、`da_generator_rejections_total` | 各種結果與各種拒收原因的次數 |
| `da_generator_key_verdicts_total` | 鍵的判決有沒有判完；沒判完時 tenant-api 不收那筆寫入 |
| `da_generator_self_checks_total` | 自檢通過與失敗的輪數 |
| `da_generator_cache_base_coverage_ratio` | 最新的樹有多少比例已在快取裡 |

**結束碼**

| 代碼 | 說明 |
|------|------|
| `0` | 收到 SIGTERM 或 SIGINT，正常結束 |
| `2` | 無法啟動，原因在 stderr。常見的有：`--repo` 不是 git repo 的根目錄、`--config-subdir` 指到檔案、`--work-dir` 不是私有目錄、`--socket` 的路徑上已有其他檔案，或上限的值互相矛盾 |

---

#### compile-custom-alerts

把 conf.d 裡各租戶寫的 `_custom_alerts` 編譯成一份 Prometheus 規則包。寫法見[自訂告警](design/custom-alerts.md)。

⚠️ 用 ConfigMap 部署時不需要它：`da-guard confd-split --custom-alert-rules configmap` 切設定時會一起產出規則，見 [GitOps 部署](integration/gitops-deployment.md#不用-init自己切設定)。

```bash
da-tools compile-custom-alerts --config-dir <conf.d> --out <FILE> [--check]
```

<!-- DATOOLS_ARGS_START -->

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--check` | 不寫入，只檢查 `--out` 的規則包有沒有跟上 conf.d；不一致時以 1 結束 | — |
| `--config-dir <DIR>` | 要編譯的 conf.d。用映像執行時必填；在 repo 裡執行時預設是 repo 自帶的 conf.d | — |
| `--out <FILE>` | 寫到哪個規則包檔，`--check` 時是比對的對象。用映像執行時必填；在 repo 裡執行時預設是 repo 自帶的那一份 | — |
| `--allow-empty` | 允許用沒有規則的規則包覆蓋有規則的，確實要移除最後一條告警時才用 | — |

<!-- DATOOLS_ARGS_END -->

**怎麼用**

1. 編譯出 `rule-pack-custom-alerts.yaml`。
2. 和其他規則包一樣交給 Prometheus：放進 `operator-generate --rule-packs-dir` 讀的目錄，或放進你的規則包 ConfigMap。
3. 每次改 `_custom_alerts` 都要重新編譯。在 CI 加 `--check`，忘記編譯時就會被擋下。

**要注意**

- `--check` 會逐位元組比對。不要讓 yamlfmt、prettier 之類的工具改這個檔。
- exporter 不送出的條目不會產生規則，只在 stderr 點名，結束碼不變。要讓這種條目失敗，用 [`validate-config`](#validate-config)。
- 寫入會移除「這一版看不懂的條目」原有的規則時，工具會拒絕並列出規則。這通常表示規則包是較新的 da-tools 編譯的，請改用新版。

**範例**

```bash
# 寫出規則包
da-tools compile-custom-alerts --config-dir conf.d/ --out rule-packs/rule-pack-custom-alerts.yaml

# CI：檢查規則包有沒有跟上 conf.d
da-tools compile-custom-alerts --config-dir conf.d/ --out rule-packs/rule-pack-custom-alerts.yaml --check
```

**結束碼**

| 代碼 | 說明 |
|------|------|
| `0` | 已寫入；或 `--check` 確認一致 |
| `1` | `--check` 發現不一致；或寫入會誤刪規則、清空規則包，因此拒絕 |
| `2` | 參數錯誤、路徑不能用、找不到 da-guard，或整棵 conf.d 讀不了 |

---

#### tenant-verify

印出一個租戶生效設定的雜湊 `merged_hash`。主要用在[整批退回設定](integration/upgrade-and-rollback.md#整批退回設定)之後，確認租戶真的回到變更前的狀態。

```bash
da-tools tenant-verify <tenant-id>|--all --conf-d <conf.d> [--expect-merged-hash <H>] [--json]
```

<!-- DATOOLS_ARGS_START -->

**參數**

| 參數 | 說明 |
|------|------|
| `[<tenant_id>]` | 租戶 ID。沒給 `--all` 時必填 |

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--all` | 列出 conf.d 裡的每個租戶 | — |
| `--conf-d <DIR>` | conf.d 根目錄 | `conf.d` |
| `--expect-merged-hash <HASH>` | 預期的 `merged_hash`，不符時以 1 結束。不能和 `--all` 一起用 | — |
| `--json` | 以 JSON 輸出 | — |

<!-- DATOOLS_ARGS_END -->

**範例**

```bash
# 變更前：留下所有租戶的雜湊
da-tools tenant-verify --all --conf-d conf.d/ --json > pre-base.json

# 退回後：比對一個租戶
da-tools tenant-verify db-a --conf-d conf.d/ --expect-merged-hash 0123456789abcdef
```

**要注意**

- 升級 da-tools 之後，同一份設定的 `merged_hash` 可能不同。變更前與變更後要用同一版比對；升級後先重拍再改設定。
- 同一個租戶寫在兩個檔裡時不會算雜湊，輸出會列出是哪些檔。這時 exporter 會拒收整棵 conf.d，所以其他租戶也沒有 `merged_hash`。刪到只剩一個檔再重跑。

**結束碼**

| 代碼 | 說明 |
|------|------|
| `0` | 租戶存在；有給 `--expect-merged-hash` 時也相符 |
| `1` | 驗證失敗：雜湊不符、租戶不存在，或租戶重複宣告 |
| `2` | **什麼都沒驗**：參數錯誤、目錄不能用、找不到 da-guard，或 conf.d 有檔讀不了（[逐條點名](#confd-裡有讀不了的檔)）。修正後重跑，不要據此決定退回 |

---

### Migrate — ConfigMap → Operator CRD、edge／central 拆分

#### rule-pack-diff

比對兩個版本的規則包，指出哪些變動會讓既有的靜音失效。升級規則包之前用。

```bash
da-tools rule-pack-diff --from <OLD_FILE> --to <NEW_FILE> [options]
```

<!-- DATOOLS_ARGS_START -->

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--from <FILE>` | 舊版的規則包 | 必填 |
| `--to <FILE>` | 新版的規則包 | 必填 |
| `--json` | 輸出 JSON | — |
| `--ci` | 有會讓靜音失效的變動時，結束碼是 1 | — |

<!-- DATOOLS_ARGS_END -->

| 變動 | 會不會讓靜音失效 |
|---|---|
| 告警移除或改名 | 會 |
| 增加、移除 label，或 label 的值改變（例如 `severity: warning` 變成 `critical`） | 會 |
| 告警變成錄製規則，或反過來 | 會 |
| 查詢式、annotation、`for:` 等其他欄位 | 不會，只列出來供參考 |

```bash
git show <OLD_TAG>:rule-packs/rule-pack-mariadb.yaml > old.yaml
da-tools rule-pack-diff --from old.yaml --to rule-packs/rule-pack-mariadb.yaml
```

| 代碼 | 說明 |
|---|---|
| `0` | 比對完成；沒加 `--ci` 時，有會讓靜音失效的變動也是 0 |
| `1` | 加了 `--ci`，而且有會讓靜音失效的變動 |
| `2` | 參數錯誤，或檔案讀不了、不是合法的規則檔 |

---

#### silencer-drift-check

升級規則包後，找出已經對不到任何告警的靜音。這些靜音不會報錯，但原本靜音的告警會重新通知。

它不連線到 Alertmanager，要先把靜音匯出成檔案。

```bash
da-tools silencer-drift-check --silences-file <FILE> --rule-pack-dir <DIR> [options]
da-tools silencer-drift-check --silences-file <FILE> --rule-source <PATH> [options]
```

<!-- DATOOLS_ARGS_START -->

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--silences-file <FILE>` | amtool 匯出的靜音檔（JSON） | 必填 |
| `--rule-source <PATH>` | 你自己的規則檔，或放規則檔的目錄（含子目錄） | — |
| `--rule-pack-dir <DIR>` | 平台的規則包目錄 | — |
| `--exclude <GLOB>` | 搭配 `--rule-source`，略過符合的檔；含 / 時比對相對路徑，否則比對檔名；可重複 | — |
| `--include-inactive` | 也檢查已過期與尚未開始的靜音 | — |
| `--json` | 輸出 JSON | — |
| `--ci` | 有對不到的靜音時，結束碼是 1 | — |

<!-- DATOOLS_ARGS_END -->

`--rule-pack-dir` 與 `--rule-source` 要給一個：

- 平台的規則包目錄用 `--rule-pack-dir`，它只接受 `rule-pack-*.yaml` 與 `rule-pack-*.yml`。
- 你自己的規則檔或目錄用 `--rule-source`。它也讀得懂放在 ConfigMap 或 `PrometheusRule` 裡的規則。目錄裡有不是規則的 YAML 時會以 `2` 結束，用 `--exclude` 排除。

```bash
amtool silence query -o json --alertmanager.url=http://localhost:9093 > silences.json
da-tools silencer-drift-check --silences-file silences.json --rule-pack-dir rule-packs/
```

報告還會列出每條靜音對到幾條規則，由多到少排序。數字遠大於預期，通常是條件寫得太寬，壓掉了別的告警。這個數字是規則數，不是正在響的告警數。

⛔ 不要在 CI 對線上匯出的靜音加 `--ci`。規則包的 `tenant` label 是查詢時才填入的，所以指定單一租戶（例如 `tenant="shop"`）的靜音會被誤報成對不到。

| 代碼 | 說明 |
|---|---|
| `0` | 檢查完成；沒加 `--ci` 時，有對不到的靜音也是 0 |
| `1` | 加了 `--ci`，而且有對不到或格式不正確的靜音 |
| `2` | 參數錯誤，或靜音檔、規則檔讀不了 |

---

#### operator-generate

把規則包轉成 Prometheus Operator 用的 `PrometheusRule` 與 `ServiceMonitor`。整套設定流程見 [Prometheus Operator 整合](integration/prometheus-operator-integration.md)。

```bash
da-tools operator-generate [options]
```

<!-- DATOOLS_ARGS_START -->

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--rule-packs-dir <DIR>` | 規則包目錄 | `rule-packs` |
| `--output-dir <DIR>` | 把結果寫進這個目錄；不給就印到標準輸出 | — |
| `--namespace <NS>` | 寫進產出物件的 namespace | `monitoring` |
| `--gitops` | 鍵值排序、不寫時間，讓每次輸出相同 | — |
| `--dry-run` | 只印到標準輸出，不寫檔 | — |
| `--json` | 輸出 JSON | — |
| `--components {all\|rules\|servicemonitor}` | 要產生哪一種；all 是兩種都要 | `all` |
| `--kustomize` | 一併產生 `kustomization.yaml` | — |
| `--selector-label <KEY=VALUE>` | 加在產出物件上的 label，讓 Prometheus 選得到；可重複 | `release=kube-prometheus-stack` |

<!-- DATOOLS_ARGS_END -->

- 規則包目錄裡只能有規則包（`rule-pack-*.yaml` 與 `rule-pack-*.yml`）與它的索引檔；有其他 YAML 時會以 `2` 結束。
- Prometheus 要能選到產生的物件。Helm release 不叫 `kube-prometheus-stack` 時，加上 `--selector-label release=<名稱>`。
- 平台自我監控規則包裡，Operator 環境用不到的規則會被略過，並在 stderr 列出。
- 這個命令不產生告警路由。路由用 [`generate-routes`](#generate-routes) 產生，做法見[設定告警路由](integration/prometheus-operator-integration.md#4-設定告警路由)。

```bash
# 寫成檔案
da-tools operator-generate --rule-packs-dir rule-packs/ --output-dir deploy/rules --gitops

# 直接套用
da-tools operator-generate --rule-packs-dir rule-packs/ | kubectl apply -f -
```

| 代碼 | 說明 |
|---|---|
| `0` | 產生完成 |
| `2` | 參數錯誤、規則包目錄不能用，或寫不進輸出目錄 |

---

#### operator-check

檢查平台的規則、抓取設定與 Secret 掛載，在 Prometheus Operator 叢集裡是不是都就緒。

```bash
da-tools operator-check [options]
```

<!-- DATOOLS_ARGS_START -->

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--namespace <NS>` | 要檢查的 namespace | `monitoring` |
| `--rule-packs-dir <DIR>` | 規則包目錄，用來比對數量；預設的目錄不存在時不比對 | `rule-packs` |
| `--prometheus <URL>` | Prometheus 的位址；給了才檢查抓取目標 | — |
| `--secret-mounts <FILE>` | generate-routes `--secret-mounts-out` 寫出的清單；給了才檢查 Secret 掛載 | — |
| `--alertmanager <NAME>` | 只檢查這個 Alertmanager，要搭配 `--secret-mounts` | 全部 |
| `--kubeconfig <FILE>` | kubeconfig 檔 | — |
| `--json` | 輸出 JSON | — |
| `--ci` | 有項目失敗時，結束碼是 1 | — |

<!-- DATOOLS_ARGS_END -->

| 檢查 | 失敗或警告代表什麼 |
|---|---|
| Operator | 叢集沒有安裝 Prometheus Operator |
| `PrometheusRule` | 叢集裡的數量比規則包少，或一個都沒有 |
| `ServiceMonitor` | 一個都沒有 |
| `AlertmanagerConfig` | 還留著舊版產生的物件，會搶在你的路由前面；[清掉它們](integration/prometheus-operator-integration.md#清掉舊版留下的-alertmanagerconfig) |
| Secret 掛載 | Alertmanager 少掛了收件者要用的 Secret，那些通知會送不出去。加了 `--secret-mounts` 才檢查 |
| 抓取目標 | 有 exporter 抓不到。加了 `--prometheus` 才檢查 |

```bash
da-tools operator-check --namespace monitoring --prometheus http://localhost:9090
```

執行身分要能讀取 CRD 清單，以及 `--namespace` 裡的上述物件。它不讀 Secret 的內容，所以查不出 Secret 裡少了哪個鍵。

| 代碼 | 說明 |
|---|---|
| `0` | 檢查完成；沒加 `--ci` 時，有失敗的項目也是 0 |
| `1` | 加了 `--ci`，而且有失敗的項目 |
| `2` | 參數錯誤、連不上叢集或權限不足，或讀不到 Prometheus 的抓取目標 |

---

#### runtime-audit

比對規則包與 Prometheus 實際載入的規則，找出沒載入或執行失敗的規則。只讀取，不會修改任何東西。

```bash
da-tools runtime-audit --prometheus <URL> [options]
da-tools runtime-audit --runtime-json <FILE> [options]
```

<!-- DATOOLS_ARGS_START -->

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--rule-packs-dir <DIR>` | 規則包目錄 | `rule-packs` |
| `--prometheus <URL>` | Prometheus 的位址 | — |
| `--runtime-json <FILE>` | 不連線，改讀存成檔案的 `/api/v1/rules` 回應 | — |
| `--strict-orphan` | ORPHAN 也算差異，要搭配 `--ci` | — |
| `--json` | 輸出 JSON | — |
| `--ci` | 有差異時，結束碼是 1 | — |

<!-- DATOOLS_ARGS_END -->

| 結果 | 意義 | 常見原因 |
|---|---|---|
| `MISSING` | 規則包裡有，Prometheus 沒有載入 | 重新載入失敗、ConfigMap 還沒更新或被刪掉 |
| `UNHEALTHY` | 已載入，但執行出錯 | 看訊息裡的 `lastError` |
| `ORPHAN` | Prometheus 還載入著，規則包裡已經沒有 | 舊規則沒有清掉 |

- `ORPHAN` 只看規則包裡有的群組，所以你自己的其他規則不會被列出來。
- 只部署了部分規則包時，其他的會被報成 `MISSING`。請把 `--rule-packs-dir` 指到只放已部署規則包的目錄。
- 用 `operator-generate` 部署時，它略過的平台規則也會被報成 `MISSING`，這是正常的。

```bash
da-tools runtime-audit --prometheus http://localhost:9090
```

| 代碼 | 說明 |
|---|---|
| `0` | 沒有差異，或沒加 `--ci` |
| `1` | 加了 `--ci`，而且有 `MISSING` 或 `UNHEALTHY`；加了 `--strict-orphan` 時也包含 `ORPHAN` |
| `2` | 參數錯誤、規則包讀不了，或讀不到 Prometheus 的規則 |

---

#### migrate-to-operator

把放在 ConfigMap 裡的規則轉成 `PrometheusRule`，並附一份搬移檢核清單。平台的規則包請用 [`operator-generate`](#operator-generate) 產生；這個命令用在你自己寫的規則。

```bash
da-tools migrate-to-operator --source-dir <DIR> [options]
```

<!-- DATOOLS_ARGS_START -->

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--source-dir <DIR>` | 放 ConfigMap 或規則檔的目錄 | 必填 |
| `--output-dir <DIR>` | 把結果與檢核清單寫進這個目錄；不給就印到標準輸出 | — |
| `--namespace <NS>` | 寫進產出物件的 namespace | `monitoring` |
| `--dry-run` | 只印到標準輸出，不寫檔 | — |
| `--checklist-only` | 只印檢核清單，不寫檔 | — |
| `--json` | 輸出 JSON | — |

<!-- DATOOLS_ARGS_END -->

- 只讀 `--source-dir` 第一層的 YAML，可以是 ConfigMap、`kubectl get cm -o yaml` 的輸出，或單純的規則檔。
- 一個 ConfigMap 產生一個 `PrometheusRule`，名稱是 `da-rule-pack-<來源名稱>`。
- 不會轉換已經是 `PrometheusRule` 的物件，只在檢核清單裡列出。
- 不產生告警路由。完整步驟見[從 ConfigMap 模式搬過來](integration/prometheus-operator-integration.md#從-configmap-模式搬過來)，要退回也看那一頁。

```bash
# 先看結果
da-tools migrate-to-operator --source-dir configmaps/

# 寫成檔案
da-tools migrate-to-operator --source-dir configmaps/ --output-dir ./migration-output
```

| 代碼 | 說明 |
|---|---|
| `0` | 轉換完成 |
| `2` | 有問題，訊息會指出是哪一個。寫檔途中才失敗時，前面的檔可能已經寫好 |

會以 `2` 結束的情況：

- 來源目錄不能用、裡面沒有 YAML，或有檔案不是規則也不是 Kubernetes 物件。
- 兩個來源會產生同名的物件，或名稱不合 Kubernetes 的規則。
- 同一個 ConfigMap 的兩個檔案有同名的群組。先改掉其中一個名稱。
- 輸出目錄裡有上一次留下、這次不會產生的 `da-rule-pack-*.yaml`。先移走它們。

---

#### migrate-credentials

找出 conf.d 裡直接寫出來的通知憑證，把租戶的改成引用 Secret，並列出需要換新的憑證。操作步驟見[把既有的明文憑證換掉](integration/notification-routing.md#把既有的明文憑證換掉)，哪些欄位算憑證見[哪些欄位要用 Secret](integration/notification-routing.md#哪些欄位要用-secret)。

```bash
da-tools migrate-credentials --config-dir <DIR> [options]
```

<!-- DATOOLS_ARGS_START -->

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--config-dir <DIR>` | conf.d 的根目錄 | 必填 |
| `--write` | 實際改寫 conf.d 並寫出 Secret 檔，要搭配 `--manifests-out` | — |
| `--manifests-out <DIR>` | Secret 檔寫到哪個目錄，必須在 Git 工作目錄之外；不加 `--write` 時只檢查路徑 | — |
| `--policy <PATH>` | 部署端的 policy 檔，各命令共用同一份。沒給時不套用 receiver 網域的允許清單 | — |
| `--json` | 輸出 JSON | — |

<!-- DATOOLS_ARGS_END -->

不加 `--write` 只印出計畫。加了 `--write` 會做兩件事，任何一處不能改就兩件都不做：

1. 在 `--manifests-out` 為每個租戶寫一個 Secret 檔 `da-<tenant>.yaml`，裡面是憑證原文。這個目錄必須在 Git 工作目錄之外。
2. 把 conf.d 裡的憑證換成 Secret 的引用。

憑證的值只會寫進 Secret 檔，不會出現在畫面或 JSON 報告裡。要看改了什麼，用 `git diff`。

報告的內容：

| JSON 欄位 | 內容 | 你要做的事 |
|---|---|---|
| `plan` | 會改寫的位置 | 確認後加 `--write` |
| `decisions` | 工具不自動處理的位置與原因，例如平台檔案裡的憑證、網址帶帳號密碼 | 自己修改 |
| `rotate` | 所有找到的明文憑證，列出檔名、行號與租戶 | 每一個都換新 |
| `blocked_after_rewrite` | 改寫後仍會被拒絕的設定，通常是 policy 沒有允許那個目的地 | 先修好再執行 |
| `unread`、`unjudged` | 沒有被讀取的檔案，或寫法有誤而無法判斷的收件者 | 修正後再執行 |

⛔ 工具只保證它改寫的欄位不再是明文。註解、其他檔案與 Git 歷史裡可能還有同一個值，所以 `rotate` 列出的憑證都要換新。

| 代碼 | 說明 |
|---|---|
| `0` | 沒有找到明文憑證，而且全部檔案都讀到了 |
| `1` | 有需要處理的項目。`--write` 成功後也是 1，因為憑證還沒換新 |
| `2` | 參數錯誤、有檔案讀不了、`--manifests-out` 不能用，或寫入失敗。訊息會說明已經寫了哪些檔案 |

在容器裡執行時，`--manifests-out` 的目錄要另外掛載。容器看不到主機的 Git，請自己確認那個目錄不在任何 Git 工作目錄裡：

```bash
mkdir -m 700 -p "$HOME/da-secrets"
docker run --rm --user "$(id -u):$(id -g)" \
  -v "$(pwd):/workspace" -w /workspace -v "$HOME/da-secrets:/secrets" \
  ghcr.io/vencil/da-tools:v0.0.0-dev migrate-credentials --config-dir conf.d \
  --manifests-out /secrets --write
```

---

#### rule-pack-split

把規則包拆成兩份：在各個邊緣叢集計算的錄製規則，以及在中央叢集判斷的閾值與告警。什麼時候需要拆、怎麼載入，見[多叢集整合](integration/federation-integration.md#步驟-4把-kubernetes-規則包拆到邊緣)。

```bash
da-tools rule-pack-split [options]
```

<!-- DATOOLS_ARGS_START -->

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--rule-packs-dir <DIR>` | 規則包目錄 | `rule-packs` |
| `--output-dir <DIR>` | 輸出目錄 | `split-output/` |
| `--operator` | 輸出成 PrometheusRule | — |
| `--namespace <NS>` | 搭配 `--operator`，寫進物件的 namespace | `monitoring` |
| `--gitops` | 鍵值排序，讓每次輸出相同 | — |
| `--dry-run` | 只看結果，不寫檔 | — |
| `--json` | 輸出 JSON | — |

<!-- DATOOLS_ARGS_END -->

```bash
da-tools rule-pack-split --rule-packs-dir rule-packs/ --output-dir split-output/
```

輸出目錄裡，`edge-rules/` 放到邊緣叢集，`central-rules/` 放到中央。平台自我監控的規則包不拆，照原樣留在中央。

看到 `NOTE: edge must federate from central` 時，表示邊緣的規則需要只有中央才有的資料。照[邊緣要從中央拉的序列](integration/federation-integration.md#邊緣要從中央拉的序列)設定，否則那些規則不會有結果。

| 代碼 | 說明 |
|---|---|
| `0` | 拆分完成 |
| `1` | 已拆分，但中央的規則用到了邊緣沒有產生的序列，會列出是哪些 |
| `2` | 參數錯誤、規則包目錄不能用，或寫不進輸出目錄 |

---

### Decommission — 下架租戶、棄用指標

#### offboard

下架一個租戶：檢查有沒有別的地方還在引用它，再從 conf.d 刪除它的檔案。完整步驟見[租戶上線到下架](integration/tenant-lifecycle.md#下架)。

```bash
da-tools offboard <tenant> --config-dir <DIR> [options]
```

<!-- DATOOLS_ARGS_START -->

**參數**

| 參數 | 說明 |
|------|------|
| `<tenant>` | 要下架的租戶 ID |

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--config-dir <DIR>` | conf.d 的根目錄；預設是本 repo 的範例，請自己指定 | `components/threshold-exporter/config/conf.d` |
| `--execute` | 實際刪除；不加就只檢查 | — |
| `--state <STATE>` | `tenant-api state show` 印出的 JSON 檔；寫 `-` 是從標準輸入讀 | — |
| `--skip-state-check` | 沒辦法確認 tenant-api 裡的引用時，仍然刪除 | — |

<!-- DATOOLS_ARGS_END -->

- 不加 `--execute` 只檢查，不刪任何東西。
- 會刪除宣告這個租戶的每一個檔案，包括子目錄裡的。`_` 開頭的平台檔不會刪，只會列出其中的引用。
- 沒有備份，要還原請用 Git。
- 群組、檢視與聯邦設定存在 tenant-api，不在 conf.d。給了 `--state`，報告會列出哪些還在引用這個租戶，以及怎麼移除；工具不會替你移除。

```bash
kubectl -n tenant-api exec deploy/tenant-api -c tenant-api -- tenant-api state show > state.json
da-tools offboard shop --config-dir conf.d --state state.json
da-tools offboard shop --config-dir conf.d --state state.json --execute
```

| 代碼 | 說明 |
|---|---|
| `0` | 檢查通過，可能帶有警告；加了 `--execute` 時是已刪除 |
| `1` | 檢查沒通過：找不到這個租戶，或它的檔案裡還有別的租戶（先把別的租戶移到其他檔） |
| `2` | 參數錯誤、[conf.d 讀不了](#confd-裡有讀不了的檔)、`--state` 的檔不能用，或加了 `--execute` 卻沒給 `--state` 也沒加 `--skip-state-check` |

---

#### deprecate

停用一個指標：從 conf.d 移除它的預設值與每個租戶的設定，包括 `_critical`、`custom_` 開頭與帶標籤的寫法。

```bash
da-tools deprecate <metric>... --config-dir <DIR> [options]
```

<!-- DATOOLS_ARGS_START -->

**參數**

| 參數 | 說明 |
|------|------|
| `<metrics>...` | 要停用的指標，可以給多個，例如 `mysql_slave_lag` |

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--config-dir <DIR>` | conf.d 的根目錄；預設是本 repo 的範例，請自己指定 | `components/threshold-exporter/config/conf.d` |
| `--execute` | 實際移除；不加就只預覽 | — |
| `--subtree <DIR>` | 改為處理 `--config-dir` 底下的這個子目錄，寫相對路徑，例如 team/db | — |

<!-- DATOOLS_ARGS_END -->

- 不加 `--execute` 只列出會移除什麼。
- 規則包裡的規則不會動，報告最後會列出要自己移除的規則。
- 只處理 `--config-dir` 第一層的檔案。子目錄還有同一個指標時，報告會印出要再執行的 `--subtree` 指令。
- 寫入時會重新排版：註解會保留，但空行與縮排可能改變，`optional_overrides:` 清單裡的註解會消失。

```bash
da-tools deprecate mysql_slave_lag --config-dir conf.d
da-tools deprecate mysql_slave_lag --config-dir conf.d --execute
```

| 代碼 | 說明 |
|---|---|
| `0` | 完成，或預覽沒有發現問題 |
| `1` | 沒有完全移除，報告會列出剩下的位置與原因 |
| `2` | 參數錯誤、[conf.d 讀不了](#confd-裡有讀不了的檔)，或寫入失敗。寫到一半失敗時，會列出已經改了哪些檔 |

---

#### migrate-builtin-defaults

清掉 conf.d 裡和平台內建閾值相同的數字。這些重複的值會讓你收不到之後平台調整的預設值。

```bash
da-tools migrate-builtin-defaults --config-dir <DIR> [options]
```

<!-- DATOOLS_ARGS_START -->

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--config-dir <DIR>` | conf.d 的根目錄 | 必填 |
| `--apply` | 實際寫入；不加就只預覽 | — |
| `--exporter-digest <DIGEST>` | 讀這份 conf.d 的 exporter 的內建表摘要，每個叢集給一次；寫入時必填 | — |
| `--keep <KEY>` | 保留這個指標的值，不清掉；可重複 | — |

<!-- DATOOLS_ARGS_END -->

它也會把舊的關閉寫法（根目錄的 `null`，或列在 `optional_overrides:`）改成 `disable`，因為舊寫法關不掉內建閾值。

⛔ 要等讀這份 conf.d 的每個 exporter 都升級完，才能加 `--apply`；沒升級的 exporter 會失去閾值，告警不響也不報錯。順序與取得 `<DIGEST>` 的方法見[內建閾值的升級順序](integration/upgrade-and-rollback.md#內建閾值的升級順序)。

```bash
da-tools migrate-builtin-defaults --config-dir conf.d
da-tools migrate-builtin-defaults --config-dir conf.d --apply --exporter-digest <DIGEST>
```

數字和內建值相同、但刪掉會改變結果的（例如它蓋過了子目錄的值），只會列出，不會刪。

| 代碼 | 說明 |
|---|---|
| `0` | 預覽或寫入完成 |
| `1` | 有 exporter 的摘要和這個版本不同，什麼都沒寫 |
| `2` | 參數錯誤、conf.d 讀不了、寫入被拒絕，或要寫入卻沒給 `--exporter-digest` |

---

### Bridge — 整合外部 Alertmanager／Federation／通知

#### test-notification

送一則測試通知給 conf.d 裡設定的收件者，確認網址連得到。

```bash
da-tools test-notification --config-dir <DIR> [options]
```

<!-- DATOOLS_ARGS_START -->

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--config-dir <DIR>` | conf.d 的根目錄 | 必填 |
| `--tenant <TENANT>` | 只測這個租戶；不給就測全部 | — |
| `--dry-run` | 不送出，只檢查收件者的設定 | — |
| `--json` | 輸出 JSON | — |
| `--ci` | 有收件者失敗時，結束碼是 1 | — |
| `--timeout <SEC>` | 每個收件者最多等幾秒，必須大於 0 | `10` |
| `--rate-limit <SEC>` | 每次測試之間等幾秒 | `0.5` |
| `--policy <PATH>` | 部署端的 policy 檔，各命令共用同一份。沒給時不套用 receiver 網域的允許清單 | — |

<!-- DATOOLS_ARGS_END -->

⚠️ 憑證放在 Secret 的收件者測不到，會標成 `SKIPPED`，因為工具讀不到 Secret。Slack、Teams、Rocket.Chat、PagerDuty 的憑證都必須放在 Secret，email 也不會測，所以實際上只測得到直接寫 `url` 的 webhook。其他收件者請從 Alertmanager 送一則測試告警：

```bash
amtool alert add NotificationTest tenant=shop severity=warning alert_source=tenant \
  --alertmanager.url=http://localhost:9093
```

`--dry-run` 不送出，只檢查每個收件者的設定能不能用。

| 狀態 | 意義 |
|---|---|
| `OK`、`DRY_RUN` | 通過 |
| `SKIPPED` | 沒有測，不算失敗 |
| `TIMEOUT`、`CONNECTION_REFUSED`、`CONNECTION_ERROR`、`TLS_ERROR` | 連不上。有設代理時，也可能是連不上代理 |
| `AUTH_ERROR`、`HTTP_ERROR` | 連上了，但對方拒絕或回應錯誤 |
| `INVALID_URL`、`INVALID_CONFIG` | 收件者的設定寫錯 |
| `POLICY_REFUSED` | 網域不在 `--policy` 的 `allowed_domains` 裡 |
| `NOT_RENDERED` | 這一項不會出現在 Alertmanager 的設定裡，說明欄有原因 |

不包含平台強制通知的收件者。

| 代碼 | 說明 |
|---|---|
| `0` | 測試完成；沒加 `--ci` 時，有失敗的收件者也是 0 |
| `1` | 加了 `--ci`，而且有收件者失敗 |
| `2` | 參數錯誤、[conf.d 讀不了](#confd-裡有讀不了的檔)，或 `--policy` 的檔不能用 |

---

#### byo-check

檢查你自己的 Prometheus 與 Alertmanager 有沒有正確接上平台。接法見[接上既有的 Prometheus](integration/byo-prometheus-integration.md)與[接上既有的 Alertmanager](integration/byo-alertmanager-integration.md)。

```bash
da-tools byo-check prometheus|alertmanager|all [options]
```

<!-- DATOOLS_ARGS_START -->

**參數**

| 參數 | 說明 |
|------|------|
| `{prometheus\|alertmanager\|all}` | 要檢查哪一個；all 是兩個都檢查 |

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--prometheus <URL>` | Prometheus 的位址 | `$PROMETHEUS_URL`，否則 `http://localhost:9090` |
| `--alertmanager <URL>` | Alertmanager 的位址 | `http://localhost:9093` |
| `--json` | Output as JSON (for CI integration) | — |

<!-- DATOOLS_ARGS_END -->

⛔ `⚠` 不會讓整體結果失敗，但可能代表某些告警不會響，要逐項看過。

**Prometheus**

| 檢查 | 沒通過時的意思 |
|---|---|
| `cluster_identity` | 沒有設定 `global.external_labels.da_cluster`。對著 Thanos Querier 這類查詢層時會略過，要對每台 Prometheus 各查一次 |
| `external_labels_tenant` | `external_labels` 不能有 `tenant` |
| `reserved_series` | 抓租戶 exporter 的 job 沒有擋掉平台專用的序列名稱 |
| `step1_tenant_label` | 沒抓到租戶的 exporter，或有抓取對象沒帶 `tenant` |
| `step2_threshold_exporter_scrape`、`step2_user_threshold_metrics` | 沒抓到 threshold-exporter，或沒有閾值 |
| `step3_rule_packs_loaded`、`step3_recording_rules_output` | 規則包沒載入，或錄製規則沒有結果 |
| `step3c_mysql_max_connections` | 沒有 `max_connections`，MySQL 連線使用率告警不會響 |
| `e2e_vector_matching` | 數值與閾值配對不起來 |
| `step4_disk_recipe_prereq`、`step5_disk_iops_recipe_prereq` | 設了磁碟告警的租戶，在自己的 namespace 裡沒有磁碟資料 |
| `step6_infra_tenant_label` | cAdvisor 或 kubelet 的指標被加上了 `tenant`，應該移除 |
| `step7_tenant_metadata` | 有租戶缺少 `tenant_metadata_info`，它的 Kubernetes 告警不會響 |
| `step8_tenant_namespace` | 有租戶在自己的 namespace 裡沒有 Pod，它的 CPU、記憶體、磁碟與 Pod 狀態告警不會響。namespace 與租戶 ID 不同名時，要在 `namespace_tenants:` 宣告。工作負載不在叢集裡就可以忽略。多叢集時要在每個邊緣各跑一次 |

**Alertmanager**

| 檢查 | 沒通過時的意思 |
|---|---|
| `alertmanager_ready`、`alertmanager_config` | 連不上，或讀不到設定 |
| `alertmanager_tenant_routes` | 沒有租戶的路由 |
| `alertmanager_inhibit_rules`、`alertmanager_inhibit_semantics` | 沒有抑制規則，或抑制規則會誤擋正在響的告警 |
| `alertmanager_alerts`、`alertmanager_silences` | 讀不到目前的告警或靜音 |

```bash
da-tools byo-check prometheus --prometheus http://localhost:9090
da-tools byo-check alertmanager --alertmanager http://localhost:9093
```

| 代碼 | 說明 |
|---|---|
| `0` | 沒有失敗的項目，可能有警告 |
| `1` | 有項目失敗 |
| `2` | 參數錯誤、連不上 Prometheus 或 Alertmanager，或查詢失敗 |

---

#### federation-check

檢查多叢集的邊緣與中央有沒有接好。什麼時候跑哪一種，見[多叢集整合](integration/federation-integration.md#驗證)。

```bash
da-tools federation-check edge|central|e2e [options]
```

<!-- DATOOLS_ARGS_START -->

**參數**

| 參數 | 說明 |
|------|------|
| `{edge\|central\|e2e}` | 要檢查邊緣、中央，還是全部 |

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--prometheus <URL>` | 要檢查的 Prometheus；e2e 時給中央的位址 | `$PROMETHEUS_URL`，否則 `http://localhost:9090` |
| `--edge-urls <URLS>` | 每台邊緣 Prometheus 的位址，用逗號分隔；e2e 用 | — |
| `--edge-rules <DIR>` | rule-pack-split 寫出的 edge-rules 目錄；給了就確認每台邊緣都載入了裡面的規則，e2e 用 | — |
| `--json` | Output as JSON (for CI integration) | — |

<!-- DATOOLS_ARGS_END -->

| 目標 | 檢查什麼 |
|---|---|
| `edge` | 一台邊緣：叢集名稱、`tenant` 標籤、有沒有擋掉平台專用的序列名稱、`/federate` 是否可用 |
| `central` | 中央：有沒有收到邊緣的資料、閾值、錄製規則的結果與告警規則 |
| `e2e` | 每台邊緣與中央各檢查一次，再檢查邊緣有沒有拉到租戶清單、跨叢集的資料能不能配對 |

`e2e` 時，`--prometheus` 給中央的位址，邊緣的位址用 `--edge-urls` 給。

```bash
da-tools federation-check edge --prometheus http://edge-1:9090
da-tools federation-check e2e --prometheus http://central:9090 --edge-urls http://edge-1:9090,http://edge-2:9090
```

| 代碼 | 說明 |
|---|---|
| `0` | 沒有失敗的項目，但可能有警告。自動化切換時，請確認 JSON 裡每一項都是 `pass` |
| `1` | 有項目失敗 |
| `2` | 參數錯誤、連不上 Prometheus，或查詢失敗 |

---

#### fed-key

產生或輪替[聯邦查詢](integration/tenant-federation.md)的簽章金鑰。tenant-api 用私鑰簽發權杖，聯邦閘道用公鑰驗證。

```bash
da-tools fed-key [options]
```

<!-- DATOOLS_ARGS_START -->

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--rotate` | 輪替：把新的公鑰加進 `--existing-jwks` 的內容 | — |
| `--existing-jwks <PATH>` | 現有的公鑰檔（JWKS），`--rotate` 時必填 | — |
| `--jwks-out <PATH>` | 公鑰檔要寫到哪裡 | `federation-jwks.json` |
| `--namespace <NS>` | Secret 的 namespace，必須是 tenant-api 所在的那個 | `tenant-api` |
| `--secret-name <NAME>` | Secret 的名稱 | `tenant-federation-signing-key` |
| `--secret-key <KEY>` | Secret 裡的鍵名 | `federation-signing-key.pem` |
| `--key-bits <N>` | RSA 金鑰的位元數，至少 2048 | `2048` |

<!-- DATOOLS_ARGS_END -->

私鑰以 Kubernetes Secret 的形式印到標準輸出，公鑰寫進 `--jwks-out` 的檔。為了避免私鑰留在畫面上，標準輸出是終端機時會拒絕執行。

```bash
# 第一次建立
da-tools fed-key | kubectl apply -f -

# 輪替：新的公鑰加進現有的檔，舊的先留著
da-tools fed-key --rotate --existing-jwks federation-jwks.json > new-signing-key.secret.yaml
```

⛔ `new-signing-key.secret.yaml` 裡是私鑰，不要提交到 Git，套用後就刪掉。輪替時要先讓閘道載入新的公鑰，再讓 tenant-api 換用新的私鑰，順序反過來，新簽發的權杖會被拒絕。

| 代碼 | 說明 |
|---|---|
| `0` | 已產生 |
| `2` | 參數錯誤、`--existing-jwks` 的檔不能用、檔案寫不出去、缺少 `openssl`，或標準輸出是終端機 |

---

## 環境變數

| 變數 | 用途 |
|---|---|
| `PROMETHEUS_URL` | 沒給 `--prometheus` 時用的 Prometheus 位址 |
| `DA_LANG` | 說明與部分訊息的語言：`zh` 或 `en`。沒設時看 `LC_ALL`、`LANG`，都沒有就是英文 |

用容器執行時，要用 `docker run -e PROMETHEUS_URL=…` 傳進去。容器從哪裡連 Prometheus，決定位址怎麼寫：

| 在哪裡執行 | 位址 |
|---|---|
| 叢集裡的 Pod | `http://prometheus.monitoring.svc.cluster.local:9090`（換成你的 Service 與 namespace） |
| Docker Desktop | `http://host.docker.internal:9090` |
| Linux 的 Docker，加 `--network=host` | `http://localhost:9090` |

---

## 在叢集裡執行

```yaml
apiVersion: batch/v1
kind: Job
metadata:
  name: da-tools-check
  namespace: monitoring
spec:
  template:
    spec:
      containers:
        - name: da-tools
          image: ghcr.io/vencil/da-tools:v0.0.0-dev
          env:
            - name: PROMETHEUS_URL
              value: "http://prometheus.monitoring.svc.cluster.local:9090"
          args: ["check-alert", "MariaDBHighConnections", "db-a"]
      restartPolicy: Never
  backoffLimit: 0
```
