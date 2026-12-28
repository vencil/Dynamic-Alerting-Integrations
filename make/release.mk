# ============================================================
# make/release.mk — chart 打包、da-portal 映像、資安公告、自建映像掃描、發布驗證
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

# 發布只走 release.yaml（docs/internal/github-release-playbook.md）：這裡刻意沒有推 chart、
# 推映像或打 tag 的目標，那樣發出去的內容沒有簽章。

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

# ----------------------------------------------------------
# 資安公告（#1269）
# ----------------------------------------------------------
# 未公開的公告不出現在 issue、PR 或任何提醒裡，CI 的權杖也讀不到草稿，所以只能由
# 有權限的人在本機查；release.yaml 在核准前給核准人一個連結（ADR-505）。
# 兩支都 fail-closed：有問題 rc 1，問不到（沒有 gh、權限不足、連不到 ghcr.io）rc 2，
# 「看不到」不會讀成「沒有」。ADVISORY_ACK=1 只接受前者，理由見程式的 docstring。
.PHONY: draft-advisory-check
draft-advisory-check: ## 有未公開的 draft 資安公告就失敗；核准發布前看（#1269；ADVISORY_ACK=1 表示看過、這次不發）
	@python3 scripts/tools/dx/check_advisory_patched_versions.py --drafts

.PHONY: advisory-patched-check
advisory-patched-check: ## 資安公告的 patched 版號不存在、或修正版已發布卻沒回填就失敗；發布後看（#1269）
	@python3 scripts/tools/dx/check_advisory_patched_versions.py

# ----------------------------------------------------------
# 本機建置並掃描全部自建映像（#474）
# ----------------------------------------------------------
# release.yaml 只建要發布的 5 個；federation-audit-sidecar 隨 chart 出貨、
# try-local-generator 只給 demo 用，兩者由 component-docker-build.yaml 與每晚的掃描建。
# 需要 docker（buildx）與 trivy。⛔ 映像清單與 nightly-image-scan.yaml、
# component-docker-build.yaml、Dockerfile 盤點互相釘住
# （test_selfbuilt_matrix_covers_every_dockerfile，#1337）。
.PHONY: docker-build-all trivy-scan-all
docker-build-all: ## 建 7 個 self-built image（local --load，無 push；#474 Layer 2）
	@docker buildx build --load -t local-test:threshold-exporter -f components/threshold-exporter/app/Dockerfile .
	@docker buildx build --load -t local-test:da-portal -f components/da-portal/Dockerfile .
	@docker buildx build --load -t local-test:tenant-api -f components/tenant-api/Dockerfile .
	@# recipe-preview：context=repo root；multi-arch Dockerfile 用 buildx 注入的 TARGETARCH
	@# 選對應 promtool tarball + per-arch SHA（單平台 --load 即 host arch）。
	@docker buildx build --load -t local-test:recipe-preview -f components/recipe-preview/Dockerfile .
	@# da-tools：stub build.sh-assembled tools/ + 預編 Go binary（COPY-path smoke，不編 Go；
	@# Dockerfile 只 COPY+chmod 不執行 binary，故 stub 可驗 COPY 路徑 / 語法）。
	@# #463 multi-arch：Dockerfile 改 COPY 帶 arch 後綴（da-guard.<arch>），stub 須對應。
	@# 哪幾顆 binary 只有一份清單：components/da-tools/app/go-binaries.txt。
	@mkdir -p components/da-tools/app/tools
	@bins="$$(sh scripts/ops/da_tools_go_binaries.sh)" && for b in $$bins; do for a in amd64 arm64; do touch "components/da-tools/app/$$b.$$a"; done; done
	@docker buildx build --load -t local-test:da-tools components/da-tools/app
	@# 隨 chart 出貨、從不發布的自建 image（#1337）——build context 就是它自己的目錄。
	@docker buildx build --load -t local-test:federation-audit-sidecar helm/federation-gateway/audit-sidecar
	@# try-local 的產生器服務 runtime（#2903）：只給 demo compose 用、從不發布。
	@# build context 是 repo root：da-guard stage 從 exporter 的 Go 建置（#3530）。
	@docker buildx build --load -t local-test:try-local-generator -f try-local/generator/Dockerfile .

# Trivy 版本釘：toolchain/trivy.env，CI 每個 trivy 都從它裝（#5052）。
# 本地與 CI 的 trivy 不同版，偵測邏輯就不同，本機看到的 CVE 清單對不上 CI——
# 所以版本不符時明講，不靜默用 PATH 上剛好有的那支。
include toolchain/trivy.env

trivy-scan-all: docker-build-all ## Trivy CVE scan 7 個 image（informational：印出但不擋，#448）
	@# informational 指的是「CVE finding 不擋」（--exit-code 0）；trivy 沒裝、或掃描本身
	@# 失敗（映像不在、DB 抓不到）都是沒掃到，不是沒 finding，要非零退出（#5021 B6）。
	@if ! command -v trivy >/dev/null 2>&1; then \
	  echo "❌ 沒有 trivy：什麼都沒掃（bash scripts/ops/install_tool.sh trivy 裝 CI 同版 $(TRIVY_VERSION)）"; \
	  exit 1; \
	fi; \
	have=$$(trivy --version 2>/dev/null | awk '/^Version:/ && v == "" {v = $$2} END {print v}'); \
	if [ "$$have" != "$(TRIVY_VERSION)" ]; then \
	  echo "⚠️  本地 trivy $${have:-<讀不到版號>} ≠ CI 釘的 $(TRIVY_VERSION)：CVE 結果可能與 CI 不同（bash scripts/ops/install_tool.sh trivy 裝同版）"; \
	fi
	@rc=0; \
	for img in threshold-exporter da-portal tenant-api da-tools recipe-preview federation-audit-sidecar try-local-generator; do \
	  echo "[trivy] local-test:$$img"; \
	  trivy image --severity HIGH,CRITICAL --ignore-unfixed --exit-code 0 local-test:$$img || { echo "❌ local-test:$$img 掃描失敗"; rc=1; }; \
	done; \
	exit $$rc

# ----------------------------------------------------------
# 驗證已發布的檔案
# ----------------------------------------------------------
.PHONY: verify-release
verify-release: ## 驗證 Release 上的一個檔 (sha256 + cosign keyless). 用：make verify-release TAG=v2027.1.0 ARTEFACT=da-parser-linux-amd64.tar.gz
	@if [ -z "$(TAG)" ] || [ -z "$(ARTEFACT)" ]; then \
		echo "Usage: make verify-release TAG=v2027.1.0 ARTEFACT=da-parser-linux-amd64.tar.gz"; \
		echo "       (optional: DOWNLOAD_DIR=./tmp QUIET=1)"; \
		exit 2; \
	fi
	@bash scripts/tools/dx/verify_release.sh \
		--tag "$(TAG)" \
		--artefact "$(ARTEFACT)" \
		$(if $(DOWNLOAD_DIR),--download-dir $(DOWNLOAD_DIR)) \
		$(if $(QUIET),--quiet)
