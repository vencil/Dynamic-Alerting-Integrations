---
title: "工具鏈版本對照 — 本地 / CI 同版的 SSOT 與守衛"
tags: [internal, ci, dx, toolchain]
audience: [contributors, maintainers, ai-agent]
version: v2.9.0
lang: zh
---

# 工具鏈版本對照（本地 ↔ CI）

> 目的：本地（dev container、`make`、pre-commit）與 GitHub Actions 跑**同一套工具版本**，查案時「本地綠、CI 紅」不會是版本差造成的。[#1337](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1337)。
>
> ⛔ 本頁**刻意不寫版本號**——版本號只存在於下表「SSOT」欄那個檔案裡，寫在這裡就是第二份、必然先腐爛。要看現值，打開 SSOT 那一格；要知道升版時要一起改哪裡，看「消費端」與「守衛」兩欄。守衛會在任何一處沒跟上時轉紅。

## 升版的通則

1. 改 SSOT，再改同一列的每一個消費端——**同一個 PR**。
2. 有 checksum 的一起換（上游的 `sha256sums.txt` / `checksums.txt`；下載覆核一次再寫進去）。
3. 跑該列的守衛；守衛沒寫到的列，按「消費端」欄逐一 grep 確認。
4. 跨 major 的升級另開 PR，並在 PR 內附上游 release notes 的破壞性變更評估。

## 誰負責升：Renovate 還是手動

Renovate（repo 根目錄 `renovate.json`，由 `.github/workflows/renovate.yaml` 每週跑一次）只開 `custom.regex` 與三個內建 manager：`github-actions`、`dockerfile`、`devcontainer`（[#1354](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1354)）。每個 manager 各自一支 grouped PR；major 一律要在 Dependency Dashboard 打勾才開。

**git-only chart 跟著升版號**（[#3849](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3849)）：Renovate 在沒有發布線推送的 chart（git-only）底下改到任何檔案時（`values.yaml` 的映像 pin，或 chart 內附的 Dockerfile `FROM`），同一支 PR 會把那個 chart 的 `Chart.yaml` `version` 升一個 patch（`renovate.json` 每個 chart 一條 `bumpVersions` 規則，只以路徑限定、不限 manager），否則 chart-version-bump（#1269）會擋下那支 PR。⚠️ 兩支 PR 從同一個 base 升同一個 chart 會升到同一個版號：規則設了 `rebaseWhen: behind-base-branch`，下一輪 Renovate 會 rebase 再升一次；在那之前先合第二支（它的 CI 是 main 動之前跑的），main 上的 chart-version-bump 會在合併後轉紅。`bumpVersions` 在 Renovate 是 experimental，行為若變，同一個守衛會把 Renovate PR 擋紅。規則逐一列出、不用 `{{packageFileDir}}`：後者在 grouped PR 裡會漏掉 chart。哪些 chart 該有規則不在這裡列：`tests/ops/test_renovate_config.py` 以「`helm/*/Chart.yaml` 減去發布線推送的 chart」推導，多一條少一條都紅。Renovate 只升 `version`，不寫 `Chart.yaml` 的版本歷程註解。

**判準**：一個 pin 的「另一側」若也是同一個 Renovate manager 會改到的 dep，交給 Renovate（同一支 grouped PR 一起動，守衛保持綠）；另一側**不是** Renovate dep，Renovate 只會升一半、守衛必紅，就在 `renovate.json` 明確 `enabled: false`，改由人按本頁對照表升。`tests/ops/test_renovate_config.py` 以案例逐一斷言下列歸屬。

| 交給 Renovate | 刻意保留手動（`renovate.json` 內 disabled） | 為什麼手動 |
|---|---|---|
| 每個 `uses:` 的 action 版本（同一 action 全部出現處同一支 PR） | `runs-on:`（github-runner）與 devcontainer base `image` | 兩者互綁（本表 Runner OS 列），分屬不同 manager、無法同 PR |
| | action `with:` 裡的工具版本（`node-version`、`go-version`、setup-helm `version`、trivy-action `version`、cosign `cosign-release`…；Python 不在此列，setup-python 一律讀 `python-version-file`） | 另一側是 devcontainer feature、Makefile、`install-*.sh` 或 lint wrapper 的 digest pin，都不是 Renovate dep |
| Dockerfile 的 `FROM` base image（`alpine`、`nginx` 等）；Python 直譯器（`.python-version`［pyenv manager］、Dockerfile 的 `FROM python:`、devcontainer python feature 三者同一支 `Python interpreter` PR，minor 需 Dashboard 打勾；`tests/**` 與 `**/examples/**` 下的 python 映像不在 Renovate 範圍，那支 PR 會被守衛擋紅到手動補齊為止） | `golang:*` builder | Go 的 SSOT 是 `go.mod`（本表 Go 列）；`test_go_toolchain_parity.py` 綁住 |
| | da-tools Dockerfile 的 `COPY --from=prom/alertmanager` | 已由 `custom.regex` 與部署的 Alertmanager 同 PR 升（#2294），不能有第二個 owner |
| forge-e2e 的 GitLab CE（`scripts/ops/forge_e2e_run.sh` 的 `GITLAB_CE_IMAGE` 預設值，tag＋digest；`custom.regex`，自己一支 group，major → Dashboard；[#2442](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2442)） | | |
| devcontainer feature 參照本身（`features/<name>:<major>`，皆為 major → Dashboard） | node / go feature 的 `version` | 與 CI `setup-*` 或 `go.mod` 互綁 |
| — | `sigstore/cosign-installer`、`anchore/sbom-action` | 仍會出現在 Dashboard，但每次都要打勾才開 PR（release.yaml：「bump deliberately」） |
| — | `tests/**`、`test/**` 下的一切（`ignorePaths`） | bench Dockerfile 與 federation-e2e compose 由各自的綁定測試守，不交給 Renovate |

⚠️ **`dockerfile`、`devcontainer`、`pyenv` 不做 digest pin**：全域 `pinDigests: true` 是給 #902 映像用的，對它們以 packageRule 關掉——否則第一次執行就會開一支替每個 `FROM` 與 devcontainer feature 加 `@sha256` 的 pin PR。要不要 pin 是另一個決定，不是開 manager 的副作用。

⛔ **每個 action 一律 pin 到 commit SHA，`actions/*`、`github/*` 也一樣**（owner 拍板：第三方 D4-A；第一方 [#4327](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4327)，2026-12-06）。寫成 `owner/repo@<40 位 SHA> # vX.Y.Z`，`renovate.json` 對整個 github-actions manager 打開 `pinDigests`，由 Renovate 同時更新 SHA 與版本註解。理由：tag 可以被上游改指（tj-actions/changed-files，2025），而 workflow 跑在拿得到 `packages: write`／`id-token: write`（release.yaml）、`RENOVATE_TOKEN` 或 Docker Hub 帳密的 job 裡。機械守衛有兩道：zizmor 的 `unpinned-uses`（預設政策＝全部 hash-pin；`tests/shared/test_zizmor_pin.py` 不准關掉它），以及 `tests/ops/test_renovate_config.py` 的 `test_every_action_is_sha_pinned_and_renovate_keeps_it_so`（每處 `uses:` 都是 SHA＋三段式版號註解，且 Renovate 會維持釘版）。新增 action 時直接寫成 SHA＋註解，沒有清單要加。

## 對照表

| 工具 | SSOT | 消費端（升版時一起改） | 守衛 |
|---|---|---|---|
| Runner OS | 各 workflow job 的 `runs-on`（全部同值） | `.devcontainer/devcontainer.json` 的 base `image` tag | `tests/shared/test_toolchain_pin_parity.py`（runner） |
| Node.js | `.devcontainer/devcontainer.json` node feature `version`（major） | 每個 `actions/setup-node` 的 `node-version`（ci.yml portal、smoke 與 lint、playwright.yml ×1、visual-baseline.yaml、mkdocs-deploy.yaml（#3738）、docs-ci.yaml ×2：含 drift-checks，#3611）；`.claude/hooks/session-start.sh` 的 `NODE_VERSION`（確切版號＋`NODE_SHA256`，只為驗證下載；major 須等於 devcontainer，解壓到 `/opt/node-v<ver>`，node／npm／npx 連到排在基底映像 `/opt/node22/bin` 之前的 `$HOME/.local/bin`，#3611）；`components/da-portal/Dockerfile` 的 `FROM node:<major>-alpine…@sha256:…`（`portal-build` stage，#3738；digest 由 Renovate 刷新，major 不歸 Renovate）；Makefile `test-e2e` 說明 | 同上（node；Dockerfile 那處是 `test_every_node_image_is_the_dev_container_major`） |
| Python | `.python-version`（精確到 patch，例如 `3.14.10`） | 每個 `actions/setup-python` 以 `python-version-file: .python-version` 直接讀它，不得另寫 `python-version`；需要字面值的消費端必須同值：devcontainer python feature `version`、每個 Dockerfile 的 `FROM python:<版本>-…`、YAML 裡的 `image: python:<版本>-…`（compose 測試替身、文件範例）。CI job／artifact／cache 名稱**不帶版本**（required check 是 `Python Tests`）。`requirements/ci-constraints.txt` 的版本是對這個 Python 解的 | `test_toolchain_pin_parity.py`（python：setup-python 讀檔、devcontainer、映像 tag） |
| Go | 各 module 的 `go.mod` | Dockerfile builder、devcontainer go feature、CI `setup-go`（`go-version-file`）皆從它對齊；pre-commit `go-fmt` hook 用 PATH 上的 `gofmt`，不另釘版：在 devcontainer 內即 go feature 那一版；在主機上是主機裝的任意版本（PATH 上沒有 `gofmt` 時改用 `go env GOROOT` 底下那支），不保證與 go.mod 同版 | 另一支 PR 補守衛 |
| golangci-lint | `.github/workflows/validate.yaml` `GOLANGCI_VERSION` | devcontainer go feature `golangciLintVersion`（⛔ 不帶 `v`）；`.claude/hooks/session-start.sh` 的 `GOLANGCI_LINT_VERSION` + `GOLANGCI_LINT_SHA256`（remote session 自己裝，[#2955](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2955)） | `tests/ops/test_go_lint_module_coverage.py`（CI ↔ devcontainer）、`test_toolchain_pin_parity.py`（session-start ↔ devcontainer） |
| deadcode（golang.org/x/tools） | `tests/ops/test_exporter_deadcode_ratchet.py` 的 `DEADCODE` | 無；升版後報出的集合可能改變，同一個 PR 重新對帳 `tests/ops/exporter_deadcode_allowlist.txt` | 該測試本身 |
| vulture | `requirements/ci-constraints.txt` 的 `vulture==` | ci.yml Python Tests 的 `pip install … vulture -c`（`VIBE_REQUIRE_VULTURE=1`）、devcontainer `postCreateCommand`、`.claude/hooks/session-start.sh`；升版後報出的集合可能改變，同一個 PR 重新對帳 `tests/ops/datools_deadcode_allowlist.txt` | `tests/ops/test_datools_deadcode_ratchet.py`（裝的版本不等於釘版即紅） |
| Trivy | `Makefile` `TRIVY_VERSION` | 每個 `aquasecurity/trivy-action` 步驟的 `version:`（component-docker-build.yaml、nightly-image-scan.yaml）；`.devcontainer/install-trivy.sh`（`TRIVY_VERSION` + `TRIVY_SHA256`；release.yaml 用它安裝，`release_publish.py image` 拒絕其他版本，#3898） | `test_toolchain_pin_parity.py`（trivy） |
| Helm（全 repo） | devcontainer kubectl-helm-minikube feature `helm` | 每個 `azure/setup-helm` 的 `version:`（ci.yml Python Tests／Coverage／federation-e2e、release.yaml ×4）；`.claude/hooks/session-start.sh` 的 `HELM_VERSION` + `HELM_SHA256`（[#2955](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2955)） | `test_toolchain_pin_parity.py`（helm；session-start） |
| Helm（Container SAST job） | `scripts/tools/lint/check_iac_helm.py` `HELM_VERSION`（+ `HELM_DIGEST`） | ci.yml Container SAST job 的 `setup-helm` `version:` | 同上（「跑 `check_iac_helm.py` 的 job」由守衛自動辨識） |
| kubectl | devcontainer kubectl-helm-minikube feature `version`（⛔ 這個 feature 沒有 `kubectl` 選項） | 無 CI 消費端；與下一列 kind node image 相差不超過一個 minor（Kubernetes 版本偏差政策） | `test_toolchain_pin_parity.py`（kubectl、不得浮動；與 node image 的 minor 差距） |
| kind node image（＝本地叢集的 Kubernetes 版本） | `scripts/ops/kind-node-image.env` 的 `KIND_NODE_IMAGE`（`kindest/node:vX.Y.Z@sha256:…`；[#1018](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1018)） | 每個 `kind create cluster` 以 `--image "${KIND_NODE_IMAGE}"` 帶入（`scripts/setup.sh`、`test/rulepack-e2e/run.sh`）；沒帶的話叢集版本會跟著 kind binary 的預設值悄悄變 | `test_toolchain_pin_parity.py`（digest 釘版；掃 `.sh`／`.bash`／Makefile／`.mk`／workflow／`.py`／`.ps1` 裡的 `kind create cluster`（含續行與 argv 寫法）與 `helm/kind-action`；Markdown 不在範圍） |
| kind | devcontainer `postCreateCommand` 的下載 URL 版本 + sha256 | `scripts/setup.sh` 等本地叢集流程；kind 版本決定 `scripts/ops/kind-node-image.env` 能選哪些 node image（見該版 kind 的 release notes），kubectl 跟著那個 image 調 | `test_toolchain_pin_parity.py`（kind） |
| Docker（dev container） | —（刻意 `latest`，理由見 devcontainer.json） | CI 端由 runner image 決定，兩邊都不釘 | 豁免登記在測試的 `_FLOATING_ALLOWED` |
| actionlint | `.pre-commit-config.yaml` `rev` | ci.yml `ACTIONLINT_VERSION`（兩個 job） | `tests/shared/test_actionlint_pin_parity.py` |
| zizmor | `.pre-commit-config.yaml` zizmorcore/zizmor-pre-commit 的 `rev` | CI 以 `pre-commit run zizmor` 呼叫同一個 hook，自動同版；開哪些稽核由 `.github/zizmor.yml` 決定（[#3756](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3756)） | `tests/shared/test_zizmor_pin.py`（唯一釘版、CI 點名呼叫、hook 參數、設定檔不停用裁決開啟的三項） |
| ShellCheck | `.pre-commit-config.yaml` shellcheck-py `rev` | CI 以 `pre-commit run shellcheck` 呼叫同一個 hook，自動同版 | 升版需重量該 hook 註解中的 fail-closed 三道門 |
| hadolint | `scripts/tools/lint/check_iac_vibe_rules.py` `HADOLINT_VERSION` + `HADOLINT_SHA256`（`hadolint-Linux-x86_64` 的 checksum）（+ digest） | ci.yml `HADOLINT_VERSION` + `HADOLINT_SHA256` + cache key；`.claude/hooks/session-start.sh` 執行時直接讀 SSOT 那兩行、自己不寫值（remote session 自己裝，[#3627](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3627)） | `test_toolchain_pin_parity.py`（wrapper fallback；ci.yml checksum ↔ wrapper；session-start 只從 wrapper 讀） |
| kube-linter | `scripts/tools/lint/check_iac_helm.py` `KUBE_LINTER_VERSION` + `KUBE_LINTER_SHA256`（`kube-linter-linux.tar.gz` 的 checksum）（+ digest） | ci.yml `KL` + `KL_SHA256` + cache key；`.claude/hooks/session-start.sh` 執行時讀 SSOT（[#3611](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3611)） | `test_toolchain_pin_parity.py`（wrapper fallback；ci.yml checksum ↔ wrapper；session-start 只從 wrapper 讀） |
| pint | `scripts/tools/lint/check_pint.py` `PINT_VERSION` + `PINT_SHA256`（`pint-<ver>-linux-amd64.tar.gz` 的 checksum）（+ digest） | ci.yml pint 下載步驟（`PINT_SHA256`）+ cache key；`.claude/hooks/session-start.sh` 執行時讀 SSOT（#3611） | `tests/lint/test_check_pint.py`；`test_toolchain_pin_parity.py`（ci.yml checksum ↔ wrapper；session-start 只從 wrapper 讀） |
| promtool（rule-pack gate） | `.devcontainer/install-promtool.sh` | ci.yml、nightly-vm-replay.yaml；`.claude/hooks/session-start.sh` 執行時讀 `PROM_VERSION`／`PROM_SHA256`（#3611） | `tests/preview/test_promtool_pin_parity.py`；`test_toolchain_pin_parity.py`（session-start 只從 install-promtool.sh 讀） |
| VictoriaMetrics（vmalert-tool／vmalert／vmsingle） | `tests/rulepacks/vm_engine_version` 的 `VM_VERSION` + `VMUTILS_SHA256`（`vmutils-linux-amd64-v<ver>.tar.gz` 的 checksum）+ `VMSINGLE_SHA256`（`victoria-metrics-linux-amd64-v<ver>.tar.gz`，CI 的參考驗證用）+ `VMSINGLE_IMAGE_DIGEST`（nightly 用） | ci.yml Lint Rule Packs、nightly-vm-replay.yaml、vm-anchor-on-pin-change.yml 執行時讀這個檔、自己不寫值 | `tests/shared/test_vm_engine_pin.py`（沒有副本）；digest 是否為該版由 anchor 的 `test_engine_version_matches_pin` 驗（改這個檔的 PR 上跑） |
| promtool（docs-ci I-4） | docs-ci.yaml `PROMTOOL_VERSION` | 目前與 rule-pack gate 同版；major 須等於部署的 Prometheus image | `tests/ops/test_docs_ci_promtool_major.py`（只守 major） |
| amtool | 無自有 pin：docs-ci 與 da-tools image 都從 `k8s/03-monitoring/deployment-alertmanager.yaml` 的 alertmanager image 取出 | 與部署同一個 image（#2294） | `tests/ops/test_da_tools_amtool_pin_parity.py` |
| yq | docs-ci.yaml `YQ_VERSION` | 無其他消費端 | 無 |
| ESLint（＋`@typescript-eslint/parser`） | `tests/e2e/package-lock.json` 鎖定的版本（Playwright spec lint） | `tools/portal/package-lock.json`（portal 的 Tailwind 色票 ratchet `da/no-tailwind-palette`，[#4292](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4292)；`package.json` 以 `^` 寫同一版）。兩份 lockfile 一起升 | `test_toolchain_pin_parity.py`（兩份 lockfile 的 `eslint` 與 `@typescript-eslint/parser` 同版） |
| OPA（文件 rego 範例求值） | `tests/fixtures/opa/opa.env` 的 `OPA_VERSION` + `OPA_SHA256`（`opa_linux_amd64_static` 的 checksum；[#4110](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4110)） | ci.yml Lint Documentation job 執行時讀這個檔下載並驗 checksum，自己不寫值；本地沒有消費端（Claude Code session 不允許執行 OPA） | `tests/ops/test_rego_examples.py`（求值前比對 `opa version` 與 `OPA_VERSION`） |
| Tailwind（portal 唯一的 Tailwind；建置時產生 `docs/assets/dist/tailwind.css`） | `tools/portal/package.json` 的 `tailwindcss`，以及同一條管線的 `postcss`、`autoprefixer`（都寫確切版號、不帶 `^`）＋ `package-lock.json`（[#4398](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4398)） | `tools/portal/build.mjs` 經 `tailwind-build.mjs` 呼叫；每個跑 `npm run build` 的消費端（Pages、da-portal image、Smoke／visual baseline）都用 lockfile 這一版。⛔ 手動升、不在 Renovate 範圍（Renovate 不管 npm）：`tailwind.config.mjs` 的 `darkMode`（ADR-015）要在新版上重跑 `tools/portal/tests/tailwind-build.test.ts` 與 `make portal-build` | `test_toolchain_pin_parity.py`（三個套件在 `package.json` 都是確切版號且等於 lockfile；任何檔案不得再引用 Play CDN；loader 連到 `dist/tailwind.css`） |
| knip（portal 死碼棘輪，[#4783](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4783)） | `tools/portal/package.json` 的 `knip`（確切版號、不帶 `^`）＋ `package-lock.json` | `tools/portal/scripts/dead-code-check.mjs` 執行 lockfile 這一版（pre-commit `portal-dead-code`、CI Lint job、`make lint-portal`）。⛔ 手動升、不在 Renovate 範圍：新版的判定可能不同，升版時重跑該腳本，`dead-code-allowlist.json` 與結果不一致就逐條查證再改 | `test_toolchain_pin_parity.py`（`package.json` 是確切版號且等於 lockfile） |
| mermaid（文件站的瀏覽器端，[#4868](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4868) P2） | `docs/overrides/main.html` 的 `<script>`：URL 的確切版號＋`integrity` 雜湊（SRI，瀏覽器比對不符就不執行） | 無其他消費端；mkdocs.yml 的 `extra_javascript` 不得再列第三方網址（無法帶 `integrity`）。不歸 Renovate（沒有 manager 讀 HTML），手動升：從 npm tarball 取 `dist/mermaid.min.js` 重算 sha384，版號與雜湊同一個 commit 改。⚠️ 這個檔案沒通過 SRI 或載不到時，Material 會改從 unpkg 載它自己的 `mermaid@11`（只釘 major、沒有 SRI），所以釘版只在正常路徑上成立。主題另依 `theme.font` 從 Google Fonts 載字型，同樣不在守衛範圍內 | `tests/shared/test_docs_third_party_scripts.py`（`docs/` 原始檔與主題覆寫裡的每個外部 script／stylesheet 都要確切版號＋SRI＋`crossorigin`；主題本身的模板不掃） |
| Vector | ci.yml `VECTOR_VERSION` | `.devcontainer/install-vector.sh`、`helm/vector` image tag / appVersion | `tests/shared/test_vector_pin_parity.py` |
| GitHub Actions | 無單一 SSOT：同一個 action 在全部 workflow 必須同一個 ref | `.github/workflows/**`（Renovate 的 github-actions manager 以單一 grouped PR 一起升，見上節） | `test_toolchain_pin_parity.py`（single version）、`tests/ops/test_renovate_config.py`（grouping） |
| Python 套件 | `requirements/ci-constraints.txt` | 每個 `pip install … -c`、devcontainer `postCreateCommand`、`.claude/hooks/session-start.sh`；映像：recipe-preview（build context 是 repo 根）以 `-c` 安裝；da-tools 與 try-local generator 的 build context 是各自的目錄、看不到 `requirements/`（CI 與 `make docker-build-all` 不經 `build.sh` 直接 stub context），以 `==` 寫同一版；`.pre-commit-config.yaml` 裡以 `==` 釘版的 `additional_dependencies`（hook 的隔離環境自己裝，不經 `-c`） | `check_unpinned_deps`、`check_devcontainer_dep_parity.py`、`test_toolchain_pin_parity.py`（pre-commit hook 釘版；Dockerfile 的 `==` 釘版） |
| rule pack 核對用的 exporter 與對象資料庫（[#3833](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3833)） | `rule-packs/threshold-registry.yaml` 各 pack 的 `exporters:`（exporter 與 `server` 各自 `image`＋`tag`＋`digest`，schema 強制三者齊備）；JVM 這類以函式庫出指標的 pack 另有 `jars:`（Maven 座標＋sha256） | `scripts/ops/exporter_capture_runtime.sh` 執行時讀 registry、自己不寫值；rule pack 檔頭的生成區塊（`check_threshold_registry.py --regen`）；`tests/lint/fixtures/exporter_capture/` 是某一版的抓取結果，測試轉紅才需要重抓。⛔ 手動升、不交給 Renovate：exporter 換版會改它供應的指標名稱，升版 PR 要看 CI 的 `Exporter Capture (<pack>)` 結果並視需要改規則。改了 `jars:` 要跑 `make exporter-capture-jars` 並 commit `scripts/ops/exporter_capture/<pack>/jars/`：CI 不下載 jar（[#4508](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4508)） | `tests/ops/test_exporter_capture_runtime_wiring.py`（腳本拉取與啟動的就是 registry 那一筆的 `image:tag@digest` 與旗標；repo 內的 jar 與 `jars:` 雙向一致）；`tests/lint/test_check_exporter_capture.py`（schema 拒絕缺 digest 的條目） |

## Go 建置旗標

版本之外，`go build` 的旗標也只有一個來源：[`scripts/ops/go_build.sh`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/scripts/ops/go_build.sh)（`CGO_ENABLED=0`、`-trimpath`、`-ldflags "-s -w"`、`-buildvcs=false`；每個旗標為何存在寫在腳本頂部）。da-tools 映像的 `build.sh`、tenant-api、recipe-preview、threshold-exporter 與 e2e-bench receiver 的 Dockerfile（build context 都是 repo 根；後兩者以同目錄的 `Dockerfile.dockerignore` 把 context 收窄回自己的模組加上這支腳本）、`release.yaml` 的離線 binary、CI workflow、Makefile 的 `*-build` 目標、pytest fixture（經 `tests/_go_build.py`）與 Go 測試都經它建。守衛 `tests/ops/test_go_build_ssot.py` 分兩半。保證來自產物那半：量測試 session 建出的 binary，`go version -m` 要是 `CGO_ENABLED=0`、`-trimpath=true`，`go tool nm` 要讀不到符號表（`-trimpath` 建的 binary 不記 `-ldflags`，strip 只能這樣讀）；腳本拿掉這三項之一、或測試繞過腳本建出的 binary 少了其中之一，這半就紅；`-buildvcs=false` 不在這半的檢查範圍內，繞過腳本但三項都對的建置也抓不到。另一半結構化掃描追蹤檔裡直接執行的 `go build`，只認它 docstring 列出的形狀（命令位置的 `go`／名字含 go 的變數，接 `build` 或 `-C <dir> build`；Python 與 Go 的 argv 字面值），`eval`、執行期組出的 argv 等寫法掃不到。

## 已知未統一（刻意保留，附理由）


- **Container SAST job 的 Helm 仍是 3.x**，其餘 CI 與 dev container 是 4.x。它必須與 `check_iac_helm.py` 的 Docker fallback 同版，而那個 fallback 是 image + digest 釘住的；要升，得連同 `HELM_VERSION`／`HELM_DIGEST` 一起重新解析 digest。守衛已把這一對綁住，升的時候不會只動一半。
- **hadolint、kube-linter、pint、golangci-lint 落後上游**：每一個都有「CI 二進位 + wrapper 的 digest-pinned fallback image」兩處要一起動，升版需要重新解析 image digest，另開 PR。
- **`download-artifact@v4`、`docker/*`、`codeql-action@v3`、`configure-pages` / `deploy-pages` / `upload-pages-artifact`** 等各自已是單一版本，但上游已有更新的 major；跨 major 需逐一評估 release notes，不在「同 major 內統一」的範圍。
- **`gopkg.in/yaml.v3` 是 vendored 原碼，不會跟著上游升**（[#2681](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2681)）：threshold-exporter 與 tenant-api 的 `go.mod` 都以 `replace` 指向 `components/threshold-exporter/app/third_party/yaml.v3`（上游 `go.yaml.in/yaml/v3` v3.0.5 + 線性判重 patch）。Renovate 沒開 `gomod` manager，binary 的 buildinfo 記成 `(devel)`；⛔ **image 掃描確定看不到它**（#2681 盲審以有漏洞的版本實測：replace 後 trivy 0.74.0 與 govulncheck v1.8.0 都不報），repo 裡也沒有能接手的掃描入口，這是**沒有機器守住的風險**。人工檢查方式（OSV 查詢）寫在該目錄 README；上游的安全修補要人工判斷、手動 backport；來源、patch 與重新產生步驟見該目錄的 `third_party/README.md`，逐 byte 的守衛是 `tests/ops/test_vendored_yaml_v3.py`。
- **cosign／syft（release.yaml）**：安裝器 action 與二進位版本都刻意釘住（檔內註解：「bump deliberately」），簽章鏈不跟著一般升版走。
- **未 pin 的 npm 全域安裝**：docs-ci.yaml 的 `@mermaid-js/mermaid-cli` / `puppeteer` 每次抓最新版——`check_unpinned_deps` 的 `BASELINE_ALLOWLIST` 明列這筆為已知例外（#1158 follow-up）。⚠️ 因此 docs-ci 驗圖用的 mermaid 版本跟著 mermaid-cli 浮動，可能與文件站釘住的 mermaid（本表 mermaid 列）不同 major。commitlint.yaml 原本的 `@commitlint/*` 已隨 #4224 A6 移除（改跑 `pr_preflight.py`）。
