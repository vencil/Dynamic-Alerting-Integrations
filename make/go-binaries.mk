# ============================================================
# make/go-binaries.mk — Go binary 的 <name>-build 目標，與 DA_*_PREREQ／DA_*_ENV
# ============================================================
# 由根 Makefile 依序 include（順序的理由見那裡）。⛔ 不要在這裡加會重建
# 任何 makefile 的規則（tests/ops/test_lib_makefile.py 的 unsafe_rules）。
#
# ⛔ 這個檔第一個被 include：DA_*_PREREQ 是 `:=`，規則行的 prerequisite 在
# make 讀到那一行時就展開，用到它的規則（make/bench.mk、make/config.mk 等）
# 必須在這之後讀到。以前這幾個變數定義在 Makefile 中段，定義之前的目標得在
# 後面另起一行補掛 prerequisite；現在一律寫在自己的規則行上。

# da-guard（#2115）：validate-config 的 profiles 列經 da-guard 讀 exporter 的答案，
# 沒有它該列 FAIL、結束碼 2；policy_dsl 列只在有 policy 規則時才讀租戶，那時才同樣
# FAIL。repo 內從本 checkout 的 Go 原始碼建（與 tests/conftest.py 的
# da_guard_binary 同一支 $(GO_BUILD)），輸出在 gitignore 的 .build/。每次都重建：
# go 的 build cache 讓沒改動時只花一秒左右，而「沿用上次建的」會在 Go 原始碼改過
# 之後悄悄驗舊的語意。
# #3425：repo 內每一次 `go build` 都經 scripts/ops/go_build.sh——建置旗標
# （CGO_ENABLED=0、-trimpath、-ldflags "-s -w"）只寫在那裡，映像、release、CI、測試與
# 這裡建出的 binary 同形；每個旗標為何存在見該腳本頂部（⛔ CGO_ENABLED=0 不是風格：
# cgo 版的 pthread stack 計入 RLIMIT_DATA，產生器的判定會量到 thread 數，#3174）。
# 守衛：tests/ops/test_go_build_ssot.py。
GO_BUILD := sh $(CURDIR)/scripts/ops/go_build.sh

# 每支 Go binary 的 `<name>-build` 目標（建到 .build/<name>，變數 <NAME>_BUILD）由同一個
# 樣板產生（#5021 PR-4）：da-tools 映像內建的那幾支讀 THE list
# components/da-tools/app/go-binaries.txt（經 da_tools_go_binaries.sh --rows，一個讀取端），
# 不在映像裡的 tenant-api 另寫一列。以前四個 recipe 逐字重複、各自抄一份 module／package，
# 清單加一支 binary 時這裡不會跟著有。守衛：tests/ops/test_go_build_ssot.py。
# $(1)=name $(2)=module 目錄 $(3)=package $(4)=變數前綴（DA_GUARD…） $(5)=哪個映像內建它
define GO_BINARY_BUILD_RULE
$(4)_BUILD := $$(CURDIR)/.build/$(1)
GO_BINARY_BUILD_TARGETS += $(1)-build
GO_BINARY_IMAGE_$(1)-build := $(5)
.PHONY: $(1)-build
$(1)-build:
	@command -v go >/dev/null 2>&1 || { \
		echo "ERROR: go is not on PATH, so $(1) cannot be built from this checkout." >&2; \
		echo "       Install Go (version: $(2)/go.mod)$(if $(filter promtool,$(1)),., or set" >&2; \
		echo "       $(4)_BINARY to a $(1) binary (the $(5) image ships one).)" >&2; \
		exit 2; }
	@mkdir -p "$$(dir $$($(4)_BUILD))"
	@$$(GO_BUILD) $(2) $(3) "$$($(4)_BUILD)"
endef
# name|module|package|NAME，一列一個 token。讀不到清單（da_tools_go_binaries.sh exit 2，
# 例如 PATH 上沒有 awk）時印警告、不定義這些目標：只需要已設 DA_*_BINARY 的目標照常
# 能跑（tests/ops/test_configmap_assemble_make.py 在只有 make／sh 的 PATH 下跑），
# 真的要建時 make 會在這行警告之後報「No rule to make target」。
GO_BINARY_ROWS := $(shell rows="$$(sh scripts/ops/da_tools_go_binaries.sh --rows)" && \
	printf '%s\n' "$$rows" | awk '{v = toupper($$1); gsub("-", "_", v); print $$1 "|" $$2 "|" $$3 "|" v}')
