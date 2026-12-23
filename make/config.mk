# ============================================================
# make/config.mk — conf.d 組裝、CRD Assembler、Sharded GitOps 與配置驗證
# ============================================================
# 由根 Makefile 依序 include（順序的理由見那裡）。⛔ 不要在這裡加會重建
# 任何 makefile 的規則（tests/ops/test_lib_makefile.py 的 unsafe_rules）。

# ⛔ This default is the repo's DEVELOPMENT SAMPLE tree (`db-a` / `db-b` are
# reference templates that ship in neither the chart nor the image). A
# customer must override it — `make configmap-assemble CONFDIR=...` — and
# scripts/ops/configmap_assemble.sh HARD-REFUSES this default unless
# `ALLOW_SAMPLE_CONFDIR=1` says the samples really are the intent (#1797).
CONFDIR := components/threshold-exporter/config/conf.d
# ⛔ Exported so the recipe can read it as a SHELL variable (`"$$CONFDIR"`)
# instead of having make paste its VALUE into the command text. A pasted
# value is text the shell then parses: `CONFDIR='/srv/`id`/conf.d'` ran the
# command substitution. A command-line `CONFDIR=...` is exported by make
# anyway; this line is what covers the default above.
export CONFDIR
# One value for both sharded targets: the dry run has to be able to ask
# about the same directory the real run writes into, or its green means
# something narrower than the operator reads it as (#1794).
SHARDED_OUTDIR := .build/config-dir
# assembler-render's own directory (#1832): it writes tenant files of the
# same shape as a sharded assembly, so sharing SHARDED_OUTDIR made one
# target's output read as the other's leftovers (sharded-assemble refuses
# a tenant id that is already there). Never the same value as SHARDED_OUTDIR
# (tests/ops/test_assemble_config_dir.py::TestAssemblerRenderHasItsOwnDirectory).
ASSEMBLER_OUTDIR := .build/assembler-config-dir
# The CR assembler-render renders when none is given (#4960): the repo's
# example, so a bare `make assembler-render` renders something real instead
# of handing --render-cr an empty string. The help line names the same path
# (tests/ops/test_assemble_config_dir.py::TestAssemblerRenderDefaultCr).
CR ?= k8s/crd/examples/example-thresholdconfig.yaml
# Where configmap-assemble writes its three files. Exported
# for the same reason as CONFDIR: the recipe reads it as a shell variable.
CONFIGMAP_OUTDIR := .build/threshold-config
export CONFIGMAP_OUTDIR

.PHONY: configmap-assemble
configmap-assemble: ## 從 conf.d/ 產生 ADR-207 的不可變 ConfigMap 切片、helm values 片段與自訂告警規則（.build/threshold-config/configmaps.yaml、values.yaml、custom-alert-rules.yaml；使用: make configmap-assemble CONFDIR=/path/to/your/conf.d；產生器是 da-guard confd-split，DA_GUARD_BINARY 未設且 PATH 上沒有時從本 checkout 建；輸出目錄可用 CONFIGMAP_OUTDIR= 改）
	@# ⛔ Selection, refusals and quoting live in da-guard confd-split; the
	@# shell never touches a file name here, and make pastes no value into
	@# this command (CONFDIR is read as the exported shell variable). The
	@# wrapper script adds the sample-tree refusal (#1797) and is its own
	@# line so it can fail the target. This recipe needs NO make expansion
	@# at all, including in these comments -- make expands a recipe comment
	@# before `#` ever reaches the shell, so a function call written here
	@# would RUN. `TestTheRecipeIsInertToMakeAndToTheShell` holds both halves.
	@bash scripts/ops/configmap_assemble.sh "$$CONFDIR" "$$CONFIGMAP_OUTDIR"

