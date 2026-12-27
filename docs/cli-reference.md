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

掃描 Prometheus 叢集的活躍 targets，與 tenant 配置交叉比對，找出盲區（叢集裡有某一種 exporter，但沒有任何租戶在 `_expected_exporters` 宣告那一種）。

conf.d 上有 da-guard 驗證會點名的路徑時，本工具在讀寫任何東西之前以 `2` 拒絕、逐條點名（[共用的拒絕](#confd-refusal)，[#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206)）。

**用途**：遷移完成後的定期健檢；確認新增 exporter 已被納管。

**語法**

```bash
da-tools blind-spot --config-dir <path> [options]
```

**必需參數**

| 參數 | 說明 |
|------|------|
| `--config-dir <PATH>` | 租戶配置目錄 |

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--exclude-jobs <LIST>` | 排除的 job 清單（逗號分隔） | （無） |
| `--json-output` | JSON 結構化輸出 | false |
| `--prometheus <URL>` | Prometheus Query API URL。沒給這個旗標時，工具在要查 Prometheus 時才讀 `$PROMETHEUS_URL`（並檢查） | `$PROMETHEUS_URL`，否則 `http://localhost:9090` |

**輸出**

以下列四部分呈現（`--json-output` 的 `status` 依序是 `covered`／`blind_spot`／`unknown_declaration`／`unrecognized`）：
- **Covered**：有租戶宣告這一種 exporter（宣告了、叢集裡沒有對應的 job 也算，例如 `nginx`、`jvm` 這兩種看不出 job 名稱的）
- **Blind Spots**：有 exporter，但沒有租戶宣告這一種
- **Unknown Declarations**：da-guard 送出的宣告不在這支工具認得的種類裡（工具與 da-guard 版本不同時才會出現——exporter 自己會拒收不認得的種類，[#4097](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4097)）；不算 covered
- **Unrecognized**：無法從 job 名稱推斷種類的 job

⚠️ 限制：叢集裡 exporter 的種類是從 job 名稱推斷的，只涵蓋資料庫類的種類。正在跑的 `nginx`、`jvm` exporter 一律歸在 **Unrecognized**，不會被報成 blind spot（沒有租戶宣告也一樣）；租戶**宣告**的 `nginx`／`jvm` 仍算 covered。刻意不加 `nginx` 這個 job 關鍵字：它會命中平台的 ingress-nginx job。

每一筆的種類在 `--json-output` 是 `kind` 欄位（原為 `db_type`）。

「有租戶宣告」指租戶的 `_expected_exporters`（一個列表）列了這一種，照 exporter 的讀法經 `da-guard served-values --config-facts` 讀出（[#4026](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4026)）：寫在租戶檔（含子目錄裡的）、根平台檔的 `tenants.<id>`、租戶綁定的 profile 都算，租戶檔整值換掉平台層的宣告；條目寫成 `種類@叢集`（逐叢集的宣告）時，宣告的種類是 `@` 前面那一段，宣告了幾個叢集都算同一種；exporter 讀不懂的值（不認得的種類、重複、不是列表、同一個種類既單獨寫又寫成 `種類@叢集`）等於沒宣告；子目錄 `_defaults.yaml` 裡的 `tenants:` 不算（exporter 也不讀）。這就是 exporter 送出 `tenant_expected_exporter{tenant,pack}`、讓 `TenantExporterAbsent` 逐租戶告警的那份宣告。⚠️ 租戶送了哪些閾值鍵（`mysql_`、`redis_`…）不算：內建層的鍵每個租戶都有列（[#3832](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3832)），以前照鍵名前綴判時，樹裡只要有一個租戶，那幾類 DB 就永遠不會是盲點。判決不讀任何時刻，執行時間、排程停用、`/metrics` 某時段收集不了都不影響結果。沒有 `tenants:` 的檔不是租戶，stderr 逐檔印 `WARN`。exporter 讀不到的檔或子目錄（例如權限不足、懸空 symlink、無法列出內容的子目錄）以結束碼 2 結束，`ERROR` 行指名該檔（或目錄）與原因（`stat_error`／`read_error`／`walk_error`／`special_file`）；例外是指向目錄的 symlink——exporter 本來就不跟進（k8s ConfigMap 的巢狀路徑會掛成這種 symlink），只跳過、不影響結束碼。da-guard 在 stderr 印的內容逐行轉印到 stderr，每行前面加前綴 `da-guard|`（前面兩個空格、後面一個空格）、經控制字元跳脫（檔名裡的換行會讓 da-guard 印成兩行，轉印時無法還原，但不會出現在行首）。需要 da-guard（映像內建；repo 裡直接跑時用 `$DA_GUARD_BINARY` 或 `$PATH`）。

**範例**

```bash
da-tools blind-spot --config-dir ./conf.d
da-tools blind-spot --config-dir ./conf.d --exclude-jobs node-exporter,kube-state-metrics
da-tools blind-spot --config-dir ./conf.d --json-output
```

**結束碼**

| 代碼 | 說明 |
|------|------|
| `0` | 成功（無論是否有盲區） |
| `1` | 只有未捕捉例外（traceback）會回 1 |
| `2` | 呼叫端錯誤：Prometheus 的 targets 讀不到（連不上、回錯或回應格式不對，stderr 一行 `ERROR: Prometheus query failed: …`；先前只印 WARN、把每個 DB 都報成盲區、rc 0，[#3133](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3133)）；`--config-dir` 底下有 exporter 解析失敗而整份跳過的檔（例如內容不是 UTF-8 或不是合法 YAML），或 exporter 讀不到的檔或子目錄（例如權限不足、懸空 symlink；指向目錄的 symlink 除外）——`ERROR` 行指名哪一檔（或目錄），da-guard 在 stderr 印的內容（含 exporter 的原因）逐行附在下面，每行加固定前綴（見下）；整棵樹被 exporter 拒收（例如同一租戶在兩個檔宣告）；找不到 da-guard／da-guard 執行失敗；或 `--config-dir` 不存在、不是目錄或是 symlink 迴圈（`--json-output` 時 stdout 為空（[#3558](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3558)）；先前印 WARN 後把每個 DB 都報成盲區、rc 0，[#3392](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3392)） |

結束碼 2 時，附在 `ERROR` 行下面的每一行都以前綴 `da-guard|` 開頭（前面兩個空格、後面一個空格）（與正常結束時轉印的 stderr 相同）；其中出現的 `exit 3` 是 da-guard 自己的結束碼，本工具以 2 結束。

`walk_error` 不看目錄裡有沒有設定檔：`--config-dir` 底下任何一個執行身分列不出內容的子目錄（例如權限不足的 `docs/`，或 conf.d 剛好是 ext4 volume 根目錄、以非 root 執行時的 `lost+found`）都會讓本工具以 2 結束；以 `.` 開頭的目錄（例如 `.git`）不算，exporter 的載入本來就不進去。解法是把 `--config-dir` 指向不含該目錄的子路徑，或調整權限讓執行身分可以列出它。

---

#### onboard

反向分析既有的 Alertmanager 設定、Prometheus 規則檔與 scrape config，產出遷移用的 CSV、建議片段與 `onboard-hints.json`。三個輸入各自對應一個 phase，至少要給一個；不讀位置參數。

`--rule-files` 的每個值各判定一次（[#3901](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3901)）：不存在、空字串、本身是懸空連結（不論 `--exclude`）、進不去、選不到的項目，或全部加起來沒有任何 YAML，結束碼 `2`、一行點名 `--rule-files` 與路徑。⚠️ **行為變更**：選到的檔在讀取時消失或讀不了，結束碼 `2`、點名該檔，整輪不寫任何檔、不印結果（以前照樣寫出輸出，其中 Phase 2 少了該檔）；`--rule-files` 的值本身是懸空連結、又被 `--exclude` 排除時，以前被略過（結束碼 0）。

**用途**：引入現有監控配置；減少手動遷移工作量。

**語法**

```bash
da-tools onboard [--alertmanager-config <FILE>] [--rule-files <PATH>...] \
  [--scrape-config <FILE>] [options]
```

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--alertmanager-config <FILE>` | Phase 1：Alertmanager 設定。可以是設定檔本身，或 ConfigMap YAML；⚠️ ConfigMap 的鍵名必須是 `alertmanager.yml`，其他鍵名（例如 prometheus-operator 慣用的 `alertmanager.yaml`）與 Secret 都會解析失敗、rc=2。檔案先以 Kubernetes 的讀法（`da-crdecode`）判斷是不是 ConfigMap，設定本身以 Alertmanager 自己的載入函式（`da-read alertmanager`）讀：值是 Alertmanager 的讀法（`match: {tenant: 010}` 是租戶 `010`），只取原文寫了的鍵，Alertmanager 拒收的設定（例如沒有 `route`）rc=2，訊息是 `da-read` 的固定句、不含載入器的理由（理由會引出設定裡的值；要看就對設定本身跑 `da-read alertmanager --show-loader-reason <檔>`（ConfigMap 要給的是 `data["alertmanager.yml"]` 底下那段文字，不是 ConfigMap 檔），[#3703](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3703)）（[ADR-203](adr/203-conf-d-is-parsed-once.md) §12，[#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206)） | — |
| `--da-crdecode-binary <PATH>` | Phase 1 與 Phase 3 用的 `da-crdecode` | `$DA_CRDECODE_BINARY`，否則 PATH（映像內建） |
| `--da-read-binary <PATH>` | Phase 1 與 Phase 3 用的 `da-read` | `$DA_READ_BINARY`，否則 PATH（映像內建） |
| `--rule-files <PATH>...` | Phase 2：Prometheus 規則檔或目錄，可給多個；目錄遞迴取其中的 `*.yaml`／`*.yml`。可重複給，值會累加。**只吃路徑、不展開 glob**，與 [`lint`](#lint)、`silencer-drift-check` 相同：`rules/b[1].yaml` 就是那個檔；要用萬用字元就交給 shell 展開（不加引號），加了引號的 `'rules/*.yaml'` 是一個不存在的路徑、結束碼 `2`；Kubernetes Job 的 `args` 不經過 shell，直接給目錄（[#3463](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3463)）。每個選到的檔（減去 `--exclude`）都要讀得成 rule file 或 manifest：純 rule file、ConfigMap 宣告為 rule file 的 data 值、PrometheusRule 的 `spec` 都會讀；不是的檔（`Chart.yaml`、`groups` 拼錯、缺 `kind`）點名並建議 `--exclude`，結束碼 `2`；目錄走訪、讀不了的項目、`--exclude` 排光、零物件的檔同 [`lint`](#lint)（[#3426](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3426)）。每個值當成一個路徑判定：不存在、symlink 迴圈或上層目錄進不去 ⇒ stderr 點名該路徑與原因（懸空 symlink 由上述 #3426 的讀法點名）；給的目錄裡什麼檔都沒選到 ⇒ `--rule-files <PATH>: selects nothing (…)`；值是空字串 `''` ⇒ `--rule-files '': an empty value names no file`；都是結束碼 `2`，同時給了其他 phase 也一樣，任何 phase 執行、任何檔寫出之前就停，上述 #3426 的拒絕也提前到這裡（[#3392](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3392)，先前印 WARN、建出空的輸出目錄、結束碼 1；同時給了其他 phase 時照樣寫出、結束碼 0；`''` 被當成沒給）。⚠️ v2.9.0 映像仍把值當成一個 glob、只收一個值，給目錄什麼檔都選不到（WARN、結束碼 1）；用那個映像時給加引號的 glob（`'rules/*.yaml'`）或單一檔 <!-- image-caveat: v2.9.0 --> | — |
| `--exclude <GLOB>` | Phase 2：排除 `--rule-files` 選到的檔（可重複；不讀）。語意與 [`lint`](#lint) 的 `--exclude` 相同：不含 `/` 比對檔名，含 `/` 比對相對於給的目錄的路徑；⚠️ 直接給的檔（包括 shell 展開出來的）比對的是**給的整條路徑**，所以 `--rule-files rules/*.yaml rules/recipes/*.yaml`（由 shell 展開）要排除 `rules/recipes/` 底下的檔得寫 `--exclude '*/recipes/*'`（`recipes/*` 配不到 `rules/recipes/a.yaml`）；給目錄時（`--rule-files rules/`）才比對相對於它的路徑，`--exclude 'recipes/*'` 即可。`fnmatch.fnmatchcase` | — |
| `--scrape-config <FILE>` | Phase 3：Prometheus 設定（`prometheus.yml`）。可以是設定檔本身，或 ConfigMap YAML（鍵名必須是 `prometheus.yml`）。讀法同 Phase 1：外層以 Kubernetes 的讀法（`da-crdecode`）判斷是不是 ConfigMap，設定本身以 Prometheus 自己的載入函式（`da-read prometheus`，已註冊全部服務探索）讀，只取原文寫了的鍵、值是 Prometheus 的讀法（例如 relabel 的 `action: Keep` 是 `keep`）；Prometheus 拒收的設定（不認得的鍵、重複的 `job_name`、壞掉的 regex）rc=2 並印出原因（[ADR-203](adr/203-conf-d-is-parsed-once.md) §12，[#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206)） | — |
| `--tenant-label <NAME>` | 租戶標籤名稱 | `tenant` |
| `-o, --output-dir <DIR>` | 輸出**目錄**（給檔名會得到一個同名目錄）。`-` 不是目錄，會被拒絕（結束碼 `2`，[#3107](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3107)） | `onboard_output` |
| `--dry-run` | 只分析、不寫檔，印出各 phase 摘要 | false |
| `--json` | stdout 改印一份 JSON 報告（CI 用）；各 phase 的檔照寫，但不寫 `onboard-hints.json` | false |

**輸出**

進度與 `Found N tenant route(s)`／`SKIP` 等訊息印在 stderr；`--output-dir` 底下依給的輸入寫出：

| 路徑 | 來源 | 內容 |
|------|------|------|
| `phase1-routing/routing-summary.csv` | Phase 1 | 每個租戶 route 的 receiver 類型、`group_wait`／`group_interval`／`repeat_interval`、severity dedup 判定 |
| `.onboard/conf.d/<tenant>.yaml` | Phase 1 | 可併入 `conf.d/<tenant>.yaml` 的路由片段 |
| `phase2-rules/migration-plan.csv` | Phase 2 | 每條告警規則的 metric、閾值、運算子、建議聚合方式與可否自動轉換（`perfect`／`complex`／`unparseable`）；`platform_alerts` 欄列出平台 rule pack 裡讀同一個指標的告警與各自比對的門檻鍵（`告警(鍵 鍵); …`），沒有告警讀時寫 `none`，rule pack 讀不到時寫 `unknown`（原因在 stderr），`unparseable` 的規則沒有指標可查、留空。⚠️ 原本的 `dict_match` 欄已改名（[#4519](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4519)） |
| `.onboard/conf.d/_defaults.yaml` | Phase 2 | 由規則閾值推得、可併入 `conf.d/_defaults.yaml` 的預設值建議。值寫成數字（exporter 把 `defaults:` 的每個值當數字讀，讀不了就拒收那個 key，#3250）；不是數字的閾值不放進 `defaults:`，以註解列出。⚠️ `complex` 規則的閾值也在裡面，合併前要和 `migration-plan.csv` 逐條對過；規則全部 `unparseable` 時不寫這個檔 |
| `.onboard/scrape-analysis.yaml`、`.onboard/<job>-relabel-suggestion.yaml` | Phase 3 | 各 job 有無租戶對映，以及建議的 `relabel_configs`。`scrape-analysis.yaml` 頂層的 `cluster_identity` 是叢集身分的判定（見下） |
| `onboard-hints.json` | Phase 1（加上 Phase 2 推得的 DB 類型） | 租戶清單、路由提示，以及 DB 類型——⚠️ Phase 2 推得的每一種 DB 類型都掛到**每一個**租戶上（所有租戶共用同一份聯集），`scaffold --from-onboard` 因此會替每個租戶開同一組 pack；Phase 1 沒找到任何租戶 route、或帶 `--dry-run`／`--json` 時不寫 |

**叢集身分**（[#4097](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4097)，[ADR-401](adr/401-multi-cluster-deployment.md)）：Phase 3 用同一份解析結果判定 `--scrape-config` 有沒有設 `global.external_labels.da_cluster`，結果有三種，各自印在 stderr、寫進 `scrape-analysis.yaml` 與 `--json` 報告的頂層 `cluster_identity`（`status`、`value`、`detail`），有寫 `onboard-hints.json` 時（條件見上表）也在它的 `cluster_identity`：`set`（有值，`value` 是叢集 ID）；`missing`（檔案有 `global` 區段但 `da_cluster` 沒有值，要補上）；`unknown`（檔案沒有 `global` 區段，例如只有 `scrape_configs` 的片段，從這個檔看不出來，請用 `da-tools byo-check prometheus --prometheus <url>` 檢查實際那台 Prometheus）。`missing` 與 `unknown` 都不改變結束碼，和「job 沒有租戶對映」一樣是報告裡的發現。檔案沒有任何 `scrape_configs` 時 Phase 3 不產出結果（結束碼照舊），判定仍在上述每一處，`scrape-analysis.yaml` 只有 `cluster_identity` 一個鍵。建議的 `relabel_configs` 不寫 `da_cluster`：它來自 external label，不是 relabel。

YAML 產物都在點開頭的目錄裡（[#4014](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4014)）：`.onboard/conf.d/` 是一棵草稿 conf.d（可用 `validate-config --config-dir <輸出目錄>/.onboard/conf.d` 整棵驗），`.onboard/` 放其他 YAML。conf.d 的讀取端都不讀點開頭的目錄，所以 `--output-dir` 指到服務中的 conf.d 時，草稿租戶不會被服務。`.onboard/conf.d/` 裡已經有這次不寫的租戶檔（例如上一次執行的租戶）、而這次有跑 Phase 1 時以 `2` 結束，什麼都不寫；只跑 Phase 2／3 的執行不寫租戶，留著先前的租戶照常寫入（分 phase 跑同一個輸出目錄）。這次要建的目錄（`.onboard/`、`.onboard/conf.d/`、這次有跑的 phase 的 CSV 目錄）已存在但不是目錄時同樣以 `2` 結束。

**範例**

```bash
# 只分析 Alertmanager
da-tools onboard --alertmanager-config ./alertmanager.yaml -o onboard_output

# Alertmanager 加規則檔（給目錄：遞迴取其中的 *.yaml／*.yml）
da-tools onboard --alertmanager-config ./alertmanager.yaml \
  --rule-files ./rules/ -o onboard_output
```
<!-- image-caveat: v2.9.0 -->

v2.9.0 映像上這個範例的目錄選不到檔，見上方選項表 `--rule-files` 一列。 <!-- image-caveat: v2.9.0 -->

**結束碼**

| 代碼 | 說明 |
|------|------|
| `0` | 至少一個 phase 產出結果（Phase 1 沒找到租戶 route 也算，只是不寫 `onboard-hints.json`） |
| `1` | 沒有任何 phase 產出結果，例如 `--scrape-config` 裡沒有 `scrape_configs`。（`--rule-files` 什麼檔都沒選到是 `2`，見上方選項表。） |
| `2` | 呼叫端錯誤：三個輸入一個都沒給、參數錯誤，或 `-o/--output-dir` 指到的輸出路徑寫不進去（#1641）；輸入檔讀不到或無法解析（內容不是 UTF-8 或不是合法 YAML；訊息指名哪一檔，#1654）；Alertmanager config 裡的租戶 label 值不是 DNS-1123 label（[ADR-202](adr/202-single-source-for-the-legal-tenant-id-character-set.md)；含 `--dry-run`／`--json`，什麼都不寫）；`.onboard/conf.d/<tenant>.yaml` 與 `.onboard/conf.d/_defaults.yaml` 在寫出任何其他檔之前一批交給 `da-guard write`（文字由 Go 產生、整棵樹判一次；已存在的檔整份取代），其中一個被拒（例如目標是 symlink）就一個檔都不寫，逐檔點名被拒的檔與原因（[ADR-203](adr/203-conf-d-is-parsed-once.md) §2，[#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206)）；值沒有寫入契約的型別（例如 `inf`）、或要寫進註解的租戶 id、metric key、閾值含註解寫不了的字元（控制字元、U+2028 等）時點名該欄位、什麼都不寫；寫到一半停下時點名已寫入與可能已寫入、不會還原的檔；要寫這兩種檔時找不到可用的 da-guard 也是 2；Alertmanager 設定或 Prometheus 設定讀不了（Alertmanager／Prometheus 拒收、ConfigMap 內嵌的 YAML 壞掉、找不到 `da-crdecode`／`da-read`）也是 2，stderr 印出原因。⚠️ v2.9.0 映像不檢查租戶 id <!-- image-caveat: v2.9.0 --> |

---

#### parser

MetricsQL-as-Superset PromRule parser（v2.8.0）。Python 包裝 shell-out 到 `da-parser` Go binary，把 customer 的 `PrometheusRule` CRD YAML 解析為標準 `ParsedRule` JSON，per rule 標註 dialect（`prom` / `metricsql` / `ambiguous`）+ VM-only function 列表 + `prom_compatible: bool`（用 `prometheus/promql/parser` 跑 strict 相容性檢查）。

**用法**

```bash
da-tools parser <subcommand> [flags]
```

**子命令**

| 子命令 | 說明 |
|---|---|
| `import` | 解析 PrometheusRule YAML → JSON ParseResult；可選 `--validate-strict-prom`（預設開）+ `--fail-on-non-portable` / `--fail-on-ambiguous` 兩道 portability gate |
| `allowlist` | 列印內嵌的 VM-only 函數白名單（text 或 json 格式）；獨立 audit / 客製 lint 用 |

**Binary 解析順序**

1. `--da-parser-binary <path>`（顯式覆寫）
2. `$DA_PARSER_BINARY` 環境變數
3. `$PATH` 上的 `da-parser`

找不到時印出安裝指引（從 `tools/v*` release 下載 / `sh scripts/ops/go_build.sh components/threshold-exporter/app ./cmd/da-parser /usr/local/bin/da-parser`）。

**`import` 主要 flags**

| Flag | 預設 | 說明 |
|---|---|---|
| `--input <path>` | （必填）| PrometheusRule YAML 路徑；`-` = stdin |
| `--output <path>` | `-`（stdout） | JSON ParseResult 輸出路徑 |
| `--generated-by <stamp>` | `da-parser@<version>` | 寫入 `Provenance.GeneratedBy`（CI job id 等） |
| `--validate-strict-prom` | true | 對每條 rule 跑 `prometheus/promql/parser`（v2.8.0 預設開，anti-vendor-lock-in） |
| `--fail-on-non-portable` | false | 任一 rule `prom_compatible=false` → exit 1（自動 imply `--validate-strict-prom`） |
| `--fail-on-ambiguous` | false | 任一 rule `dialect=ambiguous` → exit 1 |

**`allowlist` 主要 flags**

| Flag | 預設 | 說明 |
|---|---|---|
| `--format` | `text` | `text`（一行一個 fn）或 `json`（含 `metricsql_version` 與排序後的 functions 陣列）|

**Exit codes**

| Code | 意義 |
|---|---|
| 0 | parse OK，沒有 portability gate failure |
| 1 | `--fail-on-non-portable` 或 `--fail-on-ambiguous` gate 觸發 |
| 2 | caller error（flag 錯、YAML malformed、路徑找不到、binary 找不到）|

**範例**

```bash
# 1. 基本 import：把 customer 的 PromRule CRD → JSON ParseResult
da-tools parser import --input prom-rules.yaml > parsed.json

# 2. 「我只收純 PromQL」保守路徑：任一 rule 用了 VM-only 函數立即 fail
da-tools parser import --input prom-rules.yaml --fail-on-non-portable

# 3. 從 stdin pipe 進來（CI workflow / kustomize render 串接友善）
helm template ... | da-tools parser import --input -

# 4. 列印當前 metricsql 版本對應的 VM-only 函數白名單
da-tools parser allowlist --format json
```

**輸出 ParsedRule schema 重點欄位**（v2.8.0）：

| 欄位 | 型別 | 說明 |
|---|---|---|
| `dialect` | `prom` / `metricsql` / `ambiguous` | 從 metricsql AST + VM-only 函數比對推導 |
| `prom_portable` | bool | dialect == prom 的 convenience flag（無 VM-only 函數）|
| `prom_compatible` | bool | strict 模式：跑 `prometheus/promql/parser` 也通過。比 `prom_portable` 嚴格 |
| `vm_only_functions` | []string | 該 rule 用到的 VM-only 函數，sorted |
| `analyze_error` | string | metricsql parse 失敗訊息（dialect=ambiguous 時填）|
| `strict_prom_error` | string | `prometheus/promql/parser` 失敗訊息（PromCompatible=false 時填）|
| `source_rule_id` | string | `<source-file>#groups[i].rules[j]` — 指回這條 rule 在來源檔的位置 |
| `provenance` | object | `generated_by` / `source_file` / `parsed_at` / `source_checksum`（rule batch 共用）|

**Anti-vendor-lock-in 承諾**：customer 用 `--fail-on-non-portable` 跑完一個 corpus 全綠時，這批 rule 在 vanilla Prometheus 上**也**能 evaluate。前提是 `vm_only_functions.yaml` 的版本 pin 與 go.mod 中的 metricsql 版本一致——**freshness CI gate** (`vm_only_functions_freshness_test.go`) 確保 metricsql 升版時不會 silently 漏掉新函數。

---

### Onboard — 建立新租戶、bootstrap CI/CD

#### migrate

把一個租戶的傳統 Prometheus 規則原樣遷移成 migrated 規則：每個 selector 注入租戶隔離，加上 `tenant` label（告警另加 `da_migrated: "true"`）與 `owner`／`expiry` annotation，另附一條到期伴隨告警（[#4226](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4226)）。引擎說明見 [migration-engine.md](migration-engine.md)。

⚠️ **Breaking**：不再轉換成 `custom_` threshold key、租戶 conf.d 檔、根目錄 `_defaults` 片段、平台 recording／alert rule、prefix mapping 與 triage CSV；`--interactive`、`--triage`、`--prefix`、`--no-prefix` 已移除，`--owner`、`--expiry` 改為必填。⚠️ v2.9.0 映像仍是舊的轉換引擎 <!-- image-caveat: v2.9.0 -->

**用途**：讓既有告警先在租戶隔離下照原樣運作；shadow 比對（[#4227](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4227)）之後，再由人決定提升成平台規則或 recipe。

**語法**

```bash
da-tools migrate <input_file> --tenant <ID> --owner <OWNER> --expiry <YYYY-MM-DD> [options]
```

**必需參數**

| 參數 | 說明 |
|------|------|
| `<input_file>` | 一個租戶的傳統 Prometheus rules YAML。只讀一次，Prometheus 的 rule loader 讀的是那份內容（[#4040](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4040)）：不存在、讀不了、不是 UTF-8 或 rule loader 拒收的檔，結束碼 `2`、一行點名路徑 |
| `--tenant <ID>` | 租戶 id（[ADR-202](adr/202-single-source-for-the-legal-tenant-id-character-set.md)）：每個 selector 釘到它，label `tenant` 寫它 |
| `--owner <OWNER>` | 負責人：寫進每條告警的 `owner` annotation；空字串或含 `{{`（annotation 是模板，會逐告警展開）結束碼 `2` |
| `--expiry <YYYY-MM-DD>` | 到期日，須在今天（UTC）之後：寫進 `expiry` annotation；到期前 14 天起 `MigratedRulesExpiring` 會響 |

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `-o, --output-dir <DIR>` | 草稿目錄。`-` 不是目錄，會被拒絕（結束碼 `2`，[#3107](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3107)）；已存在的目錄先過共用的 conf.d 拒絕（服務中的 conf.d 一個檔都不寫，[#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206)） | `./migration_output/` |
| `--dry-run` | 只印報告，不寫檔；判讀、拒絕與自我 lint 照常 | false |
| `--policy <FILE>` | 自我 lint 用的 `custom-rule-policy.yaml`；讀不了或不是可用的政策，結束碼 `2` | 內建政策 |

**每條規則做什麼**

expr 語意、`for`、labels、annotations、alertname 原樣保留，只做三件事：

1. **租戶隔離**：以 Prometheus 自己的語法樹（`da-read promql-pin`）在每個 selector 注入租戶 matcher，與 prom-label-proxy、Prometheus Operator `enforcedNamespaceLabel` 同一做法。依指標決定怎麼注入：

    | 指標 | 注入 |
    |------|------|
    | 序列帶 `tenant` 的指標（含平台不認得來源的客戶指標） | `tenant="<ID>"` |
    | kube-state-metrics 有 namespace 的物件（例如 `kube_pod_*`）、cAdvisor 與 kubelet 的基礎設施指標（`container_*`、`kubelet_*`） | `namespace="<ID>", tenant=""` |
    | 叢集層級的 kube-state-metrics 物件（例如 `kube_node_*`）、kube-state-metrics 自己的序列（`kube_state_metrics_*`）、Prometheus／Alertmanager 自己的序列、每個抓取目標都有的序列（例如 `up`、`go_*`）、`ALERTS` | 拒絕：平台層級的規則，不逐租戶遷移 |

    原式子已有的 `tenant`／`namespace` matcher 不是上表那個等值、或 selector 沒有以等值點名指標名，也拒絕。
2. **標記**：labels 加 `tenant: <ID>`，告警再加 `da_migrated: "true"`（靜態值，切換前後不變；recording rule 只加 `tenant`）；annotations 加 `owner`、`expiry`（放 label 的話，續期改 expiry 會讓 `for:` 重新計時）。序列自己的 `component` 原樣保留。原規則已寫了不同值的 `tenant`／`da_migrated` label、把 `owner`／`expiry` 寫成 label，或 annotation 與旗標不同，拒絕。運算式明寫保留 `da_migrated` 的告警（`da_migrated` matcher、`by(da_migrated)`、`on(da_migrated)`／`group_left(da_migrated)`，或寫入它的 `label_replace`／`label_join`／`count_values`）也拒絕。⚠️ Breaking（[#4355](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4355)）：以前寫的是 `component: migrated`，會蓋掉序列的 `component`；寫了或保留 `component` 的規則以前拒絕，現在照遷移。升級：以新版 `migrate` 對**原本的 legacy 規則檔**重跑（不是對已產出的 migrated 規則檔：它含 `MigratedRulesExpiring`，會被拒），再重跑 `generate-routes`。
3. **到期伴隨告警**：group `migrated-expiry` 裡的 `MigratedRulesExpiring`，`vector(time()) > <expiry 前 14 天的 Unix 秒數>`，不讀任何指標。它不帶 `da_migrated`，照租戶一般的告警路由，影子期也送得到（[#4355](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4355)）。來源檔已有同名的 alert 或 group，拒絕。

被遷移的告警讀到的同檔 recording rule（遞移地）一起遷移，並改名為 `migrated:<租戶>:<原名>`（租戶的 `-` 寫成 `_`，例如 `migrated:db_a:job:redis_queue_length:max`），讀它的 migrated 規則一併改寫：migrated 規則檔與 legacy 規則載入同一台 Prometheus，同名的話 legacy 告警會讀到 migrated record 的序列。讀到檔裡沒定義的 record，拒絕；改名後的名字已是檔裡另一條 record 的，拒絕；migrated record 帶 `tenant`，所以向量對向量的運算（沒有 `on(…)` 排除 tenant）一邊讀它、另一邊不帶 tenant（例如 `job:x:sum / sum(y)`）時兩邊配不上，拒絕並點名那個運算（兩邊都是 migrated record、或 `on()` 不含 tenant 則照常遷移）；沒被讀到的 record 不遷移，只在報告列出。每條告警都遷移。平台 rule pack（threshold registry 宣告的那些）也讀同一個原始指標的告警，報告逐條列成事實對照：它比的門檻鍵，以及該鍵有沒有平台預設值（沒有的話租戶設定前不響）、或它不比門檻；從不據此不遷移。⚠️ Breaking（[#4481](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4481)）：先前只讀一個指標、而 `metric-dictionary.yaml` 有黃金標準規則的告警不遷移，`--no-dictionary` 已移除。原式子點名 `tenant`／`instance`／`pod`／`namespace`／`node` 卻沒有 `da_cluster` 的 `by(...)`／`on(...)`（或點名 `da_cluster` 的 `without(...)`／`ignoring(...)`），只在報告標出「在持有多個叢集資料的 Prometheus 上」會配對或合併不同叢集的序列，請人確認，不改寫。

任何一條被拒，逐條列出原因、結束碼 `2`、一個檔都不寫。寫之前先對自己的輸出跑 `lint_custom_rules`（租戶隔離、owner／expiry 治理；`--policy` 可換政策），有 ERROR 同樣結束碼 `2`、不寫；WARN 列在報告。

**輸出**（`-o` 底下）

- `.migration/migrated/<tenant>/rules.yml` — migrated 規則檔，expr 是 Prometheus 印出的注入後運算式。⛔ 由客戶抓取原始指標的那台 Prometheus 載入：單一 Prometheus，或 federation 架構下的 edge（只帶 namespace 的 kube-state-metrics 序列不會被拉到中央，載入中央的話這些規則永遠不響）；`rule_files` 要讀得到 `*.yml`。它不掛進參考 stack 的 projected volume（與 [ADR-403](adr/403-operator-native-integration-path.md) 的 custom alerts 相同）
- `.migration/mapping/<tenant>.yaml` — 遷移對照：每條規則的 `group`、`alert` 或 `record`，以及 `selectors`（注入前 `legacy` 與注入後 `pinned` 的 instant selector，可直接拿去數序列）；record 那一筆另有 `migrated_record`（改名後的名字），到期伴隨告警也列在裡面、帶 `added: true`；`validate-migration` 讀這份檔（[#4227](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4227)）
- `migration-report-<tenant>.txt` — 遷移報告（每個租戶一份）：已遷移的告警與 recording rule、平台 rule pack 讀同一指標的告警（事實對照）、未遷移的 record、需人工確認（多叢集）、lint WARN

YAML 寫在點開頭的 `.migration/`：conf.d 的每個讀取端都整棵略過它（[#3997](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3997)），`-o` 落在一棵 conf.d 裡也不會被讀成設定檔。三個檔先確認都寫得進去才寫第一個。檔裡沒有告警時只印報告、不寫檔；`-o` 裡還留著該租戶先前那次的規則檔或對照時，另印一行 `[WARN]` 點名它們（它們不是這份來源的遷移結果，請移除），結束碼仍是 `0`。

**切換**：Alertmanager 裡帶 `da_migrated="true"` 的告警送到只有名字的 shadow receiver，直到該租戶設定 `_routing_migrated: active`（見 [generate-routes](#generate-routes)，[#4277](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4277)）。

**範例**

```bash
da-tools migrate ./legacy-rules.yml --tenant db-a --owner team-db --expiry 2027-03-31 --dry-run
da-tools migrate ./legacy-rules.yml --tenant db-a --owner team-db --expiry 2027-03-31 -o migration_output/
da-tools migrate ./legacy-rules.yml --tenant db-a --owner team-db --expiry 2027-03-31 --policy ./custom-rule-policy.yaml -o migration_output/
```

`tests/fixtures/legacy-multidb.yml` 的實際輸出（節錄）：

```text
[✓] 已遷移 8 條告警、0 條 recording rule（平台規則對照見報告）
```

```yaml
- alert: RedisQueueTooLong
  expr: redis_queue_length{queue="order-processing",tenant="db-a"} > 500
  for: 3m
  labels:
    severity: critical
    tenant: db-a
    da_migrated: 'true'
  annotations:
    summary: Redis queue {{ $labels.queue }} is too long
    owner: team-db
    expiry: '2099-12-31'
```

**結束碼**

| 代碼 | 說明 |
|------|------|
| `0` | 成功（含 `--dry-run`，以及沒有要遷移的規則、不寫檔的情形） |
| `2` | 呼叫端錯誤：參數錯誤（缺 `--tenant`／`--owner`／`--expiry`、租戶 id 不合法、`--owner` 是空字串或含 `{{`、`--expiry` 不是今天之後的 `YYYY-MM-DD`）；輸入檔或 `--policy` 讀不了；找不到可用的 da-read；任何一條規則被拒（逐條列出）；自我 lint 有 ERROR；`-o` 是已存在的目錄而它不過 conf.d 拒絕、或沒有可用的 da-guard 判它；任一輸出路徑寫不進去（#1641）。以上一律一個檔都不寫。未捕捉的例外也是 `2` |

---

#### scaffold

產生新 tenant 配置（互動式或非互動式）。

**用途**：快速建立 tenant 配置；支援多種 DB 類型與預設值。

**語法**

```bash
da-tools scaffold [options]
```

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--non-interactive` | 非互動式（需同時指定 --tenant 等） | false |
| `--tenant <NAME>` | Tenant ID | （互動詢問） |
| `--db <LIST>` | 逗號分隔 DB 類型清單 | （互動詢問） |
| `--namespaces <LIST>` | 逗號分隔 K8s namespace 清單 | （互動詢問） |
| `-o, --output-dir <DIR>` | 輸出目錄。`-` 不是目錄，會被拒絕（結束碼 `2`，[#3107](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3107)） | `scaffold_output` |
| `--catalog` | 列出支援的 exporter 後結束 | false |
| `--from-onboard <FILE>` | 讀 `onboard-hints.json`，依 onboard 結果為每個租戶產生配置 | （無） |
| `--profile <NAME>` | 租戶 YAML 引用這個 profile（`_profile`），只寫明確覆寫的值。草稿 `.scaffold/conf.d/` 單獨成一棵樹判，沒定義的 profile 會被拒（[#3591](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3591)）：先把定義它的 `_profiles.yaml` 複製進 `<輸出目錄>/.scaffold/conf.d/` | （無） |
| `--topology <TOPOLOGY>` | 租戶對應拓撲（ADR-402）：`1:1`、`N:1`（需 `--namespaces`，缺了只印 WARN）。一個實例多個租戶（`1:N`）不支援，給 `1:N` 以結束碼 2 拒收 | `1:1` |
| `--silent-mode <MODE>` | 寫入 `_silent_mode`：告警照常觸發（TSDB 有紀錄）但不發通知；`warning`／`critical`／`all`，`disable` 等於不寫 | （不寫） |
| `--severity-dedup <MODE>` | `disable` 時寫入 `_severity_dedup: disable`；`enable`（critical 觸發時抑制 warning 通知）是預設，不寫 | `enable` |
| `--routing-receiver <ADDR>` | 告警路由 receiver 的位址（依 `--routing-receiver-type` 是 URL 或 email 清單）；給了才寫 `_routing` | （無） |
| `--routing-receiver-type <TYPE>` | receiver 類型：`webhook`／`email`／`slack`／`teams`／`rocketchat`／`pagerduty` | `webhook` |
| `--routing-smarthost <HOST:PORT>` | email receiver 的 SMTP smarthost（如 `smtp.example.com:587`） | （無；email receiver 用 `localhost:25`） |
| `--routing-group-by <LIST>` | 逗號分隔的 `group_by` label | （無；寫 `_routing` 時用 `alertname,tenant`） |
| `--routing-group-wait <DURATION>` | `group_wait`（範圍 5s–5m） | （無；寫 `_routing` 時用 `30s`） |
| `--routing-group-interval <DURATION>` | `group_interval`（範圍 5s–5m） | （無；寫 `_routing` 時用 `5m`） |
| `--routing-repeat-interval <DURATION>` | `repeat_interval`（範圍 1m–72h） | （無；寫 `_routing` 時用 `4h`） |
| `--routing-profile <NAME>` | 寫入 `_routing_profile` 引用（ADR-104），如 `team-sre-apac` | （無） |

`--profile` 起的租戶設定旗標（到 `--routing-profile` 為止）只在非互動模式（`--tenant` 加 `--db`）套用；互動模式與 `--from-onboard` 不讀它們。

**支援的 DB 類型**

- `mariadb` / `mysql`
- `postgresql`
- `redis`
- `mongodb`
- `elasticsearch`
- `kubernetes`
- `jvm`
- `nginx`

**輸出**

- `.scaffold/conf.d/<tenant>.yaml` — Tenant 配置檔案
- `.scaffold/conf.d/_defaults.yaml` — 根層範本（`dimensions`、`state_filters`；不寫閾值，規則包的閾值內建在讀取端，[#3924](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3924)）
- `scaffold-report.txt` — 總結報告（`--from-onboard` 有多個 tenant 時，每個 tenant 的報告依序寫在同一份裡，[#3798](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3798)）

`.scaffold/conf.d/` 是一棵草稿 conf.d：點開頭的目錄，conf.d 的讀取端都不讀，所以 `--output-dir` 就算指到服務中的 conf.d，草稿也不會被服務、不會蓋掉那裡的 `_defaults.yaml`（[#4014](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4014)）。要整棵驗，用 `validate-config --config-dir <輸出目錄>/.scaffold/conf.d`；審過後把租戶檔複製進 conf.d、`_defaults.yaml` 的內容合併進根層的 `_defaults.yaml`。`.scaffold/conf.d/` 裡已經有這次不寫的租戶檔（例如上一次另一個 `--tenant` 留下的租戶檔）時以 `2` 結束，什麼都不寫。

**範例**

```bash
da-tools scaffold                                     # 互動式
da-tools scaffold --non-interactive --tenant db-c --db mariadb,redis
```

**結束碼**

| 代碼 | 說明 |
|------|------|
| `0` | 成功 |
| `1` | 只有未捕捉的例外（stderr 有 traceback）。`--from-onboard` 的內容讀不了或頂層不是物件自 [#3445](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3445) 起是 `2`，不在這一格 | <!-- datools-cmd-ignore: 只有 traceback 回 1，沒有出口可追 -->
| `2` | 呼叫端錯誤：參數錯誤、不支援的 `--db` 類型、`--non-interactive` 缺 `--tenant` 或 `--db`，或 `-o/--output-dir` 指到的輸出路徑寫不進去（#1641）；`--from-onboard` 不存在、打不開或內容讀不了（不是 UTF-8、不是合法 JSON、頂層不是物件；一行點名旗標與路徑，頂層不是物件先前是 traceback，[#3445](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3445)），或裡面沒有任何租戶；租戶 id 不是 DNS-1123 label（`--tenant`、互動輸入，或 `--from-onboard` 清單裡任一個；[ADR-202](adr/202-single-source-for-the-legal-tenant-id-character-set.md)），什麼都不寫；寫出 `_defaults.yaml`、`<tenant>.yaml` 之前，先以 `da-guard parse-tree` 在 `-o` 目錄裡要寫入的路徑讀回，內容不是產生的內容就一個檔都不寫（`--from-onboard` 先確認所有租戶的檔，一個不過就一個都不寫）（[ADR-203](adr/203-conf-d-is-parsed-once.md) §2，#2906）；找不到可用的 da-guard 也是 2。⚠️ v2.9.0 映像不檢查租戶 id <!-- image-caveat: v2.9.0 --> |

---

#### grafana-import

Grafana Dashboard 匯入工具（透過 ConfigMap sidecar 自動掛載）。

**用途**：自動化 Grafana dashboard JSON → Kubernetes ConfigMap → sidecar 發現的完整流程。

**語法**

```bash
da-tools grafana-import [options]
```

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--dashboard <FILE>` | Dashboard JSON 檔案路徑 | （無） |
| `--dashboard-dir <DIR>` | 匯入目錄下所有 *.json 檔案 | （無） |
| `--name <NAME>` | ConfigMap 名稱（省略則自動產生） | （自動） |
| `--namespace <NS>` | Kubernetes namespace | `monitoring` |
| `--verify` | 驗證已匯入的 Dashboard ConfigMaps | false |
| `--dry-run` | 預覽 kubectl 命令，不實際執行 | false |
| `--json` | JSON 結構化輸出 | false |

**模式**

| 模式 | 說明 |
|------|------|
| 單檔匯入 | `--dashboard <file>` 匯入單一 dashboard |
| 批次匯入 | `--dashboard-dir <dir>` 匯入目錄下所有 JSON |
| 驗證模式 | `--verify` 檢查已存在的 dashboard ConfigMaps |

**範例**

```bash
da-tools grafana-import --dashboard k8s/03-monitoring/dynamic-alerting-overview.json --namespace monitoring
da-tools grafana-import --dashboard-dir k8s/03-monitoring/ --namespace monitoring
da-tools grafana-import --verify --namespace monitoring
da-tools grafana-import --dashboard overview.json --dry-run
```

**結束碼**

| 代碼 | 說明 |
|------|------|
| `0` | 成功 |
| `1` | `--verify` 發現問題（ConfigMap 內的 dashboard JSON 無效）。⚠️ 匯入模式的失敗全是 2 不是 1 |
| `2` | 呼叫端錯誤：`--dashboard` 檔不存在、讀不了（不是 UTF-8、不是合法 JSON、頂層不是物件——匯入之前一行點名旗標與路徑，`--json` 時 stdout 為空；頂層是清單或純量先前報成 `Invalid JSON: 'int' object has no attribute 'get'`，[#3445](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3445)）、`--dashboard-dir` 不存在、列不出內容或裡面沒有 `*.json`（一行點名旗標與路徑；先前列不出內容與空目錄都只印 `No dashboard files found.`，[#3693](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3693)）；匯入時 `kubectl create／apply／label` 失敗；`--verify` 時 `kubectl get` 失敗或輸出解析不了；`kubectl` 不在 PATH、在 PATH 上但起不來（沒有執行權限、`Exec format error`、`#!` 直譯器不存在）或 120 秒內沒結束——一行點名是哪個 `kubectl` 指令與原因，不是 traceback（[#3539](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3539)）。⚠️ ConfigMap 已套用、之後的 `kubectl label` 起不來或逾時時，報表保留已套用的那一列，另一列寫明「its label is NOT confirmed」（少了 `grafana_dashboard=1`，sidecar 不會載入），結束碼 2；逾時或被 signal 中止的 `apply`／`label` 可能已送達叢集，訊息會寫明是哪一種；`--dashboard-dir` 匯入到一半、某個 dashboard 的 `kubectl create` 沒有結束碼（起不來、逾時、被 signal 中止）時，先前已套用的各列照印（`--json` 亦同），該 dashboard 一列失敗並註明其後幾個沒有嘗試，結束碼 2；三個模式旗標一個都沒給 |

---

#### init

在客戶 repo 中初始化 Dynamic Alerting 整合骨架。產生 CI/CD pipeline、conf.d/ 目錄、Kustomize overlays、pre-commit 配置。

在 `conf.d/` 裡，init 只擁有**根目錄**的 `_defaults.yaml` 與 `<tenant>.yaml` 這兩種路徑。某個要求的租戶若**可能**已由你**其他檔案**宣告，init **跳過該租戶、不動那個檔**，並在 stderr 與摘要列出（例如「db-c 可能已由 conf.d/team.yaml 宣告，未產生 conf.d/db-c.yaml」），rc 仍為 0；根目錄已有其他拼法的 defaults 載體（如 `_defaults.yml`）時同樣不寫 `_defaults.yaml`。「可能宣告」依**內容**判斷、不看檔名：檔中 `tenants:` 的 key 算宣告。conf.d 上有 init 讀不了的路徑（讀法見下段；例如解不開的檔、懸空 symlink、名稱像設定檔的目錄）時，init 在寫入任何檔之前拒絕執行，逐條點名、rc 2（見[共用的拒絕](#confd-refusal)，`--dry-run` 亦同）；以前這種檔被當成「可能宣告每一個要求的租戶」。⚠️ **init 不檢查 exporter 能否讀取那個檔**——被跳過的租戶是否真的有宣告，請用 [`da-tools guard defaults-impact --config-dir <conf.d>`](#guard) 確認（它以 exporter 的讀法掃描整棵樹，重複宣告會直接報錯；該檔應出現在報告的 Scanned files 裡）。沒有提到要求租戶、讀得了的客戶檔，init 不做任何評論（init 不是 validator）。以下情形 init **拒絕執行、rc 1、不寫入任何檔案**（含 `.da-init.yaml`），`--dry-run` 亦同：init 自己的 `conf.d/<t>.yaml` 已存在、而另一個讀得透的檔以 `tenants:` 的 key 宣告了 t（例如 `db-c.yaml` 與 `db-c.yml`；exporter 對同一租戶的兩份宣告會拒收整棵樹，該留哪一份要由你決定）；`_defaults.yaml` 與其他拼法的預設載體並存；init 要覆寫的 `conf.d/<t>.yaml` 可能也宣告了這次要求的另一個租戶（覆寫後那個租戶將無處宣告）；init 要覆寫的 `conf.d/<t>.yaml` 還宣告了這次**沒要求**的租戶（例如 `db-a.yaml` 宣告 db-a 與 db-z、只跑 `--tenants db-a`：重寫會讓 db-z 的宣告消失；請把 db-z 移到自己的檔如 `conf.d/db-z.yaml`，或把 db-z 也加進 `--tenants`）——`--force` 也一樣拒絕；init 要寫的路徑在輸出目錄以下的**任何一層**已有只差大小寫的既有項目（例如 `Conf.D/` 之於 `conf.d/`，在不分大小寫的檔案系統上是同一個路徑）。

**讀法與寫入前確認（ADR-203 §2，#2906）**：另一個檔「宣告了哪些租戶」取自 `da-guard parse-tree`（yaml.v3 的讀法，與 exporter 的讀法相同，不再以文字搜尋近似）；parse-tree 讀不了的檔（語法錯、重複鍵、不在允許清單的 tag、非 UTF-8 等）視為可能宣告每一個要求的租戶。寫入任何檔之前，產生的 `conf.d/_defaults.yaml` 與 `conf.d/<tenant>.yaml` 都以 parse-tree 在要寫入的路徑讀回，內容必須正是產生的內容，否則結束碼 `1`、一個檔都不寫。`conf.d/` 已存在時、或要寫 conf.d 檔時都需要 da-guard（`$DA_GUARD_BINARY` → `$PATH`；da-tools 映像已內建），找不到結束碼 `2`。

`--deploy helm` 時，租戶設定只寫在 `conf.d/`：產生的 apply 以 `da-tools guard confd-split` 把 conf.d 切成 [ADR-207](adr/207-configuration-split-into-immutable-configmaps.md) 的不可變 ConfigMap 切片、server-side 套用，再以 `-f environments/prod/values.yaml -f <切片清單>` 執行 `helm upgrade`；`environments/prod/values.yaml` 產生時是空的 mapping，只放其他 chart 設定（BREAKING：以前它帶 `thresholdConfig.tenants`，而 conf.d 只驗證不部署）。`helm upgrade` 之前先以 `helm template` 確認釘住的 chart 認得 `thresholdConfig.configMaps`，不認得就失敗；`DA_TOOLS_IMAGE` 的 da-guard 沒有 `confd-split` 時，切片那一步失敗並點名映像。PR 階段的驗證也以 `confd-split` 試切一次、不套用。GitLab 拆成 `split-config`、`check-chart` → `apply-shards`（手動）→ `apply` 四個 job（見 [GitOps 部署](integration/gitops-deployment.md#3-部署)，[#4477](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4477)）。

`--deploy kustomize`（預設）時，init 把寫好的 `conf.d/` 以 `da-tools guard confd-split` 切成 ADR-207 的不可變 ConfigMap 切片，寫進 `kustomize/base/rendered/`（`configmaps.yaml`、自訂告警規則 `custom-alert-rules.yaml` 與切片清單 `values.yaml`），要你連同 conf.d 一起提交。切片的 namespace 與名稱前綴寫在 init 產生的 `da-render.yaml`（與 `conf.d/` 同層；`--namespace` 寫進它的 `namespace`；輸出目錄不是設定，而是 da-guard 定義的固定慣例 `kustomize/base/rendered/`），hook、兩邊的 CI 與 apply 都以 `--render-config` 從它讀，kustomization 不再寫 `namespace:`，GitHub workflow 與 GitLab pipeline 也不再寫 `MONITORING_NS`，namespace 改經 `DA_RENDER_NAMESPACE` 傳遞，留著的 `MONITORING_NS` 與檔案不同時 apply 前即失敗；apply 以 `-n` 帶該 namespace，並先對全部物件做 server-side dry-run，物件的 namespace 與 `-n` 不同即失敗、什麼都不套用（BREAKING，[#4570](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4570)）；base 的 resource 是 `rendered/configmaps.yaml` 與 `rendered/custom-alert-rules.yaml`（後者是 ConfigMap `prometheus-rules-custom-alerts`，要由你的 Prometheus 掛載；[#5097](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5097)），不再有 `configMapGenerator`、symlink 或 `--load-restrictor`。子目錄裡的檔（例如 `conf.d/prod/db-c.yaml`）以路徑編碼的 key（`prod..db-c.yaml`）進切片，旁邊帶 `.da-confd-encoding` 標記；`.` 開頭的目錄不讀、不出貨。之後每次改 conf.d 都要重切（指令印在摘要與 `kustomize/base/README.md`；產生的 pre-commit hook `da-render-shards` 自動做），產生的 pipeline 在 validate job（GitLab 是 `validate-config` job）以 `--render-config da-render.yaml` 重切一份副本，並與提交的 `rendered/` 逐檔比對，不同就失敗並印出差異與該跑的指令。apply 先以 `--print` 從 `da-render.yaml` 讀出 namespace 與輸出目錄（GitLab 由 `render-config` job 以 dotenv report 傳給 `check-chart`、`apply-shards` 與 `apply`），以 `helm template` 確認釘住的 chart 認得 `thresholdConfig.configMaps`，再 server-side 套用 `kustomize/overlays/prod`、以 `-f environments/prod/values.yaml -f kustomize/base/rendered/values.yaml` 執行 `helm upgrade`；所以 kustomize 模式也寫 `environments/prod/values.yaml`（BREAKING：以前 chart 另以 `existingConfigMap` 掛這棵樹的 `threshold-config`）。GitLab 拆成 `render-config`、`check-chart` → `apply-shards`（手動）→ `apply`。既有 conf.d 切不成切片（路徑做不成 ConfigMap key、單一檔案超過 512 KiB）時，init 在寫入任何檔之前拒絕：結束碼 `1`、逐條列出 da-guard 的原因，`--dry-run` 也一樣（見 [GitOps 部署](integration/gitops-deployment.md)，[#4477](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4477)）。

```bash
da-tools init [--ci <github|gitlab|both>] [--tenants <list>] [--rule-packs <list>] [--deploy <kustomize|helm>] [--custom-alert-rules <configmap|none>] [-o <dir>] [--non-interactive] [--dry-run] [--force]
```

**參數**

| 參數 | 說明 | 預設 |
|------|------|------|
| `--ci` | CI/CD 平台 | `both` |
| `--tenants` | 逗號分隔的租戶名稱。給了 `--ci` / `--rule-packs` / `--deploy` 卻沒給 `--tenants` 時：沒帶 `--non-interactive` 且 stdin 是終端機，就**只補問租戶名稱**（無預設值，其餘旗標照給的用；回答與 `--tenants` 同樣切分，`a,,b` 兩邊都拒絕）；帶了 `--non-interactive`，或不是終端機（CI、腳本），則 **rc 2、不寫入任何檔案**，`--dry-run` 亦同。`--tenants` 給了但沒有任何名稱（`''`、`' , '`）視同未給。init 不會再自行補上範例租戶 | 無；完全不帶旗標的互動模式提示預設為 `db-a,db-b` |
| `--rule-packs` | 逗號分隔的 Rule Pack | `mariadb,kubernetes`（互動模式） |
| `--deploy` | 部署方式 | `kustomize` |
| `--custom-alert-rules <configmap\|none>` | 管線要不要產出 `_custom_alerts` 的 Prometheus 規則（ConfigMap `prometheus-rules-custom-alerts`）。`none` 給用 Prometheus Operator、或規則超過一個 ConfigMap 上限的環境；見 [GitOps 部署](integration/gitops-deployment.md#讓自訂告警生效) | `configmap` |
| `--non-interactive` | 跳過互動提示（需搭配 `--tenants`） | — |
| `--dry-run` | 顯示會產生的檔案但不寫入，並標出每個既有檔是否為 init 產生、產生後是否被改過（依 `.da-init.yaml` 的檔案清冊）。不需 `--force`，已初始化的目錄也可直接跑 | — |
| `--force` | 在已初始化的目錄重跑：**重寫所有產生的檔案**，含 `conf.d/_defaults.yaml` 與每一份 `conf.d/<tenant>.yaml`（手動調整會遺失）。⚠️ **例外：不會重寫已存在的根目錄 `.gitlab-ci.yml`** —— 那可能是客戶自己的 pipeline，因此任何情況下都不覆寫（也就沒有工具內的重生路徑）；⚠️ 自有檔若還宣告了這次沒要求的租戶，`--force` 同樣拒絕（見上方）；⚠️ **也不會改寫 conf.d 裡 init 以外的載體**：可能已由你其他檔案宣告的租戶／其他拼法的 defaults 照樣跳過並列出，並存時照樣拒絕（見上方說明）；init 上次產生後被改過的檔會在摘要逐一點名。init 先前產生、這次設定不再產生的檔（拿掉的租戶、CI 或部署方式），未改過就刪除，改過則保留並點名；`--dry-run` 會先列出。⚠️ **沒有 `.da-init.yaml` 時**，init 不擁有任何檔：要寫的路徑上已經有檔（例如手寫的 `conf.d/_defaults.yaml`）就拒絕、rc 1、不寫入任何檔案，要覆寫須加 `--force`；刪掉 `.da-init.yaml` 繞不過這道檢查 | — |
| `-o, --output-dir <DIR>` | 輸出根目錄。`-` 不是目錄，會被拒絕（結束碼 `2`，[#3107](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3107)） | `.`（目前目錄） |
| `--namespace <NS>` | Kubernetes 監控 namespace | `monitoring` |
| `--da-tools-image <IMAGE>` | 產生的 CI pipeline 與 pre-commit 設定使用的 da-tools 映像；給空字串結束碼 2 | 執行這次 init 的 da-tools 版本的映像 |
| `--config-source <SOURCE>` | 配置來源：只支援 `configmap`；`git`（GitOps Native Mode）暫不支援，給了結束碼 2（[#1349](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1349)） | `configmap` |

**範例**

```bash
# 互動模式
da-tools init

# 非互動模式
da-tools init --ci github --tenants prod-db,staging-db --rule-packs mariadb,redis,kubernetes --non-interactive

# Dry-run
da-tools init --ci both --tenants db-a --dry-run
```

### Validate — commit／PR 前驗 schema、路由、基數、政策

#### lint

依平台治理政策（deny-list）檢查租戶自訂的 Prometheus 規則檔。

掃描目標（位置參數）每個各判定一次（[#3901](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3901)）：不存在、空字串（不是目前目錄）、本身是懸空連結（不論 `--exclude`）、進不去，或底下有選不到的項目（懸空連結、列不出內容的目錄）時，結束碼 `2`、一行點名路徑，有無 `--ci` 相同。⚠️ **行為變更**：選到的檔在判定之後讀不了或消失，以前是該檔的一筆 ERROR（不帶 `--ci` 時結束碼 0），現在結束碼 `2`、點名該檔；內容不是 UTF-8 或不是合法 YAML 仍是該檔的 ERROR。

**用途**：CI/CD lint 檢查；Tier 3 自訂規則進平台前的護欄（見 [Custom Rule Governance](custom-rule-governance.md) §4）。

**語法**

```bash
da-tools lint <path...> [options]
da-tools lint --rule-pack-dir <DIR> [options]
```

**必需參數**

| 參數 | 說明 |
|------|------|
| `<path...>` | 一個或多個檔案或目錄路徑。底下的規則檔是租戶的：放在 `<目錄>/<租戶>/`，目錄名即所屬租戶（直接給的檔取它所在的目錄名），見下方「檢查項目」 |

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--policy <FILE>` | 政策檔（`custom-rule-policy.yaml`）。只收內建政策的鍵（`denied_functions`、`preserved_labels`、`required_labels`、`isolated_label`、`max_range_duration`、`max_evaluation_interval`、`file_overrides`），其他鍵結束碼 `2`；部署端 policy 的鍵（`allowed_domains` 等）會指向 `generate-routes`／`validate-config --policy`（⚠️ Breaking，[#3797](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3797)）。`file_overrides` 的 entry 寫錯，不論有沒有檔案匹配，結束碼 `2`（⚠️ Breaking，[#3977](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3977)）；頂層的值型別不符（清單寫成字串、時長不是 Prometheus 時長）同樣結束碼 `2`（⚠️ Breaking，[#4061](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4061)；格式見 custom-rule-governance §4.1） | 內建政策 |
| `--ci` | 有 ERROR 級違規時以結束碼 1 結束；一個檔都沒選到時結束碼 2（見下方） | false |
| `--migrated` | 掃描路徑放的是 `migrate` 的產出（`.migration/migrated/`）：它的告警可以寫 `da_migrated="true"`。不帶時，寫 `da_migrated` 的規則是 `ERROR`（[#4355](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4355)）。不能與 `--rule-pack-dir` 併用 | false |
| `--rule-pack-dir <DIR>` | 依宣告取 rule-packs 目錄的 rule pack（`_lib_consumer_read.rule_pack_files`：頂層的 `rule-pack-*.yaml`／`*.yml`；旁邊的 `threshold-registry.yaml` 與 `pack-catalog.yaml` 也列在宣告裡；頂層其他 YAML（副檔名不分大小寫）、懸空 symlink 都點名，結束碼 2）。這是「rule-packs 目錄裡哪些是 rule pack」唯一的宣告，`validate-config --rule-packs`、CI 與 repo 內的 lint 都經它，不手寫 `--exclude`。宣告為平台 pack 的（`_lib_consumer_read.PLATFORM_PACKS`，即 `rule-pack-platform.yaml`）不 lint：這份 policy 管的是租戶 pack，平台告警本來就沒有租戶（[#1595](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1595)）。選到的 pack 讀不到（判定後被刪、權限）⇒ 結束碼 2、一行點名旗標與檔（⚠️ **行為變更**，先前記成一條 ERROR、不帶 `--ci` 時 rc 0；位置參數給的檔仍是一條 ERROR，[#3724](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3724)）。取代 `<path...>`，不能與 `--exclude` 併用 | — |
| `--exclude <GLOB>` | 排除符合的檔（可重複；被排除的檔不讀）。不含 `/` 的樣式比對檔名、任何深度都算（`Chart.yaml`、`*-values.yaml`）；含 `/` 的樣式比對相對於所給目錄的路徑（`recipes/*`；直接給的檔則比對給的路徑）。以 Python `fnmatch.fnmatchcase` 比對：分大小寫，`*` 也跨 `/`。`lint`、`silencer-drift-check`、`onboard` 三者語意相同（共用 `_lib_consumer_read.files_to_read`） | — |

WARN 不會升級成 ERROR，也沒有 JSON 輸出（尚未實作）；CI 請用 `--ci`，輸出是逐條的 `ERROR:`／`WARN:` 文字。

**讀哪些檔、讀出哪些 rule file**（[#3426](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3426)）：讀哪些檔由路徑決定——給的檔照讀（不論副檔名），給的目錄遞迴取 `*.yaml`／`*.yml`，再減去 `--exclude` 符合的。選到的每個檔都必須讀得成 rule file 或 Kubernetes manifest，不會依內容判定「這不是 rule file、不用管」：純 rule file（有 `groups` 的 mapping）、ConfigMap（含 `kind: List` 裡的）宣告為 rule file 的 data 值、PrometheusRule 的 `spec` 都會被 lint；kubectl 讀得了、但不含這兩種物件的 manifest（例如 Deployment）沒有 rule file。不是 manifest 也不是 rule file 的檔（recipe、registry、`Chart.yaml`、把 `groups` 拼錯的 rule pack、缺 `kind` 的 manifest）、API server 會拒收的 ConfigMap／PrometheusRule（`data` 不是 mapping、`data:` 下少縮排一層而成了頂層 key 的 `rules.yml:`、頂層寫 `groups` 的 PrometheusRule），以及 rule loader 拒收的 rule file，都是點名的 `ERROR`；前者的訊息附「若這不是 rule file，以 `--exclude` 排除」。目錄走訪的副檔名比對不分大小寫（`.YAML`、`.Yml` 也算）；選到但讀不了的項目（懸空 symlink、不是一般檔案、列不出內容的目錄；直接給的目標或 glob 配到的懸空 symlink 也算）點名、結束碼 2，不略過；所給目錄底下名稱以 `.` 開頭的檔與目錄（以相對於所給目錄的路徑判斷）不讀，與 exporter 讀 conf.d 的規則相同；所給的目錄本身與直接給的檔不受此限（`.github/x.yaml` 照讀）。所以 Kubernetes ConfigMap 掛載目錄（`..2024_01_01/r.yaml`、`..data -> ..2024_01_01`、`r.yaml -> ..data/r.yaml`）只讀一次，以 `r.yaml` 回報；隱藏路徑下的 YAML 檔若沒有經其他路徑讀到（例如 `.hidden/x.yaml`）點名拒收，要讀就直接給成目標，否則以 `--exclude` 排除；兩條非隱藏名稱的 symlink 指向同一個檔時各讀一次。目錄裡指向目錄的 symlink 一律不跟進（避免迴圈與走出樹外）：指向樹內、相對路徑不經隱藏路段的（例如 `current -> team-b`、`loop -> .`）內容已經由實際路徑讀到，不點名；隱藏名稱的（例如 `..data`）指向樹內也不點名，它底下的檔照上面隱藏路徑的規則檢查；其餘——指向樹外、解析不了，或名稱不隱藏而目標經過隱藏路段（例如 ConfigMap `items[].path` 帶子目錄時的 `team-a -> ..data/team-a`）——點名並請改給它指向的目錄，被 `--exclude` 排除的不點名；`--exclude` 把找到的檔全部排除時也是結束碼 2，訊息寫明是 exclude 排光的；讀出零個 Kubernetes 物件也沒有 `groups` 的檔（空檔、只有註解、只有 `---`、沒有 item 的 List）比照 kubectl 的 `no objects passed to apply` 點名拒收。⚠️ Breaking：所給目錄底下隱藏路徑的 YAML 檔不再讀，沒有經其他路徑讀到的改為點名拒收（[#3460](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3460)）；目錄裡混有不是 rule file 的 YAML 時要加 `--exclude`（例如 `da-tools lint my-rules/ --exclude 'templates/*'`）；本 repo 的 `rule-packs/` 改用 `--rule-pack-dir rule-packs/`。⚠️ 已知例外：ConfigMap 的 data 值若兩個讀法（Kubernetes 的 YAML 讀法與 Prometheus 的 rule loader）都讀不了，視為不是 rule file 的檔（例如 Alertmanager 的 markdown 模板），不讀也不報錯；後果是縮排用了 tab 之類壞到兩者都讀不了的 rule 值，放在 ConfigMap 裡時不會被 lint、也不會報錯（整個檔本身是 rule file 時不在此列，會點名報錯）。

**檢查項目**（內建政策的值見 [custom-rule-governance §4.1](custom-rule-governance.md#41-deny-list-規則)，可用 `--policy` 覆寫）

- 禁用函式（`denied_functions`；每個名字須是 Prometheus 認得且已啟用的函式或聚合，#4099）
- 結果保留 `tenant`（`preserved_labels`）：依 Prometheus 語法樹判定每條 alert 的結果是否保留 tenant，`without(tenant)`、`sum by (a)`、不分組的 `sum(…)` 等丟掉 tenant 的寫法都是 `ERROR`（[#4098](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4098)；判定規則見 [custom-rule-governance §4.1](custom-rule-governance.md#41-deny-list-規則)）
- 必備 label（`required_labels`）
- 租戶隔離（`isolated_label`）：位置參數給的規則檔是 `<目錄>/<租戶>/` 那個租戶的，每個 selector 都要以等號寫 `tenant="<租戶>"`，`labels:` 的 tenant 只能是該租戶，不得從別處寫入 tenant；series 不帶 tenant 的指標（kube-state-metrics 等）寫 `tenant="<租戶>"` 也是 `ERROR`，要寫 `namespace="<租戶>", tenant=""`（[#4275](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4275)）；`--rule-pack-dir` 的平台 pack 不判定（⚠️ Breaking，[#4136](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4136)；判定規則見 [custom-rule-governance §4.1](custom-rule-governance.md#41-deny-list-規則)）
- range vector 上限（`max_range_duration`）、rule group 的 `interval` 上限（`max_evaluation_interval`）
- 租戶規則檔的每條 alert 都要有 `owner` 與 `expiry` 兩個 annotation，`expiry` 是 `YYYY-MM-DD` 的日期；缺、空值、寫在 labels 都是 `ERROR`，不拿 expiry 跟今天比（⚠️ Breaking：以前只在缺 label 時出 WARN，[#4275](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4275)）
- 不寫 `da_migrated` label：每條平台路由（migrated 影子路由除外）都排除它，產生器寫的與 repo 自帶 base 的每條 inhibit rule，source 也都排除它，寫了它的規則就離開平台路由；只有 `migrate` 的 migrated 告警寫它，值為 `"true"`（`--migrated`）。其他值、寫在 recording rule、或沒帶 `--migrated` 都是 `ERROR`；運算式寫入它（`label_replace`／`label_join`、`count_values`、`group_left`／`group_right` 帶它）不論帶不帶 `--migrated` 都是 `ERROR`（⚠️ Breaking，[#4355](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4355)）

**範例**

```bash
da-tools lint rule-packs/custom/          # rule-packs/custom/db-a/*.yaml 是 db-a 的規則
# 接進 CI 一定要帶 --ci：沒帶時即使有 ERROR 級違規也是結束碼 0
da-tools lint --rule-pack-dir ./rule-packs --ci
```

**結束碼**

| 代碼 | 說明 |
|------|------|
| `0` | 沒有 ERROR 級違規。⚠️ **未加 `--ci` 時，即使有 ERROR 級違規也是 `0`**；WARN 級從不影響結束碼 |
| `1` | `--ci` 模式下發現 ERROR 級違規（讀不到或 YAML 壞掉的規則檔也記成 ERROR） |
| `2` | 呼叫端錯誤：`--policy` 供了但不可用（不是檔案／讀不到／不是 UTF-8／不是合法 YAML／頂層不是 mapping；一行點名旗標與路徑）。⚠️ **行為變更**（[#3445](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3445)）：頂層是 `[]`、`0`、`""`、`false` 先前被當成「沒有覆寫」、改用內建政策 lint、rc 0；空檔（或只有 `~`、註解）仍是沒有覆寫；掃描目標不存在（訊息指名哪一個，#1618）；帶 `--ci` 時一個檔都沒選到（目錄裡沒有 `*.yaml`／`*.yml`、`--rule-pack-dir` 只有平台 pack 等；⚠️ **行為變更**，先前印 `No YAML files found`、rc 0，[#3462](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3462)；不帶 `--ci` 仍是 0）。⛔ 不要靠拿掉 `--policy` 或路徑轉綠——那等於改用內建政策 lint、或把沒掃過的目標當乾淨 |

---

#### analyze-gaps

比對 custom rule 與 Rule Pack，找出重複/缺口。

conf.d 上有 da-guard 驗證會點名的路徑時，本工具在讀寫任何東西之前以 `2` 拒絕、逐條點名（[共用的拒絕](#confd-refusal)，[#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206)）。

**用途**：評估 Rule Pack 涵蓋度；決定是否可刪除 custom rule。

**語法**

```bash
da-tools analyze-gaps (--tenant-config <FILE> | --config-dir <DIR>) [options]
```

**必需參數**

| 參數 | 說明 |
|------|------|
| `--tenant-config <PATH>` | 單一租戶配置檔案（整個目錄用 `--config-dir <DIR>`）。`--config` 不是任何一個旗標的縮寫，是未識別參數（結束碼 `2`，[#4056](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4056)） |
| `--config-dir <DIR>` | 整個租戶配置目錄（與 `--tenant-config` 二擇一）；讀的是 exporter 實際發出的閾值，見下方說明 |

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `-o, --output <FILE>` | 另把 JSON 報告寫到檔案。`-`、空值與本次 stdout 已在寫的檔（如 `/dev/stdout`）是結束碼 `2`（stdout 已印報告；要名為 `-` 的檔請給 `./-`）；權限 `0600`，只對自己擁有的一般檔設定（[#3107](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3107)） | （無） |
| `--json` | stdout 只印 JSON | false |
| `--at <RFC3339>` | `--config-dir`：判斷 `expires:` 有沒有過期的時刻；其餘一律讀整個 UTC 日。值由 da-guard 判，不合格時結束碼 2；與 `--tenant-config` 一起給、或給空值，也是結束碼 2 | 現在 |

`--config-dir` 讀的是 exporter 的 `/metrics` 對每個租戶整個 UTC 日實際發出的閾值與其值（經 `da-guard served-values --schedules-only`，#2115、[#4027](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4027)），不是執行那一刻的值：同一棵樹不論幾點跑，結果都一樣（只有 `expires:` 依 `--at`）。列入哪些鍵照 da-guard 的答案：一天中任一時段有發出，或被 `expires:` 限時（到期後才發出的也算）；有排程的鍵在 `--json` 的 `served` 逐段列出、文字報告標 `[scheduled: …]`；`expires:` 限時的鍵另帶 `expires` 與 `expired`（`--at` 那一刻是否已過期）；尚未到期時文字報告標 `[until …]`，結論只成立到那個時刻。一天中有 `/metrics` 收集不了的時段（例如同一條 series 有兩列）時，那段時間的值不可知，以結束碼 2 結束、`ERROR` 行點名時段，什麼都不判。繼承來的 `custom_` 閾值也列入，整天都 `disable` 的鍵、沒有預設值而不會發出的鍵不列；沒有 `tenants:` 的檔不是租戶，stderr 逐檔印 `WARN`；exporter 讀不到的檔或子目錄（權限不足、懸空 symlink、無法列出內容的子目錄）以結束碼 2 結束、`ERROR` 行指名該檔（或目錄）與原因（`stat_error`／`read_error`／`walk_error`／`special_file`），指向目錄的 symlink 例外（exporter 本來就不跟進，只跳過、不影響結束碼）；da-guard 在 stderr 印的內容逐行轉印到 stderr，每行前面加前綴 `da-guard|`（前面兩個空格、後面一個空格）；因檔案解析失敗或讀不到而結束時，`ERROR` 行下面附的 da-guard 訊息寫的 `exit 3` 是 da-guard 自己的結束碼，本工具以 2 結束。需要 da-guard（映像內建；repo 裡直接跑時用 `$DA_GUARD_BINARY` 或 `$PATH`）。

`--tenant-config` 讀單一檔案寫了什麼，不繼承 `defaults:` 或其他檔；有 `tenants:` 就逐一列出其下的租戶，沒有就以檔名（去掉副檔名）當租戶 id；頂層是清單或純量時結束碼 2、點名旗標與路徑（空檔仍是沒有鍵的租戶，[#3445](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3445)）。讀法是 exporter 的 yaml.v3（經 `da-guard parse-tree` 的單檔模式，#2906）：未加引號的 `yes` 是字串 `"yes"`、日期在 `--json` 的 `written` 是原文、租戶 id `010` 就是 `"010"`；同一 mapping 寫兩次同一個鍵（`123` 與 `"123"` 算同一個鍵）或一個檔有多份文件時，以結束碼 2 結束並指名該檔。一樣需要 da-guard。

每個 `custom_` 指標去掉前綴、維度選擇器（`{queue="tasks"}`）與 critical 層的 `_critical` 後綴後的原始指標（`--json` 的 `tier` 是 `critical` 或 `warning`），比對的是平台 rule pack 本身（經 `da-read` 讀出；repo 裡直接跑時用 `$DA_READ_BINARY` 或 `$PATH`）：哪些平台告警讀這個指標、各自比對哪些門檻鍵，鍵的單位與平台預設值取自 threshold registry；指標名稱落在哪個 pack 的 `metric_prefixes` 下決定它屬於哪個 pack。不做名稱的模糊比對。rule pack 讀不到、或缺了 threshold registry 宣告的任何一份 pack 時以結束碼 2 結束，不會把「讀不到」或「只讀到一部分」當成「沒有告警讀它」。⚠️ **行為變更**（[#4519](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4519)）：`metric-dictionary.yaml` 與 `--metric-dictionary` 已移除，JSON 欄位也已改變（見下方）。


**輸出**

文字報告：先統計三類的數量（有平台告警讀、名稱落在某個 pack 的 `metric_prefixes` 下但沒有平台告警讀、不屬於任何 pack；落在 prefix 下只比對名稱，不代表該 pack 真的抓這個指標），再逐筆列出，例如 `read by MariaDBHighConnections — mysql_connection_usage_percent (% of max_connections; platform default 80)`；沒有平台預設值的鍵寫 `no platform default: off until the tenant sets it`。`custom_` 的值是原始指標的單位，平台的鍵可能換了量法（次數與百分比），報告最後提醒先比對再搬。租戶配置裡沒有 `custom_` 指標時只印 `No custom_ metrics found in tenant configs.`。`--json` 時是一個陣列，每個 `custom_` 指標一筆，含 `tenant`、`custom_metric`、`original_metric`、`tier`、`pack`（不屬於任何 pack 時為 `null`）、`coverage`（`read`／`pack-only`／`none`）、`platform_alerts`（`[{alert, keys: [{key, unit, default}]}]`，`default` 為 `null` 表示沒有平台預設值）；值依來源分欄：`--config-dir` 是 `served`（整天的 segment 清單，每段 `{from, to, value, severity}`，沒有列的段 `value` 為 `null`，da-guard 有給原因時帶 `reason`，例如 `disabled`、`value_unparsed`；限時的鍵另有 `expires`、`expired`），`--tenant-config` 是 `written`（檔案寫的原樣）。⚠️ 舊的 `current_value` 已移除（[#4027](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4027)）。

**範例**

```bash
da-tools analyze-gaps --tenant-config ./conf.d/db-a.yaml
```

**結束碼**

| 代碼 | 說明 |
|------|------|
| `0` | 成功 |
| `2` | 呼叫端錯誤：參數錯誤；`--config-dir`／`--tenant-config` 指到不存在的路徑（訊息指名是哪一個旗標）；`-o/--output` 指到的輸出路徑寫不進去（#1641）；輸入檔讀不到（內容不是 UTF-8 或不是合法 YAML；`--tenant-config` 的檔另含重複鍵、多份文件；訊息指名哪一檔，#1654、#2906）；頂層型別不對，一行點名旗標與路徑（`--tenant-config` 是清單或純量——空檔仍是沒有鍵的租戶）。⚠️ **行為變更**（[#3445](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3445)）：先前以 rc 0 結束，被當成沒有鍵的租戶；平台 rule pack 讀不到（找不到 `da-read`、rule pack 被拒收、缺了 registry 宣告的 pack，#4519）；`--config-dir` 底下有 exporter 解析失敗而整份跳過的檔或讀不到的檔或子目錄（權限不足、懸空 symlink；指向目錄的 symlink 除外；`ERROR` 行指名哪一檔，da-guard 的 stderr 逐行附在下面，每行加固定前綴，見上方說明）、整棵樹被 exporter 拒收，或找不到 da-guard／da-guard 執行失敗（#2115；`--tenant-config` 亦同，#2906）。⚠️ v2.9.0 映像對不存在的輸入路徑回 `0`，當成沒有 `custom_` 指標 <!-- image-caveat: v2.9.0 --> |

`walk_error` 不看目錄裡有沒有設定檔：`--config-dir` 底下任何一個執行身分列不出內容的子目錄（例如權限不足的 `docs/`，或 conf.d 剛好是 ext4 volume 根目錄、以非 root 執行時的 `lost+found`）都會讓本工具以 2 結束；以 `.` 開頭的目錄（例如 `.git`）不算，exporter 的載入本來就不進去。解法是把 `--config-dir` 指向不含該目錄的子路徑，或調整權限讓執行身分可以列出它。

---

#### validate-config

一站式配置驗證：YAML 格式、schema、routing、policy、版本一致性。

**用途**：CI/CD gate check；部署前驗證配置完整性。

**語法**

```bash
da-tools validate-config --config-dir <path> [options]
```

**前置需求：da-guard**（[#2115](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2115)、[#2906](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2906)）：每一列都經 `da-guard parse-tree` 讀 conf.d（ADR-203 步驟 4），沒有可用的 da-guard（找不到、執行失敗、比本工具舊）時一列都不跑，只輸出一列 `config_dir` 的 FAIL、結束碼 `2`，不論樹裡有沒有讀不了的檔。profiles 列另經 `da-guard effective` 讀 exporter 的答案；`guard_errors` 列另執行 da-guard 自己的檢查（`da-guard --config-dir <dir> --format json`，[#3387](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3387)）；policy_dsl 列只在有 policy 規則（`_policies` 或 `--policy-dsl`）時才讀租戶，沒有規則時照常 PASS（`No _policies defined — skipped`）。da-tools 映像已內建（`/usr/local/bin/da-guard`）。在 repo 裡直接跑 `python3 scripts/tools/ops/validate_config.py` 時，先 `make da-guard-build`（從本 checkout 的 Go 原始碼建到 `.build/da-guard`，需要 Go）並設 `DA_GUARD_BINARY=$PWD/.build/da-guard`，或把 da-guard 放上 `$PATH`；`make validate-config` 只認兩種來源：`DA_GUARD_BINARY` 已設就用它、不建，否則先建 `.build/da-guard` 再用它（沒有 Go 時印 ERROR、非零退出）。

**必需參數**

| 參數 | 說明 |
|------|------|
| `--config-dir <PATH>` | 租戶配置目錄 |

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--policy <FILE>` | 策略 YAML 的**路徑**，內含 `allowed_domains:` 清單（省略＝不限制）。⚠️ 供了但用不了 → exit 2（不是檔案、讀不到、非 UTF-8、不是合法 YAML、頂層不是 mapping），不再靜默略過（#1556）；檔裡沒有 `allowed_domains` 鍵（空檔、只有註解、鍵拼錯）或清單有非字串項目也是 exit 2，要明示不限制請寫 `allowed_domains: []`（#1649）。檔裡的 `min_generator_version` 與 `generate-routes` 同一套規則：本工具比它舊時結束碼 `2`（[#3142](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3142)）。⚠️ Breaking（[#3797](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3797)）：在任何列執行前判定並讀一次（與 `generate-routes --policy` 同一個 resolver）——讀不到、內容不是 mapping、不是可用的 policy、或 `min_generator_version` 比本工具新，都是結束碼 `2`、`--json` 下 stdout 為空（先前是 routes 列的 caller error，報告照出）；只收部署端 policy 的三個鍵，lint 政策改由 `--lint-policy` 給。只有 routes 列依這份 policy 判定：routes 列的阻擋錯誤全是 allowlist 拒收時，建議的修法是把 receiver 的 host 加進這份檔的 `allowed_domains`，或修正租戶的 receiver URL（[#3208](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3208)）。⚠️ **行為變更（[#3303](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3303)）**：`policy` 列移除——它以子字串（`domain`／`allowlist`／`blocked`）重挑 routes 已產出的警告，任何不阻擋的路由警告只要文字含其中之一（例如租戶 `domain-a`、`blocked-a` 的 clamp WARN）就被誤收成 FAIL；這類樹帶 `--policy` 時結束碼 `1` → `0`，`--json` 不再有 `policy` 列。真正的 allowlist 拒收本來就讓 routes 列 FAIL，結束碼不變。⚠️ v2.9.0 映像仍是舊行為 | （不限制） <!-- image-caveat: v2.9.0 --> |
| `--rule-packs <PATH>` | `rule-packs/` 目錄的路徑，供自訂規則 lint 使用；lint 的檔依 `lint --rule-pack-dir` 的宣告取（頂層 `rule-pack-*.yaml`／`.yml`，其他 YAML 點名，`custom_rules` 列 FAIL；[#3426](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3426)）。⚠️ 供了但用不了 → exit 2；**省略時整個 `custom_rules` 檢查列不會出現**（#1556） | （不跑此檢查） |
| `--lint-policy <FILE>` | 自訂規則 lint 的 policy 檔，原樣交給 lint 的 `--policy`（由 lint 判定與讀取，本工具不讀）；只與 `--rule-packs` 一起讀，單獨給是結束碼 `2`。lint 拒收它（讀不到、不是 mapping、有 lint 政策沒有的鍵）時 `custom_rules` 列是 caller error、結束碼 `2`（[#3797](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3797)；先前 lint 政策跟部署端 policy 共用 `--policy`，一份檔兩種讀法） | 內建 lint 政策 |
| `--policy-dsl <FILE>` | 獨立 Policy-as-Code DSL 檔的路徑（頂層 `policies:` key）。⚠️ 供了但用不了 → exit 2（五種形狀同 `--policy`）；修前的輸出與**完全不給旗標逐字相同**（#1556）。路徑與 UTF-8 在任何列執行前判定、檔只讀一次：讀不到或不是 UTF-8 是結束碼 `2`、`--json` 下 stdout 為空；內容（YAML、頂層、規則）仍由 `policy_dsl` 列判定（[#3797](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3797)：先前同一個檔讀兩次，第二次讀不到時讀成「沒有規則」或 traceback） | （只讀 `_defaults.yaml` 的 `_policies`） |
| `--version-check` | 一併跑版號一致性檢查 | false |
| `--json` | 以 JSON 輸出結果（供 CI 消費） | false |
| `--strict` | 傳給 `routes` 列：該列以 `generate-routes --validate --strict` 判定（哪些違規因此由 WARN 升為 FAIL，見 [generate-routes](#generate-routes) 的 `--strict`） | false |

**檢查項目**

- YAML 檔案可用性（可解析、UTF-8 編碼、頂層是 mapping）。⚠️ **後兩項是 v2.9.0 之後才加的**：你手上這顆映像遇到非 UTF-8 或頂層非 mapping 的檔案是丟 traceback、stdout 零位元組 <!-- image-caveat: v2.9.0 -->
- **字串欄位的引號**（`yaml_quoting`）：JSON Schema 標為字串（含 enum）的欄位，yaml.v3 把值讀成布林、數字、時間或 null 時 FAIL——conf.d 的每個讀取端都經 `da-guard parse-tree` 這樣讀（[#2906](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2906)），判準就是 parse-tree 給這個值的 tag：`channel: 1e3` 是浮點數 1000、`name: 2024-01-02` 是時間；`channel: yes` 是字串 `"yes"`，不列出（加不加引號讀到的值相同）。每筆列出檔案與欄位路徑（parse-tree 不給行號）；解法是加引號、不加 tag（`channel: "1e3"`）。租戶閾值也是字串欄位，所以 `mysql_connection_usage_percent: 70` 會被列出——寫成 `"70"`。允許布林的欄位寫了 YAML 1.1 布林字眼（`yes`／`no`／`on`／`off`，不論加不加引號）另列 WARN：那是字串，該欄位不收（`json_schema` 列同時 FAIL），寫成 `true`／`false`。明確的 `!!bool yes` 這類 yaml.v3 套不上的 tag 讓整份檔讀不了，由 `yaml_syntax` 列報出。租戶檔對照 `tenant-config.schema.json`，`_defaults*` 對照 `platform-defaults.schema.json`（其中 `_routing_defaults`／`_routing_enforced` 沿用租戶 schema 的 routing 定義）；**根目錄**平台檔（exporter 會讀的根目錄 `_` 檔：`_defaults*`、`_profiles.yaml`…）的 `tenants:` 區塊同樣對照 `tenant-config.schema.json`（[#2743](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2743)），`profiles:` 區塊裡每個 profile 的 `_custom_alerts` 對照同一份 schema 的 `customAlertList`（[#3647](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3647)）；其餘 `_*` 檔不讀。哪些值不是字串由 yaml.v3 的 tag 判定，哪些欄位是字串由 schema 決定（#2164）。schema 只收數值的欄位（目前是 `min_events`）則要寫成一般十進位：`0x10`、`010`、`1e1`、`+5` 這類寫法在送到 exporter 讀取端的途中會被改寫成 `16`、`8`、`10`、`5`，而這個欄位是照文字判的，所以同一列 FAIL，訊息直接給出改法（`min_events: 16`）；判準一樣是 parse-tree 的 tag 加上 schema 的欄位型別，不列寫法清單（[#3764](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3764)）。⚠️ **v2.9.0 映像沒有這一項** <!-- image-caveat: v2.9.0 -->
- **JSON Schema**（`json_schema`，[#2695](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2695)）：租戶檔對照 `tenant-config.schema.json`、`_defaults*` 對照 `platform-defaults.schema.json`、`_routing_profiles.yaml` 對照 `routing-profiles.schema.json`；**根目錄**平台檔（exporter 會讀的根目錄 `_` 檔：`_defaults*`、`_profiles.yaml`…）的每個 `tenants.<id>` 對照 `tenant-config.schema.json`——與租戶檔同一份定義，因為 exporter 與路由產生器把它當成該租戶自己的值合併——錯誤寫成 `_defaults.yaml: … @ /tenants/<id>/_routing/group_by`（[#2743](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2743)）；同一批檔案 `profiles:` 區塊裡每個 profile 的 `_custom_alerts` 也對照 `tenant-config.schema.json` 的 `customAlertList`，因為綁定該 profile 的租戶送出的就是這份清單，錯誤寫成 `_profiles.yaml: … @ /profiles/<name>/_custom_alerts/…`（[#3647](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3647)；子目錄平台檔的這兩個區塊沒有讀取端，不判定）。以上判定都是呼叫 `scripts/tools/lint/check_confd_schema.py` 的那一支，不另寫一份。違規時 FAIL、結束碼 `1`，每筆列出檔案、原因與 `@` 後的欄位路徑——例如 `_routing.group_by: alertname`（要的是 list）或 `_routing_defaults` 底下打錯的 key。判定的是 yaml.v3 讀到的值（經 `da-guard parse-tree`，[#2906](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2906)），所以允許布林的欄位寫 `yes`（字串）在這一列 FAIL。已在 `yaml_quoting` 列出的值，這一列當成已加引號來判定，不重報型別錯誤，所以 `mysql_connection_usage_percent: 70` 只出現在 `yaml_quoting`；加了引號仍不合 schema 的值照報，例如 `group_wait: 30`（`"30"` 沒有單位）或 `_silent_mode: true`（`"true"` 不在允許值內）。da-tools 映像帶有 Python 套件 `jsonschema` 與 `check_confd_schema.py`，這一列在映像裡會給出 PASS 或 FAIL（[#2744](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2744)）。在 repo checkout 直接跑、而環境沒有裝 `jsonschema` 時，這一列是 **WARN**（結束碼不變），明細寫 `Not checked against the JSON Schema: …`：這一列沒有給出結論。找不到 schema 檔是 FAIL、`caller_error: true`、結束碼 `2`，與 `yaml_quoting` 相同。⚠️ **v2.9.0 映像沒有這一項** <!-- image-caveat: v2.9.0 -->
- **路由**（`routes`）：這一列就是 `generate-routes --validate`，帶上你給的 `--policy` 與 `--strict`。那支指令結束碼 `0` 時這一列 PASS（它印出警告時是 WARN），`1` 時 FAIL，`2` 時 FAIL 且 `caller_error: true`；明細是它印出的內容。它判什麼、什麼會擋，見 [generate-routes](#generate-routes)；它報的共用鍵判決見下方「沒有讀取端讀的鍵」。這一列的建議照明細給：路由的行給路由的建議，`key verdict:` 的行給鍵的建議，兩種都有時兩段都給。其餘各列是在它之外另加的檢查。⚠️ v2.9.0 映像另有一列 `schema`，且租戶存在卻沒有產生任何 route／inhibit rule 的樹在那裡是 WARN <!-- image-caveat: v2.9.0 -->
- 自訂規則 lint（`rule-packs/` 的 deny-list）——**只在給了 `--rule-packs` 時**
- Profile 參照（租戶的 `_profile` 有沒有綁到 profile）：判定取 exporter 自己的答案（經 `da-guard effective` 的 `profile`，[#2115](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2115)），租戶從整棵樹讀、子目錄的租戶也算；profile 定義在任何根目錄平台檔的 `profiles:` 都算數（不只 `_profiles.yaml`）。`_profile` 看寫法＋繼承：寫在租戶自己條目（租戶檔或根目錄平台檔的 `tenants:`）卻沒綁到的報「unknown profile」；從 `_defaults.yaml` 繼承來的報「exporter 不從 defaults 檔綁 profile」並點名該檔。沒有 `tenants:` 的檔不算租戶：這一列在明細點名（`not a tenant: <檔>: …`，`--json` 也有），狀態不因此改變。exporter 丟掉或讀不到的檔、被拒收的樹，這一列 FAIL 並附 da-guard 的原因；找不到 da-guard，或 da-guard 本身失敗時 FAIL、結束碼 `2`（`--config-dir` 底下完全沒有設定檔時不會走到這一列：在任何檢查之前就以 `2` 點名拒收、不輸出報告，見下方結束碼表，[#3755](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3755)）（`yaml_syntax` 列另有點名的無法使用檔案（其 `unusable_files`）時為 `1`，與找不到 da-guard 相同；[#2725](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2725)）。da-guard 本身失敗指：跑不起來（例如沒有執行權限）、回了子命令不會用的結束碼、輸出不是它的 JSON 或缺本工具要讀的欄位（例如 `skipped`），或不認得本工具用的子命令與旗標（例如已發布的 v2.9.x 沒有 `effective`）——最後一種以同一組參數加 `-h` 的結束碼判定，不寫暫存檔、不讀 stderr。這幾種的建議是換新的／重建 da-guard（`make da-guard-build`），不是改設定檔。⚠️ 已知限制：da-guard 的子命令本身逾時或被 signal 終止（例如 OOM）時不在此列，該列照舊歸給設定樹、結束碼 `1`；子命令已回 exit 2、之後的版本探測（`-h`）逾時或被終止時，則會被報成太舊（結束碼 `2`）。閾值 profile 寫了路由層的鍵時這一列 FAIL、結束碼 `1`，每個 (檔案, profile, 鍵) 一行；判定取 route generator 自己記下的 [`routing_in_unread_location`](#guard)（`_grar_parse._unread_routing`，只取 profile 內的那些；哪些鍵、為什麼見該列；[#2904](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2904) 之前取 da-guard 的同名 finding），所以涵蓋任何根目錄平台檔的 `profiles:`、也包含沒有租戶綁定的 profile，樹上沒有租戶時亦同（[#2914](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2914)；先前只對 `_profiles.yaml` 發 WARN）。generator 讀不了這棵樹時這一列 FAIL、說明這項沒判（不會當成沒有 finding）。profile 裡的 `_` 開頭鍵有沒有讀取端讀，這一列不判，由 `routes` 列報的共用鍵判決報：依登錄表的 profile 層判，profile 有沒有租戶綁定、值有沒有被租戶自己的值蓋掉都一樣（`_custom_alerts`、`_silent_mode`、`_metadata` 在 profile 有人讀，不報；profile 裡的 `_profile` 永遠不生效，會報；[#3042](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3042)）。⚠️ profile 本身其餘的結構檢查（profile 不是 mapping、空 profile 時 WARN）與 `N profiles defined in _profiles.yaml` 的計數仍只讀 `_profiles.yaml`。⚠️ v2.9.0 映像只讀各租戶檔自己的 `_profile`、只認 `_profiles.yaml`；它的這一列對 profile 裡的 `_` 鍵（`_custom_alerts` 也算）報 WARN，也沒有 `unread_keys` 列 <!-- image-caveat: v2.9.0 -->
- 版號一致性——**只在給了 `--version-check` 時**
- Policy-as-Code DSL 評估（`_defaults.yaml` 的 `_policies`，或 `--policy-dsl`）；規則讀不懂（見 `evaluate-policy` 結束碼 `2` 那一列，#2961）時不評估任何規則：寫在 `_defaults.yaml` 的這一列 FAIL、結束碼 1，寫在 `--policy-dsl` 檔的（含 `policies:` 以外的頂層鍵）是呼叫端錯誤、結束碼 2；規則讀的值與 `evaluate-policy` 相同（閾值看 `/metrics` 發出的數字，見該節，#2115），租戶讀不到時這一列 FAIL 並附 da-guard 的原因（找不到 da-guard 或 da-guard 本身失敗時結束碼 `2`，`yaml_syntax` 列另有點名的無法使用檔案（其 `unusable_files`）時為 `1`，同 Profile 參照）。`/metrics` 沒有送出任何閾值（例如根目錄沒有 `defaults:`），或有設定了卻沒送出的閾值值（served-values 的 `unserved`）時，明細另起一行點名；判定不變，閾值規則只比 `/metrics` 實際送出的數字（[#2725](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2725)）
- **租戶宣告唯一性**：同一個租戶 id 被**兩個檔案**同時宣告時 FAIL。⚠️ exporter 對這個狀態的回應是**拒載整個 config dir**（`DuplicateTenantError`），所以後果不是「那一個租戶失去告警」，而是**這棵樹裡每一個租戶都失去告警**，而且發生在部署／重啟當下、CI 通過之後。最常見的成因是編輯器在 `db-a.yaml` 旁邊留下一份 `db-a.yml`，但判準是「一個 id、兩個檔」——換成 `archive/db-a.yaml` 一樣會擋（#1577）。⚠️ **v2.9.0 映像沒有這一項**：同一棵樹在那顆映像上回報 `Result: PASS`、exit 0 <!-- image-caveat: v2.9.0 -->
- **租戶檔名**（`tenant_file_name`，[#3157](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3157)）：租戶檔的檔名（去掉 `.yaml`／`.yml`）必須就是它在 `tenants:` 底下宣告的那一個租戶 id——tenant-api 以檔名當租戶 id，exporter 以 `tenants:` 的 key 當 id，所以 `es.yaml` 宣告 `es-prod` 等於同一個租戶有兩個 id（RBAC、稽核紀錄與 portal 連結對不上它的 metric，tenant-api 也以 `id_mismatch` 拒絕寫入）。FAIL、結束碼 1，每個檔一行，寫出宣告的 id 與該改成的檔名；一個檔宣告多個租戶也 FAIL，建議拆成一個租戶一個檔。挑檔方式與 exporter 相同：整棵樹都看（子目錄的檔以它自己的檔名比對），`_`、`.` 開頭的檔不看；沒有宣告租戶的檔不比對；比對分大小寫。⚠️ **變嚴格**：檔名與租戶 id 不同的樹過去會通過；把每個檔改名為 `<id>.yaml`（宣告的 id 就是 `/metrics` 已在用的那個）。⚠️ **v2.9.0 映像沒有這一項** <!-- image-caveat: v2.9.0 -->
- **根目錄 defaults**（`root_defaults`）：依 exporter 的解法檢查**根目錄** `_defaults.yaml` 的 `defaults:`，自己判兩件事。其一是結構：**值是 mapping 或 list** 時 exporter **丟掉整份檔**——所有平台閾值與 `state_filters:` 等同檔的頂層鍵一起失效（da-guard 結束碼 3），FAIL；**空值**（`k:`、`~`、`null`）FAIL 並指出沒有值。[#2518](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2518) 之前它被當成 0 閾值送出；現在它實際改變什麼，取決於樹的其他部分（另一種拼法、`optional_overrides:`、`<<:` 合併），這一列不下判斷。結構的判定與 `deprecate` 的載體體檢共用（#1414）。其二是路由：`defaults:` 底下出現路由鍵（`_routing` 或 `_routing_` 開頭，路由產生器按名讀的那些），不論值為何都 FAIL；`_routingProfile` 這類帶 `_routing` 前綴卻不是路由鍵的拼法，由 da-guard 判（見下）。`defaults:` 只放數值閾值；路由預設值寫在頂層的 `_routing_defaults:`。⚠️ 在這裡放一個 `_routing` mapping，損失的不只是路由：exporter 把根目錄的 `defaults:` 當成純數值讀取，解不進去就**整個區塊丟棄——所有平台閾值一起失效**，而載入本身照樣回報成功；路由產生器也從不讀 `defaults:`。`defaults:` 底下其他 `_` 開頭的鍵這一列不再判（[#4031](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4031)；先前列為 WARN，#3045）：登錄表沒有的鍵與 merge 會丟掉的 `_metadata`，由鍵判決在 `routes` 列以 error 報在這份檔上，沒有任何租戶時也照報（例如 `unread … (merge_dropped) — no tenant`）；登錄表上的鍵見下。子目錄的 `_defaults.yaml` 不在這一列的判定範圍（#2291）。da-guard 判為 error 的另外三件事由 `guard_errors` 列報，這一列不再重複（[#3387](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3387)）：exporter 讀不了的純量（`abc`、`false`、`0x10`、`.nan`、`NaN`、布林、日期、`70:critical` 等；只拒收那個 key，檔案照常載入——`root_default_refused`）、`defaults:` 底下登錄表上的 `_` 鍵（例如 `_expected_exporters`、`_silent_mode`、`_severity_dedup`；值傳不到任何租戶，`/effective` 卻顯示為繼承值——`root_defaults_reserved_key`；修法依鍵而定：讀得到的鍵寫進各租戶自己的條目，`_routingProfile` 這類沒有任何讀取端讀的鍵、根目錄 `state_filters:` 沒宣告其 filter 的 `_state_<f>`，則是刪掉或宣告 filter，[#4031](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4031)），以及根目錄載體沒有 `defaults:` mapping 而頂層有合併會取的鍵（`root_defaults_unwrapped`）。⚠️ **v2.9.0 映像沒有這一項** <!-- image-caveat: v2.9.0 -->
- **da-guard 的 error**（`guard_errors`，[#3387](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3387)）：執行 da-guard 自己的檢查（`da-guard --config-dir <dir> --format json`，取 `report.findings`），`severity: error` 的 finding 不論 kind 一律 FAIL——嚴重度只有 da-guard 一個來源，da-guard 之後新增的 error kind 這一列自動跟上；warning 不在這一列。每筆一行寫出 kind、field（鍵；有些 kind 的 field 帶 `<檔案>:` 前綴）、受影響的租戶與 da-guard 的訊息；kind、field、訊息都相同、只差租戶的（例如子目錄 `_defaults.yaml` 的同一個鍵被底下每個租戶繼承）合併成一行並列出租戶（超過 5 個時寫 `(+N more)`）。各 kind 的意思與修法見 [`guard`](#guard) 的 finding 表。da-guard 的結束碼：`0` PASS；`1` FAIL；`3`（exporter 的 load 丟掉或讀不了的檔）FAIL，點名那些檔並附 da-guard 的 stderr，其餘檔的 error 照列；`4`（樹裡有路由或 domain policy，da-guard 不判，由 `routes` 列判）**不算 FAIL**，PASS 明細註明；`2` 與 da-guard 本身不可用（找不到、太舊、輸出不是它的 JSON）照 `profiles` 列的慣例：FAIL，找不到／太舊／壞掉的 binary 是 caller error（結束碼 `2`）。⚠️ **行為變更（[#3387](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3387)）**：這一列取代先前逐列手寫、各鏡像一個 da-guard finding 的列——`values_not_served`（`value_not_served`、`custom_alert_duplicate_series`、`custom_alert_rejected`）、`defaults_wrapper`（`defaults_toplevel_ignored`）、`schedule_null`（`schedule_null_value`）、`custom_alert_cap`（`custom_alert_over_cap`），以及 `root_defaults` 中對應 `root_default_refused`、`root_defaults_reserved_key`、`root_defaults_unwrapped` 的部分；那些列已刪除，`--json` 消費端改讀 `guard_errors`。先前沒有任何一列鏡像的 da-guard error 現在也 FAIL，同一棵樹結束碼 `0` → `1`：例如子目錄 `_defaults.yaml` 寫了根目錄沒宣告的閾值鍵（`subtree_default_undeliverable`）、子目錄 `_defaults.yaml` 的保留鍵（`subtree_default_reserved_key`）、`cardinality_exceeded`、`metrics_not_gatherable`。⚠️ **v2.9.0 映像沒有這一項** <!-- image-caveat: v2.9.0 -->
- **沒有讀取端讀的鍵**（在 `routes` 列，[ADR-205](adr/205-keys-no-reader-reads-are-judged-by-measurement.md)）：`routes` 列（`generate-routes --validate`）報出共用判決（`da-guard key-verdict`，與 `da-tools explain-keys` 同一份），判每個租戶的每個 key 在一天中任一時段有沒有讀取端讀；判決與執行的時刻無關，只有 `expires:` 是否已過依執行當下判（[#3835](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3835)、[#3883](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3883)）。每個問題一行、以 `key verdict:` 開頭，寫出檔案、等級（`error`／`warning`／`notice`）、種類（`unread`、`disable_noop`、`disable_cascade`、`value_unread`、`dead_entry`：排程裡永遠不會送出的條目，#3502；`schedule_unread`：保留鍵寫了讀取端不讀的時窗或 expires，#3834；`series_collision`：同一租戶的兩個鍵送出同一條 series，[#5198](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5198)，在 `validate-config` 改由 `guard_errors` 以 `metrics_not_gatherable` 報，這一列不重複）、key、原因與受影響的租戶；base 寫 `disable` 時連帶關掉的同族鍵（`_critical`、維度鍵）是 exporter 讀了才關的，判為有讀；它寫在租戶自己檔裡時報 `disable_cascade`（warning，寫出被哪個 base 關掉），繼承來的不報（[#3046](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3046)）；平台檔或 profile 的同一個問題只有一行。沒有讀取端讀的鍵一律 `error`，不論寫在租戶檔、profile、子目錄 `_defaults.yaml` 或根平台檔的 `tenants:`；例外是只因 `disable` 沒關到東西（`disable_noop`）的 `warning`，與 `_state_<filter>` 指向平台沒宣告的 filter 的 `notice`（[#3394](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3394)）。鍵有讀取端讀、但 exporter 讀不懂它的值時報 `value_unread`，原因是讀取端自己的說明（一句固定的話，不帶值本身，[#3703](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3703)）：`_silent_mode`、`_state_<filter>`、`_severity_dedup` 不認得的字，`_metadata` 裡 exporter 不認得的欄位（以 Go 的 `TenantMetadata` 為準）或解不開的值，指到不存在 profile 的 `_profile`。在寫它的檔與層判，不在合併後的值上判。租戶檔裡的是 `error`；profile 與根平台檔 `tenants:` 裡的是 `notice`，profile 的那一筆列出綁定它的租戶，不算到它們頭上（[#3591](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3591)）；例外是讀不懂的 `_expected_exporters` 與還寫著 `db_type` 的 `_metadata`，每一層都是 `error`。profile 裡的 `_` 鍵另依登錄表的 profile 層直接判，不經租戶：原因是 `unregistered`（登錄表沒有）、`retired`（已退役）或 `not_read_in_profile`（登錄表有、但不在 profile 讀，例如 `_profile`），不隨有沒有租戶綁定而變，並列出綁定它的租戶，沒有租戶綁定時寫 `no tenant`；profile 裡的路由層鍵（例如 `_severity_dedup`、`_routing_defaults`）在 `profiles` 列 FAIL，`routes` 列也報一筆（[#3042](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3042)）。有租戶綁定的 profile 寫了只在 `optional_overrides` 宣告、沒有平台值的鍵（exporter 不填入）判為 `unread`、原因 `profile_not_filled`、等級 error，掛在 profile 檔。沒有租戶綁定的 profile 上的閾值鍵不判（會不會出列要在租戶上才量得到），每個鍵報一筆 `notice`（種類 `profile_not_judged`、原因 `profile_unbound`），不擋，只把「沒判」和「判了沒事」分開（[#3395](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3395)）。租戶檔（檔名不以 `_` 開頭）頂層 `tenants` 以外的 key（平鋪的閾值、`defaults:`、`optional_overrides:` 等）不屬於任何租戶、沒有讀取端讀：每個 key 一筆 `unread`（error，原因 `tenant_file_top_level`），掛在該檔、租戶寫 `no tenant`（[#3671](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3671)）。子目錄 `_defaults.yaml` 的 defaults 寫了 exporter 不套用的保留鍵（含排程寫法，例如 `_silent_mode: all`）：每個檔與鍵一筆 `unread`（error，原因 `subtree_default_reserved_key`），掛在該檔、列出繼承它的租戶；與 da-guard 主檢查的同名 finding 是同一份集合（[#3881](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3881)）。根目錄 `_defaults.yaml` 的 `defaults:` 寫了登錄表沒有的 `_` 鍵，或 merge 每一層都丟掉的 `_metadata`：每個鍵一筆 `unread`（error，原因 `unregistered` 或 `merge_dropped`），掛在該檔；列出拿到這個值的租戶，沒有租戶拿到時寫 `no tenant`——`_metadata` 一律如此（merge 丟掉它），樹裡沒有租戶或每個租戶都自己覆寫時也是（[#4031](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4031)）。**判到就擋**（[#3016](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3016)）：有 `error`，`routes` 列 FAIL、exit 1；只有 `warning` 時該列 WARN，`notice` 不改變它的狀態。判決給不出來也是 FAIL，與 tenant-api「判不了就不收」一致：da-guard 本身失敗是 exit 2，樹的內容擋住判決（例如 Policy-as-Code 拒收的規則）是 exit 1。只有路由設定的樹沒有閾值鍵，不因沒有根平台檔而失敗。sharded 模式只驗單一隊的目錄時沒有根平台檔，要驗組裝後的目錄。平台什麼都沒宣告（沒有 `defaults:`，或 `defaults: {}`，也沒有 `optional_overrides:`）時，每個閾值鍵都會被報成 unread（例外是平台預設啟用的閾值，它們由讀取端內建，判為有讀；以及根目錄 `dimensions:` 宣告了 label 的維度鍵與它們的 base：維度鍵照送，base 寫 `disable` 會連帶關掉它們），`routes` 列的建議改成「補上平台宣告，不要刪 key」。另轉印 exporter 對租戶 key 的兩項檢查（`key_checks`）：維度 key 的 `version` label 不合 exporter 的檢查，與用了舊拼法的 key（#1231 改名）；每行點名指標名與 key 的替身，不印 key 原文（#3703）。⚠️ **v2.9.0 映像沒有這一項** <!-- image-caveat: v2.9.0 -->
- **平台預設啟用的閾值**（`platform_defaults`，[#3832](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3832)）：讀取端內建了平台預設啟用的閾值（threshold registry 裡 `arming: default` 的鍵）與平台的值，墊在根 `_defaults.yaml` 之下（[ADR-201](adr/201-conf-d-defaults-are-inherited-level-by-level.md) §11）；這一列逐鍵說明你的樹怎麼處理它們。第一行印出內建表的摘要：exporter、tenant-api 與 da-tools 各有自己的發布線，摘要相同才是帶同一張表。之後每個鍵一行：`builtin`——根層 `defaults:` 沒給值（沒寫、寫成 `null`，或寫了 exporter 讀不了的值），由內建層給平台值，附 `/metrics` 送這個平台值的租戶數（沒寫、寫成 `null`，或寫了讀不懂、改用預設的租戶都算；在子目錄、profile 或自己的檔裡給了數字或寫 `disable` 的不算；看的是租戶值的預設，不看時窗與 `expires:`）；`overridden`——根層給了數字，附那個數與平台值，兩者相同時註明這是複製品：它釘住當天的數字，刪掉就會跟著平台之後的校準（見 [`migrate-builtin-defaults`](#migrate-builtin-defaults)）；`opted_out`——根層寫了 `disable`，每個租戶繼承、整族關閉，子目錄、profile 或租戶自己給了值的除外。再來每個 rule pack 一行，列出平台不給值、內建層以 off 宣告的鍵（`arming: operator`，[#4163](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4163)）：每個鍵附「設了門檻或 `disable` 的租戶數／全部」，`0/N` 表示它的告警對所有租戶都不會響（沒部署的 rule pack 也是這樣讀，部署了哪些 rule pack 由部署規則的那一步決定，這一列不判）；根層給了數字或 `disable` 的照寫出。答案全部來自 da-guard（`da-guard effective` 的 `builtin_defaults`，含 `off`），這支工具不另讀 registry。樹裡沒寫某個預設啟用鍵是正常狀態：它跟著平台之後的校準。要整個平台用自己的數字，就在根層 `defaults:` 寫那個數（也等於釘住）；整個平台不要，就在根層 `defaults:` 寫 `disable`；某個子目錄或租戶不要，就在那裡寫 `disable`。**只是說明**：PASS，不影響 exit code。根平台檔讀不了時是 WARN，說明內建層已撤掉、沒有任何租戶拿到預設列——根層可能寫著覆寫與退出，這時送平台值等於替你打開關掉的告警。判不了時是 WARN，寫「not checked」：da-guard 無法回答（包括比本工具舊、沒有 `builtin_defaults` 的 da-guard），或 exporter 載入時整份丟掉別的檔（它的租戶沒被算進去）。⚠️ v2.9.0 映像沒有這一列 <!-- image-caveat: v2.9.0 -->
- **跨檔的 tier 倒置**（`tier_inversion`，[#3691](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3691)）：租戶實際拿到的 critical 閾值不比 warning 嚴。判的是 `da-guard served-values --schedules-only` 給每個租戶的值，逐時段比對，不看單一檔案，也不讀單一時刻，所以結論不隨一天中的執行時刻改變，只有某個 `expires:` 在兩次執行之間到期時才會不同（[#3877](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3877)）；因為不看單一檔案，profile 的 `<base>_critical` 對平台檔的 `<base>`、某個時段對另一層的預設值，這類跨檔倒置也判得到。比的是同一個 `metric_key` 下，該租戶在每個時段拿到的最大 warning 值與最大 critical 值（維度鍵也算在內），因為出貨規則包的閾值 recording rule 都是 `max by(tenant)`，告警比的就是這兩個值。「嚴」的方向取自出貨告警的比較（`metric_observed_map.yaml` 的 `direction`）：`>` 要 critical 高於 warning，`<` 要低於；兩者相等也算倒置。只有 warning 與 critical 兩層都有出貨告警在比（對照表裡 `<base>` 與 `<base>_critical` 各有一筆、方向相同）的鍵才判：只正規化 warning 層的規則包（例如 `kafka_broker_count`）沒有 critical 告警，談不上倒置；對照延後判的 version-aware `container_*` 也不判。沒有租戶綁定的 profile 不在讀數裡，也不判。每個倒置一行（租戶、鍵、時段、兩個值），至多 5 行、其餘寫「+N more」。**有倒置時 FAIL**：critical 會先響或同時響，severity dedup 再把 warning 一直靜音。讀不到時是 WARN，寫「not checked」；exporter 載入時整份丟掉的檔，其租戶不在讀數裡，也是 WARN「not checked」並列出那些檔。某段時間 `/metrics` 無法 gather（那段時間任何租戶都什麼都不送）不判，明細最後一行寫出是哪些時段——檢查在那段時間之內執行也一樣；一整天都無法 gather 時什麼都沒判，是 WARN「not checked」，不是 PASS（[#3991](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3991)）。⚠️ v2.9.0 映像沒有這一列 <!-- image-caveat: v2.9.0 -->
- **送出了但沒有告警比較的鍵**（`no_alert`，[#3591](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3591)）：exporter 在一天中任一時段有送出、但出貨的告警規則都不比較的閾值鍵（送出的等級也取整天的，讀 `served-values --schedules-only`；結論與執行的時刻無關，[#3883](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3883)；`/metrics` 收集不了的時段什麼都沒送，不讀等級，明細最後一行寫出是哪些時段；一整天都收集不了時是 WARN「not checked」，[#3991](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3991)），例如根 `defaults:` 的錯字（`mysql_connectoins`），或規則包沒有 critical 層時的 `<key>_critical`。以 `metric_observed_map.yaml` 判斷（由 `check_threshold_observed_map.py` 守住與規則包一致；舊拼法照 exporter 的正規拼法查，維度鍵看它的 base，以 `"95:critical"` 寫成 critical 的值查 `<key>_critical`、行尾標 `(served as critical)`）；對照延後判的 version-aware `container_*` 不報。每個鍵一行（正規拼法、不含維度，critical 層另一行），列出寫它的檔與受影響的租戶，各至多 5 個、其餘寫「+N more」；行數的上界因此是平台宣告的鍵數。**永遠只是建議**：有發現時是 WARN、exit 0；判不了（`routes` 列給不出鍵判決、對照讀不到）也是 WARN，寫「not checked」。只認出貨的規則包，客戶自己的 Prometheus 規則讀的鍵也會列出，這時照原樣留著即可。

⛔ **以報表實際印出的列為準**（`Total: N checks` 那一段）。這份清單先前列著一個叫「Tenant 名稱一致性」的項目，而**沒有任何檢查在做那件事**——實測檔名 `hotel.yaml` 宣告租戶 `totally-different`，六項全 PASS、exit 0；同時它漏掉了四個真的會跑的檢查。條件式的那幾項省略對應旗標時**整列不會出現**，不是靜默通過。

**輸出**

驗證結果摘要（通過/失敗列表）。

**JSON 輸出（`--json`）**：stdout 恰好一份 JSON 文件，頂層是**陣列**，每個元素是報表的一列（一項檢查）。列的鍵分兩種——必有鍵每列都在；可選鍵只在下表條件成立時出現，**條件不成立時鍵整個不存在**（不是空陣列或 `null`），所以消費端讀可選鍵要用 `.get()` / `// empty`，不要直接索引。

| 鍵 | 必有／可選 | 型別 | 出現條件與意思 |
|----|-----------|------|----------------|
| `check` | 必有 | string | 檢查名（`yaml_syntax`、`json_schema`、`routes`……，以實際印出的列為準） |
| `status` | 必有 | string | `pass` / `warn` / `fail`（小寫） |
| `details` | 必有 | string[] | 該列的明細行，可為空陣列 |
| `caller_error` | 必有 | bool | 這個 FAIL 源自呼叫端（路徑、環境、前置工具）而非設定本身，或是路由面無法當作輸入的 conf.d 樹形（[ADR-201](adr/201-conf-d-defaults-are-inherited-level-by-level.md) §9）；結束碼 `2` 依它判定（見下方結束碼表） |
| `unusable_files` | 可選 | string[] | **只在 `yaml_syntax` 列**、且有讀不到的檔時出現：該列點名的檔 |
| `skipped_unusable_files` | 可選 | string[] | 有檔讀不到時，出現在**其餘會讀 `--config-dir` 的列**：這一列的答案不含這些檔。不讀設定樹的列（例如 `versions`、`custom_rules`）不會有 |
| `skipped_nested_files` | 可選 | string[] | 該列的平面讀取器實際略過了子目錄裡的檔時出現（見下方 [Hierarchical conf.d](#hierarchical-confd)） |
| `suggested_action` | 可選 | string | `status` 不是 `pass` 時出現：建議的下一步 |
| `docs_link` | 可選 | string | 與 `suggested_action` 成對出現：說明頁 URL |

⚠️ 「哪些檔讀不到」要讀兩個鍵：`yaml_syntax` 列在 `unusable_files`、其餘各列在 `skipped_unusable_files`；健康的樹上兩者都不存在。鍵集合由 `tests/shared/test_json_stdout_contract.py` 守住——多出未列在上表的鍵會讓測試紅（#1653）。

`--config-dir` 不是目錄、或沒有可用的 da-guard 時，沒有任何一列執行：結束碼 `2`，`--json` 下 stdout 為空，stderr 印 `ERROR: …`（⚠️ Breaking，[#3617](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3617)：先前是只有一列 `check: "config_dir"`、`caller_error: true` 的文件）。其他列有 `caller_error: true` 時，是部分答案：文件照常輸出、結束碼 `2`。⚠️ v2.9.0 映像在這條路徑 stdout 是空的 <!-- image-caveat: v2.9.0 -->

**範例**

```bash
da-tools validate-config --config-dir ./conf.d
da-tools validate-config --config-dir ./conf.d --policy ./policy.yaml
```

**結束碼**

| 代碼 | 說明 |
|------|------|
| `0` | 沒有 FAIL（可能有 WARN——包含下方 [Hierarchical conf.d](#hierarchical-confd) 那種列沒涵蓋子目錄檔的情況；看 `Result:` 行） |
| `1` | 驗證失敗（一項或多項），或 `--config-dir` 底下（子目錄以下）有檔案或目錄讀不到。⚠️ 命令列上的路徑（`--policy` / `--rule-packs`）讀不到算 `2`，不算這一碼 |
| `2` | 呼叫端錯誤（參數、路徑、環境），不是你的設定有問題；路由面無法當作輸入的 conf.d 樹形也是這一碼（[ADR-201](adr/201-conf-d-defaults-are-inherited-level-by-level.md) §9，見下方 [Hierarchical conf.d](#hierarchical-confd)）。`--config-dir` 不存在、da-guard 列不出它的根目錄，或裡面沒有任何設定檔：一行點名 `--config-dir`，不輸出報告。`--rule-packs` 由 `lint` 判定：不存在、列不出內容或空目錄時 `custom_rules` 列為 `caller_error`、整體 `2`，報告照常輸出，該列帶 lint 點名的那一行（lint 稱它 `--rule-pack-dir`）。⚠️ Breaking（[#3755](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3755)）：列不出的根目錄、空或列不出的 `--rule-packs` 先前是 `1`；空的 `--config-dir` 先前是 `2` 加一份部分報告。⚠️ v2.9.0 映像不區分這一碼 <!-- image-caveat: v2.9.0 --> |

##### Hierarchical conf.d

**階層式 `conf.d/`（子目錄裡有設定檔）**：`routes` 列自 [#2326](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2326) 起與 exporter 一樣讀整棵樹（路由面的階層語意見上方 `generate-routes` 的「階層式 conf.d」）；conf.d 樹被路由面拒收時（例如子目錄有 `_routing_enforced`），`routes` 列 FAIL、點名該檔，結束碼與 `generate-routes` 相同（`2`）。仍有**平面**讀取的是 Policy-as-Code 列找根目錄 `_defaults.yaml` 那一步，exporter 則遞迴讀整棵樹。當某一列的讀取**實際略過了**子目錄裡的檔，那一列就**不會回 PASS**：原本的 PASS 降為 WARN，且不論狀態都多一行具名被略過的檔（前 5 個，其餘 `(+N more)`；完整清單在 `--json` 該列的 `skipped_nested_files`）。只找根目錄 `_defaults.yaml` 的那一步（Policy-as-Code 的 `_policies` 從這裡來）略過的只有子目錄裡的 `_defaults.yaml`。因此只要子目錄裡有 `_defaults.yaml`（標準 ADR-201 樹），Policy-as-Code 列即使沒有任何 `_policies` 也會是 WARN、具名該檔——「沒有 policies」這個答案是沒打開它就得出的。哪幾列受影響是執行時觀測出來的，不是寫死的清單；沒碰到讀取器就回答的列維持 PASS。⚠️ 觀測不到的：以檔名直接開根目錄檔的讀取——`profiles` 的結構檢查只讀根目錄的 `_profiles.yaml`（租戶的 `_profile` 參照則從整棵樹判定）。Policy-as-Code 列的租戶是從整棵樹評估的（[#2115](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2115)），它那一行點名的只是子目錄 `_defaults.yaml` 裡的 `_policies` 不會被讀——把 `_policies` 放在根載體（或用 `--policy-dsl`）。不要攤平樹或把 `--config-dir` 指向子目錄：那會丟掉租戶繼承的根預設值。⛔ **結束碼不帶這個訊號**：WARN 照舊是 `0`——要知道每一列是否涵蓋每個檔，看 `Result:` 或 `--json`，不要看結束碼（#1652）。⚠️ v2.9.0 映像沒有這項：同一棵樹在那顆映像上是 `[PASS] routes  0 routes`、`Result: PASS` <!-- image-caveat: v2.9.0 -->

---

#### config-diff

比較兩個配置目錄（conf.d）各自「渲染」出來的結果，產出 blast radius 報告：每個變更影響哪些租戶。

**用途**：GitOps PR review；平台檔（`_defaults.yaml`、`_profiles.yaml`、根目錄 `_platform.yaml`、路由預設）的變更也會報出它影響到的租戶。

**語法**

```bash
da-tools config-diff --old-dir <path> --new-dir <path> [options]
```

**必需參數**

| 參數 | 說明 |
|------|------|
| `--old-dir <PATH>` | 舊配置目錄（base）。路徑上什麼都沒有、或沒有設定檔時視為第一次匯入，所有租戶都算新增。其他不能用的情況都是結束碼 `2`、stderr 一行點名旗標與路徑：一般檔案；symlink 迴圈（`ls` 看得到那個項目，先前與不存在逐字相同、被當成第一次匯入、結束碼 1，[#3392](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3392)）；懸空 symlink、一般檔案底下的路徑、目錄 stat 得到但列不出內容（例如 0311）——這三種先前都被當成第一次匯入、結束碼 1（[#3693](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3693)）；判定時存在、讀取前才被刪掉的目錄也是結束碼 `2`（先前被當成第一次匯入，[#3721](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3721)） |
| `--new-dir <PATH>` | 新配置目錄（PR）。不存在、列不出內容、或沒有任何設定檔時是結束碼 `2`，stderr 一行點名旗標與路徑、不輸出報告（先前列不出內容與沒有設定檔都報成 `has no config file`，[#3693](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3693)） |

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--at <RFC3339>` | 讀排程、靜默與維護時段的時間點，兩側共用並印在報告上；CI 建議傳 base commit 的時間（`git show -s --format=%cI <base>`） | 執行當下 |
| `--format {markdown,json}` | 輸出格式 | `markdown` |
| `--json-output` | 等同 `--format json` | false |

**比較什麼**（[ADR-204](adr/204-config-diff-compares-rendered-output.md)）：config-diff 不自己讀 YAML，而是兩側各跑一次把 conf.d 變成線上設定的兩支程式，再比較結果：

- `da-guard served-values --at <時間> --schedules --disable-effects`：exporter 對每個租戶實際送出的閾值、severity、設定、state filter、custom alert，以及每個 `disable` 是否真的少送了什麼。
- 路由產生器 `generate_alertmanager_routes.py --output-configmap`：完整的 Alertmanager 設定。route 節點以 matcher 路徑為身分，比較 receiver、`group_by`、`group_wait`、`group_interval`、`repeat_interval`、`continue`；另比較 receiver 定義與 inhibit rules。

兩支都需要 da-guard（映像內建；repo 內先 `make da-guard-build`，或設 `DA_GUARD_BINARY`）。

**報告區段**：Not Computed / Not Compared（有面向沒算出結果時）、Platform Settings、Tenants Added / Removed、Routing Changes、Custom Alert Changes、Tenant Setting Changes、Keys the Exporter Drops、Other Served Changes，以及閾值變更表（Threshold Changes）。每個區段裡同一個變更只列一次，後面寫它影響的租戶：一個時寫租戶名，多個時寫租戶數與前 5 個名字（其餘寫成「(+N more)」），所以一個平台預設改到 1000 個租戶也只占一行。值來自 PR 的檔案：表格以外放在 code span 裡，閾值表的欄位則跳脫 `|` 與換行；receiver 的憑證欄位只報「有變」，前後值都遮成 `<redacted>`；同一個憑證值（字串或數字）出現在其他欄位（YAML anchor／alias 或手抄）時也遮掉，報告頂端註記遮了幾處。比對的是完整的值，8 個字元以上的值出現在較長的字串裡也遮；只抄一部分、或改寫過（大小寫、URL 編碼）的副本遮不到。

**變更分類**（閾值表）

| 分類 | 含義 | 影響 |
|------|------|------|
| `tighter` | 閾值下降 | 可能增加告警 |
| `looser` | 閾值上升 | 可能減少告警 |
| `added` | 新增 metric key | 新增 alert 覆蓋 |
| `removed` | 移除 metric key | 失去 alert 覆蓋 |
| `toggled` | enable ↔ disable（exporter 停用與否：served-values 的 `keys[].reason` 為 `disabled`） | 開啟或關閉 alert |
| `modified` | 複雜值變更 | 需人工審閱 |

租戶寫了、但 `/metrics` 沒有出列的閾值 key（served-values 的 `unserved`，例如 base 不在任何 defaults carrier 裡；值為 `disable` 等關掉的不算），在表裡的值後面標 `(not served)`，JSON 該筆另帶 `not_served`（沒出列的那一側，`"old"`／`"new"`）。exporter 停用的一側（served-values 的 `keys[].reason` 為 `disabled`，寫法不拘，例如 `OFF`；閾值列上的 `disable:critical` 不是停用）表裡顯示 `disabled`，JSON 該筆另帶 `disabled`（同樣是側別清單）；先前由工具自己讀值判斷（[#3140](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3140)）。一側出列、另一側寫了但沒出列的 key，開始出列報成 `added`、停止出列報成 `removed`，即使寫的數字沒變——那正是告警開始或停止生效的變更（[#3022](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3022)）。

**平台設定（`_` 開頭檔的頂層鍵）**：兩側的 `_` 開頭檔（任何深度）逐鍵比較，值變了的鍵列在「Platform Settings」。哪些鍵比得出效果、報告怎麼分組、哪些算進結束碼，見下方 [config-diff 的平台設定](#config-diff-的平台設定)。

**Custom Alert 區段不判定消音**：讀的是 exporter 送出的 row，`threshold` 是 `<值>:<severity>`，`op`／`window`／`for` 的變更以 `recipe_id` 不同呈現；不再送出的 recipe 列為 removed，註明原因取自 served-values 的 `custom_alerts[]`（[#3140](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3140)）：沒有條目叫這個名字是刪除；每個同名條目的 `status` 都是 `disabled` 時標 **DISABLED (alert silenced)**；都因門檻被拒收（`refused`：`non_finite`／`unparsed`）時寫明，da-guard 以 `value_not_served` 報它；其他情形（其他欄位被拒、da-guard 太舊沒有 `custom_alerts`、租戶整個不見）仍註明分不出是刪除、停用或被拒收。

**JSON 輸出**：頂層 `schema` 為 `da-tools.config-diff/v1`，另有 `at`、`exit_code`、`masked_by_value`（憑證值出現在非憑證欄位而被遮的處數）、`views`（`served` 與 `routes` 各自的 `status`：`computed`／`not_computed`／`not_compared`，與 `reason`）、`tenants_added`、`tenants_removed`、`uncovered_files`（有要審的平台設定的檔）、`platform_settings`（每個值變了的鍵一筆；沒有讀取端讀的檔與讀不了的檔整檔一筆，`key` 為 null：`file`、`key`、`change`、`status`、`note`、`views`）。`views` 另有 `platform`（parse-tree 的讀取結果），以及 base 側有渲染出來時的 `base_verdict`（base 側 `da-guard key-verdict` 的結果，`not_computed` 時結束碼 2）。`base_refused` 列出 base 側這一版拒收的設定（擋下整棵樹的判決，例如已移除的欄位；兩支渲染程式都不讀它們）：`file`、`key`、`line`、`tenants`、`changed_tenants`（本報告裡有變更的那幾個租戶）；整個檔被拒收時（解不開，或根目錄 `_policies` 讀不了）`tenants` 為空，解不開時 `key` 為空字串；Markdown 報告對應「Base Side Settings This Version Refuses」一節，最多列 20 條。它只是點名，不影響結束碼（[ADR-204](adr/204-config-diff-compares-rendered-output.md) §3，[#4600](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4600)）。各類變更一筆一個項目，帶它影響的租戶清單（`tenants`）：`threshold_changes`、`setting_changes`、`custom_alert_changes`、`dropped_key_changes`、`other_served_changes`、`route_changes`（另帶 `paths`）、`receiver_changes`（另帶 `receivers`）、`inhibit_changes`。同一個平台變更影響多個租戶時只有一筆。`disable_warnings`（同樣帶 `tenants`）列出這次變更新引入、沒有作用（`disable: noop`：拿掉它 exporter 送出的值完全不變，常見原因是 key 拼錯）的 `disable`，base 那側同樣狀態的不列；Markdown 報告對應「`disable` With No Effect」一節。被 base 的 `disable` 連帶關掉的同族鍵算停用，不算「沒送出」（[#3046](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3046)）。它只是提醒，不單獨讓結束碼變成 1（[ADR-205](adr/205-keys-no-reader-reads-are-judged-by-measurement.md) §8）。

⚠️ v2.9.0 映像仍是舊行為：只比對頂層各租戶檔自己寫的值，平台檔只列檔名，沒有 `--at`，JSON 是沒有 `schema` 的舊結構（`metric_diffs`、`profile_diffs` 等）。 <!-- image-caveat: v2.9.0 -->

**範例**

```bash
da-tools config-diff --old-dir ./conf.d-old --new-dir ./conf.d-new
da-tools config-diff --old-dir ./conf.d-old --new-dir ./conf.d-new --at 2026-10-10T03:00:00Z
da-tools config-diff --old-dir ./conf.d-old --new-dir ./conf.d-new --json-output
```

**結束碼**

| 代碼 | 說明 |
|------|------|
| `0` | 無配置變更 |
| `1` | 偵測到變更；或有要審的平台設定（哪些算，見下方 [config-diff 的平台設定](#config-diff-的平台設定)）；或 base 側設定壞了、渲染不出來（該面向列為 Not Compared，不擋修好它的 PR；見下方[渲染失敗時的結束碼](#config-diff-渲染失敗時的結束碼)） |
| `2` | 沒有算出結果：PR 側有檔讀不了（stderr 點名該檔與 exporter／產生器自己的原因）、任一側目錄列不出內容或 PR 側沒有設定檔（一行點名，不輸出報告）、找不到 da-guard 或工具本身失敗，或參數錯誤（例如 `--at` 不是 RFC3339、目錄位置是一個檔）。PR 側檔案讀不了、找不到 da-guard 或工具本身失敗時，報告仍會輸出並寫明哪個面向沒有計算（`da-guard parse-tree` 失敗時是平台設定面向沒有計算）；工具未預期的錯誤則只在 stderr 印一行 `ERROR:`，不輸出報告 |

> ⚠️ **`1` 是「有變更」，不是失敗。** 裸呼叫這個命令的 CI 步驟，會在它正常運作時失敗。
> 自己寫 CI 時這樣接：
>
> ```bash
> rc=0
> da-tools config-diff --old-dir base/conf.d --new-dir conf.d > report.md || rc=$?
> [ "$rc" -le 1 ] || exit "$rc"
> ```

##### config-diff 的平台設定

`_` 開頭檔的每個頂層鍵（`defaults`、`_routing_defaults` 等）稱為一個「載體」。兩側以 `da-guard parse-tree` 讀出的值逐鍵比較，只改註解、縮排、引號或鍵的順序不算變更。再對照下表（`scripts/tools/ops/config_diff.py` 的 `RENDERED_CARRIERS`）；為什麼這樣分，見 [ADR-204](adr/204-config-diff-compares-rendered-output.md) §3。

| 載體 | 面向 | 涵蓋 | 部分涵蓋的原因 |
|---|---|---|---|
| `defaults`、`profiles` | exporter 值 | 完整 | |
| `tenants` | exporter 值、路由 | 完整 | |
| `_routing_enforced`、`routing_profiles` | 路由 | 完整 | |
| `optional_overrides`、`dimensions` | exporter 值 | 部分 | 清單或宣告本身不會送出 |
| `state_filters` | exporter 值 | 部分 | `reasons` 沒有渲染程式讀 |
| `_routing_defaults` | 路由 | 部分 | 其中的 `routes` 不會被套用 |

每個有變的載體列成一行（結束碼 1 是至少為 1；有面向沒算出結果時仍是 2）：

| 情況 | 報告列為 | 結束碼 |
|---|---|---|
| 涵蓋它的面向出現差異（見報告的其他區段；不判定哪一筆差異來自這個鍵） | `Rendered` | 1 |
| 完整涵蓋、寫在讀取端會讀的位置，渲染沒有差異：真的沒有效果，例如改了一個所有租戶都自己覆寫的預設值（[#2962](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2962)） | `Changed, no effect on the renders that read it` | 不影響 |
| 部分涵蓋，渲染沒有差異：可能沒有效果，也可能落在比較看不到的部分 | `Changed, but the renders show no difference` | 1 |
| 寫在讀取端不讀的位置：例如非預設檔裡的 `defaults`、子目錄 `_` 檔裡的 `tenants:`；沒有讀取端讀的 `_` 檔（整檔一筆，以位元組比較） | `Not read where it is written` | 1 |
| 沒有面向涵蓋，包括表上沒有的新鍵：平台層的 `_custom_alerts`、`max_metrics_per_tenant`，以及 tenant-api 相關檔裡的 `tenant_orgs`、`groups` 等（這類鍵的非字串值以原文比較）；讀不了的檔（整檔一筆） | `Not compared` | 1 |
| 由 CI 檢查負責，且寫在檢查會讀的位置：根目錄預設檔的 `_policies`（`validate-config` 檢查）、`_domain_policy.yaml` 的 `domain_policies`（產生器的 `--validate --strict` 檢查） | `Checked by CI, not compared` | 不影響 |

- 鍵寫在那裡有沒有人讀，取自 parse-tree 對每個鍵輸出的 `rendered_by`（改它會影響哪一份渲染結果）。parse-tree 本身失敗、或輸出沒有這個欄位（da-guard 比本工具舊）時，結束碼 2。
- `_policies` 寫在別的位置時列為 `Not read where it is written`；`domain_policies` 寫在別的位置會讓路由產生器拒收整棵樹，PR 側因此沒有路由結果、結束碼 2，原因點名該檔。

範例一：在根目錄加一個 `_platform.yaml`，內容是 `defaults: {cpu: 1}`（它不是預設檔，exporter 不讀它的 `defaults`）。結束碼 1，報告列出：

```text
**:warning: Not read where it is written** (1)

- `_platform.yaml` `defaults` (added)
  - no render reads this key where it is written
```

範例二：同一個檔改成只有 `tenants: {}`（這裡有人讀，但空的區塊不改變任何渲染結果）。結束碼 0，報告列出：

```text
**Changed, no effect on the renders that read it** (1)

- `_platform.yaml` `tenants` (added)
  - read here by the renders that show it in full, which show no difference: the change has no effect on them
```

##### config-diff 渲染失敗時的結束碼

為什麼這樣分，見 [ADR-204](adr/204-config-diff-compares-rendered-output.md) §4。

| 情況 | 結束碼 | 報告 |
|---|---|---|
| PR 側某個面向渲染失敗（不論 base 側如何） | 2 | 該面向寫「not computed」，其他面向照常比較 |
| PR 側沒有 conf.d，或裡面沒有設定檔 | 2 | 不輸出報告，stderr 點名 `--new-dir` |
| base 側的設定壞了 | 1 | 該面向**整個**列為「not compared」並寫出原因；還渲染得出的部分也不拿來比 |
| base 側沒有 conf.d，或裡面沒有設定檔（第一次匯入） | 1 | 把 base 當成空的，所有租戶都算新增 |
| 任一側的目錄存在但讀不到（例如 symlink 迴圈） | 2 | 不輸出報告，stderr 點名路徑；不當成第一次匯入 |
| 工具失敗（不論哪一側） | 2 | 寫「not computed」 |

只有三種情況算「設定壞了」：served-values 回 3（有檔案解不開或讀不到）；served-values 認得參數卻回 2（例如同一個租戶在兩個檔重複宣告）；路由產生器拒收這棵樹。其他一律當成工具失敗（判不清就擋），例如找不到 da-guard、輸出格式不對、逾時、程式崩潰。

---

#### drift-detect

比對多個 config-dir 目錄（來自不同叢集或 GitOps 分支），偵測意外的配置漂移。使用 SHA-256 manifest 進行目錄級比對。

比對的是每個目錄整棵樹的設定檔（含子目錄，[ADR-200](adr/200-conf-d-directory-hierarchy-mixed-mode-migration-strategy.md)），清單取自 da-guard 對該目錄的索引（exporter 的走訪），以相對於目錄的 POSIX 路徑為 key：`eu/t.yaml` 與 `us/t.yaml` 是兩個檔，檔案在子目錄間搬移算一刪一增；`--ignore-prefix` 比對的是檔名，不論在哪一層；建議的 `cp` 指令會先 `mkdir -p` 目標子目錄。⚠️ 先前只比對頂層、子目錄的檔只在 stderr 點名，兩棵只在子目錄不同的樹回報沒有漂移（[#4726](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4726)）。operator 模式拿這個路徑對 PrometheusRule 名稱加 `.yaml`，子目錄裡的檔因此只會列為叢集缺少。清單來自 da-guard，所以需要 da-guard（`$DA_GUARD_BINARY` → `$PATH`；da-tools 映像已內建），找不到結束碼 `2`。任一目錄上有 da-guard 驗證會點名的路徑時，本工具在比對之前以 `2` 拒絕、逐條點名（[共用的拒絕](#confd-refusal)，[#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206)）。

**用法**

```bash
da-tools drift-detect --dirs <DIR1>,<DIR2>[,<DIR3>...] [--labels <L1>,<L2>,...] [--ignore-prefix <PREFIX>] [--json] [--markdown] [--ci]
```

**參數**

| 參數 | 說明 | 預設值 |
|------|------|--------|
| `--dirs <LIST>` | 以逗號分隔的配置目錄（至少 2 個）。每一項各自判定；空項（`a,,b`、結尾的 `,`）以 `2` 拒絕，項目前後的空白不去掉、算路徑的一部分（與 URL 清單旗標同一條規則；⚠️ Breaking，[#3751](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3751)：先前空項被略過、空白被去掉） | — |
| `--labels <LIST>` | 對應每個目錄的標籤，與 `--dirs` 依位置配對、同一條清單規則（空項以 `2` 拒絕、空白不去掉，[#3751](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3751)） | `dir-1,dir-2,...` |
| `--ignore-prefix <PREFIX>` | 視為預期漂移的檔案前綴 | `_cluster_,_local_` |
| `--json` | JSON 輸出 | — |
| `--markdown` | Markdown 報告輸出 | — |
| `--ci` | CI 模式（有非預期漂移時 exit 1） | — |
| `--mode <MODE>` | `configmap`：比對多個目錄（`--dirs` 至少 2 個）；`operator`：比對一個本地目錄與叢集內的 PrometheusRule CRD（`--dirs` 恰好 1 個） | `configmap` |
| `--kubeconfig <FILE>` | kubeconfig 路徑（僅 operator 模式） | — |
| `--context <NAME>` | Kubernetes context 名稱（僅 operator 模式） | — |
| `--namespace <NS>` | 監控 namespace（僅 operator 模式） | `monitoring` |

**範例**

```bash
# 比對兩個叢集的配置
da-tools drift-detect --dirs cluster-a/conf.d,cluster-b/conf.d --labels prod-a,prod-b

# 三叢集 pairwise 比對，JSON 輸出
da-tools drift-detect --dirs a/conf.d,b/conf.d,c/conf.d --json

# CI gate — 有非預期漂移時失敗
da-tools drift-detect --dirs staging/conf.d,prod/conf.d --ci
```

**結束碼**

| 代碼 | 說明 |
|------|------|
| `0` | 無非預期漂移 |
| `1` | CI 模式：偵測到非預期漂移 |
| `2` | 呼叫端錯誤：`--dirs` 有空項、任一目錄不存在或 da-guard 列不出內容（點名 `--dirs` 與該目錄）、目錄上有 da-guard 驗證會點名的路徑、沒有可用的 da-guard、configmap 模式少於 2 個目錄、operator 模式不是恰好 1 個目錄、`--labels` 數量與 `--dirs` 不符；operator 模式下 `kubectl` 不在 PATH、在 PATH 上但起不來（沒有執行權限、`Exec format error`、`#!` 直譯器不存在；先前是 traceback，[#3539](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3539)）、逾時（30s）、被 signal 中止、非零結束（印出 `kubectl` 的 stderr——超過 4000 字元時印最後 4000 字元並註明——控制字元以 `?` 取代）、輸出不是 JSON 或不是物件清單（沒有 `items` 的 `{"kind":"List"}` 先前當成空叢集、結束碼 `0`）；argparse 拒絕的參數 |

---

#### evaluate-policy

宣告式策略引擎 — 使用內建 DSL 評估 tenant 配置合規性，零外部依賴。

conf.d 上有 da-guard 驗證會點名的路徑時，本工具在讀寫任何東西之前以 `2` 拒絕、逐條點名（[共用的拒絕](#confd-refusal)，[#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206)）。

**用法**

```bash
da-tools evaluate-policy --config-dir <PATH> [--policy <FILE>] [--json] [--ci]
```

**參數**

| 參數 | 說明 | 預設值 |
|------|------|--------|
| `--config-dir` | conf.d/ 目錄路徑（必填） | - |
| `--policy` | 獨立策略檔路徑（頂層 `policies:` key） | `_defaults.yaml` 中的 `_policies` |
| `--json` | JSON 輸出 | - |
| `--ci` | CI 模式：有 error 違規時 exit 1 | - |

**支援的運算子**

`required`、`forbidden`、`equals`、`not_equals`、`gte`、`lte`、`gt`、`lt`、`matches`、`one_of`、`contains`

欄位值是 list 時（`_expected_exporters`、`_metadata.tags`、`_metadata.groups`）逐元素比。**主規則**（違規判定）的 `equals`／`not_equals`／`matches`／`one_of`／`contains` 一律要**每個**元素都成立，列表不能夾帶規則以外的值：`one_of: [mariadb, postgresql]` 或 `equals: mariadb` 對 `[mariadb, oracle]` 都是違規；空 list 只滿足 `not_equals`。**`when` 條件**問的是「規則適不適用」：`equals`／`matches`／`one_of`／`contains` 有一個元素成立即成立（`when: {target: _expected_exporters, operator: one_of, value: [mariadb, postgresql]}` 對 `[mariadb, redis]` 成立，多 DB 租戶不會逃過主規則），`not_equals` 仍要每個元素都不等。一元素的 list 與它代表的純量同讀，所以 `equals: mariadb` 對 `_expected_exporters: [mariadb]` 成立。`_expected_exporters` 的元素是**整個條目**：逐叢集的寫法 `mariadb@east` 不等於 `mariadb`，`one_of: [mariadb]` 不接受它；沒有「以種類比對」的運算子，要以種類為準就寫 `matches: "^mariadb(@|$)"`。⚠️ 以 `_metadata.db_type` 為 `target` 的既有規則要改成 `_expected_exporters`：該欄位已移除（[#4097](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4097)），仍以它為 `target` 或 `when.target` 的規則會被拒收（見下）。⚠️ `tags`／`groups` 過去是把整個列表當成一個字串（`['a', 'b']`）比，對它們的 `equals`／`not_equals`／`one_of`／`matches`／`contains` 結果因此改變；拿 `equals`／`contains` 在主規則問「有沒有這個 tag」的政策，現在要求每個 tag 都等於／包含該值。單把它搬進 `when`，或改用 `one_of`，都不等價：`when` 只決定規則適不適用，本身不會產生違規；`one_of: [prod]` 拒收 `[prod, other]`。要「列表裡至少有 `prod`、其他值不限」，寫成 `when: {target: _metadata.tags, operator: not_equals, value: prod}` 加主規則 `{target: _metadata.tags, operator: equals, value: prod}`：沒有任何元素等於 `prod` 時 `when` 成立，主規則對這樣的列表必然違規；有 `prod` 的租戶 `when` 不成立而跳過。沒寫 `tags`、或寫成空列表的租戶不評估（空列表與沒寫同讀），與舊寫法相同；要一併抓，另加一條 `required`。舊的 `contains` 是對整串文字找子字串，「某個 tag 含有這段字」目前沒有對應寫法。

**哪些寫法會被拒**（[#2987](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2987)；主規則與 `when` 同一套，任一條命中即結束碼 `2`、不評估任何規則，訊息指名第幾條規則、哪個欄位、為什麼）：

- `required`／`forbidden` 只看有沒有值，不收 `value`（沒寫 `operator` 時缺省為 `required`，`value` 會被默默忽略）。
- 其他運算子都要有 `value`：沒有時原本拿 null 比——`not_equals` 永遠成立、`when` 永遠不成立而跳過規則、主規則的 `gte`／`matches`／`contains` 每個租戶都報違規。
- `one_of` 的 `value` 必須是非空清單（單一值也寫成 `[mariadb]`），項目為純量；`equals`／`not_equals`／`contains`／`matches` 與 `gte`／`lte`／`gt`／`lt` 的 `value` 是純量，後四者必須是有限的數字或 duration（`5m`），`inf` 不算。
- `matches` 的 `value` 必須能編譯成 regex，且不是空字串、不超過 200 字、沒有 `(a+)+` 這類巢狀量詞（防護擋下兩種寫法：可重複超過一次的群組裡有次數不固定的量詞，例如 `(a+)+`、`((a+))+`、`(a+){2,}`、`(a?)+`；以及群組裡有 `+`／`*`、群組本身又帶量詞，連可選群組 `^(\d+)?$` 也算，改寫成 `^\d*$` 或改用 `one_of`。固定次數的 `(a{2})+` 不擋；引擎的 ReDoS 防護不會執行它們，規則等於永不匹配）；`contains` 的 `value` 不可為空字串。
- 萬用字元 `target`（含 `*`）只比對頂層鍵：帶 `.` 的（例如 `_metadata.*`）原本被當字面路徑、找不到就跳過，現在拒收——改寫成具體欄位（`_metadata.owner`）。萬用字元 `when` 只收 `required`／`forbidden`。
- 非有限數比閾值（[#4765](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4765)）：`target`（或 `when.target`）可能指到閾值鍵（不以 `_` 開頭；萬用字元除非以字面 `_` 開頭，否則也算，因為 `*`、`?`、`[...]` 會匹配開頭的 `_`）時，`equals`／`not_equals`／`one_of` 的值不可為 NaN／±Inf（`.nan`、`.inf`、`"Infinity"`、`1e999` 這類溢位都算）。exporter 發出的閾值一定是有限數，這類規則 `equals` 永不成立、`not_equals` 永遠成立。⚠️ 破壞性變更：這類規則原本照評估，現在結束碼 `2`。
- 已移除的欄位：`target` 或 `when.target` 寫 `_metadata.db_type` 時拒收，訊息指名要改寫的 `_expected_exporters`（[#4097](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4097)）。該路徑再也找不到值，不拒收的話 `when` 永遠不成立、規則無聲地不再套用。

**規則讀的是哪一個值**（[#2115](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2115)）：`--config-dir` 讀生效值，不是租戶檔的字面內容；`target` 與 `when` 依 key 種類讀：

- **閾值**（不以 `_` 開頭）：exporter 在 `/metrics` 整個 UTC 日實際發出的數字（經 `da-guard served-values --schedules-only`），不是執行那一刻的值：同一棵樹不論幾點跑，結論都相同，只有 `expires:` 依執行時刻判是否已過期。一天中有 `/metrics` 收集不了的時段時，那段什麼都不知道，所以整份不評估：結束碼 2，訊息點名那些時段（[#4073](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4073)）。值寫在根 `defaults:`、平台檔 `tenants:`、租戶檔或子目錄 `_defaults.yaml` 都一樣，子目錄裡的租戶也會評估。排程閾值逐時段比對，任一時段違規即違規（訊息附 UTC 時段）；某時段 `disable` 時該段只有 `required` 算違規。整天都不發出的鍵（`disable`、沒有預設值）視同沒有：`required` 對有寫但 exporter 不發的鍵報「已配置（值: …）但 exporter 不發出」，`when` 不論精確或萬用字元 target 都當它不存在，其他運算子略過。萬用字元 target 的 `when` 只支援 `required`／`forbidden`（取值運算子對一組鍵沒有意義）。數字以數值比較（`equals: 80` 等於發出的 `80.0`）。`target` 寫舊拼法（例如 `mysql_cpu`）時照 exporter 的拼法規則（`da-guard key-spellings`）換成現行拼法；寫成 `<key>_critical` 鍵的 critical 列以 `<key>_critical` 比對，寫成 `"95:critical"` 的值仍以 `<key>` 比對（該列 severity 為 critical）。`when` 對排程閾值：任一時段成立即成立。
- **保留鍵**（`_` 開頭，`_routing` 除外）：寫法＋繼承（經 `da-guard effective`），只收租戶可寫的保留鍵（根層專用的 `_policies`、`_routing_defaults` 等不算租戶的）；exporter 自動補的預設值（`_severity_dedup: enable` 等）不算有寫。`_metadata` 例外：`/effective` 不帶它，改取 `/metrics` 的 `_metadata`（平台檔 `tenants:` 與租戶檔逐鍵合併，[#2370](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2370)），去掉 exporter 補的空欄位（空字串、空 list）後才算有寫——所以明寫的 `owner: ""` 也算沒寫（`forbidden`／`not_equals: ""` 不再對它報）；exporter 不認得的欄位（例如 `cost_center`）不在其中；`_metadata` 整份解析失敗時（例如 `tags: foo`）exporter 不送任何欄位，`required _metadata.owner` 照樣報「未配置或為空」（da-guard 沒有結構化訊號可分辨，原因只在 stderr 轉印的 da-guard WARN 裡）。只評估 exporter 認得的租戶保留鍵；其他 `_` 開頭的鍵（例如 `_foo`）不在 policy 的視野內，`forbidden: _foo` 不會響。
- **`_routing`**：路由產生器解析後的結果（`_routing_defaults` 逐層、routing profile、租戶 `_routing` 合併，`{{tenant}}` 已代換）。

沒有 `tenants:` 的檔不是租戶，stderr 逐檔印 `WARN`；da-guard 的 stderr 逐行轉印（前綴 `da-guard|`）。需要 da-guard（映像內建；repo 裡直接跑時用 `$DA_GUARD_BINARY` 或 `$PATH`）。⚠️ 已知限制：根 `defaults:` 與租戶同時寫 `X_critical` 的樹，da-guard 拒收（結束碼 2），本工具不評估任何規則。

**範例**

```bash
# 評估預設策略
da-tools evaluate-policy --config-dir conf.d/

# 使用獨立策略檔
da-tools evaluate-policy --config-dir conf.d/ --policy policies/production.yaml

# CI gate
da-tools evaluate-policy --config-dir conf.d/ --ci
```

**結束碼**

| 代碼 | 說明 |
|------|------|
| `0` | 無 error 違規 |
| `1` | CI 模式：有 error 級別違規 |
| `2` | 呼叫端錯誤：參數錯誤（含沒給 `--config-dir`）／**規則讀不懂**（[#2961](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2961)；`_policies` 或 `--policy` 檔裡任一條規則：不認得的鍵（例如 `check:`）、不認得的 `operator`／`severity`、缺 `target`、`exclude_tenants` 不是 id 清單（寫成單一字串會變成子字串比對）、`when` 不是 mapping 或帶不認得的鍵／缺 `target`／不認得的運算子、規則不是 mapping、`policies` 不是清單、運算子與 `value`／`target` 不搭（見上方「哪些寫法會被拒」，#2987）——不評估任何規則，stderr 逐條點名，`--json` 的 `reason` 為 `policy_rule_invalid`；先前這些規則被跳過或改讀成 `required`，結果算通過）／`--policy` 檔有 `policies:`（或 `_policies:`）以外的頂層鍵（例如拼錯的 `polices:`），或兩者同時出現（`reason` 為 `policy_file_invalid`；先前算「沒有規則」或只讀其一，回 0）。⚠️ v2.9.0 映像跳過或改讀這些規則 <!-- image-caveat: v2.9.0 -->／`--policy` 供了但不是檔案（含空字串）／`--config-dir` 不存在／`--policy` 檔或 `_defaults.yaml` 內容讀不到（不是 UTF-8、不是合法 YAML；訊息指名哪一檔，#1654）／（只在有 policy 規則時才讀租戶，沒有規則時回 0）沒有任何設定檔的目錄（例如空目錄配 `--policy`；原本回 0）、exporter 解析失敗而整份跳過的檔、讀不到的檔或子目錄（`ERROR` 行指名，da-guard 的 stderr 附在下面）、整棵樹被 da-guard 拒收、規則讀 `_routing` 而路由產生器拒收這棵樹、找不到 da-guard（#2115；`--json` 時 stdout 為空、原因只在 stderr，⚠️ Breaking，[#3617](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3617)：先前以 `reason` 區分）。⛔ 不要靠拿掉 `--policy` 轉綠——那等於不帶你的策略檔評估（#1651） |

#### opa-evaluate

OPA (Open Policy Agent) 策略評估橋接 — 將 tenant 配置轉為 OPA input JSON，透過 OPA REST API 或本地二進位檔評估，回傳與 evaluate-policy 相容的結果格式。

conf.d 上有 da-guard 驗證會點名的路徑時，本工具在讀寫任何東西之前以 `2` 拒絕、逐條點名（[共用的拒絕](#confd-refusal)，[#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206)）。

**用法**

```bash
da-tools opa-evaluate --config-dir <PATH> [options]
```

**參數**

| 參數 | 說明 | 預設值 |
|------|------|--------|
| `--config-dir` | conf.d/ 目錄路徑（必填） | - |
| `--opa-url` | OPA REST API 端點 | - |
| `--opa-binary` | 本地 OPA 二進位檔路徑（da-tools 映像不含 `opa`，容器內請用 `--opa-url`） | `opa` |
| `--policy-path` | .rego 策略檔路徑 | - |
| `--policy-package` | rego 的 package；查 `<package>.violations`，`.` 與 `/` 分隔皆可 | `dynamic_alerting.policy` |
| `--ci` | 有 error 級違規時以結束碼 1 結束 | - |
| `--dry-run` | 僅顯示 input JSON，不呼叫 OPA | - |
| `--at <RFC3339>` | 判斷 `expires:` 是否過期的時刻；`input.served` 一律讀整個 UTC 日。值由 da-guard 判，不合格或空值時結束碼 2 | 現在 |
| `--json` | JSON 格式輸出 | - |

**OPA 沒有真的評估時結束碼 2**（[#2724](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2724)）：連不到 OPA server、回 HTTP 錯誤或轉址（不跟隨轉址；請把 `--opa-url` 指向 OPA 的最終位址）、HTTP 回應本身壞掉、找不到 `opa` 或它執行失敗／逾時（10 秒）、回應不是 JSON、`<package>.violations` 未定義（該 package 下沒有 `violations` 規則，例如 package 打錯或 policy 沒載入），一律以結束碼 2 結束，stderr 一行 `ERROR:` 指名原因，stdout 不輸出（含 `--json`）。`violations` 的每一項必須是物件 `{"msg", "severity", "tenant", "field"}`，`severity` 為字串（不分大小寫比對 `warning`（僅 ASCII）者算 warning 級，其餘字串與未寫 `severity` 都算 error 級）；不是物件的項目（例如 `violations contains msg if {...}` 的字串集合）或 `severity` 不是字串（例如 `null`）同樣結束碼 2。過去這些情形都印 `✓ All policies passed.` 並以 0 結束（含 `--ci`）。OPA 有評估時，所有項目都列入報告；沒有 error 級項目即通過——只有 warning 級項目時 `--ci` 仍以 0 結束（設計如此），空集合亦為通過。

**範例**

```bash
# 透過 OPA REST API 評估
da-tools opa-evaluate --config-dir conf.d/ --opa-url http://localhost:8181

# Dry-run：僅顯示 OPA input JSON
da-tools opa-evaluate --config-dir conf.d/ --dry-run
```

**OPA input**（[#2115](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2115)）：`input.tenants` 形狀不變（每個租戶一份「key → 寫法」），內容是寫法＋繼承（經 `da-guard effective`：`defaults:`、平台檔 `tenants:`、profile、子目錄 `_defaults.yaml`；保留鍵與 `_metadata` 的取法同 `evaluate-policy`），子目錄裡的租戶也在；key 照寫法（舊拼法不換）。⚠️ 同一閾值跨層用新舊兩種拼法寫時，`input.tenants` 只留勝出那一層的值與拼法（[#2720](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/2720) 之後的逐閾值 view），所以用現行拼法讀可能撲空；對閾值下判斷請讀 `input.served`。`input.served`：每個租戶整個 UTC 日在 `/metrics` 發出的閾值，key 為現行拼法（別名已正規化；寫成 `<key>_critical` 鍵的 critical 列在 `<key>_critical` 之下，寫成 `"95:critical"` 的值仍在 `<key>` 之下）。⚠️ 每個 key 一律是 segment 清單（[#4025](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4025)，之前是此刻的一個數字）：`[{"from": "00:00", "to": "24:00", "value": 70, "severity": "warning"}]`，值整天不變時只有一段；沒有列的段 `value` 為 `null`，da-guard 有給原因時帶 `reason`（例如 `disabled`）。同一棵樹不論幾點跑，`served` 都一樣；只有 `expires:` 依 `--at`（預設現在）判斷是否過期，尚未到期的限時鍵在 stderr 印一行 `NOTE` 點名期限。一天中有 `/metrics` 收集不了的時段時結束碼 2、點名時段。對閾值的值下判斷的 rego 請讀 `input.served`，逐段判，比較前先排除 `null`（見下方範例；`some … in` 在 OPA 0.x 需要 `import rego.v1`）。`input.unserved`（[#4108](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4108)）：每個租戶有寫或繼承、但一天中任一段都沒有送出的門檻鍵（da-guard 的 `unserved_thresholds`：根 `defaults:` 的維度預設與 build 送不出的鍵也在內），key 為現行拼法、同 `input.served`（舊拼法經 `da-guard key-spellings` 換成現行拼法），不含 `_` 鍵；`served` 某段有值的鍵不在其中，所以一個鍵只會落在三種之一：有送出（`input.served` 有值）、有設定但整天不發（`input.unserved`）、兩邊都沒有。值是 da-guard 對寫法的呈現：純量是它的文字（`"9"`、`"disable"`），帶排程的鍵是 `{default, overrides 或 expires, reason}`，不是 `input.tenants` 的型別值；不是門檻值的寫法（例如 `true`）兩邊都不在。`expires:` 同樣依 `--at` 判。要分辨「已配置但 exporter 不發」與「沒寫」時讀它，不必拿 `tenants` 與 `served` 自己相減。`input.tenants` 裡的 `_metadata` 取自 served-values 的 facts（不讀某一刻）。⚠️ 已知限制：`opa-evaluate` 的 `input.tenants` 裡的 `_routing` 是寫法＋繼承，不是路由產生器解析後的結果——不套 `_routing_defaults`、不代換 `{{tenant}}`，只靠 `_routing_defaults` 的租戶沒有 `_routing`；要讀解析後的路由請用 `evaluate-policy`（[#2724](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2724)）。`input.defaults` 是根 defaults 載體的頂層鍵（去掉 `_` 開頭者）照寫法、不拆包：一般的 `_defaults.yaml` 把閾值寫在 `defaults:` 底下，rego 要讀 `input.defaults.defaults.<key>`。沒有 `tenants:` 的檔不是租戶（stderr `WARN`）；exporter 解析失敗或讀不到的檔、被 da-guard 拒收的樹、找不到 da-guard 時以結束碼 2 結束（`ERROR` 行指名），沒有任何設定檔的目錄也是 2。

**rego 範例**（[#4110](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4110)）：下面每一段都在 CI 上以真的 OPA（版本見 `toolchain/opa.env`）對 `tests/fixtures/opa/<名稱>/` 的樹跑 `--dry-run` 的 input 求值，結果的每一筆 `tenant`、`field`、`severity` 須與同目錄 `expected.json` 相同（`msg` 不比對）；中英兩份文件的範例必須逐字相同。各段報的是：任一時段送出的值高於 90 時報 error；低於 50 時報 error（[#4807](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4807)），這段的 `!= null` 防呆是必要的：Rego 把 `null` 排在所有數字之前，沒有列的段不排除就會被當成低於下限；有設定但整天都沒送出的鍵報 warning。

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

---

#### guard

Dangling Defaults Guard（v2.8.0）。Python 包裝 shell-out 到 `da-guard` Go binary，驗證 `conf.d/` 樹是否安全（schema / cardinality）。⚠️ 自 [#2904](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2904)（[ADR-203](adr/203-conf-d-is-parsed-once.md) §9）起，`defaults-impact` **不再判路由與 domain policy**，交給 route generator：在原本跑 `da-tools guard defaults-impact` 的地方加一步 `da-tools generate-routes --config-dir <conf.d> --validate --strict`（`--config-dir` 必填；da-guard 的提示會帶入這次的值）。樹上有只能由 generator 判的內容時，報告列為「未判定」並回 exit 4（見下方 Exit codes）。

**用法**

```bash
da-tools guard <subcommand> [flags]
```

**walk 身分 `config_hash`**（[#3965](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3965)）：走過 `--config-dir` 的每份 JSON 文件（預設檢查、`parse-tree` tree mode、`served-values`、`effective`、`key-verdict`、`key-refs`、`compile-custom-alerts`）都帶 `config_hash`：這次 walk 讀到的樹的身分，讀同一份位元組時與 exporter 的 `da_config_info{config_hash}` 是同一個值，拿它比對就知道 Pod 是否已載入這棵樹。定義只有一份（`pkg/config` 的 `treeIdentity`）：這次 walk 讀的每個檔（相對路徑與內容的 SHA-256）、讀不到的每個項目（路徑）、名稱像設定檔卻不是檔案的每個項目（路徑與種類），各成一筆紀錄依序再 SHA-256；檔名在裡面，改名或搬目錄就是另一個值。⚠️ Pod 掛的若是 `confd-split` 把 CRLF 正規化成 LF 後的切片， conf.d 有 CRLF 檔的 checkout 與 Pod 的值不同；要相等，請比對切片內容寫回的目錄或換行為 LF 的 conf.d。同一棵樹沒變時各文件的值相同，exit 3 時也照帶；`effective --overlay` 讀的不是磁碟上的樹，為 `null`。

**子命令**

| 子命令 | 說明 |
|---|---|
| `defaults-impact` | 對 conf.d/（或 `--scope` 子目錄）下所有租戶合併各層 defaults → guard checks，輸出 Markdown / JSON 報告；不判路由與 domain policy（[#2904](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2904)，exit 4） |
| `served-values` | 以 JSON 印出 exporter `/metrics` 對每個租戶實際發出的值（[#2115](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2115)）；Python 讀取端經 `scripts/tools/_lib_tenant_values.py` 呼叫。每個租戶的 `series` 對 `severities` 裡的每個門檻 key 列出它在 `/metrics` 的 series（[#2750](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2750)）：`name` 與完整 `labels` 取自 `/metrics` 的 Gather 結果，`metric_key` 是 resolver 解析出 `component`／`metric` label 的那個 key（`X_critical` 與 `X{db="a"}` 都是 `X`），`dimensions`／`dimensions_regex` 是 key 寫的維度 label。凡由舊拼法別名的目標導出的 key（目標本身、它的 `_critical`、它的維度 key）都有兩筆：先是它自己的 row（`legacy_twin: false`），再是同一個值以舊 metric 身分送出的 twin（`legacy_twin: true`，resolver 自己的標記）。`/metrics` 不送的 key（`unserved`、只出現在 `dropped`）與 `_custom_alerts` 沒有這一項。`--schedules` 時每個有送的時段另帶該時段的 `series`（覆寫成 `N:critical` 的時段是另一條 series），值為 `null` 或帶 `error` 的時段沒有 |
| `effective` | 以 JSON 印出每個租戶在 tenant-api `/effective` 的有效設定，另加綁定的 profile 與每個 key 的來源（[#2564](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2564)）；Python 讀取端經 `scripts/tools/_lib_tenant_values.py` 的 `load_effective()` 呼叫 |
| `confd-split` | 把整棵 conf.d 寫成 [ADR-207](adr/207-configuration-split-into-immutable-configmaps.md) 的不可變 ConfigMap 切片（`<out-dir>/configmaps.yaml`）與列出它們的 helm values（`<out-dir>/values.yaml`，`thresholdConfig.configMaps`），stdout 印一行 JSON（`configmaps`、`files`、`manifest`、`values`）；`--custom-alert-rules configmap` 另把同一棵樹的自訂告警規則寫成 `<out-dir>/custom-alert-rules.yaml`（ConfigMap `prometheus-rules-custom-alerts`，stdout 多一個 `rules` 欄位），預設 `none` 不寫。每個檔讀到後先把行尾的 CRLF 正規化為 LF（後面沒有 LF 的 CR 不動；一行以兩個以上 CR 接 LF 結尾的檔拒收，結束碼 1、點名、什麼都不寫：YAML 把每個 CR 都讀成換行，而 git commit 文字檔時會去掉 LF 前的一個 CR，工作目錄與 commit 讀起來就不一樣，正規化成一個 LF 也會改變意思，例如讓兩個不同的租戶 ID 變成同一個），切片的內容、大小與名稱都依正規化後的位元組，所以同一棵樹不論 checkout 的換行是 CRLF 或 LF 都切出相同結果（[#4570](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4570)）。`--config-dir` 與 `--out-dir` 必填，`--name`（預設 `threshold-config`）、`--namespace`（預設 `monitoring`）。或以 `--render-config FILE` 從一個 YAML 檔取得 namespace、名稱前綴與規則選項（字串鍵 `namespace`、`name`，與選填的 `custom_alert_rules`；未知鍵、缺鍵、重複鍵、型別錯一律結束碼 `2` 並點名檔案與鍵，`out_dir` 也是未知鍵），輸出目錄則固定是該檔所在目錄下的 `kustomize/base/rendered`（固定慣例，不是設定），此時不得再給 `--out-dir`／`--namespace`／`--name`／`--custom-alert-rules`（同時給結束碼 `2`）。`--render-config FILE --print KEY`（`namespace`、`out_dir`、`name`、`custom_alert_rules`）只印該值一行、不寫任何檔、不需要 `--config-dir`；`out_dir` 印的是那個固定位置、以目前工作目錄解析後的路徑（[#4570](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4570)）。結束碼 `0` 寫出（或印出）；`1` 這棵樹不能出貨（重複租戶、做不成 key 的路徑、單檔正規化後超過 512 KiB——錯誤訊息標明是正規化後的大小，與讀到的大小不同時兩個都印、沒有設定檔），什麼都不寫；`2` 呼叫端錯誤或樹沒有整棵讀到。`make configmap-assemble` 跑的就是它；完整契約見 [GitOps 部署](integration/gitops-deployment.md#不用-init自己切設定)（[#4477](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4477)） |
| `key-verdict` | **不經 `da-tools guard` 轉發**（`da-guard key-verdict --config-dir <dir> [--at <RFC3339>] [--tenant <id> ...]`）：以 JSON 印出共用鍵判決（ADR-205）：`{"schema": "da-guard.key-verdict/v7", at, blocks, tenants: {<租戶>: [{key, layer, file, read_by, verdict, severity, reason, disable, hint, switched_off_with, dead_entries, value, gate_kind}]}, findings: [{severity, kind, key, file, tenants, reason, hint, base, dead_entries, same_series_as, blocks, gate_kind}], key_checks: {<租戶>: [{kind, key, head, replacement_head, reason}]}, parse_failed: [<檔>], unreadable: [{file, reason}]}`。`gate_kind`（[#3996](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3996)）是 da-guard 主閘門報同一件事的 finding kind（`subtree_default_reserved_key`、`subtree_default_undeliverable`、`root_defaults_reserved_key`、`metrics_not_gatherable`），在 Go 讀主閘門那個集合時決定，不靠比對名稱；沒有時為 `null`。validate-config 的 `routes` 列略過有這個欄位的判決，由 `guard_errors` 列帶修法句報一次；`generate-routes --validate` 單獨跑時照舊列出。`verdict` 是 `read` 或 `unread`（沒有根平台檔的樹照常判：平台預設啟用的閾值內建在讀取端，[#3832](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3832)），`findings` 是報表印的那幾行（平台檔與 profile 的鍵依檔與鍵合併）。**對每個租戶判全天**（[#3835](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3835)）：依租戶自己的排程切點逐段實測，一個鍵在任一時段有讀取端讀就是 `read`，整天都沒人讀才是 `unread`；`--at` 只決定 `expires:` 是否已過（頂層 `at` 就是它），一天中的幾點不改變文件的任何內容。各段都沒人讀時，`reason` 取最接近被讀的那一段（`no_row` 等其他原因優先於 `disabled`），所以 `disable_noop` 只給每段沒被讀時都寫 `disable` 的鍵。`/metrics` 收集不了的時段（例如兩個鍵送出同一條 series）以送進 registry 之前已產生的列判，送出同一條 series 的鍵都算被讀，另外報 `series_collision`（等級 `error`，[#5198](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5198)）：掛在離租戶最近的那個鍵（租戶檔優先），`same_series_as` 列出其餘的鍵，其他 kind 為 `null`；判決不因此結束碼 2。判決不判閾值的值：exporter 拒收的值（`value_unparsed`／`value_non_finite`）仍算讀了這個鍵，值由主閘門的 `value_not_served` 判。⚠️ Breaking（v3）：v2 的每列 `served`（`--at` 那一刻送出的值）已拿掉，要看某一刻的值請用 `served-values --at`。閾值 registry `retired_keys:` 登記的退役閾值鍵不論寫在哪一層、有沒有讀取端讀，一律是 `unread`、`reason` 為 `retired`、等級 `error`，`hint` 點名替代鍵（[#3829](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3829)）；退役的保留鍵（保留鍵 registry 的 `retired`）同樣是 `retired`，`hint` 帶 registry 的提示（換成什麼，或直接刪除該鍵）。其他鍵的 `hint` 為 `null`。一天中任一時段被讀到的鍵若寫成排程、其中有條目一天中沒有任何一分鐘會送出（被寫在前面的 window 完全遮住的 window、被 window 合起來蓋滿整天的 `default`），是 `dead_entry`（等級 `error`，[#3502](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3502)）：掛在值來源的檔（租戶檔、根平台檔的 `tenants:`、profile 或子目錄 `_defaults.yaml`），`dead_entries` 逐筆列出條目（格式同 `da-guard effective`），`reason` 是第一筆的原因；其他 kind 的 `dead_entries` 為 `null`，每列的 `dead_entries` 沒有時為 `[]`。`da-guard write` 與 tenant-api 只擋新寫下或改過的死條目（比對條目原文），磁碟上原封不動的不擋。擋不擋只在這裡定一次（[#3016](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3016)）：finding 的 `blocks` 在等級是 `error` 時為 true；頂層 `blocks` 表示有任一筆擋，整棵樹的 CI 讀它。`--tenant`（可重複）只判指定的租戶，平台檔照常整份讀，文件多帶 `tenants_requested`、`tenants_absent`。判決在 `pkg/keyverdict`（[#3489](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3489)），是唯一的一份：validate-config、`generate-routes --validate`、`explain-keys` 與產生器容器都經 `scripts/tools/_lib_key_verdict.py` 讀這份文件；`da-guard write` 拒絕讓被寫的檔多出 `blocks` 為 true 的 finding 的寫入。結束碼：0、2（呼叫錯誤，或判不了的樹，例如同一租戶在兩個檔宣告；`/metrics` 收集不了不算）、3（exporter 讀不進或讀不到的檔，JSON 照寫） |
| `key-refs` | **不經 `da-tools guard` 轉發**，只供 `deprecate_rule` 內部直接呼叫 da-guard binary（`da-guard key-refs --config-dir <dir> --metric <key> [--metric …]`，[#1822](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1822)）：以 JSON 列出經 exporter 判定（ValidateTenantKeys 的同一個分類：alias 表舊拼法、`_critical`、維度鍵各種拼法）屬於各 `--metric` 的 key，每筆 `{file, section, owner, key, nested}`，`key` 為原文，`nested` 標明子目錄的 `_` 開頭檔；另附與 `served-values` 同源的 `parse_failed`／`unreadable`。結束碼同 `served-values`（0／2／3） |
| `parse-tree` | **不經 `da-tools guard` 轉發**，讀 conf.d 的 Python 工具經 `scripts/tools/_lib_parse_tree.py` 讀它，每個路徑是不是設定檔取自它的 `role`，已有整棵樹文件的工具直接讀該文件的 `entries`，不另列一次；Python 端沒有自己的名稱規則，不在樹裡的名稱（ConfigMap 的鍵、還沒寫上磁碟的檔名）問名稱模式，`tests/shared/test_confd_tools_no_python_judgement.py` 守住 `_lib_confd` 不再出現名稱述詞（[ADR-203](adr/203-conf-d-is-parsed-once.md) §2，[#2897](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2897)、[#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206)）。五種模式輸出同一種文件，一行 JSON（批次單檔模式每筆一行，每行是一份單檔模式的文件），`schema: "da-guard.parse-tree/v2"`（讀取端遇到其他值、或一筆少了欄位，整份拒收並提示 da-guard 比工具舊）：`{schema, da_guard_version, mode, defaults_carriers, entries}`，整棵樹模式與單檔模式另帶 `files` 與 `rendered_by`。`da-guard parse-tree --config-dir <dir>`（`mode: "tree"`）印出 conf.d 的解析結果——`defaults_carriers`：每個目錄採用的那一份 `_defaults` 檔；`entries`：exporter 的走訪記下的每個路徑一筆，依路徑排序，每筆寫出全部欄位（沒有值的是 `null`）：`path`；`depth`（根目錄到該路徑之間的目錄層數）；`class`（名稱決定的分類：`tenant`、`defaults`、`platform`＝其他 `_` 開頭的設定檔名、`directory`＝走訪走進去的目錄、指向目錄的 symlink 或無法列出內容的目錄）；`tenant_named`（只在 `tenant` 時有值：檔名帶的租戶 id，去掉 `.yaml`／`.yml`、保留大小寫；exporter 服務的租戶取自檔內 `tenants:` 的鍵，不是這個值）；`defaults_document`（檔名以 `_defaults` 開頭，不分大小寫：以 platform-defaults schema 驗證的平台預設文件，比 `defaults` 寬，例如 `_defaults-multidb.yaml` 是 `platform` 而這欄為 `true`；`role` 不是 `config` 時一律為 `false`）；`config_extension`（名稱帶 `.yaml`／`.yml` 副檔名，不分大小寫；只看名稱，隱藏的名稱與名稱像設定檔的目錄也照答，根目錄 `.` 為 `false`）；`readers`（`exporter`／`generator`；子目錄裡除被選中的 `_defaults` 以外的 `_` 檔，例如 `team/_domain_policy.yaml`，只有產生器讀；沒有讀取端讀時為 `[]`；`role` 為 `dir` 或 `unlistable_dir` 的一筆也是 `[]`、`not_read` 為 `null`——目錄本身不是誰讀的檔，也沒有略過什麼）；`not_read`（沒有讀取端讀的原因：`unselected_defaults_carrier`，各目錄未被選中的 `_defaults`，根目錄與子目錄皆然）；`role`，Go 對這個路徑是什麼的判定——`config`（設定檔，讀得了或讀不了都算；有 `problem` 時讀取端讀它會明確失敗）、`dir`（走訪會走進去的目錄，每個都有一筆；檔名像設定檔的目錄也是，另帶 `not_regular_file` 的 `problem`；它底下的檔照常讀；單檔模式的 `--path` 是既有目錄時也給同一筆）、`not_a_file`（exporter 的走訪在這裡碰不到一般檔、也不會走進去：指向目錄的 symlink、FIFO／socket／裝置或指向它們的連結、stat 找不到東西——懸空連結、迴圈連結、超過 40 層的連結鏈）、`unlistable_dir`（列不出內容的目錄，根目錄為 `.`：它底下什麼都沒看到，這份文件不完整）；只有這些情況是 `not_a_file`，其他任何失敗（stat 或開檔時權限不足、EIO、名稱過長）都是 `config`；`problem`（讀它會失敗的原因，`{kind, message}`，`kind` 是一份封閉清單，清單以外的寫法一律照 yaml.v3 讀，即使今天的產生器拒收，例如冒號後接 TAB：`read_failure`、`not_regular_file`（FIFO 等非一般檔不會去讀）、`invalid_utf8`、`bom_not_at_start`、`syntax_error`、`multiple_documents`、`non_specific_tag`（帶 `!` 標記的節點，不論 yaml.v3 怎麼讀）、`tag_not_allowed`、`non_scalar_key`、`null_key`、`duplicate_key`、`decode_error`、`top_level_not_mapping`）；`verdict`，這個路徑讓 `da-guard --config-dir <dir>`（不帶 `--scope`）怎麼結束——一律是整棵樹的判定，是帶 `--scope` 的驗證在 `parse_failed`／`unreadable` 列出者的超集，對照時要比不帶 `--scope` 的驗證——由 Go 從驗證自己的清單算出——`unservable`（列在結束碼 3 的 `parse_failed` 或 `unreadable`：exporter 無法服務它；exporter 解碼拒收的檔可能完全沒有 `problem`）、`tree_refused`（列在結束碼 4 的 `unreadable_outside_run`：產生器因它拒收整棵樹）或 `null`；單檔模式只對 `--path` 本身給完整的判定（它寫入之後；走訪不會記下的路徑為 `null`：隱藏、`not_config_name`、`parent_not_walked`），不判其他路徑，其餘請讀整棵樹模式。子目錄裡未被選中、內容壞掉的 `_defaults` 載體會同時是 `not_read: unselected_defaults_carrier` 與 `unservable`（exporter 仍會探測並丟掉它）。`verdict` 只回答單一路徑：每筆都是 `null` 不等於驗證通過——同一租戶兩處宣告（結束碼 2）與路由內容（結束碼 4）都不落在任何路徑上，需要整體結論的讀取端要跑驗證。`files`：每份有讀取端讀、沒有 `problem` 的設定檔的內容（yaml.v3 解碼後的結構，別名與未加引號的 `<<` 已展開，鍵一律是原文，純量是 `{text, tag, value}`：整數與浮點數的值是十進位字串，布林與 null 是 JSON 值，時間與 `.inf`／`.nan` 沒有 `value`）；`rendered_by`（[#2962](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2962)、[#2825](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2825)）：每份讀得了的設定檔（`_` 檔與租戶檔）裡，平台載體（`defaults`、`state_filters`、`optional_overrides`、`profiles`、`tenants`、`_routing_defaults`、`_routing_enforced`、`routing_profiles`）寫在這裡時，改它會影響哪一份渲染結果（`exporter`／`generator`，空清單表示這裡沒人讀；例如 `defaults` 只在被選中的預設檔裡由 exporter 讀，子目錄 `_` 檔的 `tenants:` 沒人讀）；不在這份清單的鍵不列出，表示「沒有回答」而不是「沒人讀」。單檔模式 `--path <相對路徑> --input <檔案或 ->`（`mode: "file"`）把輸入當成該路徑的內容，對該路徑輸出一筆（`class` 另有 `hidden` 與 `not_config_name`；沒人讀時 `readers` 為 `[]`、`not_read` 說明原因；路徑也對照磁碟現況判斷：路徑上已存在、但不是真正目錄的一層，例如 symlink 或一般檔，為 `parent_not_walked`；路徑本身已存在但不是一般檔時，那一筆與整棵樹模式對同一路徑的那一筆相同，輸入的文字不解析）。**批次單檔模式** `--config-dir <dir> --inputs <檔案或 ->`：輸入是 JSON 陣列 `[{"path": <相對路徑>, "input": <內容的 base64>}, …]`，整棵樹只走訪一次，依輸入順序每筆印一行，每一行與對那個路徑、那段內容跑單檔模式印出的那一行逐位元組相同（同一路徑可以出現多次）；任一筆是單檔模式會拒絕的（結束碼 2），整批以 2 結束，已印出的行不算結果。產生器容器以它整批解析快取沒命中的檔（[ADR-203](adr/203-conf-d-is-parsed-once.md) §3）。一份檔的內容（別名展開後）編成 JSON 最多 8 MiB，超過即為 `decode_error`；yaml.v3 本身的別名比例上限照舊。巢狀接近 yaml.v3 上限（10,000 層）的檔，JSON 也一樣深，部分 JSON 解碼器會拒收（實測 Python 3.13 的 json 在 10,000 層巢狀陣列時 RecursionError）；讀取端解不開時，整份文件都要當成不可用。**只列檔模式**（[ADR-203](adr/203-conf-d-is-parsed-once.md) §7 步驟 9）：`da-guard parse-tree --list-only --config-dir <dir>`（`mode: "list"`）走同一份走訪、不讀也不解析任何檔的內容（每個檔只開啟再關閉），印出與整棵樹模式相同的 `defaults_carriers` 與 `entries`（由同一段程式產生），沒有 `files` 與 `rendered_by`；它的 `problem` 只有不讀內容就判得出的兩種 `kind`：`read_failure` 與 `not_regular_file`，內容層的 `kind`（例如 `syntax_error`）不會出現，開得了、讀到一半失敗的檔沒有 `problem`；它的 `verdict` 同樣只知道結束碼 3 裡走訪那一半：內容被 exporter 拒收的檔在這裡是 `null`、在整棵樹模式是 `unservable`，要指名驗證列出的每個路徑的讀取端要讀整棵樹模式。隱藏的項目與不是設定檔名的檔案走訪不讀，所以不列出；走訪走進去的目錄則每個都列出（`role: "dir"`）。`--list-only --names <檔案或 ->`（`mode: "names"`）不走訪任何目錄，只依名稱分類輸入的 JSON 字串陣列（每個都必須是不含分隔符的檔名），依輸入順序輸出（`depth` 為 0；`readers`、`role`、`problem`、`verdict` 為 `null`；`class` 另有 `hidden` 與 `not_config_name`；輸入的名稱當成同一個目錄，依走訪的同一套規則選 defaults 載體：選中的寫在 `defaults_carriers` 的 `.`，其餘載體的 `not_read` 為 `unselected_defaults_carrier`，其他名稱的 `not_read` 為 `null`），給不在磁碟上的名稱用（例如由 conf.d 組出的 ConfigMap 的鍵）；已知限制：字串裡單獨的 UTF-16 surrogate 跳脫（例如 `"\ud800"`）依 Go 的 encoding/json 讀成 U+FFFD，回答的是另一個名稱、結束碼仍是 0（ConfigMap 的鍵與檔名都不可能含這種字元；Python 讀取端在送出前就拒收）。`--list-only` 不能與 `--path`／`--input` 並用，`--names` 不能與 `--config-dir` 並用，`--names` 一定要配 `--list-only`，`--inputs` 不能與 `--path`／`--input`／`--list-only` 並用。完整格式見 `da-guard parse-tree -h`。結束碼：0（讀不了的檔是輸出的資料，不影響結束碼）、2（呼叫錯誤，含檔名不是合法 UTF-8、`--names` 不是 JSON 字串陣列、含非檔名或同一個名字給了兩次、`--inputs` 不是 `{path, input}` 的 JSON 陣列） |
| `compile-custom-alerts` | **不經 `da-tools guard` 轉發**，只供 `compile_custom_alerts.py`（`make custom-alerts-compile`，以及客戶端的 [`da-tools compile-custom-alerts`](#compile-custom-alerts)）與 recipe-preview 直接呼叫 da-guard binary（`da-guard compile-custom-alerts --config-dir <dir>`，[#3229](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3229)）：以 JSON 印出自訂告警規則包（ADR-105 §3）——對 exporter 送出或停用的每個 `_custom_alerts` 條目（與 `served-values` 列出的同一份判定），每個 shape（`recipe_id`）一組向量化規則；exporter 不送的條目列在 `not_compiled`（`unsupported: true` 表示 recipe 契約沒有它的 recipe 或某個欄位，附 `recipe` 與 `metric`），不是清單的列在 `block_errors`，用到非 active recipe 的租戶列在 `lifecycle`；另附與 `served-values` 同源的 `parse_failed`／`skipped`／`unreadable`。`/metrics` 無法收集的樹、兩個不同 shape 撞同一個 `recipe_id` 是結束碼 2；其餘結束碼同 `served-values`（0／2／3） |
| `write` | **不經 `da-tools guard` 轉發**，Python 工具改 conf.d 的唯一入口（[ADR-203](adr/203-conf-d-is-parsed-once.md) §2：寫 conf.d 的只有 Go，tenant-api 與本命令共用 `pkg/confedit`；[#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206)）：`da-guard write --config-dir <dir> --input <file or -> [--dry-run] [--json]` 一次呼叫處理一批檔，整批判定一次、全部通過才寫。輸入 `{"files": [<entry>, …]}`（路徑相對於 `--config-dir`），每一項恰好是六種之一：`{"path", "ops": [<op>, …]}` 改寫既有檔；`{"path", "create": <value>, "head_comment"?: <text>, "foot_comment"?: <text>}` 以給的 `map` 值（檔案的頂層，鍵的順序照給的）寫新檔，`head_comment` 寫在檔首、`foot_comment` 寫在最後一個節點之後（各與內容隔一個空行，檔案只是 `{}` 時也一樣）；`{"path", "from": <rel>}` 把既有檔逐位元組搬到新路徑，來源之後就不存在；`{"path", "create": <value>, "replace": true, "head_comment"?, "foot_comment"?}` 整份取代一個檔：寫出的文字恰好是給的值加上註解（同新建），舊檔的節點與註解一律不留（換行一律 LF、不帶 BOM，不論舊檔是什麼），也不拿舊檔當基準——所以舊檔不必是 `parse-tree` 讀得了的（取代它就是修好它），但必須是有讀取端的一般檔（symlink 是 `symlink`；目錄、FIFO、沒有讀取端的名稱是 `not_read`），且本程序讀得到；擁有者與群組沿用舊檔（同編輯），新文字與舊檔位元組相同時回 `unchanged`（照樣在原位判），路徑上沒有檔時等同新建；`{"path", "delete": true}` 刪除既有檔，以搬移來源的規則判（有讀取端、`parse-tree` 讀得了的一般檔），拿掉它之後的樹照搬移的方式判（例如刪掉被選中的 `_defaults` 載體，讓另一種拼法被選中而讀不進去，就是 `worsens_tree`）；路徑上沒有檔時回 `unchanged`；可另給 `"tenants": [<id>, ...]` 作為前提：這次判定讀到的那份檔必須是租戶檔、`tenants:` 恰好宣告這些 id，否則整批拒絕（`declares_mismatch`，訊息點名它實際宣告了哪些），判定之後檔被改過則是 `changed_during_write`（刪除前比對位元組與 inode；不加鎖，最後一次比對到 unlink 之間對同一 inode 的就地改寫看不到）；`{"path", "copy": <abs>, "replace"?: true}` 把另一棵樹的檔 `<abs>`（正規形式的絕對路徑、不在 `--config-dir` 之內——樹內的檔是搬移的事）逐位元組放到 `path`，註解與版面原樣（不解碼再輸出）：來源以不跟隨 symlink 的方式開啟、只收一般檔（symlink、目錄、FIFO 是呼叫錯誤 `bad_source`，不存在是 `source_missing`，相對路徑、不是正規形式或在 `--config-dir` 之內是 `bad_path`，皆結束碼 2、訊息點名來源），目標讀回的內容必須等於那些位元組在該路徑的解析結果；不帶 `replace` 時目標規則同新建（不沿用來源的權限），帶 `replace` 時目標已存在就照整份取代的規則（擁有者沿用舊檔，位元組相同回 `unchanged`），不存在就是新建。每個路徑只能出現一次，搬移的來源與刪除的路徑也算（重複是呼叫錯誤 `bad_input`）；只改一個檔就是只有一項的批次。寫出的檔權限一律 `0644`，新檔、取代、改寫與複製都一樣，不沿用原檔（conf.d 屬 repo 生成物：會 commit、由另一個 uid 的讀者讀；與 tenant-api 及 Python 的 repo 生成物寫者同一個值，[#3535](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3535)；為了寫檔而建立的目錄是 `0755`；內容與原檔相同（`unchanged`）時什麼都不寫、權限也不動，所以舊版寫成 `0600` 的檔要等內容改變才會變成 `0644`）。新檔與搬移的目標必須不存在：已存在一般檔是呼叫錯誤（`path_exists`，結束碼 2）；已存在但不是一般檔的路徑（FIFO、裝置、目錄、指向它們的 symlink）不讀它，以 `not_read` 拒絕（結束碼 1）；缺的目錄會建立，寫入沒有完成時再刪掉。搬移的來源與要編輯的原檔以同一條規則判：必須是走訪會讀到、有讀取端的一般檔（經過 symlink 目錄（不論指向樹內或樹外）、在隱藏目錄下、隱藏名稱或不是設定檔名稱的路徑一律以 `not_read` 拒絕；本身是 symlink 是 `symlink`；不存在是 `source_missing`，結束碼 2），`parse-tree` 讀得了（否則 `original_unreadable`），目標讀回的內容必須等於來源本身的解析結果；搬走的檔是同一個檔（權限、擁有者照舊）。op 依序套用：`{"op": "set", "path": [<key>, …], "value": <value>}`（設定該鍵；放它的 mapping 必須已存在；`path` 是 `[]` 時以 `value`（必須是 `map`）取代整個頂層，原本的頂層一律不保留，供整份重新產生的檔使用）、`{"op": "unset", "path": […]}`（刪掉該鍵，不存在時不動）、`{"op": "ensure-map", "path": […]}`（確保是 mapping，路徑上缺的逐層建立）。`<value>` 自帶型別，鍵的順序由呼叫端決定（JSON 物件沒有順序）：`{"str": "80"}`（一律雙引號；`_custom_alerts` 底下含換行、讀回仍是原字串的寫成 literal block）、`{"int": "80"}`／`{"float": "0.5"}`（只收標準十進位寫法；float 另收 `1.0e+22`、`1.5e-25` 這種尾數帶小數點、指數帶正負號的指數形，YAML 1.1 與 1.2 都讀成同一個 float（[#3866](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3866)）；其他寫法請送 `str`）、`{"bool": true}`、`{"null": null}`、`{"map": [["key", <value>], ["key", <value>, {"head": <text>, "line": <text>}], …]}`（鍵不可重複、不可是 `<<`；新增的鍵只有符合 `[A-Za-z_][A-Za-z0-9_-]*` 且不是 YAML 1.1 的布林／null 字（`y`、`n`、`yes`、`no`、`on`、`off`、`true`、`false`、`null`，不分大小寫）時寫成 plain，其餘一律雙引號，例如 `"010"`、`"on"`；第三個元素可省略，是該鍵的註解：`head` 寫在鍵的上方、可多行，`line` 寫在 `key:` 之後、只能一行）、`{"seq": [<value>, [<value>, {"head": <text>, "line": <text>}], …]}`（項目寫成 `[<value>, {註解}]` 這一對時帶註解：`head` 寫在該項 `- ` 的上方、可多行，`line` 寫在該項之後、只能一行；值一定是 JSON 物件，所以陣列形式的項目只可能是這一對）。註解（`head`、`line`、`head_comment`、`foot_comment`）是版面、不是內容：不讀回、不比對、不判定；每一行一律寫成 `# <那一行>`，所以不論內容是什麼都不會變成 YAML；含 carriage return、tab 以外的控制字元、DEL、U+0085／U+2028／U+2029、U+FEFF，或 `line` 含換行，都是呼叫錯誤（`bad_input`）；值是空的 mapping 或序列（寫成 `{}`／`[]`）的鍵不能帶 `line`（`bad_input`，訊息點名那個鍵；請改用 `head`）；非空 mapping 或序列的序列項目也不能帶 `line`（yaml.v3 會把它寫到別的項目那一行或丟掉，`bad_input`；請改用 `head`）；這種項目裡第一個鍵或項目的 `head` 會寫在外層 `- ` 之後、緊接它上方（`- # …`）。輸入必須是 UTF-8 的 JSON：不合法的 UTF-8、沒有成對的 `\uD800`–`\uDFFF` 跳脫、同一個物件裡重複的成員、大小寫不同的成員名稱都是呼叫錯誤（`bad_input`）。編輯在 yaml.v3 節點樹上做，編輯以外的節點與註解照原樣寫回；被編輯的節點本身的註解可能不保留（純量換成純量時保留行尾註解，換成 mapping 或序列時不保留）。重新輸出只改版面、不改內容：縮排變成 2 格、行尾註解與值之間變成一個空格、顯式鍵（`? a`）寫成 `a:`、空行可能消失；換行（CRLF 或 LF，依第一行）與開頭的 UTF-8 BOM 保留。編輯的結果節點樹與原檔相同時回 `unchanged`、不寫入——但呼叫後留在原位的文字不論有沒有變都要讀得乾淨：原檔驗證會點名時，沒有改變的編輯同樣以 `read_back_mismatch` 拒絕，不回 `unchanged`。只有註解的檔當成空檔改（如同空白檔）：op 套在空的 mapping 上，註解照原樣寫在最前面。寫入前對每個檔依序確認，任何一個檔任何一項不符就一個檔都不寫，並逐檔列出被拒的檔與原因：目標路徑有讀取端讀（`parse-tree` 單檔模式的那一筆 `readers` 不是空的、`role` 是 `config`）、要編輯的原檔 `parse-tree` 讀得了（沒有 `problem`；驗證點名原檔不構成拒絕：編輯可以修好一個 exporter 讀不進去的檔，但不能讓檔變壞，判的是要寫的文字）、每個 op 在節點樹與解析結果上都套得上、重新輸出不改到編輯以外的節點（ADR-203 §4 的不變式）、整批只判一次：把這次呼叫每個檔要寫的文字放在各自的路徑上、搬移的來源拿掉，走訪整棵樹一次（在記憶體內，不複製樹），以 `parse-tree` 的整棵樹模式判那棵樹，每個檔在那裡的那一筆有讀取端、沒有 `problem`、沒有 `verdict`，內容等於「原檔的解析結果套上這些 op」（新檔是給的值、搬移是來源的解析結果）（同一批的檔會互相影響，例如同一個目錄兩種拼法的 `_defaults` 一起寫時只有一個被選中，另一個以 `not_read` 拒絕；沒有改變、留在原位的檔同樣在那棵樹裡判），以及寫入前原檔與搬移來源仍是讀到的那份。整次呼叫可以修好樹、不能讓樹變壞：把呼叫前（磁碟）與呼叫後（整批寫入）兩棵樹相比，呼叫後多出呼叫前沒有的任何一項——批次以外的路徑失去讀取端（例如在被選中的 `_defaults.yml` 旁新建 `_defaults.yaml`，前者不再被選）、任何一筆（檔或目錄，含這次建立的目錄，例如 `x.yaml/a.yaml` 讓 `x.yaml` 目錄成為 `tree_refused`；或把被選中的載體搬走，讓另一種拼法被選中而讀不進去）新出現的 `verdict` 或 `problem`、或 da-guard 本身驗證（與 `da-guard --config-dir` 同一條路徑：同一租戶在兩個檔宣告等）新出現的錯誤、或這次寫入的租戶檔裡、共用鍵判決新讀成 unread、等級 ERROR 的租戶鍵（`key-verdict`；例如拼錯的 `mysql_conections`、標籤沒在根 `dimensions:` 宣告的維度鍵，[#3489](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3489)）——就整批拒寫（呼叫的 `reason` 為 `worsens_tree`，`worsened` 逐項列出路徑與變壞的內容，`kind` 為 `readers_lost`／`verdict`／`problem`／`duplicate_tenant`／`finding`／`unread`／`value_unread`／`dead_entry`／`schedule_unread`／`series_collision`（以租戶與鍵比對，不看寫哪個檔；只在 `/metrics` 寫入前就已收集不了時出現，否則由 `finding` 的 `metrics_not_gatherable` 報））。未讀鍵以「租戶＋鍵」比對：寫入前就有的不擋、修掉的照常通過，租戶搬進批次裡的檔也沿用它原本的基準；同一租戶在兩個檔宣告時，宣告它的檔連同其中的租戶放一邊、其餘照常判（呼叫前被放一邊的租戶沒有基準，刪掉一份不算新出現），空樹的基準是零個錯誤，仍判不了的樹（例如某個檔合併時解不開）在 stderr 印一行 `note:` 說明這次沒有檢查；範圍見 [ADR-205](adr/205-keys-no-reader-reads-are-judged-by-measurement.md) §6，例如只寫平台檔（例如拿掉根 `defaults:` 的值或 `dimensions:` 宣告）而讓別的租戶檔裡的鍵沒人讀，這裡不拒，由 validate-config 與 CI 報出。驗證錯誤以「種類＋路徑＋租戶」比對，所以別處原本就有的錯誤不擋無關的寫入，同一批把租戶從一個檔搬到另一個檔也照常通過；同一租戶在兩個檔宣告時驗證不會停下，那個租戶先放一邊、其餘照常驗證，呼叫前就重複的租戶在呼叫後的錯誤沒有基準、不算新出現（刪掉其中一份是修復）；驗證的警告與只有路由產生器判的項目不比對。寫入分三步：先把每個要編輯或新建的檔寫進同一個目錄的隱藏暫存檔，再逐一比對原檔與搬移來源仍是讀到的那份、目標仍不存在（有一個不符就以 `changed_during_write` 拒絕、一個檔都不寫），最後依「新建、搬移、編輯」的順序逐一就位：新建以 hard link 就位、搬移以 hard link 把來源掛到目標再移除來源的名字（兩者都不會覆蓋判定之後才出現的同名檔；檔案系統不支援 hard link 時改為再確認一次不存在後 rename），編輯以 rename 就位（rename 前一刻再比對一次；這是比對、不是鎖：比對之後、rename 之前另一個寫者寫進去的內容會被蓋掉）。取代既有檔歸在編輯那一組（比對位元組後 rename 蓋過去），取代不存在的路徑歸在新建那一組；刪除歸在搬移那一組：先以 hard link 把檔掛到旁邊的隱藏名稱，再趁路徑仍是那個檔時移除它的名字，整次呼叫完成後才移除隱藏連結。最後一步中途失敗時，已就位的新建檔再移除、已搬移的檔搬回來源、已刪除的檔從隱藏連結掛回原路徑（各檔 `not_written`；只動仍是這次放上去的那個檔，以 inode 比對，期間被換掉的不動，那樣的或還原不了的是 `maybe_written`；掛不回去的刪除檔留在隱藏名稱下），已 rename 的編輯與取代無法還原、保持已寫入（呼叫的 `reason` 為 `partial_write`，各檔的 `status` 標出 `written`）。寫入的檔盡量保留原檔的擁有者與群組（設不了時在 stderr 與 `warnings` 說明，不靜默）；symlink 不改寫；路徑存在但不是一般檔（FIFO、裝置、目錄）時不讀它，經 `parse-tree` 判定後以 `not_read` 拒絕。`--dry-run` 不寫入，給出每個檔要寫的文字（不帶 `--json` 時印在 stdout，每個檔前一行 `==> <path> <==`）。`--json`：stdout 恰好一份 `{"schema": "da-guard.write/v3", da_guard_version, command, status, reason, message, files, worsened}`，`files` 依輸入順序每個檔一筆 `{path, kind, from, status, reason, message, entry, problem, difference, content, warnings}`（`kind` 為 `edit`、`create`、`replace`、`move`、`copy` 或 `delete`，`from` 是搬移的來源（複製是 `null`，來源只在訊息裡點名）；讀進輸入之後，就算呼叫因 `--config-dir` 不是目錄等原因停下，每個輸入檔也都有一筆；輸入本身不合格時為 `[]`），`worsened` 是 `[{kind, path, tenant, finding, message}]`（`kind`：`readers_lost`、`verdict`、`problem`、`duplicate_tenant`、`finding`、`unread`、`value_unread`、`dead_entry`、`schedule_unread`、`series_collision`；`finding` 是驗證發現的種類，`unread` 時是鍵判決的原因，例如 `no_row`、`unregistered`，`value_unread`（鍵有人讀、值讀不懂，要改的是值）時是讀取端的說明，`dead_entry`（鍵有人讀、排程裡有條目永遠不會送出，#3502）時是第一個死條目的原因；把一個讀不懂的值換成另一個讀不懂的值、或改動死條目的原文，也算新出現），沒有值的是 `null`（`warnings`、`worsened` 為 `[]`）。整次呼叫的 `status` 為 `written`、`unchanged`（每個檔要寫的都是原檔內容，不寫）、`dry_run`、`refused` 或 `caller_error`；它的 `reason` 只在呼叫本身出錯時有值：`bad_flags`、`bad_input`、`bad_path`、`write_failed`（寫入失敗、沒有任何檔留下）、`partial_write`（寫到一半停下、有檔已寫入）；拒絕時為 `worsens_tree`（整批會讓樹變壞，見上）；因個別檔被拒或呼叫錯誤時為 `null`、看各檔。各檔的 `status` 另有 `not_written`（這個檔沒問題或還沒判到，但這次呼叫沒寫它；寫入後又還原的也是）與 `maybe_written`（不確定是否已就位）；`content` 是 dry run 要寫的文字（刪除為 `null`）；被拒的 `reason`：`not_read`、`symlink`、`original_unreadable`、`edit_not_applicable`、`not_round_trippable`、`read_back_mismatch`、`changed_during_write`、`declares_mismatch`；`entry` 是拒絕所依據的 `parse-tree` 那一筆（原檔或路徑的單檔模式、或整批寫入後那棵樹的那一筆）、`problem` 是 `{kind, message}`、`difference` 是 `{path, want, got}`（`want`／`got` 是 parse-tree 形式的值）。結束碼：0（每個檔寫入或未變，或 dry run）、1（拒絕，什麼都沒寫，被拒的檔逐一列出）、2（呼叫錯誤：旗標、輸入不是上述 JSON、路徑重複、是絕對路徑或在 `--config-dir` 外、不是正規形式（`path`／`from` 照收到的字串使用，`a//b.yaml`、`a/./b.yaml`、`a/../b.yaml`、`./a.yaml`、結尾 `/` 一律 `bad_path`，訊息點名原字串與它清理後的路徑，不會悄悄清理後寫到別處）、要編輯的檔或搬移的來源不存在、複製的來源不能複製（`bad_source`、`source_missing`、`bad_path`）、新建、搬移或不帶 `replace` 的複製到已存在的一般檔、寫入失敗；`partial_write` 時有檔已寫入）。Python 工具經 `scripts/tools/_lib_confedit.py` 用它（`write_all`；`edit_all`／`emit_all` 是只編輯／只新建的寫法）：改既有檔的 `patch-config`、`deprecate`（#3206 步驟 10b），以及 `patch-config` 為沒有 key 宣告的租戶新建 `<tenant>.yaml`；`scripts/tools/dx/generate_tenant_fixture.py` 把整個合成 fixture 的所有檔一次交給它新建（一批、整棵樹判一次，一個被拒就都不寫；`write` 拒絕是結束碼 1，`generate_tenant_fixture.py` 把它轉成自己的結束碼 2）；`onboard_platform.py`（Phase 1 的 `<tenant>.yaml`、Phase 2 的 `_defaults.yaml`）同樣把一次執行的 conf.d 檔一批交給它，寫進它在 `-o` 底下的草稿樹（`.onboard/conf.d/`，[#4014](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4014)）（已存在的檔以 `replace` 整份取代，註解以 `head`／`head_comment`／`foot_comment` 表達；拒絕一律轉成工具自己的結束碼 2）；`ops/da_assembler.py` 把 CR 渲染出的 `<metadata.name>.yaml` 交給它（`replace` 整份取代，檔頭是 `head_comment`；舊版面的 `<metadata.name>.yaml` 在同一批以 `delete` 刪掉）：`--render-cr` 被拒是結束碼 2，`--once` 則記在該 CR 的 status（`Error`）、記 log，繼續下一個 CR；`ops/offboard_tenant.py` 以 `delete` 項目刪宣告這個租戶的每一個設定檔（一批；路徑是 `parse-tree` 的 entry path），只做 Pre-check 時問同一批的 `--dry-run`，被拒（symlink、讀不了、拿掉後樹變壞的 `worsens_tree`）是結束碼 2、點名、什麼都不刪；`scaffold`（`scaffold_tenant.py`，`-o` 底下草稿樹 `.scaffold/conf.d/` 的 `_defaults.yaml`、`<tenant>.yaml`）與 `init`（`conf.d/` 的 `_defaults.yaml` 與 `<tenant>.yaml`）亦同；`scripts/tools/dx/migrate_conf_d.py` 把整個搬移計畫當成一批搬移（`{"path", "from"}`）交給它，`--dry-run` 問同一批的 `--dry-run`（被拒一樣逐檔點名、結束碼 2、一個都不搬），搬完後若 conf.d 在 git 工作樹裡，把每個來源的 index 項目原樣移到目標（同 `git mv`：`git status` 顯示改名、沒 stage 的修改照舊不 stage；有來源 git 沒追蹤時，搬之前就以結束碼 2 拒絕）；`scripts/tools/ops/assemble_config_dir.py` 把各來源 conf.d 要組裝的檔當成一批複製（`{"path", "copy", "replace": true}`，`--output` 裡同名的檔整份取代）交給它（被拒逐檔點名、結束碼 2、一個都不寫；這一輪建立的 `--output` 再移除），`--check` 問同一批的 `--dry-run`，什麼都不建立（`--output` 不是目錄時對一個暫存空目錄判） |
| `threshold-values` | **不經 `da-tools guard` 轉發**，只供 `check_threshold_unit_sanity.py` 直接呼叫 da-guard binary（`da-guard threshold-values < values.json`，[#3267](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3267)）：不讀樹，從 stdin 讀 JSON 陣列 `[{key, text}, …]`，依同樣順序印出 exporter 怎麼讀每個閾值原文：`number`（`value[:severity]` 文法讀到的有限數值，否則 `null`）、`non_finite`（`"NaN"`／`"+Inf"`／`"-Inf"`，含 `1e999` 這類溢位，否則 `""`）、`severity`（後綴被拒為 `""`）、`refused`（exporter 對該 key 拒收的原因 `non_finite`／`unparsed`，否則 `""`；只有這欄與 key 有關，`<key>_critical` 整個值當數字讀）。全部取自 `pkg/config` 的 `ReadThresholdText`。結束碼 0；多了參數、讀不到 stdin 或 stdin 不是這種陣列為 2 |
| `key-spellings` | **不經 `da-tools guard` 轉發**，只供 Python 工具（Policy-as-Code、`diagnose`、`backtest-threshold`、`threshold-recommend`）直接呼叫 da-guard binary（`da-guard key-spellings < keys.json`，[#3556](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3556)）：不讀樹，從 stdin 讀租戶設定鍵的 JSON 字串陣列，依同樣順序印出 `{key, canonical, spellings}`：`canonical` 是 exporter 的現行拼法（退役別名套在鍵的前段，完全相同或帶 `_critical`，`{…}` 原樣保留），`spellings` 是同一個閾值的所有拼法、現行拼法排第一。全部取自 `pkg/config` 的 `SpellingsOf`。結束碼 0；多了參數、讀不到 stdin 或 stdin 不是字串陣列為 2 |

**Binary 解析順序**

1. `--da-guard-binary <path>`（顯式覆寫）
2. `$DA_GUARD_BINARY` 環境變數
3. `$PATH` 上的 `da-guard`

找不到時印出安裝指引（從 `tools/v*` release 下載 / `sh scripts/ops/go_build.sh components/threshold-exporter/app ./cmd/da-guard /usr/local/bin/da-guard`）。

**`defaults-impact` 主要 flags**

| Flag | 預設 | 說明 |
|---|---|---|
| `--config-dir <path>` | （必填） | conf.d/ 根目錄 |
| `--scope <path>` | 整棵樹 | 限定 `--config-dir` 底下（含其本身）的某個目錄（CI 傳變更的 `_` 開頭 YAML（如 `_defaults.yaml`、`_profiles.yaml`）所在目錄，相對於 `--config-dir`；同一根下改到多個目錄時傳 `.`）。相對路徑**相對於 `--config-dir`**，與目前工作目錄無關：`--config-dir conf.d/ --scope db/`（`.` 為整棵樹）；絕對路徑照用。解析後落在 `--config-dir` 之外為 exit 2（[#2588](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2588)） |
| `--required-fields <a,b,c>` | 空 | dotted-path 必填欄位 CSV，對有效設定判定。第一段是路由層鍵（`_routing`、任何 `_routing` 開頭的鍵、`_severity_dedup`）的路徑直接回 exit 2 並說明（[#2904](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2904)；過去對解析後的 routing 判定），不會悄悄失效 |
| `--cardinality-limit <n>` | 根 `_defaults.yaml` 的 `max_metrics_per_tenant`（未設 = 500；負值 = 不檢查） | 每租戶的列數上限：比的是 exporter 對該租戶實際會產生的 `user_threshold` 列數（取一天中最多的時段、在 exporter 自己的截斷之前；`_critical`、維度鍵、#1231 舊拼法的雙送列、custom alert 都照 exporter 的實際列數算，`disable` 與 exporter 不送的鍵不算，[#3380](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3380)）；超過即 `cardinality_exceeded`（error），超過 warn-tier 即 `cardinality_warning`。這個值是 da-guard 的預算：exporter 只截斷超過它自己 `max_metrics_per_tenant` 的列，finding 會寫明那個上限會不會截斷（明確給的值低於它時，超過預算也不會被截斷）；列數超過 exporter 上限時不論預算設多少一律報 `cardinality_exceeded`（明確給的值高於上限也一樣，訊息寫明會截斷到多少與預算是多少）；明確給值即覆寫，`0` = 停用 |
| `--cardinality-warn-ratio <r>` | 0.8 | warn-tier 比例（0 < r < 1） |
| `--baseline-config-dir <path>` | 空 | 變更前的同一棵 conf.d（CI 傳 PR 的 merge-base）；根 `_defaults.yaml` 的 `max_metrics_per_tenant` 被調高或關閉時，報告開頭加一則提示。不影響 exit code |
| `--format md\|json` | md | 輸出格式 |
| `--output <path>` | stdout | 寫入指定檔；parent dir 必須存在 |
| `--warn-as-error` | false | 把 warning 視為 error 影響 exit code |

**Exit codes**

| Code | 意義 |
|---|---|
| 0 | clean — 沒 error 級 finding（warning 不擋，除非 `--warn-as-error`），樹上也沒有只能由 route generator 判的內容（見 4）。`--scope` 內沒有租戶時照樣跑所有檢查：不依賴租戶的那些（defaults 檔形狀、`/metrics` 無法 gather）有 finding 就照常出報告、依 finding 決定結束碼；完全沒有 finding、也沒有未判定的內容才印「vacuously safe」、回 0（[#2991](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2991)） |
| 1 | guard 偵測到 error，或 `--warn-as-error` 下有 warning — block merge / commit |
| 2 | caller error（flag 錯、路徑不對——`--config-dir`／`--scope` 不存在、路徑中途有一段不是目錄或 symlink 迴圈——、scope 跑出 root 之外（含經由 symlink 指到 root 外）、binary 找不到），以及 conf.d 裡有不是合法 UTF-8 的路徑名稱（任何輸出都裝不下它；`served-values`、`effective`、`key-refs`、`key-verdict`、`parse-tree`、`compile-custom-alerts` 共用同一道檢查，訊息以跳脫形式指名那些位元組，例如 `"bad-\xff.yaml"`；先前驗證回 0，[#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206)）。`--baseline-config-dir` 例外：指到不存在的路徑不算錯，照常判定 |
| 3 | exporter 載入時會整份丟掉的檔，加上 da-guard 自己無法 decode 的檔，以及 exporter 載入時 stat 或讀取失敗的檔與無法列出內容的子目錄（與 `served-values` 的 `unreadable` 同一份，報告另列「Files the exporter cannot read」，JSON 報告為 `unreadable`；指向目錄的 symlink 不列入，[#2588](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2588)），限與本次執行有關者（`--scope` 內的檔，及 `--scope` 以上各層目錄的 `_` 開頭檔；無法列出內容的目錄則在它就是 `--scope`、位於 `--scope` 之下或包含 `--scope` 時才算），以及讀不到的 `--scope` 本身（stat 因路徑不對以外的原因失敗，例如權限不足、位在執行身分無法進入的目錄底下；以 `stat_error` 列出，與遮住它的目錄的 `walk_error` 並列）與讀不到的 `--config-dir` 本身（無法列出內容時以 `.` 的 `walk_error`、無法 stat 時以 `.` 的 `stat_error` 列出，原因印在 stderr；過去為 2，[#2627](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2627)）；與 `--cardinality-limit` 無關。報告與 stderr 列出這些檔（相對於 `--config-dir`）；無法 decode 的檔一次可能只列出第一個，修好後重跑。優先於 1，也取代「vacuously safe」的 0。自 [ADR-203](adr/203-conf-d-is-parsed-once.md) 步驟 6（[#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206)）起，exporter 載入每份檔前先經 `parse-tree` 的判定，凡 `parse-tree` 判為讀不了的檔（一個檔裡有多份文件或只有 `---` 的尾端文件、`!!binary`／`!!set` 這類白名單外的型別標記、非特定標記 `!`、檔案中段的 BOM、null 鍵、重複鍵、非純量鍵等，封閉清單見 `parse-tree` 一節）都整份丟掉，因此也列在這裡（`parse_failed`）；exporter 的 log 與 `da_config_parse_refused_total` 帶 `parse-tree` 的 `kind`。權威定義是契約測試 `TestExitThree_NamesExactlyTheFilesTheExporterDrops`（#2123、#2179；它的語料含上述 `parse-tree` 拒收的寫法，每一列丟掉哪個檔另由 `TestExitThree_ParseTreeRowsAreDropped` 釘死） |
| 4 | **未判定**（[#2904](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2904)，[ADR-203](adr/203-conf-d-is-parsed-once.md) §9）：樹上有只能由 route generator 判的內容，而 da-guard 不再判路由與 domain policy（不出任何路由類 finding）。判的是 `--config-dir` **整棵樹**、不看 `--scope`（generator 對整棵樹判），檔案與內容取自 `parse-tree` 的同一份結果（generator 會讀的檔）。每筆證據 `{file, field, reason}`，`reason` 是封閉清單：`routing_key`（任一深度的 mapping 鍵是路由層鍵——`_routing`、任何 `_routing` 開頭的鍵含拼錯的、`_severity_dedup`——或鍵名為 `routing_profiles`；`field` 為點分路徑，list 元素寫成 `[i]`）、`domain_policy`（`_domain_policy.yaml`／`.yml`，任一層，`field` 為空；或其他 generator 會讀的檔頂層有 `domain_policies` 鍵，`field` 為 `domain_policies`，generator 在所有模式拒收整棵樹，[#3126](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3126)）、`routing_profiles_file`（`_routing_profiles.yaml`／`.yml`，任一層；`field` 為空）、`unreadable_outside_run`（`parse-tree` 判為讀不了、而本次執行的 exit 3 沒有點名的路徑：`--scope` 以外的這類檔，以及檔名像設定檔的目錄或指向目錄的 symlink（`not_regular_file`，exporter 不當成檔案讀）；generator 對整棵樹判，仍會整棵拒收。`field` 為 `parse-tree` 的 kind；整棵樹都掃不了時為 `.` 的 `read_failure`。自 ADR-203 步驟 6（[#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206)）起取代 `generator_unreadable`：exporter 拒收 `parse-tree` 判為讀不了的每一份檔，本次執行會讀到的這類檔一律是 exit 3，不再同時列為證據）、`invalid_tenant_id`（`tenants:` 底下租戶 id 規則不接受的 id，exporter 照送、generator 拒收整棵樹；`field` 為 `tenants.<id>`）、`duplicate_tenant`（同一個租戶 id 由兩個租戶檔宣告，列名稱排序較後的那個檔；整棵樹執行時 exporter 已以 exit 2 拒收，`--scope` 執行看不到時由這裡回報；`field` 為 `tenants.<id>`）。寧可多報 4、不漏報：拼錯而 generator 會忽略的鍵也算。JSON 報告在與 `parse_failed`／`unreadable` 同層一律有 `undetermined`（沒有時是 `[]`）：一般報告、`--scope` 內沒有租戶的報告、解析到一半停下的報告（exit 3，仍列出算得出的證據）三者都有。Markdown 報告另列「Routing and domain policy: not judged」一節（最多 20 筆，其餘只計數）與補救一句，stderr 印一行同義提示。補救：跑 `da-tools generate-routes --config-dir <conf.d> --validate --strict`（提示帶入這次的 `--config-dir`；路徑含換行等無法顯示的字元時改印佔位字 `<dir>`）。優先序 **3 > 1 > 4 > 0**：3 與 1 照常優先；`--warn-as-error` 只影響 1。`--scope` 內沒有租戶、沒有 finding、但樹上有這類內容時是 4，不是「vacuously safe」的 0；沒有這類內容的樹照常回 0。 |

**`unregistered_finding_kind`（[#2904](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2904)）**：每筆 finding 的 `kind` 都來自一份封閉清單（下方各表，Routing 檢查那張除外）。若某筆 finding 沒有清單內的 kind（da-guard 的 bug），報告照常完整寫出（`--format json` 與 `md` 皆然，`--output` 照寫），該筆的 `kind` 寫成 `unregistered_finding_kind`、嚴重度一律改為 `error`（summary 一併重算），stderr 印一行說明有幾筆受影響，結束碼為 1。這個值屬於 JSON 契約；看到它請回報。

**必填欄位、多餘覆寫與 cardinality**

| Finding kind | 嚴重度 | 觸發 |
|---|---|---|
| `missing_required` | error | `--required-fields` 列的某個 dotted path 在租戶的有效設定裡不存在，或存在但值是 null（閾值 key 的 null 不是停用，要停用請寫 `disable`）；每個租戶、每個欄位一筆，Field 是那個路徑 |
| `redundant_override` | warn | 這一行覆寫刪掉也不會改變任何東西，拿掉、靠繼承即可。閾值鍵：刪掉這一行後 exporter 送出的閾值列從現在起都相同，且沒有別的 finding 負責這一行。保留鍵：只在保留鍵登錄檔寫明 exporter 是唯一讀者（租戶檔、平台檔、profile 三層都讀）、形狀不是 mapping 或 list，而且值是與繼承值相同的純量、沒有別的 finding 負責這一行時才報（目前是 `_silent_mode` 與 `_state_*`）。從被拒收的子目錄 defaults key 繼承來的不報 |
| `cardinality_exceeded` | error | 租戶的預測列數（見 `--cardinality-limit`）超過每租戶上限；或沒超過上限、但超過 exporter 自己的 `max_metrics_per_tenant`（exporter 會悄悄截斷） |
| `cardinality_warning` | warn | 租戶的預測列數沒超過上限，但超過 warn-tier（上限 × `--cardinality-warn-ratio`）；訊息寫出占上限的百分比與剩餘列數 |

**Routing 檢查（[#2280](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2280)）**

⚠️ 自 [#2904](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2904) 起 `defaults-impact` **不跑本節的檢查**，自 [#2905](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2905)（ADR-203 §7 步驟 3）起 da-guard 已沒有這些檢查的程式：下表的 finding 不會出現在它的報告裡（樹上有這類內容時回 exit 4）。route generator（`generate-routes --validate --strict`）報同名 finding；本節保留作為各 kind 的定義，內容照 da-guard 當時的回報寫成。

routing 檢查的對象是租戶**解析後**的 routing，與 route generator（`generate-routes`）合併的三層相同：根目錄的 `_routing_defaults` → `_routing_profile` 參照的 routing profile → 租戶自己的 `_routing`，逐頂層鍵淺合併，最後把 `{{tenant}}` 換成租戶 id。`_routing_enforced` 不參與，只有它的 `group_by` 會判 `routing_group_by_invalid`、`match` 的形狀會判 `routing_enforced_match_invalid`。平台檔讀 `--config-dir` 整棵樹（與 generator 一致，[#2326](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2326)）：`_routing_defaults` 沿租戶的目錄鏈逐層淺合併、子目錄的 routing profile 與 domain policy 只作用於所在子樹；不看 `--scope`，所以子樹外的樹形錯誤在 scoped 執行也會報（generator 會拒收整棵樹）。租戶那一層就是 generator 讀的來源（[#2291](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2291)）：租戶檔自己的 `_routing` / `_routing_profile`，蓋在根目錄平台檔 `tenants.<id>` 同名鍵之上（租戶檔寫了該鍵就整個取代）；**不**讀合併後的有效設定，所以 defaults 區塊或 threshold profile 裡的 `_routing` 不會被當成租戶的 routing 來判，而是報 `routing_in_unread_location`。`--required-fields` 中 `_routing` 或 `_routing.` 開頭的欄位同樣對解析後的 routing 判定，其他欄位照舊讀有效設定。主 receiver、`overrides`、ADR-104 `routes` 各條目的 receiver 都做相同的形狀檢查，並依 `_domain_policy.yaml` 判 receiver type：`forbidden_receiver_types` 與 `allowed_receiver_types` 分開判，同一個 receiver 可同時違反兩條。

| Finding kind | 嚴重度 | 觸發 |
|---|---|---|
| `invalid_route_entry` | error | `routes` 不是 list，或某條目 generator 會略過（非 mapping、有 `continue` / `match_re` 等不支援的鍵、`match` 缺或空、label 不合法、值不是非空字串）；Field 為 `routes` 或 `routes[i]` |
| `routing_value_not_string` | error | `routes[i].match` 的值或 `overrides[i].alertname`／`metric_group` 是 route generator（經 `da-guard parse-tree`，yaml.v3）讀成的非字串（`true` 是布林、`8` 是整數、`2001-12-15` 是時間、`~` 是 null、`!!int 5`；`yes`／`on`／`1:30` 是字串，#2906）；Field 為 `routes[i].match.<label>` 或 `overrides[i].alertname`／`metric_group`。與 `generate-routes --strict` 的 ERROR 同一判準（#2431）。修法：加引號，例如 `team: "yes"` |
| `routing_group_by_invalid` | error | `group_by`（主 route、`overrides[i]`、`routes[i]`）的元素照 route generator 的讀法（yaml.v3）不是字串（未加引號的 `8`、`true`）、是空字串、重複前面已列的 label，或是 `...` 與其他 label 並存；Field 為 `group_by[i]`、`overrides[i].group_by[j]` 或 `routes[i].group_by[j]`。根目錄 `_routing_enforced.group_by` 也會判，僅限 generator 會產出那條 route 時；此時 tenant 欄空白，Field 為 `<檔案>:_routing_enforced.group_by[i]`，用了 `{{tenant}}` 時為 `<檔案>:_routing_enforced (<租戶>).group_by[i]`，每個租戶各判一次，沒有 routing 的租戶也算，但租戶檔 body 為 null（或不是 mapping）、且沒有根目錄平台檔 `tenants.<id>` 補成 mapping 的租戶不算——產生器不載入它（#2519）。後三者 Alertmanager 拒收整份 config，非字串則會以名為該文字的 label 分組。與 `generate-routes --strict` 的 ERROR 同一判準（#2503）。修法：加引號（`"8"`）或刪掉該元素 |
| `domain_policy_violation` | error | 主 receiver／`overrides[i]`／`routes[i]` 的 type 違反 domain policy；訊息含 domain、constraint 與該值來自哪一層 |
| `critical_escalation_missing` | error | domain policy 設了 `require_critical_escalation: true`，但 severity=critical 告警到不了任何 pagerduty receiver：主 receiver 不是 pagerduty，也沒有會 render 的 `routes` 條目 match 含 `severity: critical` 且送 pagerduty（[#2325](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2325)）；Field 為 `receiver.type`，每個要求此約束的 domain 各一筆。值不是布林時改報 `domain_policy_unusable`（Field `<檔案>:domain_policies.<domain>.constraints.require_critical_escalation`） |
| `critical_escalation_leak` | warn | 租戶有升級路徑，但這個非 pagerduty 目的地（`overrides[i]`／`routes[i]`，最後是主 receiver）仍會比 pagerduty 先收到部分 severity=critical 告警；訊息點名攔走的 label 組合。判準與 generator `--validate` 的 WARN 相同（前面的子路由 match 是它的子集就不算、match 寫到別的 tenant 或非 critical 的 severity 也不算）；Field 為 `<ref>.receiver.type`。不擋 |
| `unknown_routing_profile` | error | `_routing_profile` 指向沒有定義的 profile（只有空白也算）。`--validate` 回 1；tenant-api 檢查整棵樹，所以任何租戶的寫入都會被擋；`--output-configmap` 等產出模式照常產出，該租戶落回繼承的路由 |
| `domain_policy_unusable` | error | `_domain_policy.yaml` 的結構無法使用（例如 `tenants` 不是 list），或 `domain_policies:` 寫在 `_domain_policy.yaml`／`.yml` 以外的檔（Field `domain_policies`，[#3126](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3126)）；tenant 欄空白。表中是 da-guard 當時的行為（只略過依賴它的檢查）；route generator 自 [#3116](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3116)／[#3126](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3126) 起對每一種情況都在所有模式拒收整棵樹 |
| `routing_profiles_unusable` | warn | `routing_profiles:` 不是 mapping；tenant 欄空白。`generate-routes` 同一判準、印 WARN、不擋（#2904） |
| `routing_defaults_routes_ignored` | error | `_routing_defaults` 帶了 `routes`（應放在 profile 或租戶）；兩端都在合併前丟掉，generator 的 `--validate` 同樣擋 |
| `routing_key_ignored` | error | 租戶 `_routing`、routing profile、`_routing_defaults`、`_routing_enforced`（含其下 receiver、`overrides` 條目、`routes` 條目的 receiver）裡 route generator 不讀的鍵，例如 `continue`、`mute_time_intervals`、拼錯的鍵；產出與沒寫時相同，generator 的 `--validate` 同樣擋（#2960）。租戶的 `_routing`：tenant 欄為該租戶、Field 為相對於 `_routing` 的路徑（例如 `overrides[0].matchers`）；其他：tenant 欄空白、Field 為 `<檔案>:<鍵路徑>`（例如 `_routing_profiles.yaml:routing_profiles.p1.continue`）。鍵照原文判定（`1:` 也算），null 鍵與 `http_config` 底下不看；⚠️ 布林、數字、日期這類鍵，da-guard 照自己的讀法印出（例如 `True:` 印成 `true`、`1.0:` 印成 `1`），判定不變。另報產生器不讀的 `_routing*` 鍵（#2983）：租戶設定裡 `_routing`／`_routing_profile` 以外的（tenant 欄為該租戶、Field 為該鍵，例如 `_routing_profle`；租戶檔與根目錄平台檔的 `tenants.<id>` 項目都看），`_` 檔最上層 `_routing_defaults`／`_routing_enforced` 以外的（Field 為 `<檔案>:<鍵>`，例如 `_defaults.yaml:_routing_defualts`；沒有 `defaults:` 的 defaults 檔最上層的 `_routing` 也改由這裡報，不再是 `routing_in_unread_location`） |
| `routing_not_mapping` | error | 租戶的 `_routing`（租戶檔蓋在根目錄平台檔 `tenants.<id>` 之上）照 route generator 的讀法（yaml.v3）既不是 mapping、也不是停用字串（`disable`／`disabled`／`off`／`false`，須為 YAML 字串；未加引號的 `off` 也是字串，#2906）：例如 `"slack"`、`no`、list、null、未加引號的 `false`（YAML 布林）。generator 對這個租戶不產出任何 route（不改走 `_routing_defaults`），`--validate` 與 `--strict` 都擋（#2341）。Field 為 `_routing`。要停用寫 `_routing: off` 或 `disable` |
| `severity_dedup_invalid` | error | `_severity_dedup` 是 exporter 讀不懂的值（`da-guard served-values --config-facts` 的 `severity_dedup_problems`，與 key verdict 的 value_unread 同一個 Go 檢查）：例如加引號的 `"no"`、`"yes"`、空字串、數字；或寫成排程（`severity_dedup_schedules`：時間窗或 `expires:`，exporter 只讀 `default`）。不論寫在租戶檔或平台檔 `tenants:` 條目（profile 裡的 `_severity_dedup` exporter 完全不套用，連 `default` 也不讀，由 `profiles` 列與既有 WARN 點名，這裡不判）；generator 在所有模式拒收整棵樹（回 1，[#2906](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2906)、[#3621](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3621)）。訊息帶檔名，值只在是一般名稱時照寫（其他以長度表示）。先前這些值靜默當成 enable。tenant 欄為該租戶（profile 時為空），Field 為 `_severity_dedup` |
| `routing_profile_invalid` | error | 租戶的 `_routing_profile` 不是 profile 名稱（字串）也不是 null：例如寫成 mapping（含帶時間窗的 `{default: p1, overrides: [...]}`）、數字、布林、list；generator 在所有模式拒收整棵樹（回 1，[#3269](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3269)）。先前這些值被靜默略過，租戶落回預設路由。`check_routing_profiles.py` 以同一個判斷、同一則訊息報 ERROR（不分 `--strict`，回 1）。tenant 欄為該租戶，Field 為 `_routing_profile` |
| `invalid_tenant_id` | error | 宣告的租戶 id 不是 DNS-1123 label（1–63 個小寫英數與 `-`，首尾為英數；[ADR-202](adr/202-single-source-for-the-legal-tenant-id-character-set.md)）：空字串、含大寫、`_`、`.`、空白，或超過 63 字元；generator 在所有模式拒收整棵樹（回 1，#2341、ADR-202）。訊息引用 schema 的規則說明。空 id 先前會產生 `tenant=""` 的 matcher，把沒有 tenant label 的平台告警導走。tenant 欄為該 id（空 id 時空白），Field 為 `<租戶檔>:tenants.<id>` |
| `routing_defaults_not_mapping` | error | `_routing_defaults`（根目錄 `_` 檔，或子目錄的 defaults 載體）既不是 mapping 也不是 null；這一層不貢獻任何值，generator 的 `--validate` 與 `--strict` 都擋（#2341）。tenant 欄空白，Field 為 `<檔案>:_routing_defaults` |
| `routing_enforced_match_invalid` | error | 根目錄已啟用的 `_routing_enforced` 的 `match` 不是非空字串組成的 list（例如 `routes[i].match` 的 mapping 寫法 `{severity: critical}`、單一字串、`[1]`、`[~]`）；generator 不從這個區塊產出 enforced route，`--validate` 擋（#2989）。先前 generator 靜默丟掉這種 `match`，NOC route 收全部告警。tenant 欄空白，Field 為 `<檔案>:_routing_enforced.match` |
| `routing_enforced_match_migrated` | warn | 生效中的 `_routing_enforced` 的 `match` 有 matcher 寫在 `da_migrated` 上（任何運算子與值，一個元素寫多個 matcher 也算；名字只出現在值裡，例如 `alertname="da_migrated"`，不算）；這個 label 只有 migrate-rule 的告警帶，影子期的 migrated 告警在 enforced 路由之前就被影子路由收走，所以這種 matcher 讓 NOC 路由只收、或完全不收已切換租戶的 migrated 告警。路由照寫的產出，任何模式都不擋，`--strict` 也是（[#4368](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4368)）。tenant 欄空白，Field 為 `<檔案>:_routing_enforced.match[i]` |
| `routing_enforced_match_alert_source` | warn | 生效中的 `_routing_enforced` 的 `match` 有 matcher 寫在 `alert_source` 上，而且還照 [#1273](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1273) 以前「租戶告警不帶這個 label」的寫法：`alert_source=""`（以及其他匹配空值、不匹配 `tenant` 的寫法，例如 `!~".+"`）讓 NOC 路由**一則租戶告警都收不到**；`alert_source!=""`、`=~".+"`（匹配 `platform` 與 `tenant`、不匹配空值）讓 NOC 路由連租戶告警一起收，與租戶自己的路由**雙送**。值裡寫到 `tenant` 的 matcher（`="tenant"`、`!="tenant"`）、`!="platform"`、`="platform"` 不算。路由照寫的產出，任何模式都不擋，`--strict` 也是（[#4927](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4927)）。修法：只收租戶告警寫 `alert_source="tenant"`；平台以外全部（含沒帶 label 的自寫規則）寫 `alert_source!="platform"`。tenant 欄空白，Field 為 `<檔案>:_routing_enforced.match[i]` |
| `routing_in_unread_location` | error | `_routing` 或 `_routing_*` 寫在 generator 不讀的位置：任一層 `_defaults.yaml` 的 `defaults:` 區塊內、根目錄平台檔 `profiles:` 的某個閾值 profile 內（`_` 檔頂層讀不到的 `_routing*` 鍵自 #2983 起報 `routing_key_ignored`，不報本 finding）。defaults 區塊裡的會被 exporter 併進有效設定，但不會產生任何 route。**閾值 profile**（[#2914](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2914)）：報的是所有路由層的鍵——`_severity_dedup` 與任何以 `_routing` 開頭的鍵，與 exporter 不補入租戶的鍵同一個判定——不論有沒有租戶綁定該 profile、不論 `--scope`。generator 只從租戶自己的條目（租戶檔，或根目錄平台檔 `tenants:` 裡該租戶的條目）讀這些鍵，exporter 也不把 profile 裡的補入租戶（每次 load 印一行 ERROR，計入 `da_config_profile_routing_keys`），所以它們對任何租戶都沒有作用，實際送出的 route 與 inhibit rule 不受影響。遷移：`_routing` 改寫成 `_routing_profiles.yaml` 的 routing profile，再於租戶條目設 `_routing_profile`（或寫進租戶自己的 `_routing`）；`_severity_dedup`、`_routing_profile` 寫進租戶自己的條目；最後從 profile 刪掉。tenant 欄空白，Field 為 `<檔案>:<鍵路徑>`（例如 `_profiles.yaml:profiles.p1._routing`）；訊息指引改寫到根目錄的 `_routing_defaults`、`_routing_profiles.yaml` 或租戶自己的檔。⚠️ **根目錄** `_defaults.yaml` 的 `defaults:` 區塊帶 `_routing*` 時 exporter 會 decode 失敗、整份丟掉，這種寫法以 exit 3（`parse_failed`）呈現，不出本 finding；子目錄的 `defaults:` 區塊才會出本 finding。子目錄 `_defaults.yaml` 頂層的 `_routing_defaults` 自 #2326 起會被讀、不報；但寫在子目錄**其他** `_` 檔（例如 `team/_routing.yaml`）頂層的 `_routing_defaults` 不會被讀（同一個檔放在根目錄會被讀），報本 finding，generator 的 `--validate` 同樣擋。自 #2904 起上述每一處 generator 都報同名 finding、`--validate` 同樣擋（根目錄 `defaults:` 那一種 da-guard 以 exit 3 呈現，generator 照報）。`profiles:` 或 profile 裡有非字串鍵時，旁邊的 `_routing` 照報（#2904）。另外，`_routing: disable` 的租戶遇到 `--required-fields _routing*` 仍報 `missing_required`，訊息會註明是明示停用 |
| `routing_enforced_below_root` | error | 子目錄的檔有 `_routing_enforced`（只在根目錄讀；#2326）。generator 拒收整棵樹（結束碼 2） |
| `routing_defaults_null_below_root` | error | 子目錄層 `_routing_defaults` 的 `receiver` 或 `overrides` 寫成 null；generator 拒收（結束碼 2） |
| `routing_profile_duplicate` | error | 同一個 routing profile 名稱定義在兩個檔（含根目錄 `.yaml` 與 `.yml`）；保留名稱順序上先出現的定義（根目錄優先），Field 點名後者；generator 拒收（結束碼 2） |
| `domain_policy_out_of_scope` | error | 子目錄的 `_domain_policy.yaml` 點名了該子樹外的租戶；該條目不生效 |

同一個租戶 id 由兩個租戶檔宣告時，exporter 的解析直接拒絕（`duplicate tenant ID`），da-guard 在任何檢查之前以結束碼 2 結束。

這些 finding 不會把檔案列進 exit 3；語法壞到 exporter 讀不了的平台檔仍只以 exit 3 點名一次。

**`_defaults.yaml` 的 `defaults:` 包裝（[#2386](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2386)）**

| Finding kind | 嚴重度 | 觸發 |
|---|---|---|
| `root_defaults_unwrapped` | error | 根目錄的 defaults 檔（`_defaults.yaml`／`.yml`）的 `defaults:` 不是 mapping（沒有這個鍵，或有鍵沒有值），頂層又有下列鍵：閾值（不以 `_` 開頭的鍵）與 `_routing` 開頭以外的保留鍵（例如 `_severity_dedup`、`_silent_mode`、`_state_*`）。不列入：exporter 根目錄設定結構的欄位（例如 `state_filters`、`max_metrics_per_tenant`）、其他工具從頂層讀的 `_routing_defaults`／`_routing_enforced`、defaults 合併在每一層都丟掉的 `_metadata`、`_routing` 開頭的鍵（route generator 不從 defaults 檔讀 routing，寫錯位置由 `routing_in_unread_location` 報）、其他 `_` 開頭的鍵（例如只用來掛 YAML anchor 的 `_x: &x`）。defaults 合併此時讀整份文件，`/effective` 與其他檢查讀的合併結果顯示這些鍵；exporter 的根目錄解析只從 `defaults:` mapping 讀閾值，`/metrics` 不會從這個檔帶出它們，載入也不出聲。實測：頂層閾值不出現在 `/metrics`；頂層 `_severity_dedup: disable` 在 `/effective` 顯示 `disable`、`/metrics` 送 `enable`。tenant 欄空白，Field 為檔名，訊息列出這些鍵，並提醒根目錄 `defaults:` 只能放數值；鍵中有 `_custom_alerts` 時另說明沒有讀取端從 `_defaults.yaml` 讀它，清單要寫在租戶條目、根目錄平台檔的 `tenants:` 或 profile（[#3042](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3042)；`defaults_toplevel_ignored` 的根目錄訊息同）。只看根目錄：子目錄的 defaults 檔沒有包裝時，合併結果就是送出的值 |
| `defaults_toplevel_ignored` | error | 任一層的 defaults 檔，`defaults:` 是 mapping（`{}` 也算，YAML `!!set` 也算），頂層又有上列那些鍵。defaults 合併此時只讀 `defaults:` 這個 mapping（exporter 的 `ExtractDefaultsBlock`），這些鍵不會出現在任何租戶的 `/effective`；`defaults:` 沒有值時合併讀整份文件，不報。實測（子目錄）：包成 mapping 後，頂層的閾值與 `_severity_dedup` 不再出現在 `/metrics`；`_silent_mode`、`_state_*` 只影響 `/effective`，任何寫法都不出現在 `/metrics`。tenant 欄空白，Field 為檔案路徑，訊息列出這些鍵；子目錄的訊息建議移進 `defaults:` 或讓 `defaults:` 不給值——但子目錄 defaults 不支援的鍵（`subtree_default_reserved_key` 報的那些，例如 `_silent_mode`、`_severity_dedup`、`_state_*`）不建議移進去（移進去只會換成那個 finding），改給該 finding 依鍵而定的修法（今天它在頂層沒有作用，`/effective` 與 exporter 送出的值都不含它，先從該檔刪掉即可維持現狀；這時也不建議「讓 `defaults:` 不給值」）（[#2388](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2388)），根目錄的訊息提醒根目錄 `defaults:` 只能放數值 |
| `root_defaults_critical_key` | warn | 根目錄 defaults 檔的 `defaults:` mapping 裡有 `<key>_critical`（新舊兩種拼法都算；`_state_`、`_silent_` 開頭的除外），而 `<key>` 在根目錄與內建層都沒有值（[#4173](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4173)）。根目錄的 `<key>_critical` 是每個租戶的 critical 預設值（租戶沒寫時用它，租戶自己寫的蓋過它），但 exporter 只在基底有值時送 critical 列，所以這一行什麼都不送。修法：在根目錄給 `<key>` 值，或刪掉這一行。基底有值時不報：那是平台的 critical 值，租戶寫同值判 `redundant_override`。tenant 欄空白，Field 為 `<檔名>:defaults.<key>` |

三者都略過 exporter 丟掉的檔（仍只以 exit 3 點名）。

**子目錄 defaults 送不出去的 key（[#1976](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1976)）**

| Finding kind | 嚴重度 | 觸發 |
|---|---|---|
| `subtree_default_undeliverable` | error | 租戶從子目錄 `_defaults.yaml` 繼承了一個閾值 key，而根目錄 `_defaults.yaml` 與 `optional_overrides:` 都沒有宣告它（threshold registry 的 key 由讀取端內建，算已宣告，不在這裡報）。租戶的有效設定（`/effective`）會顯示該 key 的某個值，但 exporter 不會為它產生任何 series，該 key 的告警永遠不會觸發；exporter 載入時印 ERROR，並把該租戶計入 `da_config_subtree_undeliverable_tenants`。判定直接取 exporter 自己載入這棵樹的結果，da-guard 不另做判斷，只報 `--scope` 內的租戶。修法：把該閾值 key 宣告在根目錄 `_defaults.yaml` 或 `optional_overrides:`。`<base>_critical` 另需基底在根目錄 `defaults:` 有值或由內建層給值（registry 的基底一律算有值，包括 off；exporter 只為這種基底送 critical 列；`optional_overrides:` 宣告、根目錄寫成 null、或租戶自己寫了基底都不算），否則也在這裡報（根目錄 `defaults:` 給了同一個 `_critical` 鍵也一樣：那只是 critical 預設值，同樣需要基底有值），修法是在根目錄 `defaults:` 給基底一個值（[#3378](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3378)；之前這類值被寫進租戶設定後不送也不報）。tenant 欄為該租戶，Field 為 key。`served-values` 同時把它列進 `unserved`。不報的有三類：保留鍵（例如 `_metadata`、`_profile`、`_state_*`）與 exporter 本來就不產生閾值列的鍵（`_silent_*`、`_state_*`、`_severity_dedup`、`_routing*`）——這兩類宣告到根目錄不是修法（`_` 鍵在任何一層都不產生閾值列），改由下方的 `subtree_default_reserved_key` 報（[#2388](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2388)）；以及子目錄在每個時段都把它關掉（值為 `disable` 等）的 key，關掉的 key 不報。exporter 的 ERROR 與 `da_config_subtree_undeliverable_tenants` 讀的是同一份判定，這三類都不計入；最後一類 exporter 改印一行 WARN，提醒 key 可能拼錯（[#3379](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3379)）。`_` 開頭的鍵都不是閾值，exporter 在任何一層都不為它產生閾值列（登錄表沒有的，例如 `_myth`，也一樣），所以都不在這裡報，改由 `subtree_default_reserved_key` 報（[#3045](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3045)；之前登錄表沒有的 `_` 鍵會被當成閾值送出，在這裡報）。結束碼 1，不需 `--warn-as-error` |
| `root_default_refused` | error | 根目錄 `_defaults.yaml` 的 `defaults:` 有閾值的值 exporter 讀不了（[#3140](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3140)、[#3250](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3250)）：以原文經 `parseThresholdNumber` 讀，與租戶值同一種讀法——`NaN`、`-Inf`（非有限數）、`.nan`、`abc`、`false`、`off`、`0x10`、`1e999`、`70:critical`（根目錄的預設值不帶 `:severity`）等。exporter 不為它送預設列，這個 key 比照 `optional_overrides:` 的宣告 key：租戶自己寫的值（含 `<key>_critical`）照送，沒寫的租戶沒有 series。平台預設啟用的 key（threshold registry 標 `arming: default`）例外：落到讀取端內建的平台值，每個租戶照送（[ADR-201](adr/201-conf-d-defaults-are-inherited-level-by-level.md) §11），訊息寫出這個值。判定是 exporter 解碼本身（`pkg/config` 的 `RootDefaultRefusals`），訊息帶寫下的原文；`_` 開頭的 key 不報。tenant 欄空白，Field 為 `<檔名>:defaults.<key>`；沒有租戶的樹也會報。⚠️ **行為變更**：#3250 前名為 `root_default_non_finite`、只報 `.nan`／`.inf`；其他讀不了的純量當時讓整份檔被丟（exit 3），現在 exit 1；`0x10` 這類先前照 yaml.v3 讀法送出的值，exit 0 → 1。`disable` 只對讀取端內建層裡的 key（平台預設啟用的，以及平台不給值的 `arming: operator`；退役鍵名同樣算）是合法的根層寫法（整棵樹退出，[ADR-201](adr/201-conf-d-defaults-are-inherited-level-by-level.md) §11），其他 key 寫 `disable` 照樣報這一項；根層不收 `false`、`off`、`disabled` 這些別名，訊息會指出要寫 `disable`。修法：寫有限數；平台預設啟用的 key 要沿用平台值就刪掉這一行、要整棵樹關掉就改寫成 `disable`，其他 key 可改列進 `optional_overrides:`（平台預設啟用的 key 列進去關不掉告警，見 `root_optional_builtin`） |
| `root_defaults_reserved_key` | error | 根目錄 `_defaults.yaml` 的 `defaults:` 有登錄表上的 `_` key（例如 `_silent_mode`、`_severity_dedup`、`_state_*`、`_profile`；`_metadata` 不在此列，路由鍵——`_routing` 與 `_routing_` 開頭的——也不在此列，由 `routing_in_unread_location` 報；`_routingfoo` 這類 `_routing` 前綴下、卻不是路由鍵的照報）（[#3250](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3250)）。exporter 只從根目錄 `defaults:` 讀閾值，這個值不傳給任何租戶，`/effective` 卻顯示為繼承值（`not_served` 標 `root_defaults_reserved`）；租戶自己寫了同值時也不報 `redundant_override`（刪掉租戶那一行會改變 `/metrics`）。修法依該鍵的讀取端而定，訊息照登錄表寫出（與 `subtree_default_reserved_key` 同一句）：多數寫在租戶自己的條目；`_state_<filter>` 也可改設根目錄的 `state_filters.<filter>.default_state`；只在頂層被讀的（例如 `_policies`）移到檔案頂層。**行為變更**：#3250 之前，值不是數字時整份檔被丟（exit 3），是數字時不報；現在兩者都報這一項（error，exit 1） |
| `root_dimensions_critical_base` | error | 根目錄 `_defaults.yaml` 的 `dimensions:` 把 `<key>_critical`（新舊拼法皆然）當成 base 宣告（[#3556](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3556)）。`<key>_critical` 是 `<key>` 的 critical 層的名字，不是 base，所以這個宣告不宣告任何東西：`<key>_critical{…}` 一律不送，判決讀成 `unread`（原因依來源是 `no_row` 或 `undeliverable`；值寫 `disable` 的報 `disable_noop`；Policy-as-Code 規則指名的讀成 `read`，由 `policy_engine` 讀）。每個維度的 critical 閾值寫成 `<key>{label="v"}: "N:critical"`，label 宣告在 `<key>` 底下。field 是 `<檔案>:dimensions.<base>`；exporter 載入時也記一筆 WARN。**行為變更**：之前宣告了這種 base 時，`<key>_critical{…}` 會被送成另一個 metric（`metric="<key 去掉 component>_critical"`、severity=warning），規則包沒有人讀，key verdict 卻判 `read`；現在不送，且 da-guard 結束碼 1 |
| `root_optional_builtin` | error | 根目錄 `_defaults.yaml` 的 `optional_overrides:` 列了平台預設啟用的閾值（threshold registry 標 `arming: default`），`defaults:` 卻沒給它數字（沒寫或寫 `null`）（[#3832](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3832)）。這個鍵由讀取端內建平台值，每個租戶照樣拿到，列名關不掉這條告警（[ADR-201](adr/201-conf-d-defaults-are-inherited-level-by-level.md) §11）。要整棵樹關掉，在根層 `defaults:` 寫 `<key>: disable`（只關一部分，寫在子目錄 `_defaults.yaml` 或租戶檔）；要用自己的數字，在 `defaults:` 給值；然後刪掉這一項。Field 為 `<檔>:optional_overrides.<key>`。 |
| `root_disable_family_value` | error | 根目錄 `_defaults.yaml` 的 `defaults:` 把讀取端內建層裡的 key 寫成 `disable`，又給同一族的 `<key>_critical` 或維度鍵 `<key>{…}` 值（[#3832](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3832)）。根層的 `<key>{…}` 與 `<key>_critical`（critical 預設值，[#4173](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4173)）都跟著 base 一起關，送不到沒自己給 base 值的租戶。兩種都與 `disable` 矛盾（[ADR-201](adr/201-conf-d-defaults-are-inherited-level-by-level.md) §11）。修法：刪掉其中一行——要這一族就刪 `disable`，要關就刪同族的值。Field 為 `<檔>:defaults.<同族鍵>`。 |
| `root_default_null_undeclared` | warn | 租戶這一側（租戶檔、根目錄平台檔的 `tenants:` 或 profile）設了某個閾值 key，而根目錄 `_defaults.yaml` 把它（任一拼法）寫成 null（`k:`、`~`、`null`）。null 等於沒寫（[#2518](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2518)），根目錄因此沒有宣告這個 key，exporter 不為它產生任何 series，該告警永遠不會觸發——升級前 null 被解成門檻 0，租戶自己的值照常送出，所以這是升級後行為改變的地方。判定直接取 exporter 自己載入這棵樹的結果，只報 `--scope` 內的租戶；`served-values` 同時把它列進 `unserved`。修法：在根目錄 `_defaults.yaml` 給它一個數字，或列進 `optional_overrides:`（只宣告、不給平台值；null 那一行留著或刪掉都可以）。`_` 開頭的 key 都不是閾值，在任何一層都不產生閾值列，給數字也不是修法，所以不報（[#3045](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3045)）。租戶這一側設的 `<key>_critical`，若根目錄把 `<key>`（任一拼法）寫成 null，也報在這裡：critical row 只在根目錄 `defaults:` 有 `<key>` 時才送；修法只有在根目錄給 `<key>` 一個數字（這也會對沒自訂值的租戶送出 `<key>` 的 warning 門檻），列進 `optional_overrides:` 不會送出 critical row。根目錄從來沒寫過 `<key>` 的 `<key>_critical` 不是 null 造成的，不在這裡報。子目錄 `_defaults.yaml` 給的值由 `subtree_default_undeliverable` 報，不重複報在這裡；租戶把它設為 `disable` 等關掉的值不報 |
| `schedule_null_value` | error | 某個閾值寫成**帶時段覆寫的排程**，而排程裡有 null：某個時段是 null、時段的 `window:` 或 `value:` 是 null，或 `default:` 是 null 而旁邊有時段（[#2708](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2708)）。這種寫法沒有定義的意義，驗證期拒收。檢查的位置：租戶檔與根目錄平台檔中 `--scope` 內租戶的 `tenants:` 條目、各層選用的 `_defaults.yaml` 的 defaults 區塊、根目錄平台檔的 `profiles:`；exporter 丟掉的檔不報（仍只以 exit 3 點名）。Field 為 `<檔案>:<區塊>.[<租戶或 profile>.]<key>`，`tenants:` 條目的 tenant 欄為該租戶。修法：給 default 與每個時段一個值；想讓這一層不給值，就刪掉該 key 或寫成 `null` |
| `value_not_served` | error | 租戶的有效設定顯示的某個閾值值，`/metrics` 沒有照寫送出（[#2065](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2065)）。判定是該租戶的 `not_served`（與 `da-guard effective` 同一個函式），只取五種 reason，訊息以 reason 開頭、接著寫檔案、後果與修法：`value_unparsed`（值不是 exporter 讀得懂的有限數——`NaN`、`Inf`、`-Inf` 也算讀不懂（[#3140](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3140)）；閾值列上的 `disable:critical` 也是，訊息指名 `disable` 與 `<key>_critical: disable` 兩種寫法（[#3141](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3141)）——或 severity 後綴不是 `warning`／`critical`（不分大小寫，例如 `70:high`、`70:`，[#3071](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3071)），改送平台預設值）、`value_unparsed_dropped`（`_critical`、維度或 `optional_overrides:` 宣告的 key 的值讀不懂，沒有預設值可退，該告警永遠不會觸發）、`window_invalid`（排程覆寫的 `window:` 不被接受——不是 UTC `HH:MM-HH:MM`、缺 `window:`、或起訖相同——該時段永遠不生效）、`value_rejected`（子目錄 `_defaults.yaml` 的值不是閾值形狀，租戶沿用較淺層的值）、`spelling_duplicate`（勝出那一層的同一個 mapping 把該閾值寫成兩種拼法；[#2031](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2031)）。每個（租戶, key）一筆，Field 為 key；只看閾值 key（不以 `_` 開頭），其他 reason 與子目錄的保留鍵由各自的 finding 報。⚠️ **行為變更**：先前通過（exit 0）的樹若有這類值，現在 exit 1；[#3071](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3071) 起，寫了 `70:high`、`70:` 這類 severity 後綴的樹也是（先前 exit 0，exporter 照寫送出沒有規則選的 severity，告警被靜默）；[#3140](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3140) 起，租戶這一側或子目錄 `_defaults.yaml` 寫了 `"NaN"`、`"-Inf"` 這類非有限數的樹也是（先前 exit 0，exporter 照寫送出，告警永不觸發或永遠觸發）；[#3209](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3209) 起，`_custom_alerts` 某條目的 `threshold:` 被 exporter 拒收（`abc`、`NaN`、`70:high` 等，該條目不送 series）也是同一個 finding，Field 為 `_custom_alerts[<index>]`、訊息以 `value_unparsed_dropped` 開頭並寫出條目名稱、值與 exporter 的拒收原因（先前 exit 0，只有 served-values 標 `rejected`）。修法：照訊息改寫該值或時段 |
| `custom_alert_duplicate_series` | error | 租戶 `_custom_alerts` 的某一項與清單中較前面的一項同形狀、同 severity（不論名稱與 mode 是否相同；兩個同形的 `slo_burn_rate` 也算，兩者共用一列 `user_slo_objective{tenant, recipe_id}`）。同名同形會讓整個 `/metrics` 回 500（[#2031](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2031)）；名稱或 mode 不同，則該形狀的共用規則評估失敗，**所有租戶**在這個形狀、這個 severity 的告警都不觸發（[#3112](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3112)）。exporter 保留第一項、丟棄這一項並計入 `da_custom_alert_parse_errors`。判定取 exporter 自己載入這棵樹的結果：tenant-api preflight 較嚴的「同名」規則不在此報。Field 為 `_custom_alerts[i]`。⚠️ **行為變更**：這類樹由 exit 0 改為 exit 1。修法：刪掉其中一項 |
| `custom_alert_rejected` | error | exporter 因 `threshold:` 以外的欄位拒收租戶 `_custom_alerts` 的某一項（`window:` 不是正的 Prometheus duration、`for:` 不在列舉值內、`quantile:` 或 `objective:` 超出範圍、recipe 契約沒有的 recipe 或欄位、該寫單一值的欄位寫成清單、缺 `name` 等；`threshold:` 本身被拒是 `value_not_served`）：這一項不送任何 series，告警永遠不會觸發，並計入 `da_custom_alert_parse_errors`。關掉（`threshold: disable` 等）、只有閾值還有問題的條目不報（exporter 認可的停用）；欄位不認得或 `window:` 無效的條目，關掉也照報。判定是 exporter 自己的（`config.CustomAlertEntries`），哪一筆報哪個 kind 由 `guard.CustomAlertFindingKind` 決定，`da-guard served-values` 逐筆印在 `custom_alerts[].finding`。Field 為 `_custom_alerts[i]`。逐筆判定：一筆寫錯，同租戶的其他筆照常送出。`_custom_alerts` 不是清單時才整段不讀，報一筆，Field 為 `_custom_alerts`。⚠️ **行為變更（[#3235](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3235)）**：這類樹由 exit 0 改為 exit 1；`da-guard write` 讓這類 finding 變多的呼叫會被拒（worsened）。`_custom_alerts[i]` 的 finding 以「同一租戶、同一 kind 的第幾筆」比對，不以索引：只是刪掉前面一筆而讓既有的壞條目換了索引，不算變壞（先前 #3209 的 `value_not_served` 與重複項會誤判，同此修正）。修法：照原因改欄位，或刪掉該項 |
| `custom_alert_over_cap` | error | 租戶自己的 `_custom_alerts`（租戶檔，或根平台檔 `tenants:` 裡該租戶的條目）要 exporter 送出的列數超過每租戶上限 20（[#3042](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3042)）。計數與 exporter 送出的相同、在每租戶指標上限截斷之前數：停用的 recipe 不送、不計，`slo_burn_rate` 計 2，被當成重複丟掉的不計（tenant-api 寫入檢查則直接拒收重複）；profile 給的清單是選用它的租戶共用的形狀，不計。`validate-config` 在 `guard_errors` 列報它。Field 為 `_custom_alerts`。修法：刪掉 recipe，或把多個租戶共用的移到 profile |
| `metrics_not_gatherable` | error | exporter 的 `/metrics` 對這棵樹無法 `Gather`：兩個 key 送出同一條 series（例如 `X: "70:critical"` 與 `X_critical`、regex label `q=~` 與 exact label `q_re=`），整個 scrape 對所有租戶回 500（[#2031](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2031)）。以 production collector 對一天中每個排程時段各 `Gather` 一次，訊息盡量點名租戶與 key。範圍是整棵樹，不受 `--scope` 限制；tenant 欄空白。⚠️ **行為變更**：這類樹由 exit 0 改為 exit 1。修法：只保留其中一個 key |

**子目錄 defaults 中的保留鍵（[#2388](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2388)）**

| Finding kind | 嚴重度 | 觸發 |
|---|---|---|
| `subtree_default_reserved_key` | error | 租戶的 defaults 鏈中，某個子目錄 `_defaults.yaml`（不含根目錄那份）的 defaults 寫了保留鍵（例如 `_state_*`、`_silent_mode`、`_severity_dedup`、`_metadata`、`_profile`）或 exporter 本來就不產生閾值列的鍵（`_silent_*`、登錄表沒有的 `_` key 等，後者見 [#3045](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3045)）。子目錄 defaults 不帶這些鍵：exporter 不論值為何都不套用。寫了非 null 的值才報（null 等於這一層沒寫，不報），不論租戶這一側寫了什麼；`/effective`、`not_served` 與送出的值依租戶這一側寫了什麼而定，見 [繼承與合併規格 §4 的表](design/conf-d-inheritance.md#4-閾值寫-null-等於這一層沒寫)（[#3341](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3341)）。訊息列出寫了該鍵的每個子目錄檔，以及能寫成一行 YAML 的值（例如 `` `a/_defaults.yaml`: `_silent_mode: disable` ``；寫不成一行的只列檔）。修法依鍵而定，訊息會給出對應的一種：受承認的保留鍵（包括根目錄已宣告其 filter 的 `_state_<filter>`）——從列出的每個子目錄檔刪掉，exporter 送出的值不變；要讓某個值生效，把它寫進各租戶自己的 `tenants:` 條目（`_state_<filter>` 也可改根目錄的 `state_filters.<filter>.default_state`，⚠️ 這會影響樹中所有租戶）；`_custom_alerts` 另有一句訊息：沒有讀取端從 `_defaults.yaml` 讀它，請寫在各租戶條目、根目錄平台檔的 `tenants:` 或租戶選用的 profile；`_state_<filter>` 而該 filter 未宣告——任何位置都沒有讀取者（租戶條目也一樣），請在根目錄 `state_filters:` 宣告它（同樣影響整棵樹），否則從該檔刪掉；不是受承認的鍵（例如 `_silent_x`：exporter 不產生閾值列、也不是保留鍵；或 `_routingProfile`、`_routings`：只是開頭符合保留前綴，沒有任何讀取者以這個名字查它）——exporter 不會讀它，訊息不稱保留鍵，請從該檔刪掉；filter 名稱為空字串時，訊息寫成 `""`（例如 `state_filters."".default_state`）。`defaults:` 沒有值或沒有這個鍵時合併讀整份文件，頂層的這些鍵同樣報，`_custom_alerts` 也一樣：寫在頂層或 `defaults:` 內，exporter 都不送出、自訂告警編譯器也不為它產生規則（見 [ADR-105 §3](adr/105-custom-alert-engine.md)）。routing 鍵（`_routing` 與 `_routing_*`，與 route generator 用同一個判斷）不在此列，由 route generator 判（`routing_in_unread_location` 等；da-guard 只列為未判定證據）；`_routingProfile` 這類以 `_routing` 開頭但不是 routing 鍵的鍵照報，並歸入上述「不是受承認的鍵，請刪除」。判定讀 exporter 自己載入這棵樹時用的 defaults 鏈，只報 `--scope` 內的租戶；根目錄 `_defaults.yaml` 不在範圍內。tenant 欄為該租戶，Field 為 key。租戶條目寫了與這類子目錄鍵相同的值時不報 `redundant_override`——子目錄那份值不套用，租戶自己的鍵才是生效的那一份。⚠️ **行為變更（[#3341](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3341)）**：先前為 warn（結束碼 0，`--warn-as-error` 才是 1），exporter 也還套用 `disable` 與數值；現在為 error，有這類鍵的樹結束碼 `0` → `1`，先前生效的 `disable` 也不再生效 |

**`served-values`**

| Flag | 預設 | 說明 |
|---|---|---|
| `--config-dir <path>` | （必填） | conf.d/ 根目錄 |
| `--at <RFC3339>` | 現在 | 在這個時間點解析（排程視窗、`expires`、靜默 / 維護期限都以它為準） |
| `--schedules` | 關 | 另外輸出每個租戶的 `schedules`（逐時段閾值，見下）；一天中有幾段排程變化就多解析幾次整棵樹，沒給時不計算 |
| `--schedules-only` | 關 | 只輸出每個租戶的 `schedules`，不輸出 `values` 這類只在 `--at` 那一刻讀的租戶欄位（文件頂層的 `at` 照舊）：每個租戶的條目只有 `{"schedules", "unserved_thresholds"}`，`--at` 落在 `Gather` 會失敗的時段也不 exit 2，該段照樣是帶 `error` 的 segment——所以 `--at`（預設現在）是一天中的幾點不會改變結果；`--at` 只決定 `expires:` 是否已過期，到期時刻落在兩個 `--at` 之間時結果才不同（[#3877](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3877)）。`unserved_thresholds`（[#4073](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4073)）是一般模式的 `unserved` 在一天中每一刻都會列的門檻鍵（不以 `_` 開頭）：租戶合併設定裡寫的或繼承的鍵、根 `defaults:` 的維度預設、build 送不出的鍵，key 與值同 `unserved`，判準是 `schedules` 裡沒有任何一段有值（`expires:` 同樣依 `--at` 判）。`ungathered` 非空時每個租戶都是 `null`：那段沒有任何東西被送出，某個鍵本來會不會送出無從得知（只在那段送出的鍵連 `schedules` 都沒有）。`_` 鍵不在其中，看一般模式的 `keys` 或 `--config-facts`。給只判整天、不讀單一時刻的讀取端用（`validate-config` 的 `tier_inversion`）。不能與 `--schedules`（兩種文件形狀不同）或 `--disable-effects`（沒有 `keys` 可填）併用，一律 exit 2 |
| `--config-facts` | 關 | 每個租戶只輸出 exporter 不在任何時刻讀的欄位：`custom_alerts`、`custom_alerts_error`、`custom_alerts_finding`（同一般模式）、`metadata`（exporter resolver 讀到的 `_metadata`，即一般模式的 `values._metadata`）、`expected_exporters`（exporter 讀到的 `_expected_exporters`：租戶宣告的條目，照寫的樣子——種類，或逐叢集的 `種類@叢集`——即一般模式的 `values._expected_exporters`，仍是字串的列表；沒宣告或值讀不懂時是 `[]`，[#4097](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4097)）、`routing`（同一般模式的 `routing`，resolver 不吃時刻；沒有可用的 `_routing` 時不輸出，[#4109](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4109)）與 `severity_dedup`（`enable`／`disable`，`ResolveSeverityDedupLogf` 的判讀，即一般模式的 `values._severity_dedup`；讀不懂的值照 exporter 當 enable）。文件另帶 `severity_dedup_problems`（載入報告的 `ValueProblems` 中 `_severity_dedup` 那幾筆，在寫出它的檔與層判：`{file, layer, owner, problem, value}`，`layer` 為 `tenant`／`platform_tenants`／`profile`）與 `severity_dedup_schedules`（`tenants:` 裡寫成時間窗或 `expires:` 的條目 `{file, section, owner}`；profile 的不列，因為 exporter 不套用 profile 的這個鍵），是整棵樹的判定，`--tenant` 不縮小它們；路由產生器每次載入只讀這一次，靜態 severity-dedup inhibit rule 與 custom-alert 送達檢查共用（[#3621](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3621)、[#4535](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4535)）。什麼都不 resolve、不 `Gather`，所以執行時刻、一天中 `/metrics` 收集不了的時段都不改變結果，成本只有一次載入。`custom_alerts[].status` 是 exporter 走訪該條的判定：`/metrics` 收不收集得了、每次 scrape 的 `max_metrics_per_tenant` 截斷都不在其中。給結論不得隨執行時刻改變、又不需要值的讀取端用（[#3918](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3918)）；文件不帶頂層 `at`。不能與 `--at`、`--schedules`、`--schedules-only`、`--disable-effects` 併用（它們在這裡沒有東西可讀），一律 exit 2 |
| `--disable-effects` | 關 | 另外為 `keys` 裡一天中任何時段讀到 `disable` 的 key 輸出 `disable`（`noop`／`effective`，見下），並為被某個 base 的 `disable` 在某個時段連帶關掉的同族鍵輸出 `switched_off_with`（那個 base，[#3046](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3046)）；重算的輪數是單一租戶最多幾個 `disable`，沒給時不計算 |
| `--tenant <id>` | （全部租戶） | 只算這個租戶，可重複；整棵樹照常讀，平台檔、`parse_failed`／`unreadable`／`skipped`、同一租戶重複宣告的拒收都與全樹相同。每個要求的租戶，其條目與全樹輸出中的那一條相同；文件另帶 `tenants_requested`（排序、去重）與 `tenants_absent`（樹裡沒有的，例如被刪、寫在 exporter 不讀的位置；沒有時為 `[]`），不因此回 2。`/metrics` 能不能 `Gather` 只就要求的租戶判：每條 series 都帶 tenant label，其他租戶造成的整份 500 與它在 `--schedules` 的錯誤時段在這裡看不到——判一筆寫入時，要列出被寫的檔在寫入前後宣告的每個租戶（[ADR-205](adr/205-keys-no-reader-reads-are-judged-by-measurement.md) §5） |

值由 exporter 自己的載入與解析算出，這個子命令不另做判斷。輸出 JSON：`schema`（目前為 `da-guard.served-values/v7`；Python 讀取端遇到其他值即拒收：較舊的版本與沒有這個欄位都當成比工具舊的 da-guard、要求升級，認不得的值（可能比工具新）只說 schema 不合、不說較舊，結束碼都是 2，[ADR-204](adr/204-config-diff-compares-rendered-output.md)）、`parse_failed`（exporter 載入時整份跳過的檔，沒有時為 `[]`）、`skipped`（exporter 讀了但不當租戶的檔：檔名不以 `_` 開頭、沒有 `tenants:` 或其為空；每筆是 `file` 與 `reason`，沒有時為 `[]`）、`unreadable`（exporter 載入時 stat 或讀取失敗而跳過的檔，例如權限不足、懸空 symlink，以及無法列出內容的子目錄（其下全部略過）；每筆是 `file` 與 `reason`，`reason` 只會是 `stat_error`、`read_error`、`walk_error`（此時 `file` 是該目錄）或 `special_file`（不是一般檔：FIFO、socket、裝置檔，或指向它們的 symlink；不開不讀，#2939）；指向目錄的 symlink 不列入；沒有時為 `[]`）與 `tenants`；每個租戶有 `values`（`/metrics` 會發列的閾值 key 取 canonical 名與值，加上 reserved key 在 `--at` 當下由 exporter resolver 讀出的值）、`severities`（每個閾值 key 的 severity label）、`unserved`（租戶合併後設定中沒出現在 `values` 的 key，含被停用者；另含根目錄 `defaults:` 裡租戶自己沒寫、卻不給它任何列的 key——維度 key 與登錄表沒有的 `_` key（[#3045](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3045)），值為根目錄的值；另含租戶從子目錄 `_defaults.yaml` 繼承、exporter 送不出去的閾值 key（根目錄 `_defaults.yaml` 與 `optional_overrides:` 都沒宣告它；不含保留鍵、exporter 本來就不產生閾值列的鍵與被關掉的 key），與 da-guard 的 `subtree_default_undeliverable` 同一份——這類 key 的值是最深一層「寫成閾值形狀」的那個值（更深一層若寫成非閾值形狀，例如 YAML 布林，就略過它），且為 exporter 解析後的正規化寫法（例如 `1e6` 變成 `"1e+06"`），[#1976](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1976)）、`dropped`（exporter 建不出 series、`/metrics` 丟掉該列的 key，值為每個被丟列的原因）與 `state_filters`（`--at` 當下對這個租戶開啟的每個 state filter → `{"severity": …}`，即 `/metrics` 上 `user_state_filter` 那一列的 severity label；關掉的 filter 沒有條目，沒有時為 `{}`。`values` 裡的 `_state_<filter>` 仍是 true／false，[ADR-204](adr/204-config-diff-compares-rendered-output.md)）與 `time_boxes`（exporter 會套用的運作模式時效：`_silent_mode` 每個被靜默的 severity 一筆、結構化的 `_state_maintenance` 一筆（maintenance filter 有宣告時；沒宣告時維護本身不生效），各為 `{"target"（只有 `_silent_mode` 有）, "expires", "expired"}`，`expires` 為 exporter 解析後的 RFC3339（保留秒以下），`expired` 為它在 `--at` 的判定；沒有時效或 exporter 不套用的為無條目，沒有時為 `{}`。`values` 只說模式在 `--at` 是否生效，延長或改成無期限只會反映在這裡）、`custom_alert_rows`（租戶的 `_custom_alerts` 要 `/metrics` 送出的列數，在每租戶指標上限 `max_metrics_per_tenant` 截斷之前數：停用的不計、`slo_burn_rate` 計 2、被當成重複丟掉的不計；`values` 裡的 `_custom_alerts` 是截斷後留下的。每租戶自訂告警上限判的就是它，[#3042](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3042)；沒有時為 `0`），`custom_alerts`（租戶 `_custom_alerts` 的每一條，依宣告順序，為 exporter resolver 的判定：`index`、`spec`（解碼後的那一條）、`status`（`served` 送出；`disabled` 關掉、給了值就會送出，否則為 `rejected`；`rejected` 拒收；`duplicate` 前面某條已送出同形狀同 severity 的列而丟掉）、`reason`（`rejected` 與 `duplicate` 的原因）、`recipe_id` 與 `severities`（`served` 與 `disabled` 才有：送出、或重新打開後會送出的列）。不受每租戶指標上限截斷。自訂告警編譯器就照它編譯，[#3042](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3042)；沒有時、以及清單解碼失敗時為 `[]`；`rejected` 的條目若是因 `threshold:` 被拒收——讀不懂或不是有限數，與閾值列同一個判定——另帶 `refused`（`non_finite`／`unparsed`，[#3209](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3209)）；`finding`：da-guard 對這一筆報的 finding kind——`value_not_served`、`custom_alert_duplicate_series` 或 `custom_alert_rejected`，送出、停用、關掉的為 `null`，欄位一定在（Go 的 `guard.CustomAlertFindingKind`，[#3234](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3234)、[#3235](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3235)））、`custom_alerts_error`（`_custom_alerts` 解碼失敗的原因，exporter 整份不送；解碼成功時沒有這個欄位）、`custom_alerts_finding`（解碼失敗時 da-guard 報的 finding kind，`custom_alert_rejected`；解碼成功時為 `null`，欄位一定在；[#3235](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3235)），以及 `routing`、`keys` 與 `key_checks`。`key_checks`（[ADR-205](adr/205-keys-no-reader-reads-are-judged-by-measurement.md) §11）是 exporter 對這個租戶 key 的兩項檢查，每項一筆記錄 `{kind, key, head, replacement_head, reason}`，依 key、kind 排序，沒有時為 `[]`，欄位一定在（[#3703](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3703)）：`kind` 是封閉集合——`version_label_regex`／`version_label_empty`／`version_label_default`／`version_label_charset`（維度 key 的 `version` label 不合 exporter 的檢查）與 `renamed`／`renamed_shadowed`／`renamed_critical_dimensional`／`renamed_over_refused`（用了舊拼法的 key，#1231；最後一種是新拼法寫了這一層不採用的值，所以改送旁邊舊拼法的值，#4253）；`key` 是設定裡寫的整個 key、`head` 是它的指標名（`{` 之前），只有這兩欄帶作者寫的字；`replacement_head` 是改名類的新指標名（其餘為 `null`）；`reason` 是該 kind 的固定說明句。`generate-routes --validate`（即 validate-config 的 `routes` 列）由這些欄位組句印出，不自己判。舊版 da-guard 把它寫成 `{version_labels, renames}` 句子，那是 `v1` 文件，由 `schema` 判定為比工具舊、要求升級；之後版本的文件裡出現這個形狀是壞掉的輸出。`routing` 是 exporter 模組的路由 resolver 讀到的 `_routing`（`receiver_type`、`receiver`、`group_by`、`group_wait`、`group_interval`、`repeat_interval`）；collector 不讀 `_routing`（讀它的是路由產生器），所以它不在 `values` 裡；resolver 不收的 `_routing` 以原文留在 `unserved`，此時沒有 `routing`。`keys`（[ADR-205](adr/205-keys-no-reader-reads-are-judged-by-measurement.md) §5）列出租戶合併後設定與 `unserved` 裡的每個 key（拼法同該處），另加租戶沒寫、exporter 拒收根 `defaults:` 值的閾值 key（canonical 拼法，`reason` 為下方的 `root_default_refused`）：`exporter`（exporter 是否讀它：閾值 key 與 `_custom_alerts` 看有沒有 `/metrics` 列——收下或被丟掉都算；登錄表沒有的 `_` key 一律為 false，exporter 在任何一層都不讀它（[#3045](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3045)）；其他登錄表有的 `_` key 依登錄表的宣告，值 resolver 收不收都算讀了，但 root 沒宣告該 filter 的 `_state_<filter>` 為 false）、`reason`（exporter 不讀時的原因，只會是 `disabled`（`--at` 當下的值關掉了它；有沒有因此少送什麼，要加 `--disable-effects` 才判）、`no_row`（resolver 沒為這個閾值 key 或 `_custom_alerts` 產生任何列：拼錯與平台沒宣告的 key 同一個原因）、`value_non_finite`／`value_unparsed`（resolver 讀到這個 key 在 `--at` 的值但拒收——NaN、±Inf，或讀不懂的值——所以不送列；這不是停用，為它寫的告警永遠不會響；[#3140](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3140)）、`root_default_refused`（租戶沒寫這個 key，而 exporter 拒收根 `_defaults.yaml` 的 `defaults:` 給它的值，所以沒有預設列；`refused` 說為什麼，與租戶值同一份詞彙：`non_finite` 或 `unparsed`，[#3250](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3250)）、`undeliverable`（同上方子目錄送不出去的 key）、`shadowed`（同一租戶也寫了 canonical 拼法的退役拼法）、`not_exporter_key`（登錄表有、但 exporter 不讀的 `_` key）、`state_filter_undeclared`、`dimension_undeclared`（平台有宣告的 base 的帶標籤 key，但選擇器裡有標籤沒在根 `_defaults.yaml` 的 `dimensions:` 為該 base 宣告：在那裡宣告（`=~` 比對的標籤要宣告成 `<label>_re`），或改正 key 裡拼錯的標籤；宣告後仍可能因別的原因沒有列（base 被 `disable`、值讀不懂），要再跑一次；base 本身拼錯或是 `_critical` 層仍是 `no_row`）、`unregistered`（登錄表沒有的 `_` key：exporter 在任何一層都不讀，根目錄 `defaults:` 宣告了也一樣；寫成 `disable` 也不關掉任何東西）、`retired`（已退役的 key，`hint` 寫明改用什麼）、`base_disabled`（`<key>_critical` 或維度鍵 `<key>{…}`，含根目錄 `defaults:` 給的維度預設值：租戶在 `--at` 那一刻把 base `<key>` 停用，它跟著不送，[#3046](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3046)））、`registered`（只有 `_` 開頭的 key 有：登錄表是否列出它或它的前綴）與 `declared`（登錄表宣告的其他讀取端 → 在哪些層讀；要配合 `da-guard effective` 的 `key_sources` 判斷實際那一層）。這只是事實，不是判決：產生器負責的 key 由產生器自己判。沒有時為 `{}`。加 `--disable-effects` 時，一天中任何時段讀到 `disable` 的 key（登錄表有的 `_` key 除外，它們由各自的讀取端判）另有 `disable`：把該 `disable` 拿掉（只在它讀到 `disable` 的時段）、經同一組 collector 在租戶自己的每個排程切點重算一次，`user_threshold` 列完全不變為 `noop`，有變為 `effective`。base 的 `disable` 連帶關掉同一族（`<key>_critical`、`<key>{…}`），所以它關掉的時段裡同族不會有列；萬一有，da-guard 以內部錯誤結束（結束碼 2），不當成判定（[#3046](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3046)）；某個時段兩邊都整份 Gather 失敗（`/metrics` 回 500）時，該時段不算證據，由其他時段決定。重算的輪數是「單一租戶最多幾個 `disable`」，與租戶數無關（每輪只建入該輪的租戶）；`disable` 從合併後設定拿掉，所以下層也寫了 `disable` 時，比較的是平台預設值。哪些列會被收下，是把 exporter `/metrics` 的同一組 collector 放進私有 registry 跑一次 `Gather` 決定的。閾值 key 寫成排程時另有 `dead_entries`（[#3502](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3502)）：排程裡一天中沒有任何一分鐘會送出的條目，格式同 `da-guard effective` 的 `dead_entries`；沒有時不帶這欄。閾值 key 另有 `refused`（[#3140](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3140)）：resolver 拒收它在 `--at` 的值時寫 `non_finite`（NaN、±Inf）或 `unparsed`（其他讀不懂的值），不論接著送的是平台預設值（base key，`exporter` 為 true）還是不送（`reason` 為 `value_non_finite`／`value_unparsed`）；只在 resolver 自己記下拒收時才寫，所以平台沒宣告的 key 寫什麼都還是 `no_row`。加 `--schedules` 時，值為 null 的時段另帶 `reason`：`disabled`（那段時間寫了 `disable`）、`value_non_finite` 或 `value_unparsed`（那段時間的值被拒收）、`base_disabled`（那段時間 base 被停用，同族跟著不送，[#3046](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3046)），沒有東西可送時不帶。讀取端據此分辨「使用者停用」與「值被拒、告警消失」，不必自己重讀值。Exit code：0 成功；2 caller error、exporter 拒收整棵樹（例如同一租戶跨檔重複宣告、樹中根本沒有任何設定檔、`--config-dir` 不存在），或 `Gather` 失敗（例如兩個 key 產生同一條 series；exporter 的 `/metrics` 此時整份回 500），stderr 帶出原因並盡量點名 key；3 有檔被整份跳過或讀不到，JSON 照樣輸出並在 `parse_failed`／`unreadable` 點名——所有設定檔都讀不到（含 `_defaults.yaml`，若存在）、或 `--config-dir` 本身讀不到（`unreadable` 以 `.` 列出：無法列出內容為 `walk_error`、無法 stat 為 `stat_error`）時也是 3，`tenants` 為空，不再回 2（[#2627](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2627)）。輸出中任何字串不是合法 UTF-8 時也 exit 2（JSON 裝不下），即使 exporter 對這種 key 只是丟掉該列、`/metrics` 仍回 200。exit 2 以 production `/metrics` 同一組 collector 的 `Gather` 為準。判定以 UTF-8 協商的 scrape（Prometheus 3 預設）為準；若以 legacy 或 underscores escaping 抓取，`{a-b}` 與 `{a.b}` 這類 label 可能在文字輸出上重名。`dropped` 的 key 用 canonical 拼法，`unserved` 的 key 用原文拼法。維度 key 的 `{…}` 段在 `values`、`severities`、`unserved`、`dropped`、`schedules` 一律寫成提供該值那一層的原文，與 `da-guard effective` 相同，讀取端可以直接以 key 對照兩份輸出（[#2031](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2031)）。另有頂層 `unread_keys`（[#2296](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2296)）：exporter 載入時沒有讀的 key，每筆是 `file`、`key` 與 `reason`；目前只有一種 `reason`：`root_defaults_unwrapped`——根目錄 `_defaults.yaml` 沒有 `defaults:` mapping 時，它頂層被 da-guard 同名 finding 點名的那些 key（與該 finding 用同一個判定；`/effective` 會顯示它、`/metrics` 不送，`effective` 的 `not_served` 同樣點名）。不影響 exit code，沒有時為 `[]`。另有頂層 `root_defaults_refused`（[#3250](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3250)）：exporter 拒收值的根 `defaults:` 閾值（`_` 開頭的 key 不列），每筆是 `key`、`text`（寫下的原文）與 `refused`，依 key 排序；這是整棵樹的判定，租戶沒寫該 key 時 `keys` 也另列。不影響 exit code，沒有時為 `[]`，exporter 丟掉根目錄 `_defaults.yaml` 本身時為 `null`（沒有判定，與 `effective` 同）；Python 讀取端遇到沒有這個欄位的輸出，當成比工具舊的 da-guard、要求升級。

逐時段閾值（[#2115](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2115) (c)）：給 `--schedules` 時，每個租戶另有 `schedules`（沒給時不輸出這個欄位，其餘輸出不變），key 為 canonical 名，涵蓋一天中任一時刻 `/metrics` 有送出的閾值 key（含 `values` 裡全部閾值 key；`_custom_alerts` 不列），另加 exporter 會處理其 `expires:` 的 key（只有 base key）。每個 key 的 `segments` 依序、無縫涵蓋 UTC `00:00`–`24:00`，每段是 `from`、`to`（`"HH:MM"`，最後一段止於 `"24:00"`）、`value`（與 `values` 同寫法；該段沒有 row，例如 `disable` 時段，為 `null`）與 `severity`（`value` 有值時一定輸出，空字串也照寫，例如 `"70:"` 為 `""`，與 `severities` 相同；`value` 為 `null` 時省略），相鄰同值同 severity 的段合併。各段不是讀設定原文推出來的：da-guard 在任一 key 的時段可能改變的分鐘切開一天，把整棵樹固定在每段的時刻，用 exporter 同一個 resolver 與 `user_threshold` 建構程式在 `--at` 解析並 `Gather`；含 `--at` 的那一段必須與 `values` 完全一致。`expires`（原文）與 `expired`（exporter 在 `--at` 的判定）只在 exporter 會處理該 key 的 `expires:` 時出現；各段已依此判定（已過期時整天為平台預設），不會反映 `--at` 之後才到期：例如 `expires` 為當天 10:00、`--at` 為 03:00，整天各段都是到期前的值，10:00 之後並不會變成平台預設。`--at` 以外的時段若 `Gather` 會失敗（例如只在某時段兩個 key 產生同一條 series；exporter 的 `/metrics` 那段時間整份回 500，任何 key 都不送），不影響結束碼：每個租戶的每個 key 在該段都輸出 `{"from","to","error"}`，`error` 是該次 `Gather` 失敗的說明，不帶 `value`／`severity`；`--at` 落在該段時，`--schedules` 照舊以 exit 2 結束（`values` 等 `--at` 那一刻的欄位讀不出來），`--schedules-only` 則照樣輸出、該段帶 `error`。給 `--schedules` 或 `--schedules-only` 時，文件頂層另有 `ungathered`（[#3991](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3991)）：一天中 `/metrics` 整份 `Gather` 失敗的每一段，依序、相鄰且 `error` 相同的段合併，每段 `{"from","to","error"}`，`error` 與該段各 key segment 的 `error` 同一句；沒有時為 `[]`，沒給這兩個旗標時不輸出這個欄位。segment 只掛在租戶有送出的 key 上，所以那段時間沒有送出任何 key 的租戶、或整天都 `Gather` 不了（每個租戶的 `schedules` 都是 `{}`）只能從這裡讀到；給 `--tenant` 時只算被要求的租戶。`values`／`severities`／`schedules`／`dropped` 的 key 都是 canonical 拼法；文件不帶別名表（[#3556](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3556)）。讀取端手上的 key 若是 #1231 舊拼法，向 `da-guard key-spellings` 取得 canonical 拼法，它套用 exporter 唯一的一條規則（`CanonicalKeyFor`）：舊 key 的前段（`{` 之前，或整個 key），完全相同或去掉結尾 `_critical` 後在表中，就換成 canonical key，`_critical` 與 `{…}` 維度段原樣接回。只是前綴相同的 key（例如舊 key 後面接其他字）不換算。

**`effective`**（[#2564](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2564)；`da-tools guard effective` 轉發到 `da-guard effective`）

| Flag | 預設 | 說明 |
|---|---|---|
| `--config-dir <path>` | （必填） | conf.d/ 根目錄 |
| `--overlay <rel-path>=<file>` | （無） | 把樹當成 `<rel-path>`（相對於 `--config-dir`）放著 `<file>` 的內容來解析，磁碟上的樹不動（[#2906](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2906)）。`<rel-path>` 是掃描會列出的檔時以 `<file>` 的內容取代它；那裡什麼都沒有時，視為多了一個內容為 `<file>` 的一般檔，放在掃描的走訪順序裡它該在的位置——它的上層目錄必須存在、是真的目錄（不是 symlink）且掃描列得出來。以下一律結束碼 2、stdout 不輸出：路徑跑出樹外、是絕對路徑或含 `..`；檔名不是掃描會讀的（隱藏、副檔名不是 `.yaml`／`.yml`）；那裡有東西但不是掃描列出的檔（目錄、指向目錄的 symlink、特殊檔、讀不到的檔）；建立時上層目錄不符；`<file>` 讀不到；格式不是 `<rel-path>=<file>`；或給了第二個 `--overlay`（一次執行只收一個）。`<file>` 的內容 exporter 不收時與磁碟上的檔一樣列進 `parse_failed`、結束碼 3。`describe_tenant.py --what-if` 以它模擬草稿 |
| `--tenant <id>` | （全部租戶） | 只解析這個租戶，可重複；整棵樹照常走訪、平台檔照常讀，同一租戶重複宣告照樣拒收。文件另帶 `tenants_requested` 與 `tenants_absent`，意義同 `served-values --tenant` |

以 JSON 印出整棵樹每個租戶的有效設定，內容與 tenant-api `/effective` 同一條程式路徑（`pkg/config` 的同一個 resolver），這個子命令不另做判斷；Python 讀取端經 `scripts/tools/_lib_tenant_values.py` 的 `load_effective()` 呼叫。輸出 JSON：`schema`（目前為 `da-guard.effective/v1`，讀取端遇到其他值即拒收）、`parse_failed`（exporter 載入時整份跳過的檔，沒有時為 `[]`）、`unreadable`（exporter 載入時 stat 或讀取失敗而跳過的檔，以及無法列出內容的子目錄；與 `served-values` 的 `unreadable` 同一份、同一形狀，沒有時為 `[]`，[#2588](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2588)）、`skipped`（不以 `_` 開頭、卻沒有宣告任何租戶的檔，例如沒有 `tenants:` 的平鋪檔；exit 0 時與 `served-values` 的 `skipped` 一致（有測試）；有檔無法 decode（exit 3）時可能是空的，而 `served-values` 仍列出檔，不能當成完整清單；不影響 exit code，沒有時為 `[]`，[#2115](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2115)）、`root_defaults_refused`（根目錄 `defaults:` 裡 exporter 讀不了的閾值，每筆 `{key, text, refused}`，與 `served-values` 的同一份、同一個 build；沒有時為 `[]`）、`root_defaults_reserved`（根目錄 `defaults:` 裡登錄表有的 `_` key，排序；沒有時為 `[]`）——這兩欄在 resolve 因某個檔 decode 不了而中止、或 exporter 丟掉根目錄 `_defaults.yaml` 本身時為 `null`（沒有判定可給，不是「沒有」，[#3250](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3250)）——、`builtin_defaults`（這個 binary 編譯進去的內建表與 exporter 對這棵樹的處理，[#3832](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3832)：`digest` 是內建表的摘要，`keys` 是內建表的每一個鍵 → `{value, state, root_value, tenants}`，`value` 是平台值，`state` 是 `builtin`（根層 `defaults:` 沒給值，由內建層給 `value`）、`overridden`（根層給了數字，即 `root_value`，只有這個狀態帶它）、`opted_out`（根層寫了 `disable`，每個租戶繼承、整族關閉）或 `withheld`（根 `_defaults.yaml` 讀不了，內建層撤掉、沒有值），`tenants` 只在 `builtin` 帶：整棵樹 `/metrics` 送這個平台值的租戶數（沒寫、寫 `null`，或租戶值讀不懂而改用預設；看租戶值的預設，不看時窗與 `expires:`）；`off` 是內建層以 off 宣告的每一個鍵（平台不給值，[#4163](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4163)）→ `{pack, state, root_value, configured}`，`state` 是 `off`（根層沒給值）、`overridden`、`opted_out` 或 `withheld`，`configured` 是這次執行當天在某段時間送出它的門檻（base、`_critical` 或維度鍵）或自己寫了 `disable` 的租戶數；exit 3 時照樣輸出；resolve 因某個檔 decode 不了而中止、或 `--config-dir` 本身讀不到時為 `null`；新增時沒有升 schema，需要它的讀取端把沒有這一欄的文件點名為比自己舊的 da-guard），與 `tenants`。每個租戶的欄位與 `/effective` 回應相同（`effective_config`、`merged_hash`、`source_file`、`source_hash`、`defaults_chain`、`platform_overlay`、`profile_overlay`），另加兩欄：`profile`（租戶綁定的 profile 名稱；沒有 `_profile`，或名稱在根目錄平台檔找不到時為 `null`）與 `key_sources`（`effective_config` 每個頂層 key 的來源：`layer` 為 `builtin`／`defaults`／`platform`／`profile`／`tenant`，`file` 為寫出該值的檔（`builtin` 是讀取端內建的平台預設啟用值，沒有 `file`，[ADR-201](adr/201-conf-d-defaults-are-inherited-level-by-level.md) §11），`defaults` 層另有 `level`，即在 `defaults_chain` 中的位置，0 為根目錄）。值為 mapping、跨層逐葉合併的 key，來源記寫到其中任何部分的最高層，較低層可能還提供了其他葉子。每個租戶另一律帶 `not_served` 與 `chain_parse_failed`（[#2296](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2296)；`/effective` 回應只在非空時帶這兩欄）、`dead_entries`（[#3502](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3502)；`/effective` 回應只在非空時帶）：寫成排程的閾值鍵裡一天中沒有任何一分鐘會送出的條目，鍵 → `[{entry, window, value, reason}]`，`entry` 是 `default` 或 `overrides[<i>]`（從 0 起、照寫下的順序），`window`、`value` 照原文（`default` 沒有 `window`），`reason` 是 `default_covered`（window 合起來蓋滿整天）或 `window_covered`（寫在它前面的 window 涵蓋它的每一分鐘）；鍵本身仍有送值，所以不在 `not_served`；解析不了的 window 是 `not_served` 的 `window_invalid`，不在這裡；整條值都沒送出的鍵（`not_served` 為 `undeliverable`、`unconsumed` 等）沒有死條目可言，也不列；沒有時為 `{}`。⚠️ `maintenance_recurring` 欄位已移除（[#3639](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3639)）：週期維護窗改由 exporter 自己判斷，不再有讀它的工具。`effective_config` 是寫法上的逐字視圖，值照原文保留——閾值若被 YAML 的型別讀成另一個數（`017`、`0x1F`、`0o17`、`.nan`、`true` 等），以原文字串顯示，因為 exporter 讀的就是原文（[#3250](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3250)）；下列來源裡 `/metrics` 不送的值在 `not_served` 逐 key 標出——defaults 鏈、根目錄 `_defaults.yaml` 缺 `defaults:` 包裝、平台檔 `tenants:`／profile／租戶檔的值解析不了、profile 寫了卻不填入的鍵；⚠️ 已過期（`expires:`）的 override 目前**不標**，`not_served` 為空不代表 `/metrics` 送的就是 `effective_config` 的值（key 為 `effective_config` 的拼法，`profile_not_filled` 例外、用正式名；值為 `reason` 與 `file`，`file` 是 `effective_config` 所顯示那個值的來源檔——例外有二：子目錄 `_defaults.yaml` 寫的 `_` 鍵，key 不在 `effective_config`，`file` 是那個子目錄檔，見 [繼承與合併規格 §4 的表](design/conf-d-inheritance.md#4-閾值寫-null-等於這一層沒寫)；以及 `profile_not_filled`，key 不在 `effective_config`，`file` 是寫出該值的 profile 檔）。`reason` 是封閉集合，一律取自 exporter 自己載入與解析時的判定，不是比對兩份輸出推出來的：`parse_failed`（exporter 整份丟掉該檔）、`root_defaults_unwrapped`（根目錄 `_defaults.yaml` 沒有 `defaults:` 包裝，該頂層 key 不被讀）、`value_rejected`（子目錄 `_defaults.yaml` 的閾值值不是閾值形狀，exporter 改用較淺一層的值或不送；或子目錄寫了登錄表列出的 `_` 鍵、`effective_config` 不顯示它，見上述例外）、`value_unparsed`（租戶這一側的值 exporter 解析不了，改送平台預設；所顯示的值就是根目錄那個預設時不標）、`value_unparsed_dropped`（`_critical`、維度或 `optional_overrides` 宣告的 key 的值解析不了，該列不送）、`window_invalid`（排程覆寫的 `window:` 不被接受：不是 UTC `HH:MM-HH:MM`、時或分超出範圍、缺 `window:`，或起訖相同，該時段永遠不生效，[#2065](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2065)；同一個值也解析不了時標 `value_unparsed`／`value_unparsed_dropped`）、`undeliverable`（子目錄繼承、根目錄沒宣告的 key，[#1976](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1976)）、`root_null_undeclared`（根目錄寫成 null，[#2518](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2518)）、`root_default_refused`（根目錄 `defaults:` 的值 exporter 讀不成數字，不送預設列，[#3250](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3250)）、`root_defaults_reserved`（根目錄 `defaults:` 裡登錄表有的 `_` key：exporter 只從根目錄 `defaults:` 讀閾值，這個值不傳給任何租戶，[#3250](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3250)）、`spelling_duplicate`（勝出那一層的同一個 mapping 把該閾值另寫成另一種拼法；key 為另一種拼法的原文，不在 `effective_config` 裡，[#2031](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2031)）、`unregistered`（登錄表沒有的 `_` key，`/metrics` 在任何一層都不送，[#3045](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3045)）、`unconsumed`（輸出面沒有任何一列讀這個閾值 key：租戶檔、平台檔 `tenants:` 條目或 profile 寫了根目錄 `defaults:` 與 `optional_overrides:` 都沒宣告的 key，或基底在根目錄 `defaults:` 沒有值的 `_critical`；每個時段都是 `disable` 的不標，維度 key 不論根目錄宣告與否都會送、不標，根目錄寫成 null 的標 `root_null_undeclared`。只在 `not_served` 指名，不是 `value_not_served` 的原因：鍵沒人讀的等級由 ADR-205 的共用判決決定，[#3378](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3378)）、`profile_not_filled`（租戶綁定的 profile 寫了根目錄只在 `optional_overrides:` 宣告、`defaults:` 沒有值的鍵，exporter 不讓 profile 填入（[#1189](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1189)，載入時記一行 WARN），沒有任何一層套用這個值，所以 key 不在 `effective_config`；租戶這一側（租戶檔或平台檔 `tenants:` 條目）自己寫了這個鍵時不標。與 `unconsumed` 一樣只在 `not_served` 指名，不是 `value_not_served` 的原因，等級由 ADR-205 的共用判決決定。key 用正式名（canonical 拼法，與載入時那行 WARN 指名的相同），不是 profile 的原文：profile 寫 `mysql_cpu` 標成 `mysql_threads_running`，維度 key 標成 canonical 的 label 寫法，下述原文拼法與 #1231 舊拼法的規則不適用於這個原因。子目錄 `_defaults.yaml` 給了該 key 時不標：`effective_config` 顯示、`/metrics` 也送鏈上的值，profile 的值被丟掉，只留在 exporter 載入時那行 WARN，[#3395](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3395)）、`base_disabled`（租戶寫的 `<key>_critical` 或維度鍵 `<key>{…}`，因為 base `<key>` 在某個時段被停用（`disable`，不論來自哪一層）而在那段時間不送；它的值讀得懂，任何時段讀不懂時改標 `value_unparsed_dropped`／`window_invalid`。不是 `value_not_served` 的原因：不送正是 `disable` 要的，[#3046](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3046)）。維度 key 不論 label 順序、引號或空白都是同一個閾值：exporter 合併前把每一層的 key 改成 canonical 拼法，`effective_config`、`key_sources`、`not_served` 與兩個 overlay 的 keys 則以提供該值那一層的原文拼法輸出（`profile_not_filled` 除外，[#2031](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2031)）。解析不了的判定與時間無關：一天中任何時段解析不了都標。#1231 的舊拼法不算 `not_served`（`profile_not_filled` 以正式名標出；`/metrics` 以正式名送出，對照用 `da-guard key-spellings`）。`chain_parse_failed` 列出這個租戶 `defaults_chain` 上語法壞掉、exporter 整份不讀的檔：resolve 把它當成空檔（`merged_hash` 也以略過它後的鏈計算），租戶照常輸出，不再讓整次 resolve 中止；這種檔也在 `parse_failed`（exit 3）。閾值的 `.inf`／`.nan` 以原文字串輸出；其他位置（例如 `_` key）的 YAML `.inf`／`.nan` 與 `/effective` 一樣以字串 `"Infinity"`／`"NaN"` 輸出。Exit code：0 成功；2 caller error、resolver 拒收整棵樹（例如同一租戶跨檔重複宣告、樹中沒有任何 `.yaml` 檔），或輸出中有字串不是合法 UTF-8，stderr 帶出原因；3 有檔無法 decode 或讀不到（`--config-dir` 本身讀不到時也是 3，以 `.` 的 `walk_error`（無法列出內容）或 `stat_error`（無法 stat）列出，[#2627](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2627)），JSON 照樣輸出並在 `parse_failed`／`unreadable` 點名（exporter 會讀、resolve 的合併卻 decode 不了的檔——例如租戶檔、或根目錄 `_defaults.yaml` 頂層有 exporter 略過的壞標籤——仍會讓 resolve 中止：`tenants` 為空、`parse_failed` 只列該檔，`unreadable` 照列）。讀不到的租戶檔，其租戶不在 `tenants` 裡；讀不到的 `_defaults.yaml`，其值不在任何租戶的 `effective_config` 裡。`parse_failed` 與 `served-values` 是同一個判定（exporter 載入的結果）：例如根 `_defaults.yaml` 因內容型別錯被 exporter 整份丟掉時，`/effective` 仍讀得到它的值，這裡則列進 `parse_failed` 並 exit 3，該檔提供的 key 在 `not_served` 標為 `parse_failed`。

**範例**

```bash
# 整棵 conf.d/ 跑 schema check
da-tools guard defaults-impact --config-dir conf.d/ --required-fields cpu,memory

# CI hook：限定變更的 _defaults.yaml 所在目錄（相對於 --config-dir；上限自動取根 _defaults.yaml）
da-tools guard defaults-impact --config-dir conf.d/ \
    --scope db/

# JSON 輸出供下游 PR comment poster
da-tools guard defaults-impact --config-dir conf.d/ \
    --format json --output guard-report.json

# 每個租戶在 /metrics 上實際生效的值（指定時間點）
da-tools guard served-values --config-dir conf.d/ --at 2026-07-01T03:00:00Z

# 每個租戶在 /effective 的有效設定，含 profile 綁定與每個 key 的來源
da-tools guard effective --config-dir conf.d/
```

**範圍簡化**：`da-guard` 是 *當前工作樹* 驗證器（讀取磁碟現狀）；CI / pre-commit 流程下與「給 _defaults.yaml 變更預測影響」delta-aware 模型等價（變更 commit / push 前已寫到磁碟）。Speculative simulation 留 `/simulate` endpoint。同 repo 內 `components/threshold-exporter/README.md` 有完整設計理由與三層檢查說明（不在 MkDocs site 內，請從 GitHub 端開啟）。

---

### Cutover — 影子監控 → 正式切換

#### validate

Shadow Monitoring 驗證工具：比對 legacy 規則與 migrated 規則（`migrate-rule` 原樣遷移、注入租戶的規則）各自響的告警集合，偵測收斂。

**用途**：影子期持續確認 migrated 規則的行為與 legacy 規則一致；判定何時可安全切換（`cutover` 讀它寫的 readiness）。

**語法**

```bash
da-tools validate --mapping <file> [options]
```

**必需參數**

`--mapping <file>`：`migrate-rule` 寫的遷移對照 `.migration/mapping/<租戶>.yaml`。內容長這樣：

```yaml
tenant: tenant-x
rules_file: .migration/migrated/tenant-x/rules.yml
rules:
- group: mysql
  alert: MySQLTooManyConnections
  selectors:
  - legacy: mysql_global_status_threads_connected
    pinned: mysql_global_status_threads_connected{tenant="tenant-x"}
- group: migrated-expiry
  alert: MigratedRulesExpiring
  added: true
  selectors: []
```

⛔ 數值比對（`--old`／`--new`、`prefix-mapping.yaml`、`--tolerance`）已移除（[#4227](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4227)）。給 prefix-mapping 時結束碼 `2`，stderr 一行說明要用新版 `migrate-rule` 重產對照。對照裡不是 `migrate-rule` 寫的形狀的地方（欄位型別、`tenant` 不是合法租戶 id、同一條 alert 既要比又標了 `added`、`added` 標在 `MigratedRulesExpiring` 以外的告警上；兩個 group 定義的同名告警只比一次）全部點名後結束碼 `2`，不比對任何一組；沒有任何有 legacy 對應的告警也是 `2`。

**每一輪做什麼**

1. **規則檢查**：legacy 端要載入不帶 `da_migrated` 的同名告警規則，migrated 端要載入該租戶的 migrated 規則（`/api/v1/rules`）。任一邊沒載入，或所在規則組的評估間隔大於 `--interval`（窗口裡可能沒有任何一次評估），結束碼 `2`；有載入但評估失敗（`lastError` 非空，不寫 ALERTS）→ 不可驗。
2. **count 預檢**：對照裡每組 selector，`legacy` 在 legacy 端、`pinned` 在 migrated 端各數一次序列。legacy 有、pinned 是 0 → 注入後選不到資料（租戶歸屬的假設錯了，或 `job=`／`instance=` 與平台的抓取設定不一致），結束碼 `2` 並點名；兩邊都是 0 → 不可驗。
3. **告警集合比對**：兩邊各查 `max_over_time(ALERTS{…}[<interval>])`，即這一輪窗口內響過的序列，firing 與 pending 分開比。比對鍵是（租戶, `da_cluster`, alertname, 狀態）加上序列其餘的 label，去掉 `tenant`、`da_migrated`、`alertstate`。租戶歸屬：migrated 側取規則寫的靜態 `tenant`；legacy 側取告警的 `tenant`，沒有就取 `namespace`，兩者都沒有 → 不可驗。legacy 側其他租戶的告警是注入本來就會收窄的部分，列為 `other_tenant`，不算 mismatch。`added: true` 的告警不比。

不可驗一律不放行（結束碼 `1`，readiness 不 ready）；要切換只能用 `cutover --force`。用窗口而不是瞬時值，是因為兩台 Prometheus 的評估相位不同時瞬時值會誤報；代價是短於一輪的時差看不到。已知限制：legacy 端以 alertname 查，另一條同名但沒有遷移的 legacy 規則會一直是 mismatch。

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--mapping <FILE>` | 遷移對照（見上方） | （必需） |
| `--prometheus <URL>` | migrated 規則所在的 Prometheus Query API URL。沒給這個旗標時，工具在要查 Prometheus 時才讀 `$PROMETHEUS_URL`（並檢查） | `$PROMETHEUS_URL`，否則 `http://localhost:9090` |
| `--legacy-prometheus <URL>` | legacy 規則所在的 Prometheus（legacy 規則還在客戶原本的 Prometheus 上時） | 與 `--prometheus` 相同 |
| `--watch` | 持續監控模式（每 N 秒比對一次） | false |
| `--interval <SEC>` | 每輪的間隔，也是告警取樣窗口（秒，> 0，可帶小數；`0`、負數、`nan`、`inf` 回 `2`） | `60` |
| `--rounds <N>` | 監控輪數（≥ 1） | `10` |
| `--auto-detect-convergence` | 連續 `--stability-window` 輪乾淨就寫 readiness JSON 並停止 | false |
| `-o, --output-dir <DIR>` | 輸出目錄；`validation-report.csv`（與 watch 模式的 `cutover-readiness.json`）寫在這裡。`-` 不是目錄，會被拒絕（結束碼 `2`，[#3107](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3107)） | `validation_output` |
| `--stability-window <N>` | 判定收斂所需的連續乾淨輪數（≥ 1）：規則都已載入、預檢乾淨、沒有 mismatch、沒有不可驗、查詢都有回答 | `5` |
| `--convergence-output <FILE>` | readiness JSON 的寫入路徑（`--watch --auto-detect-convergence`）。`-`、空值與本次 stdout 已在寫的檔（如 `/dev/stdout`）是結束碼 `2`（stdout 已印進度與摘要；要名為 `-` 的檔請給 `./-`）；權限 `0600`，只對自己擁有的一般檔設定（[#3107](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3107)） | `-o/--output-dir` 下的 `cutover-readiness.json` |

**輸出**

`<output-dir>/validation-report.csv`，欄位固定為 `Kind,Rule,Tenant,State,Labels,Legacy,Migrated,Status,Timestamp`（`shadow-verify --report-csv` 依同一份欄位定義讀，[#3662](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3662)）。`Kind` 是 `rule`（規則檢查，只列有問題的）、`selector`（預檢，`Legacy`／`Migrated` 是兩邊的序列數）或 `alert`（一條告警序列，`Legacy`／`Migrated` 是 1／0）；`Status` 是 `match`、`mismatch`、`other_tenant`、`unverifiable`、`ok`、`pin_selects_nothing`、`rule_not_loaded`、`window_too_short` 之一。查詢沒得到回答的地方也留一列 `unverifiable`（`Labels` 以「查詢失敗」開頭），所以單讀這份報告也不會把缺了答案的一輪當成乾淨。帶 `da_cluster` 的列，`Tenant` 寫成 `<租戶> (da_cluster=<叢集>)`（叢集名裡的 `\`、`(`、`)` 與換行以 `\` 跳脫）。`Timestamp` 為 UTC；摘要另印到 stdout。沒有「輸出到單一檔案」的旗標；`--output` 不是 `--output-dir` 的縮寫，是未識別參數（結束碼 `2`，[#4056](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4056)）。

`--watch` 搭配 `--auto-detect-convergence` 時，額外在同一目錄寫入 `cutover-readiness.json` 供 `cutover` 使用（`--convergence-output <FILE>` 可改路徑），欄位為 `ready`、`timestamp`、`tenant`、`round_count`、`stability_window`、`clean_rounds`、`last_round`、`recommendation`；`cutover` 只收這個租戶的 readiness。單次模式（無 `--watch`）不會產出這個檔。

**範例**

```bash
da-tools validate --mapping migration_output/.migration/mapping/tenant-x.yaml
da-tools validate --mapping migration_output/.migration/mapping/tenant-x.yaml --prometheus http://edge:9090 --legacy-prometheus http://legacy:9090
da-tools validate --mapping migration_output/.migration/mapping/tenant-x.yaml --watch --interval 60 --rounds 1440 --auto-detect-convergence -o ./validation_output
```

**結束碼**

| 代碼 | 說明 |
|------|------|
| `0` | 這一輪乾淨（規則都已載入、預檢乾淨、告警集合一致）；`--watch --auto-detect-convergence` 時為已收斂 |
| `1` | 有 mismatch 或不可驗；`--watch --auto-detect-convergence` 時為跑滿 `--rounds` 仍未收斂（即使最後一輪碰巧乾淨） |
| `2` | 呼叫端錯誤：參數錯誤；`--mapping` 讀不了、是 prefix-mapping、或不是 `migrate-rule` 寫的形狀；Prometheus 連線或查詢失敗、回應格式不對；規則沒載入、評估間隔大於窗口、注入後選不到資料（等不掉的設定問題，`--watch` 也立刻停止）；或 `-o/--output-dir`／`--convergence-output` 寫不進去（#1641）。`--mapping` 不存在、不是一般檔、打不開，或內容不是 UTF-8、不是合法 YAML、頂層不是 mapping 時，stderr 一行點名旗標與路徑（[#3445](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3445)） |

⚠️ v2.9.0 映像還是數值比對的舊版 validate，沒有這套行為與結束碼。 <!-- image-caveat: v2.9.0 -->

---

#### backtest

執行 PR 中 threshold 變更的歷史回測。

conf.d 上有 da-guard 驗證會點名的路徑時，本工具在讀寫任何東西之前以 `2` 拒絕、逐條點名（[共用的拒絕](#confd-refusal)，[#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206)）；兩棵樹（`--config-dir` 與 `--baseline`）都適用。這條路徑照樣寫出 `-o` 與 `--markdown-output`：未執行的報告，`status` 為 `caller_error`、`reason` 為 `conf_d_not_servable`，`refused_paths` 列出被點名的路徑（`--json` 時 stdout 是同一份；markdown 說明原因並逐條列路徑）。以前這條路徑的 `reason` 是 `served_values_unavailable`。

`--config-dir` 與 `--baseline` 各判定一次（[#3902](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3902)）：不是可用的目錄（不存在、不是目錄、進不去、列不出內容）、沒有任何 config 檔，或判定之後被改動，結束碼 `2`，stderr 一行點名旗標與路徑。`-o` 與 `--markdown-output` 照樣寫出未執行的報告，`reason` 依序是 `dir_not_found`／`dir_not_accessible`、`input_empty`、`input_changed`。⚠️ Breaking：以前這些情況的 `reason` 是 `served_values_unavailable`，訊息是 da-guard 的原文、不點名旗標。

**用途**：驗證閾值調整的影響；評估 PR 對告警的預期影響。

**語法**

```bash
da-tools backtest [--config-dir <dir> --baseline <dir> | --tenant <id> --metric <key> [--old-value <v>] [--new-value <v>]] [options]
```

**必需參數**

選擇一種模式：

1. **目錄比對模式**：`--config-dir <dir> --baseline <dir>`
   （比對兩個配置版本）
   兩棵樹都由 exporter 讀（`da-guard served-values`，需 da-guard；#2119），逐租戶、逐條 `/metrics` series（名稱加完整 label set）比實際送出的值，不以門檻 key 為單位（[#3111](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3111)）：平台檔、`_defaults.yaml`、profile、子目錄裡的變更都算；租戶取自各檔的 `tenants:`，沒有 `tenants:` 的檔 exporter 不送、改它也不算。一邊沒送的 series 或租戶（關掉、新增、移除、改到另一個 severity）那一邊記為無值。值比對整個 UTC 日：每條 series 的每一組新舊值報一列；不是整天都成立的，`window` 列出它成立的所有時段（UTC 的 `HH:MM-HH:MM` 清單）。Prometheus 回測不限於這些時段，一律跑整個 `--lookback`。severity 是 series 的一個 label，決定由哪支告警比較這一列（[#3060](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3060)）：同一個值改到另一個 severity（`70` → `70:critical`）是兩列——warning 那條不再送出（`70` → 無值，該告警被靜默），critical 那條開始送出（無值 → `70`，新啟用）。同一條 series 改由另一個 key 送出（例如 `90:critical` 改寫成 `disable` 加 `<base>_critical: "90"`）不是變更。每一列的 `metric` 是比較它的告警的 key（critical row 為 `<metric_key>_critical`；帶維度的 row 再接上維度，例如 `mysql_connection_usage_percent_critical{db="a"}`，`--tenant` 也一樣），`keys` 列出兩邊在該列成立的時段內送出它的門檻 key；`keys` 不只是 `metric` 本身時，文字與 Markdown 報告在該列後註明 `(served by: ...)`。severity 後綴只能是 `warning` 或 `critical`，不分大小寫（`70:Critical` 即 critical）；其他後綴（`70:high`、空的 `70:`）讓整個值讀不懂，exporter 改送平台預設值、severity 為 warning（[#3071](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3071)），所以 `70` → `70:high` 是「70 → 預設值」的一列值變更，兩邊都是讀不懂的值（`70:high` → `60:high`）則沒有變更；`--tenant` 對這種 exporter 讀不懂的值不回測（`value '...': this backtest cannot read it the way the exporter does`）。每一列由哪支告警比較，取自該列的 `/metrics` series（[#2750](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2750)），不看 key 名稱：severity 為 critical 的 row（`<base>` 在根目錄 `defaults:` 宣告時的 `<base>_critical`——即使租戶把 `<base>` 本身 `disable`——以及時段內覆寫成 `N:critical` 的 key）由 `<metric_key>_critical` 的告警比較，severity 為 warning 的 row 由 `<metric_key>` 的告警比較；其他 severity 的 row（規則只選 `severity="warning"`／`"critical"`；#3071 之後的 exporter 不送這種 row，`DA_GUARD_BINARY` 指向更舊的 da-guard 時才可能出現，例如把 `60:high` 照寫送成 `severity="high"`）沒有告警比較，不回測（`severity '...' is selected by no threshold rule`）——另外根目錄 `defaults:` 沒宣告 `<base>` 的 `<base>_critical` 會被當成 metric 為 `<x>_critical` 的 warning row 送出，沒有任何告警選這個 metric，所以不回測；舊拼法別名的 twin（`legacy_twin: true`）不算一條 series，舊名底下的資料不算這個門檻的資料。告警 key 在 observed-map 沒有條目、也不是 KNOWN_DEFERRED 的 row（例如 mongodb 沒有 `_critical` 告警，它的 critical row）沒有出廠告警比較，照列、不回測。告警的門檻是同一個 metric、同一個 severity 所有 row 的 `max by(tenant)`，帶維度的 row 也算在內：租戶（任一棵樹、一天中任何時段）也送了同 metric、同 severity 的帶維度 row 時，只改 base 的值不等於告警比的門檻，該列不回測（`dimensioned rows share this alert's threshold (max by tenant)`）。帶維度的 key（served-values 的 series 有 `dimensions`／`dimensions_regex`，例如 `metric{db="a"}`）照列，但不查 Prometheus，標為 `not_backtested`（`backtest: skipped: dimensioned key`）。文字與 Markdown 報告列出未回測幾筆、各為什麼。custom-alert recipe（`_custom_alerts`）不在這個回測裡：兩棵樹各以 `da-guard served-values` 讀出每個租戶 exporter 送出的 custom-alert row（`_custom_alerts`；含 `_platform.yaml` 與子目錄裡的檔；recipe 的形狀、window、`for:`、名稱、mode、severity、值都在 row 裡）、recipe 在 `max_metrics_per_tenant` 截斷前要送的列數（`custom_alert_rows`），以及 exporter 整份拒收的非空 `_custom_alerts` 清單（`unserved`；空清單與沒寫相同），不同的租戶（新增、修改、移除 recipe，或被整份拒收的清單有變）列在 stderr 的 `NOTE:` 與 Markdown 的 recipe 區塊；只是換檔、內容不變的不列（[#3111](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3111)）。不列的三種：其一，清單裡**部分**項目被 exporter 拒收、其餘照送（未知 recipe、與前面某項同形狀同 severity），被拒的那項兩邊都不送、`unserved` 也沒有它，da-guard 只在 stderr 印一行 `custom alert "…" rejected`（逐行轉進工具的 stderr），JSON 裡沒有可比的欄位，而工具不解析 stderr；其二，`_defaults.yaml`（根目錄或子目錄）頂層的 `_custom_alerts`：custom-alert 編譯器讀它、其下每個租戶都繼承，exporter 不送，`served-values` 裡沒有它；其三，被 `max_metrics_per_tenant` 截掉的 recipe 裡的值變更：`custom_alert_rows` 只有截斷前的列數，看不到被截掉的列的內容（新增或移除被截掉的 recipe 會改變列數，仍會列出）。這三種請看 `config-diff`（`_` 開頭檔的頂層鍵逐鍵比較）與 `da-guard check` 的 `custom_alert_*` 列。

2. **單一變更模式**：`--tenant <id> --metric <key> [--old-value <v>] [--new-value <v>]`
   （不讀任何配置檔，回測手給的一筆變更；每個值由 exporter 讀——`da-guard served-values` 以出廠的平台預設值為根，需 da-guard，[#3140](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3140)）
   `--tenant` 須搭配 `--metric`，且 `--old-value`／`--new-value` 至少給一個，否則結束碼 2；租戶 id 須是合法的 DNS-1123 label。值的讀法見下方「回測查什麼」。`--tenant` 與 `--config-dir` 互斥，同時給會由參數解析擋下（結束碼 2）。

**回測查什麼**（[#3017](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3017)、[#3002](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3002)）

- 每筆變更只查一次 Prometheus：該 key 的告警拿來和門檻比較的那條 recording rule（[`metric_observed_map.yaml`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/scripts/tools/ops/metric_observed_map.yaml) 的 `observed_series`），加上 `{tenant="<租戶>"}`。越界照告警的比較方向計數：`>` 的告警數高於門檻的點，`<` 的告警（下界，例如 `db2_bufferpool_hit_ratio`、`kafka_broker_count`）數低於門檻的點。先前一律以 `>` 計數，並依序猜 `<key>`、`tenant:<key>:max`、`<key>{namespace=...}` 三種名稱——將近一半的 key，告警比的不是其中任何一條。
- `--tenant` 給的是寫法上的 key 與值：退役拼法先照 exporter 的拼法規則（`da-guard key-spellings`）換成正名（例如 `mysql_cpu` → `mysql_threads_running`）。給含 `{` 的 key 時不回測（`dimensioned key`）。值由 exporter 讀（[#3140](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3140)：工具建一棵只有這個租戶、這個 key 的樹，根是出廠的平台預設值——threshold registry 的 `defaults` 層與 `optional_overrides:` 層，registry 沒有的 key 宣告成沒有預設值——跑 `da-guard served-values`，讀它送出的值、severity 與 `keys[]` 的 `reason`／`refused`，不在 Python 另判）：最後一個 `:` 前是數字、後是 severity（`70:critical`；沒寫是 warning），`<base>_critical` key 的整個值就是數字。這一筆編輯照目錄比對的同一條規則換成 `/metrics` 的列（[#3111](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3111)）：每一邊是它那個 severity 的 row（critical 由 `<key>_critical` 的告警比），所以 `70` → `95:critical` 是兩列（warning 那列 `70` → 無值、critical 那列無值 → `95`），`70` → `70` 沒有變更；每列的 `metric` 是告警 key、值只留數字，`keys` 是給的 key。沒有出廠告警比較的 row（告警 key 在 observed-map 沒有條目、也不是 KNOWN_DEFERRED，例如 mongodb 沒有 `_critical` 告警）照列、不回測，所以 mongodb 的 `70` → `70:critical` 是 warning 告警被靜默（MEDIUM）加上一列不回測的 critical row。exporter 讀不懂的值（served-values 的 `refused: unparsed`，例如 `7O`、`70:high`、`disable:critical`）照寫法列一列、不回測。數字的讀法只有 exporter 那一種（[#3267](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3267)、[#3457](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3457)），工具沒有自己的拼法表：`1e3`、`+.5` 這類十進位寫法照 exporter 送的數字回測，`1_000`、`0x1p4`、`0x10`、尾數超過 20 位這類 exporter 拒收的寫法不回測（UNKNOWN、結束碼 0）。非有限數（`NaN`、`Inf`、`-Inf`、`infinity`，可帶 `:critical`）exporter 拒收（[#3140](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3140)），這裡改用 exporter 實際送的值計算：base key 是出廠的平台預設值（severity warning；部署自己的根 `_defaults.yaml` 寫了別的值時，以 `--config-dir` 比對兩棵樹才看得到），`<key>_critical`、維度鍵與 `optional_overrides:` 的 key 是不送這一列——這不是停用：新的一邊因拒收而沒有 row 時判 `HIGH`（訊息 `Value refused by the exporter (non_finite): no row is served — all alerts silenced`，結束碼 1），`disable` 才是「Metric disabled」的 `MEDIUM`；registry 沒有的 key 照寫法列一列、不回測；stderr 印一行 `NOTE:` 說明改用了什麼。目錄比對同一條規則：PR 那棵樹裡某條 row 不見了、而原本送它的 key 在那段時間被拒收為非有限數（served-values 的 `--schedules` 時段 `reason: value_non_finite`，整天不送時為 `keys[].reason`），判 `HIGH`；被拒為讀不懂的值（`value_unparsed`，含不加引號的 `.nan`／`.inf`，exporter 把它當字串）與 `disable` 仍是 `MEDIUM`。⚠️ **行為變更**：先前照讀成 NaN／±Inf 回測（NaN 永不越界常判 HIGH、結束碼 1），現在 base key 依預設值判斷，結束碼隨資料可能由 1 變 0；`--tenant` 現在需要 da-guard（找不到時結束碼 2，`served_values_unavailable`）。
- 下列變更標為 `not_backtested`（風險 `UNKNOWN`、不影響結束碼、不查 Prometheus），`backtest` 為 `skipped: <理由>`、訊息為 `Not backtested: <理由>`：observed-map 沒有該 key（沒有出廠告警比較它；`container_cpu` 等 KNOWN_DEFERRED key 的告警比的是 observed-map 不收錄的 version-aware recording rule，理由另寫）；條目無法回放（待人工確認、複合告警沒有單一 series、方向未解析、不是 per-tenant series）；租戶 id 含 PromQL selector 照寫放不進去的字元（`"`、`\`、控制字元，或不是 UTF-8——目錄比對的租戶是 exporter 的 `tenants:` key，exporter 不以租戶 id 規則擋它；先前會組出不合法的 PromQL，以 `query_error` 結束碼 2）。
- ⚠️ 已知近似：回放的是告警的比較運算元，不是告警本身——`for:`、維護期過濾、複合 AND 告警的其他條件都不模擬，所以計出的是「比較成立的點數」，不等於告警實際觸發的次數。`--tenant` 只看給它的那一個 key：看不到同一條 series 是否另由別的 key 送出、租戶有沒有同 metric 的帶維度 row（門檻的 `max by(tenant)` 不模擬），也看不到 `<base>` 有沒有在根目錄 `defaults:` 宣告。

**`--git-diff` 已移除（[#3111](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3111)）**

`--git-diff` 曾在工具內自行取出 `HEAD~1` 的 `conf.d/` 再比對；改成由呼叫端自己 checkout PR 的 base，再以目錄比對模式比兩棵樹。仍帶 `--git-diff` 的呼叫以結束碼 2 結束（`--json` 的 envelope `reason` 為 `git_diff_removed`），訊息寫明改用的指令。

```bash
# 舊（已移除）
python3 scripts/tools/ops/backtest_threshold.py --git-diff --prometheus <url>

# 本機：把上一個 commit checkout 到另一個路徑，再比兩棵 conf.d/
git worktree add /tmp/backtest-base HEAD~1
python3 scripts/tools/ops/backtest_threshold.py --config-dir conf.d \
  --baseline /tmp/backtest-base/<repo-path>/conf.d --prometheus <url>
git worktree remove /tmp/backtest-base   # 若已直接刪掉目錄，改跑 git worktree prune

# CI（GitHub Actions）：PR base 另外 checkout 到一個路徑
#   - uses: actions/checkout@v7
#     with:
#       ref: ${{ github.event.pull_request.base.sha }}
#       path: .backtest-base
#       persist-credentials: false
python3 scripts/tools/ops/backtest_threshold.py --config-dir conf.d \
  --baseline "$GITHUB_WORKSPACE/.backtest-base/<repo-path>/conf.d" --prometheus <url>
```

`<repo-path>` 是從 repo 根到 `conf.d/` 所在目錄的路徑（客戶佈局下 `conf.d/` 在 repo 根，就是 `.`）。base 那棵樹要至少有一個 exporter 會讀的 config 檔（`.yaml`／`.yml`，不是隱藏檔），否則結束碼 2（`input_empty`，點名 `--baseline`）。PR 第一次新增 `conf.d/` 時沒有可比的 base：本 repo 的 `backtest.yaml` 先檢查 base checkout 裡有沒有 `conf.d/`，沒有就略過回測，PR 留言寫明「base 沒有 `conf.d/` 可比」。

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--config-dir <DIR>` | 目錄比對模式：變更後的配置目錄（須搭配 `--baseline`） | （無） |
| `--baseline <DIR>` | 目錄比對模式：變更前的配置目錄（須搭配 `--config-dir`） | （無） |
| `--tenant <ID>` | 單一變更模式：租戶 id（須搭配 `--metric`，且 `--old-value`／`--new-value` 至少給一個） | （無） |
| `--metric <KEY>` | 單一變更模式：門檻 key（搭配 `--tenant`） | （無） |
| `--old-value <VALUE>` | 單一變更模式：舊門檻值，讀法同 conf.d（如 `70`、`70:critical`；搭配 `--tenant`） | （無） |
| `--new-value <VALUE>` | 單一變更模式：新門檻值（搭配 `--tenant`） | （無） |
| `--prometheus <URL>` | Prometheus Query API URL。沒給這個旗標時，工具在要查 Prometheus 時才讀 `$PROMETHEUS_URL`（並檢查） | `$PROMETHEUS_URL`，否則 `http://localhost:9090` |
| `--lookback <DURATION>` | 歷史回測期間，格式為 `<數字><d\|h\|m>`（如 `7d`／`24h`）。不符合格式的值（含裸數字 `7`、空字串）⇒ 結束碼 2 並列出接受的格式（#1625；之前會被靜默當成 `7d`） | `7d` |
| `-o, --output <FILE>` | 另把 JSON 報告寫到檔案，內容與這次 `--json` 會印的相同（寫入時機見下方「輸出」）；文字報告照樣印到 stdout。`-`、空值與本次 stdout 已在寫的檔（如 `/dev/stdout`）是結束碼 `2`（stdout 已印報告；要名為 `-` 的檔請給 `./-`）；權限 `0600`，只對自己擁有的一般檔設定（[#3107](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3107)） | （無） |
| `--json` | stdout 只印 JSON，不印文字報告 | false |
| `--markdown-output <FILE>` | 另把 Markdown 報告寫到檔案（給 PR 留言用）。`-`、空值與本次 stdout 已在寫的檔（如 `/dev/stdout`）是結束碼 `2`（stdout 已印報告；要名為 `-` 的檔請給 `./-`）；權限 `0600`，只對自己擁有的一般檔設定（[#3107](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3107)） | （無） |
| `--skip-if-unavailable` | 只有「Prometheus 連不上」改為結束碼 0；其他呼叫端錯誤（見下方結束碼表）仍是 2 | false |

**輸出**

對比報告，顯示各項 threshold 變更在歷史數據上的影響（可能增加/減少的 alert）。

**JSON 欄位 `impact_pct`／`impact_kind`**（[#3159](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3159)）：每筆 `analyzed` 結果都帶這兩個欄位（`not_backtested`／`no_data`／`query_error` 沒有）。`impact_pct` 是新門檻的觸發點數相對舊門檻觸發點數的變化百分比，一律是 float（取到小數一位）；舊門檻沒有觸發點、或舊側沒有門檻，無從相對時為 `null`。`impact_kind` 說明是哪一種情境：

| `impact_kind` | 舊／新兩側 | `impact_pct` |
|------|------|------|
| `relative` | 兩側都有門檻，舊門檻有觸發 | 百分比；新門檻不再觸發時為 `-100.0` |
| `no_firing` | 兩側都有門檻，都沒有觸發 | `null` |
| `starts_firing` | 兩側都有門檻，只有新門檻觸發 | `null` |
| `newly_enabled` | 舊側沒有門檻（無值→值） | `null` |
| `disabled` | 新側沒有門檻（`disable`，或 exporter 拒收的值） | 舊門檻有觸發時為 `-100.0`，否則 `null` |

⚠️ **Breaking**：先前新啟用且會觸發的列寫出裸 `Infinity`（不是合法 JSON，嚴格解析器整份拒收），開始觸發的列寫字串 `"Inf"`，其餘為 `0`／`0.0`／`-100.0`，同一欄混了三種型別，`-100` 也同時代表「停用」與「不再觸發」。沒有 `impact_kind` 這個欄位。`-o` 與 `--json` 由同一個編碼器寫出，內容逐位元組相同。

觸發比例的分母是回看期間的全部樣本點，NaN 也算在內：NaN 那段時間告警不會響，比例代表的是「佔整段回看時間多少」。每筆 `analyzed`／`no_data` 結果帶 `query` 欄位，即實際送出的 PromQL；文字報告在訊息下一行印 `query: ...`，Markdown 表格多一欄 `Query`（`not_backtested` 沒有查詢，該欄為 `—`）。

**多個叢集：逐叢集重放，整體取最糟的叢集**（[#1200](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1200)，[ADR-401](adr/401-multi-cluster-deployment.md)）：rule pack 把 `tenant:*` 逐（租戶，`da_cluster`）記錄，告警也逐叢集觸發。查詢的 Prometheus 上有同一個租戶在多個叢集的資料時，`<series>{tenant="…"}` 每個叢集回一列，每一列各自重放，不同列的樣本不相加：

- 該筆結果多一個 `clusters` 陣列，每個叢集一筆（依叢集名稱排序）：`da_cluster`、`status`，`analyzed` 的再帶 `risk`、`data_points`、`old_breach_count`、`new_breach_count`、`impact_pct`、`impact_kind`、`message`；樣本全是 NaN 的叢集是 `status: no_data`、`risk: UNKNOWN`，只帶 `message`。沒有 `da_cluster` label（或值為空）的列自成一組，`da_cluster` 為空字串，報告寫 `no da_cluster`。
- 該筆結果頂層的 `risk`、`data_points`、`old_breach_count`、`new_breach_count`、`impact_pct`、`impact_kind` 是**其中一個叢集**的數字——最糟的那個，`worst_cluster` 寫出它的名稱，`message` 結尾註明 `[da_cluster="…", the worst of N clusters]`。所以 `data_points` 與觸發點數是一條序列的時間步數，不是各叢集加總。最糟的定義：風險最高（HIGH > MEDIUM > LOW）；同級取「新舊觸發點數的差距佔該叢集自己步數的比例」最大的（比的是比例，序列長的叢集不會因為步數多而勝出）；再相同取名稱排序第一個。結束碼與 `risk_summary` 照這個頂層風險算。沒有任何叢集有可用資料時整筆是 `no_data`，仍帶 `clusters`。
- 文字報告在該筆下方逐叢集印一行（`da_cluster="west": HIGH (0 -> 15 of 100 points fire)`），Markdown 在 Impact 欄接上 `per cluster: …`。叢集名稱來自 Prometheus 的 label 值：Markdown 裡帶叢集名稱的文字（訊息本身與逐叢集那一段）一律跳脫——控制字元與換行換成 `?`，`|`、反引號、`<`、`>`、`*`、`_`、`[`、`]`、`~`、`&`、`#`、`\` 前面加反斜線，所以原始 Markdown 會看到 `da\_cluster="west"`，渲染後與原文相同。
- 只回一列時（不論有沒有 `da_cluster` label）沒有 `clusters` 與 `worst_cluster`，文字、Markdown、JSON 與結束碼都和先前相同。沒有 float 樣本的列（只有 native histogram）不算一列，照舊略過。

**同一個叢集回了不只一列**：`da_cluster` 相同（或都沒有這個 label）的列有兩條以上時，看它們的時間範圍（各列第一個到最後一個樣本）：

- **時間不重疊＝同一條序列的前後段**：label 在回看期間換過一次（例如評估規則的 pod 換了，`prometheus=old-pod` 之後是 `new-pod`），舊的一列結束後新的一列才開始。工具依時間先後把它們接成一條再重放；只有這一個叢集時，文字、Markdown、JSON 與結束碼都和只回一列時相同（沒有 `clusters`）。
- **時間重疊（共用同一個時間點也算）＝沒量成（結束碼 `2`）**：同一時間有兩條 `da_cluster` 分不開的序列，工具不相加、也不挑一列。最常見的原因不是多叢集，而是**沒有去重的 HA pair**（兩個 replica 各回一列，只差在 `replica` 之類的 label）。這是「查了但量不到」，與查詢失敗同一類：該筆 `status` 為 `query_error`、風險 `UNKNOWN`，`message` 為 `Not measured: da_cluster="west": 2 series at the same time that differ only in replica — not one series, and never added up; query a deduplicated endpoint (one series per cluster)`（點名叢集與這些列不同的 label；label 完全相同時寫 `with identical labels`），結束碼 `2`、JSON 頂層 `status: partial`。請改查會去重的端點（例如 Thanos Query、或單一 replica）。同一筆變更裡量得到的叢集照樣列在 `clusters`（與文字、Markdown 的逐叢集行），量不到的那個叢集的 `status` 是 `query_error`；結束碼依既有的優先序，沒量成（`2`）高於 HIGH（`1`）。這種變更不計入 `analyzed` 與 `risk_summary`，所以報告另外寫出它量到的叢集各是什麼風險：JSON 頂層多一個 `partly_measured_risk`（`{HIGH, MEDIUM, LOW}`，只在有這種叢集時出現），文字報告在 `Query error` 下一行印 `Clusters measured in those: 1 HIGH, 0 MEDIUM, 0 LOW (not in the Risk line above)`，Markdown 也有對應的一行。`--json`：只要有任何一部分量到（一筆變更有幾個叢集就算幾個部分），就照常印出 JSON（結束碼仍是 `2`）；整次執行什麼都沒量到時才依既有規則 stdout 為空（[#3617](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3617)）。

沒量成的計數在三處的說明文字改為兩種原因都成立的寫法：文字報告 `Query error: N (not measured: the query failed, or rows the da_cluster label does not tell apart)`，Markdown 與 stderr 的 `N change(s) not measured: …` 同（先前只寫 `the Prometheus query failed`）。

⚠️ **數字與結束碼會變**：(1) 匯集多個叢集資料的 Prometheus 上，先前各列樣本被串成一條——分母是各叢集步數的總和，同時超標的步數被重複計算，只有一個叢集會響的變更被其他叢集稀釋（例如 100 步裡 west 有 15 步超標、east 沒有：先前是 `15/200`、MEDIUM、結束碼 `0`，現在是 `15/100`、HIGH、結束碼 `1`）。(2) **只有一個叢集、但查的是沒去重的 HA 端點**也受影響：先前兩個 replica 的樣本被串起來照算（結束碼 `0` 或 `1`），現在是沒量成、結束碼 `2`。只回一列的查詢、以及同一個叢集前後接續（時間不重疊）的列不受影響。

查不到任何資料，或查到的樣本全是 NaN，該變更都標為 `no_data`（風險 `UNKNOWN`，不影響結束碼），前者訊息為 `No historical data found in Prometheus`，後者為 `Only NaN samples in lookback window`（[#2963](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2963)；先前全 NaN 會被報成已分析）。只查一次，所以沒有別的查詢可換。`+Inf`／`-Inf` 是真實樣本，照常比較。

Prometheus 連得上、但查詢本身失敗（HTTP 400／503、逾時、回 `error` 狀態），或回 HTTP 200＋`success` 但形狀不是 matrix（缺 `data`、`resultType` 不是 `matrix`、`result` 不是 list、某一列不是物件或既沒有 `values` 也沒有 `histograms`、樣本不是 `[時間, 值]`、樣本值讀不懂（例如 `"abc"`；先前該點悄悄略過、結束碼 0，[#3213](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3213)）；只有 native histogram 的列照舊略過；[#3074](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3074)，先前缺 `data`／列既沒有 `values` 也沒有 `histograms` 被報成 `no_data` 或略過該列、結束碼 0，其他形狀則以 internal error 結束、沒寫 `-o`），該變更標為 `query_error`（風險 `UNKNOWN`），訊息為 `Prometheus query failed: <錯誤說明>`（HTTP 錯誤時是狀態行，例如 `HTTP Error 400: Bad Request`，不含 Prometheus 回應 body 裡的 `error`；形狀不對時是 `malformed Prometheus response: <哪裡不對>`）（控制字元換成 `?`、過長截斷），其他變更照跑（[#3059](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3059)；先前被報成 `no_data`、結束碼 0）。報告多一個計數 `query_error`；文字報告印 `Query error: N`，Markdown 註明幾筆沒量成。有任何一筆 `query_error` 時，`--json` 頂層帶 `status: "partial"`、`reason: "query_error"`（全部量成時不帶 `status`，與先前相同），結束碼為 2。

`-o/--output` 與 `--markdown-output` 每一條結束路徑都會寫（[#3089](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3089)），例外如下：在檢查輸出路徑之前就結束的參數錯誤（`--lookback` 不可用、`--tenant` 缺參數或不合法、沒有變更來源、給了已移除的 `--git-diff`），以及輸出路徑本身寫不進去；另外，未捕捉的例外（rc 2，[#3090](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3090)）與通過檢查之後才發生的寫入失敗也不保證寫出。結束碼為 2 時不要讀輸出檔：其中可能是上一次執行留下的內容。`-o` 與 `--markdown-output` 指向同一個檔時，後寫的 Markdown 會蓋掉 JSON。`-o` 寫的是完整報告，或 `skipped`／`no_changes`／`caller_error` 的未回測報告；結束碼不是 2 時，它就是這次 `--json` 印的同一份 JSON（結束碼 2 時 `--json` 的 stdout 為空，`query_error` 除外，[#3617](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3617)）。沒有回測時，`--markdown-output` 寫一段簡短說明，標題與完整報告相同，內文為 `Backtest not run: <原因>`，原因是 Prometheus 不可用、沒有門檻變更，或 ``caller error `<reason>` ``；有 custom-alert recipe 變更的租戶時，照舊在後面接上 recipe 區塊。先前只有完整報告那條路徑會寫 `-o`；`--skip-if-unavailable` 與沒有變更這兩條，只在有 recipe 租戶時才寫 markdown。CI 以檔案是否非空決定要不要更新 PR 留言，所以留言會停在上一次的結果。

**範例**

```bash
# 目錄比對模式
da-tools backtest --config-dir ./conf.d-new --baseline ./conf.d-old --lookback 7d
```

**結束碼**

| 代碼 | 說明 |
|------|------|
| `0` | 成功 |
| `1` | 至少一項門檻變更被評為 HIGH 風險（合併前先審閱），且沒有任何一筆 `query_error`；Prometheus 連不上、有變更查詢失敗都不是 1，見下列 |
| `2` | 呼叫端錯誤：Prometheus 連不上且沒帶 `--skip-if-unavailable`；`--lookback` 供了但不可用（不符合 `<數字><d\|h\|m>`，#1625）；給了已移除的 `--git-diff`（不論與哪個其他合法旗標一起給；訊息寫明改用的指令，[#3111](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3111)）；`-o/--output`／`--markdown-output` 指到的輸出路徑寫不進去（#1641）——參數檢查之後、讀 conf.d／observed-map 與查 Prometheus 之前先檢查（父目錄不存在、不是目錄或不可寫，或路徑本身是目錄、是不可寫的檔），帶 `--skip-if-unavailable`、沒有門檻變更時也一樣（[#3089](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3089)；先前這兩種情況回 0 且不寫檔）；conf.d 檔案內容讀不到（不是 UTF-8 或不是合法 YAML；訊息指名哪一檔，#1654）；`--config-dir` 沒給 `--baseline`（`reason` 為 `baseline_missing`）；目錄比對模式下找不到 da-guard、da-guard 失敗或過舊、任一棵樹有 exporter 讀不了的檔（帶 `--skip-if-unavailable` 也一樣，`reason` 為 `served_values_unavailable`，#2119；`--config-dir`／`--baseline` 不是可用的目錄、沒有任何 config 檔或判定後被改動，`reason` 見本節開頭，[#3902](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3902)；讀不了的檔先前在 `--config-dir` 那棵是 `conf_file_unreadable`，#3111 起兩棵一律由 da-guard 指名）；observed-map（`metric_observed_map.yaml`）缺檔、讀不了、沒有 key 或有型別不對的條目（帶 `--skip-if-unavailable` 也一樣；`-o` 的 `reason` 為 `observed_map_unavailable`，#3017）；`--tenant` 缺 `--metric` 或缺新舊值、沒有指定變更來源（帶 `--skip-if-unavailable` 也一樣，#3059）；`--tenant` 不是合法的租戶 id（ADR-202 的 DNS-1123 label：小寫英數與 `-`，1–63 字元，首尾須為英數；帶 `--skip-if-unavailable` 也一樣，[#3066](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3066)——先前 `a"b` 會組出不合法的 PromQL、回 0）；任何一筆變更 `query_error`——優先於 HIGH 的 1，帶 `--skip-if-unavailable` 也一樣，因為 Prometheus 連得上（#3059）。結束碼 2 時 `--json` 的 stdout 為空、原因只在 stderr（⚠️ Breaking，[#3617](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3617)：先前輸出 `caller_error` envelope）；唯一例外是有量到東西的 `query_error`——至少一筆變更量成，或某筆 `query_error` 的變更裡有叢集量成（多叢集，#1200）：這是部分答案，輸出完整報告（`status: "partial"`），已量到的變更與叢集照列；每一筆都 `query_error`、而且沒有任何叢集量成時什麼都沒回答，stdout 同樣為空、stderr 寫 `nothing was answered: <每筆租戶與 metric>`，`-o` 仍寫入那份報告 |

---

#### cutover

切換一個租戶用 `da-tools migrate` 搬過來的規則：停止比對 Job、在 conf.d 的租戶檔寫入 `_routing_migrated: active`、依序印出剩下要由人做的事，最後確認租戶的閾值指標存在。

**用途**：影子比對一致之後的切換，完整流程見[影子比對與切換](shadow-monitoring-sop.md)。⚠️ v2.9.0 映像仍是舊行為：沒有 `--config-dir`，會刪除 `prometheus-rules-old` ConfigMap（裡面其他租戶的舊規則也會一起消失），而且不會切換路由 <!-- image-caveat: v2.9.0 -->

conf.d 上有 da-guard 驗證會點名的路徑時，本工具在任何步驟之前以 `2` 拒絕、逐條點名（[共用的拒絕](#confd-refusal)）。

**語法**

```bash
da-tools cutover --readiness-json <FILE> --tenant <name> --config-dir <DIR> [options]
```

**必需參數**

| 參數 | 說明 |
|------|------|
| `--readiness-json <FILE>` | `validate_migration --auto-detect-convergence` 產出的 `cutover-readiness.json` |
| `--tenant <NAME>` | 要切換的 Tenant ID（寫 conf.d 與切換後的健康檢查） |
| `--config-dir <DIR>` | conf.d 根目錄（經 da-guard 讀寫）：第 2 步把 `_routing_migrated: active` 寫進這個租戶自己的檔。要給 `generate-routes` 讀的那個根目錄，不是它底下的子目錄。不存在、不是目錄、da-guard 列不出、或裡面沒有任何設定檔時，任何步驟之前以結束碼 2 點名這個旗標 |

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--dry-run` | 印出會執行的 `kubectl` 命令與第 2 步會寫的檔，不做任何變更、不寫檔 | false |
| `--force` | readiness JSON 的 `ready` 為 false 也照樣切換；`--readiness-json` 仍然必填 | false |
| `--namespace <NS>` | K8s namespace；第 3 步印出的 `generate-routes` 指令也帶這個值 | `monitoring` |
| `--json-output` | 另在 stdout 印一份 JSON 報告 | false |
| `--prometheus <URL>` | Prometheus Query API URL。沒給這個旗標時，工具在要查 Prometheus 時才讀 `$PROMETHEUS_URL`（並檢查） | `$PROMETHEUS_URL`，否則 `http://localhost:9090` |

**自動化步驟**

0. 讀 readiness JSON：缺欄位、租戶不是 `--tenant`、或讀不到即中止；`ready` 為 false 時中止（除非 `--force`）。接著找第 2 步要寫的檔，並以 `da-guard write --dry-run` 先判一次那筆寫入：找不到、不只一個、或被拒都在任何步驟之前以結束碼 2 中止（見下方）
1. `kubectl delete job shadow-monitor`；沒有這個 Job 時印出「沒有東西要停」並繼續
2. 在宣告該租戶的租戶檔寫入 `tenants.<tenant>._routing_migrated: active`（經 `da-guard write`，[ADR-203](adr/203-conf-d-is-parsed-once.md) §2：只有 Go 寫 conf.d；檔裡其他內容與註解不動）。已經是 `active` 時不寫，照樣成功——但先確認樹還是判定時那一棵（第 1 步跑的期間檔可能被改）。樹在判定之後被改了：什麼都不寫，本步以結束碼 2 失敗，已跑完的步驟照樣列在報告（`--json-output` 的 `steps_completed`）
3. 不碰叢集：在 stderr 依序印出剩下要由人做的三件事，這一步永遠成功。指令裡的路徑與 namespace 經 shell 引號處理，可直接貼上
   - a. 重跑 `da-tools generate-routes --config-dir <DIR> --apply --namespace <NS>`（GitOps 改用 `--output-configmap … -o <file>` 再提交）。在這之前，該租戶的 migrated 告警仍送往 `migrated-alerts-shadow`
   - b. 確認有一則 migrated 告警送到租戶的 receiver
   - c. 之後才移除這個租戶的舊規則。先移除的話，到 a 生效前沒有人會收到通知
4. 查詢 `count(user_threshold{tenant="<tenant>"})`，確認租戶的閾值指標存在

**寫哪個檔**：產生器先合併根目錄平台檔（`_` 開頭）的 `tenants:`、再以租戶自己的檔逐鍵覆蓋，所以寫租戶自己的檔一定生效；平台檔不被修改。下列情況是結束碼 2、點名原因、什麼都不寫也不跑任何 `kubectl`：沒有任何租戶檔宣告這個租戶（只在平台檔的 `tenants:` 出現也算——平台檔不能宣告租戶）；兩個以上的檔宣告它（exporter 拒收這種樹）；有 parse-tree 讀不了、可能宣告它的路徑；`da-guard write` 拒絕這筆寫入（例如 `tenants.<tenant>` 不是 mapping）。前三種的失敗步驟是 `locate_tenant_file`，最後一種是 `judge_confd_write`，訊息以 `--config-dir <DIR>: <檔>` 起頭。

工具不會移除舊規則，也沒有回退選項。完整順序與回退見[影子比對與切換](shadow-monitoring-sop.md#4-切換)。

**範例**

```bash
da-tools cutover --readiness-json cutover-readiness.json --tenant db-a --config-dir conf.d --dry-run
da-tools cutover --readiness-json cutover-readiness.json --tenant db-a --config-dir conf.d
da-tools cutover --readiness-json cutover-readiness.json --tenant db-a --config-dir conf.d --force
# 第 3 步印出的指令：重新產生路由，db-a 的 migrated 告警才離開 migrated-alerts-shadow
da-tools generate-routes --config-dir conf.d --apply --namespace monitoring
```

**結束碼**

| 代碼 | 說明 |
|------|------|
| `0` | 切換成功 |
| `1` | readiness 顯示未就緒（沒帶 `--force`），或某個切換步驟失敗：叢集回答了、但拒絕這一步（`kubectl` 印出 `Error from server …`：admission webhook 或 ValidatingAdmissionPolicy 的拒絕——即使是 403（以 `reason: Unauthorized` 拒絕的 VAP 除外：`kubectl` 把它印成 `You must be logged in`，與憑證被拒分不出來，是 `2`）——與 5xx，含負載平衡器回的 5xx 頁面；某個 API 群組的 discovery 失敗，`kubectl` 印 `the server doesn't have a resource type …`，也算叢集的回答；`Reason:` 是 `kubectl` 的整段 stderr，多行的 violation 都在，credential plugin 轉印的行也照留），或第 4 步沒找到這個租戶的閾值指標 |
| `2` | 呼叫端錯誤：缺必填參數、readiness JSON 不存在、讀不了（不是 UTF-8、不是合法 JSON、頂層不是物件——任何步驟執行之前就以一行點名 `--readiness-json` 與路徑，`--json-output` 時 stdout 為空，[#3445](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3445)）或缺欄位；`--config-dir` 不能用，或第 2 步要寫的檔選不出、寫入被拒（見上方「寫哪個檔」，任何步驟之前；第 2 步真正寫入時才被拒也是 2，已完成的步驟照列）；沒有可用的 da-guard；Prometheus 連不到或回應格式不對、`kubectl` 不在 PATH、在 PATH 上但起不來（沒有執行權限、`Exec format error`、`#!` 直譯器不存在；先前是 traceback）或 30 秒內沒結束——失敗訊息點名是哪個 `kubectl` 指令，已完成的步驟照列（`steps_completed`），逾時或被 signal 中止的那一步可能已送達叢集（`kubectl` 被 signal 中止先前是結束碼 `1`，現在是 `2`）（[#3539](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3539)）；`kubectl` 失敗、但沒印出叢集的回答（`Error from server …`）——連不上叢集（含 DNS、TLS、逾時；連線在請求送出後才斷時，這一步可能已套用）、憑證不被接受或 credential plugin 失敗、沒裝，kubeconfig 不能用（context 不存在、檔案解析不了、憑證／URL／token 檔壞了、仍用已移除的 `auth-provider`）——或叢集回答的是 RBAC 拒絕這個身分（authorizer 的 `… is forbidden: User "…" cannot …`），先前是 `1`，`Reason:` 前面加上是哪一類，第一步就如此時 `--json-output` 的 stdout 為空（[#4621](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4621)）。回應格式不對先前依形狀而異：`status` 不是 `success` 被當成「沒有閾值指標」、rc 1；計數是 `NaN` 或缺 `resultType` 被當成通過、rc 0；`data: null` crash（[#3133](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3133)） |

---

#### shadow-verify

Shadow Monitoring 就緒度與收斂性三階段驗證。

**用途**：啟動 Shadow Monitoring 前的 preflight 檢查、運行中的 runtime 健檢、切換前的 convergence 評估。

**語法**

```bash
da-tools shadow-verify <phase> [options]
```

**必需參數**

| 參數 | 說明 | 可選值 |
|------|------|--------|
| `<phase>` | 驗證階段 | `preflight` / `runtime` / `convergence` / `all` |

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--mapping <FILE>` | `migrate-rule` 寫的遷移對照 `.migration/mapping/<租戶>.yaml`（preflight 用）。prefix-mapping、不是 `migrate-rule` 寫的形狀、沒有任何可比的告警時，該項 FAIL、結束碼 2（[#4227](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4227)；零比對組先前判 pass） | （無） |
| `--report-csv <FILE>` | `validate` 產出的 validation-report.csv 路徑（runtime/convergence 用）。表頭必須正好是 `validate` 寫出的那 9 欄（`Kind,Rule,Tenant,State,Labels,Legacy,Migrated,Status,Timestamp`，同一份定義；數值比對時代的舊表頭同樣拒收，#4227），至少一筆資料列，每列欄數相同、`Timestamp` 為 `YYYY-MM-DD HH:MM:SS`（UTC）；否則結束碼 2、點名旗標與路徑。⚠️ 先前空檔、只有表頭、別的工具的 CSV、欄位過多的列、時間格式錯都讀成「沒有 mismatch」，`runtime` 判 PASS、`convergence` 的 7 天檢查只給 warn，結束碼 0；欄位過少的列是 traceback（結束碼 2）（[#3662](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3662)） | （無） |
| `--readiness-json <FILE>` | cutover-readiness.json 路徑（convergence 用） | （無） |
| `--prometheus <URL>` | Prometheus Query API URL | `http://localhost:9090` |
| `--alertmanager <URL>` | Alertmanager API URL。明確給了卻讀不到（連不上、回錯或回應格式不對）時 shadow 路由那一項 FAIL、結束碼 2；不給時讀預設值，讀不到照舊 skip（[#3133](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3133)）。回應格式不對包含缺 `config` 或 `config.original`（AM v2 API 必填）：這種回答先前被當成空設定、報 warn、結束碼 0。讀到的設定裡沒有 receiver `migrated-alerts-shadow`（`generate-routes` 產生的影子路由，#4277）時那一項是 warn | `http://localhost:9093` |
| `--json` | JSON 結構化輸出（CI 用） | false |

**三階段檢查內容**

| 階段 | 檢查項目 |
|------|----------|
| `preflight` | 遷移對照可讀且有可比的告警、對照裡的告警已以該租戶的 migrated 規則載入、AM 設定裡有影子 receiver |
| `runtime` | Mismatch 計數（含注入選不到資料、規則沒載入）、不可驗列（FAIL）、tenant 覆蓋率、三態模式一致性 |
| `convergence` | cutover-readiness 評估（欄位不齊即結束碼 2）、7 天內沒有 mismatch 或不可驗列 |

**範例**

```bash
da-tools shadow-verify preflight --mapping migration_output/.migration/mapping/tenant-x.yaml
da-tools shadow-verify runtime --report-csv validation_output/validation-report.csv
da-tools shadow-verify convergence --report-csv validation_output/validation-report.csv --readiness-json validation_output/cutover-readiness.json
da-tools shadow-verify all --mapping mapping.yaml --report-csv report.csv --json
```

**結束碼**

| 代碼 | 說明 |
|------|------|
| `0` | 所有檢查通過 |
| `1` | 一項或多項檢查失敗 |
| `2` | 呼叫端錯誤：`preflight`（含 `all`）或 `runtime`（含 `all`）的 Prometheus 連不上、查詢失敗、回應格式不對或計數不是有限數字（該項檢查同樣列為 FAIL，但結束碼是 2 不是 1），或 argparse 拒絕的參數。所選階段要讀的 `--mapping`（`preflight`）、`--report-csv`（`runtime`、`convergence`）、`--readiness-json`（`convergence`）不存在、不是一般檔、是 symlink 迴圈、打不開，或內容讀不了時，也是 2：任何階段執行之前就一次點名每一個——內容讀不了是指不是 UTF-8（三者皆然；`--report-csv` 先前是 traceback）、不是合法 YAML／JSON／CSV、頂層不是 mapping／物件、`--report-csv` 不是 `validate` 的 report（見選項表）（`--mapping` 空檔亦同：⚠️ 先前 `preflight` 讀成 0 組、PASS、結束碼 0，[#3445](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3445)）（`--json` 時 stdout 為空（[#3558](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3558)））。⚠️ **行為變更**（[#3392](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3392)）：先前 `--mapping` 不存在列為 FAIL、結束碼 1；`--report-csv`／`--readiness-json` 不存在則略過該項分析，仍是 `Overall: PASS`、結束碼 0。沒給（含 `''`）的旗標照舊略過該項；所選階段不讀的旗標不判定。`runtime` 的維護／靜默模式查詢失敗先前不產生檢查項，結果是 `Overall: PASS`、結束碼 0（[#3133](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3133)）。`--alertmanager` 明確給了卻讀不到（連不上、回錯或回應格式不對）也是 2；沒給時讀預設值，讀不到那一項仍是 skip |

---

### Operate — 日常健康檢查、噪音治理、容量預測

#### check-alert

查詢特定 alert 在某個 tenant 上的狀態。

**用途**：BYOP 整合驗證、debug alert 狀態。

**語法**

```bash
da-tools check-alert <alert_name> <tenant> [options]
```

**必需參數**

| 參數 | 說明 | 範例 |
|------|------|------|
| `<alert_name>` | Alert 名稱 | `MariaDBHighConnections` |
| `<tenant>` | Tenant ID | `db-a` |

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--prometheus <URL>` | Prometheus Query API URL。沒給這個旗標時，工具在要查 Prometheus 時才讀 `$PROMETHEUS_URL`（並檢查） | `$PROMETHEUS_URL`，否則 `http://localhost:9090` |
| `--json` | JSON 輸出。本來就只輸出 JSON，接受這個旗標只為相容 | true |

**輸出**

JSON 格式，包含 alert 狀態（firing / pending / inactive）。Prometheus 讀不到時結束碼 `2`、stdout 為空、原因只在 stderr（⚠️ Breaking，[#3617](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3617)：先前是 `{"error": …}`）。

```json
{
  "alert": "MariaDBHighConnections",
  "tenant": "db-a",
  "state": "firing",
  "details": [
    {
      "state": "firing",
      "activeAt": "2026-03-12T10:30:00Z"
    }
  ]
}
```

**範例**

```bash
da-tools check-alert MariaDBHighConnections db-a
```

**結束碼**

| 代碼 | 說明 |
|------|------|
| `0` | 成功（任何狀態） |
| `1` | 只有未捕捉例外（traceback）會回 1——本命令沒有 violation 出口（inactive／pending／firing 都是 0） | <!-- datools-cmd-ignore: 只有 traceback 回 1，沒有出口可追 -->
| `2` | 呼叫端錯誤：Prometheus API 連不上、回錯或回應格式不對（stdout 印 `{"error": ...}` JSON），或 argparse 拒絕的參數。回應格式不對指缺 `data`、`alerts` 不是陣列、label 值不是字串；缺 `data` 先前被報成 `inactive`、rc 0（[#3133](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3133)） |

---

#### diagnose

對單一 tenant 執行健康檢查：MariaDB Pod 狀態、exporter 的 `mysql_up`、運營模式（維護／靜音），以及給了 `--config-dir` 時的 profile 與繼承鏈。

給了 `--config-dir`、而那個 conf.d 上有 da-guard 驗證會點名的路徑時，本工具在任何檢查之前以 `2` 拒絕、逐條點名（[共用的拒絕](#confd-refusal)，[#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206)）。

**用途**：切換後或排查時快速確認單一租戶。⚠️ Pod 與 exporter 兩項是為 MariaDB 寫的：Pod 檢查查租戶 exporter 被抓取到的 namespace 裡 `app=mariadb` 的 Pod（見下方「Pod 在哪個 namespace」；需要 `kubectl` 與叢集存取權，da-tools 映像不含 `kubectl`），exporter 檢查查 `min by(tenant, namespace, pod, da_cluster) (mysql_up{job="tenant-exporters",tenant="<tenant>"})`，逐叢集判定（見下方「多叢集的租戶」）。工具先從 Prometheus 的 `tenant_expected_exporter{tenant="<tenant>"}` 讀租戶宣告的 exporter 種類（`pack` label；租戶在 `_expected_exporters` 宣告了才有這條 series）。只有宣告的種類含 `mariadb` 時才跑這兩項；其他種類或沒宣告的租戶，兩項列在輸出的 `skipped` 並附原因，`status` 是 `unchecked`，不是 `healthy` 也不是 `error`。所以沒宣告的 MariaDB 租戶也不會做這兩項檢查；要檢查就在 `_expected_exporters` 宣告 `mariadb`。⚠️ v2.9.0 映像還是舊行為：不看租戶宣告了什麼，非 MariaDB 租戶一律回 `status: error`（`Pod not found`）。 <!-- image-caveat: v2.9.0 -->

**語法**

```bash
da-tools diagnose <tenant> [options]
```

**必需參數**

| 參數 | 說明 | 範例 |
|------|------|------|
| `<tenant>` | Tenant ID | `db-a` |

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--config-dir <PATH>` | 租戶配置目錄；給了才查 profile 與繼承鏈。給了就必須是目錄、且樹裡有這個租戶，否則結束碼 `2`（見結束碼表） | （無） |
| `--show-inheritance` | 只印完整的繼承鏈解析（需要 `--config-dir`） | false |
| `--cluster <DA_CLUSTER>` | 目前 kubectl context 是哪個叢集（`da_cluster` 值）。跨多個叢集的租戶只有給了它才做 Pod 檢查；`mariadb` 租戶的值必須是它序列或宣告裡的叢集，否則結束碼 `2`（見下方「多叢集的租戶」） | （無） |
| `--json` | JSON 輸出。本來就只輸出 JSON，接受這個旗標只為相容 | true |
| `--prometheus <URL>` | Prometheus Query API URL。沒給這個旗標時，工具在要查 Prometheus 時才讀 `$PROMETHEUS_URL`（並檢查） | `$PROMETHEUS_URL`，否則 `http://localhost:9090` |

**Pod 在哪個 namespace**（[#4763](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4763)）：沒有指定 namespace 的選項，namespace 取自 exporter 檢查那條查詢回來的 `namespace` label——`tenant-exporters` job 必須把 target 的 namespace 寫進 `namespace`（抓取契約 `TENANT-NAMESPACE`）。所以 N:1 租戶的每個 namespace 都會查；exporter 是 sidecar 時，`pod` label 指名的 Pod 就是要看的 MariaDB Pod，同一 namespace 裡別的租戶的 Pod 不算進來；`pod` 對不上任何 `app=mariadb` Pod（exporter 是獨立的 Deployment）或沒有 `pod` label 時，只在與租戶同名的 namespace 看全部的 `app=mariadb` Pod（那裡的都是這個租戶的）；其他 namespace 可能是共用的，不拿別的租戶的 Pod 頂替，那個 namespace 算沒有 Pod，log 也不讀那裡的 `deploy/mariadb`（所以抓取契約也要求 `pod`：`TENANT-POD`）。多個 Pod 時，有一個不是 Running 就回報它的狀態，不因別的 namespace 沒有 Pod 而略過；全部 Running 時，exporter 被抓到的每個 namespace 都要有 Pod，一個有不能掩蓋另一個沒有（`Pod not found`）；只有單純假設的同名 namespace（見下）可以沒有。多叢集的租戶見下方「多叢集的租戶」：給了 `--cluster` 時只看那個叢集的序列所指的 namespace 與 Pod，別的叢集的不查、也不拿來比對名稱；沒給時不做 Pod 檢查（[#4884](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4884)、[#4891](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4891)）。查詢沒有回任何序列（exporter 目前沒被抓到、或查詢沒得到回答）時照舊查與租戶同名的 namespace；有序列不帶 `namespace`（契約之前寫的抓取設定）時同名 namespace 也一併查。只有這兩種情況會加查同名 namespace；`pod` 對不上不會，所以序列是 `namespace=shared` 時只查 `shared`。namespace 不只是租戶同名那一個、或有序列不帶 `namespace` 時，有問題的輸出多一個 `pod_namespaces`：`{"namespaces": [...], "from": "scrape"}`，後者的 `from` 是 `tenant name (no namespace label on the exporter's series)`。⚠️ v2.9.0 映像還是舊行為：一律查與租戶同名的 namespace。 <!-- image-caveat: v2.9.0 -->

**輸出**

一份 JSON（兩格縮排；[#3216](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3216) 之前是一行，下列範例為了簡短仍寫成一行）。健康時只有兩個欄位：

```json
{"status": "healthy", "tenant": "db-a"}
```

有問題時列出 `issues` 與最近的錯誤 log：

```json
{"status": "error", "tenant": "db-a", "issues": ["Pod not found", "Prometheus query failed (http://localhost:9090)"], "recent_logs": []}
```

已經有問題、但抓 log 的 `kubectl logs` 在時限內沒回應時，`recent_logs` 是空的並多一個 `recent_logs_error` 說明原因，結束碼照問題本身（[#2968](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2968)）。租戶在維護或靜音模式時多一個 `operational_mode`，模式查詢沒得到回答時它是 `unknown`（[#3133](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3133)）；給了 `--config-dir` 時多 `profile`（有設才出現）與 `inheritance_chain`。跳過 Pod 與 exporter 兩項時多一個 `skipped`：

```json
{"status": "unchecked", "tenant": "db-b", "skipped": [{"check": "pod", "reason": "expected exporters=postgresql; the Pod and exporter checks are written for MariaDB (app=mariadb, mysql_up)"}, {"check": "exporter", "reason": "expected exporters=postgresql; the Pod and exporter checks are written for MariaDB (app=mariadb, mysql_up)"}]}
```

**多叢集的租戶**（[ADR-401](adr/401-multi-cluster-deployment.md)、[#1200](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1200)）：exporter 檢查逐叢集判定，叢集取自 `mysql_up` 序列的 `da_cluster`。只涵蓋 `mariadb` 這一種，規則與 `TenantExporterAbsent` 告警對 `mysql_up` 的判定相同：

- 序列的值不是 1：`issues` 列 `Exporter reports DOWN in <叢集>, … (mysql_up!=1)`，點名叢集；序列不帶 `da_cluster`（直接查抓取 exporter 的那台 Prometheus）時仍是 `Exporter reports DOWN (mysql_up!=1)`。
- 租戶以 `mariadb@<叢集>` 逐叢集宣告時，宣告的叢集沒有帶該 `da_cluster` 的序列就列 `Exporter absent in <叢集>`，結束碼 `1`。一條不帶 `da_cluster` 的序列對每個宣告的叢集都算存在。只寫 `mariadb`（沒宣告叢集）時維持原樣：任何一個叢集有序列就算存在。
- 有逐叢集宣告、或序列來自一個以上的叢集時，輸出多 `exporter_clusters`，每個叢集一筆 `{"cluster", "declared", "state"}`：`state` 是 `up`、`down`、`absent`，或 `unlabelled`（宣告的叢集沒有自己的序列，由不帶 `da_cluster` 的那條序列算作存在）；不帶 `da_cluster` 的那條序列自己的 `cluster` 是 `null`。
- Pod 檢查只看 `kubectl` 目前 context 的那一個叢集，而目前 context 是哪個叢集，工具不從 context 名稱推斷（context 名稱是各人 kubeconfig 自取的，與 `da_cluster` 沒有對應），由 `--cluster <da_cluster>` 告訴它。租戶確實跨叢集時——宣告了兩個以上不同的叢集，或帶 `da_cluster` 的序列來自兩個以上的叢集——沒給 `--cluster` 就不做 Pod 檢查、也不讀 log：輸出多一個 `pod_check`：`{"scope": "current kubectl context only", "cluster": null, "phase": null, "clusters": [...], "note": …}`，不列入 `issues`、不影響結束碼。給了 `--cluster` 時只拿帶這個 `da_cluster`（或不帶 `da_cluster`）的序列決定看哪些 namespace 與 Pod，`pod_check` 是 `{"scope": …, "cluster": "<值>", "phase": …}`，別的叢集有 exporter 的地方列在 `not_looked_at`（`[{"da_cluster": …, "namespace": …}]`）；找不到 Pod 是 `Pod not found`、不是 Running 是 `Pod status is …`，與單叢集相同。`--cluster` 的值必須是租戶序列帶的或宣告裡的叢集，否則結束碼 `2`、stdout 為空（stderr 一行說明）——打錯字不會變成「這裡沒有 Pod」。這項比對只在會做 Pod 檢查的 `mariadb` 租戶上做，而且要讀得到租戶的叢集：exporter 查詢失敗且沒宣告叢集時無從比對，值照收（結束碼仍因查詢失敗是 `2`）。只宣告一個叢集、只有一個叢集的序列、或序列不帶 `da_cluster` 時沒給 `--cluster` 照舊檢查，也沒有 `pod_check`。⚠️ 先前（[#1200](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1200)～#4884）跨叢集的租戶仍做 Pod 檢查、找不到 Pod 時不報，Pod 依名稱比對不分叢集，可能把目前 context 裡同名的 Pod 當成這個租戶的。`batch-diagnose` 沒有 `--cluster`：它的文字報告在這類租戶底下多一行 `` note: tenant in several clusters: Pod check not made (run `diagnose --cluster <da_cluster>` against that cluster's kubectl context) ``；它對點名叢集的 exporter 問題（`Exporter absent in …`、`Exporter reports DOWN in …`）給的建議會寫明要用該叢集的 kubectl context 執行，逐叢集各一條。

```json
{"status": "error", "tenant": "db-a", "issues": ["Exporter absent in edge-a"], "recent_logs": [], "pod_check": {"scope": "current kubectl context only", "cluster": "edge-b", "phase": "Running"}, "exporter_clusters": [{"cluster": "edge-a", "declared": true, "state": "absent"}, {"cluster": "edge-b", "declared": true, "state": "up"}]}
```

維護與靜音模式是租戶一份，federate 上來的多條副本不影響判定。⚠️ v2.9.0 映像還是舊行為：查的是 `mysql_up{instance="<tenant>"}`，不分叢集，也不看逐叢集的宣告。 <!-- image-caveat: v2.9.0 -->

**繼承鏈（`--config-dir`）**：租戶有沒有、綁到哪個 profile、每個 key 來自哪一層取 `da-guard effective`（tenant-api `/effective`），每個值取 exporter 實際送出的（`da-guard served-values`，即 `/metrics`），不再由 Python 重讀 YAML（[#2526](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2526)、[#2547](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2547)）。整棵樹都讀（子目錄的租戶與各層 `_defaults.yaml` 也算）。`--show-inheritance` 的 `resolved` 是 `/metrics` 送出的值（`/metrics` 不送的 key，例如停用或根目錄沒宣告的，顯示 `/effective` 的值）；`chain` 是每個值寫在哪一層、寫了什麼。兩者不同時（例如讀不成數字的 `2024-02-30` 送的是 defaults 的值、`expires:` 已過期）輸出不解釋原因，原因看 `da-guard served-values` 的 stderr。`chain` 每層只列它寫下且勝出的 key（被覆寫的 defaults 不列），根目錄平台檔的 `tenants:` 是自己的一層 `platform`；`profile_name` 是 exporter 實際綁上的 profile，引用了不存在的 profile 時為 `null` 並在 stderr 說明；`declared` 仍是根目錄 `_defaults.yaml` 的 `optional_overrides:`（只取名稱原文）。tree 裡沒有這個租戶時結束碼 2（stderr 一行 `ERROR: no tenant …`，`--json` 時 stdout 為空），與 tenant-api `/effective` 對未知租戶回 404 同義（[#1524](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1524)；先前印 `{"error": ...}`、結束碼 0）。⚠️ v2.9.0 映像仍是舊行為：`--config-dir` 不存在、不是目錄或樹裡沒有該租戶都回 0。 <!-- image-caveat: v2.9.0 --> 需要 da-guard（映像內建；repo 內 `make da-guard-build`）；找不到 da-guard、exporter 丟掉或讀不到某個檔、或 da-guard 失敗（含 served-values 拒收整棵樹、或兩份輸出的租戶對不上）時，不給部分答案，結束碼 2 並轉出 da-guard 的 stderr。⚠️ v2.9.0 映像仍以 Python 讀 conf.d、不需要 da-guard。 <!-- image-caveat: v2.9.0 -->

**範例**

```bash
da-tools diagnose db-a --config-dir ./conf.d
```

**結束碼**

| 代碼 | 說明 |
|------|------|
| `0` | `status: healthy`，或 `status: unchecked`（Pod 與 exporter 兩項被跳過，其餘沒有問題） |
| `1` | `status: error`：Pod 不在或不是 Running、`mysql_up` 不是 1、宣告的叢集沒有 exporter 在回報（`Exporter absent in <叢集>`） |
| `2` | 呼叫端錯誤：參數錯誤（缺 tenant，或 `--show-inheritance` 沒配 `--config-dir`）；Prometheus 查詢失敗，含維護／靜默模式的查詢（後者先前被當成 `normal`、結束碼 `0`，此時 `operational_mode` 為 `unknown`，[#3133](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3133)）（輸出仍是 `status: error` 的 JSON，`issues` 含 `Prometheus query failed`，與其他問題並存時也回 2）；要跑 Pod 檢查但環境裡沒有 `kubectl`，或 `kubectl` 在時限內沒回應（每次上限 120 秒；兩者都是 stderr 一行說明，[#2968](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2968)）；`--config-dir` 不存在、不是目錄（含空字串）或進不去，在任何查詢之前就停（[#1524](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1524)；先前結束碼 0，且 `check` 模式的輸出與沒給 `--config-dir` 相同）；樹裡沒有這個租戶；給了 `--config-dir` 而找不到 da-guard、exporter 丟掉或讀不到某個檔、或 da-guard 失敗（stderr 一行 `ERROR:` 加 da-guard 的 stderr）。stdout 依情況而定：缺 tenant 由 argparse 擋下，stdout 是空的；Prometheus 查詢失敗是上述 `status: error` 文件；其餘（`--show-inheritance` 沒配 `--config-dir`、`--config-dir` 不可用、樹裡沒有該租戶、`kubectl` 不在或沒回應、da-guard 這一類）stdout 是空的，原因只在 stderr（[#3558](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3558)；[#3115](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3115)～#3558 之間是一份 `"status": "caller_error"` 的 envelope） |

⚠️ v2.9.0 映像還沒有這套結束碼：`status` 是 `healthy` 或 `error` 都回 `0`，沒有 `kubectl` 時以 Python traceback 結束（rc=1）。用 v2.9.0 時請讀輸出的 `status`。 <!-- image-caveat: v2.9.0 -->

---

#### batch-diagnose

對所有 tenant 執行並行健康檢查。

**用途**：遷移完成後的定期健檢；快速掃描整個平台狀態。

**租戶與繼承鏈從哪裡來**（[#1525](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1525)）：兩種模式都讀 `--namespace` 裡 threshold-exporter 的 Deployment（`--deployment`）以 `config` volume 掛成 conf.d 的 ConfigMap——單一 ConfigMap，或 [ADR-207](adr/207-configuration-split-into-immutable-configmaps.md) 的不可變切片（`data` 與 `binaryData` 都算）。讀的是 pod 模板掛載的清單，不是 label：等垃圾回收的舊切片也帶同一個 label，照 label 讀會把舊值一起讀進來（[#4477](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4477)）。需要 `get` 該 Deployment 與這些 ConfigMap 的權限；兩個 ConfigMap 帶同一個 key、或 volume 的形狀不是 ConfigMap 或 projected ConfigMap（`items:` 重映射、`optional`）時結束碼 2、具名。把它們合成一棵暫存樹（path-encoded 的掛載——chart 預設的 `thresholdConfig.pathEncoded`——以 exporter 用的同一個解碼器 `da-guard confd-decode` 解成它服務的樹；Deployment 沒傳 `-config-decode-dir`（`thresholdConfig.pathEncoded=false`）而掛載卻帶 marker 時，exporter 會拒收，本工具也具名拒收、結束碼 2），用 da-guard 一次讀完：租戶清單是 exporter 實際服務的租戶（檔內 `tenants:` 宣告的 id，不是 ConfigMap key 的檔名），檢查有跑完的租戶，輸出都附 `inheritance_chain`（與 `diagnose --config-dir` 相同；逾時或檢查本身出例外的租戶沒有）。exporter 不讀的隱藏名稱 key 會略過並在 stderr 點名。exporter 讀不了的樹（壞檔、同一租戶宣告在兩個檔等）整批結束碼 2，不檢查任何租戶。需要 da-guard（映像內建）。報告依的是 Deployment 現在掛載的內容，不是 exporter 當下載入的版本：單一 ConfigMap 更新後 exporter 要等 kubelet 同步（約一分鐘）才熱載；切片換了清單時，要等 pod 換版完成。⚠️ v2.9.0 映像仍以 key 名推租戶、不附繼承鏈，`--tenants` 模式不讀 ConfigMap。 <!-- image-caveat: v2.9.0 -->

**語法**

```bash
da-tools batch-diagnose [options]
```

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--tenants <LIST>` | 逗號分隔租戶列表，每個都必須是 ConfigMap 宣告的租戶，否則結束碼 2（stderr 逐一點名，`--json` 時 stdout 為空）；不指定則檢查 ConfigMap 的全部租戶 | （全部） |
| `--workers <N>` | 並行診斷執行緒數 | `5` |
| `--timeout <SEC>` | 單一租戶檢查的期限（秒）：到期仍未完成的租戶記為 `error`（`timed out after …s`），整批不再等它。須大於 0、可帶小數。預設值大於 diagnose 最多 4 次 Prometheus 查詢（每次 10 秒上限）的總和，Prometheus 卡住時仍能回報具體原因（[#2954](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2954)）。期限也傳到檢查裡的每次呼叫：`kubectl` 在期限前稍早（`min(0.5 秒, --timeout/4)`）被終止，不會在整批結束後留下行程（`--timeout` 很短（低於約 0.5 秒）或機器負載高時不保證）；期限已過就不再啟動 `kubectl` 或送出 Prometheus 查詢（[#2968](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2968)） | `60` |
| `-o, --output <FILE>` | 另把 JSON 報告寫到檔案；stdout 照樣印報告。`-`、空值與本次 stdout 已在寫的檔（如 `/dev/stdout`）是結束碼 `2`（stdout 已印報告；要名為 `-` 的檔請給 `./-`）；權限 `0600`，只對自己擁有的一般檔設定（[#3107](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3107)） | （無） |
| `--json` | stdout 只印 JSON，不印文字報告 | false |
| `--dry-run` | 僅列出租戶，不執行檢查 | false |
| `--namespace <NS>` | threshold-exporter 與它 conf.d ConfigMap 所在的 namespace | `monitoring` |
| `--deployment <NAME>` | threshold-exporter 的 Deployment：讀它 `config` volume 掛載的 ConfigMap | `threshold-exporter` |
| `--prometheus <URL>` | Prometheus Query API URL。沒給這個旗標時，工具在要查 Prometheus 時才讀 `$PROMETHEUS_URL`（並檢查） | `$PROMETHEUS_URL`，否則 `http://localhost:9090` |

**輸出**

JSON 格式統一報告，包含所有租戶的檢查結果摘要。`unchecked` 的租戶另計在 `unchecked_count`，不算進 `healthy_count` 也不算進 `issue_count`；`health_score` 的分母只算有檢查的租戶，全部都是 `unchecked` 時為 `null`。文字報告另列一段 `Unchecked Tenants` 並附跳過原因。⚠️ v2.9.0 映像沒有 `unchecked` 這個狀態與欄位。 <!-- image-caveat: v2.9.0 -->

**範例**

```bash
da-tools batch-diagnose --workers 10
da-tools batch-diagnose --tenants db-a,db-b,db-c --output report.json
```

**結束碼**

| 代碼 | 說明 |
|------|------|
| `0` | 所有租戶都是 `healthy` 或 `unchecked`（含 `--dry-run`） |
| `1` | 一個或多個租戶檢查失敗（看輸出裡各租戶的 `status` 與 `issues`） |
| `2` | 呼叫端錯誤：參數錯誤（含 `--workers` 小於 1、`--timeout` 不大於 0）、任一租戶的 Prometheus 查詢失敗、缺少 `kubectl` 或 `kubectl` 在時限內沒回應，或在 `--timeout` 內沒檢查完（優先於 `1`，與單跑 `diagnose` 一致），或 `-o/--output` 指到的輸出路徑寫不進去（#1641）；讀不到 ConfigMap（kubectl 沒有回答或 ConfigMap 不存在）、key 不是可掛載的檔名或 `binaryData` 不是 base64、exporter 讀不了那棵樹（共用的拒絕或 da-guard served-values 失敗），或 `--tenants` 有 ConfigMap 沒有的租戶——這幾種在任何租戶檢查之前就停，原因只在 stderr 的 `ERROR:` 行，`--json` 時 stdout 為空（[#1525](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1525)） |

⚠️ v2.9.0 映像還沒有這套結束碼：租戶檢查失敗與 Prometheus 查詢失敗都回 `0`。用 v2.9.0 時請讀輸出裡各租戶的 `status`。 <!-- image-caveat: v2.9.0 -->

---

#### alert-quality

分析 Prometheus 的 `ALERTS` 歷史，識別問題告警。品質指標 Noise / Stale / Latency、三級評分（GOOD / WARN / BAD）、per-tenant 加權分數。⚠️ **行為變更（[#3212](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3212)）**：Suppression 這一維與 `--alertmanager` 旗標移除——它從來沒量對過（Alertmanager v2 的 `filter` 比對 label，`alertstate=suppressed` 永遠回空；分子是當下告警筆數、分母是 `--period` 的樣本點數），沒有任何來源能回答期間內、分租戶的抑制比例。帶 `--alertmanager` 的呼叫結束碼 `0` → `2`（argparse 未知旗標）；JSON 每筆告警少 `suppressed_count`、`suppression_ratio`、`suppression_grade`；分數不變（對真的 Alertmanager 這一維本來恆為 GOOD）。

**用法**

```bash
da-tools alert-quality --prometheus <URL> [--period <DURATION>] [--tenant <NAME>] [--json] [--markdown] [--ci] [--min-score <N>]
```

**參數**

| 參數 | 說明 | 預設值 |
|------|------|--------|
| `--prometheus` | Prometheus URL。沒給時用 `$PROMETHEUS_URL`，否則 `http://localhost:9090`（先前必填，⚠️ Breaking，[#3528](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3528)） | `$PROMETHEUS_URL`，否則 `http://localhost:9090` |
| `--period` | 分析期間 | `30d` |
| `--tenant` | 篩選特定 tenant | 全部 |
| `--json` | JSON 輸出 | - |
| `--markdown` | Markdown 輸出 | - |
| `--ci` | CI 模式：任何 BAD 告警時 exit 1 | - |
| `--min-score` | CI 最低分數閾值 | `0` |

**範例**

```bash
# 基本品質報告
da-tools alert-quality --prometheus http://prometheus:9090

# 特定 tenant，Markdown 輸出
da-tools alert-quality --prometheus http://prometheus:9090 --tenant db-a --markdown

# CI gate（低於 60 分 fail）
da-tools alert-quality --prometheus http://prometheus:9090 --ci --min-score 60
```

**結束碼**

| 代碼 | 說明 |
|------|------|
| `0` | 成功（CI 模式：所有告警品質達標） |
| `1` | CI 模式：有 BAD 告警或分數低於閾值 |
| `2` | 呼叫端錯誤：`--period` 解析不出、`--tenant` 含英數／底線／連字號以外的字元，或 argparse 拒絕的參數（含不可用的 `--prometheus`）；以及 Prometheus 的 `ALERTS` 查詢失敗（連不上、HTTP 非 2xx、`status` 非 success、回應無法解析——HTTP 200 但非 JSON 或非物件，例如 proxy 回 HTML；不論有無 `--ci`，#3065，之前當成沒有資料、rc 0；回 `success` 但形狀不是 matrix，例如缺 `data`、某一列既沒有 `values` 也沒有 `histograms`，[#3074](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3074)，之前缺 `data`／列既沒有 `values` 也沒有 `histograms` 時 rc 0）——此時不印報告，stderr 帶 `Error: Prometheus query failed: <原文>`；`--json` 時 stdout 為空、原文只在 stderr（⚠️ Breaking，[#3617](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3617)：先前印 `{"status": "caller_error", "reason": "prometheus_query_error", ...}`，其餘鍵歸零）。`da-tools alert-quality --prometheus <URL> --json \| jq '.status // "ok"'` 可分辨 |

**樣本值**（[#3213](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3213)）：`ALERTS` 的每個樣本值由 lib 讀一次。讀不懂的值（例如 `"abc"`，或不是字串）視為回應格式錯誤，結束碼 `2`（`prometheus_query_error`）。`+Inf`／`-Inf`／`NaN` 不算任何狀態，不計入評估；丟掉的數量寫在 `--json` 的 `summary.non_finite_samples_dropped`（每筆告警另有同名欄位），文字報告也會印一行。

---

#### alert-correlate

分析 Alertmanager 告警並進行時間窗口聚類，計算關聯分數並推斷根因。支援線上（Prometheus API）和離線（JSON 檔案）兩種模式。

**用法**

```bash
da-tools alert-correlate --prometheus <URL> [--alertmanager <URL>] [--window <DURATION>] [--lookback <DURATION>] [--min-score <FLOAT>] [--json] [--markdown] [--ci]
da-tools alert-correlate --input <FILE> [--window <DURATION>] [--min-score <FLOAT>] [--json]
```

**參數**

| 參數 | 說明 | 預設值 |
|------|------|--------|
| `--prometheus <URL>` | Prometheus 端點（線上模式） | `$PROMETHEUS_URL` |
| `--alertmanager <URL>` | Alertmanager 端點。給了就讀它，讀不到是結束碼 2；沒給時只在 `--prometheus` 的 port 恰為 `9090` 時推測同主機的 `:9093`（只換 port），推不出來就直接讀 Prometheus 的 `/api/v1/alerts`，stderr 印一行 `NOTICE` | — |
| `-i, --input <FILE>` | 告警 JSON 檔案（離線模式）：告警陣列、`{"data": [...]}`，或原樣存下的 Prometheus `/api/v1/alerts` 回應（`{"data": {"alerts": [...]}}`） | — |
| `--window <DURATION>` | 時間窗口大小（Prometheus duration，如 `5m`）。⚠️ 純數字**解不出來**（`10` → `None`），必須帶單位 | `5m` |
| `--lookback <DURATION>` | 只分析這段時間內開始的告警（只套用於線上模式，`--input` 不套用）。解析不出或 ≤ 0 ⇒ 結束碼 2 | `24h` |
| `--min-score <FLOAT>` | 最低關聯分數閾值 | `0.3` |
| `--json` | JSON 輸出 | — |
| `--markdown` | Markdown 報告輸出 | — |
| `--ci` | CI 模式（有 critical 群組時 exit 1） | — |

**範例**

```bash
# 基本用法 — 查詢 Prometheus 當前告警
da-tools alert-correlate --prometheus http://prometheus:9090

# 離線分析 JSON 檔案
da-tools alert-correlate --input alerts.json --window 15

# CI gate — 有 critical 告警群組時失敗
da-tools alert-correlate --prometheus http://prometheus:9090 --ci
```

**結束碼**

| 代碼 | 說明 |
|------|------|
| `0` | 成功（CI 模式：無 critical 告警群組） |
| `1` | CI 模式：存在含 critical 告警的群組（群組至少 2 筆告警；只有一筆 critical 告警時是 0） |
| `2` | 呼叫端錯誤：`--window`／`--lookback` 解析不出或 ≤ 0，或 argparse 拒絕的參數。Prometheus 的 alerts 讀不到（連不上、回錯或回應格式不對）也是 2，先前印 WARN 後以零告警繼續、rc 0（[#3133](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3133)）。`--alertmanager` 給了但讀不到也是 2。沒給時，Alertmanager 的 URL 只在 `--prometheus` 的 port 為 `9090` 時推為同主機 `:9093`，推出來的讀不到時 stderr 印一行 `NOTICE` 並改讀 Prometheus（先前是對整個 URL 字串把 `:9090` 換成 `:9093`，沒有 `:9090` 的 URL 會把 Prometheus 自己當成 Alertmanager）。`--input` 不存在、不是一般檔、打不開，或內容讀不了（不是 UTF-8、不是合法 JSON、頂層既不是告警清單也不是 Alertmanager 回應物件；`data` 既不是告警陣列也不是帶 `alerts` 陣列的物件，或某筆不是物件——先前 `AttributeError` 崩潰）時，stderr 一行點名旗標與路徑（例如 `ERROR: --input /x/a.json: the top level is not a list or a mapping (got a number)`），`--json` 時 stdout 為空。⚠️ **行為變更**（[#3445](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3445)）：頂層是純量先前印 `WARN: No alerts found`、rc 0 |

---

#### cardinality-forecast

分析 per-tenant 時序基數增長趨勢，預測何時觸及上限。使用純 Python 線性回歸（無 numpy 依賴）。

**用法**

```bash
da-tools cardinality-forecast --prometheus <URL> [--lookback <DURATION>] [--limit <N>] [--warn-days <N>] [--tenant <NAME>] [--json] [--markdown] [--ci]
```

**參數**

| 參數 | 說明 | 預設值 |
|------|------|--------|
| `--prometheus` | Prometheus URL。沒給時用 `$PROMETHEUS_URL`，否則 `http://localhost:9090`（先前必填，⚠️ Breaking，[#3528](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3528)） | `$PROMETHEUS_URL`，否則 `http://localhost:9090` |
| `--lookback` | 回溯期間，格式為 `<數字><d\|h\|m\|s>`（如 `30d`／`4h`）。不符合格式或不是正數的值（含裸數字 `30`、空字串、`0s`）⇒ 結束碼 2 並列出接受的格式（#1625；之前會被靜默當成 `30d`） | `30d` |
| `--limit` | 基數上限 | `500` |
| `--warn-days` | 預警天數 | `7` |
| `--tenant` | 篩選特定 tenant | 全部 |
| `--json` | JSON 輸出 | - |
| `--markdown` | Markdown 輸出 | - |
| `--ci` | CI 模式：有 critical 風險時 exit 1 | - |

**範例**

```bash
# 基本預測報告
da-tools cardinality-forecast --prometheus http://prometheus:9090

# 自訂上限與預警天數
da-tools cardinality-forecast --prometheus http://prometheus:9090 --limit 1000 --warn-days 14

# CI gate
da-tools cardinality-forecast --prometheus http://prometheus:9090 --ci
```

**風險等級**

| 等級 | 條件 |
|------|------|
| `critical` | 預測在 `--warn-days` 天內觸頂 |
| `warning` | 趨勢為 growing 但尚未觸及預警 |
| `safe` | 趨勢穩定或下降 |

**結束碼**

| 代碼 | 說明 |
|------|------|
| `0` | 成功（CI 模式：沒有 critical 風險） |
| `1` | CI 模式：有 critical 風險 |
| `2` | 呼叫端錯誤：參數錯誤；或取不到基數資料。兩種在 stderr 上分得開（`--json` 時 stdout 皆為空，⚠️ Breaking，[#3617](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3617)：先前以 `reason` 區分）：Prometheus 查詢失敗（連不上、HTTP 非 2xx、`status` 非 success、回應無法解析——HTTP 200 但非 JSON 或非物件，例如 proxy 回 HTML；或回 `success` 但形狀不是 matrix，例如缺 `data`、某一列既沒有 `values` 也沒有 `histograms`，[#3074](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3074)，之前缺 `data` 時報 `no_cardinality_data`（rc 2），某一列既沒有 `values` 也沒有 `histograms` 時略過該列（rc 0））⇒ stderr 一行 `Error: Prometheus query failed: <原文>`（#3065）；查詢成功但沒有任何 `user_threshold` series ⇒ stderr 一行說明沒有基數資料。`da-tools cardinality-forecast --prometheus <URL> --json \| jq -r '.reason // "ok"'` |

**樣本值**（[#3213](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3213)）：每個樣本值由 lib 讀一次。讀不懂的值是回應格式錯誤，結束碼 `2`（`prometheus_query_error`）。`+Inf`／`-Inf`／`NaN` 不進迴歸；時間戳不是有限數的樣本（伺服器寫成 `Infinity`／`NaN`）同樣不進迴歸（[#3159](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3159)，先前會讓斜率、R² 與觸頂天數成為 NaN）。丟掉的數量寫在 `--json` 的 `summary.non_finite_samples_dropped` 與文字報告；樣本值全是非有限值的租戶不列入，所有租戶都如此時是 `no_cardinality_data`（`2`）；值有限、但時間戳全不是有限數的租戶仍列出，`data_points` 為 `0`。值或時間戳有限、但大到讓迴歸本身溢位時，迴歸結果仍是 NaN：文字報告照印，`--json` 以結束碼 `2` 離開、stdout 為空，stderr 一行點名不能編碼的值（`ERROR: the --json document cannot be written as JSON: <鍵>: nan is not a JSON number`）。

### Tune — 觀測 baseline、推薦閾值、改 conf.d

#### baseline

觀測指標時間序列，計算統計摘要（p50/p90/p95/p99/max），產出閾值建議。

**用途**：新增 DB 實例時取得合理初始閾值；負載測試後決定閾值調整。

**語法**

```bash
da-tools baseline --tenant <name> [options]
```

**必需參數**

| 參數 | 說明 |
|------|------|
| `--tenant <NAME>` | Tenant ID |

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--duration <SEC>` | 觀測時長（正整數秒；`0`、負數、小數回 `2`；小於 `--interval` 時一次都採不到，也回 `2`，`--dry-run` 亦同） | `600` |
| `--interval <SEC>` | 採樣間隔（正整數秒；`0`、負數、小數回 `2`） | `15` |
| `--metrics <LIST>` | 逗號分隔指標清單（空=全部） | （全部） |
| `-o, --output-dir <DIR>` | 輸出目錄；兩個 CSV 都寫在這裡（見下方「輸出」），目錄不存在會建立 | `baseline_output` |
| `--dry-run` | 僅顯示要觀測的指標，不實際採樣 | false |
| `--prometheus <URL>` | Prometheus Query API URL。沒給這個旗標時，工具在要查 Prometheus 時才讀 `$PROMETHEUS_URL`（並檢查） | `$PROMETHEUS_URL`，否則 `http://localhost:9090` |

**輸出**

統計摘要印到 stdout；同時在 `--output-dir` 目錄寫入兩個 CSV：`baseline-<tenant>-timeseries.csv`（原始採樣）與 `baseline-<tenant>-summary.csv`（各行為一個指標：min／max／avg／p50／p90／p95／p99 與建議閾值；有採樣點的查詢沒得到回答時，該列 `note` 寫「查詢失敗 N/M 次，本列不完整」，[#3133](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3133)；有回應但值是 NaN／±Inf 的點不計入統計，`note` 與 stdout 寫「N/M 個採樣點的值是 NaN／±Inf（序列有回應、但值不是數字），未計入統計」，全部如此時不再寫「無有效資料」，[#4618](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4618)）。沒有「輸出到單一檔案」的旗標；`--output` 不是 `--output-dir` 的縮寫，是未識別參數（結束碼 `2`，[#4056](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4056)）。

觀測的指標與建議寫進的租戶 key：

| 指標 | 單位 | 建議寫進 |
|------|------|----------|
| `connections` | 佔 max_connections 的 %（租戶內最滿的 instance） | 對照 `mysql_connection_usage_percent` 的平台預設，不給門檻值（見下） |
| `cpu` | 佔 limit 的 %（租戶內最高的容器） | 對照 `container_cpu` 的平台預設，不給門檻值（見下） |
| `memory` | 佔 limit 的 %（租戶內最高的容器） | 對照 `container_memory` 的平台預設，不給門檻值（見下） |
| `slow_queries` | 每秒（叢集內加總，取最高的叢集） | `mysql_slow_queries_rate`（只有 warning） |
| `disk_io` | KiB/s | 沒有租戶 key：沒有 rule pack 告警讀這個量 |

`cpu`／`memory` 直接用 cAdvisor 用量除以 kube-state-metrics 的 limit，算法與 rule pack 的 `tenant:container_{cpu,memory}_percent:by_container` 相同，需要 kube-state-metrics。沒設 limit（或寫成 0）的容器量不到（rule pack 對這種容器的 CPU 改用 node share，baseline 不涵蓋）；init 容器（含原生 sidecar）的 limit 也算在內。`connections` 是連線使用率（threads_connected ÷ max_connections，與 rule pack 的 `tenant:mysql_connection_usage:percent` 同一算法，#3778）。`connections`／`cpu`／`memory` 都有上界（到 100% 就拒絕新連線、OOMKill 或被節流），所以不用 p95×1.2／p99×1.5 算門檻，那樣 p99 超過約 67% 時會給出永遠不會響的 >100 門檻。改為對照平台預設（取自 scaffold，目前 `mysql_connection_usage_percent` 80、`container_cpu` 80、`container_memory` 85）：p99 低於預設時印「預設可用，不需覆寫」；p99 已達預設時印「照預設會常響」，並附讓 p99 落在預設九成所需的上限倍數（`connections` 是調高 max_connections 或縮小應用端連線池，`cpu`／`memory` 是調高 limit）。其餘指標的建議以 `patch-config <tenant> <key> <值> --config-dir conf.d/` 的寫法印出，沒有租戶 key 的只印觀測值與原因。⚠️ v2.9.0 映像仍是舊行為：`cpu` 是單核 %、`memory` 是 MiB，建議的 key 一律拼成 `mysql_<指標>`（`mysql_connections` 是已退役的絕對連線數 key，#3778），其中 `mysql_memory`／`mysql_disk_io`／`mysql_slow_queries` 沒有任何告警讀，`mysql_cpu` 其實是 threads_running 的閾值（後來改名為 `mysql_threads_running`）。用 v2.9.0 時不要照抄它印的 patch-config。 <!-- image-caveat: v2.9.0 --> <!-- retired-key-mention: mysql_connections -->

**範例**

```bash
da-tools baseline --tenant db-a --duration 1800 --interval 30 -o baseline_out
```

**結束碼**

| 代碼 | 說明 |
|------|------|
| `0` | 成功：每一次採樣查詢都得到回答 |
| `1` | 只有未捕捉例外（traceback）會回 1——本命令沒有 violation 出口。⛔ `--interval 0`（原本是 `duration // interval` 的 `ZeroDivisionError`）自 #2966 起在解析時就回 `2`；輸出路徑寫不進去自 #1789 起是 `2`，兩者都不再落在這裡 | <!-- datools-cmd-ignore: 只有 traceback 回 1，沒有出口可追 -->
| `2` | 呼叫端錯誤：任一次採樣的 Prometheus 查詢沒得到回答（連不上、HTTP 錯誤、`error` 狀態、回應格式不對）——失敗的點記為空值，報告與 CSV 照出，stderr 印一行 `ERROR: Prometheus query failed for N sample(s)`（先前是 `0`，[#3133](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3133)）；`--metrics` 列出的指標沒有一個是工具認得的（錯誤訊息會列出可用清單）、缺必需的 `--tenant`、argparse 拒絕的參數，或 `-o/--output-dir` 寫不進去（實測：父路徑是檔案、目錄下要建的 CSV 已是目錄）——一行 `ERROR: cannot …` 指名 `-o/--output-dir`，不再是 traceback（#1789） |

---

#### patch-config

本機 conf.d 的單一閾值編輯器，支援 preview（`--diff`）和直接寫入。

**用途**：在 conf.d 的 checkout 裡改一個租戶的一個 key，不必手改 YAML；改完照一般的 conf.d 變更流程送上叢集（review、commit、部署）。⚠️ **不連叢集**（[#4477](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4477)，[ADR-207](adr/207-configuration-split-into-immutable-configmaps.md)）：以切片部署後叢集裡沒有可以 patch 的單一 ConfigMap，切片又是 `immutable: true`；叢集端的改動也會被下一次部署蓋回去。先前的直接寫叢集、逐 pod 驗收與回滾、`--namespace`／`--configmap`／`--exporter-*`／`--reload-timeout`／`--poll-interval` 與結束碼 `3`～`7` 都已移除。

**語法**

```bash
python3 scripts/tools/ops/patch_config.py --config-dir <conf.d> [--diff] [--json] <tenant> <metric> <value>
```

`<value>` 是具體值、`default`（刪掉租戶的 key）或 `disable`。不需要 kubectl 與任何叢集權限。

**選項**

| 參數 | 說明 |
|------|------|
| `--config-dir` | 必填。conf.d 的根目錄（含子目錄），經 da-guard 讀寫；不存在或不是目錄時結束碼 `2` |
| `--diff` | 只預覽，不寫入 |
| `--json` | stdout 只印一份 JSON，其餘輸出走 stderr |

**租戶定位**：要改的檔是 `tenants:` 宣告了該租戶的**那一個**租戶檔（含子目錄；不論檔名）。沒有檔宣告該租戶時，具體值在根目錄新建 `<tenant>.yaml`（租戶名稱必須是合法的租戶 id——[ADR-202](adr/202-single-source-for-the-legal-tenant-id-character-set.md) 的 DNS-1123 label——否則拒絕，拼錯不會新建一個壞檔）；`default` 則什麼都不改（結束碼 `0`）。目標格原文已等於新值時同樣不寫（該格照原樣，型別與寫法保留：`'50'` 打 `50` 仍是字串），但仍要過 `da-guard write` 的判定。讓租戶區塊變空時區塊保留。

**讀取**：純量取原文、不做型別轉換（`010` 就是 `010`）。

**拒絕（結束碼 `2`、什麼都不寫）**：兩個檔宣告同一租戶（`reason: tenant_declared_twice`）；有檔讀不了、可能也宣告該租戶（`reason: tree_unreadable`，訊息點名那些檔）；`--config-dir` 裡沒有任何設定檔（空目錄；先建 `_defaults.yaml` 或以 `da-tools scaffold` 建第一個租戶）；`--config-dir` 有讀不了的檔或不是 conf.d（da-guard 的判定）；租戶的檔 `tenants:` 或租戶區塊不是 mapping；`da-guard write` 拒絕的改寫（`reason: write_refused`，見下一段）。寫到一半停下（`reason: partial_write`）也是結束碼 `2`，但不屬此列：檔案可能已改，先看 `git diff`。exporter 讀不進去、驗證會點名的值照樣改得了：把那個值改成合法的就修好了它，但改完仍讀不進去、或讓整棵樹變壞（例如寫入已退役的 key）的改寫會被拒絕。改寫只動被改的那一個值：該檔其他的節點、註解、flow（`{k: v}`）與每個純量的寫法（`010`、`12:30`、`!!float 1`、`~`）都照原樣，只重排版面（縮排 2 格、行尾註解前一個空格、空行可能消失）。寫入的值：閾值一律寫成雙引號字串（`"50"`、`"70:critical"`、`"disable"`），`validate-config` 才會通過；只有 `_` 開頭的保留鍵會把標準十進位（`50`、`0.5`）寫成數字。原本沒有引號的值用同一個數字再寫一次，會判為沒有變更，引號要自己補。

**讀法與寫入（[ADR-203](adr/203-conf-d-is-parsed-once.md) §2）**：誰宣告租戶、租戶區塊裡有什麼、寫不寫，一律取自 `da-guard parse-tree`；改寫的文字也是 Go 的：對要改的檔以編輯（新建的 `<tenant>.yaml` 以新建）跑 `da-guard write`，整棵樹一起判。找不到可用的 da-guard（`$DA_GUARD_BINARY` → `$PATH`）結束碼 `2`。

**`--diff`**：說要寫的檔（`file`）、寫入什麼（`after`）與會不會寫（`changed`，與寫入同一判定），以 `da-guard write --dry-run` 判，什麼都不寫。**不顯示目前生效的值**：那要問 exporter（[#1950](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1950)）。`default` 的 `after.state` 是 `key removed`，不推斷刪掉後生效的值。

**`--json`**：成功時 stdout 是一份 `{tenant, metric_key, file, after, changed, status, written, affected_alerts}`：`file` 是相對於 `--config-dir` 的路徑（不寫也沒有檔時為 `null`），`status` 為 `dry_run`／`applied`／`no-op`，`written` 是這次是否寫了檔，`affected_alerts` 是讀這個 key 的告警（量不到時為 `null`）。結束碼 `2` 時 stdout 為空、原因只在 stderr（[#3617](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3617)）。

**範例**

```bash
python3 scripts/tools/ops/patch_config.py --config-dir conf.d --diff db-a mysql_connection_usage_percent 100
python3 scripts/tools/ops/patch_config.py --config-dir conf.d --diff --json db-a mysql_connection_usage_percent 100 | jq .changed
python3 scripts/tools/ops/patch_config.py --config-dir conf.d db-a mysql_connection_usage_percent 100
git diff conf.d/   # review，再 commit 並照部署流程送上叢集
```

**結束碼**

| 代碼 | 說明 |
|------|------|
| `0` | 已寫入、不必寫（含 `default` 與原文相同的 no-op），或 `--diff` 預覽 |
| `2` | 呼叫端錯誤，**什麼都沒寫**：上述任一種拒絕、argparse 拒絕的參數、沒有可用的 da-guard。例外：寫到一半停下（`partial_write`，訊息逐檔說明），或寫入之後 stdout 寫不進去——這兩種情況檔案可能已改，先看 `git diff` |

#### threshold-recommend

閾值推薦引擎 — 根據 Prometheus 歷史 P50/P95/P99 百分位數推薦最佳閾值。

conf.d 上有 da-guard 驗證會點名的路徑時，本工具在讀寫任何東西之前以 `2` 拒絕、逐條點名（[共用的拒絕](#confd-refusal)，[#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206)）。

**用法**

```bash
da-tools threshold-recommend --config-dir <PATH> [--prometheus <URL>] [--tenant <NAME>] [--lookback <DURATION>] [--min-samples <N>] [--dry-run] [--json] [--markdown] [--export-patch]
da-tools threshold-recommend --generate-observed-map
```

**參數**

| 參數 | 說明 | 預設值 |
|------|------|--------|
| `--config-dir` | conf.d/ 目錄路徑（除 `--generate-observed-map` 外必填） | - |
| `--prometheus` | Prometheus Query API URL | `$PROMETHEUS_URL` 或 `http://localhost:9090` |
| `--tenant` | 只分析指定租戶（省略則分析全部） | 全部 |
| `--lookback` | 歷史資料回溯期間 | `7d` |
| `--min-samples` | 最低樣本數門檻：MEDIUM 與 HIGH 都至少要這麼多樣本（見下方信心等級）。不得小於 `100`，否則結束碼 `2`（[#2941](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2941)） | `100` |
| `--dry-run` | 僅顯示 PromQL 查詢，不實際執行 | - |
| `--json` | JSON 輸出 | - |
| `--markdown` | Markdown 表格輸出 | - |
| `--export-patch` | 輸出可套用的 conf.d override 片段（#720 STAGE-1）；只含 \|delta\|≥5%、信心等級 HIGH／MEDIUM 且有對映的 key | - |
| `--generate-observed-map` | 從 rule-packs 重新產生 observed-map（#719）；不需 `--config-dir` | - |

> **#720 STAGE-1（`--export-patch`）**：輸出一段 `tenants:`-rooted 的 conf.d override（只含有實際建議的 key，within-margin / 略過的 key 以註解列出）。operator review 後 merge 進對應 `conf.d/<tenant>.yaml` 並自開 PR → 既有 `backtest.yaml` CI 自動貼 old-vs-new 觸發次數風險報告（STAGE-1 價值基石）。本工具**不就地改檔**（in-place ruamel round-trip 為 defer，見 #721）。
>
> **#2116 值的來源**：租戶、目前值與每個 key 屬於哪個檔取自 `da-guard effective`（與 tenant-api `/effective` 同一套解析，含 `_defaults.yaml`、平台檔 `tenants:`、profile 與子目錄的租戶）。租戶檔自己寫的 key 是一般推薦；繼承自 defaults／平台／profile 的 key 另列「Inherited, reference only」，只列目前值與來源檔，不查 Prometheus、不產生推薦值。`--export-patch` 每行標出目前值的來源檔（`# was 60 (from tenant-a.yaml)`），繼承的 key 只以註解列出目前值與擁有它的檔——寫進租戶檔會把租戶釘在那個值。租戶名或 key 不是一般名稱（`[A-Za-z0-9][A-Za-z0-9._-]*` 以外，或 exporter 讀成空 key 的 `null`；`010`、`true`、`2024` 這類 exporter 照原文讀的 id 照常產生值行）時不產生值行，改以 `(not written)` 註解列出推薦值與目前值，請手動改該租戶檔。租戶檔用舊拼法（如 `mysql_cpu`）時照 exporter 的拼法規則（`da-guard key-spellings`）換成現行拼法查 observed-map，輸出保留檔案裡的拼法。需要 da-guard（da-tools image 內附；或以 `$DA_GUARD_BINARY` 指定），失敗時回 2 並轉出 da-guard 的 stderr。載入警告（da-guard 的 stderr、不當成租戶的檔）取自同一次 `da-guard effective`。租戶自己寫的 key 不以檔案裡的文字比較，而以 exporter 一整天實際送出的值比較（`da-guard served-values --schedules-only`，[#3990](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3990)）：寫成讀不懂的值（例如 `"abc"`）時比的是 exporter 改送的值，base 只停用一段時間的 `<key>_critical` 照它其餘時段送出的值比。下列情況不比較、不查 Prometheus，改為人工審查（`force_manual`，原因寫在 `guardrail_reason`）：寫成排程（建議只能寫回單一值，會丟掉時窗）、帶 `expires:`（送出值在到期那一刻改變，寫回的單一值也不會到期）、一天中送出不只一個值或等級、送出的等級不是這個 key 的層級（例如 warning key 寫成 `"70:critical"`），以及一整天都沒有送出（原因附 `da-guard effective` 的 `not_served`，以及 `/metrics` 收集不了的時段）。一天中的執行時刻不改變結果（只有 `expires:` 到期前後不同，設定本身在那一刻改變）；`/metrics` 收集不了的樹本工具與 `threshold-govern` 照常執行，由主閘門（`da-guard` 的 `metrics_not_gatherable`、validate-config 的 `guard_errors`）擋。沒有任何設定檔的 `--config-dir`（空目錄）同樣回 2（da-guard 拒收）。
>
> **#719 資料源**：推薦值取自每個閾值 key 在 rule-pack alert 中**實際比對**的觀測 recording rule（透過 `scripts/tools/ops/metric_observed_map.yaml`），而非已設定的 `user_threshold`。無對映 / version-aware / 待人工解析的 key 會 fail-loud 略過並附原因。map 記的是事實：每個 key 的 alert 比的是哪條序列、往哪個方向比（[#3017](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3017) 起下界 key 也一樣），推薦與否另由 `recommendation_mode` 決定；比較方向是 `<` 的 key 必須在 `_observed_map_lib.py` 的 `NOT_APPLICABLE_KEYS` 或 `LOWER_BOUND_RESOLVED` 分類，否則 drift-guard 失敗。observed-map 由 `--generate-observed-map` 產生、CI drift-guard 把關；alert 有比較、map 卻沒收錄的 key（coverage gap）會讓 drift-guard 在 CI 失敗。map 缺檔、讀不了或沒有 `keys` 時，`threshold-recommend` 與 `threshold-govern` 都以結束碼 2 退出並點名檔案（[#3017](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3017)；先前缺檔或沒有 key 時會把每個 key 靜默略過、結束碼 0，YAML 壞掉時則是 traceback）。map 缺檔或沒有 key 時 `--generate-observed-map` 會重新產生；YAML 壞掉的 map 不會被覆寫，請先修正或刪除。重新產生時採 **merge-preserve**（#916）：仍有效的人工 resolved `observed_series` 會跨 rule-pack 變更保留（pick 失效則降回 needs_review、已移除的 key 則 drop），摘要列出 preserved/demoted/dropped 計數、細節走 stderr WARN。
>
> **樣本全是 NaN／±Inf（上界、下界皆同）**（[#4618](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4618)）：序列有回應、但窗內沒有任何有限值（例如比率在 0/0 時是 NaN；PromQL 裡 `NaN > t` 恆為 false，告警在那段時間不會響）。標成 `force_manual`，reason 為 `only non-finite samples (NaN / ±Inf) in the lookback window — the series exists but no threshold can be learned from it; manual review`，`threshold-govern` 列進人工審查段。完全沒有序列時仍是 `no data points found`、不進人工審查——那多半是 observed-map 或 recording rule 的問題。兩者結束碼都是 `0`。
>
> **上界 (`>`) 推薦值怎麼算（[#2964](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2964)）**：以未捨入的 P95 判斷方向（報表顯示的 P50/P95/P99 捨入到兩位小數）。
> - **P95 ≤ 0**：不給建議（`recommended` 為空，不寫進 `--export-patch`、不進 `threshold-govern` 的計畫），reason 為 `P95 is non-positive (max in window X) — no recommendation`。P95 = 0 不一定是閒置，現行告警可能響過，請看窗內最大值判斷。
> - **P95 低於現值（收緊）**：建議值為 `max(P95, 現值一半向上取整, 窗內不超過現值的最大點向上取整)`，上限是現值。一輪最多收緊 50%；不會讓任何在現值下沒響的點開始響（窗內一個高於現值的尖峰不會擋住收緊），因此 backtest 對它判 LOW。被這個下限夾住時，reason 以 `tighten floored at …` 開頭並寫明是哪一項。取整依現值的寫法：整數現值（含 `1e3` 這種科學記號）取整數，其餘取現值本身的小數位數、至少兩位（`0.8` → 兩位，`0.001`、`1e-3` → 三位）；所以已經是該精度最小一格的現值（如 `0.001`）收不下去，會判為無變更。大幅收緊要分幾輪（例如 94% 為 0 的指標 30 → 15 → 8 → 4 → 2）。
> - **P95 高於現值（放寬）**：改取 P99，依上述精度**向上**取整（放寬到 P95 仍約有 5% 的點超標；向上取整保證建議值不會落在現值以下）。這時 5% 的變動門檻量的是 P99 與現值的差距。
> - **現值為 0**（[#2997](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2997)）：門檻 0 代表「任何大於 0 的值都告警」，常是刻意設定（如 `kafka_under_replicated_partitions`）；相對 0 的變動百分比沒有定義，所以不給建議值。有活動（P95 > 0）時標成 `force_manual`，`recommended` 與 `delta_pct` 皆為空，reason 為 `current threshold is 0 (fires on any positive value) — manual review; observed P99 X (rounded up to current's precision: Z), max Y`（Z 是 P99 依上述精度向上取整的值，可能大於窗內最大值 Y；與 X 相同時不列括號），`--export-patch` 以 `(manual)` 註解列出，`threshold-govern` 列進人工審查段，不進計畫。全為 0 的照上方 P95 ≤ 0 處理。
> - 變動小於 5% 仍視為無變更。
>
> ⚠️ `threshold-govern --min-delta-pct` 設在 50 以上時，被「一半」夾住的 -50% 建議會被 govern 濾掉（不列入報告），但 `--export-patch` 仍會列出它。
>
> **#916 下界 (`<`) 三態**：下界閾值（hit-ratio / 可用度**下限**，腐敗＝下修 floor）不再一律 skip，而由 code-level allowlist 分三態：
> - **`percentile-lower`**（可推薦）：opt-in 的下限 key（如 `db2_bufferpool_hit_ratio`）走專屬 **P5 floor 引擎**——完整 UTC 日分桶取 daily-P5，`min(daily-median, pooled)` 抗污染；4dp `ROUND_FLOOR`（floor 防捨入偷放鬆）；以 **miss-rate（互補空間 `1-value`）** 度量腐敗。護欄依序：**放鬆（下修 floor）一律 `force_manual` 交人（無幅度豁免）** → clamp（不把容忍 miss-rate 收到現值的 25% 以下）→ 收緊 within-10%-miss-margin 視為無變更。樣本不足 / current 或 candidate 超出 (0,1) 亦 `force_manual`。
> - **`not-applicable`**（by-design 跳過）：期望值不變量 / 拓撲下限（如 `kafka_broker_count`）——百分位推薦無意義，治理視為完成、列 INFO。
> - **`needs_review`**（未分類）：不在任何 allowlist 的 `<` key，fail-loud 待人工分類。
>
> mode 權威由 drift-guard 把關：手編 map 對非 allowlist key 冒充 `percentile-lower` / `not-applicable` 是 CI 硬錯。**下界 delta 為 miss-rate**，export-patch / 治理表格以 `+X% miss` 標示，避免誤讀方向。此外估計量發散閘（pooled-P5 的 miss-rate ≥ 1.5× daily-median-P5）會擋下「週期低谷坐在現值之上」的假自動收緊（否則每週對低谷誤鳴）——交人工。
>
> **多個叢集：逐叢集計算，取最保守的值；引擎沒給建議值的叢集不得因此多響**（[#1200](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1200)，[ADR-401](adr/401-multi-cluster-deployment.md)）：門檻一個租戶只有一個值，告警逐叢集觸發。查詢回了不只一列時，百分位數與建議值每個叢集各算一次（不同列的樣本不倒在一起），整個 key 依序為：
> 1. **有叢集沒量成 → 整個 key 沒量成**：同一個 `da_cluster`（或都沒有 label）回了兩列以上、而且**時間重疊**（常見原因是沒去重的 HA pair），工具不相加。該 key 的 `query_error` 寫明叢集與這些列不同的 label（`da_cluster="east": 2 series at the same time that differ only in replica — …; query a deduplicated endpoint (one series per cluster)`），reason 以 `not measured:` 開頭；與查詢沒被回答同一類——報告是 partial、結束碼 `2`，`threshold-govern` 列在 not measured。請改查會去重的端點。同一個叢集的列**時間不重疊**時（label 在回看期間換過一次）是同一條序列的前後段，依時間接起來照常計算；只有這一個叢集時輸出與只回一列相同。
> 2. **有叢集被判 `force_manual` → 整個 key 人工審查**（取名稱排序第一個這樣的叢集的原因）。下界 key 樣本不足（不滿 5 個完整 UTC 日等）屬於這一類。下界序列恆為 `0` 的叢集（閒置的備援）也是人工審查，原因寫 `every sample is 0 (an idle cluster?) — no floor can be learned from it`，不再是 `check units`。
> 3. **沒有任何叢集有建議值 → 不給建議值**（原因取第一個有樣本的叢集）。每個叢集都沒有有限樣本、且至少一個叢集樣本全是 NaN／±Inf 時，比照單一序列人工審查（[#4618](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4618)），reason 結尾為 `no cluster has a finite sample`。
> 4. **否則**從「有建議值」的叢集取候選值——上界（`>`）key 取**最高**的，下界（`<`）key 取**最低**的 floor。這一步已經涵蓋所有自己有建議值的叢集：引擎對它們各自的容忍度照舊（下界的 P5 floor 底下本來就有約 5% 的樣本，與單一叢集時相同），不再另外檢查。接著只把候選值放到**引擎沒給建議值的叢集**的樣本上、對照現值重放（引擎對這些叢集沒有表示過意見）：在這些叢集都不多響一步就採用。**自己沒有建議值的叢集不會擋住 key**（P95 ≤ 0 的閒置叢集、樣本全是 NaN 的叢集、下界 key 在 margin 內的叢集），只有它的樣本會：
>    - 上界 key：候選值會讓某個叢集開始響（它有樣本落在候選值之上、現值以下）時，把建議值**抬到**那些叢集在現值以下的最大樣本，依現值的精度向上取整，上限是現值（就是引擎本來的「不新增觸發」下限）。例：現值 100、prod 的建議是 50、DR 演練時到過 80 → 建議 80（−20%），reason 是候選值原本的 reason 接上 `— held at 80 instead of 50: da_cluster="dr" has values up to 80 at or below current — no new firing (decrease 20.0%)`（原本的說明保留，例如樣本涵蓋不足 24 小時而判 LOW 的那一句）。抬到與現值相差不到 5% 時就是無變更（reason 以 `within 5% margin, no change needed —` 開頭並點名叢集）。
>    - 下界 key：候選 floor 會讓某個叢集開始響（它有樣本落在現值以上、候選值以下）時**不給建議值**，reason 是候選值原本的 reason 接上 `— not recommended: a floor of 0.97 would start firing in da_cluster="…" (N of its samples are at or above current and below it)`。
>
>    這與兩個引擎本來的安全方向一致（上界收緊不低於不新增觸發的下限、放寬向上取整；下界取較低的估計、向下取整、不自動放寬）。上界 key 的 within-margin 與樣本不足（LOW）都**有**建議值，照常參與取最高；`confidence` 取有樣本的叢集裡最弱的（被降級時 reason 註明來自哪個叢集），所以有一個叢集樣本不足時整個 key 是 LOW、不會被匯出。
>
> 該 key 的 `p50`／`p95`／`p99`／`sample_count` 是候選值所屬叢集自己的數字，reason 結尾註明 `[da_cluster="…" of N clusters: highest value]`（或 `lowest floor`／`no cluster has a value to recommend`／`needs manual review`）。JSON 多四個欄位：`conservative_cluster`（候選值所屬的叢集）、`held_by_cluster`（把建議值抬高或擋下的叢集——一定是自己沒有建議值的叢集——沒有則為空字串）、`direction`（`>` 或 `<`）與 `clusters`——**每個**叢集一筆，樣本全是 NaN／±Inf 的也列（`sample_count: 0`、reason `only non-finite samples (NaN / ±Inf) in the lookback window`，[#4618](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4618)）：`da_cluster`、`measured`、`sample_count`、`p50`、`p95`、`p99`、`recommended`、`delta_pct`、`confidence`、`force_manual`、`reason`。文字報告逐叢集多一行，上界 key 寫 `P95 …, delta …%`，下界 key 寫 `P5 floor …, delta …% miss`（下界的數字是 P5 與 miss-rate）；Markdown 在 Reason 欄接上 `per cluster: …`，帶叢集名稱的文字（主原因也是）一律跳脫（規則同 `backtest`）。被擋下的 key 不會從治理流程消失：`--export-patch` 以 `(skipped)` 註解寫出原因，`threshold-govern` 另列「held back by one cluster」一段（JSON 的 `held_by_cluster`，只在有這種 key 時出現）；被抬高後仍過門檻的照常進計畫。只回一列時（不論有沒有 `da_cluster` label）沒有這些欄位，輸出與先前相同。⚠️ **數字與結束碼會變**：匯集多個叢集資料的 Prometheus 上，先前的百分位數是各叢集樣本混在一起算的；**只有一個叢集、但查的是沒去重的 HA 端點**時，先前兩個 replica 的樣本被混算（結束碼 `0`），現在是沒量成、結束碼 `2`；stderr 的說明改為 `ERROR: N key(s) not measured (the query failed or was not asked once Prometheus stopped answering, or rows the da_cluster label does not tell apart); the report is partial`（先前是 `Prometheus query failed for N key(s)`）。⚠️ `--json`：沒量成的 key 整個算沒回答（即使它有量得到的叢集，那些叢集只列在 `clusters`）；每個查過的 key 都沒量成時 stdout 為空。
>
> **下界 lookback 指引**：percentile-lower key 需 **≥5 完整 UTC 日**；預設 `--lookback 7d` 排除兩端 partial 後僅約 6 完整日、邊際薄且對 scrape gap 脆弱，**建議下界 key 用 `--lookback 14d`**（不足 5 完整日時引擎 `force_manual` fail-loud，不出垃圾）。

**信心等級**

| 等級 | 樣本數 |
|------|--------|
| HIGH | ≥ 1000 且 ≥ `--min-samples` |
| MEDIUM | ≥ `--min-samples`（預設與下限都是 100） |
| LOW | 其餘 |

樣本只算有限值，NaN／Inf 不計（[#2956](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2956)）。上界 key 另有資料覆蓋下限：樣本落在的不同 UTC 小時數少於 24 就一律為 LOW（reason 註明 `data in N distinct hour(s) < 24`），`threshold-govern` 不會列它（[#2941](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2941)）。量的是覆蓋的小時數而不是最早到最晚的跨度，所以一個孤立的早期樣本或兩段相隔很遠的短資料不會被當成一整天。下界 key 改由「至少 5 個完整 UTC 日」把關。LOW 的建議值仍會列在報表裡，但不算進 `recommended_changes`，也不會寫成 `--export-patch` 的值行：它改以整行註解 `# [租戶] (low confidence) key: recommended X, was Y, -Z% — <reason>` 列出，需要時請自行判斷、手動抄寫（[#2969](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2969)）。文字報表的標題會寫成 `0/1 changes recommended, 1 low-confidence`，`--json` 的 summary 與每個租戶多一個 `low_confidence_changes` 欄位。整份 patch 只有 LOW 時，固定標頭後的第一行會說明下方列了幾筆 low-confidence 建議、沒有可套用的值行，不會寫成 `no actionable recommendations`。與 `threshold-govern` 用的是同一道信心門檻。

**範例**

```bash
# 推薦所有租戶閾值
da-tools threshold-recommend --config-dir conf.d/ --prometheus http://prometheus:9090

# 指定租戶，14 天回溯
da-tools threshold-recommend --config-dir conf.d/ --prometheus http://prometheus:9090 --tenant db-a --lookback 14d

# 乾跑：只顯示 PromQL
da-tools threshold-recommend --config-dir conf.d/ --dry-run

# JSON 輸出
da-tools threshold-recommend --config-dir conf.d/ --prometheus http://prometheus:9090 --json
```

---

**查詢沒得到回答**（[#3133](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3133)）：某個 key 的 Prometheus 查詢沒得到回答（連不上、HTTP 錯誤、`error` 狀態、回應不是讀得懂的 matrix）時，那個 key 標 `query_error`（原因寫在 `reason`）、沒有推薦值，其他 key 照常推薦；報告照印，`--json` 頂層加 `status: "partial"`、`reason: "prometheus_query_error"`，`summary.query_errors` 是沒量到的 key 數，stderr 印一行 `ERROR: N key(s) not measured (the query failed or was not asked once Prometheus stopped answering, or rows the da_cluster label does not tell apart); the report is partial`（[#1200](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1200) 起；之前是 `ERROR: Prometheus query failed for N key(s)`——同一個叢集回了時間重疊的列也算沒量成，見上方「多個叢集」），結束碼 `2`（先前只寫成 `reason: query error: …`、結束碼 `0`）。⚠️ 某次查詢收不到回應（逾時、連不上）或回 HTTP 5xx 後，其餘 key 不再送查詢，`query_error` 寫 `not asked: Prometheus stopped answering earlier in this run (…)`、一樣算沒量成，不再每個 key 各等一次逾時；有回應的錯誤（4xx、回應讀不懂）只影響那一次查詢（[#4764](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4764)）。`--json` 的每個 key 帶 `queried`：查詢有送出（不論有沒有回答）為 `true`，inherited、observed-map 沒有對映、被 skip 或 `--dry-run` 的 key 為 `false`（因上述原因沒送出的 key 也是 `true`）。送出的查詢都沒回答時什麼都沒回答（沒送出的 key 不算已回答）：`--json` 的 stdout 為空，stderr 寫 `nothing was answered: <每個租戶/key>`，結束碼仍是 `2`（[#3617](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3617)）。

#### threshold-govern

閾值治理報告（#656）— 把 `threshold-recommend` 的推薦過一道治理閘門，列出**值得回頭調的腐敗閾值**：哪個租戶、哪個 key、目前值、建議值、偏離幅度與信心等級，以及要改的租戶檔。**只讀**：不呼叫 tenant-api、不開 PR、不改任何檔案；建議值由人改進租戶檔。

> ⚠️ **Breaking**（[#1040](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1040)、[ADR-305](adr/305-tenant-api-establishes-caller-identity-only-inside-its-own-pod.md) §4）：先前的寫入路徑（`--apply` 經 tenant-api 開 per-tenant PR）、它的 CronJob 與告警 `ThresholdGovernanceStale` 已移除。`--apply`、`--tenant-api-url`、`--identity-email`、`--identity-groups`、`--auth-token`、`--auth-token-file`、`--throttle-seconds`、`--max-prs`、`--timeout` 不再接受（帶了是結束碼 `2`）；`--json` 文件拿掉 `applied`、`outcomes` 與 `summary` 裡的寫入計數。

conf.d 上有 da-guard 驗證會點名的路徑時，本工具在讀任何東西之前以 `2` 拒絕、逐條點名（[共用的拒絕](#confd-refusal)，[#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206)）。

**用法**

```bash
da-tools threshold-govern --config-dir <PATH> [--prometheus <URL>] [--min-delta-pct <N>] [--json]
```

**參數**

| 參數 | 說明 | 預設值 |
|------|------|--------|
| `--config-dir` | conf.d/ 目錄路徑（必填） | - |
| `--prometheus` | Prometheus Query API URL | `$PROMETHEUS_URL` 或 `http://localhost:9090` |
| `--tenant` | 只分析指定租戶 | 全部 |
| `--lookback` | 歷史資料回溯期間 | `7d` |
| `--min-samples` | 最低樣本數門檻，語意同 `threshold-recommend`。不得小於 `100`，否則結束碼 `2` | `100` |
| `--min-delta-pct` | 治理門檻：\|delta%\| 須 ≥ 此值才列入報告。小於 `5` 時結束碼 `2` | `25` |
| `--json` | JSON 輸出 | - |

> **閘門**：只列 \|delta\| ≥ `--min-delta-pct` 且 confidence ∈ {HIGH, MEDIUM} 的推薦（樣本不足不列，防噪音治理），並**排除 `force_manual`**（放鬆 floor／超出 domain／樣本不足的下限推薦、現值為 0 的上界 key、樣本全是 NaN／±Inf 的 key、推薦時出例外的 key 另列人工審查段）。推薦邏輯／資料源完全沿用 `threshold-recommend`（Day-N observed recording rule，#719）。
>
> **輸出**：每個有腐敗閾值的租戶一段，標題列出租戶檔（相對 `--config-dir`，子目錄裡的也一樣），下面是 `Key`／`Current`／`Recommend`／`Delta`／`Conf` 表；最後一行是 `Summary: N tenant(s) / M change(s) need retuning. Nothing was written: set the values in each tenant's file by hand.`，人工審查與未治理的計數附在同一行。`--json` 的 `plans[]` 每筆有 `tenant`、`source_file` 與 `changes[]`（`key`、`current_value`、`recommended`、`new_value`（要寫進租戶檔的雙引號字串）、`delta_pct`、`confidence`、`p95`、`reason`）；`summary` 有 `tenants_actionable`、`changes` 與下列各類的計數。
>
> **#2116 只治理租戶自有的 key**：只列租戶檔自己寫的 key（`source_file` 是要改的檔，拼法照檔案裡的）。繼承自 defaults／平台／profile 的 key 不進計畫、不查 Prometheus，只以 INFO 列出（JSON 的 `inherited` 陣列與計數）。
>
> **#916 下界整合**：下界 `percentile-lower` 收緊推薦（拉高 floor）會正常經閘門列入計畫；但 `force_manual`（放鬆／domain／樣本／估計量發散）另列 **manual-review section**（附 `guardrail_reason` + miss delta），`not-applicable` 列 **INFO**（治理完成）——皆計入 summary、JSON 輸出 `force_manual`／`not_applicable` 陣列與計數。治理表格對下界 change 亦標 `+X% miss`。現值為 0 的上界 key（#2997）同樣列在 manual-review section，只附 reason、沒有 delta（JSON 的 `delta_pct` 為 `null`）。
>
> **`--min-delta-pct` 空間不對稱**：此旋鈕對上界比的是 **value 空間** delta、對下界比的是 **miss-rate 空間** delta——同一數值敏感度差很多（0.95 floor 的 25% miss ≈ 1.3% value）。`--min-delta-pct` 下限 `5.0` 指的是上界 5% value 邊界（下界 no-change 邊界為 10% miss），故該下限為下界的必要非充分條件。下界 key 建議搭配 `--lookback 14d`。
>
> **結束碼**：`0` = 報告完整，不論有沒有列出腐敗閾值；`2` = 呼叫端錯誤（參數、路徑、找不到可用的 da-guard、observed-map 不可用）或有閾值沒量成（見下一段）。本工具不產生 `1`。

> **沒量成的閾值**（[#3133](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3133)）：只要有一個閾值的 Prometheus 查詢沒得到回答（連不上、回錯或回應格式不對），報告就不完整：文字報告另列「沒量成」一節，並在 Summary 計數；`--json` 多 `not_measured` 陣列與 `summary.not_measured`，頂層 `status` 為 `partial`、`reason` 為 `prometheus_query_error`；stderr 印一行 `ERROR: N threshold(s) not measured (the query failed or was not asked once Prometheus stopped answering, or rows the da_cluster label does not tell apart); the report is partial (first: …)`（[#1200](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1200) 起；之前是 `ERROR: Prometheus query failed for N threshold(s)`），結束碼 `2`。沒量成有兩種原因：查詢沒得到回答（含 Prometheus 停止回應後沒再送出的查詢，見 `threshold-recommend`，[#4764](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4764)），或同一個 `da_cluster` 回了時間重疊的列（沒去重的 HA pair，見 `threshold-recommend` 的「多個叢集」）；文字報告每個閾值一行寫出原因，最多 300 個字元（之前在 80 個字元截斷，會切掉「改查哪個端點」那一句）。另外，在多個叢集量到、被其中一個叢集擋下而不在計畫內的閾值列在「held back by one cluster」一段，每行帶 `threshold-recommend` 的原因；`--json` 多 `held_by_cluster` 陣列（`tenant`、`key`、`cluster`、`reason`）與 `summary.held_by_cluster`，只在有這種閾值時出現。量到的閾值照常列入計畫；送出查詢的閾值一個都沒量到時什麼都沒回答（沒送出查詢的閾值不算已回答）：`--json` 的 stdout 為空，stderr 寫 `nothing was answered: <每個租戶/key>`（[#3617](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3617)）。先前這些閾值會被靜默略過，Prometheus 整個連不上時印「No thresholds need governance」、結束碼 `0`。

#### explain-route

路由合併管線除錯器 — 顯示每個 tenant 的四層路由合併展開（ADR-104），包括 `_routing_defaults` → `routing_profiles` → tenant `_routing` → `_routing_enforced`。

conf.d 上有 da-guard 驗證會點名的路徑時，本工具在讀寫任何東西之前以 `2` 拒絕、逐條點名（[共用的拒絕](#confd-refusal)，[#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206)）。

`overrides` 與 `routes` 不列在「最終合併結果」裡，而是列在其後的「生效的子路由」：依比對順序（`overrides` → `routes`）列出產生器實際產出的每條子路由與 receiver，被產生器略過的條目另列並附原因（[#2245](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2245)）。兩份清單都取自產生器對每個項目的判定，與 `test-notification` 同一個來源；租戶的主 receiver 缺少或被拒時，產生器不產出任何子路由，每個 `overrides`／`routes` 項目各列一行「主 receiver 未產出」的原因（[#3076](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3076)，先前主 receiver 缺少或被拒時都不列）。`--json` 的每個 tenant 多了 `sub_routes` 與 `skipped_sub_routes`；`final` 仍是合併後的原始設定。時長寫成 Alertmanager 不接受的寫法時，產生器會換成平台預設值（`--validate` 擋下），這些行另列在「產生器以平台預設值頂替」一節（主 route 與子路由都算），`--json` 放在 `replaced_values`，與 `skipped_sub_routes` 分開——那些條目仍有產出、只是值被換掉（[#2490](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2490)）。`_routing_enforced` 只列在第 4 層、不併進 `final`：它在產出的設定裡是 tenant 路由之外**另一條** `continue: true` 路由，不會取代 tenant 自己的 receiver 或 timing（[#2293](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2293)）。

**用法**

```bash
da-tools explain-route --config-dir <PATH> [--tenant <NAME>...] [--show-profile-expansion] [--policy <FILE>] [--json]
da-tools explain-route --config-dir <PATH> --tenant <NAME> --trace [--alertname <NAME>] [--severity <LEVEL>] [--label <KEY=VALUE>...] [--base-config <PATH>] [--policy <FILE>] [--json]
```

**參數**

| 參數 | 說明 | 預設值 |
|------|------|--------|
| `--config-dir` | 設定目錄路徑 | (必填) |
| `--tenant` | 只顯示指定 tenant（可多次指定）。任一個是樹裡沒宣告的租戶時結束碼 `2`（stderr 逐一點名，`--json` 時 stdout 為空、不產出部分結果；[#3431](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3431)，先前只印 WARN、輸出空清單、結束碼 `0`）。有宣告（`tenants:` 底下有這個 key，值是什麼都算）但產生器不為它產出路由的租戶——id 不合法、或內容是 null——不算不存在，stderr 說明後略過。只給 `--show-profile-expansion`（沒有 `--trace`）時不讀這個旗標 | (全部) |
| `--show-profile-expansion` | 顯示所有路由設定檔的展開與引用關係 | `false` |
| `--trace` | 追蹤模式：由 Alertmanager（`amtool`）判定一則 alert 的路由路徑（需搭配 `--tenant`；需 PATH 上有 `amtool`） | `false` |
| `--alertname` | 追蹤的 alert 名稱（只在 `--trace` 下讀取） | `GenericAlert` |
| `--severity` | 追蹤的 alert 嚴重度（只在 `--trace` 下讀取） | `warning` |
| `--label` | 追蹤用的額外 alert label，格式 `KEY=VALUE`（可多次指定；只在 `--trace` 下讀取） | (無) |
| `--base-config` | 追蹤用的 base Alertmanager YAML：產生的路由以 `generate-routes` 輸出模式的同一個合併放進去（base 是你自己的設定、不是 `generate-routes` 的輸出，base 自己的路由保留；只在 `--trace` 下讀取） | 內建 base（與 `generate_alertmanager_routes --validate` 相同） |
| `--policy <FILE>` | 部署端 policy 檔（與 `generate-routes --policy` 同一份，由同一個 resolver 讀，[#3142](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3142)）：列出與追蹤的都是產生器在這份 `allowed_domains` 下產出的路由；被拒收的 receiver 列在「被 --policy 的 allowed_domains 拒收」（`--json` 的 `policy_refused`，每筆 `source`／`status: POLICY_REFUSED`／`detail`／`remedy`），主 receiver 被拒收時該租戶的路由整條不產出。檔案不可用或 `min_generator_version` 比本工具新時結束碼 `2`（原因只在 stderr，`--json` 時 stdout 為空）。被拒收的平台強制路由（`_routing_enforced`）receiver 也列在其中（`source: _routing_enforced.receiver`）。沒帶時不套用，stderr 印一行 `NOTICE`，結束碼不變；`--json` 每筆的 `policy_applied` 標明有沒有套用。`--show-profile-expansion` 只列 profile、不判 receiver，不讀這份 allowlist、也不印 NOTICE（檔案不可用時仍是 `2`） | （不套用） |
| `--json` | 以 JSON 格式輸出 | `false` |

`--trace` 的 alert label 由 `--alertname`、`--severity`、`--tenant` 與 `--label` 組成；`overrides` 的 `metric_group`，以及 `routes` 裡 `alertname`／`severity`／`tenant` 以外的 `match` key，只能經 `--label` 帶入，否則追蹤不會命中那條子路由。`--label` 以第一個 `=` 切分（值可含 `=`、可為空）；沒有 `=`、key 不是合法 label 名稱、key 為 `alertname`／`severity`／`tenant`（請改用對應旗標）、同一 key 重複、或沒有 `--trace` 卻給 `--label`，皆以結束碼 `2` 拒絕（[#2264](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2264)）。沒有 `--trace` 卻給 `--alertname`／`--severity`（即使給的就是預設值）同樣以結束碼 `2` 拒絕（[#2926](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2926)）。

`--trace` 的 step 4 列出生效的 inhibit rules（組好的設定經 Alertmanager 載入函式讀出的樣子，matcher 依它排序，含 `--base-config` 自帶的規則），不評估告警是否會被抑制——那取決於執行時同時 firing 的告警。

`--trace` 需要 `amtool`；da-tools 映像自 [#2294](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2294) 起內含，v2.9.0 映像不含。 <!-- image-caveat: v2.9.0 -->

**範例**

```bash
# 顯示所有 tenant 的路由合併展開
da-tools explain-route --config-dir conf.d/

# 只看特定 tenant
da-tools explain-route --config-dir conf.d/ --tenant db-a

# 顯示設定檔引用關係（哪些 profile 被誰引用）
da-tools explain-route --config-dir conf.d/ --show-profile-expansion

# JSON 輸出（適合管線整合）
da-tools explain-route --config-dir conf.d/ --json

# 追蹤一則帶 metric_group 的 alert 會落到哪個 receiver（overrides 的 metric_group、routes 的 match key 都用 --label 帶）
da-tools explain-route --config-dir conf.d/ --tenant demo-tenant --trace --alertname HighConnectionCount --label metric_group=mysql_connection_usage_percent

# 用自己的 base Alertmanager 設定當 root（root 的 timing 會被沒寫 timing 的路由繼承）
da-tools explain-route --config-dir conf.d/ --tenant demo-tenant --trace --severity critical --base-config base-alertmanager.yaml
```

#### explain-keys

逐鍵說明租戶設定（[ADR-205](adr/205-keys-no-reader-reads-are-judged-by-measurement.md) §9）。對每個租戶列出設定裡的每個 key：來源層與檔案（`da-guard effective`）、哪些讀取端讀它（exporter 以 `da-guard served-values` 實測；路由產生器、自訂告警編譯器與 Policy-as-Code 依保留鍵登錄表在該層的宣告；`_policies` 中適用於該租戶的規則以 `target`（或 `when.target`）指名的 key 算 Policy-as-Code 讀了：舊拼法與現行拼法視為同一個，萬用字元不算指名，`_` 開頭的 key 還要是登錄表列出的）、判決與等級、`disable` 的作用（以拿掉它重算一次判斷）與寫下的值。判決來自共用判決函式，與其他閘門同一份，對每個租戶判全天：一個 key 在一天中任一時段有讀取端讀就算被讀，只有 `expires:` 是否已過依 `--at` 判，一天中的幾點不改變結果（[#3835](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3835)）。某一刻 `/metrics` 實際送出的值請用 `da-guard served-values --at`。工具會盡量把問題報出來，值是否符合你的預期，請用這個輸出自己檢查，並用 `--assert` 放進自己的 CI。

conf.d 上有 da-guard 驗證會點名的路徑時，本工具在讀寫任何東西之前以 `2` 拒絕、逐條點名（[共用的拒絕](#confd-refusal)，[#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206)）。

```bash
da-tools explain-keys --config-dir <dir> [--tenant <name>...] [--at <RFC3339>] [--assert <file>] [--json]
```

**主要參數**

| 參數 | 用途 |
|------|------|
| `--config-dir <dir>` | conf.d 根目錄（必須） |
| `--tenant <name>` | 只列這個租戶（可重複）；預設全部 |
| `--at <RFC3339>` | 判斷時效（`expires:`）是否已過的時間點；預設現在。結果不隨一天中的幾點改變，`--assert` 只在預期檔釘住了會過期的值時才需要固定它 |
| `--assert <file>` | 預期結果（與 `--json` 同形狀）；有任何不同即結束碼 1，差異逐行印在 stderr（`--json` 時另在 `assert_differences`） |
| `--json` | 輸出一份 JSON（schema `da-tools.explain-keys/v3`）到 stdout |
| `--da-guard-binary <path>` | da-guard 路徑；未給則依序找 `$DA_GUARD_BINARY`、`$PATH` 上的 `da-guard`（da-tools 映像已內建） |
| `--timeout <秒>` | 每次執行 da-guard 的上限（預設 600） |

**每個 key 的欄位**（`--json` 的 `tenants.<租戶>[]`）與 `findings` 的每一筆：同 `da-guard key-verdict` 的每鍵欄位與 findings（[§guard](#guard) 的 `key-verdict` 列），排程條目（`dead_entries`）等記錄一律是物件（[#4077](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4077)）。⚠️ Breaking（v2，[#3835](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3835)）：v1 的 `served`（`--at` 那一刻 `/metrics` 送出的值）已拿掉，判決不帶只在某一刻成立的欄位。`findings` 是去重後的問題清單：平台檔或 profile 的同一個問題只列一筆，附受影響的租戶。profile 裡沒有讀取端在 profile 這一層讀的 `_` 鍵，依登錄表直接判、不經租戶，一筆列在該 profile 檔，原因不隨有沒有租戶綁定而變：沒有租戶綁定時 `tenants` 為 `[]`、表格輸出寫 `no tenant`；加了 `--tenant` 時只列影響到指定租戶的 finding，沒有租戶綁定的不列（[#3042](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3042)）。

**`--assert` 的預期檔**：列在 `tenants` 裡的每個租戶，要列出它全部的 key（多一個、少一個都算不同）；每個 key 只比對預期檔寫出的欄位，例如只寫 `key` 與 `verdict` 就只釘判決。沒列的租戶不比。預期檔有不認得的欄位（頂層或 key 的欄位，例如拼錯的 `verdcit`）或同一租戶重複列同一個 key 時，結束碼 2——否則它會什麼都沒比就通過。v1 的預期檔若釘了 `served`，同樣結束碼 2，並說明這個欄位已拿掉：把它從預期檔刪掉；要釘某一刻送出的值，改用 `da-guard served-values --at`。v2 的輸出存成的預期檔帶頂層的 `undecidable`（v3 已拿掉，[#3832](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3832)），同樣結束碼 2 並點名：只要刪掉這個頂層欄位，原本釘在 `tenants` 下的判決照舊比對，不必重新匯出。

**Exit codes**

| Code | 含義 |
|------|------|
| 0 | 完成；`--assert` 時結果與預期相符 |
| 1 | `--assert` 的結果與預期不同 |
| 2 | caller error（`--config-dir` 不存在、da-guard 列不出內容或沒有任何設定檔（點名 `--config-dir`，[#3751](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3751)）、找不到 da-guard 或 da-guard 失敗、`--assert` 檔讀不了、`--tenant` 不存在）。stdout 為空、原因只在 stderr（⚠️ Breaking，[#3617](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3617)：先前帶 `status: "caller_error"` 與 `reason`） |

```bash
da-tools explain-keys --config-dir conf.d/ --tenant db-a
da-tools explain-keys --config-dir conf.d/ --tenant db-a --json > expected.json
da-tools explain-keys --config-dir conf.d/ --assert expected.json
```

---

### GitOps — 產生合併後的 Alertmanager 設定、快照比對

#### generate-routes

從 tenant YAML 產出 Alertmanager route + receiver + inhibit_rules，合併進一份 base 設定後輸出完整的 `alertmanager.yml`（或包成 ConfigMap、或直接套用到叢集）。base 是你自己的設定（來源），輸出是另一份產物，從不回寫來源。

**用途**：GitOps 配置管理；自動產生告警路由與通知接收器。

**migrated 告警的影子與切換（`_routing_migrated`，[#4277](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4277)）**：migrate-rule 寫回的 legacy 告警帶 `da_migrated="true"`（⚠️ Breaking：以前是 `component="migrated"`，[#4355](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4355)）。其他每條平台路由（Watchdog、custom 隔離、synthetic probe、sentinel sink）都帶 `da_migrated=""`，所以名叫 `Watchdog`、或序列自帶 `component=custom`／`sentinel`／`synthetic-probe` 的 migrated 告警不會被它們攔走；產生器寫的 inhibit rule 與 repo 自帶 base 的規則，source 也都帶 `da_migrated=""`，migrated 告警不經它們靜音別的告警；你自己寫在 base 的 inhibit rule 若 source 沒排除，`--strict` 下拒絕、結束碼 1，不帶 `--strict` 時只 WARN、規則照留，仍可能被 migrated 告警觸發。產生器在平台路由的第 5 條（sentinel sink 之後、enforced NOC 路由之前）放一條路由，把它們送到只有名字、不通知任何人的 `migrated-alerts-shadow`：影子期新舊規則並存，同一件事不能 page 兩次；告警仍看得到（Alertmanager UI、ALERTS series），供影子比對。租戶設定 `_routing_migrated: active`（租戶檔或根目錄平台檔的 `tenants:`）時，這條路由以 `tenant!~` 排除該租戶，它的 migrated 告警就與它的其他告警走同一條路（自己的路由、enforced NOC、root）。不寫或 null 是 `shadow`；`shadow`、`active` 以外的值（`yes`、`Active`、布林、mapping）整棵樹拒收，結束碼 1，finding kind `routing_migrated_invalid`。切換只改 conf.d 再重新產生，規則不動，所以告警的 label set 前後相同。`_routing_enforced.match` 不要寫 `da_migrated`：寫了路由照產出，但印 WARN（`routing_enforced_match_migrated`，不擋，[#4368](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4368)）。

**模式（恰好一個，[#1211](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1211)）**

| 參數 | 說明 |
|------|------|
| `--validate` | 判整棵樹，不寫任何東西（CI 跑 `--validate --strict`）。base：內建 base（只供 Alertmanager 驗證，見下方「Alertmanager 驗證」） |
| `--output-configmap` | 合併後的設定包成 Kubernetes ConfigMap（GitOps PR 流程）。base：`--base-config`，未給為內建 placeholder base |
| `--output-alertmanager` | 合併後的設定輸出為純 `alertmanager.yml`（BYO Alertmanager，或 Prometheus Operator 的 configSecret）。base：`--base-config`，未給為內建 placeholder base |
| `--apply` | 合併進叢集上的 Alertmanager ConfigMap 並 reload（需 kubectl）。base：ConfigMap 的 `alertmanager.base.yml`（第一次為現有的 `alertmanager.yml`，見下方「`--apply` 的來源」） |

不帶模式旗標（只帶 `-o`、只帶 `--dry-run`、什麼都不帶）是呼叫端錯誤，結束碼 2，什麼都不產出。先前的 fragment（render）模式已移除：照檔頭把片段接在自有路由後面的做法，會讓 Watchdog 心跳落進你的預設頻道、custom alert 與 sentinel 告警叫醒你的 NOC——平台的 4 條路由必須在最前面，片段做不到。⚠️ v2.9.0 映像仍是舊行為：不帶模式旗標時輸出片段、結束碼 0，沒有 `--output-alertmanager`，`--apply` 整個取代 `route.routes` <!-- image-caveat: v2.9.0 -->

**合併（三個輸出模式共用；`--output-configmap`、`--output-alertmanager`、`--apply`）**：輸出＝合併（來源 base, conf.d）。base 是**你自己的** Alertmanager 設定，是來源，不是本工具先前產生的輸出；輸出是另一份產物，不能再拿來當 base。這與 Prometheus Operator 的做法相同：它讀使用者的 Secret，把合併結果寫到另一個 `<name>-generated` Secret，從不回寫。所以合併不必分辨 base 裡哪些是產生器寫的：base 的內容保留，加上這次產生的。合併後 `route.routes` 的順序是：

1. 平台 4 條路由（Watchdog、custom alert 隔離、synthetic probe、sentinel sink）與 enforced NOC 路由（`continue: true`）——在最前面，你自己的路由搶不走它們的告警；
2. base 自己的頂層路由，照 base 原順序（送往四個平台 receiver 的除外，見下段）；
3. 租戶路由。

有 `{{tenant}}` enforced routing（每個租戶一條 `platform-enforced-<租戶>` 路由）時，第 2、3 項收在**一條**沒有 matcher、送往 base root receiver 的路由底下，緊接在 enforced 路由之後。原因：Alertmanager 只在沒有任何子路由命中時才送 root，而 enforced 路由（`continue: true`）命中也算——沒有這一層，沒有租戶路由的租戶就收不到 root 的告警。這一層代替 root：底下都沒命中時才送，所以你自己 `continue: true` 的路由已經送過的告警，不會再多送 root 一次。只有一條不分租戶的 `platform-enforced` 路由（receiver 不含 `{{tenant}}`）時不加這一層，路由樹與先前相同：它命中的告警一向不再送 root。⚠️ 加了這一層，你的路由與租戶路由在 Alertmanager 的路由樹裡深了一層，group key 跟著變：第一次載入這份設定時，正在觸發的告警群組會再通知一次。

base 可以寫五個平台 receiver（`watchdog-heartbeat`、`custom-alerts-firehose`、`synthetic-receiver`、`sentinel-sinkhole`、`migrated-alerts-shadow`），比只有名字更完整的定義優先（例如 `watchdog-heartbeat` 以 `url_file` 接你的 dead-man's switch）；例外是 `migrated-alerts-shadow`：它必須只有名字，base 替它接上 integration 時結束碼 1、不寫檔（影子期每件事會 page 兩次；切換要在 conf.d 設 `_routing_migrated: active`）。base 裡送往這五個 receiver 的頂層路由視為平台的，以標準形式只輸出一次、排在最前面（上面第 1 項）。receiver 是 base 的加上這次產生的；inhibit rule 也是 base 的加上這次產生的，不去重。Severity-dedup 規則只由本工具產生（**兩條**涵蓋所有租戶：帶 `da_cluster` 的告警同租戶、同 `metric_group`、同叢集才配對，不帶的同租戶、同 `metric_group` 配對（[#4097](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4097)）；`_severity_dedup: disable` 的租戶在兩條的 `tenant!~` 排除清單裡；沒有任何租戶開著時不產生）：base 裡若有路由產生器自己寫出的 severity dedup 規則（現在的兩條之一、#3899 到 #4097 之間不比對 `da_cluster` 的單一全域規則，或 #3899 之前的 per-tenant 形狀；比對以產生器重建後的 matcher 集合為準：matcher 的空白、順序、引號、一個元素寫多個 matcher、舊式 `*_match` 不影響，但 `tenant!~` 排除清單須是產生器的寫法（排序、去重）） ⇒ 結束碼 1、不寫檔也不 apply——它會原樣進到產物、蓋過 conf.d 的 `_severity_dedup`（含 `disable`）；這通常是舊版產物被當成來源傳回（v2.9.0 寫出的產物都沒有標記行，含 `--apply`）或手抄了產生器的規則。運維在 base 自己寫的 inhibit 規則屬於運維政策：dedup 守衛不判，即使它會蓋過 `_severity_dedup`（含 `disable`）；Watchdog 不得被抑制、platform 告警不得被租戶規則靜音、`equal` 標籤要有存在性 gate 等其他不變式照常適用。`--apply` 時訊息點名 ConfigMap 與它的 `alertmanager.base.yml` key：從叢集上的來源刪掉那些規則再跑（[#3899](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3899)）。⚠️ **Breaking**：先前 repo 自帶的 base（`k8s/03-monitoring/configmap-alertmanager.yaml`）帶兩條手寫的 per-tenant dedup 規則；拿它的舊版或副本當來源（含 `--apply` 叢集上的 `alertmanager.base.yml`）會被拒收，刪掉那兩條再跑。

**來源與產物分開**：每份產物的第一行是 `# GENERATED by da-tools generate-routes …` 註解（Alertmanager 不讀）。base 帶這一行 ⇒ 結束碼 1、不寫檔也不 apply，訊息說它是本工具的輸出、請給來源；`--apply` 對叢集上的來源（兩個 key 都算）也一樣。base 裡出現名稱為 `tenant-*` 或 `platform-enforced*` 的 receiver（這兩個命名空間只有產生器會寫）同樣是結束碼 1；理由見下方「Receiver 名稱不可重複」。刪掉那一行、而且 conf.d 沒有任何 `_routing`／`_routing_enforced`（產物裡沒有產生的 receiver）的產物，也會被上一段的 dedup 規則檢查擋下（結束碼 1）。⚠️ 沒有封住的：這樣的產物若連 dedup 規則都沒有（每個租戶都設 `disable`），仍會被當成來源收下——它沒有任何產生的部分，再合併一次也不會多出東西。`-o`、`--findings-json` 或 `--secret-mounts-out` 與 `--base-config` 指向同一個檔 ⇒ 結束碼 2、不寫檔：寫進去的話來源就沒了。這次執行要寫的檔兩兩之間也一樣：任兩個指向同一個檔 ⇒ 結束碼 2。「同一個檔」照 symlink 解析後的路徑與 inode 判，經 symlink 或 hard link 指到的也算；不是一般檔的（例如 `/dev/null`）寫進去不會取代什麼，不算同一個檔。撞到的目的地一律不寫。`--findings-json` 平常在每一種結束都會寫，但不論模式、也不論命令列能不能解析，都不會寫到命令列上 `-o`、`--secret-mounts-out`、`--base-config`、`--policy` 任一個所指的檔，略過時 stderr 點名撞到的旗標；寫 stdout 的輸出（沒給 `-o` 的設定、值為 `-` 或指向 fd 1 已在寫的檔的 operator 輸出）超過一個也是結束碼 2。這些都在寫出任何東西之前判（[#1560](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1560)）。⚠️ `-o` 永遠是一般檔、不會是 stdout：`-o -` 與 `-o /dev/stdout` 都是結束碼 2（見上方 `-o` 列，[#3107](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3107)）。

**可重複執行**：conf.d 改了就拿**同一份來源**再跑一次。每次都從來源重新渲染，所以移除的租戶不會殘留。conf.d 裡一個租戶都不剩時，`--output-configmap`／`--output-alertmanager` 照樣寫出（來源加上平台路由），`--apply` 則維持「No tenants found」、什麼都不套用，以免指錯 `--config-dir` 時清掉叢集上的路由。

**`--apply` 的來源**：叢集上的 ConfigMap 多一個 key `alertmanager.base.yml` 存來源；`--output-configmap` 產出的 ConfigMap 同樣帶這個 key（它渲染時用的來源），所以走 GitOps 部署的 ConfigMap 之後也能直接 `--apply`。`--apply` 以它為來源渲染，寫回 `alertmanager.yml`（產物）與 `alertmanager.base.yml`（來源）；Alertmanager 會忽略多出來的檔。第一次 `--apply`（ConfigMap 還沒有這個 key）採用現有的 `alertmanager.yml` 當來源；它若已經是先前產生的（第一行是 `# GENERATED by da-tools generate-routes` 標記，或含 `tenant-*` receiver），結束碼 1、不套用——先把你的來源放進 `alertmanager.base.yml` 再跑。⚠️ 升級時：舊版 `--apply` 寫進去的 `alertmanager.yml` 沒有標記行；conf.d 若沒有任何 `_routing`／`_routing_enforced`，裡面也沒有 `tenant-*` receiver，但有舊版產生的 dedup 規則，第一次 `--apply` 會因此結束碼 1、不套用——第一次跑之前先把你自己的設定（不含 dedup 規則）放進 `alertmanager.base.yml`。要改設定請改 `alertmanager.base.yml`（或 git 裡的來源），不要改 `alertmanager.yml`：下一次 `--apply` 會從來源重新渲染它。 **`--apply` 怎麼寫入（[#3900](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3900)）**：讀回叢集上的 ConfigMap，只換掉 `alertmanager.yml` 與 `alertmanager.base.yml` 兩個 key，經 stdin 交給 `kubectl replace --field-manager=da-generate-routes`——設定不經命令列參數（不受參數長度上限）；舊版 `--apply` 或 client-side `kubectl apply` 留下的 `last-applied-configuration` annotation 會被移除（`kubectl replace` 會把整個物件重寫進這個 annotation，大設定會撞回 annotation 上限；之後 client-side `kubectl apply` 也就不會依它刪掉別人加的欄位，只會印缺 annotation 的警告），其他 labels、annotations 與 key（例如 Alertmanager 以 `templates:` 載入的範本）原樣保留；物件在讀取後被別人改過（`resourceVersion` 不同）時 API server 拒收、不覆寫。這兩個 key 若由 kubectl 以外的工具管理（Argo CD、Flux、Helm、operator、kubectl 外掛等，依 `kubectl get --show-managed-fields` 的 `managedFields` 判；讀不到 `managedFields` 也拒絕），結束碼 2、點名該工具、什麼都不套用——改它讀的來源，或先暫停它對這個物件的同步再跑。⚠️ 由 CI job 直接呼叫 `kubectl apply` 部署的物件，擁有者就是 kubectl 本身，分辨不出來。寫入後的值總和（含物件上其他 key；`binaryData` 以解碼後的位元組計）超過 Kubernetes 對 ConfigMap 的上限時結束碼 1、不套用；`immutable: true` 的 ConfigMap 結束碼 2、不套用。

**從 fragment 模式遷移（一次性）**：先前把 fragment 貼進自己設定的人，那份設定含 `tenant-*` receiver，會被拒收。把貼進去的部分（fragment 的 receiver、路由與 inhibit rule）刪掉，留下你自己原本的設定當來源。

**讀法**（ADR-203 步驟 4，[#2906](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2906)）：conf.d 一律經 `da-guard parse-tree`（yaml.v3）讀，與 exporter 同一種讀法；未加引號的 `yes`／`no`／`on`／`off` 是字串。需要 da-guard：`$DA_GUARD_BINARY`，否則 `$PATH` 上的 `da-guard`（da-tools 映像已內建；repo 內 `make da-guard-build`）；沒有或執行失敗時結束碼 2，什麼都不讀；巢狀深到接近 yaml.v3 上限（10,000 層）、本工具解不開 `parse-tree` 的 JSON 時也一樣（實測 9,999 層的巢狀陣列；9,990 層照讀，超過上限則是該檔 `syntax_error`）。`parse-tree` 讀不了的檔（`kind` 見 [ADR-203](adr/203-conf-d-is-parsed-once.md) §2）整份略過並在拒收訊息裡帶上 `kind`。`validate-config`、`policy-engine`、`explain-route`、`notification-tester` 經產生器讀 conf.d，同樣需要 da-guard。

**語法**

```bash
da-tools generate-routes --config-dir <path> {--validate | --output-configmap | --output-alertmanager | --apply} [options]
```

**必需參數**

| 參數 | 說明 |
|------|------|
| `--config-dir <PATH>` | 租戶配置目錄 |
| 模式旗標 | 恰好一個，見上方「模式」；沒給是結束碼 2 |

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `-o, --output <FILE>` | 輸出至檔案。**只有 `--output-configmap` 與 `--output-alertmanager` 會讀它，且不能配 `--dry-run`**；配 `--validate` / `--apply` / `--dry-run` 是呼叫端錯誤（結束碼 2），不會靜默不寫（#1650）。只帶 `-o` 不帶模式旗標也是結束碼 2。檔案整份取代（同目錄的暫存檔改名蓋上，讀者只會看到舊檔或新檔），權限 `0600`；`-`、`/dev/stdout`、`/dev/null` 等裝置、FIFO、目錄、或正是本次 stdin／stdout／stderr 重導的檔，都在執行前以結束碼 2 拒收；空值（`-o ""`，常見於沒設的變數）在解析時就是結束碼 2（要印到 stdout 就不帶 `-o`；要寫名為 `-` 的檔請給 `./-`）。⚠️ 無法取代的檔——目錄不可寫（非 root）、sticky 目錄裡別人的檔、單檔 bind mount（`docker run -v 檔:檔`、k8s `subPath`）——結束碼 2、舊檔不動，請掛目錄；hard link 的另一個名字保留舊內容；既有檔的 xattr 不保留（[#3107](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3107)） | stdout |
| `--output-configmap` | 模式：合併後的設定包成完整 Kubernetes ConfigMap YAML | false |
| `--output-alertmanager` | 模式：合併後的設定輸出為純 `alertmanager.yml`（BYO Alertmanager，或 Prometheus Operator 的 configSecret）。與 `--output-configmap` 同一個合併、同樣的檢查，只是不包 ConfigMap；帶 `--namespace` / `--configmap` 是結束碼 2。⚠️ v2.9.0 映像沒有這個旗標 <!-- image-caveat: v2.9.0 --> | false |
| `--base-config <FILE>` | 你自己的 Alertmanager 設定（來源），產生的路由合併進去，見上方「合併」。不是本工具的輸出：含 `tenant-*`／`platform-enforced*` receiver、或產生器自己寫出的 severity dedup 規則，是結束碼 1，`-o` 指向同一個檔是結束碼 2。**只有 `--output-configmap` 與 `--output-alertmanager` 會讀它**；用在其他模式是呼叫端錯誤（結束碼 2），不會被靜默忽略。以 Alertmanager 自己的載入函式讀（`da-read alertmanager`，[ADR-203](adr/203-conf-d-is-parsed-once.md) §12）：必須是 Alertmanager 收得下的完整設定，至少有 `route:` 與它指名的 `receivers:`；`global:`、`inhibit_rules:` 可省略、補內建預設；值是 Alertmanager 的讀法（時長寫成它的拼法，例如 `300s` 是 `5m`） | 內建預設（**僅在未提供本旗標時**；供了但讀不到、載入函式拒收（含缺 `route:`）、或沒有 `da-read` 一律結束碼 2，不會退回預設）。⚠️ **Breaking**：先前缺 `route:` 的檔會補內建 route |
| `--dry-run` | 僅輸出預覽，不寫入檔案。**只有 `--output-configmap` / `--output-alertmanager` 讀它**；`--validate` / `--apply` 不讀（結束碼 2），不帶模式旗標也是結束碼 2 | false |
| `--validate` | 僅驗證，不輸出。conf.d 裡任何解析不了的租戶檔 → 結束碼 1，不分 `--strict`（#1460）。其餘檢查都通過後，還會以**內建預設 base** 組出完整設定交給 Alertmanager 的設定載入器（見下方「Alertmanager 驗證」；#2260）。另外報出沒有讀取端讀的鍵：共用判決（[ADR-205](adr/205-keys-no-reader-reads-are-judged-by-measurement.md)；validate-config 的 `routes` 列就是這次執行），每行以 `key verdict:` 開頭印在 stderr，在 `--findings-json` 裡是 `key_unread`、`key_disable_noop`、`key_disable_cascade`、`key_profile_not_judged`、`key_value_unread`（讀取端讀不懂的保留鍵值，#3591）、`key_dead_entry`（排程裡永遠不會送出的條目，#3502）、`key_schedule_unread`（保留鍵寫了讀取端不讀的時窗或 expires，#3834）、`key_series_collision`（同一租戶的兩個鍵送出同一條 series，[#5198](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5198)）或 `key_verdict_incomplete`。判決說會擋的（error 級的 finding）與判決給不出來的那一行以 `ERROR:` 開頭、`blocks: validate`，讓 `--validate` 結束碼 1；da-guard 本身的問題（找不到、太舊、壞掉）結束碼 2，與 validate-config 相同；warning／notice 是 `blocks: never`（[#3016](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3016)）。另印出 exporter 對租戶 key 的兩項檢查（da-guard served-values 的 `key_checks`）：`version` label 不合 exporter 檢查的維度 key（`key_version_label`）與舊拼法的 key（`key_renamed`，#1231），同樣 `blocks: never`。那一行由產生器用固定句型組成：租戶、檢查的 kind、指標名、key（帶 label 的 key 一定印成 `<key:xxxxxx>` 替身）、改名類再加替代的指標名，接 exporter 那個 kind 的固定說明；作者寫的 key 與 label 值不原樣出現（[#3703](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3703)）。產生器本身不再判鍵名，輸出模式不對未知 key 印 WARN（[ADR-205](adr/205-keys-no-reader-reads-are-judged-by-measurement.md) §11）。被拒收的樹不判；產生器容器在產生器裡不判（它在放行之後另判，見下方〈鍵的判決〉） | false |
| `--strict` | 下列情況報 ERROR 並結束碼 1（CI 跑 `--strict`）：domain-policy（ADR-104）違規（不加時為 WARN）；`routes[i].match` 的值或 `overrides[i].alertname`／`metric_group` 是 yaml.v3 讀成的非字串（未加引號的 `8`、`true`、`2001-12-15`、`~` 等，#2431、#2906；`yes`／`on`／`1:30` 是字串；修法是加引號。不加時 routes 條目以 WARN 略過、override 則以 `str()` 渲染，如 `alertname="True"`；值為 `0`、`false` 這類假值時視同沒有 matcher：該 override 略過，`--validate` 也擋）；`group_by` 的元素不是非空字串（未加引號的 `8`、`true` 等）、重複、或 `...` 與其他 label 並存（#2503；不加時該元素以 `WARN … skipping` 略過後輸出，略過後為空就不輸出 `group_by`）；租戶 `_routing` 既不是 mapping 也不是停用字串、或 `_routing_defaults` 不是 mapping（#2341；不加時以 `WARN … skipping` 略過：該租戶不產出 route／該層不貢獻，`--validate` 也擋）；`--apply`／`--output-configmap`／`--output-alertmanager` 合併時 `equal:` 標籤沒有 presence gate 的 inhibit rule（#1132，不加時為 WARN）；同三個模式下，沒有 `_routing` 的租戶有 page-mode custom alert 落到沒有 integration 的 `custom-alerts-firehose`（#1211，見下方；不加時為 WARN，顯式 `_routing: disable` 不升級）；同三個模式下，你自己的 base（`--base-config`，或 `--apply` 時叢集上的設定）裡 `watchdog-heartbeat` 沒有 integration（`watchdog_undelivered`，見下方；不加時為 WARN，內建 base 不升級） ⚠️ `--strict` **不包含**憑證拒收（`credential_plaintext`／`credential_unjudged`，[#1560](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1560)）：只有 `--validate`（或 validate-config）擋它，`--output-*` 與 `--apply` 加了 `--strict` 也只印出、照常輸出；CI 與 BYO 的閘門要用 `--validate`。 | false |
| `--apply` | 模式：以叢集 ConfigMap 的 `alertmanager.base.yml` 為來源渲染（第一次沒有這個 key 時採用現有的 `alertmanager.yml`，它若已是產生的則結束碼 1、不套用），寫回 `alertmanager.yml`（產物）與 `alertmanager.base.yml`（來源）並 reload（需 kubectl），見上方「`--apply` 的來源」。來源裡你自己的路由、receiver、inhibit rule 保留。⚠️ **行為變更**：先前整個取代 `route.routes`，叢集上你自己的子路由會消失；v2.9.0 映像仍是舊行為 <!-- image-caveat: v2.9.0 --> | false |
| `--namespace <NS>` | ConfigMap 所在 namespace。**只有 `--apply` / `--output-configmap` 會讀它**，其他模式（含 `--output-alertmanager`）結束碼 2 | `monitoring` |
| `--configmap <NAME>` | ConfigMap 名稱。**只有 `--apply` / `--output-configmap` 會讀它**，其他模式（含 `--output-alertmanager`）結束碼 2 | `alertmanager-config` |
| `--yes` | 搭配 --apply 跳過確認提示。**只有 `--apply` 會讀它**，其他模式結束碼 2 | false |
| `--policy <FILE>` | 策略 YAML 的**路徑**，內含 `allowed_domains:` 清單（省略＝不限制）。⚠️ 這裡吃的是檔案路徑，不是逗號分隔的域名；供了但讀不到會 exit 2（#1556）；檔裡沒有 `allowed_domains` 鍵（空檔、只有註解、鍵拼錯）或清單有非字串項目也是 exit 2，要明示不限制請寫 `allowed_domains: []`（#1649）。可選填 `min_generator_version: "X.Y.Z"`：執行的 da-tools 比它舊（或讀不到自己的版本）時 exit 2，修法是調高 da-tools 版本；值不是 `X.Y.Z` 形式也是 exit 2（#2901）。檔裡只能有 `allowed_domains`、`min_generator_version`、`shared_secrets` 三個鍵，其他鍵 exit 2；custom rule lint 的鍵（`denied_functions` 等）會指向 `validate-config --lint-policy`／`lint --policy`——lint 政策是另一份檔（⚠️ Breaking，[#3797](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3797)）。⚠️ v2.9.0 映像仍是舊行為 | （不限制） <!-- image-caveat: v2.9.0 --> |
| `--secret-mount-root <PATH>` | receiver 憑證欄位寫成 `secretRef` 時（[#1560](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1560)），render 成 Alertmanager 的 `<field>_file: <PATH>/<secret-name>/<key>`：自己的 Secret 是 `da-<tenant>`，共用的是 `--policy` 檔 `shared_secrets` 條目的 `secret`。必須是 Alertmanager 容器內掛載 Secret 的絕對路徑；不是絕對路徑、含換行或 `..` 段時結束碼 `2`。只影響產出的路徑，不影響判定。`--policy` 檔可另加 `shared_secrets: {<別名>: {secret: <名稱>, fields: [<完整欄位路徑>, ...]}}` 列出可共用的 Secret：`fields` 寫完整路徑（`api_url`、`auth_password`、`http_config.basic_auth.password`；header 那一列寫 `http_config.http_headers.*.secrets[]`），⚠️ BREAKING：只寫 `http_config` 會讓整份 policy 不可用（以前它一次開放 8 列）；寫壞時整份 policy 不可用（結束碼 `2`）。`auth_password` 與 `http_config` 底下的欄位只有不帶 `{{tenant}}` 的平台級 `_routing_enforced` 能用共用 Secret（目的地仍要通過 `allowed_domains`、`follow_redirects: false`、不設 `proxy_url`；不能設的是設定本身指定的 proxy，也就是 `proxy_url`；`proxy_from_environment: true` 允許：它讀的是 Alertmanager pod 的 `HTTPS_PROXY` 等環境變數，由平台部署者決定，上游也不允許它與 `proxy_url`、`no_proxy` 同時設定）。規則與掛載契約見 [通知路由與收件者](integration/notification-routing.md#憑證放在-secret) | `/etc/alertmanager/secrets` |
| `--secret-mounts-out <PATH>` | 另外把產出的設定**實際會讀**的 Secret 掛載寫成 JSON 到 PATH（`schema: da-tools.secret-mounts/v1`，[#1560](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1560)）：`mount_root`、`mounts`（每個 Secret 的 `name` 與它被讀的 `keys`，依名稱排序）與 `other_files`。清單從寫出的那份設定（以 Alertmanager 的讀法讀回）走訪每個 `*_file` 欄位、`http_headers` 的 `files` 與頂層 `templates`（glob 在名稱那段 ⇒ `other_files`；只在 key 那段 ⇒ 列名稱、不列 key），所以 `--base-config` 自己的路徑（例如 `watchdog-heartbeat` 的 `url_file`）也在內；`<mount_root>/<名稱>/<key>` 形狀的列進 `mounts`，其餘路徑（根目錄外、或根目錄下不是兩段的）列進 `other_files`，要由部署另外提供。只有名稱與 key，不含值。只有 `--output-alertmanager`／`--output-configmap` 讀它，而且不能與 `--dry-run` 同用；帶 `--validate`／`--apply`／`--dry-run` 結束碼 2。與 `-o`、`--findings-json` 或 `--base-config` 同一個檔（含經 symlink、hard link 指到的）結束碼 2（見下方「來源與產物分開」）。設定寫完後才寫清單；以 operator 輸出寫入（見上方「輸出路徑」），沒給 `-o`（設定寫 stdout）時 `-` 結束碼 2；給了 `-o` 時 `-` 讓這次執行自己印的訊息改寫到 stderr，stdout 只有這份清單（與 `--findings-json -` 相同）；兩者都寫 `-` 是同一次執行的第二個 stdout 輸出，結束碼 2、什麼都不寫。Operator 路徑把它交給 `operator-check --secret-mounts` 對照 Alertmanager CR 的 `spec.secrets`（見 [§operator-check](#operator-check)） | （不寫） |
| `--findings-json <PATH>` | 另外把這次執行**印出的** finding（warning stream 與拒收訊息的每一行）寫成 JSON 到 PATH，格式見下方「結構化 finding」。所有模式都讀它；每一種結束（含拒收、呼叫端錯誤、參數錯誤與程式例外）都會寫，以 operator 輸出寫入（見上方「輸出路徑」：`-` 即 stdout，寫入失敗留空檔），PATH 上不會留下前一次執行的文件。stdout、stderr 與結束碼不變；PATH 寫不進去是結束碼 2（#2766）。⚠️ v2.9.0 映像沒有這個旗標 <!-- image-caveat: v2.9.0 --> | （不寫） |
| `--show-loader-reason` | Alertmanager 的設定載入器拒收時（`--validate`、`--output-*`、`--apply` 的閘門，以及 `--base-config`、`--apply` 讀叢集上的設定），連同載入器自己的理由一起印。預設不印：那段理由是 Alertmanager 的原文，會把 conf.d 裡寫的值（proxy URL、label 名稱、TLS 版本……）原樣引出來，所以預設只說「載入器拒收」並點名本旗標（[#3703](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3703)）。給在本機除錯的人用；輸出會被轉給別人看的地方（別人讀得到的 CI log、服務）不要開。產生器容器（`generator-service`）從不帶它 | false |

**輸出**

每個模式 stdout 都先印一行 `Config files: N read, M skipped (<檔名>)`（#1460）——N / M 來自結構化紀錄，不是 stderr 的 WARN 行；M > 0 且被跳過的是租戶檔時，這次執行不會再往下產出任何結果。

**階層式 conf.d（[#2326](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2326)）**：讀整棵樹（與 exporter 同一套走訪規則：隱藏目錄略過、只有 README 的目錄不貢獻任何東西），任何深度的租戶都產生 route。語意見 [ADR-201 §9](adr/201-conf-d-defaults-are-inherited-level-by-level.md#9-路由設定沿目錄逐層繼承)：`_routing_defaults` 先取根目錄任一 `_` 檔，再依序取租戶路徑上每一層子目錄 defaults 載體（`_defaults.yaml`／`.yml`）頂層的 `_routing_defaults`，逐頂層鍵淺合併、深層勝出；`_routing_profiles.yaml` 與 `_domain_policy.yaml` 可放子目錄，只作用於該子樹，各層 policy 疊加判定。以下情況**所有模式**回 2、什麼都不產出不寫入：子目錄任一檔有 `_routing_enforced`（沒被選中的 defaults 載體除外，見下方「一個目錄只讀一份 defaults 載體」）；子目錄層 `_routing_defaults` 的 `receiver` 或 `overrides` 寫成 null；同一個 routing profile 名稱定義在兩個檔（含根目錄 `.yaml` 與 `.yml` 並存）。同一個租戶 id 由兩個租戶檔宣告則是所有模式回 1（`FAIL: N tenant(s) declared in more than one file`）。子樹 policy 的 `tenants:` 點名子樹外的租戶：`--strict` 下為 ERROR（回 1）、否則 WARN，該條目不生效。子目錄平台檔的 `tenants:` 區塊照舊無人讀，只印 WARN。子目錄裡不是 defaults 載體的 `_` 檔帶 `_routing_defaults` 不會被讀，`--validate` 回 1 並點名該檔；租戶區塊為 null（`t:` 沒有內容）同樣算一次宣告。⚠️ v2.9.0 映像只讀頂層，子目錄的租戶沒有 route、結束碼 0 <!-- image-caveat: v2.9.0 -->

**一個目錄只讀一份 defaults 載體（[#2906](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2906)）**：同一個目錄（根目錄或任一子目錄）有不只一份 defaults 載體拼法（`_defaults.yaml` 與 `_defaults.yml` 並存，或大小寫不同的拼法）時，每個平面都只讀其中一份（`.yaml` 優先，規則同 exporter；[#1674](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1674)），另一份整份不讀。產生器對每一份沒被選中的檔印 `WARN: <檔案> is not read: … only <實際讀的檔> is read, on every plane (#1674); merge them into one file, skipping`，`--validate`（不論有沒有 `--strict`）對這行回 1，`validate-config` 的 `routes` 列因此 FAIL；`--output-configmap`、`--output-alertmanager`（含 `--dry-run`）、`--apply` 照常產出、結束碼不變；經 tenant-api 的寫入因此回 422 `GENERATOR_FINDINGS`，直到兩份併成一份。產生器不打開那份檔：裡面寫了什麼（`_routing_enforced`、壞掉的 YAML）結果都一樣，不另報其他 finding。finding kind 為 `unselected_defaults_carrier`，與 `da-guard parse-tree` 的 `not_read` reason 同名。哪一份不讀，一律以 parse-tree 的 `not_read` 為準：自己走訪目錄的工具照它跳過並點名——`check_routing_profiles` 在 stdout 印 `skipped <N> file(s) no reader reads (da-guard parse-tree's not_read): …`。修法：把兩份併成一份。⚠️ **變嚴格**：過去這種樹只在 stderr 印一行 multi-carrier WARN、`--validate` 回 0；子目錄沒被選中的拼法帶 `_routing_enforced` 時則是所有模式回 2，現在改為只有 `--validate` 回 1。⚠️ v2.9.0 映像不報這行、`--validate` 回 0：根目錄的兩份都讀，子目錄整個不讀 <!-- image-caveat: v2.9.0 -->

**租戶 id（[ADR-202](adr/202-single-source-for-the-legal-tenant-id-character-set.md)）**：租戶 id 必須是 DNS-1123 label——1–63 個小寫英數與 `-`，首尾為英數（規則只寫在 `tenant-config.schema.json` 的 `definitions.tenantId`）。conf.d 只要宣告一個不合法 id（空字串、含大寫、`_`、`.`、空白，或超過 63 字元），**所有模式**（`--output-configmap`、`--output-alertmanager`、`--dry-run`、`--apply`、`--validate`，不分 `--strict`）都回 1、什麼都不寫出也不套用，訊息開頭 `FAIL: N invalid tenant id(s)`，逐一點名並引用規則說明。不是只略過那個租戶：略過會部署出少了它的設定，它的告警落到 root receiver，而出貨的 `default` 是空 receiver。修法是改名；全數字的 id 要加引號。⚠️ v2.9.0 映像不檢查租戶 id，照樣產出 <!-- image-caveat: v2.9.0 -->

**布林與列舉欄位只依型別與值（[#2906](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2906)）**：下列欄位型別不對或值不認得時，**所有模式**（`--output-configmap`、`--output-alertmanager`、`--dry-run`、`--apply`、`--validate`，不分 `--strict`）都回 1、什麼都不寫出也不套用，訊息開頭 `FAIL: N config problem(s) — nothing was generated, written or applied:`，逐一印 `ERROR (field type): …`；`validate-config` 的 `routes` 列同樣 FAIL。布林欄位只收布林：`_routing_enforced.enabled`（null 也不收；省略照舊是不啟用）、domain policy 的 `constraints.require_critical_escalation`、receiver 的 `send_resolved`、email 的 `require_tls`、webhook 的 `http_config.proxy_from_environment`（後四者 null 算沒設；receiver 不論寫在租戶 `_routing`、`overrides`／`routes` 條目、`_routing_defaults`、routing profile 或 `_routing_enforced` 都判，沒有租戶引用的 profile 也判）。加引號的 `"true"`、`"yes"`、`"off"` 一律是型別錯誤，不再換成它拼出的布林。租戶的 `_severity_dedup` 由 exporter 判讀（[#3621](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3621)）：產生器整棵樹讀完後問一次 `da-guard served-values --config-facts`（custom-alert 送達檢查讀同一份，[#4535](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4535)），每個租戶的模式取自 exporter 自己的合併（平台檔 `tenants:` 條目是預設、租戶檔覆寫，`~` 刪除平台的值）與詞表（`enable`／`enabled`／`on`／`true`、`disable`／`disabled`／`off`／`false`，去掉前後空白、不分大小寫；布林；null 是預設 enable），產生器不另有詞表；子目錄 `_defaults.yaml` 與 profile 的 `_severity_dedup` exporter 不套用，模式也不受影響。exporter 讀不懂的值（`"no"`、`"yes"`、`""`、數字；不論寫在租戶檔還是平台檔 `tenants:` 條目）過去一律當成 enable，現在拒收；寫成排程（`{default: …, overrides: […]}` 或帶 `expires:`）也拒收——reserved key 沒有排程，exporter 只讀 `default`。每次執行都比對產生器與 exporter 載入的租戶集合（產生器自己拒收的無效 id、以及它不載入的非 mapping 條目不算）；不一致時回 2，訊息指出哪一邊多了哪些租戶，有檔被 exporter 丟掉時一併指名；`da-guard` 找不到、比本工具舊（寫不出 `severity_dedup` 欄位）或執行失敗也回 2。⚠️ v2.9.0 映像仍以產生器自己的詞表判讀，不比對租戶集合 <!-- image-caveat: v2.9.0 -->。未加引號的 `enabled: yes`、`send_resolved: off`、`_severity_dedup: no` 也拒收：產生器經 `da-guard parse-tree` 以 yaml.v3 讀，它們是字串。`group_by` 只收 list 或 null（[#3284](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3284)）：寫成字串（`group_by: alertname`）、數字、布林或 mapping 一律拒收，不會被當成只有一個 label 的 list——過去產生器把它當成沒寫，route 上沒有 `group_by`、改繼承上層的分組，`--strict` 也是結束碼 0。產生器讀 `group_by` 的每一處都判：租戶 `_routing`（租戶檔與根目錄平台檔 `tenants:` 區塊）的主 route 與 `overrides`／`routes` 條目、每一層 `_routing_defaults` 的主 route 與 `overrides` 條目、routing profile（含 `overrides`／`routes` 條目，沒有租戶引用的也判）、`_routing_enforced`。null 照舊是沒寫（繼承上層），`[]` 照舊不輸出 `group_by`；list 的元素另見 `--strict` 一列（#2503）。修法：寫成 `group_by: [alertname]`。finding kind 依欄位為 `routing_enforced_enabled_invalid`、`domain_policy_unusable`、`invalid_receiver_field`、`severity_dedup_invalid`、`routing_group_by_invalid`（`group_by`）。domain policy 寫不成可執行的約束時，也照這條規則整棵樹拒收（[#3116](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3116)）：凡是報 `domain_policy_unusable` 的情況都是，判定集中在同一處——policy 本身或 `constraints` 不是 mapping；`tenants` 不是 list 或有項目不是 tenant id；`forbidden_receiver_types`／`allowed_receiver_types`／`enforce_group_by` 不是 list，或 `enforce_group_by` 有項目不是非空字串（規則與 `group_by` 的項目相同，過去 mapping 項目讓產生器以 rc 2 中止）；receiver 類型清單有一項不是產生器做得出來的類型（`email`、`pagerduty`、`rocketchat`、`slack`、`teams`、`webhook`；拼錯的 `webhok`、`opsgenie`、未加引號的 `yes`、`1`、`~`、mapping 都算）；`max_repeat_interval`／`min_group_wait` 讀不出（`banana`、`-1h`）；`require_critical_escalation` 不是布林；整份 `_domain_policy.yaml` 不能用（語法錯、不是 UTF-8、頂層或 `domain_policies:` 不是 mapping）；`domain_policies:` 寫在 `_domain_policy.yaml`／`.yml` 以外的檔（`_defaults.yaml`、租戶檔、其他 `_` 開頭檔，任何深度；[#3126](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3126)）——那個 block 不論內容都不會被讀，訊息點名該檔並指出要搬到同目錄的 `_domain_policy.yaml`（子目錄的只作用於該子樹），過去只有 `--strict` 擋、非 strict 只印一行 WARN。訊息逐項說明原因與修法。過去除了 `require_critical_escalation` 以外都只在 `--strict` 擋，非 strict 時那個約束、那個 policy 或整份檔的 policy 靜默不生效，結束碼 0；拼錯的 allowed 類型則讓每個 receiver 都違規、訊息卻不指出是清單本身寫錯。null 照 schema 都是不生效、照收：null 的 policy、`constraints` 與各 constraint 值是「沒有約束」，`tenants: null` 是不套用任何租戶，`domain_policies:` 沒有值是沒有任何 policy（後兩者過去被判為不可用）。修法：布林寫成未加引號的 `true`／`false`，`_severity_dedup` 寫 `enable` 或 `disable`，domain policy 照訊息逐項修正。⚠️ v2.9.0 映像照舊接受這些寫法 <!-- image-caveat: v2.9.0 -->

**路由區塊不收檔案型欄位（[#3257](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3257)）**：租戶 `_routing`、routing profile、`_routing_defaults`（含被略過的 `routes`）、`_routing_enforced`，以及寫在不被讀的位置的路由（`defaults:` 底下、threshold profile 的 `_routing`），整個區塊任何一層（含 receiver、`http_config` 底下各層與 header 名稱；只有 `match` 的 label 名稱不判）只要有以 `_file`、`_ref` 結尾的鍵，或名為 `files` 的鍵（`bearer_token_file`、`basic_auth.password_file`、`tls_config.key_file`、`oauth2.client_secret_ref`、`http_headers` 的 `files` 等），**所有模式**都回 1、什麼都不寫出也不套用，與上一段同一個拒收（`ERROR (field type): … sets '<路徑>': a key ending in _file or _ref, or a 'files' list, …`）：這些欄位會讓 Alertmanager 讀取它自己容器內的檔案或找它沒有的 secret manager。判斷是規則（鍵名結尾），不是欄位清單，schema 以 `definitions.fileReferenceKey` 寫同一條。憑證請直接寫值；平台自己的憑證寫在 `--base-config` 裡平台自己的 receiver，不受這條限制。另外，`--base-config` 的 `global` 若設了 receiver 會繼承的憑證——任何 `smtp_auth_*`（email receiver 沒寫 auth 時繼承，送往租戶指定的 smarthost），或 `global.http_config` 的 `basic_auth`／`authorization`／`bearer_token`／`bearer_token_file`／`oauth2`，以及 `http_headers` 裡帶非空 `secrets`／`files` 的 header（沒寫 `http_config` 的 receiver 繼承，送往租戶的 URL）——`--output-configmap` 在讀 conf.d 之前就回 1、不寫檔，`--apply` 對叢集上的設定同樣回 1、不套用。遷移：把憑證移到 base config 裡平台自己的 receiver（例如平台的 email receiver 自帶 `auth_password`），`global` 不再放可被繼承的憑證。TLS client 憑證與私鑰（`tls_config`、`smtp_tls_config`）不在此列：私鑰只在 mTLS 握手時證明憑證身分，不會送出。⚠️ v2.9.0 映像兩者都不檢查，照樣產出 <!-- image-caveat: v2.9.0 -->

**不屬於任何出貨規則包的 override 群組（[#3692](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3692)）**：`overrides[i].metric_group` 的值不是任何出貨規則包告警的 `metric_group` 時，印 `WARN: <租戶>: override[i] metric_group str '<值>' is the group of no shipped rule pack alert …`（finding kind `unknown_override_metric_group`），route 照常產出，`--validate`、`--strict` 與 `validate-config` 都不因此回 1：值可能來自你自己的規則（`migrate_rule` 的產出、自帶的規則包）。`slo_` 開頭的值是 custom alert 的 SLO 告警，不報。出貨群組有改名時（例如 `liveness` 改為 `mariadb_liveness`／`mongodb_liveness`），留在 override 裡的舊值就是這一行。

**產生器不讀的鍵（[#2960](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2960)）**：租戶 `_routing`、routing profile、`_routing_defaults`（根目錄與子目錄載體）、`_routing_enforced`，以及其下的 receiver、`overrides` 條目、`routes` 條目的 receiver，只讀固定的鍵（`receiver`、`group_by`、`group_wait`／`group_interval`／`repeat_interval`、`overrides`、`routes`；override 另讀 `alertname`／`metric_group`；`_routing_enforced` 讀 `enabled`、`match`，不讀 `overrides`／`routes`；receiver 讀其型別的欄位）。寫了其他鍵——`continue`、`mute_time_intervals`、`active_time_intervals`、`matchers` 這類 Alertmanager 欄位，或拼錯的 `recevier`、`enabeld`——產出的設定與沒寫時相同，所以逐鍵印 `WARN: <位置>: '<鍵>' is not read by the route generator (…)`，附上是哪類欄位或「你是不是要寫」的建議；`--validate` 與 `validate-config` 對這行回 1，`--output-configmap`、`--output-alertmanager`（含 `--dry-run`）、`--apply` 照常產出、結束碼不變。鍵一律照原文讀（`1:`、`on:` 也算），null 鍵不算；`http_config` 底下不看，它原樣交給 Alertmanager。鍵的清單以產生器實際讀的為準，JSON schema 釘在同一份上；finding kind 為 `routing_key_ignored`。da-guard 不判這些鍵，樹上有路由內容時只列為未判定證據（exit 4）；經 tenant-api 的寫入由產生器判，回 422 `GENERATOR_FINDINGS`；直接寫產生器不讀的 `_routing*` 鍵時，由鍵的判決擋下（400）。`routes` 條目自己的鍵照舊由該條目的檢查處理（整條略過）。`_routing` 開頭的鍵也照確切名稱判定（[#2983](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2983)）：租戶設定只讀 `_routing`、`_routing_profile` 與 `_routing_migrated`，`_` 檔的最上層只讀 `_routing_defaults` 與 `_routing_enforced`；其他 `_routing*` 鍵——拼錯的 `_routing_profle`、`_routing_defualts`，寫錯地方的 `_routing_defaults`（寫在租戶裡），或已不讀的扁平鍵 `_routing_receiver_type`——印 `WARN: <租戶或 top level in <檔案>>: '<鍵>' is not a key the route generator reads (…)`，判定與上面相同。不以 `_routing` 開頭的拼法（`_routng`）由共用判決報（`key verdict:` 那行，原因 `unregistered`），等級 error，會擋：`--validate` 結束碼 1。⚠️ v2.9.0 映像不報這些鍵，`--validate` 回 0 <!-- image-caveat: v2.9.0 -->

**`_routing_enforced.match` 只收 list（[#2989](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2989)）**：`match` 是 Alertmanager matcher 字串的 list（`['severity="critical"']`）。寫成 `routes[i].match` 的 mapping 寫法（`{severity: critical}`）、單一字串、數字或布林，或 list 裡有不是非空字串的元素（照 yaml.v3 的讀法：`[1]`、`[~]`、`[true]`、`['']`、`[{severity: critical}]`）時，該 `_routing_enforced` 區塊不啟用：不產出 enforced route（`{{tenant}}` 寫法也一樣，一條都不展開），印 `WARN: _routing_enforced in <檔案>: 'match' must be a list of Alertmanager matcher strings … skipping`，`--validate` 與 `validate-config` 回 1；`--output-configmap`、`--output-alertmanager`（含 `--dry-run`）、`--apply` 照常產出、結束碼不變，而此時這個區塊不產出 NOC 路由（不是收全部），部署前務必跑 `--validate`。停用的區塊（`enabled: false`）不判。名稱順序上較早的根目錄 `_` 檔若已啟用 `_routing_enforced`，該區塊照常生效。省略 `match` 或寫 null 照舊是不加 matcher。先前這種寫法被靜默丟棄，NOC route 因此收全部告警。⚠️ v2.9.0 映像仍靜默丟棄、`--validate` 回 0 <!-- image-caveat: v2.9.0 -->

**時長寫法（[#2490](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2490)）**：`group_wait`／`group_interval`／`repeat_interval`（租戶 `_routing`、overrides、`routes` 條目、`_routing_defaults`、`_routing_enforced`、routing profile）照 Alertmanager 的讀法判定——整數加單位、由大到小、每個單位最多一次（`y`、`w`、`d`、`h`、`m`、`s`、`ms`），或單獨一個 `0`；規則只寫在 `tenant-config.schema.json` 的 `definitions.duration`。`1h30m`、`90m`、`1d` 照用（再套上下界護欄）；小數（`1.5h`）、單位倒序（`30m1h`）或重複（`1h1h`）、`ns`／`us`、正負號、前後空白、超過約 292 年的值，Alertmanager 會拒收整份設定，所以產生器把它換成平台預設值並印 `WARN: … invalid <參數> '<值>' …`，`--validate` 與 `validate-config` 對這行回 1；輸出模式與 `--dry-run` 照常產出（換成預設值的那份）、結束碼不變。⚠️ v2.9.0 映像把 `1h30m` 換成平台預設、把 `1.5h` 原樣交給 Alertmanager，`--validate` 都回 0 <!-- image-caveat: v2.9.0 -->

**憑證不收明文（BREAKING，[#1560](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1560) ⑤-b）**：每個檔裡**寫的原始值**（不是合併後的）只要是寫出來的憑證——只收參照的欄位（slack `api_url`、pagerduty `service_key`、email `auth_password`、webhook `http_config` 的認證欄位等）寫了值、webhook `url` 或代理 `proxy_url` 帶 userinfo、出現 `proxy_connect_header`——每一處印一行 `ERROR (credential): <檔>: <位置> …`（kind `credential_plaintext`，只寫類別 `needs_reference`／`userinfo`／`proxy_credential`，不印值）。判定讀不了的 receiver（`type` 不是已知型別、receiver 不是 mapping、`overrides`／`routes` 不是 list 或其中一項不是 mapping、routing 區塊裡任何 receiver 形狀的值不在走訪器讀的位置上，reason `not_walked`）也是一行（kind `credential_unjudged`）；租戶自己 `_routing` 裡的這類形狀錯誤，render 也會另報（`unknown_receiver_type` 等），同一處可能兩行。檔案頂層的 `_routing`（沒有 plane 讀）也判。沒有租戶綁定的 profile、被蓋掉的 `_routing_defaults`、沒有 plane 讀的位置一樣判。`--validate` 時結束碼 `1`；只 render 的模式照常輸出、不改結束碼。判定表與替代寫法（代理認證改由 Alertmanager 的 `HTTPS_PROXY`，租戶寫 `proxy_from_environment: true`）見 [通知路由與收件者](integration/notification-routing.md#憑證放在-secret)；遷移用 [`migrate-credentials`](#migrate-credentials)。

**結構化 finding（`--findings-json`，[#2766](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2766)）**：頂層是 `schema`（`da-tools.findings/v1`）、`generator_version`（da-tools 版本，讀不到為 null）、`config_dir`、`exit_code`（這次執行實際的結束碼）、`validate`／`strict`（這次是否帶了該旗標；有些 `blocks: strict` 的 finding 只在 `--strict` 時才會產生（例如 `domain_policies:` 寫在產生器不讀 policy 的檔裡，[#3126](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3126)），所以不帶時沒列出不代表沒有；違反 domain policy 這類則不帶也會以 WARN 列出）與 `findings`。每筆 finding 有 `kind`（穩定的 snake_case 代號；與 [§guard](#guard) 表裡同義的 kind 同名——該表的路由類 kind 只保留定義，da-guard 已不產出；`_routing_profile` 指向沒有定義的 profile 目前仍是 `unclassified`，不是表裡的 `unknown_routing_profile`；`unclassified` 表示還沒分類，只有文字可依賴）、`severity`（SARIF 等級：`error`／`warning`／`note`）、`blocks`（何時讓產生器失敗：`always` 所有模式、`strict` 加 `--strict` 時、`validate` 加 `--validate` 時、`never`）、`tenant`／`policy`／`file`（相對於 `--config-dir`）／`field`（不知道時為 null）與 `message`（印出的那一行，只去掉開頭縮排）。`tenant` 為 null 的擋下類 finding 視同影響整份設定，不是「與任何租戶無關」。只收 warning stream 與拒收訊息裡這次印出的行（讀檔階段直接印出的少數 WARN 不在內）：被拒收的執行只有拒收訊息，`--validate` 重印的錯誤不重複列。唯一的例外是 `run_failed`：結束碼不是 0、卻沒有一筆在這次模式下會擋的 finding 時（例如 Alertmanager 拒收、組裝被拒、呼叫端錯誤），文件會自己補這一筆（`error`、`always`），原因要看 stderr；只讀 finding 的程式因此不會把失敗的執行當成通過。⚠️ v2.9.0 映像沒有這個輸出 <!-- image-caveat: v2.9.0 -->

**Alertmanager 模式** (`--output-alertmanager`)：
合併後的完整 `alertmanager.yml`（global、route、receivers、inhibit_rules），可直接交給你的 Alertmanager 載入。

**ConfigMap 模式** (`--output-configmap`)：
同一份合併結果包成完整 Kubernetes ConfigMap YAML，以 `kubectl apply --server-side` 套用（client-side 的 `kubectl apply -f` 會把整個物件存進 `last-applied-configuration` annotation，ConfigMap 一大就撞到 Kubernetes 對 annotation 的上限；超過時產生器會印 WARN。Argo CD 請開 `ServerSideApply=true` sync option）。值的總和超過 Kubernetes 對 ConfigMap 的上限時結束碼 1、不寫檔（[#3900](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3900)）。

**Alertmanager 驗證（#2219、#2260、#3689、#3793）**：`--output-configmap`、`--output-alertmanager`、`--apply` 與 `--validate` 走**同一道**閘門：交給 Alertmanager 自己的設定載入器（`da-read alertmanager`，即 Alertmanager 的 `config.Load`，版本釘在部署清單的 Alertmanager 同一版）。它拒收就是結束碼 1、不寫檔、不 apply；讀不到結論（找不到 `da-read`，或它跑不起來）是結束碼 2；收下時 stderr 印一行 `Alertmanager's config loader (da-read) accepted …`。PATH 上有沒有 `amtool` 不影響結論：本工具不呼叫 `amtool check-config`。設定裡 `templates:` 的 glob 對到的模板檔是 Alertmanager 容器在它自己的檔案系統上讀的，本工具不解析。⚠️ 載入器拒收時預設只印一句固定的話（`refused by Alertmanager's config loader (its reason is not printed: …)`）並點名 `--show-loader-reason`，不印載入器的理由：那段理由是 Alertmanager 的原文，會引出你寫的值（例如 `http_config.proxy_url`、`group_by` 的 label 名稱），而那個欄位可能是放錯位置的憑證；要看理由，在本機加 `--show-loader-reason` 重跑（[#3703](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3703)）。⚠️ **Breaking**：先前預設照印載入器的理由（只拿掉 yaml.v2 型別錯誤引出的值）。`--validate` 在其餘檢查都通過、印出 `OK` 之前，把產生的設定組進**內建預設 base**（不是你的 `--base-config`——`--validate` 從不讀它）再過這道閘門，所以 `--validate` 與 `--output-*` 對同一份設定的結論相同（例如 `http_config.follow_redirects` 寫成字串、`oauth2` 沒有 `client_id`，兩者都是結束碼 1）。`--validate` 通過不代表你自己的 base 組出來也會通過，那要跑 `--output-alertmanager --base-config`（或 `--output-configmap --base-config`）。⚠️ v2.9.0 映像沒有 `da-read`，其 `--validate` 不經這道閘門 <!-- image-caveat: v2.9.0 -->

**root receiver 沒有 integration 時印 WARN（#2660）**：`--output-configmap`、`--output-alertmanager` 與 `--apply` 要寫出／套用的那份 `alertmanager.yml`，若 root route 的 receiver 沒有任何非空的 `*_configs`（名字找不到 receiver 也算），stderr 印一行 `WARN: the root route's receiver '<name>' has no integration …`——沒被子 route 接走的告警（含平台自監控告警）會落到那裡、不通知任何人；接法見 [平台自己的告警](integration/alerting-plane-self-liveness.md#3-接收平台的其他告警)。判的是 `--base-config` 的 root receiver（未給時是內建 base 的空 `default`，所以預設一定會印）、`--apply` 時是叢集上的。只是提醒：不是錯誤、`--strict` 不升級、結束碼不變；`--validate` 不印。⚠️ v2.9.0 映像不印這行 <!-- image-caveat: v2.9.0 -->

**page-mode custom alert 送不出去時報出（#1211）**：custom alert 的 `mode` 預設 `page`，但只有在 `component="custom"` 隔離 route 下有子路由的租戶（有有效 `_routing`）才會收到投遞；其餘租戶的 custom alert 落到 `custom-alerts-firehose`。產生器以 da-guard served-values 讀出每個租戶 exporter **實際 serve** 的 page-mode custom alert（被拒收、重複、停用的不算，`mode: silent` 不算），對「有這種告警、卻沒有子路由」的租戶每個報一行 `… page-mode custom alert(s) (…) get no delivery route under the component="custom" route …`，在 `--findings-json` 裡是 `custom_alert_undelivered`（帶 `tenant`）。`--output-configmap`／`--output-alertmanager`／`--apply` 會再看要寫出／套用的那份設定裡 firehose 有沒有 integration（判法同上一段：非空的 `*_configs`；`--base-config` 的那個，未給時是內建 base 只有名字的那個、`--apply` 時是叢集上的）：有 ⇒ 不報；沒有 ⇒ WARN，`--strict` 下升為 ERROR、結束碼 1、不寫檔／不 apply（`blocks: strict`）。租戶自己寫 `_routing: disable` 是刻意退出：照報 WARN，`--strict` 不升級（`blocks: never`）。`--validate` 不組設定、看不到 firehose：照報 WARN 並註明沒檢查到，`--strict` 不升級。修法是替租戶加 `_routing`，或在該告警設 `mode: silent`；要讓 firehose 本身送出，見 [custom-rule-governance §2.1](custom-rule-governance.md)。custom alert 清單讀自 `served-values --config-facts`（不 resolve、不 Gather，所以 `/metrics` 在執行那一刻收集不了也照樣判，結論不隨執行時刻改變，[#3918](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3918)）；讀不到（da-guard 失敗）時只印一行 NOTICE（`custom_alert_delivery_unchecked`），結束碼不變。⚠️ v2.9.0 映像不報這項 <!-- image-caveat: v2.9.0 -->

**Watchdog 心跳送不出去時報出（`watchdog_undelivered`，#1211）**：`--output-configmap`、`--output-alertmanager` 與 `--apply` 檢查要寫出／套用的那份設定裡 `watchdog-heartbeat` receiver 有沒有 integration（非空的 `*_configs`）。沒有 ⇒ 永遠在響的 Watchdog 心跳到不了外部 dead-man's switch，告警管線整個掛掉也沒人知道，報一行 `… 'watchdog-heartbeat' receiver has no integration …`，在 `--findings-json` 裡是 `watchdog_undelivered`。組在你自己的 base 上（`--base-config`，或 `--apply` 時叢集上的設定）時是 WARN，`--strict` 下升為 ERROR、結束碼 1、不寫檔／不 apply（`blocks: strict`）；組在內建 base 上（沒給 `--base-config`）時那個 receiver 本來就沒接，一律 WARN、`--strict` 不升級（`blocks: never`）。`--validate` 不報這項。修法：在你的 base 裡給 `watchdog-heartbeat` 接上 dead-man's switch（合併會保留 base 的定義），見 [平台自己的告警](integration/alerting-plane-self-liveness.md)。⚠️ v2.9.0 映像不報這項 <!-- image-caveat: v2.9.0 -->

**`alert_source` 的 matcher 還照 #1273 以前寫時報出（`alert_source_matcher_stale`，[#4927](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4927)）**：`--output-configmap`、`--output-alertmanager` 與 `--apply` 檢查要寫出／套用的那份設定裡每條 route（含巢狀的 `routes`；`matchers` 與舊式 `match`／`match_re`）與每條 inhibit rule 的 source／target 側。自 [#1273](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1273) 起每條出貨的租戶告警帶 `alert_source="tenant"`，以前不帶；所以 `alert_source=""` 這類匹配空值、不匹配 `tenant` 的 matcher 從此一則租戶告警都匹配不到（route 收不到、inhibit 什麼都不抑制），`alert_source!=""`、`=~".+"` 這類匹配 `platform` 與 `tenant`、不匹配空值的 matcher 則連租戶告警一起收（route 帶 `continue: true` 時雙送，不帶時搶在後面的 route 之前收走；inhibit 連租戶告警一起抑制、或被它們觸發）。每個這樣的 matcher 報一行 WARN，Field 是它在寫出設定裡的位置（例如 `route.routes[0].matchers[0]`、`inhibit_rules[2].target_matchers[1]`；route 另註明 receiver），在 `--findings-json` 裡是 `alert_source_matcher_stale`。設定照寫的輸出，任何模式都不擋，`--strict` 也是（`blocks: never`）。產生器自己只在 enforced NOC 路由寫 `alert_source` 的 matcher（來自 `_routing_enforced.match`，由 `routing_enforced_match_alert_source` 判），這裡不重判，所以報出的都是你 base（`--base-config`，或 `--apply` 時叢集上的來源）自己的。`--validate` 不報這項。修法同上：只收租戶告警寫 `alert_source="tenant"`，平台以外全部寫 `alert_source!="platform"`，見 [平台自己的告警](integration/alerting-plane-self-liveness.md#3-接收平台的其他告警)。⚠️ v2.9.0 映像不報這項 <!-- image-caveat: v2.9.0 -->

**平台告警探針集降級時（#1533）**：「租戶觸發的 inhibit 規則不得靜音平台自監控告警」這項檢查，探測的是 `configmap-rules-platform.yaml` 裡的每一條平台告警（映像裡與工具同目錄、checkout 裡在 `k8s/03-monitoring/`）。這個檔找不到、讀不了、或讀不出任何平台告警時，探針集退回內建的 6 筆，stderr 印一行 `WARN: platform alert identity probe set degraded …`；檔只讀到一部分時（有格式壞掉而被跳過的 group／rule，或內建 6 筆裡有名字讀不到），探針集是「讀到的部分，再加回內建 6 筆裡讀不到的那幾筆」，stderr 印 `WARN: platform alert identity probe set is INCOMPLETE …`，同樣算降級（此時 `--validate` 那一行是 `Probe set: DEGRADED, shipped platform alert identities only partly read …`）。此時若你提供的 inhibit 規則——`--output-configmap`／`--output-alertmanager` 的 `--base-config`，或 `--apply` 時叢集上現有的設定——含有租戶觸發的規則（source matchers 要求 `tenant` 存在），結束碼 2、不寫檔、不 apply：這是不變式驗證不了，不是對你設定的判定。訊息點名原因與出問題的 `inhibit_rules[<i>]`。沒有這種規則時照舊只印 WARN、繼續執行；產生出來的規則、以及 target 同樣要求 `metric_group` 的規則（例如 base 裡的副本）不算（平台告警不帶 `metric_group`），target 已排除平台告警的規則也不算（例如違規訊息建議的 `alert_source!="platform"`）。`--validate` 結束碼不變，stdout 多一行 `Probe set: DEGRADED to the 6-entry built-in fallback …`。與 `--strict` 無關。⚠️ v2.9.0 映像只印 WARN、回 0 並照常寫出／套用 <!-- image-caveat: v2.9.0 -->

**從 da-guard 搬來的路由檢查（[#2904](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2904)）**：[ADR-203](adr/203-conf-d-is-parsed-once.md) 讓 da-guard 不再判路由與 policy，之前只有 da-guard 有的幾項改由本工具報，finding kind 沿用 da-guard 當時的名稱（定義見 [§guard](#guard) 表）：`routing_in_unread_location`——`_routing` 或 `_routing_*` 寫在本工具不讀的位置（任一層選用的 `_defaults.yaml` 的 `defaults:` 區塊內、根目錄 `_` 檔 `profiles:` 的某個 threshold profile 內——profile 裡報的是 `_severity_dedup` 與任何以 `_routing` 開頭的鍵（[#2914](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2914)）；`_` 檔頂層讀不到的 `_routing*` 鍵是 `routing_key_ignored`，見上方「產生器不讀的鍵」），印 `WARN: <檔案>: <鍵路徑> is not rendered … skipping`，`--validate` 回 1——只有 `--validate` 擋：不加 `--validate`、只加 `--strict`（產出模式，例如 `--output-configmap --strict`）時印 WARN、照常寫出。`defaults:` 只要是 mapping 就算包裝，不論鍵是不是字串（`defaults: {1: 5}` 也算），與 exporter 的讀法相同；`routing_profiles_unusable`——`_routing_profiles.yaml` 的 `routing_profiles:` 不是 mapping，印 WARN、不擋；`duplicate_override_matcher`——`overrides[i]` 的 matcher 與前面某一條相同，前面那條先接走告警、這條永遠不生效；`redundant_override_receiver`——`overrides[i].receiver` 與主 receiver 完全相同。後兩項判解析後的 routing，印 WARN、任何模式都不擋。receiver 的 `conflicting_receiver_field`（`exactly one of` 兩個都給）的 `field` 改成點名多出來的那個欄位（例如 `receiver.routing_key`）。`http_config.proxy_url` 能不能解析成 URL 交給 Alertmanager 的設定載入器（`da-read`）判：解析不了是結束碼 1。⚠️ 對本工具而言 `routing_in_unread_location` 是**變嚴格**：同一棵樹過去 `--validate` 回 0。⚠️ v2.9.0 映像沒有這幾項 <!-- image-caveat: v2.9.0 -->

**Receiver 名稱不可重複（#2279）**：租戶 id 可以含 `-`，所以租戶 `<t>` 的 `routes[0]` receiver（`tenant-<t>-route-0`）可能和另一個叫 `<t>-route-0` 的租戶的主 receiver 同名（`-override-<n>` 同理）。兩個來源產生同名 receiver 時，所有模式都回 1、不寫檔、不 apply，不分 `--strict`，訊息點名雙方來源。⚠️ v2.9.0 映像回 0 <!-- image-caveat: v2.9.0 -->

base 裡的 receiver 名稱落在 `tenant-*`、`platform-enforced*` 時同樣拒收、結束碼 1，三個輸出模式相同（`--apply` 判的是它的來源）。理由有兩條：你自己的 `tenant-*` receiver 會遮蔽同名的產生 receiver；而且這兩個命名空間只有產生器會寫，出現在 base 裡多半是把本工具的輸出當成了 base，照合併下去租戶路由會再合併一次。修法是給來源（自己的設定，放在輸出旁邊、不要拿輸出覆蓋它），或把你自己的 receiver 改名。平台固定的 `custom-alerts-firehose` / `watchdog-heartbeat` / `synthetic-receiver` / `sentinel-sinkhole` 可以寫在 base，保留 base 的定義（見上方「合併」）。

**範例**

```bash
da-tools generate-routes --config-dir ./conf.d --validate --strict
da-tools generate-routes --config-dir ./conf.d --output-alertmanager --base-config my-alertmanager.yml --dry-run
da-tools generate-routes --config-dir ./conf.d --output-alertmanager --base-config my-alertmanager.yml -o alertmanager.yml
da-tools generate-routes --config-dir ./conf.d --output-configmap --base-config my-alertmanager.yml -o alertmanager-configmap.yaml
da-tools generate-routes --config-dir ./conf.d --apply --yes
```

上面第三行可以重複執行：conf.d 改了就拿同一份 `my-alertmanager.yml`（來源）再跑一次。輸出的 `alertmanager.yml` 是產物，不要拿它當 `--base-config`——含 `tenant-*` receiver 會被拒收（結束碼 1）。

**結束碼**

| 代碼 | 說明 |
|------|------|
| `0` | 成功 |
| `1` | 配置驗證失敗；**或 conf.d 裡有解析不了／讀不了的租戶檔**（壞 YAML、非 UTF-8、頂層不是 mapping、目錄型 `x.yaml`）——所有模式一律拒絕，不分 `--strict`，stdout 點名檔案（#1460）。⚠️ 這是 generator 自己讀不了的檔；exporter 的載入整份丟掉、而產生器仍從中載入了租戶的檔（例如同一檔裡一個租戶的 body 是 list，另一個租戶正常）會讓兩邊的租戶集合不一致，改以結束碼 `2` 結束並點名該檔（#3621，見下方 `2`）；**或 Alertmanager 的設定載入器（`da-read`）拒收 `--output-configmap` / `--output-alertmanager` / `--apply` 要寫出／套用的設定**——不寫檔、不 apply（#2219）；**或拒收 `--validate` 以內建 base 組出的設定**（#2260）；**或兩個來源產生同名 receiver**（所有模式，不分 `--strict`；#2279）；**或 base 定義了 `tenant-*`／`platform-enforced*` receiver**（看起來是本工具的輸出，不是來源；三個輸出模式，`--apply` 判它的來源；#2279、#1211）——不寫檔、不 apply；**或 `--strict` 下輸出模式報出會擋的 finding**（例如 `custom_alert_undelivered`、你自己 base 的 `watchdog_undelivered`）——不寫檔、不 apply（#1211）；**或組裝時違反平台不變式**（例如 base 的 inhibit 規則會讓租戶靜音平台告警）——`--output-configmap`／`--output-alertmanager`／`--validate` 印 `FAIL:`（#2260），`--apply` 時叢集上現有的設定違反不變式也印 `FAIL:`、不 apply（#2506）；**或同一個租戶 id 由兩個租戶檔宣告**（所有模式，見上方「階層式 conf.d」）；**或 conf.d 宣告了不合法的租戶 id**（所有模式，不分 `--strict`，見上方「租戶 id」；ADR-202）；**或 `--validate` 遇到 Alertmanager 不接受的時長**（見上方「時長寫法」；#2490）；**或產生器不讀的路由鍵**（見上方「產生器不讀的鍵」；#2960、#2983） |
| `2` | 呼叫端錯誤：**工具因為「怎麼被呼叫的」或「環境」而做不了事**，不是你的設定有違規。今天到得了這一格的有（非窮舉）：**`da-guard served-values --config-facts` 答不了**（找不到、比本工具舊、壞掉），**或產生器與 exporter 載入的租戶不一致**——例外是 exporter 的載入整份丟掉一個產生器讀得了的檔時也落在這裡，訊息點名該檔（#3621）；**沒有給模式旗標**（`--validate`、`--output-configmap`、`--output-alertmanager`、`--apply` 恰好一個；只帶 `-o` 或 `--dry-run` 也算，#1211）、`--policy` / `--base-config` 供了但不可用（不是檔案、讀不到、不是合法 YAML、頂層不是 mapping；`--base-config` 是 Alertmanager 載入函式拒收）、沒有 `da-read`／`da-crdecode`（輸出模式、`--validate`、`--apply` 以它們讀回組出的 ConfigMap 與設定）、`--base-config` 用在 `--output-configmap`／`--output-alertmanager` 以外的模式、**`-o` / `--dry-run` / `--namespace` / `--configmap` / `--yes` 用在不讀它們的模式**（`--output-alertmanager` 不讀 `--namespace` / `--configmap`）（訊息會點名旗標與模式並給一個 argparse 接受的改法；#1650）、`-o` 的輸出路徑寫不進去、`-o` 與 `--base-config` 指向同一個檔（#1211）、`--apply` 在讀不到 stdin 的環境下沒帶 `--yes`、以及 kubectl／叢集操作失敗（#1556、#1616、#1617）；`da-read` 無法執行或自身出錯（沒有給出拒收判定）、`--apply` 之後 Alertmanager `/-/reload` 失敗（v2.10.0 前只印 WARN、結束碼 0；#2219）；conf.d 樹的形狀被路由面拒收（上方「階層式 conf.d」列回 2 的三種情況，訊息開頭 `ERROR: N routing-tree error(s)`；#2326）；平台告警探針集降級，而你提供的 inhibit 規則（base config 或叢集設定）裡有租戶觸發的規則驗證不了——不寫檔、不 apply（見上方「平台告警探針集降級時」；#1533）。⚠️ **上列是 v2.10.0 的契約**；本頁上方釘的 `v2.9.0` 映像對其中多數回 0 或 1 <!-- image-caveat: v2.9.0 --> |

---

#### config-history

配置快照與歷史追蹤——在 `.da-history/` 中記錄 conf.d/ 的每次變更，提供 git-independent 的輕量級版本控制。

`snapshot` 記錄的是 conf.d 整棵樹的設定檔（含子目錄，[ADR-200](adr/200-conf-d-directory-hierarchy-mixed-mode-migration-strategy.md)），清單取自 da-guard 對這棵樹的索引（exporter 的走訪）。快照裡每個檔以相對於 `--config-dir` 的 POSIX 路徑為名（`eu/t.yaml`），副本放在 `.da-history/snap-<id>/` 下同一個相對路徑（`snap-<id>/eu/t.yaml`），頂層的檔位置不變，所以先前的快照照樣讀得到，`diff` 可以跨新舊快照比較。⚠️ Breaking（[#4726](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4726)）：先前只記頂層、子目錄的檔只在 stderr 點名，子目錄裡的變更被當成「配置未變更，跳過快照」；有子目錄的樹第一次升級後建的快照會把那些檔列為新增；升級後請只用新版建快照：v2.9.0 以前的 `snapshot` 只記頂層，新舊混用時它建的快照會把子目錄的檔列為移除。`snapshot` 需要 da-guard（`$DA_GUARD_BINARY` → `$PATH`；da-tools 映像已內建），找不到結束碼 `2`；conf.d 上有 da-guard 驗證會點名的路徑時，`snapshot` 在寫入任何東西之前以 `2` 拒絕、逐條點名（[共用的拒絕](#confd-refusal)，[#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206)）。`log`／`show`／`diff` 只讀 `.da-history/`，不建立它，也不讀 `--config-dir` 本身：conf.d 被刪掉之後仍讀得到它的快照歷史。`.da-history/` 與 `--config-dir` 都不存在時以 `2` 拒絕、兩者一起點名（⚠️ Breaking，[#3751](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3751)：先前印「尚無快照記錄」、結束碼 `0`，並在給的路徑旁建立 `.da-history/`）；`--config-dir` 為 `''`、存在但不是目錄，或 `.da-history/` 存在但不是可用的目錄（含斷掉的符號連結）也以 `2` 拒絕。⚠️ 快照歷史屬於上層目錄、不屬於 `--config-dir` 這個名字：給一個不存在的 `--config-dir`（例如打錯的兄弟目錄名）會讀到旁邊的歷史，stderr 以一行 `WARN:` 點名兩者。`snapshot` 給的 `--config-dir` 不存在、不是目錄或 da-guard 列不出內容時，在寫入任何東西之前以 `2` 拒絕並點名 `--config-dir`；空目錄照樣建立快照（每個檔都算移除）。這次快照要用的 `.da-history/snap-<id>/` 已經存在、且裡面有這次快照不會寫的檔時（先前某次 `snapshot` 寫到一半失敗、索引沒有記這一筆），以 `2` 拒絕並點名該目錄與那些檔，什麼都不寫；移走或刪掉它再重跑（[#4072](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4072)；以前會沿用它，上一輪留下的檔混在新快照裡、結束碼 `0`）。

```bash
da-tools config-history --config-dir <PATH> <action>
```

**子命令**

| 子命令 | 用途 | 參數 |
|--------|------|------|
| `snapshot` | 建立配置快照 | `-m <message>`（選填） |
| `log` | 顯示快照歷史 | `--limit N`（選填） |
| `show` | 顯示快照詳情 | `<id>` |
| `diff` | 比較兩個快照 | `<id_a> <id_b>` |

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--config-dir <PATH>` | conf.d 目錄（必填，寫在子命令之前） | （無） |
| `-m, --message <TEXT>` | `snapshot`：快照訊息 | （空） |
| `--limit <N>` | `log`：只顯示最後 N 筆（`0` 等於全部） | （全部） |

**範例**

```bash
# 建立快照
da-tools config-history --config-dir conf.d/ snapshot -m "調整 MariaDB 閾值"

# 查看歷史
da-tools config-history --config-dir conf.d/ log --limit 5

# 比較快照 1 和 2
da-tools config-history --config-dir conf.d/ diff 1 2
```

---

#### gitops-check

conf.d 本機結構檢查：根目錄 defaults 載體在不在、每個檔經 `da-guard parse-tree` 讀不讀得了、閾值數與租戶檔數。

conf.d 上有 da-guard 驗證會點名的路徑時，本工具在讀寫任何東西之前以 `2` 拒絕、逐條點名（[共用的拒絕](#confd-refusal)，[#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206)）。

```bash
da-tools gitops-check local --dir <path> [--json]
```

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--dir <PATH>` | 本地配置目錄（必填） | （無） |
| `--json` | JSON 輸出 | false |

**`local` 的讀法**（ADR-203 步驟 4，[#2906](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2906)）：哪些檔、各寫了什麼，一律經 `da-guard parse-tree`（yaml.v3，exporter 的選檔）。根目錄的 defaults 載體是 exporter 讀的那一份（任何大小寫，`.yaml` 優先）；租戶檔算**整棵樹**（子目錄裡的也算），exporter 讀的每個檔（含 `_` 平台檔）讀不了時，整棵樹以 `2` 拒收、逐條點名（上述共用的拒絕，`--json` 時 stdout 為空）。需要 da-guard（`$DA_GUARD_BINARY`，否則 `$PATH`）；沒有或執行失敗時結束碼 2，不給結論。⚠️ **Breaking**：先前只看根目錄、子目錄的租戶檔不算也不驗，`_` 平台檔讀不了也不 fail。

**結束碼**

| 代碼 | 說明 |
|------|------|
| `0` | 通過 |
| `1` | 有 fail：缺根目錄 defaults 載體 |
| `2` | 沒有結論：沒給子命令（印出說明）、argparse 拒絕的參數（未知子命令、缺 `--dir`、未知旗標）；conf.d 有讀不了的檔；`--dir` 指到的不是目錄，或判斷不了是不是目錄、例如上層目錄執行者進不去（這三種原因只在 stderr，`--json` 時 stdout 為空）；找不到可用的 `da-guard parse-tree`（`$DA_GUARD_BINARY`，否則 `$PATH`）或它執行失敗；工具未預期的例外 |

⚠️ **行為變更（[#3376](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3376)、[#3348](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3348)）**：`repo`、`sidecar` 子命令與 `--ci` 移除。它們檢查的是 GitOps Native Mode，自 [#1349](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1349) 起不支援：chart 不部署 git-sync 容器，`sidecar` 只會 fail；`repo` 在 GitHub 上驗不了 `--path`（不支援 `git archive --remote`）。帶它們的呼叫結束碼 `0`／`1` → `2`。

⚠️ **行為變更（[#4477](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4477)）**：`--kustomize-base` 移除。它檢查 `init --deploy kustomize` 的 `configMapGenerator.files` 有沒有漏列 conf.d 的檔，而 kustomize base 改為提交 conf.d 的切片之後，已沒有清單會漏列；提交的切片是否與 conf.d 一致，由產生的 pipeline 重切比對（見 [`init`](#init)）。帶它的呼叫結束碼 `2`（argparse 的未知旗標）。

**範例**

```bash
da-tools gitops-check local --dir conf.d
da-tools gitops-check local --dir conf.d --json
```

---

#### state-reconcile

遷移狀態目錄聲明式一致化——掃描 `.da/state/*.json` 驗證 `schema_version` 並從檔案系統重建 `.da/manifest.json`。

```bash
da-tools state-reconcile [options]
```

**主要參數**

| 參數 | 用途 | 預設 |
|------|------|------|
| `--state-dir <dir>` | 含 per-cluster state 檔的目錄 | `.da/state` |
| `--manifest-path <path>` | manifest 檔路徑 | `.da/manifest.json` |
| `--dry-run` | 只報告需改動，不寫入 | 無 |
| `--ci` | **配合 `--dry-run` 用**：check-only CI gate，dry-run 偵測到需改動時 exit 1。Unresolvable drift 永遠 exit 1（不需 `--ci`）。單獨用 `--ci`（無 `--dry-run`）仍會 apply changes | 無 |
| `--json` | 輸出 JSON 結構化報告 | 文字模式 |

**結束碼**

| 代碼 | 說明 |
|------|------|
| `0` | state 目錄一致（或已成功套用變更） |
| `1` | 有 unresolvable schema drift（含 state 檔不是合法 JSON 或缺 `schema_version`；⚠️ 讀不到的 state 檔改為 `2`，見下列）；或 `--ci` 搭配 `--dry-run` 偵測到需改動 |
| `2` | 呼叫端錯誤，**什麼都沒寫**：argparse 拒絕的參數（未知旗標等）；明確給的 `--state-dir` 不存在、不是目錄或是 symlink 迴圈（`--json` 時 stdout 為空（[#3558](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3558)））；`--state-dir`（明確給的或預設的）存在卻無法列出內容（例如權限 `0311`，`--json` 時 stdout 為空；⚠️ 先前被當成空目錄、以 0 筆 state 覆寫 manifest、rc 0，[#3446](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3446)）；`--manifest-path` 已有檔案、但讀不出 manifest（不是合法 JSON、頂層不是物件、`states` 不是清單、讀不到，`--json` 時 stdout 為空），原檔不動。⚠️ **行為變更**（[#3392](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3392)）：先前明確給的 `--state-dir` 不存在（或指到一般檔）被當成空目錄、寫出 0 筆的 manifest、rc 0；讀不出的舊 manifest 被當成不存在、以 rc 0 覆寫。沒給 `--state-dir` 時，預設的 `.da/state` 那裡有東西卻不是目錄（一般檔、懸空 symlink、上層 `.da` 是一般檔或懸空 symlink）也是 `2`、什麼都沒寫（⚠️ 先前讀成 0 筆 state、覆寫 manifest、rc 0，[#3548](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3548)）；預設的 `.da/state` 不存在仍視為空目錄（文字模式印警告，`--json` 標 `state_dir_missing: true`；重建 0 筆的 manifest、rc 0；`--ci --dry-run` 下因需重建而 1）；`--manifest-path` 不存在仍是第一次建立；0 bytes 的 `--manifest-path` 視同不存在（stderr 警告；不帶 `--dry-run` 時重建，rc 0）。`--state-dir` 選到的 state 檔讀不到（判定後被刪、權限、symlink 迴圈）⇒ `2`、一行點名旗標與檔、什麼都沒寫（⚠️ **行為變更**，先前列為 unresolvable drift、rc 1，[#3724](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3724)） |

**為什麼是 single declarative command 而非 micro-commands**

schema migration（state 檔升版）與 manifest 重建（從 filesystem 派生）是同類「修復 state 目錄到一致態」問題；分成兩支命令會強迫使用者記住執行順序。本工具一句話「make .da/ consistent」涵蓋兩者。Schema migration 走 `MIGRATIONS` registry（v1.0 尚無遷移；v1.1 引入時加註冊即可）。

**範例**

```bash
# 基本：偵測並修復
da-tools state-reconcile

# 自訂位置
da-tools state-reconcile --state-dir custom/states/ --manifest-path custom/manifest.json

# Dry-run 看會改什麼
da-tools state-reconcile --dry-run

# CI gate：偵測到漂移就 exit 1
da-tools state-reconcile --ci --dry-run

# 自動化讀取
da-tools state-reconcile --json
```

---

#### generator-service

產生器容器的服務程式（[ADR-203](adr/203-conf-d-is-parsed-once.md) §3、§5、§6，[#2901](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2901)）。常駐執行，tenant-api 在每次寫入前問它：這個 base commit 加上這些寫入之後，整棵 conf.d 能不能通過 `generate-routes --validate --strict`。只走 Unix socket 上的 HTTP/1.1，不開網路埠。tenant-api chart 把它當成必備的 sidecar 部署，tenant-api 每筆會改變 conf.d 內容的寫入 commit 前都問它，回應碼的對應見 [Tenant API 硬化 §3.9](api/tenant-api-hardening.md#39-每筆寫入先問產生器容器2903)（[#2903](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2903)）。

```bash
da-tools generator-service --socket <path> --repo <git repo> --config-subdir conf.d --work-dir <dir> [--policy <FILE>]
```

**主要參數**

| 參數 | 用途 |
|------|------|
| `--socket <path>` | 監聽的 Unix socket（建立時權限 0600；對端程序的 uid 必須與服務相同，否則不回應直接關閉；威脅模型見 `generator_service.py` 模組說明）。路徑上若是舊的 socket 檔就換掉；是其他種類的檔則拒絕啟動（exit 2） |
| `--repo <dir>` | git repo 的根目錄（唯讀掛載即可；bare repo、`.git` 是 `gitdir:` 檔的 worktree 都可以）。檔案一律從 git 物件取（`git ls-tree` 加 `git cat-file`），不讀工作目錄、不用 `git archive`。不是 repo、或是 work tree 裡的子目錄 ⇒ 不啟動（bare repo 裡的子目錄解析到同一個 repo、讀到同一份 conf.d，不擋），結束碼 `2`，stderr 點名 `--repo <path>`（先前子目錄會被當成外層 repo、以空的 conf.d 照常服務；非 repo 時只有 git 原文）。本服務執行的 git 一律去掉 `git rev-parse --local-env-vars` 列出的環境變數（`GIT_DIR`、`GIT_WORK_TREE` 等；只帶設定的 `GIT_CONFIG*` 保留，例如以 `GIT_CONFIG_COUNT` 設 `safe.directory`），先前繼承的 `GIT_DIR` 會蓋過 `--repo`（[#3739](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3739)） |
| `--config-subdir <path>` | conf.d 在 repo 內的相對路徑（`.` 為 repo 根；絕對路徑或含 `..` 時拒絕啟動，exit 2）。啟動時以每次判定讀樹的同一個 `git ls-tree` 讀 `HEAD`：這個路徑在 `HEAD` 的樹裡存在、但不是目錄（一個檔、symlink、submodule）時拒絕啟動，exit 2（[#3392](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3392)；先前照常啟動，每次判定讀到空的 conf.d，連重複租戶都回 `pass`）。樹裡完全沒有這個路徑時 stderr 說明、照常啟動：git 不保存空目錄，最後一個租戶移除後的 conf.d 與還沒建立的 conf.d 讀起來相同，而第一筆寫入仍要由本服務判定。`HEAD` 還不是 commit（沒有任何提交的 repo）時無從判定，stderr 說明後照常啟動 |
| `--work-dir <dir>` | 暫存目錄，放每次判定實體化的樹（在它底下的 `jobs/`）；判定結束（含被終止）後刪除。啟動時會清空 `<dir>/jobs`（上一次執行留下的），目錄裡其他東西不動。必須是私有目錄（[#3981](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3981)）：不存在時以 0700 建立；已存在的必須屬於執行身分（euid）、group 與 others 沒有任何權限位，且不可是 symlink，否則拒絕啟動。底下的目錄一律 0700、檔一律 0600 |
| `--policy <FILE>` | 部署端 policy 檔（`allowed_domains`、`min_generator_version`、`shared_secrets`），每次判定都重讀；其他鍵（例如 custom rule lint 的 `denied_functions`）會讓這次讀取失敗，寫入一律 503 `POLICY_UNAVAILABLE`。⚠️ Breaking（[#3797](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3797)）：先前混在同一份檔的 lint 鍵被默默忽略，升級前請把 lint 政策拆到另一份檔 |
| `--warm-ref <ref>` | 啟動時預熱的 commit（預設 `HEAD`；空字串關閉）。解析不到只記 log 與 metric，不影響可用性 |

**其他參數**

| 參數 | 用途 | 預設 |
|------|------|------|
| `--max-judgement-seconds <SEC>` | 一筆請求的時間上限，排隊時間也算在內 | `20.0` |
| `--deadline-reserve-seconds <SEC>` | 從呼叫端的 `deadline_ms` 裡留給呼叫端自己的時間 | `5.0` |
| `--memory-limit-bytes <BYTES>` | 每個判定子程序的 `RLIMIT_DATA` | `201326592` |
| `--cache-max-bytes <BYTES>` | 不在最新 base 樹裡的內容可保留的解析快取量，最久沒用的先丟 | `33554432` |
| `--max-cache-transfer-bytes <BYTES>` | 一次判定可交回的新解析快取量，超過的丟掉 | `67108864` |
| `--max-queue <N>` | 可排隊等待的請求數；再多的以 `busy` 拒收 | `32` |
| `--max-connections <N>` | 同時服務的用戶端連線數；超過時新連線回 `busy` 後關閉 | `40` |
| `--max-body-bytes <BYTES>` | 單一請求 body 的上限；超過回 413 | `4194304` |
| `--max-inflight-body-bytes <BYTES>` | 讀取中與排隊中的 body 總量（讀 body 前依 `Content-Length` 預留）；超過時該請求回 `busy`。小於 `--max-body-bytes` 時拒絕啟動 | `4194304` |
| `--read-timeout-seconds <SEC>` | 收一個請求 header 的時間，body 另給同樣的時間 | `10.0` |
| `--max-result-bytes <BYTES>` | 判定子程序可送回的結果大小上限，1024 到 16777216（超出範圍時拒絕啟動、exit 2：tenant-api 讀不了更大的回答，更小的上限連 `too_large` 的回答都放不下）；判定程序送出前自己量，超過時回 `rejected`／`too_large` 並把大小寫進服務的 log（見下方「conf.d 切片」） | `16777216` |
| `--max-writes <N>` | 單一請求的寫入筆數上限；超過回 400 | `10000` |
| `--warm-seconds <SEC>` | 一次預熱的時間上限；有請求進來時預熱立刻結束 | `300.0` |
| `--self-check-seconds <SEC>` | 三支程式的自檢沒過之後，到下一輪的等待（新的工具故障會立刻跑一輪）；只有通過的自檢讓服務回到就緒 | `30.0` |
| `--self-check-timeout-seconds <SEC>` | 一支程式自檢、或 `--repo` 探測裡一次 git 的時間上限；一超過，該輪當下就判失敗（程式記 `timed_out`、探測記 `repo_unreadable`），`ready` 立刻為 false | `60.0` |
| `--git <PATH>` | git 執行檔 | `git` |
| `--da-guard-binary <PATH>` | 用來回報版本的 da-guard | `$DA_GUARD_BINARY`，否則 `$PATH` 上的 `da-guard` |

**端點**

| 端點 | 回應 |
|------|------|
| `POST /v1/validate` | body：`base_commit`（完整 hex commit id）、`writes`（`{path, content_b64}` 或 `{path, delete: true}`，路徑相對 conf.d）、`deadline_ms`（呼叫端剩餘時間），以及可省略的 `render`（布林，預設 false；見下方「conf.d 切片」）與 `explain`（租戶 id；見下方「路由由什麼組成」）。有判定結果時一律 200：`result` 為 `pass`（產生器結束碼 0）、`findings`（非 0）或 `rejected`（只拒收這一筆，`reason` 為 `deadline`、`memory`、`incomplete`、`git_read`、`busy`、`too_large`、`render_config`、`unshippable`；`busy` 也用在同時連線或讀取中、排隊中的 body 總量已滿時，此時 body 不會被讀；`too_large` 是判定的結果（切片、findings）超過 `--max-result-bytes`；`render_config`、`unshippable` 只出現在要求 `render` 時；這三者都不可重試）；另帶 `rc`、`findings`（產生器 `--findings-json` 的文件）、`validated`（`base_commit`、每個寫入檔的 sha256、部署端 policy 檔的 sha256）、`rendered`（conf.d 切片，或 null）；`pass` 時另帶 `key_verdict`（見下方「鍵的判決」）。請求格式錯誤 400，寫入路徑與 base 樹衝突（上層在 base 樹裡是檔案或 symlink、要寫的路徑是目錄）也是 400。容器無法判定時 503：`VALIDATOR_UNAVAILABLE`（`reason`：`tool_fault`——判定要跑的外部程式 da-guard、da-read、da-crdecode 有一支沒跑成，找不到、無法執行、逾時、被訊號終止（因記憶體上限由 Go 執行期自己結束的除外——它的當機訊號，或啟動時就拿不到記憶體、以結束碼 2 加它自己的 out-of-memory 訊息結束——那是 `rejected`／`memory`）、結束碼或輸出不在它的契約內、版本過舊；回應另帶結構化的 `tool_fault`（程式、子指令、原因），不帶路徑或程式的 stderr——、`generator_too_old`、`internal_error`）、`POLICY_UNAVAILABLE`（部署端 policy 檔不可用）。回應不帶自由文字（沒有 `message`、`stderr_tail`，[#3961](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3961)）：細節只寫進服務自己的 log；400、404 等只有 `error`。 |
| `GET /v1/status` | 部署端 policy 檔是否可用（含 sha256、錯誤、`min_generator_version`）、產生器與 da-guard 版本、`--repo` 探測與三支程式的自檢（`self_check`：`state` 為 `pending`、`passed`、`failed`，`failures` 為 `{binary, reason}` 的清單，`running` 表示有一輪正在跑）、判定或預熱留下的工具故障（`tool_fault`：null，或 `{binary, subcommand, reason}` 的清單；只有通過的自檢清掉它，跑完全程的判定、`rejected` 與 400 都不清）、`ready`（policy 可用、產生器不過舊、自檢最近一次通過（含 git 讀得了 `--repo`），且 `tool_fault` 為 null）、`capabilities`（服務接受的可省略請求欄位，目前為 `["render", "explain"]`；不認得某個欄位的舊版服務會以 400 拒收，所以呼叫端要先看這裡再送） |
| `GET /metrics` | Prometheus 文字格式：快取大小（`pinned` 區分最新 base 樹裡的檔）、最近一次判定的峰值記憶體與子程序記憶體上限、各結果與各拒收原因的計數、佇列長度、版本 |

每次判定在 fork 出的子程序裡做（自成 process group、設 `RLIMIT_DATA`，期限到時整組結束），一次只跑一個，其餘排隊；排隊時間算在期限內。conf.d 檔的解析結果以（檔案內容的 SHA-256, 解析模式）為 key 跨請求快取，同一棵樹只改一個檔時只重新解析那個檔。子程序每解析完一份檔就把結果交回，所以期限到被結束的判定，已完成的解析仍留在快取裡，下一筆接著做。

**自檢與就緒**：服務綁定 socket 之後立刻（第一輪跑完前 `state` 為 `pending`、`ready` 為 false）跑一輪自檢。每輪先探測 `--repo`（[#4035](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4035)）：用啟動時判定 `--repo` 的同一套 git 步驟，確認 git 仍讀得了它——object format 與啟動時相同，`HEAD` 是 git 讀得到的 commit，或是還沒有任何 commit 的分支。repo 消失、`.git` 損毀、`HEAD` 指向的 commit 物件不見了、object format 變了、git 程式找不到或無法執行、或 git 在 `--self-check-timeout-seconds` 內沒回應，都是 `{"binary": "git", "reason": "repo_unreadable"}`；服務自己的失敗（檔案描述子不夠、建不起工作目錄等）是 `{"binary": "git", "reason": "internal_error"}`。接著以判定所用的同一套方式找到 da-guard、da-read、da-crdecode，各跑一次它們內建的自檢（`da-guard self-check`、`da-read self-check`、`da-crdecode --self-check`：用打包在程式裡的樣本把分派表裡的每一個子指令或讀法跑一遍、比對預期輸出）。只有結束碼 0 且標準輸出恰好是 `{"self_check":"passed"}` 才算通過；`failures` 的 `reason` 為 `not_found`、`not_executable`、`exec_failed`、`timed_out`、`signalled`、`unexpected_exit`、`bad_output`、`failed`（程式印出 `{"self_check":"failed"}`：有樣本的答案不符）、`repo_unreadable`（只會配 `git`）或 `internal_error`，程式與 git 的 stderr 只寫進服務的 log。任何一步超過時間上限，該輪在那一刻就判失敗、`ready` 立刻為 false，不等被結束的行程收回。判定或預熱出現工具故障時立刻未就緒並立刻跑一輪自檢；沒過就每隔 `--self-check-seconds` 再跑（等待中來了新故障就立刻再跑），直到通過才清掉故障。判定以 `git_read` 拒絕時也會要一輪自檢，但不直接改變 `ready`（請求給的 base commit 不在 repo 裡同樣是 `git_read`）：最早在上一輪結束後 `--self-check-seconds` 才跑，期間的多次要求合併成一輪，失敗輪之後的等待也不因此縮短。自檢寫的每個檔案上限 1 MiB。自檢一支接一支跑、受與判定相同的記憶體上限（`--memory-limit-bytes`），而且不與判定或預熱同時跑：期間到的請求排隊，最多等一輪自檢。自檢只影響 `ready`，不影響判定結果。`/metrics` 的 `da_generator_self_checks_total{result}`（`passed`、`failed`）計自檢的輪數。

**預熱**：啟動時（`--warm-ref`）以及收到與目前 base 不同的 `base_commit` 之後，服務在請求之外以同樣的子程序讀一次該 commit 的整棵樹，只為了填快取，不給判定、不問 Alertmanager；有自己的期限（`--warm-seconds`）。有請求進來時預熱立刻結束、讓請求先跑，已讀完的部分保留。`/metrics` 的 `da_generator_warm_runs_total{outcome}`（`completed`、`preempted`、`deadline`、`failed`）與 `da_generator_cache_base_coverage_ratio`（最新 base 樹的檔有多少比例已在快取裡；狀態端點同樣回報）可看預熱的狀況。

**憑證明文只擋被寫入的檔**（[#1560](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1560) ⑤-b）：服務執行產生器時把這筆寫入改到的檔（刪除的除外）交給它，`credential_plaintext`／`credential_unjudged` 只在這些檔裡才擋（tenant-api 回 422 `GENERATOR_FINDINGS`，包括這筆寫入沒碰到、原本就在該檔裡的）；其他檔裡的是 `NOTICE`、`blocks: never`，不擋這筆寫入，交給整棵樹的 CI 擋。

**鍵的判決**（[ADR-205](adr/205-keys-no-reader-reads-are-judged-by-measurement.md) §5）：產生器放行的寫入，服務接著對被寫的檔寫入前後宣告的租戶跑共用判決（`judge_tree`，served-values 與 effective 都用 `--tenant`），結果放在 `key_verdict`：`status` 為 `complete`（附 `findings`、`truncated`、`tenants`、`seconds`）或 `not_completed`（附 `reason`；`reason` 為 `no_time`、`deadline`、`memory`、`error`、`platform_file`）。判決與產生器共用同一次判定的期限，沒有自己的期限，也不因有寫入在排隊而讓位；為了讓結果能及時送回，它在判定期限前 2 秒停，時間或記憶體不夠、或 da-guard 有回答卻判不了這棵樹（`error`）就回 `not_completed`。每筆 finding 帶共用判決的 `blocks`（[#3016](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3016)）；`blocks` 為 true 的一律送回，`truncated` 只計被略去的其餘 finding（只送到總數 1000 筆為止）。`disable` 的反事實重算只算被寫的租戶。判決途中 da-guard 沒跑成（找不到、無法執行、逾時、被訊號終止、結束碼或輸出不在它的契約內、版本過舊）時，整筆判定回 503 `tool_fault`（同上表），不回 `key_verdict`；因記憶體上限由 Go 執行期自己結束的不算沒跑成，判決回 `not_completed`、`reason` 為 `memory`。寫到 defaults 檔，或寫到前後版本帶 `profiles:` 的根平台檔時回 `platform_file`：這種檔的鍵會影響它沒有列名的租戶，交給整棵樹的判決（PR 的 CI）。判決耗時隨樹的大小成長（1 CPU 上約 1000 個租戶 1.2 秒、2500 個 3 秒、5000 個 6 秒）。`/metrics` 的 `da_generator_key_verdicts_total{outcome}`（`complete`，或上面列的某個 `reason`）與 `da_generator_key_verdict_seconds`（最近一次的耗時）可看判完的比例；`da_generator_judgement_deadline_ratio` 是最近一次判定從收到請求起（含排隊）的耗時與它的時間預算之比，超過 0.5 時發告警 `GeneratorJudgementNearDeadline`（容器啟動後的第一次判定沒有快取，不算；一小時沒有判定就解除；判定次數看 `da_generator_judgement_runs_total`，沒跑判定就被拒的請求不計），接近 1 時判決會因時間不夠而判不完。判決不改變 `result`；擋下寫入的是 tenant-api：寫入對象租戶有 `blocks` 為 true 的 finding、判決未完成、沒有回判決，或 finding 不帶 `blocks`（舊映像，503 `generator_too_old`）時，tenant-api 不收這筆寫入（見 [tenant-api 安全強化](api/tenant-api-hardening.md) §3.9）。tenant-api 把它轉成寫入回應 `warnings` 裡以 `key verdict:` 開頭的行，tenant-api 的日誌只記 reason 代碼（[#1560](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1560)）（揭露規則見 [tenant-api 安全強化](api/tenant-api-hardening.md)）。

**路由由什麼組成**（[ADR-203](adr/203-conf-d-is-parsed-once.md) §10）：請求帶 `explain: <租戶 id>` 時服務不判定任何寫入（`writes` 必須是空的，也不能同時要求 `render`），只讀 `base_commit` 的樹，回 `result: explained` 與 `explained`：`final` 是產生器用來產出該租戶路由的合併結果（沒有路由時為 null），`inherited` 是不寫 `_routing_profile` 與 `_routing` 時的合併結果，`profiles` 是該租戶引用得到的每個 routing profile 與引用它時的合併結果。憑證一律遮罩。樹讀不了或沒有這個租戶時 `explained` 為 null。與判定共用佇列與期限，不計入判定次數。tenant-api 的 `GET /tenants/{id}/routing` 由它回答。

**conf.d 切片**（[#4570](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4570)）：請求帶 `render: true`、判定為 `pass` 且鍵的判決完成（`key_verdict.status` 為 `complete`；哪些 finding 擋寫入由 tenant-api 依寫入對象決定）時，服務接著把判定的那棵樹（base 加上這筆寫入）以 `da-guard confd-split --render-config` 切成 ConfigMap 切片，與 `da-tools init --deploy kustomize` 產生的 repo 裡 pre-commit hook、CI 檢查跑的是同一個指令，所以 tenant-api 能把切片和寫入放進同一個 commit，CI 重切時不會有差異。render 設定檔是 `--config-subdir` 的**上一層目錄**裡的 `da-render.yaml`（`--config-subdir conf.d` 時就是 repo 根的 `da-render.yaml`），一律從 base commit 的 git 物件讀，不讀工作目錄；切片寫到哪裡由 da-guard 回答（`--print out_dir`），服務不另記。回應的 `rendered` 為 `{render_config, out_dir, files}`：`files` 是輸出目錄下的每一個檔，各帶 `path`、`content_b64`、`sha256`，依 `path` 排序；所有路徑都相對 `--repo`（與 `--config-subdir` 同一個參照系）。以下情況 `rendered` 為 null：沒要求 `render`、判定不是 `pass`、鍵的判決未完成、base commit 沒有 render 設定檔（tenant-api 不因此拒寫，commit 只含 conf.d 的變更），以及 `--config-subdir` 是 repo 根（沒有上一層目錄可放 render 設定檔）。render 設定檔不是一般檔（symlink 等）或被 da-guard 拒收（多一個鍵、名稱不合法……）回 `rejected`／`render_config`；樹切不成切片（`confd-split` 結束碼 1，例如單檔超過 512 KiB、自訂告警規則超過 1 MiB）回 `rejected`／`unshippable`；兩者 da-guard 的原文只寫進服務的 log。`confd-split` 切之前把每個檔的 CRLF 正規化為 LF，所以服務切的 git 物件、CI 切的 checkout（包括 `core.autocrlf=true` 的 Windows clone）與 hook 切的工作目錄得到相同的切片，不需要任何 git 屬性。結果大小：判定程序送出結果前自己量，超過 `--max-result-bytes` 回 `rejected`／`too_large`（不可重試），實際大小與上限寫進服務的 log，不會變成被丟棄的 `incomplete`（服務能啟動的最小上限 1024 放得下這個回答）。切片時 da-guard 沒跑成，與判定的其他程式一樣回 503 `tool_fault`。切片算在同一次判定的期限與記憶體上限內（超過時照常 `rejected`／`deadline`、`memory`），不進解析快取，每次都切這次判定的樹，所以不會回到別的 base 或別的寫入的切片。量測（4 CPU 的開發機，預設 `--memory-limit-bytes`）：2500 個租戶的 conf.d，一筆寫入加 `render: true` 的判定約 2.6 秒（不 render 約 2.3 秒，沒有快取時約 3.3 秒），判定程序峰值記憶體約 105 MiB；`confd-split` 本身在 `RLIMIT_DATA` 192 MiB 下約 0.3 秒、28 MiB。同一棵樹的切片在回應裡約 3.1 MB（`content_b64`，切片本身約 2.4 MB），約為 `--max-result-bytes` 上限 16 MiB（16777216，也是預設值）的五分之一。這個上限調不高：tenant-api 讀一個回答最多 32 MiB，服務保證回答不超過結果加 4 KiB 的外殼，所以服務啟動時拒絕大於 16 MiB 的 `--max-result-bytes`（exit 2）；切片大致隨租戶檔總量線性成長，超過上限的判定回 `rejected`／`too_large`。

**支援規模**（[#3354](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3354)）：產生器容器的預設限制（判定記憶體上限 `--memory-limit-bytes`、判定期限、chart 的 CPU 上限）支援的 conf.d 規模是 **2500 個租戶**（`generator_service.SUPPORTED_TENANTS`；本句的數字由 `make sync-counts` 照它同步，`make version-check` 對帳）。三條判準同時成立才算支援：(1) 記憶體——在容器自己的記憶體上限下沒有一次判定被切斷，每筆寫入都拿得到回答，沒有一筆因記憶體回 422；(2) warm——服務的解析快取已滿（只有被寫的檔要重讀）時，判定所需不超過判定期限的一半；(3) cold——沒有快取（服務剛啟動）時，判定所需不超過判定期限。「所需」是判定耗時再加上鍵的判決的保留時間：容器在期限前預留這段時間給判決收尾，剩下的不夠就不開始判決。最先撐不住的是 warm 判定的時間：鍵的判決每筆寫入都讀整棵樹，解析快取幫不上它。1 CPU 上，最差的 warm 寫入在 2500 個租戶時所需 7.3 秒、3000 個時 8.4 秒（期限的一半是 10 秒）；記憶體到 3500 個租戶仍沒有判定被切斷（被切斷時租戶檔的寫入回 422 `key_verdict_memory`）。2500 的 7.3 秒容得下 CPU 慢三成的機器（約 9.8 秒）。這些讀數是出貨的靜態二進位量的：cgo 建出的二進位每條執行緒的堆疊都算進記憶體上限，量到的記憶體不是出貨版本的，`measure_judgement_budget.py` 遇到就不量（回 2）。`/metrics` 的 `da_generator_tree_tenants`（最近一次判定讀到的樹有幾個租戶）與 `da_generator_supported_tenants`（上面這個數字）之比超過 0.8 持續 5 分鐘，會發告警 `GeneratorTreeNearSupportedSize`（規則只選 `job="tenant-api"`，自訂 scrape 設定的 job 名稱要對上）。樹要長過這個規模，先一起調高 `--memory-limit-bytes` 與容器記憶體（`generator.resources`），再用 `measure_judgement_budget.py --criteria support --tree <conf.d> --values <部署的 values 檔>` 量過：限制從以這些 values 渲染的 chart 讀（部署用別的 chart 再加 `--chart`），不帶 `--values` 量到的是 chart 的預設限制；不帶 `--tree` 則量 `--count` 個租戶的生成樹。每週的 `Generator Supported Scale` workflow 用同一個指令在這個規模上重量一次，不過就轉紅。這是寫入路徑的規模，與告警路徑（threshold-exporter，見[效能基準](benchmarks.md)，量到 5000 個租戶）是兩回事。

**Exit codes**

| Code | 含義 |
|------|------|
| 0 | 收到 SIGTERM／SIGINT 後正常結束 |
| 2 | caller error：`--repo` 不是 git repo，或它的 `HEAD` 指不到 git 讀得了的 commit——repo 消失或讀不了、`HEAD` 指向的 commit 物件不見了；只有還沒有任何 commit 的分支照常啟動（[#3903](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3903)：以前這些都被當成「no HEAD commit」照常啟動、回 ready，之後每個請求才以 `git_read` 拒絕）、`--socket` 路徑上是非 socket 的檔或無法監聽、`--work-dir` 建不起來或不是私有目錄（symlink、別的 uid 的、group／others 有權限位）、`RLIMIT_NOFILE` 的硬上限容不下 `--max-connections` 加預留的 fd、`--max-inflight-body-bytes` 小於 `--max-body-bytes` |

---

#### compile-custom-alerts

把一棵 conf.d 裡各租戶的 `_custom_alerts`（[ADR-105](adr/105-custom-alert-engine.md) §3）編譯成規則包：每個 shape 一組向量化規則，規則數等於 shape 數，不隨租戶數成長。判定與編譯都由 `da-guard compile-custom-alerts` 完成，讀法與 exporter 送出的相同，所以需要 da-guard（`$DA_GUARD_BINARY` 或 PATH 上的 `da-guard`；da-tools 映像已內建）。以 ConfigMap 部署時不必用它：`da-guard confd-split --custom-alert-rules configmap` 會連同設定切片一起產出規則（[GitOps 部署](integration/gitops-deployment.md#不用-init自己切設定)）。

```bash
# 編譯：寫出規則包
da-tools compile-custom-alerts --config-dir conf.d/ --out rule-packs/rule-pack-custom-alerts.yaml

# CI：規則包是否與 conf.d 同步（不寫入）
da-tools compile-custom-alerts --config-dir conf.d/ --out rule-packs/rule-pack-custom-alerts.yaml --check
```

規則包和其他 rule pack 一樣交給 Prometheus 載入：檔名取 `rule-pack-*.yaml`，放進 `operator-generate --rule-packs-dir` 讀的目錄（產出 PrometheusRule），或放進你的 rule pack ConfigMap。改了 `_custom_alerts` 之後要重新編譯；把 `--check` 放進 CI，規則包落後於 conf.d 時就會擋下。

exporter 不送出的條目不會產生規則，每一條都在 stderr 點名，不影響結束碼；要讓它被拒收，看 exporter 自己的判定（`da-tools validate-config`、tenant-api 的寫入檢查）。

例外：這版 da-tools 不認得某個條目的 recipe、欄位或列舉值，而這次寫入會刪掉 `--out` 規則包裡 recipe 與 metric 都相同的規則。這通常是規則包由較新的 da-tools 編譯，所以寫入會被拒並列出那些規則，`--check` 會說明不要用這一版重編。規則不記錄租戶，因此同一次變更裡若剛好退役了同 recipe、同 metric 的另一條告警，也會被拒。改用較新的 da-tools，或修正該條目；確定不要列出的規則時，先刪掉該條目。

**Flags**

| Flag | Default | 說明 |
|---|---|---|
| `--config-dir <DIR>` | — | 要編譯的 conf.d。在本 repo 之外必填 |
| `--out <FILE>` | — | 寫入的規則包路徑，寫入時必填。`--check` 時是比對對象；在本 repo 之外 `--check` 也必填。`-` 與空字串拒收 |
| `--check` | false | 在記憶體重新編譯，與 `--out` 的規則包比對，不寫入。除了語意比對，也逐位元組比對：格式化工具（yamlfmt、prettier 等）重排過的規則包會一直判為漂移，不要讓它們改這個檔 |
| `--allow-empty` | false | 允許寫出沒有規則的規則包去覆蓋有規則的規則包（預設拒絕，只在確實要移除最後一條 recipe 時用） |

**Exit codes**

| Code | 意義 |
|---|---|
| 0 | 已寫入；或 `--check` 同步 |
| 1 | `--check` 漂移；或寫入會刪掉這版 da-tools 不認得的條目的規則，被拒；或寫入會把有規則的規則包清空，被拒（見 `--allow-empty`）；或帶了 `--allow-empty`，但仍有 exporter 沒送出的宣告，同樣拒寫 |
| 2 | 在本 repo 之外缺 `--config-dir` 或 `--out` 任一個（在本 repo 內則是寫入時缺 `--out`）、路徑不能用、沒有 da-guard、整棵樹被 exporter 拒收或 `/metrics` 收集不到、兩個 shape 撞同一個 `recipe_id` 等 |

---

#### tenant-verify

印一個 tenant 的 effective config + `merged_hash`（v2.8.0）。設計用來支援 `docs/scenarios/incremental-migration-playbook.md` §Emergency Rollback Procedures 第 6 項驗證 checklist：rollback 後 tenant `merged_hash` 必須回到 Base PR merge 前快照。重用 `describe_tenant.py` 的 `ConfDScanner`，繼承鏈、`source_hash` 與 `merged_hash` 全部讀自 `da-guard effective`（與 tenant-api `/effective`、exporter 同一個值，不在 Python 端自算，[#1549](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1549)、[#2906](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2906)），所以需要 da-guard（`$DA_GUARD_BINARY` 或 PATH 上的 `da-guard`；da-tools 映像已內建）。本工具是薄 CLI ergonomics 層（簡潔輸出 + exit code）。⚠️ 快照只能拿同一套 `merged_hash` 規則的版本比對：da-tools／exporter 升級到「每個閾值只算一個值」的版本後（[ADR-201](adr/201-conf-d-defaults-are-inherited-level-by-level.md) §7），同一個閾值在不同層用新舊兩種名稱寫、或排程疊在下層 mapping 上的租戶，`merged_hash` 會變；升級前拍的快照要在升級後、下一次改設定前重拍。同一目錄有不止一個 defaults 載體時，沒被選上、任何一層都不讀的那份在 stderr 以一行 `WARN: <檔> is ignored on every plane (#1674)` 點名，與 `describe_tenant.py` 同一句，結束碼不變（[#3230](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3230)）。

conf.d 上有 da-guard 驗證會點名的路徑時，本工具在讀任何值之前以 `2` 拒絕、逐條點名（[共用的拒絕](#confd-refusal)，[#3206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3206)；沒有驗證任何東西，不是驗證不一致）。

> ⚠️ **結束碼自 [#3393](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3393) 起改為與其他工具相同的 0／1／2（breaking）**：`1` = 驗證失敗（不一致、tenant 不存在、重複宣告），`2` = 呼叫端或環境錯誤、crash（什麼都沒驗）。之前兩者對調。照舊版 Emergency Rollback checklist 第 6 項（「exit 2 = 不一致」）寫的腳本或 runbook 必須更新，否則會把新的 `1`（不一致）當成「不是 2」而跳過回滾判斷。

```bash
# 印單一 tenant 的 effective config + merged_hash
da-tools tenant-verify db-fin-a --conf-d conf.d/

# 拍 pre-Base-PR 快照（rollback 前存起來）
da-tools tenant-verify --all --conf-d conf.d/ --json > pre-base.json

# rollback 後比對：exit 0 = 通過，exit 1 = 不一致，exit 2 = 沒有驗證（修正指令或環境後重跑）
da-tools tenant-verify db-fin-a --conf-d conf.d/ \
    --expect-merged-hash 0123456789abcdef
```

**Flags**

| Flag | Default | 說明 |
|---|---|---|
| `<tenant-id>` | — | 必填，除非用 `--all` |
| `--all` | false | 對 conf.d/ 內所有 tenant 各印一次 |
| `--conf-d <PATH>` | `conf.d` | conf.d/ 目錄路徑。給 `''`（例如未設定的 shell 變數）⇒ exit 2，不再當成目前目錄（[#3406](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3406)）。沒有任何 da-guard 列為設定檔的檔案（空目錄）或 da-guard 列不出內容 ⇒ exit 2，點名 `--conf-d`（[#3751](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3751)；先前轉印 da-guard 的 `no .yaml files found`，不點名旗標） |
| `--expect-merged-hash <H>` | 空 | 與實際比對；不一致時 exit 1 |
| `--json` | false | JSON 輸出（給 pipe 給 jq diff 用） |

**Exit codes**

| Code | 意義 |
|---|---|
| 0 | tenant 存在且只由一個檔宣告；若有 `--expect-merged-hash` 則一致。`--all`：沒有任何 tenant 被重複宣告 |
| 1 | 驗證失敗：tenant 不存在、`--expect-merged-hash` 不一致，或**重複宣告**（同一 tenant 出現在兩個以上的檔）（incremental migration playbook checklist 第 6 項的回滾判斷訊號）。`--all`：有任何 tenant 被重複宣告 |
| 2 | 沒有驗證任何東西（修正後重跑，不得據此回滾）：缺 tenant_id、conf-d 找不到或不是目錄、`--all` 與 `--expect-merged-hash` 並用、argparse 擋下的參數錯（未知旗標、多餘參數），或 da-guard 找不到、失敗或拒收整棵樹（stderr 指名原因），或沒有 `merged_hash` 可比：exporter 因另一個 tenant 被重複宣告而拒收整棵樹（條目為 `"error": "merged_hash_unavailable"`，`detail` 帶原因，[#1549](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1549)、[#2906](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2906)），或樹中有 exporter 解析不了或讀不到的檔（[共用的拒絕](#confd-refusal)）。未捕捉的例外（`Traceback` 加一行 `ERROR: unexpected internal error`，[#3090](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3090)）與 stdout 寫不進去也是 2。帶 `--json` 時，只有 `--all` 的部分答案（有些 tenant 有 `merged_hash`、有些列成 `merged_hash_unavailable`）在 stdout 輸出一份文件；其餘的 `2`（包括單一 tenant 的 `merged_hash_unavailable`，⚠️ Breaking，[#3617](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3617)）stdout 是空的、原因在 stderr（[#3558](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3558) 起；之前是共用的 `caller_error` envelope，見 [§全局選項](#全局選項)的分派層結束碼表） |

[#3393](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3393) 前 `1` 與 `2` 的意義對調（`2` = 驗證失敗、`1` = 呼叫端錯誤與 crash），`--json` 下的呼叫端錯誤 stdout 是空的。

**重複宣告**（[#2093](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2093)）：同一 tenant 由多個檔宣告時，本工具不計算任何 hash——掃描器只會留其中一份、留哪份取決於檔名排序，照算會讓第 6 項在多餘檔排前面時假通過。單一 tenant 模式（不論有沒有帶 `--expect-merged-hash`）回 exit 1，JSON 為 `{"tenant_id": ..., "error": "duplicate", "files": [...], "detail": ...}`（`files` 為排序後、相對 conf.d 的路徑），human 輸出逐行列出 `declared in: <檔>`。`--all` 把該 tenant 列成同形的 error 條目（沒有 `merged_hash`），其餘 tenant 照常列出，最後 exit 1；human 輸出的 `# total:` 行把已驗證、重複宣告（未驗證）與沒有 `merged_hash`（未驗證）三類分開計數。⚠️ da-guard 對有重複宣告的樹整棵拒收，所以其餘 tenant 也沒有 `merged_hash`（列成 `merged_hash_unavailable` 條目、不計入已驗證）。處置：刪除多餘的宣告、讓 tenant 只留在一個檔，再重跑（`validate-config` 的 `tenant_uniqueness` 報的是同一件事）。

---

### Migrate — ConfigMap → Operator CRD、edge／central 拆分

#### rule-pack-diff

Rule Pack 兩版本機械比對——掃 `groups[*].rules[*]` 的 `alert` / `record` entries，分類為 added / removed / modified / breaking label schema。

```bash
da-tools rule-pack-diff --from <v1.yaml> --to <v2.yaml> [options]
```

**主要參數**

| 參數 | 用途 |
|------|------|
| `--from <path>` | 舊版本 Rule Pack YAML 路徑 |
| `--to <path>` | 新版本 Rule Pack YAML 路徑 |
| `--json` | 輸出 JSON 結構化報告 |
| `--ci` | breaking changes 偵測到時 exit 1（CI gate）—— breaking 定義：alert 被移除、label key 增減、label value 變動、alert↔record kind 互換 |

兩個檔各讀一次，Prometheus 的 rule loader 讀的是那份內容（[#4040](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4040)）：不存在、讀不了、不是 UTF-8 的檔，結束碼 `2`、一行點名旗標與路徑，兩個都有問題時一次列出；loader 拒收的檔也點名旗標。

**Breaking 判定 vs 不 breaking（informational）**

| 變動 | 是否 breaking |
|---|---|
| Alert 移除 / 改名 | ⚠️ breaking（silencer matcher on alertname 失效） |
| Label key 增 / 減 | ⚠️ breaking（matcher 上的 key 不存在 / 多出來） |
| Label value 變（如 `severity: warning → critical`） | ⚠️ breaking（嚴格相等 matcher 失效） |
| Alert ↔ record kind 互換 | ⚠️ breaking（silencer 對 recording rule 無效） |
| PromQL `expr` 變 | 📝 informational（語意等價無法自動判定） |
| Annotation 變 | 📝 informational |
| 其他 rule 欄位變（`for:`、`keep_firing_for:` 等，列出新舊值） | 📝 informational |

**典型用法**

```bash
# 從 git 抽兩個版本比對
git show v1.0.0:rule-packs/rule-pack-mariadb.yaml > v1.yaml
git show v2.0.0:rule-packs/rule-pack-mariadb.yaml > v2.yaml
da-tools rule-pack-diff --from v1.yaml --to v2.yaml

# CI gate：breaking 偵測到擋 merge
da-tools rule-pack-diff --from v1.yaml --to v2.yaml --ci

# 自動化讀取
da-tools rule-pack-diff --from v1.yaml --to v2.yaml --json
```

**Exit codes**

| Code | 含義 |
|------|------|
| 0 | 比對完成（無 breaking changes；或無 `--ci` 即便有 breaking 也 0） |
| 1 | `--ci` 模式偵測到 breaking changes |
| 2 | caller error（檔案不存在 / 解析失敗 / 參數錯） |

---

#### silencer-drift-check

Alertmanager silence 對 v2 rule pack 漂移偵測——吃 `amtool silence query -o json` dump + rule pack source，列出**已沒有任何 v2 alert 命中所有 matchers** 的 silence。升級規則包後，若靜音沒跟著改，原本靜音的告警會重新通知。

`--rule-source` 照給的樣子判定一次（[#3901](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3901)）：不存在、進不去、選不到的項目，或沒有任何 YAML，結束碼 `2`、一行點名 `--rule-source` 與路徑。⚠️ **行為變更**：`--rule-source ''` 以前被當成目前目錄（結束碼 0），現在結束碼 `2`；檔案加尾斜線（`rules.yaml/`）以前照讀，現在結束碼 `2`；沒有 YAML 的目錄訊息由 `no YAML files found at <path>` 改為 `--rule-source <path>: selects nothing (…)`；選到的檔在讀取時消失或讀不了，結束碼 `2`、點名該檔、不輸出報告（以前輸出少了該檔的報告），`--rule-pack-dir` 亦同。

**Offline-first 設計**：工具**不**直接連 AM——避免 VPN / Ingress / Auth-proxy 邊界踩雷，可在 CI / GitHub Action 等無 AM 網路連線環境直接跑。

```bash
da-tools silencer-drift-check --silences-file <silences.json> --rule-source <path> [options]
da-tools silencer-drift-check --silences-file <silences.json> --rule-pack-dir <DIR> [options]
```

**主要參數**

| 參數 | 用途 |
|------|------|
| `--silences-file <path>` | `amtool silence query -o json` 輸出的 JSON 檔（必須） |
| `--rule-source <path>` | Rule pack YAML 檔或目錄（遞迴掃 `*.yaml`/`*.yml`，減去 `--exclude` 符合的）。每個檔裡有哪些 rule file 由讀者判定（[#3426](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3426)）：純 rule file、ConfigMap 的 data 值、PrometheusRule 的 `spec`，`kind: List`（`kubectl get … -o yaml` 的輸出）展開成 items 逐一讀。kubectl 讀得了、但不含 ConfigMap／PrometheusRule 的 manifest（例如 Deployment）沒有 rule file。選到的檔（減去 `--exclude`）都必須讀得成 rule file 或 manifest：不是的檔（例如 `_defaults.yaml`、`Chart.yaml`、把 `groups` 拼錯的 rule pack、缺 `kind` 的 manifest）、API server 會拒收的 ConfigMap／PrometheusRule（頂層寫 `groups` 的 PrometheusRule、`data` 不是 mapping 或 data key 少縮排成了頂層 key 的 ConfigMap），以及 rule loader 拒收的 rule file，都逐檔點名為錯誤（前者附「以 `--exclude` 排除」的建議），報告照印、結束碼 `2`。目錄走訪、讀不了的項目、`--exclude` 排光、零物件的檔：同 [`lint`](#lint)。⚠️ 已知例外：ConfigMap 的 data 值若兩個讀法（Kubernetes 的 YAML 讀法與 Prometheus 的 rule loader）都讀不了，視為不是 rule file 的檔（例如 Alertmanager 的 markdown 模板），不讀也不報錯；後果是縮排用了 tab 之類壞到兩者都讀不了的 rule 值，放在 ConfigMap 裡時不會被讀到、也不會報錯（整個檔本身是 rule file 時不在此列，會點名報錯）。 |
| `--rule-pack-dir <DIR>` | 取代 `--rule-source`：依宣告取 rule-packs 目錄的 rule pack（`_lib_consumer_read.rule_pack_files`：頂層的 `rule-pack-*.yaml`／`*.yml`；旁邊的 `threshold-registry.yaml` 與 `pack-catalog.yaml` 也列在宣告裡；頂層其他 YAML（副檔名不分大小寫）、懸空 symlink 都點名，結束碼 2）。這是「rule-packs 目錄裡哪些是 rule pack」唯一的宣告，`validate-config --rule-packs`、CI 與 repo 內的 lint 都經它，不手寫 `--exclude`。不能與 `--exclude` 併用 |
| `--exclude <GLOB>` | 排除 `--rule-source` 裡符合的檔（可重複；不讀）。語意與 [`lint`](#lint) 的 `--exclude` 相同：不含 `/` 比對檔名，含 `/` 比對相對於 `--rule-source` 的路徑，`fnmatch.fnmatchcase` |
| `--include-inactive` | 包含 expired / pending silence。預設只檢 active 那批 |
| `--json` | 輸出 JSON 結構化報告 |
| `--ci` | 偵測到 orphan silence 時 exit 1（CI gate） |

**Matcher 完整語意**

工具實作 AM matcher 的 4 種組合（不是只比 `alertname=`）：

| `isEqual` | `isRegex` | 語意 |
|---|---|---|
| true | false | `label == value` |
| false | false | `label != value` |
| true | true | `label =~ value`（Go regex，**fullmatch**） |
| false | true | `label !~ value` |

Silence 命中 alert 的條件：**所有 matchers 都對該 alert 的 label set 命中**。Label set 包含 implicit `alertname=<name>` + rule 的 `labels:` block。**Absent label 視為空字串**（AM 慣例）。

**命中面回報**

silence 有兩個相反的失效方向：orphan 命中零條、什麼都壓不到；而過寬的 matcher（掉了一個 label、留了一個 `.*`）命中遠超預期、壓掉沒人打算靜音的告警。orphan 偵測只看得見前者，所以報告同時列出每條 silence 實際命中的面：

| 輸出 | 內容 |
|------|------|
| 文字「Match coverage」段落 | 每條 in-scope silence 命中幾條規則，依命中數由多到少排序；名單預覽上限 3 個並明寫 `+N more` |
| `--json` 的 `coverage[]` | 每條 in-scope silence 一筆，四個欄位：`silence_id`、原樣帶出的 `matchers`（判定依據，不必回頭比對輸入檔）、`matched_rules`（rule 定義數）、去重後的 `matched_alertnames`（**不截斷**） |
| 摘要行 / `counts.widest_match` | 所有 in-scope silence 中最大的命中數 |

⚠️ `matched_rules` 是「rule 定義數」而非「當下 firing 的 alert 數」——後者需要 live Prometheus / Alertmanager 狀態，本工具刻意 offline-first。

文字輸出中所有取自檔案的字串（alertname、silence id、matcher 值、comment、author）都會把控制字元轉義成 `\x1b` / `\u202e` 形式再印。rule pack 路徑由 `--rule-source` 指定（可含租戶自助 Custom Alerts）、silence dump 來自任何有 Alertmanager 寫入權的人，內含裸 ESC / CR 就能改寫終端機或 CI log 上那一行、讓某個名字**顯示成另一個名字**。轉義只發生在文字 renderer；`--json` 保持原字串（`json.dumps` 本來就會無損轉義），機器可讀的那份不被動過。

**Exit codes**

| Code | 含義 |
|------|------|
| 0 | 無 orphan silence（或有 orphan 但無 `--ci`） |
| 1 | `--ci` 模式偵測到 orphan 或 malformed silence |
| 2 | caller error（`--silences-file` 不存在或內容讀不了——不是 UTF-8（先前是 `unexpected internal error`，[#3445](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3445)）、不是合法 JSON、頂層不是陣列——一行點名旗標與路徑；`--rule-source` 空目錄、`--rule-source` 有讀不了的檔等） |

**典型用法**

```bash
# Step 1: 在有 AM 連線的環境抓 silences
amtool silence query -o json --alertmanager.url=http://<am>:9093 > silences.json

# Step 2: 離線比對（不需 AM 連線）
da-tools silencer-drift-check --silences-file silences.json --rule-pack-dir rule-packs/

# CI gate：merge 前擋住會 silently miss 的 silence
da-tools silencer-drift-check --silences-file silences.json --rule-pack-dir rule-packs/ --ci

# 自動化讀取
da-tools silencer-drift-check --silences-file silences.json --rule-pack-dir rule-packs/ --json
```

⛔ **不要把 `--ci` 接到線上 silence dump 上**（上面的 CI gate 用法針對的是 cutover 時人工抓下來的那一份）。實測 2026-08-27：`rule-packs/` 的 122 條 alert **全部帶 `tenant:` label 且全為 templated（0 個字面值）**，而為單一租戶開的 silence 通常帶字面 `tenant=<id>` matcher ⇒ 這類 silence 全部落在既有的 templated-label 假陽性裡（見工具 docstring 的 Known limitations），那道閘門會對**每一張租戶級 silence** 轉紅。

---

#### operator-generate

從 Rule Packs 產出 Kubernetes Operator CRD（PrometheusRule、ServiceMonitor）。不讀 conf.d。

**不產生 Alertmanager 路由**（[#3572](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3572)）：路由只由 [`generate-routes`](#generate-routes) 渲染。AlertmanagerConfig CRD 承載不了它——Prometheus Operator 把 CR 的路由插在全域路由之前、強制 `continue: true`，預設還加上 `namespace` matcher，平台路由排不到最前面。Operator 路徑上的做法是 `generate-routes --output-alertmanager` 產出 `alertmanager.yaml`、放進 Secret、由 Alertmanager CR 的 `spec.configSecret` 載入，見 [Prometheus Operator 整合](integration/prometheus-operator-integration.md#4-設定告警路由)。`--components alertmanager` 與只供 AlertmanagerConfig 用的旗標（`--config-dir`、`--api-version`、`--receiver-template`、`--secret-name`、`--secret-key`）給了就結束碼 2（不論值）：stdout 為空、不寫任何檔，錯誤訊息點名旗標並附上述做法。`--json` 的 `summary` 沒有 `alertmanager_configs` 鍵。⚠️ v2.9.0 映像仍是舊行為：接受這些旗標，`all` 含 `alertmanager`、讀 conf.d、每個租戶產出一份 AlertmanagerConfig <!-- image-caveat: v2.9.0 -->

**用途**：Prometheus Operator 叢集中的動態告警規則部署；GitOps 友好的 CRD YAML 產生。

**語法**

```bash
da-tools operator-generate [options]
```

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--rule-packs-dir <DIR>` | Rule Pack 目錄；pack 清單取自 `rule_pack_files` 這份宣告（頂層 `rule-pack-*.yaml`／`.yml`，旁邊的 `threshold-registry.yaml` 與 `pack-catalog.yaml` 也已宣告），目錄頂層其他 YAML（副檔名不分大小寫）或懸空 symlink 會被點名、結束碼 2（[#3426](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3426)）。明確給了卻不存在、不是目錄或是 symlink 迴圈 ⇒ exit `2`，任何東西產出之前點名（`--json` 時 stdout 為空（[#3558](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3558)）；先前印 WARNING 後照樣產出、rc 0，[#3392](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3392)）。目錄裡一個 rule pack 都沒有（空目錄、只有 `threshold-registry.yaml`）、或無法列出內容 ⇒ 同樣 exit `2`；沒給旗標時的預設 `rule-packs` 一樣判定（⚠️ **行為變更**，先前產出 0 個 PrometheusRule、rc 0，[#3462](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3462)）。只判定所選 `--components` 會讀的目錄。宣告為平台 pack 的（`_lib_consumer_read.PLATFORM_PACKS`，即 `rule-pack-platform.yaml`）也輸出，但去掉 kube-prometheus-stack 沒有其指標來源的 rule：由 `_lib_metric_sources.operator_split` 依 scrape 閘門的 metric family 表推導，去掉的每條在 stderr 印一行 `NOTE:` 並列在該 PrometheusRule 的 `dynamic-alerting.io/operator-excluded-rules` annotation（[#1595](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1595)；目前是哪幾條見 [Prometheus Operator 整合](integration/prometheus-operator-integration.md)）。 | `rule-packs` |
| `--config-dir <DIR>` | ⛔ 不再使用：本工具不讀 conf.d。給了就結束碼 2（見上方），路由改用 `generate-routes --config-dir` | — |
| `--output-dir <DIR>` | 把 CRD 寫進這個目錄。⚠️ **寫檔要同時滿足：給了本旗標 _且_ 沒帶 `--dry-run`**；任一不成立就改印到 **stdout**、一個檔也不寫。`-` 不是目錄，會被拒絕（結束碼 `2`，[#3107](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3107)） | 無 |
| `--namespace <NS>` | 目標 K8s namespace | `monitoring` |
| `--api-version <VER>` | ⛔ 只供已移除的 AlertmanagerConfig 產出；給了就結束碼 2 | — |
| `--components <COMP>` | 要生成的元件：`all`（= `rules` + `servicemonitor`）/ `rules` / `servicemonitor`。`alertmanager` 結束碼 2（見上方） | `all` |
| `--receiver-template <TYPE>` | ⛔ 只供已移除的 AlertmanagerConfig 產出；給了就結束碼 2。receiver 改由租戶 `_routing` 宣告、`generate-routes` 渲染 | — |
| `--secret-name <NAME>` | ⛔ 只供已移除的 AlertmanagerConfig 產出；給了就結束碼 2。憑證改用租戶 `_routing` 的 `secretRef` | — |
| `--secret-key <KEY>` | ⛔ 只供已移除的 AlertmanagerConfig 產出；給了就結束碼 2 | — |
| `--selector-label <KEY=VALUE>` | 加在 PrometheusRule 與 ServiceMonitor 上的 label（可重複；同 key 覆寫預設），讓 Prometheus 的 `ruleSelector`／`serviceMonitorSelector` 對得上。Helm release 不叫 `kube-prometheus-stack` 時用 `release=<名稱>` | PrometheusRule：`prometheus=kube-prometheus`、`release=kube-prometheus-stack`；ServiceMonitor：`release=kube-prometheus-stack` |
| `--gitops` | GitOps 模式（sorted keys、無 timestamps） | false |
| `--dry-run` | 列印輸出而不寫入檔案 | false |
| `--json` | 以 JSON 格式輸出結果報告 | false |
| `--kustomize` | 一併產生 `kustomization.yaml`。⚠️ 沒有 `--output-dir` 時它會**混進 stdout 串流**，而 `Kustomization` 不能被 `kubectl apply -f -` 接受 | false |

**範例**

```bash
# 基本：CRD 走 stdout（不寫檔），可直接 apply
da-tools operator-generate --rule-packs-dir rule-packs/ | kubectl apply -f -

# 要寫成檔案就明確指定目錄（#1582：寫入是 opt-in）
da-tools operator-generate --rule-packs-dir rule-packs/ --output-dir ./operator-crds

# GitOps 模式
da-tools operator-generate --rule-packs-dir rule-packs/ --output-dir ./operator-crds --gitops

# 僅產出 PrometheusRule
da-tools operator-generate --components rules --output-dir ./operator-crds

# 路由不是本工具：用 generate-routes 產出 alertmanager.yaml，再交給 Alertmanager CR 的 configSecret
da-tools generate-routes --config-dir conf.d --output-alertmanager \
  --base-config alertmanager.base.yaml -o alertmanager.yaml

# Dry-run JSON 報告 — stdout 為單一 JSON 文件：
#   {"crds": [...], "kustomization": {...}|null, "summary": {...}}
# （進度／摘要訊息走 stderr，故可安全 pipe 進 jq）
da-tools operator-generate --dry-run --json | jq '.crds | length'
da-tools operator-generate --dry-run --json | jq -r '.crds[].metadata.name'
```

---

#### operator-check

驗證 Prometheus Operator 叢集中 CRD 部署狀態，檢查 6 項指標並產生診斷報告。

**用途**：Operator 整合健康檢查；部署完整性驗證；故障診斷。

**語法**

```bash
da-tools operator-check [options]
```

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--namespace <NS>` | 列 PrometheusRule／ServiceMonitor／AlertmanagerConfig 的 namespace（不自動探索） | `monitoring` |
| `--json` | JSON 格式輸出 | false |
| `--rule-packs-dir <DIR>` | Rule Pack 目錄；pack 清單取自 `rule_pack_files` 這份宣告（頂層 `rule-pack-*.yaml`／`.yml`，旁邊的 `threshold-registry.yaml` 與 `pack-catalog.yaml` 也已宣告），目錄頂層其他 YAML（副檔名不分大小寫）或懸空 symlink 會被點名、結束碼 2（[#3426](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3426)）；PrometheusRule 檢查拿叢集裡已載入的數量與這裡的 pack 數比；宣告蓋不住目錄時結束碼 `2`、問叢集之前點名。明確給了卻不存在、不是目錄或是 symlink 迴圈 ⇒ 結束碼 `2`，問叢集之前點名（`--json` 時 stdout 為空（[#3558](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3558)）；先前當成 0 個、只報 `⚠ WARN PrometheusRule`、完全沒提到路徑，rc 0，[#3392](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3392)）。目錄裡一個 rule pack 都沒有、或無法列出內容（不論明確給的或預設的）⇒ 同樣結束碼 `2`（⚠️ **行為變更**，先前空目錄當成 0 個、rc 0，[#3462](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3462)）；沒給旗標時預設的 `rule-packs` 不存在，則不比對數量，該列註明預設目錄不存在（存在卻不是目錄則 `2`）。宣告為平台 pack 的（`_lib_consumer_read.PLATFORM_PACKS`，即 `rule-pack-platform.yaml`）也算在內：`operator-generate` 為它輸出一份 PrometheusRule（[#1595](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1595)）。 | `rule-packs` |
| `--prometheus <URL>` | Prometheus API URL；給了才檢查 exporter target 健康，不給則該項略過。給了卻讀不到 targets（連不上、回錯或回應格式不對）時該項 FAIL、結束碼 2，先前只是 warn（[#3133](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3133)） | （無） |
| `--secret-mounts <FILE>` | `generate-routes --secret-mounts-out` 為 `configSecret` 那份設定寫出的 Secret 掛載清單；給了才跑第 5 項，不給則該項 SKIP（未判定，不算通過），並印出產生清單的指令。檔案不存在、不是一般檔，或不是那份清單（JSON 讀不了、`schema` 不是 `da-tools.secret-mounts/v1`、欄位形狀不對）⇒ 結束碼 `2`，問叢集之前點名（[#1560](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1560)） | （無） |
| `--alertmanager <NAME>` | 與 `--secret-mounts` 同用：只拿這個 Alertmanager CR 比對（不給時比對 `--namespace` 裡每一個）。沒帶 `--secret-mounts` 卻給了它 ⇒ 結束碼 `2` | （全部） |
| `--kubeconfig <FILE>` | kubeconfig 路徑 | （無） |
| `--ci` | 任一檢查為 fail 時結束碼 1（不帶時 fail 也是 0；kubectl 沒有回答、或給了 `--prometheus` 卻讀不到 targets，一律 2，見下方與 [#3133](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3133)） | false |

**檢查項目**

1. Operator 偵測：以名稱 `get` CRD `prometheusrules.monitoring.coreos.com`，叢集沒有這個 CRD 則 fail。
2. PrometheusRule：`--namespace` 裡帶 `app.kubernetes.io/part-of=dynamic-alerting` 的數量，與 `--rule-packs-dir` 的 pack 數（`rule-pack-*.yaml`／`.yml`，同上宣告）比（相等 pass、少於但大於 0 warn、0 fail）；預設的 `rule-packs` 不存在時不比對（大於 0 warn、0 fail，並註明）；CRD 沒裝時為 0、fail，並註明 CRD 沒裝。
3. ServiceMonitor：同一 namespace、同一 label 至少一個（否則 fail；CRD 沒裝時註明）。
4. AlertmanagerConfig 殘留：平台不再產生 AlertmanagerConfig，同一 namespace、同一 label 的 AlertmanagerConfig 是舊版留下的——有則 warn（刪掉它們：`kubectl delete alertmanagerconfig -n <ns> -l app.kubernetes.io/part-of=dynamic-alerting`；它們的路由仍會被 Operator 插在 `configSecret` 的路由之前），沒有則 pass，CRD 沒裝時 pass。⚠️ v2.9.0 映像是反過來的：0 個 warn、CRD 沒裝 warn <!-- image-caveat: v2.9.0 -->
5. Secret 掛載（給了 `--secret-mounts` 才跑，[#1560](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1560)）：清單與 Alertmanager CR 的 `spec.secrets` 比對。清單有、`spec.secrets` 沒有 ⇒ fail：讀那個 Secret 的 receiver 每則通知都會在送出當下失敗（Alertmanager 開不了 `*_file`）而遺失。`spec.secrets` 有、清單沒有且名稱以 `da-` 開頭（租戶自己的 Secret 字首）⇒ warn：沒人讀它，而那個 Secret 不存在時 Pod 起不來（Operator 掛 Secret 的 volume 不是 optional）；其他名稱可能是部署自己要掛的（TLS、sidecar），不報。清單列有 Secret、而它是以非預設 `--secret-mount-root` 產出的 ⇒ fail（Operator 一律掛在 `/etc/alertmanager/secrets/<名稱>/`；根目錄先經 `posixpath.normpath`，`/etc/alertmanager//secrets` 這類拼法視同預設）；清單是空的不判，沒有東西要掛。`--namespace` 裡沒有 Alertmanager CR（或沒裝 CRD）而清單不是空的 ⇒ fail；`--alertmanager` 指名的 CR 不存在 ⇒ fail，與清單是否為空無關（什麼都沒比對到）。每個 CR 各自判、名稱寫在說明裡；有多個 CR、沒帶 `--alertmanager` 且有漏列時，說明另提示可改帶 `--alertmanager <名稱>` 只比對使用這份 `configSecret` 的那一個；`other_files`（根目錄外的路徑）只報數量、不判。只讀 CR，不讀 Secret（不需要 secrets 的權限），所以 Secret 裡有沒有那個 key 不判。
6. Target 健康（給了 `--prometheus` 才跑）：job 名含 `threshold` 或 `exporter` 的 target 是否都 `up`。

**叢集讀取**（[#3207](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3207)）：每一次讀取都經 `_lib_kubectl`（`kubectl_get`／`kubectl_list`，`kubectl get … -o json`）。kubectl 沒有回答——叢集連不上、權限不足（forbidden）、kubectl 不在 PATH 或逾時——該列標 `caller_error`、結束碼 2，不再當成「not found」。CRD 有沒有裝是以名稱 `get` 該 CRD（`--ignore-not-found`，不存在時有回答、為 finding，不是讀取失敗）。需要的權限：`customresourcedefinitions` 的 `get`（叢集範圍），以及 `--namespace` 內 PrometheusRule／ServiceMonitor／AlertmanagerConfig 的 `list`；帶 `--secret-mounts` 時另需 Alertmanager 的 `list`（給了 `--alertmanager` 時是 `get`）。⚠️ **行為變更**：叢集連不上或權限不足時，先前三列報 `fail`／"not found"、結束碼 0（`--ci` 為 1），現在結束碼 2；AlertmanagerConfig 讀取失敗先前是 warn、結束碼 0，現在也是 2。

**範例**

```bash
# 檢查 monitoring namespace
da-tools operator-check --namespace monitoring

# JSON 格式輸出（CI gate 用）
da-tools operator-check --json
```

---

#### runtime-audit

Git 宣告的規則（`rule-packs/rule-pack-*.yaml`／`.yml`，取自 `rule_pack_files` 的宣告）↔ Prometheus 實際載入的規則（`GET /api/v1/rules`）之間的**唯讀**硬比對。補上 #711/#714 PR-期 drift gate 蓋不到的 **runtime 那條腿**。

**用途**：incident 當下的對帳診斷鈕（`kubectl port-forward` 後跑，零新基礎設施）；排程 / CI gate（`--ci`）；reload 失敗 / 手改 configmap / 孤兒殘留偵測。

> **邊界**：本工具**唯讀、不自癒**——偵測 → 報告（exit code）→ 由人決定。明確 reject 自癒 / 常駐 reconciliation Operator（避免機器回寫人類平面 + 觀測者悖論遞迴）。範式對齊 #631/#643/#652。詳見 [custom-rule-governance.md §7.1](custom-rule-governance.md)。

**語法**

```bash
da-tools runtime-audit (--prometheus <url> | --runtime-json <file>) [options]
```

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--prometheus <URL>` | Prometheus API URL，例如 `http://localhost:9090` | （無） |
| `--runtime-json <FILE>` | 已存的 `/api/v1/rules` JSON（離線 / fixture） | （無） |
| `--rule-packs-dir <DIR>` | Rule Pack 目錄；pack 清單取自 `rule_pack_files` 這份宣告（頂層 `rule-pack-*.yaml`／`.yml`，旁邊的 `threshold-registry.yaml` 與 `pack-catalog.yaml` 也已宣告），目錄頂層其他 YAML（副檔名不分大小寫）或懸空 symlink 會被點名、結束碼 2（[#3426](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3426)）。不論明確給的或預設的，不存在、不是目錄、無法列出內容，或一個 rule pack 都沒有，都是結束碼 `2`，訊息說的是哪一種（先前一律是「rule-packs dir not found or empty」，[#3462](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3462)） | `rule-packs` |
| `--strict-orphan` | 將 ORPHAN（孤兒殘留規則）也升為 `--ci` 閘門失敗 | false |
| `--json` | JSON 格式輸出 | false |
| `--ci` | 偵測到 drift 即 exit 1（MISSING/UNHEALTHY；ORPHAN 需 `--strict-orphan`） | false |

**結束碼**：`0` 沒有 drift，或沒帶 `--ci`；`1` 帶 `--ci` 且有 drift；`2` 呼叫端錯誤：`--rule-packs-dir` 不能用（見上表）、rule pack 解析失敗、沒給 runtime 來源，或 `/api/v1/rules` 的答案讀不到（連不上、回錯，或 `data`／`data.groups`／group／rule 不是預期的型別；`--runtime-json` 的檔案同樣檢查）。`--runtime-json` 不存在、打不開或內容讀不了（不是 UTF-8——先前是 traceback，[#3445](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3445)——、不是合法 JSON、頂層不是物件）時，訊息點名旗標與路徑。`data: null` 先前被當成「沒有載入任何規則」，每條宣告的規則都報 MISSING（[#3133](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3133)）。結束碼 `2` 時 `--json` 的 stdout 為空、原因只在 stderr（⚠️ Breaking，[#3617](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3617)：先前是 `{"error": …}`）。

**偵測分類**

1. **MISSING** — Git 已宣告但 runtime 未載入（reload 失敗 / projected-volume lag / 手刪 configmap）
2. **UNHEALTHY** — 已載入但 `health != ok`（帶 `lastError`；series 觀測無法與「metric 本就不存在」區分）
3. **ORPHAN** — runtime 仍載入但 Git 不再宣告（孤兒殘留；限**已宣告群組**內，不誤報無關 infra 規則）

> **⚠️ 限制（避免假陽性）**：`declared` = `--rule-packs-dir` 內**所有** `rule-pack-*.yaml`／`.yml`（其他 YAML 被點名、結束碼 2）。平台 pack 可選擇性啟用（Projected Volume `optional`）；若部署只載入子集，**停用的 pack 會被報成 MISSING**。對策：把 `--rule-packs-dir` 指向只含已啟用 pack 的目錄（ORPHAN 方向不受影響——它限已宣告群組）。`declared` 也包含平台 pack（`rule-pack-platform.yaml`，[#1595](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1595)）：Prometheus Operator 模式下 `operator-generate` 輸出它時去掉 kube-prometheus-stack 沒有指標來源的那幾條 rule（stderr 的 `NOTE:` 與 PrometheusRule 的 `dynamic-alerting.io/operator-excluded-rules` annotation 會點名），所以恰好那幾條會報成 MISSING——它們確實沒在跑。另：`unknown` health（reload 後尚未首次評估的暫態）**不**列 UNHEALTHY，只有確認的 `err` 才列。

**範例**

```bash
# incident 診斷（先 port-forward 到 9090）
da-tools runtime-audit --prometheus http://localhost:9090

# CI / 排程 gate
da-tools runtime-audit --prometheus http://localhost:9090 --ci

# 離線 fixture（無活叢集）
da-tools runtime-audit --runtime-json rules.json --json
```

---

#### migrate-to-operator

讀取現有 ConfigMap 格式的 Prometheus 規則，產出等效的 PrometheusRule CRD YAML 及遷移清單。不讀 conf.d、不產出 AlertmanagerConfig：清單的路由步驟指向 `generate-routes --output-alertmanager` → Secret → Alertmanager CR 的 `spec.configSecret`（見 [Prometheus Operator 整合](integration/prometheus-operator-integration.md#4-設定告警路由)）。`--config-dir`、`--receiver-template`、`--secret-name`、`--secret-key` 給了就結束碼 2（與 [`operator-generate`](#operator-generate) 同一個拒絕）。⚠️ v2.9.0 映像仍讀 conf.d、為每個租戶產出 AlertmanagerConfig <!-- image-caveat: v2.9.0 -->

**用途**：從 ConfigMap 原生格式遷移至 Operator 原生 CRD；GitOps 友好的轉換工具；遷移前置檢查與預覽。

**語法**

```bash
da-tools migrate-to-operator [options]
```

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--source-dir <DIR>` | ConfigMap YAML 檔案所在目錄。讀的是頂層的 YAML 檔，清單取自 da-guard 只列檔模式（`parse-tree --list-only`）對這個目錄的走訪，所以需要 da-guard（找不到結束碼 `2`）；子目錄裡的檔不讀，stderr 會點名；頂層不讀的項目（以 `.` 開頭的隱藏檔或目錄、懸空 symlink、FIFO 等）也由一行 `WARNING:` 逐一點名並附原因。這個目錄不是 conf.d，不套用 conf.d 的拒絕；每個檔由讀者判定它是什麼（[#3426](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3426)）：先以 kubectl 的 manifest 讀法（`da-crdecode`）讀，其中 ConfigMap 的 data 值若是 rule file 就遷移；已經是 PrometheusRule 的物件不轉換、不算錯誤（結束碼不受影響），stderr 以一行 `NOTE:` 與 checklist 的「已是 PrometheusRule CRD（不需遷移）」段點名（`--json` 的 `already_crd`）；`kind: List`（`kubectl get cm -o yaml` 的輸出）照 kubectl 展開成它的 items 逐一讀，item 必須是帶 `apiVersion` 與 `kind` 的物件、不能再是 List；被拒收時，若以任意 YAML 讀法（`da-crdecode --any-shape`）讀出的是「單一 mapping、宣告 `groups`」的純 rule file，就當 rule file 遷移；兩種讀法都讀不了的檔（例如 annotation 值是 `.inf`）交給 Prometheus 的 rule loader（`da-read prometheus-rules`）判，讀得出 `groups` 就當 rule file；其餘的檔（YAML 壞掉、頂層是 list 或純量、沒有 `kind` 的 document、kubectl 不會套用的 List item）一律讓整次執行以結束碼 `2` 停下、一個檔都不寫，stderr 逐檔點名並附讀者的理由（`--json` 時 stdout 為空（[#3558](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3558)））。⚠️ 已知例外：ConfigMap 的 data 值若兩個讀法（Kubernetes 的 YAML 讀法與 Prometheus 的 rule loader）都讀不了，視為不是 rule file 的檔（例如 Alertmanager 的 markdown 模板），不讀也不報錯；後果是縮排用了 tab 之類壞到兩者都讀不了的 rule 值，放在 ConfigMap 裡時不會被讀到、也不會報錯（整個檔本身是 rule file 時不在此列，會點名報錯）。rule file 被 Prometheus 的 rule loader 拒收，或找不到 `da-crdecode`／`da-read` 時，同樣在寫任何檔之前以結束碼 `2` 停下，stderr 附原因（`--json` 時 stdout 為空）。⚠️ 先前這些情況只印 WARNING（或記進 `issues`／`errors`）並照常寫出其餘 CRD、結束碼 0。不存在、不是目錄或是 symlink 迴圈 ⇒ exit `2`，分析與寫檔之前點名（`--json` 時 stdout 為空（[#3558](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3558)）；先前列進 `issues` 後照樣寫出 checklist 與 CRD、rc 0，[#3392](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3392)）。存在卻無法列出內容（da-guard 的走訪把根目錄標為 `unlistable_dir`，例如權限 `0311`）⇒ exit `2`（`--json` 時 stdout 為空；⚠️ 先前只印一行 `WARNING:`、以 0 個來源檔產出遷移、rc 0，[#3446](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3446)）。判定時存在、讀取前才被刪掉 ⇒ exit `2`、什麼都不寫（先前記進 `issues`、照樣寫出 checklist、rc 0，[#3721](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3721)）。頂層沒有任何 da-guard 列為 config 檔的檔（空目錄、只有 `notes.txt`、檔案都在子目錄裡）⇒ exit `2`、什麼都不寫（⚠️ **行為變更**，先前以 0 個來源檔產出 checklist 與 CRD、rc 0，[#3462](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3462)） | （必填） |
| `--config-dir <DIR>` | ⛔ 不再使用：本工具不讀 conf.d。給了就結束碼 2（見上方） | — |
| `--output-dir <DIR>` | 把 CRD 與 checklist 寫進這個目錄。⚠️ **寫檔要同時滿足：給了本旗標 _且_ 沒帶 `--dry-run` _且_ 沒帶 `--checklist-only`**（與下面 `--json` 信封同一組判別條件）；任一不成立就改印到 **stdout**、一個檔也不寫。`-` 不是目錄，會被拒絕（結束碼 `2`，[#3107](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3107)） | 無 |
| `--namespace <NS>` | 目標 K8s namespace | `monitoring` |
| `--receiver-template <TYPE>` | ⛔ 只供已移除的 AlertmanagerConfig 產出；給了就結束碼 2 | — |
| `--secret-name <NAME>` | ⛔ 只供已移除的 AlertmanagerConfig 產出；給了就結束碼 2 | — |
| `--secret-key <KEY>` | ⛔ 只供已移除的 AlertmanagerConfig 產出；給了就結束碼 2 | — |
| `--dry-run` | 僅預覽，不寫入檔案 | false |
| `--checklist-only` | 僅產出遷移清單 | false |
| `--json` | JSON 輸出模式 | false |

> ⚠️ **`--json` 的 top-level 結構有三種，判別順序如下**（#1582，8 組合逐一實測）：
> 1. `--checklist-only` —— **壓過其他所有旗標**（含 `--dry-run` 與 `--output-dir`）⇒ **checklist 信封**（多 `checklist` / `status` 兩鍵，`prometheus_rules` 是**計數**）；
> 2. 否則 `--dry-run` **或**沒給 `--output-dir` ⇒ **預覽信封**（`metadata` / `errors`，`prometheus_rules` 是 **CRD 清單**）；
> 3. 否則（有 `--output-dir`、無 `--dry-run`、無 `--checklist-only`）⇒ **寫入報告**（`configmap_files` / `rule_groups` / `tenants` / `total_crds`，`prometheus_rules` 是**計數**；`already_crd` 列出來源目錄裡已是 PrometheusRule 的物件 `{file, name}`，未轉換）。
>
> ⛔ 三者鍵名重疊而型別不同。消費端要按上面的順序判，**不能只看 `--output-dir`**——`--output-dir DIR --dry-run` 給的是預覽信封，不是報告。

**一個來源物件產出一個 PrometheusRule**（[#4041](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4041)）

- 一個 ConfigMap 不論有幾個 rule 檔 key，都合併成**一個** PrometheusRule，group 依 manifest 裡 key 的順序串接（`data` 的 key 在前、`binaryData` 的在後；從叢集匯出的 manifest，key 是字母序，group 的順序因此可能與 repo 裡的檔不同；規則內容相同）；一個純 rule 檔是一個。`configmap_files` 與總結那行數的是這些來源物件。
- 物件名稱：`prometheus-rules-<pack>` 這種名稱的 ConfigMap（本平台規則包的 ConfigMap）與 `rule-pack-<pack>.yaml` 產出 `da-rule-pack-<pack>`，與 `operator-generate` 對同一個規則包的物件同名；其他來源是 `da-rule-pack-<來源名稱小寫>`（名稱開頭的 `rule-pack-` 不重複）。
- 以下情形結束碼 `2`，不寫任何檔、也不印預覽（`--dry-run`、`--json`、`--checklist-only` 相同），每一筆都點名：兩個來源會產出同名的物件；產出的名稱不是合法的 Kubernetes 物件名稱，或長到輸出檔名寫不出來；產出的名稱與來源目錄裡已有的 PrometheusRule 同名；同一個 ConfigMap 的兩個 key 有同名的 group（Prometheus 允許，因為是不同的 rule 檔；一個 PrometheusRule 裝不下）。
- `--output-dir` 裡已有本工具命名的 PrometheusRule 檔（`da-rule-pack-*.yaml`）而這次不會寫它時，結束碼 `2`、不寫任何檔（`--dry-run` 相同；`--checklist-only` 不寫 CRD，不看這個目錄）：checklist 以整個目錄為對象的步驟（dry-run 驗證、回滾）會連它一起算進去。這次會寫的檔照舊覆寫。
- ⚠️ 舊版把規則包的物件命名為 `da-rule-pack-prometheus-rules-<pack>`，也會把名稱中間的 `rule-pack-` 切掉（`my-rule-pack-foo` 舊名 `da-rule-pack-my-foo`，現在是 `da-rule-pack-my-rule-pack-foo`）。套用過舊版輸出的叢集，套用新輸出後新舊物件並存、同一批規則載入兩次；checklist 的 Phase 5 逐一列出這次計畫裡被改名的物件（舊名 → 新名）與找出舊名物件的指令；同一個舊名可能在不同 namespace 各有一個，只處理當初套用舊版輸出的那個 namespace 裡的；先備份，確認新名物件已載入、且舊名物件的每個 group 都在新名物件裡之後再刪除（有不在的就不是這次遷移的來源，不要刪）。帶同一個標籤的其他物件屬於別次遷移，不要動。

**範例**

```bash
# 基本：checklist 與 CRD 走 stdout（不寫檔）
da-tools migrate-to-operator --source-dir configmaps/

# 要寫成檔案就明確指定目錄（#1582：寫入是 opt-in）
da-tools migrate-to-operator --source-dir configmaps/ --output-dir ./migration-output

# 預覽遷移計畫
da-tools migrate-to-operator --source-dir configmaps/ --dry-run

# 僅產出 checklist
da-tools migrate-to-operator --source-dir configmaps/ --checklist-only

# JSON 報告模式
da-tools migrate-to-operator --source-dir configmaps/ --json
```

#### Rollback 程序

若遷移至 Operator 後需回退至 ConfigMap 模式：

**Step 1: 停止 Operator 路徑**
```bash
# 移除 PrometheusRule CRDs
kubectl delete prometheusrules -n monitoring -l app.kubernetes.io/part-of=dynamic-alerting

# 移除舊版留下的 AlertmanagerConfig CRDs (若有)
kubectl delete alertmanagerconfigs -n monitoring -l app.kubernetes.io/part-of=dynamic-alerting
```

**Step 2: 恢復 ConfigMap 路徑**
```bash
# 切換 Helm values
helm upgrade threshold-exporter ./charts/threshold-exporter \
  --set rules.mode=configmap

# 驗證 ConfigMap rules 已重新載入
kubectl logs -n monitoring deployment/threshold-exporter | grep "SHA256"
```

**Step 3: 驗證**
```bash
# 確認 alerts 正常觸發
da-tools drift-detect --dirs conf.d --mode configmap
promtool query instant 'count(ALERTS{alertstate="firing"})'
```

> ⚠️ Rollback 不會刪除你先前以 `--output-dir` 寫出的 CRD 檔案，可隨時重新 apply；沒留檔時，用當初產生它的指令重跑（repo 不提交這份產物）：migration 的輸出用原本的 `--source-dir` 加 `--output-dir <dir>` 重跑 `da-tools migrate-to-operator`；從 rule pack 產生的 CRD 重跑 `da-tools operator-generate --output-dir <dir>`。

---

#### migrate-credentials

找出 conf.d 裡**明文寫出**的 receiver 憑證，把租戶自己的改寫成 Secret 參照，並列出要輪替的每一處（[#1560](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1560)）。⚠️ BREAKING（⑤-b）：產生器以同一個判定（`_lib_validation.plaintext_credential_findings`）拒收這些明文（`generate-routes --validate` 的 `credential_plaintext`，[規則](integration/notification-routing.md#憑證放在-secret)），這個工具是遷移的路。⚠️ v2.9.0 映像還沒有這個子命令，下方範例要等下一版映像。 <!-- image-caveat: v2.9.0 -->

**判定**（owner 裁決，表在 `_lib_validation.CREDENTIAL_REF_SITES` 的 `plaintext` 欄與 `CREDENTIAL_PLAINTEXT_SITES`）：

| 位置 | 明文 |
|------|------|
| slack `api_url`、teams `webhook_url`、rocketchat `url`、pagerduty `routing_key`／`service_key`、email `auth_password`、webhook `http_config` 底下可放參照的每一處 | 拒收，只收參照 |
| webhook `url` | 收；但帶 userinfo（`user:pass@`、只有 `user@` 也算）時拒收 |
| `http_config.proxy_connect_header`、`http_config.oauth2.proxy_connect_header` | 出現就拒收（不論值）：改由平台在 Alertmanager 以 Secret 帶入 `HTTPS_PROXY`，租戶寫 `proxy_from_environment: true` |
| `http_config.proxy_url`、`http_config.oauth2.proxy_url` | 帶 userinfo 時拒收（替代寫法同上） |
| email `headers`、`http_headers.*.values`、`oauth2.endpoint_params`、`oauth2.claims` | 允許 |

讀的是每個檔**原本寫的** receiver（不是合併後的）：租戶的 `_routing`（receiver、`overrides[i]`、`routes[i]`）與 `tenants.<t>._routing_enforced`，以及平台的 `_routing_defaults`、routing profile、頂層 `_routing_enforced`——沒有任何 plane 讀的位置也列（寫在那裡的值一樣在 repo 裡）。讀不了的檔 ⇒ 結束碼 `2`。

**輸出**

1. **改寫計畫**：租戶 `_routing` 裡拒收的明文換成 `{secret: {key: <key>}}`。key 由位置與欄位路徑推導（`receiver.api_url`、`overrides.0.receiver.http_config.basic_auth.password`），須符合 Secret data key 規則且在租戶內唯一，推導不出或撞名就不改、列給人決定。預設印出結構化的計畫（`plan`：檔名、行號、位置路徑、租戶、改寫成的 data key `ref_key`），文字與 `--json` 兩種格式；不印任何取自檔案文字的內容，所以沒有 diff——要看實際差異，`--write` 之後自己跑 `git diff`。`--write` 經 `da-guard write` 寫回。⚠️ 被改寫的值在 list 裡（`overrides`／`routes`／`http_headers.*.secrets`）時整個 list 重寫，list 內的註解不保留。
2. **Secret 清單**：`--manifests-out DIR` 搭配 `--write` 時為每個租戶寫一份 `da-<tenant>.yaml`（`kind: Secret`、`stringData`），建檔即 0600，與 conf.d 的改寫一起成敗：任一處被擋（`blocked_after_rewrite`、`rewrite_not_effective`、`rewrite_refused`）兩者都不寫。不帶 `--write` 時只檢查路徑，`manifests[].path` 顯示將會寫到哪裡（`written: false`）。
3. **待輪替清單**：每一處明文的檔名、行號、欄位路徑、所屬租戶，不含值；處置見 [secret-leak-remediation-sop](internal/secret-leak-remediation-sop.md)。值在 list 裡時行號是那個 list 的鍵所在行（`--json` 的 `line_is_field: false`）。

不自動處理、列給人決定（`decisions`，附原因）：平台位置的明文（含帶 userinfo 的 URL，建議文字另寫）、沒有任何 plane 讀的位置（租戶的 `_routing_enforced`、非 `_` 開頭檔頂層的 `_routing_enforced`、非 carrier 的 `_routing_defaults` 等：建議刪除，但照樣列進待輪替清單）、不合法的 tenant id（`tenant_id_invalid`，不改寫、不產生清單）、帶 userinfo 的 webhook url、四處代理憑證、推導不出或撞名的 key、list 裡有寫不回去的值（只有那個 list 退場）、改寫後讀回該位置仍是明文（`rewrite_not_effective`：整批不寫）。沒有任何 plane 讀的檔（例如同目錄第二個 defaults carrier）列在 `unread`，結束碼至少 1，不會印「No credential is written out」。

改寫後的樹會在暫存複本上交給產生器判定（套 `--policy`；產生器只讀磁碟上的整棵樹，所以複本是整個 conf.d，放在權限 0700 的暫存目錄、判完即刪，期間其他位置的明文值也在其中）：仍會被擋的參照（例如 `auth_password` 需要 policy 的 `allowed_domains`、`http_config` 的參照需要 `follow_redirects: false`），以及改寫前有路由、改寫後消失的租戶，列在 `blocked_after_rewrite`（kind／field 只用封閉詞彙，對不上的寫 `other`）。這時不算完成，而且 **`--write` 什麼都不寫**（清單與 conf.d 都不寫）、結束碼 1：先修好 policy 或 `http_config` 再跑。

⛔ 憑證值只會寫進 `--manifests-out` 的檔。報告裡的字串只來自工具自己的常數、檔案路徑、合法的 tenant id、推導出的 key 與位置路徑；位置路徑裡使用者自取的 map key（header 名稱、profile 名稱）只在是 64 字以內的 HTTP token 時照印，否則印 `<key>`；推導出的 key 也須符合同一條規則，否則判 `key_invalid`。

⛔ **工具保證什麼、不保證什麼**（owner 裁決）：只保證**被改寫的憑證欄位本身**不再是明文——dry-run 改寫後以 parse-tree 讀回（anchor、alias、merge key 都解開）、用同一個判定重判，仍是明文就判 `rewrite_not_effective`、整批不寫；真的寫入後再把檔案讀回判一次，仍有明文就結束碼 `2`，訊息寫明「已寫入，但下列位置仍是明文」並列出位置（不含值）與已寫出的清單。**不保證**找得到其他副本：同檔的其他欄位、merge 來源（anchor）、註解、別的檔、git 歷史裡的舊值都可能還在。所以待輪替清單上的每個值都必須照 [secret-leak-remediation-sop](internal/secret-leak-remediation-sop.md) 輪替，輪替之後那些副本才失效。另外，被改寫那一行的行尾註解會被 `da-guard write` 丟掉。

**語法**

```bash
da-tools migrate-credentials --config-dir <DIR> [options]
```

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--config-dir <DIR>` | conf.d 根目錄；經 da-guard 讀（找不到 da-guard 結束碼 `2`） | （必填） |
| `--write` | 把改寫寫回 conf.d（經 `da-guard write`，整批一起判、全有或全無）。必須同時給 `--manifests-out`，否則結束碼 `2`、什麼都不寫——值離開 conf.d 之後要有地方放；Secret 清單先寫，conf.d 後寫。`blocked_after_rewrite` 非空、或有檔不能改寫（`rewrite_not_effective`、`rewrite_refused`）時什麼都不寫（見上）。清單寫到一半失敗時結束碼 `2`，點名已寫出的清單並寫明 conf.d 未改；`da-guard write` 失敗時結束碼 `2`，點名「清單已寫出、conf.d 未改」（或部分寫入時改了哪些檔）與清單路徑；寫入後讀回仍有明文時結束碼 `2`（見上） | false |
| `--manifests-out <DIR>` | 搭配 `--write` 時每個租戶一份 `da-<tenant>.yaml`（0600，以 `O_NOFOLLOW` 開檔），必須是 DIR 的直接子項、tenant id 必須合法。DIR 不是目錄、是 conf.d 或在它底下、在 git worktree 內；任一份清單的實際路徑在 git worktree 內；或清單路徑已存在且是 symlink、不是一般檔、有其他 hard link、或就是某個 conf.d 檔 ⇒ 結束碼 `2`，寫任何東西之前 | 無 |
| `--policy <PATH>` | 部署端 policy（`allowed_domains`、`shared_secrets`），改寫後的綁定判定照它判；同 `generate-routes --policy` | 無 |
| `--json` | 報告以一份 JSON 文件印到 stdout（`schema: da-tools.migrate-credentials/v1`；`plan`、`manifests`、`decisions`、`rotate`、`blocked_after_rewrite`、`unread`、`unjudged`、`notes`） | false |

**結束碼**

| 代碼 | 說明 |
|------|------|
| `0` | 沒有任何明文要處理、沒有判不了的 receiver，且每個 config 檔都讀了 |
| `1` | 有發現、有判不了的 receiver（`unjudged`：`type` 不是已知型別、receiver 不是 mapping、`overrides`／`routes` 不是 list 或其中一項不是 mapping，列出檔名、位置與原因；先照 schema 修好再跑，產生器同樣擋下），或有沒有任何 plane 讀的檔（`unread`）（報告就是答案；`--write` 改寫完也是 1，待輪替清單仍在；改寫會被擋而 `--write` 什麼都沒寫時也是 1） |
| `2` | 用法／I/O 錯誤、沒有可用的 da-guard、有讀不了的檔、`--manifests-out` 被拒、清單或 `da-guard write` 寫入失敗、寫入後讀回仍有明文 |

**範例**

```bash
# 只看：改寫計畫、要建的 Secret、要輪替的位置
da-tools migrate-credentials --config-dir conf.d

# 套用：Secret 清單與 conf.d 一起寫；清單目錄在 repo 之外，另掛進容器
# （da-tools 只掛當前目錄，而清單不得寫進 git worktree）。之後用 git diff 看改了什麼。
# ⚠️ 容器看不到主機的 .git，工具在容器裡判不出 /secrets 是否位在主機的 git 倉庫內：
# 請自行確認 $HOME/da-secrets 不在任何 git 倉庫裡（例如 $HOME 本身是 dotfiles repo）
mkdir -m 700 -p "$HOME/da-secrets"
docker run --rm --network=host --user "$(id -u):$(id -g)" \
  -v "$(pwd):/workspace" -w /workspace -v "$HOME/da-secrets:/secrets" \
  ghcr.io/vencil/da-tools:v0.0.0-dev migrate-credentials --config-dir conf.d \
  --manifests-out /secrets --write --policy policy.yaml

# 機器讀：待輪替清單
da-tools migrate-credentials --config-dir conf.d --json | jq -r '.rotate[] | "\(.file):\(.line) \(.location)"'
```

---

#### rule-pack-split

將 Rule Pack 分層拆分為 edge（Part 1）和 central（Parts 2+3），支援 Federation Scenario B。

**用途**：多叢集 Federation 場景；邊端（edge）與中央（central）分離部署。

**語法**

```bash
da-tools rule-pack-split [--rule-packs-dir <dir>] [options]
```

**選項**

| 選項 | 說明 | 預設值 |
|------|------|--------|
| `--rule-packs-dir <DIR>` | Rule Pack 目錄；pack 清單取自 `rule_pack_files` 這份宣告（頂層 `rule-pack-*.yaml`／`.yml`，旁邊的 `threshold-registry.yaml` 與 `pack-catalog.yaml` 也已宣告），目錄頂層其他 YAML（副檔名不分大小寫）或懸空 symlink 會被點名、結束碼 2（[#3426](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3426)）。宣告為平台 pack 的（`_lib_consumer_read.PLATFORM_PACKS`，即 `rule-pack-platform.yaml`）不算在內：它是平台自監控，不屬於租戶 rule 的 edge／central 切分（[#1595](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1595)）。 | `rule-packs/` |
| `--output-dir <DIR>` | 輸出目錄。`-` 不是目錄，會被拒絕（結束碼 `2`，[#3107](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3107)） | `split-output/` |
| `--operator` | 改輸出 PrometheusRule CRD YAML | false |
| `--namespace <NS>` | CRD 的 namespace | `monitoring` |
| `--gitops` | GitOps 模式（key 排序、輸出可重現） | false |
| `--dry-run` | 不寫檔 | false |
| `--json` | 以 JSON 印出報告 | false |

工具只做 Scenario B 的 edge／central 拆分，選擇 Federation 場景的選項尚未實作；輸出格式改由 `--operator`／`--gitops` 決定。

**輸出結構**

```
split-output/
├── edge-rules/       (Part 1：正規化 recording rule)
│   └── rule-pack-<db>.yaml
└── central-rules/    (Parts 2+3：閾值正規化與告警)
    └── rule-pack-<db>.yaml
```

group 名稱沒有 `-normalization`／`-threshold-normalization`／`-alerts` 後綴時，工具依資料位置逐條分配（recording rule 到 edge、alert 到 central），並印一行 WARN。

edge 規則讀到只有中央才有的 threshold-exporter 序列時（例如 kubernetes pack 的租戶集合讀 `tenant_metadata_info`），每個檔印一行 `NOTE: edge must federate from central (<檔名>): <序列>`，`--json` 報告的 `validation.edge_central_inputs` 列同一份清單；最後再印一行涵蓋全部序列的 `match[]`；這些序列要加進邊緣的 federation job（[多叢集整合指南](integration/federation-integration.md#邊緣要從中央拉的序列)）。

**範例**

```bash
# Scenario B 分層拆分
da-tools rule-pack-split --rule-packs-dir rule-packs/ --output-dir federation-split/
```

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

兩種寫入都要 exporter 帶著內建表：刪掉複製品後，沒有內建表的 exporter 對那些鍵什麼都不送；已發布、沒有內建表的 exporter 讀到根層 `"disable"`，會丟掉整份根 `_defaults.yaml`，每個租戶的根層預設列一起消失。所以 `--apply` 要用 `--exporter-digest` 給每個讀這棵樹的 exporter 的內建表摘要（它的 `da_config_builtin_defaults_info{digest}`），沒給或任何一個與本指令的不同，就什麼都不寫。改寫要和升級 exporter 放在同一個變更裡做，刪除要等全部升級完（見漸進遷移 playbook 的[升級平台版本前的檢查](scenarios/incremental-migration-playbook.md#升級平台版本前的檢查)）。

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
