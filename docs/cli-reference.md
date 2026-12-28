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
| `defaults_toplevel_ignored` | error | 已有 `defaults:`，但閾值之類的鍵寫在它外面，不會生效。請移到 `defaults:` 底下（`_routing_defaults`、`max_metrics_per_tenant` 這類本來就寫在頂層的不受影響） |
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

`defaults-impact` 的 JSON 報告、`served-values` 與 `effective` 都有 `config_hash`，代表這次讀到的整棵樹。它與 exporter 指標 `da_config_info` 的 `config_hash` 相同時，表示 Pod 載入的就是這份設定。檔名、位置與內容任一不同，值就不同。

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
