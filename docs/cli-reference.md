---
title: "da-tools CLI Reference"
tags: [cli, reference, da-tools, tools]
audience: [platform-engineer, sre, devops, tenant]
version: v2.9.0
lang: zh
---

# da-tools CLI Reference

> **Language / 語言：** **中文 (Current)** | [English](./cli-reference.en.md)
>
> **受眾**：Platform Engineers、SREs、DevOps、Tenants
> **容器映像**：`ghcr.io/vencil/da-tools:v0.0.0-dev`
> **版本**：v2.9.0（與平台版本同步）

da-tools 是一個可攜式 CLI 容器，打包了 Dynamic Alerting 平台的驗證、遷移、配置與運維工具。本文件是所有子命令的完整參考。

---

## 依你的角色快速跳轉

**不需通讀全文**：先看你的角色最常用的命令，其他命令依階段列在[命令詳解](#命令詳解)。

<!-- DATOOLS_CORE_START -->
| 你的角色 | 你最常用的命令 |
|---|---|
| **租戶** | [`validate-config`](#validate-config) · [`check-alert`](#check-alert) · [`explain-route`](#explain-route) · [`baseline`](#baseline) · [`backtest`](#backtest) · [`alert-quality`](#alert-quality) |
| **平台** | [`init`](#init) · [`onboard`](#onboard) · [`scaffold`](#scaffold) · [`validate-config`](#validate-config) · [`guard`](#guard) · [`config-diff`](#config-diff) · [`generate-routes`](#generate-routes) · [`offboard`](#offboard) |
<!-- DATOOLS_CORE_END -->

> 多數命令支援 `--help` 與 `--json`（CI gate 用）。完整參數見下方 [命令詳解](#命令詳解)。

---

## 目錄

1. [快速開始](#快速開始)
2. [全局選項](#全局選項)
3. [命令詳解](#命令詳解)（依客戶旅程階段分組，與 `da-tools --help --all` 同序）
4. [環境變數](#環境變數)
5. [Docker 快速參考](#docker-快速參考)

---

## 快速開始

### 拉取映像

```bash
# 從 OCI registry 拉取（需要 CI/CD 已推送）
docker pull ghcr.io/vencil/da-tools:v0.0.0-dev

# 本地建構（開發用）
cd components/da-tools/app && ./build.sh v1.11.0
```

### 查看說明

```bash
docker run --rm ghcr.io/vencil/da-tools:v0.0.0-dev --help
docker run --rm ghcr.io/vencil/da-tools:v0.0.0-dev --version
da-tools <command> --help
```

---

## Docker 使用模式

--8<-- "docs/includes/docker-usage-pattern.md"

---

## 全局選項

所有命令都支援以下全局選項：

| 選項 | 說明 |
|------|------|
| `--help` | 顯示幫助訊息 |
| `--version` | 顯示版本資訊 |
| `--prometheus <URL>` | Prometheus Query API 端點（預設：`http://localhost:9090`；可用 `PROMETHEUS_URL` env var，`operator-check`／`runtime-audit` 除外） |
| `--config-dir <PATH>` | 租戶配置目錄路徑（預設：`./conf.d`；部分命令需要） |

**接 URL 的旗標**（`--prometheus`、`--alertmanager`、`--pushgateway`、`--endpoint`、`--opa-url`、`federation-check --edge-urls` 等）一律在解析參數時以同一個判定檢查：scheme 必須是 `http` 或 `https`、要有 host、埠（若有）必須是數字，且整個值不得含空白或控制字元（不會自動去掉）、路徑與查詢字串不得含未 percent-encode 的非 ASCII 字元。不合格（例如沒寫 scheme 的 `pushgateway:9091`、`http://[::1`、`http://host:abc`、`ftp://host`、`http://host :80`、`http://host/métrics`、結尾帶換行、空字串）就以結束碼 `2` 結束，stderr 是 argparse 點名旗標的一行 `argument --<旗標>: …`，什麼都還沒做、`--json` 也不印任何東西（[#3528](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3528)）。`--prometheus` 沒給時由工具自己讀 `$PROMETHEUS_URL`（沒設或空字串則用 `http://localhost:9090`；`operator-check`、`runtime-audit` 除外——它們沒給 `--prometheus` 就是不查 Prometheus，不讀 env），直接執行腳本與經 `da-tools` 執行都一樣——`da-tools` 不再把它補成 `--prometheus`。`$PROMETHEUS_URL` 只在會查 Prometheus 的執行才讀，並在該次執行開始處、做任何事之前以同一個判定檢查（與給了壞的 `--prometheus` 一樣先擋，即使這次其實沒有要送出的查詢），不合格是結束碼 `2`（訊息點名 `$PROMETHEUS_URL`）；不查 Prometheus 的路徑（例如 `threshold-recommend`／`batch-diagnose`／`cutover` 的 `--dry-run`）不受影響。

**旗標一律寫全名**（[#4056](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4056)）：長旗標的前綴不再被當成那個旗標——`--red` 不是 `--redact`、`--output` 不是 `--output-dir`。寫成前綴是未識別參數，以結束碼 `2` 結束，stderr 是 argparse 點名它的一行，什麼都還沒做。⚠️ 這是 breaking change：之前靠縮寫的腳本與 CI 要改成全名。

**分派層（`da-tools` 本身）的結束碼**——與下方各命令章節的結束碼表是兩層不同的東西：

| 情境 | 結束碼 | 說明 |
|------|--------|------|
| `--help` / `--version` / 無參數 | `0` | 用法與版本印到 stdout；stdout 寫不進去（含 `>&-`）時是 `2`，與下方「stdout 寫不進去」列相同（[#3558](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3558)） |
| **未知子命令** | `2` | 呼叫端錯誤（[#1406](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1406) 起；之前是 `1`）。訊息一律走 stderr，stdout 為空 |
| **映像內找不到子命令對應的腳本** | `2` | 同上；stderr 點名缺的腳本檔與已搜尋路徑 |
| 子命令自己的結束碼 | 原封透傳 | 工具在同一行程內以 `__main__` 執行，無重映射——語意見各命令章節的結束碼表與 SSOT [`_lib_exitcodes.py`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/scripts/tools/_lib_exitcodes.py) |
| 子命令拋出未捕捉的例外（traceback） | `2` | 內部錯誤（[#3090](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3090) 起；之前是直譯器預設的 `1`，與「有發現」撞碼）。stderr 先是 `Traceback`，最後一行是 `ERROR: unexpected internal error (<例外型別>): <訊息>`；工具在 crash 前已寫出的 stdout 保留。**帶 `--json` 也不會在 stdout 補任何東西**（[#3558](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3558) 起；[#3094](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3094)～#3558 之間 stdout 會多一份 `"reason": "internal_error"` 的 envelope，⚠️ Breaking）——消費端以結束碼判斷，見下一列。`config-diff` 與 `operator-generate` 自己接住例外的路徑同樣以 `2` 結束、stdout 為空。分派層只攔 `Exception`，工具自己的 `sys.exit(N)` 與 Ctrl-C 照舊原封透傳。`tenant-verify` 自 [#3393](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3393) 起也是 `2`（之前它的 crash 是 `1`） |
| 子命令以結束碼 `2` 結束（呼叫端錯誤），帶 `--json` | `2` | 原因只在 stderr（`ERROR:` 開頭的那一行）；**stdout 是空的**；唯一的例外是**部分答案**：這次執行回答了一部分、另一部分沒能回答（例如 `operator-check` 有一項 kubectl 沒回答），文件照常輸出、裡面標明沒回答的部分。各命令的結束碼表說明它哪些 `2` 是部分答案。這條由 `_lib_exitcodes.Report` 在執行期強制：以 `2` 交回文件必須點名沒回答的部分（`unanswered`），否則該次執行就是 crash（[#3617](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3617)；之前工具的早退會輸出一份「沿用自己 schema、值歸零、加 `status`／`reason`」的文件，⚠️ Breaking）。[#3115](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3115)～[#3558](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3558) 之間這些路徑在 stdout 印一份共用的 `"status": "caller_error"` envelope（帶 `reason`／`error`），#3558 起移除，⚠️ Breaking。**消費端契約**（同 Terraform 的 `-json`）：先看結束碼——結束碼是該命令會帶文件的碼（一般是 `0`／`1`，另有部分答案的 `2`），**且** stdout 可 parse，文件才是這次執行的答案；`jq '.status // "ok"'` 這類寫法在 stdout 為空時沒有輸出，不要拿它判斷成敗 |
| 讀端先關掉 pipe（`… \| head -c1`、`… \| true`）、stdout 寫不進去（磁碟滿、`/dev/full`），或 stdout 被關閉（`>&-`、執行中關掉 fd 1） | `2` | 寫 stdout 失敗（執行中或結束前最後一次 flush）一律以 `2` 結束、**永不為 `0`**，stderr 一行 `ERROR: cannot write to stdout: <原因>`（[#3124](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3124)；之前是直譯器自己的 `120`）。啟動前就被 shell 關掉的 fd 0／1／2，工具一啟動就以唯讀的 `/dev/null` 補上（[#3558](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3558)）：`>&-` 因此是一般的寫入失敗，有輸出就是 `2`（之前輸出被丟棄、結束碼 `0`，⚠️ 結束碼變更）；`2>&-` 不再讓 stderr 的訊息混進 stdout；`<&-` 與 `< /dev/null` 相同、讀到空輸入（[#3602](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3602)；之前讀 stdin 的工具在 `<&-` 下 crash、結束碼 `2`，例如 `guard_defaults_scopes --null -` 現在與空輸入一樣是 `0`，⚠️ 結束碼變更）。訊息 `ERROR: stdout was closed before all output was written` 自 #3558 起不再使用，一律是上面那行。⚠️ **這一列的 `2` 不代表什麼都沒做**：有副作用的命令（例如 `deprecate-rule --execute` 改寫 conf.d、`maintenance-scheduler` 建立 silence）是做完之後才寫 stdout，看到這一行時副作用可能已經發生——先確認實際狀態（檔案、Alertmanager 的 silence），再決定要不要重跑；它們各自結束碼表裡的 `2` 也不一律是寫入前就停下：`deprecate-rule --execute` 改寫到一半失敗時同樣回 `2`，stderr 列出已寫入的檔（[#3561](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3561)）。**已知限制**（[dev-rules §13](internal/dev-rules.md)）：argparse 自己的 `--help`／用法輸出會吞掉寫入錯誤；`PYTHONUNBUFFERED=1` 下的部分寫入（CPython gh-85393，[#3554](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3554)）；工具自己吞掉的寫入錯誤；子行程直接寫它繼承的 stdout；stderr 那一行可能歸錯原因（寫入撞上 ENOSPC／EBADF 時印成 `unexpected internal error (OSError)`：無緩衝模式（`PYTHONUNBUFFERED=1`／`-u`）下任何大小的寫入都可能，緩衝模式下是超過一個緩衝區（`io.DEFAULT_BUFFER_SIZE`，Python 3.13 為 8 KiB、3.14 為 128 KiB）的寫入），結束碼不受影響；`guard` 等 Go 透傳命令回傳的是子行程自己的結束碼 |
| stderr 寫不進去（讀端先關掉 pipe、`2>/dev/full`） | 工具本來的碼；`0` 改 `2` | stderr 寫入失敗只丟掉那段文字，工具繼續執行、stdout 照常交付；結束時工具回 `0` 改成 `2`（有訊息沒送到，這次的「沒問題」不完整），非零碼（`1`、`2` 等）原樣保留（[#3599](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3599)；之前第一次寫 stderr 就走 crash 路徑：中止、stdout 不交付、一律 `2`，⚠️ 結束碼變更）。`2>&-` 不在此列（見上一列：stderr 被補成可寫的 null device，寫得進去）。⚠️ `da-tools` 分派層自己印的錯誤行（未知命令、找不到工具）不在此列 |
| 已宣告的輸入在判定之後才變動（目錄或檔案被刪、目錄下被選中的檔消失，例如 GitOps 換掉掛載的 `..data`） | `2` | stderr 一行 `ERROR:` 點名旗標與路徑（da-guard 之後的讀取看到的，附 da-guard 自己的那一行）；不會用比呼叫端給的更少的輸入作答，也不會降級成提示、某列「未檢查」或怪到 da-guard 頭上。⚠️ 先前依命令而異：`generate-routes` 與 `explain-route` 印出沒有租戶的結果、rc 0；`config-diff` 少掉 inhibit 變更；`lint --rule-pack-dir` 記成一條 ERROR、rc 0；`drift-detect` 與 `migrate-credentials` crash 或交出降級的計畫；`deprecate` 略過讀不到的載體；`grafana-import --dashboard-dir` 以點錯旗標（`--dashboard`）的部分答案結束、前面的 dashboard 已 apply；`state-reconcile` 列為無法解決的 drift、rc 1（[#3724](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3724)）。已宣告的 conf.d 樹（[#3965](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3965)）：判定時記下 da-guard 這次 walk 的身分（`config_hash`，[cli-reference §guard](#guard)），之後 da-guard 每份走過這棵樹的文件都拿來比對，讀到的是另一棵樹（少一個檔、多一個檔、改名、改內容）就以這一行拒絕，不論 da-guard 的結束碼；工具自己的寫入以判定的身分為前置條件（`da-guard write` 在寫任何東西之前拒絕另一棵樹），寫完改以寫後的身分為準；da-guard 一次執行內各次 walk 讀到不同的樹時也以 `2` 拒絕。故障注入閘門在每個已宣告輸入判定後的每次讀取處（含啟動子行程之前）讓它消失，已宣告的 conf.d 樹另在判定當下與每個子行程啟動前逐一移除樹中的每個檔；⚠️ 涵蓋不到：conf.d 以外的輸入由 Go 讀者在自己行程內的讀取，以及旗標指向的 symlink 在判定後被換成另一棵可讀的樹（那是內容被換，不是消失） |
| 已宣告的 YAML／JSON 輸入裡，同一個 mapping 的鍵（JSON 物件的名稱）寫了兩次 | `2` | stderr 一行點名旗標、路徑與那個鍵，YAML 另附兩次出現的行號（例如 `ERROR: --policy p.yaml: not valid YAML: the key 'denied_functions' at line 2 is given again (first at line 1); a mapping takes a key once`）。鍵的比對照 yaml.v3（節點種類＋原文）；`<<` merge 帶進來的鍵不算，顯式鍵可以覆蓋它，但同一個 mapping 只能有一個 `<<`。鍵若以 alias 寫成（`*a : 1`），訊息改點名該 mapping 的行，因為 alias 的位置就是錨點的位置。讀同一類檔案的其他路徑判法相同：`grafana-import --dashboard-dir` 與 ConfigMap 檢查讀的 dashboard（該檔一列 fail，點名檔名），以及 `state-reconcile --state-dir` 讀的 state 檔。⚠️ 先前一律靜默取後寫的值：lint 政策 `denied_functions: [x]` 後接 `denied_functions: []` 就不再禁止 x，部署端 policy 後接 `allowed_domains: ['*']` 就放行任何網域（[#4064](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4064)，⚠️ Breaking） |

各命令章節的結束碼表列的是主要觸發條件，**不是窮舉**：輸入壞到讓工具拋出未捕捉例外時，Python 工具一律是上面那列的 `2`（`tenant-verify` 也是，[#3393](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3393) 前是 `1`），Go 工具（`guard`、`parser`）的 panic 也是 `2`，表上不逐一列出。不經 `da-tools`、直接執行 `scripts/tools/` 下的腳本時也一樣：只要該腳本載入了 `_lib_exitcodes`（多數工具經 `_lib_io` 間接載入），之後發生的 crash 就是 `2`；在那之前的 import 期錯誤（例如缺 PyYAML）仍是 `1`。互動模式（`python -i`）不受影響。

> ⚠️ 前兩列曾回 `1`，與各子命令「有發現」的 `1` 撞碼——`docker run … da-tools:<移動的 tag> <子命令>` 在子命令改名、或映像尚未收錄該子命令時，在 CI 看起來與「工具正常跑完並找到東西」完全同形（且 stdout 是一份空報告）。這兩列的 `2` 是「工具沒跑」；其他 `2` 不一定，見上面寫 stdout 失敗那一列。消費端不要把 `2` 與 `1` 合併判定。

#### conf.d refusal

**conf.d 上有讀不了的路徑：conf.d 工具共用一個拒絕**（[#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206)，[ADR-203](adr/203-conf-d-is-parsed-once.md) §7 步驟 9）：讀 `--config-dir`（或 `--conf-d`、`--sources`、`--output` 指到的既有 conf.d）的工具，在讀內容、寫任何東西之前，先取這次執行的整棵樹索引（`da-guard parse-tree`）。只要有一條路徑是 `da-guard` 驗證會點名的（`verdict` 為 `unservable`：exporter 讀不了或解不開，例如 YAML 語法錯、一個檔多份文件、懸空或迴圈的 symlink、FIFO、列不出內容的目錄；或 `tree_refused`：路由產生器因它拒收整棵樹，例如指向目錄的 symlink、名稱像設定檔的目錄 `x.yaml/`），工具就在 stderr 逐條印 `ERROR: <路徑>: <原因>`（**全部列出、不截斷**），最後一行點名那棵樹，然後以 `2` 結束，什麼都不寫；帶 `--json` 時 stdout 為空（[#3558](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3558) 起；之前是一份 `reason` 為 `conf_d_not_servable`、帶 `refused_paths` 的 envelope），被點名的路徑只在 stderr。`backtest` 例外：它的未回測報告照樣帶 `refused_paths`。`tenant-verify` 同樣以 `2` 結束（[#3393](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3393) 前是 `1`）。以前這些路徑在多支工具只印 `WARN`／`NOTE` 就照常結束碼 `0`（`assemble_config_dir`、`init`、`offboard`、`deprecate`、`migrate_conf_d` 的 `x.yaml/` 等），現在都是這個拒絕。例外是判定本身就是輸出的工具：`validate-config`（結束碼 `1`）、`generate-routes`、`check_routing_profiles`、`check_confd_schema`、`config-diff`，它們自己點名這些路徑並失敗，見各自章節；`da-tools guard` 本身照舊以 `3`／`4` 結束。`assemble_config_dir --validate` 已移除：它判為 ERROR 的檔（頂層不是 mapping、解析錯誤）現在都在組裝前被這個拒絕擋下，帶這個旗標會是用法錯誤（結束碼 2）。寫進已存在之輸出目錄的工具——`scaffold`、`onboard`、`migrate`（`-o`，每一種寫檔的模式，含只給 `--scrape-config` 的 onboard）與 `da-assembler`（`--config-dir`）——在第一次寫入前對那個目錄走同一個拒絕；目錄還不存在、是空目錄、或只有沒有讀取端讀的檔時照常寫入。⛔ 它把輸出目錄**當成整棵樹**判：位在更大 conf.d 之內的目錄（`-o conf.d/sub`）被當成自己的一棵樹，旁邊的路徑不看——要判整個 conf.d，請傳 conf.d 的根。`da-assembler --once` 對這次列出的所有 CR 判一次（一個 CR 都沒列出時不判樹、以 `0` 結束），被拒時逐條以 `ERROR` 記下路徑、什麼都不寫，以 `2` 結束（watch 模式已移除，[#3318](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3318)）。⚠️ 尚未接上這個拒絕、在下一步（β2，#3206）遷移的工具：`run_chaos_soak`（仍自己列 conf.d 的檔）；`migrate_to_operator`（以名稱篩 ConfigMap 匯出檔）。

**conf.d 輸入旗標本身：由宣告判定一次**（[#3751](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3751)、[#3755](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3755)）：conf.d 工具的 `--config-dir`（`gitops-check local` 的 `--dir`、`tenant-verify` 的 `--conf-d`、`drift-detect` 的 `--dirs` 每一項）在讀任何東西之前判定一次：路徑不存在、不是目錄、上層進不去、da-guard 列不出根目錄，或根本沒有任何設定檔而該工具不接受空樹——一律結束碼 `2`、一行 `ERROR: <旗標> <路徑>: <原因>`，帶 `--json` 時 stdout 為空，什麼都不寫。哪些工具接受空樹，以各旗標的宣告為準（`_lib_input.add_input` 的 `empty`），沿用遷移前量到的行為：原本空目錄就以 `2` 結束的工具，訊息改為點名旗標（先前轉印 da-guard 的 `no .yaml files found in <路徑>`）；原本空目錄照常跑完的工具不變。判定之後樹若被改動，da-guard 子命令（`effective`、`served-values`、`key-verdict`、`key-refs`）自己再走訪時拒收，結束碼 `2`、一行點名旗標與路徑並附 da-guard 的原文（[#3724](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3724)；見上方分派層結束碼表）。

**輸出路徑：operator 輸出與生成物兩種寫法**（[#3107](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3107)）：工具寫檔分兩個入口。⚠️ v2.9.0 映像仍是舊行為。 <!-- image-caveat: v2.9.0 -->

- **operator 輸出**：`generate-routes --findings-json`、`generate-routes --secret-mounts-out`、`fed-key --jwks-out`、`assemble_config_dir --manifest`。路徑交給 kernel 開檔，與 shell 的 `>` 相同。`-` 是 stdout；一次執行只准一個輸出寫 stdout，第二個結束碼 `2`。路徑正是 fd 1 已在寫的一般檔、pipe 或 socket 時（例如 `>` 或 `|` 之下的 `/dev/stdout`），視同 `-`；終端機與 `/dev/null` 不算。沒有 reader 的 FIFO 結束碼 `2`，不會卡住。本 euid 擁有、且不經 symlink 的一般檔，寫入前設成該輸出的權限（新建與既有的都是）：`--findings-json` 與 `--secret-mounts-out` 為 `0600`，公開內容的 `--jwks-out` 與 `--manifest` 為 `0644`。別人的檔、裝置、symlink 的目標，權限不動。寫入時出錯，一般檔留空檔，不留前半段；行程在寫入途中被殺掉時仍可能留下前半段。
- **生成物（原子取代）**：`state-reconcile --manifest-path`。先寫暫存檔再改名，中途失敗時原檔不動。目標必須不存在或是一般檔：`-`、裝置、FIFO、socket、本行程的 stdout 都是結束碼 `2`；結尾帶路徑分隔字元的值（`new.yml/`）指的是目錄，也是結束碼 `2`（以前會寫出檔案 `new.yml`）。寫入失敗時訊息帶的是實際的 errno（例如父目錄不存在是 `2`），不再一律是 `1`（[#4047](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4047)）。`configmap-assemble` 改由 `da-guard confd-split` 寫出（[`guard confd-split`](#guard)），契約見 [GitOps 部署](integration/gitops-deployment.md#不用-init自己切設定)。
- **一次執行、一個檔只寫一次**（[#3798](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3798)、[#4057](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4057)）：同一次執行裡，兩個輸出（同名，或經 hard link 指到同一個檔）寫同一個一般檔時，第二個在寫入前就以結束碼 `2` 結束並點名路徑，第一個的內容不動；以 append 寫入的不在此列。目錄旗標（例如 `--out`、`-o/--output-dir`）底下由工具命名的檔若正是本次 stdout（`--out D > D/<檔>`），結束碼 `2` 並點名路徑，不再視同 `-` 而與工具自己印到 stdout 的內容混在一起；operator 自己點名的單檔旗標照舊視同 `-`。⚠️ 這兩種情況以前是結束碼 `0`、輸出是壞的。
- ⚠️ **行為變更**：
  - owner 2026-10-21 核可（逐項見 [#3107](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3107)）：非 root 寫別人的裝置或可寫一般檔 `2` → `0`；唯讀檔、懸空 link、socket、無 reader 的 FIFO `0` → `2`；本來會卡住的寫入改為 `2`；`-` 不再建出名為 `-` 的檔。
  - owner 2026-10-24 核可：`configmap-assemble --output` 為 `-`、裝置、FIFO 時 `0` → `2`，寫出的 manifest 為 `0600`。
  - 2026-11-15（owner 裁決：這些是 operator 輸出、目錄旗標拒絕 `-`；其餘各項是上面 operator 輸出寫法的結果）：`validate`、`init`、`operator-generate`、`migrate-to-operator`、`rule-pack-split`、`scaffold`、`migrate`、`onboard` 寫進輸出目錄的檔案（conf.d 檔除外，那些由 `da-guard write` 寫）改為 operator 輸出，一律 `0600`。兩個例外：`validate` 的 `cutover-readiness.json`（`--convergence-output`）還沒改，symlink 的目標仍會被設成 `0600`；`rule-pack-split` 在沒有 PyYAML 的環境裡（出貨映像不會遇到）`validation-report.json` 仍是 `0644`。目錄旗標給 `-` 時 `0` → `2`（以前會建出名為 `-` 的目錄）；`rule-pack-split` 的 `validation-report.json` 由 `0644` 改為 `0600`；非 root 執行、既有輸出檔屬於別的使用者而可寫時 `2` → `0`（以前內容寫入後 chmod 失敗、後面的檔不寫）；既有輸出檔是 symlink、或屬於別的使用者時，不再把目標改成 `0600`；既有路徑是沒有 reader 的 FIFO 時由卡住改為 `2`；寫入途中出錯（例如磁碟滿）時留下 `0600` 的空檔，以前留下前半段。
  - 2026-11-20（[#4085](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4085)；owner 2026-11-18 的分類規則：工具會讀回的輸出是生成物）：`init` 寫進 `-o` 的檔（conf.d 檔除外）由 operator 輸出改為生成物：能取代的檔逐檔原子取代，不能的就地寫入（見本條後段）。新檔一律 `0644`、不讀 umask（以前 `0600`）；重寫既有檔時只保留擁有者的執行位（`0755` 或 `0644`），經 symlink 寫入的目標亦同；屬於別的使用者的檔不改權限。取代是逐檔的、不是整次重跑的回復：`--force` 重跑寫到一半失敗（例如磁碟滿）時，被原子取代的檔不是上一次的完整內容就是這一次的完整內容（失敗點之前的檔已是新的、`.da-init.yaml` 還是舊的），不會是空檔或半份（以前失敗的那個檔被清空）；下面列的就地寫入退路不在此限。既有路徑是 FIFO、裝置（含指向 `/dev/null` 的 symlink）、目錄，或本行程的 stdin／stdout／stderr（`init -o D … > D/<init 的檔>`）時結束碼 `2`，而且是在寫任何檔（含 conf.d）之前拒絕，樹維持原樣（裝置與標準串流以前是 `0`；stdout 那種會把摘要與檔案內容混進同一個檔）。既有檔有多個 hard link、或所在目錄不可寫時，改為就地寫入並在 stderr 印一行 `WARN`，結束碼仍是 `0`；屬於別的使用者而可寫的檔同樣就地寫入、結束碼 `0`，印兩行 `WARN`（不能原子取代、權限設不了）；帶有取代後保不住的延伸屬性（ACL、安全標籤、`user.*`）的檔亦是就地寫入加一行 `WARN`。就地寫入中途失敗時留下的是前半段（operator 輸出時是空檔）。原子取代的檔沿用舊檔的群組；執行者不屬於那個群組時設不了，群組改為新建檔的群組（執行者的主要群組，或 setgid 目錄的群組），不印 `WARN`。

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
| `2` | 參數錯誤、連不上 Prometheus，或 `--config-dir` 裡有[讀不了的檔或目錄](#confd-refusal) |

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
| 告警規則 | 哪些規則能自動轉換，以及建議的預設閾值 |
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

⚠️ v2.9.0 映像的 `--rule-files` 只收一個值，而且要給加引號的萬用字元（例如 `'rules/*.yaml'`），不能給目錄；它也不檢查租戶名稱。<!-- image-caveat: v2.9.0 -->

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

⚠️ v2.9.0 映像的 `migrate` 是舊的做法：把規則改寫成平台的閾值鍵，選項也不同。 <!-- image-caveat: v2.9.0 -->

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
| `--silent-mode {warning\|critical\|all\|disable}` | 哪些嚴重度只記錄、不通知。disable 等於不設 | — |
| `--severity-dedup {enable\|disable}` | critical 觸發時是否壓掉同一個 warning 的通知 | `enable` |
| `--routing-receiver <ADDR>` | 通知要送到哪裡：網址，或以逗號分隔的 email | — |
| `--routing-receiver-type {webhook\|email\|slack\|teams\|rocketchat\|pagerduty}` | 通知方式 | `webhook` |
| `--routing-smarthost <HOST:PORT>` | 寄 email 用的 SMTP 伺服器，例如 smtp.example.com:587 | — |
| `--routing-group-by <LIST>` | 依哪些 label 合併通知，以逗號分隔 | — |
| `--routing-group-wait <DURATION>` | 第一次通知前等多久，5s 到 5m | — |
| `--routing-group-interval <DURATION>` | 同一組有新告警時，隔多久再通知，5s 到 5m | — |
| `--routing-repeat-interval <DURATION>` | 告警沒解除時，隔多久重複通知，1m 到 72h | — |
| `--profile <NAME>` | 引用這個設定檔範本（profile），只寫出和它不同的值 | — |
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
| `2` | 參數有問題、不支援的 `--db`、租戶 ID 不合法、產生的設定沒通過檢查，或寫不進輸出目錄。都不會寫檔 |

⚠️ v2.9.0 映像不檢查租戶 ID，檔案也直接寫在 `-o` 底下，不是草稿目錄。 <!-- image-caveat: v2.9.0 -->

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

- 檔案會先全部讀過。任何一個不是合法的 JSON，就一個都不匯入。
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
| `2` | 參數有問題、檔案讀不了，或 `kubectl` 執行失敗 |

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
| `2` | 參數有問題、給了選項卻沒給 `--tenants`，或 conf.d 裡有[讀不了的檔或目錄](#confd-refusal) |

⚠️ v2.9.0 映像的 `init` 產生的是舊的部署方式，也沒有 `--custom-alert-rules`，見[部署頁開頭的說明](integration/gitops-deployment.md)。 <!-- image-caveat: v2.9.0 -->

---

### Validate — commit／PR 前驗 schema、路由、基數、政策

#### lint

檢查租戶自訂的 Prometheus 規則檔是否符合平台政策。規則上線前，放在 CI 裡擋不合規的寫法。政策的內容與每條規則的理由，見[自訂規則治理](custom-rule-governance.md#41-deny-list-規則)。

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
| `--ci` | 有 ERROR 時結束碼是 1，一個檔都沒選到時是 2。沒帶時兩者都是 0 | — |
| `--exclude <GLOB>` | 不讀符合的檔，可重複指定。不含 / 時比對檔名，含 / 時比對相對於所給目錄的路徑 | — |
| `--migrated` | 檢查的是 migrate 的產出，告警可以帶 `da_migrated`。不能與 `--rule-pack-dir` 一起用 | — |

<!-- DATOOLS_ARGS_END -->

規則檔照 `<目錄>/<租戶>/` 放，目錄名就是這些規則所屬的租戶。接受三種檔：Prometheus 規則檔、含規則的 ConfigMap、PrometheusRule。

**檢查什麼**

| 項目 | 要求 |
|------|------|
| 租戶隔離 | 每個 selector 都寫 `tenant="<租戶>"`。指標本身沒有 `tenant` label 時（例如 kube-state-metrics），改寫 `namespace="<租戶>", tenant=""` |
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

⚠️ v2.9.0 映像沒有 `--exclude`、`--rule-pack-dir`、`--migrated`，也不檢查租戶隔離。 <!-- image-caveat: v2.9.0 -->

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
| `2` | 沒有結果：參數錯誤、輸入不能用（conf.d 的問題見[共用的拒絕](#confd-refusal)）、報告寫不出去，或讀不到平台的 Rule Pack |

⚠️ v2.9.0 映像以名稱的相似度比對，沒有 `--at`；輸入路徑不存在時仍回 `0`。 <!-- image-caveat: v2.9.0 -->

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
| `--version-check` | 同時檢查文件裡的版號是否一致，只能在 repo 裡用 | — |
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
| `versions` | 文件裡的版號不一致。有給 `--version-check` 才檢查，只能在 repo 裡用；在映像裡是 `WARN`，表示略過 |
| `policy_dsl` | 違反 `_policies` 或 `--policy-dsl` 的規則，寫法見 [`evaluate-policy`](#evaluate-policy) |
| `tenant_uniqueness` | 同一個租戶寫在兩個檔裡。exporter 會拒絕載入整份 conf.d，**所有租戶**都會失去告警 |
| `tenant_file_name` | 租戶檔的檔名不是 `<租戶 ID>.yaml`，或一個檔寫了多個租戶 |
| `root_defaults` | 根目錄 `_defaults.yaml` 的 `defaults:` 裡有巢狀的值、空值或路由設定。`defaults:` 只放閾值，路由預設寫在 `_routing_defaults:` |
| `guard_errors` | da-guard 回報 `error`，例如 exporter 讀不懂的閾值。各種問題的意思見 [`guard`](#guard) |
| `no_alert` | 閾值有送出，但平台的告警都沒用到它，通常是名稱拼錯。最多是 `WARN`；只有你自己的規則會用到時可以不理 |
| `platform_defaults` | 只是說明，列出平台預設啟用的閾值在這份 conf.d 裡怎麼處理，見下方「平台預設的閾值」 |
| `tier_inversion` | 租戶實際拿到的 critical 閾值沒有比 warning 嚴格，warning 會一直被靜音 |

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

⚠️ v2.9.0 映像沒有 `--strict` 與 `--lint-policy`，自訂規則的政策也從 `--policy` 讀。它只有 `yaml_syntax`、`schema`、`routes`、`policy`、`custom_rules`、`profiles`、`policy_dsl` 與 `versions`，不檢查上面的其他項目。 <!-- image-caveat: v2.9.0 -->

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

⚠️ v2.9.0 映像只比較各租戶檔自己寫的值，平台檔只列檔名；沒有 `--at`，JSON 的結構也不同。 <!-- image-caveat: v2.9.0 -->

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
| `2` | 沒有比較：參數錯誤、目錄不能用（見[共用的拒絕](#confd-refusal)）、找不到 da-guard，或 operator 模式下 `kubectl` 失敗 |

⚠️ v2.9.0 映像只比較頂層的檔，子目錄的差異不會報出來。 <!-- image-caveat: v2.9.0 -->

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
| `2` | 沒有評估：參數錯誤、規則寫錯、規則檔或 conf.d 不能用（見[共用的拒絕](#confd-refusal)），或找不到 da-guard |

⚠️ v2.9.0 映像會跳過寫錯的規則，仍然顯示通過。 <!-- image-caveat: v2.9.0 -->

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
| `2` | 沒有評估：參數錯誤、conf.d 不能用（見[共用的拒絕](#confd-refusal)）、連不到 OPA 或它執行失敗、找不到 `<package>.violations`，或回傳的格式不對 |

⚠️ v2.9.0 映像在連不到 OPA 或找不到 `violations` 時仍然顯示通過，帶 `--ci` 也一樣；它也沒有 `--at`。 <!-- image-caveat: v2.9.0 -->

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

閾值一律用現行名稱列出；設定裡寫舊名稱時，請以現行名稱查找。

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

⚠️ v2.9.0 映像只有 `defaults-impact`，沒有結束碼 3 與 4，會自己檢查部分路由設定；`--scope` 從工作目錄算起，`--cardinality-limit` 預設不檢查。<!-- image-caveat: v2.9.0 -->

**內部子命令**

`da-guard` 還有一些只給平台工具呼叫的子命令，`da-tools guard` 不會轉發，格式也可能隨版本改變：

| 子命令 | 使用者 |
|---|---|
| `write` | 所有會修改 `conf.d/` 的工具；整批檢查通過才寫入 |
| `parse-tree` | 讀取 `conf.d/` 的工具 |
| `key-verdict` | `explain-keys`、`validate-config`、`generate-routes` |
| `key-refs` | `deprecate` |
| `key-spellings`、`threshold-values` | 比對鍵名與閾值的檢查工具 |
| `compile-custom-alerts` | [`compile-custom-alerts`](#compile-custom-alerts) |

用法看 `da-guard <子命令> -h`，格式定義在 [`cmd/da-guard`](https://github.com/vencil/Dynamic-Alerting-Integrations/tree/main/components/threshold-exporter/app/cmd/da-guard) 的原始碼。

---

### Cutover — 影子監控 → 正式切換

#### validate

比對一個租戶搬移前後的告警：舊規則與 [`migrate`](#migrate) 產出的規則，是否在同樣的時候響。用來判斷能不能切換。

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
| `2` | 參數或對照檔有問題、Prometheus 查詢失敗、規則沒有載入，或加上租戶條件後選不到資料。`--watch` 時也會直接停止 |

⚠️ v2.9.0 映像的 `validate` 是舊的做法：比對數值，選項與結束碼都不同。 <!-- image-caveat: v2.9.0 -->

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
| `HIGH` | 原本不會超標、改了之後會；超標次數變化超過 50%；新啟用的閾值有 10% 以上的時間超標；或新值寫錯，告警會停掉 |
| `MEDIUM` | 超標次數變化超過 20%；停用閾值；或新啟用的閾值有超標，但不到 10% |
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
| `2` | 參數有問題、[conf.d 讀不了](#confd-refusal)、寫不進輸出檔、連不上 Prometheus，或有任何一項查詢失敗 |

`--skip-if-unavailable` 只把「連不上 Prometheus」改成 `0`，其他錯誤不變。

⚠️ v2.9.0 映像查的是用鍵名猜出來的指標，約一半的閾值會查錯，結果不能當作依據。 <!-- image-caveat: v2.9.0 -->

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
| `2` | 參數或輸入檔有問題、[conf.d 讀不了](#confd-refusal)或不能寫，或連不上叢集或 Prometheus |

⚠️ v2.9.0 映像的 `cutover` 會刪除 `prometheus-rules-old` ConfigMap，裡面其他租戶的舊規則也會一起消失，而且不會切換路由。不要使用。 <!-- image-caveat: v2.9.0 -->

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

⚠️ v2.9.0 映像不看租戶宣告了什麼，非 MariaDB 租戶一律回 `status: error`；它也只查與租戶同名的 namespace，不分叢集。 <!-- image-caveat: v2.9.0 -->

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
| `2` | 沒辦法檢查完：參數錯誤、Prometheus 查詢失敗、缺少 `kubectl` 或它沒有回應、`--cluster` 不是該租戶的叢集、`--config-dir` 讀不了或裡面沒有這個租戶（見[共用的拒絕](#confd-refusal)） |

Prometheus 查詢失敗時 stdout 仍有一份 `status: error` 的 JSON；其他結束碼 `2` 的 stdout 是空的，原因在 stderr。

⚠️ v2.9.0 映像不分結束碼，有問題也回 `0`，請讀輸出的 `status`。 <!-- image-caveat: v2.9.0 -->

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

⚠️ v2.9.0 映像不分結束碼，有問題也回 `0`，也沒有 `unchecked` 狀態，請讀各租戶的 `status`。 <!-- image-caveat: v2.9.0 -->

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
- `cpu`、`memory`、`disk_io` 查的是**與租戶 ID 同名的 namespace**。租戶的 Pod 放在別的 namespace 時，這三項沒有資料。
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

⚠️ v2.9.0 映像印出的 `patch-config` 建議，key 名稱與單位有錯，不要照抄。 <!-- image-caveat: v2.9.0 -->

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

⚠️ v2.9.0 映像的 `patch-config` 是直接改叢集裡的 ConfigMap，沒有 `--config-dir`。 <!-- image-caveat: v2.9.0 -->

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
| `2` | 參數錯誤、conf.d 有問題（見[共用的拒絕](#confd-refusal)），或有 key 沒查到。部分沒查到時，報告照樣印出，`--json` 的 `status` 是 `partial`；全部沒查到時，`--json` 不輸出 |

⚠️ v2.9.0 映像不分叢集計算，查詢失敗時結束碼仍是 `0`。 <!-- image-caveat: v2.9.0 -->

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
| `2` | 參數錯誤、conf.d 有問題（見[共用的拒絕](#confd-refusal)），或有 key 沒查到 |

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
| `2` | 參數錯誤、租戶不存在、conf.d 有問題（見[共用的拒絕](#confd-refusal)）、policy 檔不能用，或 `--trace` 時沒有 `amtool` |

⚠️ v2.9.0 映像沒有 `amtool`，也沒有 `--label`、`--base-config` 與 `--policy`。 <!-- image-caveat: v2.9.0 -->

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
| `2` | 參數錯誤、租戶不存在、conf.d 有問題（見[共用的拒絕](#confd-refusal)）、預期檔不能用，或找不到 da-guard |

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
- 「critical 響了就不送同一件事的 warning」的抑制規則由工具產生，不要自己寫一份。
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
| 違反網域政策、你的設定沒接上心跳收件者、會叫醒人的自訂告警沒有路由可送 | 加了 `--strict` 才擋 |

⛔ 第三列在其他模式只印 `WARN` 或 `ERROR`，通常仍會產出：收件者寫錯的租戶會被略過、明文憑證會原樣寫進產物。只有略過之後什麼都不剩時，才會以 `1` 結束。所以產出之前一定要先跑 `--validate --strict`。

**常見的 `WARN`**

| 內容 | 意思與處理 |
|------|------------|
| `the root route's receiver … has no integration` | 沒有路由接走的告警不會通知任何人。替最上層的收件者接上通知方式 |
| `'watchdog-heartbeat' receiver has no integration` | 監控整個掛掉時沒有人會知道，見[設定外部心跳](integration/alerting-plane-self-liveness.md#1-設定外部心跳) |
| `page-mode custom alert(s) … get no delivery route` | 這個租戶有自訂告警，但沒有 `_routing`，告警送不出去 |
| `… is ignored`、`is not read …` | 寫了但沒有作用，多半是寫錯位置或拼錯 |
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

⚠️ v2.9.0 映像差異很大：沒有 `--output-alertmanager`、`--findings-json` 與 `--secret-mounts-out`，不讀子目錄，多數問題不會擋，`--apply` 會清掉你自己的路由。請用較新的映像。 <!-- image-caveat: v2.9.0 -->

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
| `2` | 參數錯誤、找不到指定的快照、目錄不能用、找不到 da-guard，或 conf.d 有檔讀不了（[逐條點名](#confd-refusal)）。什麼都不寫 |

訊息說 `.da-history/snap-<id>/` 裡有 `left by a snapshot that did not finish` 的檔時，是上一次快照寫到一半留下的：移走該目錄再重跑。其他點名這個路徑的訊息（例如不是目錄、列不出內容）是別的問題，先看清楚裡面是什麼，不要直接刪。

⚠️ v2.9.0 映像只記 conf.d 頂層的檔，子目錄的變更不會進快照。不要和新版混用同一份歷史。 <!-- image-caveat: v2.9.0 -->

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
| `2` | 沒有結論：參數錯誤、目錄不能用、找不到 da-guard，或 conf.d 有檔讀不了（[逐條點名](#confd-refusal)）。stdout 是空的，原因在 stderr |

⚠️ v2.9.0 映像只看 conf.d 頂層，另有已移除的 `repo` 與 `sidecar` 子命令，不要使用。 <!-- image-caveat: v2.9.0 -->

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

寫入被擋下時 API 使用者會看到什麼，見 [Tenant API 硬化 §3.9](api/tenant-api-hardening.md#39-每筆寫入先問產生器容器2903)。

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

chart 的預設資源與期限支援的 conf.d 規模是 **2500 個租戶**。更大的樹要一起調高容器資源（chart 的 `generator.resources`）與 `--memory-limit-bytes`。chart 沒有後者的設定值，要自己修改容器參數。

| 告警 | 意思 | 怎麼辦 |
|------|------|--------|
| `GeneratorTreeNearSupportedSize` | 租戶數超過支援規模的 80% | 在超過之前，照上一段調高資源與 `--memory-limit-bytes` |
| `GeneratorJudgementNearDeadline` | 最近一次判定用掉一半以上的時間 | 多給 CPU；用 `da_generator_queue_depth` 看是不是寫入在排隊 |
| `GeneratorJudgementMemoryNearLimit` | 判定的記憶體接近上限 | 照上一段調高 `--memory-limit-bytes` 與容器記憶體 |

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

⚠️ v2.9.0 映像沒有這個命令。 <!-- image-caveat: v2.9.0 -->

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

⚠️ v2.9.0 映像沒有這個命令。 <!-- image-caveat: v2.9.0 -->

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
| `2` | **什麼都沒驗**：參數錯誤、目錄不能用、找不到 da-guard，或 conf.d 有檔讀不了（[逐條點名](#confd-refusal)）。修正後重跑，不要據此決定退回 |

⚠️ v2.9.0 映像的 `1` 與 `2` 意義相反：`2` 是驗證失敗，`1` 是參數或環境錯誤。 <!-- image-caveat: v2.9.0 -->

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

- 平台的規則包目錄用 `--rule-pack-dir`，它只接受 `rule-pack-*.yaml`。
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

⚠️ v2.9.0 映像沒有 `--rule-pack-dir` 與 `--exclude`，請改用 `--rule-source`。 <!-- image-caveat: v2.9.0 -->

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
| `--kustomize` | 一併產生 `kustomization.yaml`，要搭配 `--output-dir` | — |
| `--selector-label <KEY=VALUE>` | 加在產出物件上的 label，讓 Prometheus 選得到；可重複 | `release=kube-prometheus-stack` |

<!-- DATOOLS_ARGS_END -->

- 規則包目錄裡只能有規則包（`rule-pack-*.yaml`）與它的索引檔；有其他 YAML 時會以 `2` 結束。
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

⚠️ v2.9.0 映像會另外讀 conf.d，替每個租戶產生 `AlertmanagerConfig`；不要套用那些檔案。 <!-- image-caveat: v2.9.0 -->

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

⚠️ v2.9.0 映像沒有 `--secret-mounts`，而且沒有 `AlertmanagerConfig` 時反而會警告，可以忽略。 <!-- image-caveat: v2.9.0 -->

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
| `2` | 有問題，沒有寫出任何檔案，訊息會指出是哪一個 |

會以 `2` 結束的情況：

- 來源目錄不能用、裡面沒有 YAML，或有檔案不是規則也不是 Kubernetes 物件。
- 兩個來源會產生同名的物件，或名稱不合 Kubernetes 的規則。
- 同一個 ConfigMap 的兩個檔案有同名的群組。先改掉其中一個名稱。
- 輸出目錄裡有上一次留下、這次不會產生的 `da-rule-pack-*.yaml`。先移走它們。

⚠️ v2.9.0 映像會另外讀 conf.d 並產生 `AlertmanagerConfig`，沒給 `--output-dir` 時寫到 `migration-output`；產生的物件名稱也不同。改用新版重跑後，照檢核清單刪掉舊名稱的物件，否則同一批規則會載入兩次。 <!-- image-caveat: v2.9.0 -->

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

⚠️ v2.9.0 映像沒有這個命令，請用更新的映像。 <!-- image-caveat: v2.9.0 -->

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

下架 tenant 配置與相關資源。

conf.d 上有 da-guard 驗證會點名的路徑時，本工具在讀寫任何東西之前以 `2` 拒絕、逐條點名（[共用的拒絕](#confd-refusal)，[#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206)）。

**用途**：Tenant 生命週期結束時的清理。

**語法**

```bash
da-tools offboard <tenant> [options]
```

**必需參數**

| 參數 | 說明 |
|------|------|
| `<tenant>` | Tenant ID |

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--config-dir <PATH>` | 租戶配置目錄。⚠️ 預設指向 repo 內部路徑，映像裡不存在——請明確指定 | `components/threshold-exporter/config/conf.d` |
| `--execute` | **實際執行**（預設只做 Pre-check／預覽，不寫入） | false |
| `--state <PATH>` | `tenant-api state show` 印出的 JSON（`-` 讀標準輸入）：每筆 state 紀錄經 tenant-api 自己的解析函式讀過（[ADR-203](adr/203-conf-d-is-parsed-once.md) §12）。用來列出群組成員、views 的 `filters`、federation 子集對這個租戶的引用（[#2883](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2883)）。舊的輸入（存下的 ConfigMap）拒收並附取得 JSON 的指令。檔只讀一次：路徑必須是一般檔案（目錄、`<(...)` 這類 FIFO 都是結束碼 `2`，改用 `-` 從管線讀）、內容必須是 UTF-8；`--state ''` 是結束碼 `2`，不再當成沒給（⚠️ Breaking，[#3797](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3797)） | — |
| `--skip-state-check` | state store 引用無法判定時仍允許 `--execute`：沒給 `--state`，或用到的紀錄（groups、views、該租戶的 subset）tenant-api 無法使用（JSON 裡帶 `problem`） | false |

不帶 `--execute` 就是預覽，不需要另外的 dry-run 旗標。

**輸出**

Pre-check 報告：租戶檔的位置、有沒有跨檔案引用這個租戶、它已設定的指標。無法解析的設定檔會被點名，並讓 pre-check 判定失敗（跨檔案引用檢查看不到那份檔的內容）。帶 `--execute` 時刪除宣告這個租戶的每一個租戶檔，任何深度（exporter 遞迴讀整棵樹：`<config-dir>/<tenant>.yaml`、`team-eu/<tenant>.yaml` 都算；同一租戶另由 `<tenant>.yml` 或別的租戶檔宣告時一併刪除，否則 exporter 仍從那個檔服務它；`_` 開頭的平台檔、子目錄的 `_defaults.yaml`、以及檔名帶著租戶 id 卻沒宣告它的檔都不刪，只算跨檔案引用）——不是工具自己刪，而是一批交給 [`da-guard write`](#guard) 的 `delete` 項目（[ADR-203](adr/203-conf-d-is-parsed-once.md) §2：只有 Go 寫 conf.d，#3206）：它把每個檔當成搬移的來源判（一般檔、不是 symlink、有讀取端、parse-tree 讀得了），並以拿掉它們之後的整棵樹判一次（樹不能變壞），被拒時逐條點名、結束碼 `2`、什麼都不刪。pre-check（有沒有 `--execute` 都一樣）的判定包含同一批的 `--dry-run`，被拒同樣是 `2`，「✅ Pre-check 通過」只在它也通過後才印。**不會備份**（請先自行備份，或靠 git 還原），也**不會**動 Recording／Alert 規則（清理規則的選項尚未實作）；最後提示要一併清掉 Alertmanager 裡 `tenant=<tenant>` 的路由設定。

群組、views、federation 子集存在 tenant-api 的 state store，不在 conf.d；conf.d 裡若還留著 `_groups.yaml` 等舊檔，只印 ⚠️ 說明已不再被讀，不拿它當答案。有 `--state` 時列出 state store 裡的引用與要呼叫的 tenant-api API；conf.d 殘留的舊檔若 state store 沒有對應紀錄，tenant-api 下次開機會匯入它，所以其中的引用也一併列出（例如以 `DELETE /api/v1/groups/{id}/members/{tenant}` 移除成員；租戶是群組唯一的成員時改為刪除整個群組，[#4839](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4839)），工具本身不寫 state store；AccountID 配發只列為資訊（永不回收）。沒給 `--state`，或用到的紀錄（groups、views、該租戶的 subset）帶 `problem`（tenant-api 無法使用，點名該紀錄與原因；絕不當成空）時，這一項標為「未判定」，`--execute` 需另加 `--skip-state-check` 才會執行。聯邦白名單與 AccountID 帳本不在判定範圍內，帶 `problem` 不擋下架。

**範例**

```bash
# 預設只做 Pre-check（不寫入）
da-tools offboard db-old --config-dir ./conf.d
# 實際執行下架（先取得 tenant-api 讀出的 state 給 --state）
kubectl -n tenant-api exec deploy/tenant-api -c tenant-api -- tenant-api state show > state.json
# 從備份：docker run -i --rm <部署中的 tenant-api 映像> state show --from - < backup.yaml > state.json
da-tools offboard db-old --config-dir ./conf.d --state state.json --execute
```

**讀法（ADR-203 §2，#2906）**：哪些檔、每個檔的內容（含跨檔案引用的比對）一律取自 `da-guard parse-tree`（yaml.v3 的讀法）。要刪的檔是任何深度的租戶檔裡 `tenants:` 宣告了這個 tenant 的每一個，而且每一個都恰好只宣告這個 tenant；任何一個另宣告了別的租戶，pre-check 不通過（刪檔會連帶下架別人），一個都不刪。parse-tree 讀不了的檔具名、擋下 `--execute`。找不到可用的 da-guard 結束碼 `2`。

**結束碼**

| 代碼 | 說明 |
|------|------|
| `0` | 成功：pre-check 通過或只有警告（例如跨檔案引用），兩者都包含 `da-guard write --dry-run` 判同一批也通過；帶 `--execute` 時已刪除租戶檔（da-guard write 判定時檔已不在、沒有刪任何檔是 `2`） |
| `1` | pre-check 未通過（沒有任何租戶檔宣告這個租戶——檔名是它卻沒宣告它的檔會點名「`<path>` 檔名是 `<tenant>` 但沒宣告它（宣告了 …）」，都沒有時是「找不到設定檔案」；或要刪的檔另宣告了別的租戶，報告點名該檔），不論有沒有 `--execute`；或 I/O 失敗（#2179）。conf.d 上有 parse-tree 讀不了的路徑時不到這一步：pre-check 之前就以 `2` 拒絕（[共用的拒絕](#confd-refusal)，#3206） |
| `2` | 呼叫端錯誤：argparse 拒絕的參數（缺 tenant 位置參數、未知旗標）；`--config-dir`（給的值或預設值）不是可用的目錄——不存在、不是目錄、進不去、列不出內容，或判定之後被改動——一行點名 `--config-dir`，什麼都不讀不刪（[#3902](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3902)；空字串以前被當成目前目錄）；`<tenant>` 不合 ADR-202 的租戶 id 規則（點名規則，什麼都不讀不刪）；`--state` 讀不了、不是 `tenant-api state show` 的 JSON（不認得的 `schema`、舊的 ConfigMap／state 目錄輸入）、沒有任何紀錄，或含有不是 tenant-api state 紀錄的 key；帶 `--execute` 卻沒有 `--state`、或用到的紀錄帶 `problem`，又沒有 `--skip-state-check`；`da-guard write` 拒刪，不論有沒有 `--execute`（設定檔是 symlink、拿掉後樹變壞……，stderr 逐條點名，什麼都不刪；pre-check 報告照印，但不印「通過」）；找不到可用的 da-guard |

---

#### deprecate

下架指標：從 `defaults:`／`optional_overrides:`／租戶檔移除 `<m>`、`<m>_critical`、`custom_<m>`、`custom_<m>_critical`；租戶平面另含這四個名字的維度鍵 `<名字>{…}`。

conf.d 上有 da-guard 驗證會點名的路徑時，本工具在讀寫任何東西之前以 `2` 拒絕、逐條點名（[共用的拒絕](#confd-refusal)，[#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206)）。這包括只因為本輪要刪的 key 才被 exporter 丟掉的載體（例如 `defaults:` 裡的 `old_metric: disable`）：本工具不再替這種樹修復，先手動修好那個檔再跑。`--subtree` 也一樣：它以 `--config-dir` 那整棵樹的索引判，子樹外的路徑同樣會讓它拒絕；子樹載體合法的字串值不受影響。

**用途**：逐步淘汰舊指標；維護版本相容性。

**語法**

```bash
da-tools deprecate <metric_keys...> [options]
```

**必需參數**

| 參數 | 說明 |
|------|------|
| `<metric_keys...>` | 一個或多個 metric key（空格分隔） |

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--config-dir <PATH>` | 租戶配置目錄。⚠️ 預設指向 repo 內部路徑，映像裡不存在——請明確指定 | `components/threshold-exporter/config/conf.d` |
| `--execute` | **實際執行**（預設只做 Pre-check／預覽，不寫入） | false |
| `--subtree <DIR>` | 只處理 `--config-dir` 底下的這個子樹：相對 `--config-dir` 的路徑（例如 `team`、`team/db`），必須是 exporter 會走進的目錄；絕對路徑、含 `..`、不存在或不是目錄是結束碼 2。名字以 `-` 開頭時寫成 `--subtree=<名字>`。不給就是 conf.d 的 root 這一層：對這一層所有 `_` 前綴檔做載體體檢（`defaults:` 的值 exporter 讀不讀得進去，依 yaml.v3 的判定）；給了就跳過體檢（子樹平面的字串值合法且生效）。工具無法自己判斷是哪一種，預設 fail-closed。這一輪的索引一律取自 `--config-dir` 的整棵樹，共用的拒絕也以整棵樹判；寫入只在子樹裡。⚠️ Breaking（[#3902](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3902)）：取代 `--plane subtree --root-dir <root>`——以前 `--config-dir` 給子樹、`--root-dir` 給 root，現在 `--config-dir` 一律給 root（exporter 的 `-config-dir`） | （無） |

**輸出**

從 `_defaults.yaml`／`.yml` 的 `defaults:` 與 `optional_overrides:`（宣告層，只有名字），以及平面目錄下非 `_` 前綴的租戶檔刪除上述 key，逐 key 印出原值；清空的 `defaults:`／`optional_overrides:` 整個拿掉；載體沒有相關 key 時具名略過、不寫入。**不是**把值寫成 `disable`：`defaults:` 是 `map[string]float64`，字串會讓 exporter 丟掉整份 root 載體（[#1787](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1787)）。載體體檢（見 `--subtree`）發現 exporter 讀不進去的檔時整輪降級為預覽：不寫入、rc 1。讀法與寫入前確認（[ADR-203](adr/203-conf-d-is-parsed-once.md) §2，#2906）：哪些檔、每個檔的內容、要刪哪些 key 一律取自 `da-guard parse-tree`（載體體檢依 yaml.v3 讀出的型別判：`!!int`／`!!float` 讀得進去，`!!null` 只警告，其他整份丟；parse-tree 讀不了的檔整份擋）；`--execute` 的寫入交給 `da-guard write`（[#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206)）：要寫的每一個檔（所有 metric 合併、每檔一次）一次全部交給同一次 `da-guard write`、整批判定，任何一個被拒（例如 symlink 的檔、重新輸出會改到被刪節點以外的節點）就一個位元組都不寫、rc 1、結尾逐檔具名；全部通過才寫入，寫到一半失敗（寫入錯誤、期間另一個寫者改了檔）是 rc 2，訊息列出已寫入、不會還原的檔。給了 `--subtree` 時 edit 在 `--config-dir` 那棵樹上判子樹裡的路徑（子樹載體合法的字串值照寫）。目錄另有被選的載體時，沒有讀取端讀的 defaults 拼法（例如 `_defaults.yaml` 旁的 `_defaults.yml`）不寫：其中若還有該 metric 的 key 就是殘留、rc 1；`defaults:` 的空值只警告。寫入之前（預覽與 `--execute` 都一樣）先以 `da-guard key-refs` 問 exporter（[#1822](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1822)）：root 層 `_` 前綴檔在 exporter 自己的 load 的 `parse_failed`（判的是只把 root 層 `_` 檔套上本輪寫入、放進空的暫存目錄後的樣子；那一次問不到就沿用現況的答案，不放行）或 `unreadable` 裡同樣整輪降級（rc 1）；經 exporter 正規化後屬於該 metric 的 key（alias 表的 legacy 拼法、`_critical`、各種維度鍵拼法）與 canonical key 一樣列為引用、一樣移除，子目錄 `_` 檔裡的這類拼法列為殘留；da-guard 的 stderr 整份照轉（`  da-guard| ` 前綴）。`key-refs` 答不出來（含它的任何 exit 2）時印「未體檢」與原因，行為與 rc 照舊；找不到可用的 da-guard（`$DA_GUARD_BINARY` → `$PATH`）則 parse-tree 也讀不了這棵樹，結束碼 2，Step 3 另提醒檢查 alias 表的舊拼法。本工具不遞迴寫入子目錄，但完成度重掃會往下看：子樹自有 `_defaults.yaml` 與租戶檔 `tenants:` 的殘留照印出的指引對該子樹跑 `--subtree`；root 層 `_` 前綴檔的 `tenants:`／`profiles:` 區塊本工具射程外，殘留需手動移除；exporter 不讀或丟棄的區塊只警告。寫回只刪被下架的節點：其他節點、註解與每個純量的寫法照原樣，只重排版面（縮排 2 格、行尾註解前一個空格、空行可能消失）；⚠️ `optional_overrides:` 拿掉項目時整個清單重寫，清單裡的註解不保留、項目寫成雙引號字串。⚠️ NOT GUARDED：平面判定仍靠 `--subtree`（給了它就不採用 da-guard 對 `_` 前綴檔的判定）；parse-tree 讀不了、exporter 其實收的檔仍擋。

**範例**

```bash
# 下架多個指標
docker run --rm \
  --user $(id -u):$(id -g) \
  -v $(pwd)/conf.d:/etc/config:rw \
  ghcr.io/vencil/da-tools:v0.0.0-dev \
  deprecate old_metric_1 old_metric_2 \
    --config-dir /etc/config \
    --execute
```

**結束碼**

| 代碼 | 說明 |
|------|------|
| `0` | 成功 |
| `1` | 下架未完成，原因逐一印在輸出裡。⚠️ 預覽模式對同一棵樹給同一個判斷 |
| `2` | 配置目錄無效、寫回失敗（寫到一半失敗時列出已寫入的檔）、da-guard write 回呼叫錯誤，或找不到可用的 da-guard |

---

#### migrate-builtin-defaults

刪除平台內建閾值的複製品（[#3832](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3832)）。讀取端（exporter、da-guard、tenant-api）內建平台出貨即啟用的閾值之後，樹裡寫著與內建值相同數字的地方就是複製品：它把當天的數字釘住，平台之後的校準到不了。本指令找出根層 `defaults:` 與租戶檔裡的這些值，加 `--apply` 時經 `da-guard write` 刪掉；同時把用根層 `null` 或 `optional_overrides:` 列名關掉的內建鍵改寫成 `"disable"`（內建層之後這兩種寫法都關不掉它）。

判斷都來自讀取端，本指令不自己算：內建表與每個鍵在樹裡的狀態取自 `da-guard effective`；一個值算不算複製品，是把刪除套到樹的暫存複本上、比對 `da-guard served-values` 前後送出的列——刪掉會讓任何租戶送出的東西改變的值（例如蓋過子目錄值的租戶值）不刪，逐一點名。

兩種寫入都要 exporter 帶著內建表：刪掉複製品後，沒有內建表的 exporter 對那些鍵什麼都不送；已發布、沒有內建表的 exporter 讀到根層 `"disable"`，會丟掉整份根 `_defaults.yaml`，每個租戶的根層預設列一起消失。所以 `--apply` 要用 `--exporter-digest` 給每個讀這棵樹的 exporter 的內建表摘要（它的 `da_config_builtin_defaults_info{digest}`），沒給或任何一個與本指令的不同，就什麼都不寫。改寫要和升級 exporter 放在同一個變更裡做，刪除要等全部升級完（見[內建閾值的升級順序](integration/upgrade-and-rollback.md#內建閾值的升級順序)）。

寫入的檔會被 `da-guard write` 重排版面（縮排、行尾註解前的空格、空行），值與註解不變；套用前先在版本控制裡看 diff。

**語法**

```bash
da-tools migrate-builtin-defaults --config-dir <PATH> [--apply] [--exporter-digest <DIGEST> ...] [--keep <KEY> ...]
```

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--config-dir <PATH>` | conf.d 目錄（必填） | — |
| `--apply` | 寫入（預設只預覽，什麼都不寫） | false |
| `--exporter-digest <DIGEST>` | 讀這棵樹的 exporter 的內建表摘要；conf.d 供給幾個叢集就給幾次。`--apply` 有東西要寫時必填 | — |
| `--keep <KEY>` | 這個鍵的值不動（刻意釘住的數字）；可重複 | — |

**範例**

```bash
# 預覽
da-tools migrate-builtin-defaults --config-dir conf.d
# 所有叢集的 exporter 都升級完之後才刪
da-tools migrate-builtin-defaults --config-dir conf.d --apply --exporter-digest <DIGEST>
```

**結束碼**

| 代碼 | 說明 |
|------|------|
| `0` | 預覽或寫入完成。等於內建值、但刪掉會改變送出內容的值（它蓋過了別層）不是複製品，列出、不刪，不算失敗 |
| `1` | 有 exporter 摘要與本指令的內建表不同：刪除與改寫都不寫 |
| `2` | 配置目錄無效、樹讀不了、da-guard 不可用、`da-guard write` 拒絕，或 `--apply` 有東西要寫卻沒給 `--exporter-digest` |

---

### Bridge — 整合外部 Alertmanager／Federation／通知

#### test-notification

多通道通知連通性測試 — 驗證所有已配置 receiver 的可達性，報告連通性狀態。

conf.d 上有 da-guard 驗證會點名的路徑時，本工具在讀寫任何東西之前以 `2` 拒絕、逐條點名（[共用的拒絕](#confd-refusal)，[#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206)）。

受測的 receiver 取自路由產生器（`generate-routes`）解析出的每租戶 `_routing`——`_routing_defaults`（含子目錄層）、routing profile、平台檔 `tenants:` 覆蓋、子目錄裡的租戶檔都算，與產生器為各租戶產出的 receiver 一致；只測各租戶的 receiver，產生器另外產出的平台強制路由（`_routing_enforced`，NOC）receiver 不在測試範圍（[#2752](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2752)）。路由產生器在讀取階段就拒收的樹（檔案讀不到、同一租戶宣告於兩檔、routing-tree 錯誤、租戶 ID 不合法）不測任何 receiver，exit 2。⚠️ 產生器要到產出 receiver 時才拒收的情況（例如兩個 receiver 產出同一個名稱）本工具不檢查，照常測試。受測清單是產生器對每個項目（主 receiver、`overrides[i]`、`routes[i]`）的判定，本工具不另外列舉 `_routing`（[#3076](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3076)）：只送產生器實際產出的 receiver；沒產出的項目照列、不送出、算失敗——receiver **本身的設定**被產生器（`build_receiver_config`）拒收標 `INVALID_URL`／`INVALID_CONFIG`，在路由層被略過標 `NOT_RENDERED` 並附產生器的原因（例如 override 缺 `alertname`／`metric_group`、`routes[i]` 有不支援的 key，以及主 receiver 被拒收或缺少時該租戶的每個 `overrides`／`routes` 項目）。帶 `--policy` 時判定與產生器帶同一份 `--policy` 相同：`allowed_domains` 拒收的項目標 `POLICY_REFUSED`（[#3142](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3142)）。要確認產生器收不收整份設定，跑 `generate-routes --validate`。

**用法**

```bash
da-tools test-notification --config-dir <PATH> [--tenant <NAME>] [--dry-run] [--json] [--ci] [--timeout <SEC>] [--rate-limit <SEC>] [--policy <FILE>]
```

**參數**

| 參數 | 說明 | 預設值 |
|------|------|--------|
| `--config-dir` | conf.d/ 目錄路徑（必填） | - |
| `--tenant` | 只測試指定租戶（省略則測試全部） | 全部 |
| `--dry-run` | 依路由產生器的判定檢查 receiver 配置與 URL 格式、port 須在 1–65535，不實際發送（主機名編碼只在送出時檢查） | - |
| `--json` | JSON 輸出。receiver URL 是憑證欄位（Slack／Teams webhook 的路徑就是 token）：`url_tested` 只留 scheme、主機與 port，其餘印成 `<redacted>`（例如 `https://hooks.slack.com/<redacted>`）；`detail` 裡引用到的 receiver 憑證值同樣遮掉（文字輸出也是） | - |
| `--ci` | CI 模式：任一 receiver 失敗時 exit 1 | - |
| `--timeout` | 每個 receiver 的逾時秒數，連線與等待回應兩個階段都適用，任一階段逾時皆回報 `TIMEOUT`（[#2965](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2965)）。須大於 0、可帶小數，`0`、負數、`nan`、`inf` 與大於 `9223372036`（`threading.TIMEOUT_MAX`）的值以結束碼 `2` 拒絕（[#2957](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2957)） | `10` |
| `--rate-limit` | 每次測試之間的等待秒數（≥ 0，可帶小數；`0` = 不等待；負數、`nan`、`inf` 回 `2`） | `0.5` |
| `--policy <FILE>` | 部署端 policy 檔（與 `generate-routes --policy` 同一份，由同一個 resolver 讀，[#3142](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3142)）：`allowed_domains` 拒收的 receiver 不送出、標 `POLICY_REFUSED`、算失敗；檔案不可用或 `min_generator_version` 比本工具新時結束碼 `2`（`--json` 時 stdout 為空（[#3558](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3558)））。沒帶時不套用 allowlist，stderr 印一行 `NOTICE`，結束碼不變；`--json` 的 `policy_applied` 標明有沒有套用 | （不套用） |

**支援的 Receiver 類型**

`webhook`、`slack`、`teams`、`pagerduty`、`rocketchat`、`email`（SMTP 連通性檢查）

**狀態**

每個 receiver 的測試結果標成下列其中一種（文字輸出的狀態欄、`--json` 的 `status`）。只有 `OK` 與 `DRY_RUN` 算通過、`SKIPPED` 另計，其餘都算失敗。連線階段的錯誤依例外型別分類，不比對錯誤訊息（[#2995](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2995)）。

| 狀態 | 意義 |
|------|------|
| `OK` | receiver 回了成功的 HTTP 回應 |
| `DRY_RUN` | `--dry-run`：路由產生器產出這個 receiver、port 在 1–65535，未實際連線。主機名能否編碼（IDNA）只在送出時檢查，乾跑不涵蓋 |
| `SKIPPED` | 沒有可測的 URL（例如 `email`） |
| `TIMEOUT` | 連線或等待回應超過 `--timeout` |
| `CONNECTION_REFUSED` | 對端拒絕連線（埠上沒有服務，或被防火牆以 RST 拒絕） |
| `CONNECTION_ERROR` | 其他連線錯誤：DNS 解析失敗、連線被重置、收下請求後不回應就關線、網路不可達。經 HTTPS proxy 時 CONNECT 失敗，detail 前綴 `via proxy: `，表示失敗的是 proxy 這一段 |
| `TLS_ERROR` | TLS 錯誤：憑證驗證失敗、https 連到純 http 埠、握手失敗 |
| `AUTH_ERROR` | HTTP `401`／`403` |
| `HTTP_ERROR` | 其他 HTTP 錯誤狀態碼，或回應格式錯誤、被截斷（detail 以 `malformed response:` 開頭） |
| `INVALID_URL` | receiver 本身的設定被路由產生器（`build_receiver_config`）以 URL 欄位（email 為 `smarthost`）有給但格式不合或不是字串拒收、port 不在 1–65535，或送出時主機名無法編碼、URL 被拒（未送出任何請求） |
| `INVALID_CONFIG` | receiver 本身的設定被路由產生器（`build_receiver_config`）以其他原因拒收（例如缺必填欄位——URL 欄位缺鍵、空字串或 null 也算、`type` 不認得、選填欄位型別不對；項目或租戶沒寫 `receiver`、`receiver` 不是物件也算），與產生器的判定一致 |
| `POLICY_REFUSED` | `--policy` 的 `allowed_domains` 拒收這個 receiver（host 不在清單內），產生器不產出它，未送出任何請求；detail 是產生器的原因加上修法（把 host 加進 `--policy` 檔的 `allowed_domains`，或修正租戶的 receiver URL）。主 receiver 被拒收時，該租戶的子項目標 `NOT_RENDERED`（[#3142](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3142)） |
| `NOT_RENDERED` | 路由產生器在路由層略過這個項目，Alertmanager 不會有它（未送出任何請求）：`overrides[i]`／`routes[i]` 本身不合格（例如缺 matcher、有不支援的 key、不是 mapping），或該租戶的主 receiver 沒產出、子項目一個都不產出。detail 是產生器自己的原因；主 receiver 沒產出時，本身另有缺陷的子項目也只報這個原因（`NOT_RENDERED`），修好主 receiver 後才會看到它自己的問題；`overrides`／`routes` 不是清單時標在 `<tenant>-overrides`／`<tenant>-routes`（[#3076](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3076)） |

`TIMEOUT`、`CONNECTION_REFUSED`、`CONNECTION_ERROR`、`TLS_ERROR` 的 detail 截在 80 字元（含 `via proxy: ` 前綴），較長的錯誤訊息會被切掉。設了 `https_proxy`／`http_proxy` 時，這些狀態可能描述的是到 proxy 的那一段：proxy 的埠沒開是 `CONNECTION_REFUSED`、proxy 主機名解析失敗是 `CONNECTION_ERROR`，http receiver 經 proxy 收到的 `HTTP 502` 是 `HTTP_ERROR`；只有 HTTPS 的 CONNECT 失敗會帶 `via proxy: ` 前綴（含 proxy 回 `504 Connection Timed Out`，這時不標 `TIMEOUT`）。

**範例**

```bash
# 測試所有租戶的 receiver
da-tools test-notification --config-dir conf.d/

# 只測試特定租戶
da-tools test-notification --config-dir conf.d/ --tenant db-a

# 乾跑模式（僅驗證 URL 格式）
da-tools test-notification --config-dir conf.d/ --dry-run

# CI gate
da-tools test-notification --config-dir conf.d/ --ci
```

**結束碼**

| 代碼 | 說明 |
|------|------|
| `0` | 所有 receiver 連通正常（或非 CI 模式） |
| `1` | CI 模式：任一 receiver 失敗（連通失敗、receiver 設定無效或 URL 不合法、產生器不產出的項目 `NOT_RENDERED`、`--policy` 拒收的 `POLICY_REFUSED` 都算，`--dry-run` 不連線時也一樣）。非 CI 模式一律 `0`，但 `--json` 的 `status` 與文字報告的 `Overall` 同樣依失敗與否標 `fail`／`FAIL` |
| `2` | 呼叫端錯誤：`--config-dir` 底下有檔案讀不到（內容不是 UTF-8 或不是合法 YAML；訊息指名哪一檔，#1654），或路由產生器在讀取階段拒收這棵樹（stderr 是產生器自己的拒收訊息；#2752；`--json` 時 stdout 為空，⚠️ Breaking，[#3617](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3617)：先前印 `status: caller_error`、`reason: routing_tree_refused`）；`--policy` 不可用或 `min_generator_version` 比本工具新（原因只在 stderr，`--json` 時 stdout 為空，#3142） |

#### byo-check

自動化 BYO Prometheus & Alertmanager 整合驗證（取代手動 curl + jq 步驟）。

**用途**：驗證 BYO 環境的 tenant label injection、threshold-exporter scrape、Rule Pack 載入、Alertmanager 路由配置。

**語法**

```bash
da-tools byo-check <target> [options]
```

**必需參數**

| 參數 | 說明 | 可選值 |
|------|------|--------|
| `<target>` | 驗證目標 | `prometheus` / `alertmanager` / `all` |

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--prometheus <URL>` | Prometheus Query API URL | `http://localhost:9090` |
| `--alertmanager <URL>` | Alertmanager API URL | `http://localhost:9093` |
| `--json` | JSON 結構化輸出（CI 用） | false |

**檢查項目**

| Target | 檢查 |
|--------|------|
| `prometheus` | 連線健康、叢集身分（`cluster_identity`：這台 Prometheus 載入的設定裡 `global.external_labels.da_cluster` 有值，[ADR-401](adr/401-multi-cluster-deployment.md)；沒有值就失敗，設定讀不到是呼叫端錯誤；端點回 HTTP 404、也就是查詢層如 Thanos Querier 時列為 skip，改用 `federation-check edge` 檢查後面的每台 Prometheus，未對真的 Thanos 量過；VictoriaMetrics 沒有這份設定，改看每筆 `up` 有沒有 `da_cluster`：有缺就失敗，一筆 `up` 都沒有、或有多個叢集是警告。⚠️ v2.9.0 映像把 VictoriaMetrics 當成設定讀不到 <!-- image-caveat: v2.9.0 -->）、external labels 沒有 `tenant`（`external_labels_tenant`，[#4434](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4434)：有值就失敗；設定讀不到時不列這一項）、抓租戶 exporter 的 job 有丟掉平台專用的序列名稱（`reserved_series`，[#5140](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5140)：沒丟就失敗；判斷名為 `tenant-exporters` 或在設定裡寫明 `tenant` 的 job，但不含 `metrics_path` 結尾是 `/federate`、`/probe`（relabel 沒有改寫 `__metrics_path__` 時）與以 node 探索的；`tenant` 由 `labelmap`、`file_sd` 或 exporter 帶進來的要自己確認）、tenant label injection（Step 1）、threshold-exporter scrape（Step 2）、Rule Pack 載入（Step 3）、Recording rules 產出、vector matching、有閾值的租戶都有 `tenant_metadata_info`（`step7_tenant_metadata`：缺了就失敗，那個租戶的 Kubernetes 告警不會響） |
| `alertmanager` | 連線就緒、tenant routing、inhibit_rules、active alerts、silences |

只有 `✗` 會讓結果失敗，`⚠` 不會，要自己逐項看。`prometheus` 的這幾項意思如下：

| 檢查項 | 意思 |
|---|---|
| `step1_tenant_label` | `tenant-exporters` job 裡的租戶。沒有任何抓取對象，或有對象沒帶 `tenant` 標籤，就 `warn` |
| `step3c_mysql_max_connections` | mysqld_exporter 有沒有送出 `max_connections`；沒有就 `warn`，連線使用率告警不會響 |
| `step4_disk_recipe_prereq`、`step5_disk_iops_recipe_prereq` | 宣告了磁碟或磁碟讀寫告警的租戶，資料有沒有進來。只看有 Pod 在跑、且 namespace 與租戶 ID 同名的租戶，其他的不列入。沒人宣告是 `skip`；一個可看的租戶都沒有、或其中只有部分有資料是 `warn`；全部沒資料是 `fail` |
| `step6_infra_tenant_label` | cAdvisor 或 kubelet 的序列被寫上 `tenant` 就 `warn`。只抽查 `container_cpu_usage_seconds_total` 與 `kubelet_volume_stats_capacity_bytes` |
| `step8_tenant_namespace` | 有宣告的租戶，在同名的 namespace 裡有沒有 Pod。沒有就 `warn` 並列出租戶：CPU、記憶體、磁碟與 Pod 狀態告警對它們不會響。工作負載不在叢集裡的租戶可以忽略。查不到 Pod 資料是 `skip`。多叢集時在中央只看得出「至少一個叢集相符」，要在每個邊緣各跑一次 |

**範例**

```bash
da-tools byo-check prometheus --prometheus http://prometheus:9090
da-tools byo-check alertmanager --alertmanager http://alertmanager:9093
da-tools byo-check all --json
```

**結束碼**

| 代碼 | 說明 |
|------|------|
| `0` | 所有檢查通過 |
| `1` | 一項或多項檢查失敗。⚠️ **行為變更**（[#4097](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4097)）：`prometheus` 多了 `cluster_identity` 一項，沒設 `global.external_labels.da_cluster` 的 Prometheus 先前通過，現在是 `1` |
| `2` | 呼叫端錯誤：Prometheus 或 Alertmanager 連不上、query／rules／status API 呼叫失敗、回應格式不對或計數不是有限數字（該項檢查同樣列為 FAIL，但結束碼是 2 不是 1），或 argparse 拒絕的參數。每一步的查詢都算：Step 3b、E2E 的查詢失敗先前不產生檢查項；Step 4／5 的後續查詢失敗先前是 warn；Alertmanager 的 alerts／silences 讀不到先前是 warn，alerts 回應不是陣列時還判 pass；Step 3 的 rules 回 `status: error` 或缺 `groups` 先前被報成「沒有 rule group」、結束碼 1；Alertmanager 的 status 缺 `config` 或 `config.original`（AM v2 API 必填）、`config` 為 null 或不是物件、`original` 不是字串、body 不是物件時先前被報成「沒有 tenant 路由」（warn、結束碼 0）（[#3133](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3133)） |

---

#### federation-check

多叢集 Federation 整合驗證（[多叢集整合指南](integration/federation-integration.md#驗證)的檢查步驟）。

**用途**：驗證邊緣叢集 external_labels 與 federate endpoint、中央叢集 edge metrics 接收與 Recording rules、端到端跨叢集 alert 狀態。

**語法**

```bash
da-tools federation-check <target> [options]
```

**必需參數**

| 參數 | 說明 | 可選值 |
|------|------|--------|
| `<target>` | 驗證模式 | `edge` / `central` / `e2e` |

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--prometheus <URL>` | Prometheus URL（central 用於 e2e，或 edge/central 各自的端點） | `http://localhost:9090` |
| `--edge-urls <URLS>` | 逗號分隔的邊緣 Prometheus URLs（e2e 模式必需） | （無） |
| `--edge-rules <DIR>` | `rule-pack-split`（不加 `--operator`）產出的 `edge-rules/` 目錄（只用於 e2e）：每台邊緣都要載入其中全部的錄製規則且評估沒有錯誤，也不能殘留舊 pack 的 `absence` 判定，否則 `edge_rules_loaded` 判失敗。以規則名稱比對，不比對運算式 | （無） |
| `--json` | JSON 結構化輸出（CI 用） | false |

**三模式檢查內容**

| 模式 | 檢查項目 |
|------|----------|
| `edge` | Prometheus 健康、external_labels（含 cluster label）、抓租戶 exporter 的 job 有丟掉平台專用的序列名稱（`edge_reserved_series`；判斷名為 `tenant-exporters` 或在設定裡寫明 `tenant` 的 job，但不含 `metrics_path` 結尾是 `/federate`、`/probe`（relabel 沒有改寫 `__metrics_path__` 時）與以 node 探索的；`tenant` 由 `labelmap`、`file_sd` 或 exporter 帶進來的要自己確認）、tenant label、federate endpoint |
| `central` | Prometheus 健康、edge metrics 接收、threshold-exporter、Recording rules、Alert rules |
| `e2e` | 全部 edge 檢查 + 每台邊緣的 `edge_central_inputs`（邊緣載入的錄製規則讀了哪些只有中央才有的序列，中央的每個租戶在邊緣是否都有；[多叢集整合指南](integration/federation-integration.md#邊緣要從中央拉的序列)）+ central 檢查 + cross-cluster vector matching |

**範例**

```bash
da-tools federation-check edge --prometheus http://edge-prometheus:9090
da-tools federation-check central --prometheus http://central-prometheus:9090
da-tools federation-check e2e --prometheus http://central:9090 --edge-urls http://edge-1:9090,http://edge-2:9090
da-tools federation-check central --prometheus http://central:9090 --json
```

**結束碼**

| 代碼 | 說明 |
|------|------|
| `0` | 沒有檢查失敗；`warn`（例如規則還沒評估過、或有規則無法判定）不影響結束碼，自動化切換請確認 `--json` 的 `checks[].status` 都是 `pass` |
| `1` | 一項或多項檢查失敗 |
| `2` | 呼叫端錯誤：`e2e` 沒帶 `--edge-urls`、target 不是 edge／central／e2e；edge／central Prometheus 連不上、config／query／rules API 失敗、查詢回應格式不對或計數不是有限數字（該項檢查同樣列為 FAIL，但結束碼是 2 不是 1）。每一項查詢都算：central 沒有 cluster label 時的備援查詢失敗先前被當成「找不到」、結束碼 1；recording rules 與 e2e 跨叢集比對的查詢失敗先前不產生檢查項；edge 的 config API 回 `status: error` 或 `data` 缺 `yaml` 先前被報成「沒設 external_labels」、結束碼 1；central 的 alert rules 回 `status: error` 或缺 `groups` 先前被報成「0 條 alert rule」（warn、結束碼 0）（[#3133](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3133)）。`/federate` 是探測：連不上仍是 warn，不改結束碼 |

---

#### fed-key

產生 / 輪替 federation JWT 簽章金鑰（ADR-404 §Token）。

**用途**：tenant-api 用 RS256 私鑰簽 federation token，federation-gateway 用對應公鑰的 JWKS 驗章。本工具產 RSA keypair，並輸出兩個下游 artifact：私鑰 → Kubernetes Secret manifest（stdout，不落地）；公鑰 → JWKS 檔。每把公鑰的 `kid` 是它的 RFC 7638 JWK thumbprint，與 tenant-api 端算出的 `kid` header 天然一致。

**語法**

```bash
da-tools fed-key [options]
```

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--rotate` | 輪替模式：把新公鑰併入 `--existing-jwks`（舊+新並存） | false |
| `--existing-jwks <PATH>` | 要併入的現有 JWKS 檔（`--rotate` 必需） | （無） |
| `--jwks-out <PATH>` | JWKS 輸出路徑 | `./federation-jwks.json` |
| `--namespace <NS>` | Secret manifest 的 namespace；要填 tenant-api 所在的 namespace（pod 只掛得到自己 namespace 的 Secret） | `tenant-api` |
| `--secret-name <NAME>` | Secret 名稱 | `tenant-federation-signing-key` |
| `--secret-key <KEY>` | Secret 內的 data key | `federation-signing-key.pem` |
| `--key-bits <N>` | RSA modulus 大小（tenant-api 拒收 < 2048） | `2048` |

**範例**

```bash
# 首次 bootstrap：私鑰直接套用，JWKS 寫到 ./federation-jwks.json
da-tools fed-key | kubectl apply -f -

# 計畫性輪替：新公鑰併入現有 JWKS（輪替順序見 key-rotation runbook）
da-tools fed-key --rotate --existing-jwks federation-jwks.json \
  --jwks-out federation-jwks.json > new-signing-key.secret.yaml
```

> 完整輪替 / 緊急汰換流程見 [`federation-key-rotation-runbook.md`](internal/federation-key-rotation-runbook.md)。

**結束碼**

| 代碼 | 說明 |
|------|------|
| `0` | 金鑰已產生 |
| `1` | 只有未捕捉例外（traceback）會回 1——本命令沒有 violation 出口。⛔ 輸出路徑寫不進去自 #1789 起是 `2`；`--existing-jwks` 頂層不是物件（例如 JSON 陣列）自 [#3445](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3445) 起也是 `2`，都不再落在這裡 | <!-- datools-cmd-ignore: 只有 traceback 回 1，沒有出口可追 -->
| `2` | 呼叫端錯誤：`--jwks-out` 寫不進去（實測：目錄不存在）——一行 `ERROR: cannot …` 指名 `--jwks-out`，不再是 traceback（#1789）；`openssl` 不在 PATH、逾時或失敗；`--existing-jwks` 讀不到、內容讀不了（不是 UTF-8、不是合法 JSON、頂層不是物件——產生金鑰之前就以一行點名旗標與路徑，先前前兩者之一是 `unexpected internal error`，[#3445](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3445)）、不是 JWKS 文件（沒有 `keys` 陣列）或已含同一個 kid；`--rotate` 沒帶 `--existing-jwks`、`--key-bits` < 2048；stdout 是終端機（拒絕把私鑰 Secret 印到 tty，請接 `\| kubectl apply -f -`） |

---

## 環境變數

| 變數 | 用途 | 預設值 | 說明 |
|------|------|--------|------|
| `PROMETHEUS_URL` | Prometheus 端點 URL | `http://localhost:9090` | 作為 `--prometheus` 的 fallback；容器內 localhost 指向容器自己，需使用正確的網路配置。不是可用的 http(s) URL 時，會查 Prometheus 的執行在開始處以結束碼 2 點名它（見[全局選項](#全局選項)） |

| 環境 | URL |
|------|-----|
| 叢集內的 Pod | `http://prometheus.monitoring.svc.cluster.local:9090`（換成你的 Service 名稱與 namespace） |
| Docker Desktop | `http://host.docker.internal:9090` |
| Linux 上的 Docker（`--network=host`） | `http://localhost:9090` |

Prometheus 開放到叢集外時，用 HTTPS 並加上驗證。

---

## Docker 快速參考

### 作為 Kubernetes Job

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

---

## 常見問題

### Q: How to Use da-tools in CI/CD?

**A**: 使用 `--ci` flag；exit code 0 = success，非 0 = fail。詳見各命令 `--help`。

### Q: 如何指定多個 metric 用於 validate？

**A**: 不必指定 metric：`validate` 以 `--mapping` 讀 `migrate-rule` 寫的 `.migration/mapping/<tenant>.yaml`，對照裡每條告警、每組 selector 都會比（數值比對與 `prefix-mapping.yaml` 已移除，#4227）。詳見 [validate](#validate) 命令說明。

### Q: blind-spot 與 analyze-gaps 有什麼區別？

**A**:
- **blind-spot**：比對「叢集基礎設施 vs 租戶在 `_expected_exporters` 宣告的 exporter 種類」，找出有 exporter 但沒有租戶宣告那一種的盲區。
- **analyze-gaps**：比對「custom rule vs Rule Pack」，評估 Rule Pack 的涵蓋度。

兩者互補，建議遷移後同時執行。

### Q: 如何安全地執行 cutover？

**A**：`cutover` 只適用 migrate／shadow 流程（見[影子比對與切換](shadow-monitoring-sop.md)）：
1. `validate_migration --watch --auto-detect-convergence` 持續比對，收斂時產出 `cutover-readiness.json`
2. `da-tools shadow-verify convergence --readiness-json <檔>` 確認收斂
3. `da-tools cutover --readiness-json <檔> --tenant <tenant> --dry-run` 預覽會做的事
4. 拿掉 `--dry-run` 執行，再依序做它印出的 a、b、c：套用路由、確認收到告警、移除舊規則
5. `da-tools batch-diagnose` 看各租戶的健康狀態（`diagnose` 只查 MariaDB Pod，其他類型的租戶用 `check-alert` 確認）

工具沒有回退選項，回退見[影子比對與切換](shadow-monitoring-sop.md#5-回退)。

---

## 版本相容性

| da-tools 版本 | 平台版本 | 說明 |
|-------------|---------|------|
| v1.13.0 | v1.13.0 | DX Automation 工具（shadow-verify + byo-check + federation-check + grafana-import） |
| v1.12.0 | v1.12.0 | Rule Pack 擴展（JVM + Nginx） |
| v1.11.0 | v1.11.0 | Cutover + Blind-spot + Config-diff + Maintenance-scheduler |
| v1.10.0 | v1.10.0 | Generate-routes --output-configmap |

---

## 後續資源

| 文件 | 內容 |
|------|------|
| [getting-started/for-platform-engineers.md](getting-started/for-platform-engineers.md) | Platform Engineer 快速入門 |
| [migration-guide.md](migration-guide.md) | 遷移步驟詳解 |
| [troubleshooting.md](troubleshooting.md) | 故障排查 |
| [architecture-and-design.md](architecture-and-design.md) | 架構與設計原理 |
