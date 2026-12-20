# ============================================================
# make/release.mk — Helm chart 打包、各線 release tag、da-portal 映像
# ============================================================
# 由根 Makefile 依序 include（順序的理由見那裡）。⛔ 不要在這裡加會重建
# 任何 makefile 的規則（tests/ops/test_lib_makefile.py 的 unsafe_rules）。

# ----------------------------------------------------------
# Helm Chart 發佈
# ----------------------------------------------------------
CHART_DIR  := helm/threshold-exporter
CHART_VER  := $(shell grep '^version:' $(CHART_DIR)/Chart.yaml | awk '{print $$2}')

.PHONY: chart-package
chart-package: ## 打包 Helm chart (.tgz)
	@mkdir -p .build
	@helm package $(CHART_DIR) -d .build/
	@python3 scripts/tools/lint/check_chart_package_contents.py \
		--chart $(CHART_DIR) \
		--tgz .build/threshold-exporter-$(CHART_VER).tgz
	@echo "✓ .build/threshold-exporter-$(CHART_VER).tgz"

# chart 只由 release.yaml 發布：發布前 check_release_immutable.py 先比對
# registry 上的同版號（#3848）。本機推送的 `chart-push` 已移除——它沒有那道檢查，
# 可以讓同一版號對應兩份內容。

# ----------------------------------------------------------
# Release Tag（各線版號；清單見 release.yaml 的 on.push.tags）
# ----------------------------------------------------------
.PHONY: release-tag-exporter
release-tag-exporter: version-check ## 從 Chart.yaml 推導 exporter tag（觸發 image + Helm build）
	@echo "Chart.yaml version: $(CHART_VER)"
	@if git rev-parse "exporter/v$(CHART_VER)" >/dev/null 2>&1; then \
		echo "ERROR: tag exporter/v$(CHART_VER) already exists"; exit 1; \
	fi
	@git tag "exporter/v$(CHART_VER)"
	@echo "✅ Tag exporter/v$(CHART_VER) created locally."
	@echo "Run: git push origin exporter/v$(CHART_VER)"

# ----------------------------------------------------------
# da-portal Docker Image（Self-Hosted Interactive Tools）
# ----------------------------------------------------------
PORTAL_TAG ?= latest

.PHONY: portal-image
portal-image: ## Build da-portal Docker image
	@docker build -t $(OCI_REGISTRY)/da-portal:$(PORTAL_TAG) \
		-f components/da-portal/Dockerfile .
	@echo "✅ $(OCI_REGISTRY)/da-portal:$(PORTAL_TAG)"

.PHONY: portal-run
portal-run: ## 啟動 da-portal 容器（http://localhost:8080）
	@docker run --rm -p 8080:80 --name da-portal $(OCI_REGISTRY)/da-portal:$(PORTAL_TAG)

.PHONY: release-tag-portal
release-tag-portal: version-check ## 建立 portal tag（觸發 da-portal image build）
	@read -p "Portal version (e.g. 2.0.0): " ver; \
	if git rev-parse "portal/v$$ver" >/dev/null 2>&1; then \
		echo "ERROR: tag portal/v$$ver already exists"; exit 1; \
	fi; \
	git tag "portal/v$$ver"; \
	echo "✅ Tag portal/v$$ver created locally."; \
	echo "Run: git push origin portal/v$$ver"
