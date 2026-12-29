# ============================================================
# make/rulepack.mk — Rule Pack：ConfigMap 副本、CRD schema、promtool／vmalert／pint、custom alert 編譯
# ============================================================
# 由根 Makefile 依序 include（順序的理由見那裡）。⛔ 不要在這裡加會重建
# 任何 makefile 的規則（tests/ops/test_lib_makefile.py 的 unsafe_rules）。

.PHONY: rulepack-configmaps
rulepack-configmaps: $(DA_READ_PREREQ) ## 從 rule-packs/ 重生 k8s/03-monitoring/configmap-rules-*.yaml 與 helm/rule-packs/files/
	@$(DA_READ_ENV) python3 ./scripts/tools/dx/generate_rulepack_configmaps.py
	@$(DA_READ_ENV) python3 ./scripts/tools/dx/generate_rule_packs_chart.py

.PHONY: crd-schemas
crd-schemas: $(DA_CRDECODE_PREREQ) ## 從釘住版本的上游 CRD 重生 docs/schemas/crd/（需網路；不在 pre-commit 上；CRD 經 da-crdecode 讀）
	@$(DA_CRDECODE_ENV) python3 ./scripts/tools/dx/generate_crd_schemas.py

.PHONY: crd-schemas-check
crd-schemas-check: $(DA_CRDECODE_PREREQ) ## 只比對上游 CRD 是否已在同一個 ref 上改動過（需網路；CRD 經 da-crdecode 讀）
	@$(DA_CRDECODE_ENV) python3 ./scripts/tools/dx/generate_crd_schemas.py --check

.PHONY: rulepack-configmaps-check
rulepack-configmaps-check: $(DA_READ_PREREQ) ## 驗 configmap 副本與 rule-packs/ 源語意一致（drift guard）
	@$(DA_READ_ENV) python3 ./scripts/tools/dx/generate_rulepack_configmaps.py --check
	@$(DA_READ_ENV) python3 ./scripts/tools/dx/generate_rule_packs_chart.py --check

.PHONY: rulepack-regen
rulepack-regen: $(DA_GUARD_PREREQ) $(DA_READ_PREREQ) ## 改了 rule-packs/（pack 或 threshold-registry.yaml）後的單一重生入口：依序跑 registry --regen、presence --write、maintenance 子句、ConfigMap 副本與規則包 chart、rule-pack README、ALERT-REFERENCE、stats、BYO 表、platform-data、告警覆蓋率表（新告警還沒寫進 docs/assets/alert-coverage.yaml 時在這步停，前面的都已寫好）。基線檔（vmalert coverage、percent render）刻意不在內：它們記的是要人判斷的缺口
	@$(DA_GUARD_ENV) $(DA_READ_ENV) python3 ./scripts/tools/lint/check_threshold_registry.py --regen
	@$(DA_GUARD_ENV) $(DA_READ_ENV) python3 ./scripts/tools/_lib_exporter_presence.py --write
	@$(DA_READ_ENV) python3 ./scripts/tools/dx/generate_rulepack_derived.py
	@$(DA_READ_ENV) python3 ./scripts/tools/dx/generate_rulepack_configmaps.py
	@$(DA_READ_ENV) python3 ./scripts/tools/dx/generate_rule_packs_chart.py
	@$(DA_READ_ENV) python3 ./scripts/tools/dx/generate_rule_pack_readme.py --update
	@$(DA_READ_ENV) python3 ./scripts/tools/dx/generate_alert_reference.py
	@$(DA_READ_ENV) python3 ./scripts/tools/dx/generate_rule_pack_stats.py --generate --lang all
	@$(DA_READ_ENV) python3 ./scripts/tools/dx/generate_byo_rulepack_table.py --generate --lang all
	@$(DA_GUARD_ENV) $(DA_READ_ENV) python3 ./scripts/tools/dx/generate_platform_data.py
	@$(DA_READ_ENV) python3 ./scripts/tools/dx/generate_alert_coverage.py --generate

.PHONY: rulepack-promtool-test
rulepack-promtool-test: ## promtool 行為單元測試（rule pack 告警 fire/no-fire 契約）
	@promtool test rules tests/rulepacks/*_test.yaml

.PHONY: rulepack-vmalert-test
rulepack-vmalert-test: ## vmalert-tool（MetricsQL 引擎）跑全 rule-pack 告警測試 + 偏差登記簿 gate（VM 後端 for:/range-fn cold-start 分歧，補 promtool 盲區；需 vmalert-tool 在 PATH 或 /tmp/vm/）
	@python3 -m pytest tests/rulepacks/test_vm_alert_parity.py -q

.PHONY: rulepack-pint
rulepack-pint: ## pint 規則靜態檢查（alerts/template label-flow gate；CI gate 為 Lint Rule Packs job）
	@python3 ./scripts/tools/lint/check_pint.py

.PHONY: custom-alerts-compile
custom-alerts-compile: $(DA_GUARD_PREREQ) $(DA_READ_PREREQ) ## 從範例 conf.d（rule-packs/recipes/examples/conf.d）編譯自訂告警範例 pack，供規則 lint 與 promtool 測試讀（ADR-105 §3，#741 S3b；照 exporter 送出的編譯，#3042；需要 da-guard：DA_GUARD_BINARY，未設就建 .build/da-guard）
	@$(DA_GUARD_ENV) $(DA_READ_ENV) python3 ./scripts/tools/dx/compile_custom_alerts.py --config-dir rule-packs/recipes/examples/conf.d --out $(CURDIR)/rule-packs/recipes/examples/rule-pack-custom-alerts.yaml

.PHONY: custom-alerts-compile-check
custom-alerts-compile-check: ## 驗證提交的自訂告警範例 pack 與範例 conf.d 同步（#741 S3b drift gate；需要 da-guard）
	@pre-commit run custom-alerts-compile-check --all-files

.PHONY: runtime-canary-compile
runtime-canary-compile: $(DA_GUARD_PREREQ) $(DA_READ_PREREQ) ## 從 tests/rulepacks/runtime-canary-recipe/ 重產 runtime canary 的編譯規則（#3679；需要 da-guard）
	@$(DA_GUARD_ENV) $(DA_READ_ENV) python3 ./scripts/tools/dx/compile_custom_alerts.py --config-dir tests/rulepacks/runtime-canary-recipe --out $(CURDIR)/tests/rulepacks/runtime-canary.compiled.rules.yaml

.PHONY: runtime-canary-compile-check
runtime-canary-compile-check: ## 驗證 runtime canary 的編譯規則與 recipe 經編譯器的輸出一致（#3679 drift gate；需要 da-guard）
	@pre-commit run runtime-canary-compile-check --all-files