.PHONY: assembler-render
assembler-render: $(DA_GUARD_PREREQ) $(DA_CRDECODE_PREREQ) ## CRD Assembler: 離線渲染 CR → YAML (使用: make assembler-render [CR=<CR 檔>]；預設 CR=k8s/crd/examples/example-thresholdconfig.yaml)
	@mkdir -p $(ASSEMBLER_OUTDIR)
	@# #2476: --render-cr 以 da-crdecode（Kubernetes client 的 YAML→JSON）解碼 CR；
	@# ADR-203 §2（#2906）：寫入前以 da-guard parse-tree 確認渲染結果。兩支都照
	@# DA_*_BINARY 慣例：已設就用、不建（prerequisite 掛在上面的規則行）。
	@$(DA_CRDECODE_ENV) $(DA_GUARD_ENV) \
		python3 ./scripts/tools/ops/da_assembler.py \
		--render-cr $(CR) --config-dir $(ASSEMBLER_OUTDIR)
	@echo "✓ rendered to $(ASSEMBLER_OUTDIR)/"

.PHONY: assembler-install-crd
assembler-install-crd: ## CRD Assembler: 安裝 ThresholdConfig CRD（不含 RBAC：da-assembler --once 用執行者的 kubeconfig 身分）
	@kubectl apply -f k8s/crd/thresholdconfig-crd.yaml
	@echo "✓ CRD installed"

# Sharded GitOps（#2906）：assemble_config_dir 的 tenant_uniqueness 經 validate-config
# 讀 conf.d、來源與輸出都經 da-guard parse-tree 讀（#3206），兩者都要 da-guard。
.PHONY: sharded-assemble
sharded-assemble: $(DA_GUARD_PREREQ) ## Sharded GitOps: 合併多個 conf.d/ 來源 (使用: make sharded-assemble SOURCES=team-a/conf.d,team-b/conf.d；需要 da-guard：DA_GUARD_BINARY，未設就建 .build/da-guard)
	@mkdir -p .build
	@$(DA_GUARD_ENV) python3 ./scripts/tools/ops/assemble_config_dir.py \
		--sources $(SOURCES) --output $(SHARDED_OUTDIR) \
		--manifest .build/assembly-manifest.json
	@echo "✓ manifest: .build/assembly-manifest.json"

.PHONY: sharded-check
sharded-check: $(DA_GUARD_PREREQ) ## Sharded GitOps: 衝突偵測（dry-run；需要 da-guard：DA_GUARD_BINARY，未設就建 .build/da-guard）
	@$(DA_GUARD_ENV) python3 ./scripts/tools/ops/assemble_config_dir.py \
		--sources $(SOURCES) --output $(SHARDED_OUTDIR) --check

.PHONY: validate-routes
validate-routes: $(DA_GUARD_PREREQ) $(DA_CRDECODE_PREREQ) ## 驗證 Alertmanager route config (CI lint 用；--strict 同 CI，domain-policy 違規 blocking；經 da-guard parse-tree 讀 conf.d：DA_GUARD_BINARY，未設就建 .build/da-guard；組出的 ConfigMap 經 da-crdecode 讀回：DA_CRDECODE_BINARY，未設就建 .build/da-crdecode)
	@$(DA_GUARD_ENV) $(DA_CRDECODE_ENV) python3 ./scripts/tools/ops/generate_alertmanager_routes.py \
		--config-dir components/threshold-exporter/config/conf.d/ --validate --strict

.PHONY: validate-config
validate-config: $(DA_GUARD_PREREQ) $(DA_CRDECODE_PREREQ) ## 一站式配置驗證（各檢查列見 docs/cli-reference.md 的 validate-config；需要 da-guard：DA_GUARD_BINARY，未設就建 .build/da-guard；routes 列經 da-crdecode：DA_CRDECODE_BINARY，未設就建 .build/da-crdecode）
	@$(DA_GUARD_ENV) $(DA_CRDECODE_ENV) python3 ./scripts/tools/ops/validate_config.py \
		--config-dir components/threshold-exporter/config/conf.d/ \
		--rule-packs rule-packs/ \
		--version-check

.PHONY: onboard-analyze
onboard-analyze: $(DA_READ_PREREQ) ## Analyze existing AM/Prometheus configs for onboarding（Alertmanager 設定與 prometheus.yml 經 da-crdecode／da-read 讀：DA_CRDECODE_BINARY／DA_READ_BINARY，未設就建到 .build/）
	@$(DA_READ_ENV) python3 scripts/tools/ops/onboard_platform.py $(ARGS)