# 看輸出是否為空，不看 .SHELLSTATUS：macOS 內建的 make 3.81 沒有這個變數（4.2 才有）。
ifeq ($(strip $(GO_BINARY_ROWS)),)
$(warning scripts/ops/da_tools_go_binaries.sh --rows failed; no <name>-build target from components/da-tools/app/go-binaries.txt is defined)
GO_BINARY_ROWS :=
endif
_go_row = $(word $(2),$(subst |, ,$(1)))
$(foreach row,$(GO_BINARY_ROWS),$(eval $(call GO_BINARY_BUILD_RULE,$(call _go_row,$(row),1),$(call _go_row,$(row),2),$(call _go_row,$(row),3),$(call _go_row,$(row),4),da-tools)))
# tenant-api（ADR-203 §12）：check_admin_config_schema 經 `tenant-api config check`
# 以 server 的解析函式判 `_rbac.yaml`／`_tenant_orgs.yaml`。
$(eval $(call GO_BINARY_BUILD_RULE,tenant-api,components/tenant-api,./cmd/server,TENANT_API,tenant-api))

# 用哪支 da-guard 只有兩種來源：$DA_GUARD_BINARY 已設（非空白）就用它、不建；
# 否則經 prerequisite 建 .build/da-guard 並用它（沒有 go 時 da-guard-build 印
# ERROR、非零退出）。用 prerequisite 而不是在 recipe 裡呼叫 $(MAKE)，`make -n`
# 才只印指令、不真的建。
# 需要 da-guard 的目標（validate-config；#2115 0-B／B4 起 platform-data 與
# lint-docs 也是：platform-data.json 內嵌的租戶元資料讀 da-guard served-values）
# 一律掛 $(DA_GUARD_PREREQ)、在指令前加 $(DA_GUARD_ENV)。
DA_GUARD_PREREQ := $(if $(strip $(DA_GUARD_BINARY)),,da-guard-build)
DA_GUARD_ENV = DA_GUARD_BINARY="$(if $(strip $(DA_GUARD_BINARY)),$$DA_GUARD_BINARY,$(DA_GUARD_BUILD))"

# da-read／da-crdecode（#3206，ADR-203 §12）：onboard-analyze 讀 Alertmanager 設定，
# 外層 ConfigMap 交給 da-crdecode（kubectl 的讀法）、設定本身交給 `da-read
# alertmanager`（Alertmanager 自己的載入函式），Phase 3 的 prometheus.yml 與
# check_scrape_reachability 讀的 Prometheus ConfigMap 內層交給 `da-read prometheus`
# （Prometheus 自己的 config.Load）；check_admin_config_schema 也以
# da-crdecode 讀 Helm values；讀 Prometheus 規則檔的目標（version-check、
# lint-docs、platform-data、rulepack-configmaps、custom-alerts-compile 與
# 規則表產生器）以 `da-read prometheus-rules` 讀規則檔、da-crdecode 讀外層
# ConfigMap。與 da-guard 同一套：環境變數
# 已設就用它、不建；否則從本 checkout 建到 .build/。da-read 是獨立的 Go module
# （components/da-read），不在 exporter module 裡。
# #3206 12d-3：只要 da-crdecode 的目標（讀 Kubernetes manifest／Helm values 的 lint、
# 產生器讀回自己組出的 ConfigMap）掛 $(DA_CRDECODE_PREREQ)、在指令前加 $(DA_CRDECODE_ENV)。
DA_CRDECODE_PREREQ := $(if $(strip $(DA_CRDECODE_BINARY)),,da-crdecode-build)
DA_CRDECODE_ENV = DA_CRDECODE_BINARY="$(if $(strip $(DA_CRDECODE_BINARY)),$$DA_CRDECODE_BINARY,$(DA_CRDECODE_BUILD))"
DA_READ_PREREQ := $(if $(strip $(DA_READ_BINARY)),,da-read-build) $(DA_CRDECODE_PREREQ)
DA_READ_ENV = DA_READ_BINARY="$(if $(strip $(DA_READ_BINARY)),$$DA_READ_BINARY,$(DA_READ_BUILD))" \
	DA_CRDECODE_BINARY="$(if $(strip $(DA_CRDECODE_BINARY)),$$DA_CRDECODE_BINARY,$(DA_CRDECODE_BUILD))"
