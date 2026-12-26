---
title: "IaC Lint Baseline — Container/k8s SAST residual findings"
tags: [internal, lint, security, iac, ci]
audience: [contributors, maintainers]
version: v2.9.0
verified-at-version: v2.9.0
lang: zh
---

# IaC Lint Baseline — 容器與 Kubernetes 設定的安全檢查

改 Dockerfile、Helm chart、`k8s/` manifest 或 workflow，被安全檢查擋下時看這裡：哪一層在擋、能不能豁免、去哪裡登記。

| 我改了什麼 | 看哪節 | 本地怎麼跑 |
|---|---|---|
| Dockerfile | [Layer 1](#layer-1--dockerfile) | `python3 scripts/tools/lint/check_iac_vibe_rules.py` |
| Helm chart | [Layer 2](#layer-2--helm-template) | `python3 scripts/tools/lint/check_iac_helm.py` |
| values、manifest 裡的密碼或 token | [Layer 3](#layer-3--helm-values-與-manifest-的-secret-字面值) | `python3 scripts/tools/lint/check_helm_values_secrets.py` |
| `k8s/` manifest | [Layer 4](#layer-4--k8s-raw-manifest) | `python3 scripts/tools/lint/check_k8s_manifests.py` |
| 跨 namespace 的服務 URL | [跨 namespace URL](#跨-namespace-服務-url) | `python3 scripts/tools/lint/check_cross_ns_url_consistency.py` |
| GitHub workflow | [Workflow 檢查](#github-workflow-檢查) | `pre-commit run actionlint --all-files`、`pre-commit run zizmor --all-files` |
| `rule-packs/` 的告警規則 | [pint-lint-baseline.md](pint-lint-baseline.md) | `python3 scripts/tools/lint/check_pint.py` |
| 映像 CVE 豁免 | [映像 CVE](#映像-cve-掃描與豁免) | — |

選工具的原則：有現成的開源引擎就用它，外面包一層本專案的嚴重度與豁免規則；沒有對應引擎才自己寫。

## Severity → Action

四層共用這張表。

| Severity | Action | 哪些發現 | 怎麼豁免 |
|---|---|---|---|
| **Critical** | **BLOCK** | L1：Vibe 規則 V0–V4、hadolint `error`。L2／L4：`privileged-container`、`privilege-escalation-container`、`host-network`、`host-pid`、`host-ipc`、`docker-sock`。L2：`ALLOW_EMPTY_*`／`INSECURE_*=true` | **不能**，必修 |
| **Secret 字面值**（L3） | **BLOCK** | key 名像 secret、值是非空的硬編字面 | 確定不是真 secret 時，在 `lint-exemptions.toml` 加一筆 `lint = "helm-values-secrets"`（格式見 [lint-policy §5](lint-policy.md)） |
| **High** | **WARN**：已登記理由的不擋；**沒登記就擋** | L2／L4：`run-as-non-root`、`no-read-only-root-fs`、`unset-cpu-requirements`、`unset-memory-requirements`、`capabilities-add`。L1：hadolint `warning` | L2：`check_iac_helm.py` 的 `EXEMPTIONS`。L4：`check_k8s_manifests.py` 的 `EXEMPTIONS`。L1：`_iac_warn_baseline.py` 的 `REGISTER` |
| **Medium／Low** | **INFO**：只印出來 | 其餘 kube-linter 檢查；hadolint `info`／`style` | 不需要 |

登記表就是稽核清單，本頁不另抄一份。新增一筆是「刻意開放一項權限」，要寫理由並經 review。

**擋合併靠必要檢查**：`Lint`（L1、L3、跨 namespace URL、workflow 檢查）與 `Container SAST (Helm L2 + raw k8s L4)`。清單、以及新增或改名的順序（先合併、回報過一次，owner 才能把它設成必要），以 [`.github/required-checks.yaml`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/.github/required-checks.yaml) 為準；改 branch protection 是 owner 的人工操作。

**合併後 main 壞了**由 `.github/workflows/main-red-detector.yml` 開票通報，規則寫在 `scripts/ops/main_red_report.py` 的 docstring。修改這支 workflow 的 PR 驗不到它自己（它只從預設分支執行），合入後用 `workflow_dispatch` 手動驗。

## Layer 1 — Dockerfile

引擎 hadolint，加上本專案規則 V0–V4。hook：`iac-sast-check`。

⚠️ 直接跑 `hadolint <Dockerfile>` 用的是它的預設等級，不是本 repo 的設定。要跑 `check_iac_vibe_rules.py`。

### WARN 的登記

- 每一筆 `warning` 都要在 `scripts/tools/lint/_iac_warn_baseline.py` 的 `REGISTER` 寫說明、理由、退場條件，以（Dockerfile 路徑, 規則碼）為鍵。
- 改完跑 `python3 scripts/tools/lint/check_iac_vibe_rules.py --write-baseline` 重寫下面的表，不要手改。
- 三種情況會紅：沒登記、登記的發現已經消失、表與工具輸出不一致。修法是寫理由、刪登記或重新產生，不能用 `lint-exemptions.toml` 豁免。

**DL3018 政策（apk 不 pin 版本）**：平台刻意用 `apk add --no-cache`，靠每月重建與 Trivy CRITICAL/HIGH 掃描把關。Alpine 套件庫很快就丟棄舊版本，pin 版本會讓建置突然中斷。下表 DL3018 各列只補充該映像為什麼需要那些套件。

<!-- BEGIN GENERATED: iac-l1-warn-baseline -->
| # | Dockerfile | Code | 筆數 | 說明 | Rationale | 退場 / 修補 |
|---:|---|---|---:|---|---|---|
| 1 | `components/da-tools/app/Dockerfile` | DL3018 | 1 | runtime `apk add --no-cache git openssl` 未 pin | apk 不 pin 版本是平台政策（見本節上方「DL3018 政策」）。openssl：`da-tools fed-key` 用它產生聯邦簽章金鑰。git：issue 1444，`da-tools init` 產出的 GitLab pipeline 在這個映像**裡面**跑 blast-radius job，要用 git 讀 MR 的 base commit；映像以 nonroot 執行，job 裡沒辦法 `apk add`，只能裝進映像。 | 政策性 deferred；除非改採 pinned-base 策略，否則保留 |
| 2 | `components/tenant-api/Dockerfile` | DL3018 | 1 | `apk add --no-cache git ca-certificates tzdata` 未 pin | apk 不 pin 版本是平台政策（見本節上方「DL3018 政策」）。git：tenant-api 的 gitops writer 要 shell out 到 git（同 Layer 2 `EXEMPTIONS` 的 tenant-api 列）。 | 政策性 deferred；除非改採 pinned-base 策略，否則保留 |
| 3 | `helm/federation-gateway/audit-sidecar/Dockerfile` | DL3018 | 1 | runtime `apk add --no-cache logrotate` 未 pin | apk 不 pin 版本是平台政策（見本節上方「DL3018 政策」）。 | 政策性 deferred；除非改採 pinned-base 策略，否則保留 |
| 4 | `try-local/generator/Dockerfile` | DL3018 | 1 | runtime `apk add --no-cache git` 未 pin（try-local demo stack 專用映像，#2903） | apk 不 pin 版本是平台政策（見本節上方「DL3018 政策」）。該行上方的註解即援引此政策。generator-service 用 git 讀 `--repo` 與請求的 base commit（`scripts/tools/ops/generator_service.py` 的 `--git` 旗標，#4035）；映像以 nonroot（uid 10001）執行，不能在執行期 `apk add`。nightly image scan 有掃這個映像。 | 政策性 deferred；除非改採 pinned-base 策略，否則保留 |
<!-- END GENERATED: iac-l1-warn-baseline -->

### hadolint 的等級與指令註解

- **等級只寫在一處**：`check_iac_vibe_rules.py` 的 `HADOLINT_RULES` 與 `HADOLINT_TRUSTED_REGISTRIES`。repo 沒有 `.hadolint.yaml`，放一個也不會被讀；`HADOLINT_*` 環境變數會被清掉。
- **`# hadolint ignore=` 沒有作用**。合法例外寫進 `lint-exemptions.toml`（`lint = "iac-vibe-rules"`，`match` 是該行原始碼的片段）。
- **`# hadolint shell=<x>` 與 heredoc 裡的 `# shellcheck ...` 註解會被擋**（V4）：它們會讓 ShellCheck 跳過後面的 RUN，又沒有旗標能關。映像的 shell 真的不同時，用 `SHELL [...]` 指令。
- **每次執行都會驗證設定真的生效**：hadolint 讀不懂設定時會默默退回預設，所以 wrapper 每次多送一份會觸發各規則的測試 Dockerfile，等級不符就回 2。做法與理由見該檔檔頭。
- **真引擎的測試**在 CI 的 `Lint` job 跑（`VIBE_REQUIRE_HADOLINT=1`，找不到 hadolint 就失敗）。`Python Tests` 沒有 hadolint，那裡會 skip。

## Layer 2 — Helm template

引擎 kube-linter，對渲染後的 chart 檢查；另掃 chart 原始碼的 `ALLOW_EMPTY_*`／`INSECURE_*`，並檢查 `capabilities.add`。hook：`iac-helm-sast-check`（manual stage，CI 必擋）。

- **渲染哪些組合**：chart 預設值、每個 `values-*.yaml`，以及 `RENDER_EXTRA_SHAPES` 列的其他部署形狀。每次都以 `RENDER_BASE_VALUES` 當第一個 `-f`。
- **豁免寫在 `EXEMPTIONS`，不寫在 chart 註解**：`helm template` 會剝掉註解。鍵是 `(chart, check)`，或 `(chart, check, container)` 只豁免一個容器；多容器的 chart 用後者，免得順便放行別的容器。
- **沒用到的豁免也會擋**：修好後要刪掉登記，否則下一次回歸會被悄悄放行。
- **可以修掉的一筆**：`tenant-api` 的 `no-read-only-root-fs`，把 git 工作目錄移到可寫的 volume 就能開唯讀 root。`mariadb-instance` 的同一項，要先盤點 `/run/mysqld`、`/tmp` 的掛載。`vector` 的兩筆是讀主機 log 所必需，它因此獨立放在 `vector` namespace。
- 不採用 trivy 的 config 掃描：與 kube-linter 高度重疊，兩個引擎的結論會互相走樣。

## Layer 3 — Helm values 與 manifest 的 secret 字面值

自寫檢查（沒有對應的開源引擎）。hook：`helm-values-secrets-check`。平常只看這次變更新增的行，`--full-scan` 掃全部。

- **抓什麼**：key 名以 `password`、`token`、`apiKey`、`secret` 這類字結尾，值卻是非空字面字串。連低熵的 `password: hunter2` 也抓，這是 trufflehog 抓不到的。
- **掃哪裡**：`helm/` 的 values 與所有 template（secret 誤放進 ConfigMap 最常見），以及 `k8s/**/*.yaml`。
- **不算違規**：空值、`${VAR}`、`{{ ... }}`、`<changeme>`／`REPLACE_WITH_*` 這類 placeholder、布林、數字、時間長度、`secretKeyRef`、YAML alias，以及 `existingSecret` 這類引用名稱。完整清單見該檔檔頭。
- **已知限制**：逐行掃描，block scalar（`key: |`）與 list item 裡的硬編值不掃，只剩 trufflehog 的高熵偵測。

## Layer 4 — k8s raw manifest

與 Layer 2 同一個 kube-linter 與同一套嚴重度，直接掃 `k8s/`。hook：`k8s-manifests-sast-check`（manual stage，CI 必擋）。

- `EXEMPTIONS` 的鍵是 `(repo 相對路徑, check)`，目前是空的：出現任何 High 都會擋。`tests/lint/test_check_k8s_manifests.py` 釘住這件事，新增豁免要一起改。
- 不套用 Layer 2 的 `INSECURE_*` 掃描：會誤報 Prometheus 合法的 `insecure_skip_verify`。
- 硬編的 secret 字面值由 Layer 3 抓。

**Namespace 要帶 Pod Security label**：`k8s/` 的每個 `kind: Namespace` 都要有 `pod-security.kubernetes.io/warn` 與 `.../audit`，值是 `privileged`／`baseline`／`restricted`；`enforce` 選填，寫了就驗值。違反只 WARN、**不擋**；什麼時候升級見 [`pss-enforcement-runbook.md`](pss-enforcement-runbook.md) §3。managed cluster 改不到 apiserver 的叢集預設，所以由這條檢查提醒。

## 引擎缺席或沒跑成：一律 rc 2

L1、L2、L4 與 pint 都經 `scripts/tools/_lib_engine.py` 執行引擎。引擎不在、起不來、逾時，或輸出證明不了它真的檢查過輸入（例如 docker daemon 沒開、kube-linter 找不到任何 object），結束碼一律是 **2**，**帶不帶 `--ci` 都一樣**。

- 裝引擎：`bash scripts/ops/install_tool.sh <tool>`（見 [toolchain-versions](toolchain-versions.md)）。
- 要跳過某個 hook，用 `SKIP=<hook id>`，畫面會顯示 Skipped 而不是 Passed。
- 新增呼叫引擎的程式，要經過 `_lib_engine`。`tests/shared/test_engine_call_sites.py` 會擋下直接啟動行程的寫法；例外與它看不到的寫法列在該檔。

## 映像 CVE 掃描與豁免

這與上面四層是兩件事，不用上面的登記表。

**會擋發版**：`release.yaml` 先推候選 tag、掃該 digest，通過才把正式 tag 指過去並簽章。可修的 HIGH／CRITICAL 會讓發版失敗。

**豁免檔放哪**：

| 映像 | 位置 |
|---|---|
| 自建 | `components/<image>/.trivyignore.yaml` |
| 第三方 | `.github/trivy-waivers/<nightly matrix name>/.trivyignore.yaml` |

上一層目錄名必須等於 nightly matrix 的 name。

**每一筆的規則**：

- 必填 `id`、`statement`、`justification`、真實的 `expired_at`，到期日最遠半年。
- `paths:` 必須恰好是那個上游 binary 的路徑。⚠️ 少寫、寫成 glob 或多列一條，同一個 CVE 出現在自家 binary 時也會被放行。
- 不准用純文字的 `.trivyignore`。
- 交付映像的掃描（`scan-delivered`）不收任何豁免。

nightly 摘要會列出各映像的豁免筆數與最早到期日。守衛：`tests/ops/test_nightly_scan_matrix_drift.py`（豁免內容）、`tests/ops/test_release_scan_before_publish.py`（發版掃描真的擋得住）。

## 跨 namespace 服務 URL

自寫檢查。hook：`cross-ns-url-check`。違反就 BLOCK。

有些服務只能在固定的 namespace（例如 `tenant-api` 只在 `tenant-api`），別處寫錯 URL 會連不上：

- **R1**：FQDN 的 namespace 寫錯（`<svc>.<ns>.svc`）。
- **R2**：在別的 namespace 用了不帶 namespace 的短名（`http://<svc>:<port>`）。

服務與 namespace 的對應寫在 `scripts/tools/lint/cross_ns_url_lint.config.yaml`，改資料不必動程式；檔案缺失或格式不對會回 2，不會默默通過。

- **掃描範圍**：`helm/*/values*.yaml`、`k8s/**/*.yaml`、`components/da-portal/nginx.conf`、`try-local/docker-compose.yaml`（只套 R1）。
- **看不到**：沒有 scheme 也沒有 port 的短名、host 與 port 拆成兩個 key、Helm template 與文件。
- **例外**：`lint-exemptions.toml`（`lint = "cross-ns-url"`）。暫時性的用 `tracking` 指向負責拿掉它的票；沒用到的條目算違規。

## GitHub workflow 檢查

兩支都是官方開源引擎，不加包裝，全 repo 零發現，所以沒有 baseline。

**actionlint**：查語法、型別、action 輸入，以及把 PR 標題、內文這類外部輸入直接拼進 `run:`。

- ⚠️ **沒有機器擋的一塊**：`github.base_ref`、PR number、commit SHA、tag 名這類它認為可信的值，直接拼進 `run:` 不會報。寫 workflow 時一律先綁到 `env:` 再用，靠 review 把關。
- 刻意關掉它的 shellcheck 與 pyflakes 整合：有裝才跑，會讓各機器結果不同。

**zizmor**：開哪些稽核由 [`.github/zizmor.yml`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/.github/zizmor.yml) 決定。

- inline 的 `# zizmor: ignore[...]` 無效：發現只能修掉，或在設定檔公開關掉整項稽核。
- 不打 GitHub API，所以需要連線的稽核不在內；「secret 該寫在哪一層」也沒有稽核涵蓋。
