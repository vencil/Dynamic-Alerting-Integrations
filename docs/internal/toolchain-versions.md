---
title: "工具鏈版本對照 — 本地 / CI 同版的 SSOT 與守衛"
tags: [internal, ci, dx, toolchain]
audience: [contributors, maintainers, ai-agent]
verified-at: 2026-06-09
lang: zh
---

# 工具鏈版本對照（本地 ↔ CI）

本地（dev container、`make`、pre-commit）與 GitHub Actions 跑同一套工具版本，才不會因為版本不同出現「本地綠、CI 紅」。升版前來這裡查：版號寫在哪、還要改哪裡、誰會擋。

本頁不寫版本號，要看現值就打開「版號在哪」那一格的檔案。

| 我要做什麼 | 看哪節 |
|---|---|
| 不知道某個升級歸 Renovate 還是歸人 | [誰負責升](#誰負責升) |
| 處理 Renovate 開出來就紅的 PR | [Renovate PR 要人補的步驟](#renovate-pr-要人補的步驟) |
| 升 helm、trivy、promtool 這類 CLI 工具 | [`toolchain/`](#toolchain一個工具一個-pin-檔) |
| 升 Node、Python、Go、kubectl、ESLint、mermaid… | [其他工具對照表](#其他工具對照表) |
| 想知道哪些版本刻意不一致 | [已知未統一](#已知未統一) |

## 升版的通則

1. 改「版號在哪」那個檔，並在**同一個 PR** 改完「還要改哪裡」。
2. 有 checksum 的一起換，用上游公布的值覆核。
3. 跑該列的守衛。
4. 跨 major 另開 PR，附上上游 release notes 的破壞性變更評估。

## 誰負責升

Renovate 每週跑一次（設定在 `renovate.json`，每條規則的理由寫在它自己的 `description`）。major 一律要在 Dependency Dashboard 打勾才開 PR。

**判斷原則**：一個版號的所有出現處都由同一個 Renovate manager 改得到，就交給 Renovate；只改得到一半，守衛必紅，就在 `renovate.json` 關掉，改由人升。`tests/ops/test_renovate_config.py` 逐項檢查下表。

| 交給 Renovate | 人手動升 | 為什麼手動 |
|---|---|---|
| 每個 `uses:` 的 action 版本 | `runs-on:` 與 devcontainer base `image` | 兩者要同值，但分屬不同 manager |
| — | action `with:` 裡的工具版本 | 另一側是 devcontainer feature 或 pin 檔 |
| Dockerfile 的 `FROM` base image | `golang:*` builder | 跟著 `go.mod` 走 |
| Python 直譯器（`.python-version`、Dockerfile、devcontainer 同一支 PR；minor 也要打勾） | `tests/**` 與 `**/examples/**` 的 python 映像 | 不在 Renovate 範圍，那支 PR 會紅到手動補齊 |
| 部署的 Alertmanager 映像，連同 da-tools Dockerfile 的 `COPY --from=prom/alertmanager` | — | 由 `custom.regex` 一起升，`dockerfile` manager 不得再管 |
| OBI 端到端測試跑的映像（`toolchain/obi.env`；自己一支 PR，由 `obi-e2e.yaml` 判斷能不能升） | — | |
| forge-e2e 的 GitLab CE（`forge_e2e_run.sh` 的 `GITLAB_CE_IMAGE`） | — | |
| devcontainer feature 參照本身 | node、go feature 的 `version` | 與 `.nvmrc`、`go.mod` 同值 |
| `components/**` 的 Go 模組直接依賴 | 見下方「不歸它的 Go 依賴」 | |
| `toolchain/*.env` 裡有 `# renovate:` 註解的 | 沒有那行註解的 | 見 [`toolchain/`](#toolchain一個工具一個-pin-檔) |
| — | `tests/**`、`test/**` 其餘內容，npm 套件 | 不在 Renovate 範圍 |

**不歸它的 Go 依賴**：

- `go` 指令、indirect require、`scripts/**` 與 `tests/**` 的模組
- 以本地 `replace` 滿足的模組（vendored `gopkg.in/yaml.v3`、本 repo 的 threshold-exporter）
- **da-read 的全部 require**：`prometheus/prometheus` 與 `prometheus/alertmanager` 跟著部署映像的 PR 升。單獨升其他依賴，會讓 da-read 用與部署版不同的 loader 解碼，而且之後不會自動降回來。例外是修漏洞：映像裡的 promtool 也從這裡編，`tests/ops/test_promtool_build.py` 列出哪些依賴可以比 Prometheus 自己要求的新。

**Action 一律釘 commit SHA**，`actions/*`、`github/*` 也一樣：寫成 `owner/repo@<40 位 SHA> # vX.Y.Z`，之後由 Renovate 同時更新兩者。tag 可以被上游改指到別的內容，而 workflow 拿得到寫入權限與金鑰。由 zizmor 的 `unpinned-uses` 與 `test_every_action_is_sha_pinned_and_renovate_keeps_it_so` 擋。

交付給客戶的 action 是例外：`da-tools init` 寫出的 workflow 裡，官方 action 用大版號 tag，第三方釘 SHA。版號只寫在 `scripts/tools/ops/_init_pins.py`，portal 精靈讀由它產生的 `cicd-workflow.json`（`make cicd-workflow-json`）；它們和文件裡的 `uses:` 片段由 Renovate 併進 `GitHub Actions` 同一支 PR。

`dockerfile`、`devcontainer`、`pyenv` 三個 manager **不做** digest pin，要不要做是另一個決定。

## Renovate PR 要人補的步驟

| PR | 要做的事 |
|---|---|
| `Go modules`（每月 1–14 號之間開） | 可能一開出來就紅。`prometheus/common` 要同步 `tests/shared/am_duration_matrix.json` 的 `source` 與 schema 的 `$comment`；`VictoriaMetrics/metricsql` 要重新稽核 `vm_only_functions.yaml` 並改 `metricsql_version`。步驟寫在 PR 內文 |
| `third-party container images`、`Prometheus` | 在 PR 分支跑 `make renovate-fixup`。剩下的紅燈是上游 API 變更，要人修 |
| `Toolchain binaries` | 在 PR 分支跑 `make toolchain-fixup`，再對照上游公布的 checksum |
| `OBI` | 只換 digest 的做第 3 步就好。換版號的一開出來就紅，等人讀過新版再改指南：<br>1. 讀上游新版的 `TELEMETRY.md`（已知問題）與 `devdocs/features.md`（各協定的限制），對照指南 [`ebpf-request-metrics.md`](../integration/ebpf-request-metrics.md) 的〈限制〉與〈資料庫指標不要拿來告警〉，說法變了就改<br>2. 把中英兩份指南的版號與上游連結換成新版；〈負擔〉的表格保留當時量的版號<br>3. 等 `obi-e2e.yaml` 的 job 全綠。紅了先看結束碼：2 是環境架不起來，重跑；1 會寫出哪個情境不成立，在同一支 PR 改指南。上游行為真的變了（例如不再漏計），`tests/obi-e2e/` 裡斷言舊行為的情境也要一起改<br>4. PR 上的短測與〈負擔〉的表格差很多時才重量，步驟見 [`tests/obi-e2e/README.md`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/tests/obi-e2e/README.md) |
| 改到沒有發布線的 chart | Renovate 會順便把該 chart 的 `version` 升一個 patch。⚠️ 兩支 PR 從同一個 base 升同一個 chart 會得到相同版號：先合一支，另一支等 Renovate rebase 後再合，否則 main 上的 chart-version-bump 會紅 |

## `toolchain/`：一個工具一個 pin 檔

`toolchain/<tool>.env` 是該工具版號與 checksum 的唯一來源，消費端執行時讀它。誰在用、有什麼限制，寫在各檔檔頭。

**格式**：`KEY=VALUE` 加 `#` 註解。值不加引號、不含空白，只能引用同檔上方已設的 `${KEY}`；bash、make、Python（`scripts/tools/_lib_toolchain.py`）讀同一份。鍵以大寫工具名開頭（`-` 換成 `_`）：

| 鍵 | 內容 |
|---|---|
| `<P>_VERSION`、`<P>_URL`、`<P>_SHA256` | 版號、下載位址、該檔的 sha256 |
| `<P>_MEMBER`（選用） | tarball 內的 binary 路徑；沒有就是下載檔本身 |
| `<P>_DIGEST`（選用） | lint wrapper 的 Docker fallback 映像 digest |
| `<P>_VERSION_ARG`（選用） | 印版號的參數，預設 `--version` |

**安裝**：

- CI 用 `.github/actions/install-tool`（`with: tool: <tool>`）。有 Docker fallback 的工具可加 `best-effort: "true"`：只放過下載、解壓、安裝失敗，checksum 不符照樣失敗。
- 本地用 `bash scripts/ops/install_tool.sh <tool> [<目錄>]`（只支援 Linux x86_64）。dev container 建立時會自動裝。

**升版**：

- 有 `# renovate:` 註解的（`obi.env` 除外，它自己一支 PR，見[上一節](#renovate-pr-要人補的步驟)），由 `Toolchain binaries` PR 升版號與 digest；它改不到 `_SHA256` 與 `MIRRORS` 副本，用 `make toolchain-fixup` 補。
- 其他的手動改 `_VERSION`，再跑 `make toolchain-fixup TOOLS=<tool>` 重算 checksum。

手動升、或有特別限制的：

| 工具 | 限制 |
|---|---|
| promtool | 跟著部署的 Prometheus（`k8s/03-monitoring/deployment-prometheus.yaml`），由 `make renovate-fixup` 改，不要單獨升。只保證與平台的參考部署同語意，不涵蓋客戶自帶的 Prometheus。da-tools 與 recipe-preview 映像不下載它，改從 `components/da-read` 編同一版（`make promtool-build`）；它或 Go 有漏洞時，升 `go` 指令或 da-read 裡那個依賴就能修，不用等上游發版 |
| vector | 跟著 `helm/vector` 的映像 tag 改版號，再跑 `make toolchain-fixup TOOLS=vector` 與 `make chart-values` |
| kustomize | 要等於 da-tools init 交付的 kubectl 內嵌的版本（`tests/ops/test_generated_kustomize_build.py`） |
| kind、kind-node-image | 一起升：kind 版本決定能選哪些 node image。每個 `kind create cluster` 都要帶 `--image "${KIND_NODE_IMAGE}"` |
| victoriametrics | 有兩個 tarball 與一個映像 digest，`toolchain-fixup` 不會算，照檔頭手動改 |
| opa | 手動改版號，再跑 `make toolchain-fixup TOOLS=opa` |
| prometheus-floor（`toolchain/prometheus-floor.env`） | 不是我們出貨的版本，是客戶自帶 Prometheus 時能載入 rule pack 的最舊版本。改它要同步 `byo-prometheus-integration` 與 `prometheus-operator-integration` 中英版的「Prometheus ≥ X.Y」 |

**守衛**：`tests/shared/test_toolchain_single_source.py` 不准 `toolchain/` 以外的檔寫 pin 的 checksum 或字面版號，並比對 `_lib_toolchain.MIRRORS` 列的副本（devcontainer feature 選項、actionlint 的 pre-commit `rev` 這類讀不了檔的地方）。

## 其他工具對照表

| 工具 | 版號在哪 | 還要改哪裡 | 守衛 |
|---|---|---|---|
| Runner OS | 各 workflow 的 `runs-on` | `.devcontainer/devcontainer.json` 的 base `image` | `test_toolchain_pin_parity.py` |
| Node.js | `.nvmrc`（只寫 major） | devcontainer node feature；`.claude/hooks/session-start.sh` 的 `NODE_VERSION`、`NODE_SHA256`；`components/da-portal/Dockerfile` 的 `FROM node:` | `test_toolchain_pin_parity.py` |
| Python | `.python-version`（到 patch） | devcontainer python feature；每個 `FROM python:`；YAML 裡的 `image: python:`。⚠️ distroless 映像的 Python 由 Debian 版本決定，不跟這裡，登記在守衛的 `DISTROLESS_PYTHON_FLOORS`，裡面的程式要相容那一版，該 chart 的 `appVersion` 也等於它 | `test_toolchain_pin_parity.py` |
| Go | 各 module 的 `go.mod` | Dockerfile builder、devcontainer go feature。`gofmt` 用 PATH 上的，不保證同版 | `tests/ops/test_go_toolchain_parity.py` |
| Helm（Container SAST job 專用） | `check_iac_helm.py` 的 `HELM_VERSION`、`HELM_DIGEST` | `ci.yml` 該 job 的 `setup-helm` `version:` | `test_toolchain_pin_parity.py` |
| kubectl | devcontainer kubectl-helm-minikube feature 的 `version` | 與 kind node image 相差不超過一個 minor | `test_toolchain_pin_parity.py` |
| GitHub CLI（`gh`） | devcontainer github-cli feature 的 `version` | 無（runner 自帶） | `test_toolchain_pin_parity.py` |
| Docker（dev container） | 刻意用 `latest`，理由在 `devcontainer.json` | 無 | 豁免登記在 `_FLOATING_ALLOWED` |
| zizmor | `.pre-commit-config.yaml` 的 `rev` | 無，CI 呼叫同一個 hook | `tests/shared/test_zizmor_pin.py` |
| ShellCheck | `.pre-commit-config.yaml` 的 `rev` | 重新確認該 hook 註解裡的三道 fail-closed 檢查 | 靠人 |
| deadcode | `tests/ops/test_exporter_deadcode_ratchet.py` 與 `test_tenant_api_deadcode_ratchet.py` 的 `DEADCODE`（兩處同版） | 結果可能改變，重新對帳兩份 `*_deadcode_allowlist.txt` | 兩支測試本身 |
| vulture | `requirements/ci.in` | 重新對帳 `tests/ops/datools_deadcode_allowlist.txt`、`repo_deadcode_allowlist.txt` | `tests/ops/test_datools_deadcode_ratchet.py` |
| amtool | 跟著部署的 Alertmanager 映像，沒有自己的版號。da-tools 映像裡的那支暫時用修好漏洞的 Go 重編同一版（`components/da-tools/app/rebuilt/`） | 新版的 amtool 掃得過就停止重編，做法在該目錄 `build.sh` 檔頭 | `tests/ops/test_da_tools_amtool_pin_parity.py` |
| ESLint、`@typescript-eslint/parser` | `tests/e2e/package-lock.json` | `tools/portal/package-lock.json`，兩份一起升 | `test_toolchain_pin_parity.py` |
| Tailwind、`postcss`、`autoprefixer` | `tools/portal/package.json`（確切版號）與 lockfile | 重跑 `tools/portal/tests/tailwind-build.test.ts` 與 `make portal-build` | `test_toolchain_pin_parity.py` |
| knip | `tools/portal/package.json`（確切版號）與 lockfile | 重跑 `tools/portal/scripts/dead-code-check.mjs`；與 `dead-code-allowlist.json` 不符的逐條查證 | `test_toolchain_pin_parity.py` |
| mermaid（文件站） | `docs/overrides/main.html` 的 `<script>`：版號與 `integrity` | 從 npm tarball 取 `dist/mermaid.min.js` 重算 sha384，同一個 commit 改兩者。緊接著的 `mermaid-fallback-stub` 不要刪：載入失敗時靠它擋住 Material 改從 unpkg 載入未驗證的版本 | `tests/shared/test_docs_third_party_scripts.py`、`check_docs_site_loads.py` |
| GitHub Actions | 沒有單一檔；同一個 action 在所有 workflow 用同一個 ref | 無，Renovate 一次改完 | `test_toolchain_pin_parity.py` |
| Python 套件 | `requirements/ci.in`（直接依賴）→ `ci-constraints.txt`（鎖檔，用 `make ci-lock` 編，不手改） | 見下方〈Python 套件〉 | `test_toolchain_pin_parity.py`、`check_devcontainer_dep_parity.py`、`ci-lock-check` |
| 核對 rule pack 用的 exporter 與資料庫 | `rule-packs/threshold-registry.yaml` 的 `exporters:`、`jars:` | 看 CI 的 `Exporter Capture — run`，指標名稱變了就改規則；改 `jars:` 後跑 `make exporter-capture-jars` 並 commit | `tests/ops/test_exporter_capture_runtime_wiring.py` |
| CI 從 Docker Hub 拉的映像 | `scripts/ops/ci_image_mirror.py refs` 由各釘版檔推導 | 無。`Image Mirror` job 會複製到 GHCR，用到的 job 要 `needs:` 它；fork PR 仍直接拉 Docker Hub | `tests/ops/test_ci_image_mirror.py` |

沒寫路徑的守衛：`test_toolchain_pin_parity.py` 在 `tests/shared/`，`check_*.py` 在 `scripts/tools/lint/`。

### Python 套件

- 安裝清單只有兩份，只寫名稱：`requirements/sets/test.txt` 與 `docs.txt`。CI、dev container、session-start 都用 `-r` 安裝。
- 看不到 `requirements/` 的 build context（da-tools、try-local generator）與 `.pre-commit-config.yaml` 的 `additional_dependencies`，以 `==` 寫同一版。
- 升遞移依賴：`make ci-lock UPGRADE=<套件>`。
- ⚠️ 手改鎖檔裡的遞移依賴，若仍符合 `ci.in`，沒有檢查看得到。要固定它就寫進 `ci.in` 並註明原因。

## Go 建置旗標

`go build` 一律經 [`scripts/ops/go_build.sh`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/scripts/ops/go_build.sh)，每個旗標的理由寫在腳本頂部。守衛 `tests/ops/test_go_build_ssot.py` 查建出的 binary，也掃直接執行的 `go build`；執行期才組出來的指令、以及漏掉 `-buildvcs=false` 的建置，它抓不到。

## 已知未統一

- **Container SAST job 的 Helm 是 3.x，其餘是 4.x**：它要與 `check_iac_helm.py` 的 Docker fallback 映像同版，要升就連 digest 一起改。
- **`@mermaid-js/mermaid-cli`、`puppeteer`（`docs-ci.yaml`）沒有釘版**：每次抓最新，已登記在 `lint-exemptions.toml`。所以 CI 驗圖用的 mermaid 可能與文件站不同 major。
- ⛔ **`gopkg.in/yaml.v3` 的安全修補沒有機器守**：它是 vendored 原碼，`go.mod` 以 `replace` 指過去，映像掃描與 govulncheck 都看不到。要人工查 OSV、手動 backport，方法見 [`third_party/README.md`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/threshold-exporter/app/third_party/README.md)。
