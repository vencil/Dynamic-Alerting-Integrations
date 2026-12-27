# ============================================================
# make/generate.mk — 產生器：fixture、文件表格、platform-data、Renovate／toolchain fixup
# ============================================================
# 由根 Makefile 依序 include（順序的理由見那裡）。⛔ 不要在這裡加會重建
# 任何 makefile 的規則（tests/ops/test_lib_makefile.py 的 unsafe_rules）。

.PHONY: generate-fixtures
generate-fixtures: $(DA_GUARD_PREREQ) ## 產生合成 Tenant Fixture 供基準測試用 (使用: make generate-fixtures ARGS="--count 100 --layout flat"；寫入前經 da-guard parse-tree 確認：DA_GUARD_BINARY，未設就建 .build/da-guard)
	@$(DA_GUARD_ENV) python3 ./scripts/tools/dx/generate_tenant_fixture.py $(ARGS)

.PHONY: describe-tenant
describe-tenant: ## 展開 Tenant 有效配置（含 _defaults.yaml 繼承）(使用: make describe-tenant ARGS="<tenant-id> --conf-d conf.d/ --show-sources")
	@bash scripts/ops/with_da_binaries.sh python3 ./scripts/tools/dx/describe_tenant.py $(ARGS)

.PHONY: migrate-conf-d
migrate-conf-d: ## 遷移 flat conf.d/ 至分層結構 (使用: make migrate-conf-d ARGS="--conf-d conf.d/ --dry-run")
	@python3 ./scripts/tools/dx/migrate_conf_d.py $(ARGS)

.PHONY: generate-alert-reference
generate-alert-reference: $(DA_READ_PREREQ) ## 從 Rule Pack YAML 產生 ALERT-REFERENCE.md（預設直接寫檔；--dry-run 只印、--check 偵測 drift）
	@$(DA_READ_ENV) python3 ./scripts/tools/dx/generate_alert_reference.py $(ARGS)

.PHONY: generate-rule-pack-readme
generate-rule-pack-readme: $(DA_READ_PREREQ) ## 從 Rule Pack YAML 重新產生並寫入 rule-packs/README.md（本目標固定 --update）。dry-run 是不帶旗標直接跑腳本；drift 偵測走 validate_all.py 的 --check，不經由本目標
	@$(DA_READ_ENV) python3 ./scripts/tools/dx/generate_rule_pack_readme.py --update

.PHONY: byo-rulepack-table
byo-rulepack-table: $(DA_READ_PREREQ) ## 重新產生 BYO Prometheus 文件內的規則包表（#1267；sentinel 就地注入；規則檔經 da-read：DA_READ_BINARY，未設就建 .build/da-read（DA_READ_PREREQ／DA_READ_ENV 已含 da-crdecode）；Deployment 經 da-crdecode 讀：DA_CRDECODE_BINARY，未設就建 .build/da-crdecode）
	@$(DA_READ_ENV) python3 ./scripts/tools/dx/generate_byo_rulepack_table.py --generate --lang all

.PHONY: alert-coverage
alert-coverage: $(DA_READ_PREREQ) ## 依 docs/assets/alert-coverage.yaml 與委派範圍重新產生 docs/design/alert-coverage.{md,en.md} 的表格（規則檔經 da-read：DA_READ_BINARY，未設就建 .build/da-read（DA_READ_PREREQ／DA_READ_ENV 已含 da-crdecode））
	@$(DA_READ_ENV) python3 ./scripts/tools/dx/generate_alert_coverage.py --generate

.PHONY: datools-command-docs
datools-command-docs: ## 依 entrypoint.py 的 STAGES／COMMANDS 重新產生 da-tools README §4 命令表，並依階段重排 cli-reference 的命令章節（#4777）
	@python3 ./scripts/tools/dx/generate_datools_command_docs.py --generate

.PHONY: portal-reference
portal-reference: ## 由工具登錄表重新產生互動工具總覽頁的工具表，並由 docs/glossary 產生 Portal 術語表資料
	@python3 ./scripts/tools/dx/generate_portal_reference.py

.PHONY: platform-data
platform-data: $(DA_GUARD_PREREQ) $(DA_READ_PREREQ) ## 產生 docs/assets/platform-data.json（含嵌入的 Tenant Metadata；需要 da-guard：DA_GUARD_BINARY，未設就建 .build/da-guard；規則檔經 da-read：DA_READ_BINARY，未設就建 .build/da-read（DA_READ_PREREQ／DA_READ_ENV 已含 da-crdecode）；Helm／k8s 檔經 da-crdecode：DA_CRDECODE_BINARY，未設就建 .build/da-crdecode）
	@$(DA_GUARD_ENV) $(DA_READ_ENV) python3 ./scripts/tools/dx/generate_platform_data.py $(if $(RELEASE_CHARTS),--release-charts)

.PHONY: renovate-fixup
renovate-fixup: $(DA_CRDECODE_PREREQ) ## 在 Renovate「third-party container images」或「Prometheus」PR 分支上補齊它寫不到的連動修改（da-read go.sum、oauth2-proxy 測試函式庫、federation-e2e／try-local compose、platform-data＋portal IMAGE_MIRROR＋dist；#3799；promtool 的版號與 sha256 改成部署的 Prometheus 版，#4958）。需要 go 與 make；剩下的紅燈是上游 API 變更，要人修
	@$(DA_CRDECODE_ENV) python3 ./scripts/tools/dx/renovate_fixup.py

.PHONY: toolchain-fixup
toolchain-fixup: ## 在 Renovate「Toolchain binaries」PR 分支上補齊它寫不到的：toolchain/<tool>.env 的 SHA256（下載 URL 重算）與 MIRRORS 列的副本（actionlint hook 的 rev；#5052）。TOOLS="a b" 指定工具，預設是相對 origin/main 改過的 pin 檔
	@python3 ./scripts/tools/dx/toolchain_fixup.py $(foreach t,$(TOOLS),--tool $(t))
